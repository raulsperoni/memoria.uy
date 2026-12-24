"""
Pipeline del archivo. Funciones síncronas y testeables; `archivo/tasks.py`
las envuelve como tasks de Celery.

descubrir → filtrar → extraer → agrupar → procesar_historia
                                  └→ (top del día) recrawl → Cambio
"""

from __future__ import annotations

import difflib
import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone as dt_tz
from urllib.parse import urlparse

import feedparser
import requests
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from core.models import Entidad
from core.utils import normalize_url

from . import ediciones
from .limpieza import limpiar, lineas_del_medio
from .llm import get_procesador
from .models import (
    Cambio,
    Fuente,
    Hecho,
    HechoFuente,
    Historia,
    Medio,
    Proposicion,
    Snapshot,
    UsoProveedor,
    sha256,
)
from .providers import get_embedder, get_extractor, get_storage
from .providers.decide import decidir, elegir
from .providers.embed import coseno
from .providers.extract import ExtractError, USER_AGENT, comprobar_publicada

logger = logging.getLogger(__name__)


def env_float(nombre, default):
    return float(os.environ.get(nombre, default))


def env_int(nombre, default):
    return int(os.environ.get(nombre, default))


# Umbrales (calibrables por env)
UMBRAL_INTERES = lambda: env_float("UMBRAL_INTERES", 0.6)  # noqa: E731
UMBRAL_VALE_HISTORIA = lambda: env_float("UMBRAL_VALE_HISTORIA", 0.34)  # noqa: E731
UMBRAL_FIEL = lambda: env_float("UMBRAL_FIEL", 0.5)  # noqa: E731
UMBRAL_CALIDAD = lambda: env_float("UMBRAL_CALIDAD", 0.6)  # noqa: E731
RATIO_RECORTE = lambda: env_float("RATIO_RECORTE", 0.6)  # noqa: E731
UMBRAL_MISMA_PROPOSICION = lambda: env_float("UMBRAL_MISMA_PROPOSICION", 0.5)  # noqa: E731
SIM_MISMA = lambda: env_float("SIM_MISMA_HISTORIA", 0.75)  # noqa: E731
SIM_DUDA = lambda: env_float("SIM_DUDA_HISTORIA", 0.45)  # noqa: E731
MAX_CANDIDATAS_DUDA = 3
# Pasado este tiempo desde la primera nota, la historia se asienta: las notas
# nuevas solo suman procedencia (docs/decisiones/0020).
ASENTADA_HORAS = lambda: env_int("ASENTADA_HORAS", 24)  # noqa: E731
VENTANA_MEDIOS_HORAS = 48
MAX_EXTRACCIONES_DIA = lambda: env_int("MAX_EXTRACCIONES_DIA", 150)  # noqa: E731
MAX_EDAD_HORAS = lambda: env_int("MAX_EDAD_HORAS", 48)  # noqa: E731
VENTANA_HISTORIA_HORAS = 72
MAX_VIDA_HISTORIA_HORAS = lambda: env_int("MAX_VIDA_HISTORIA_HORAS", 168)  # noqa: E731
RECRAWL_OFFSETS_HORAS = lambda: [  # noqa: E731
    int(x) for x in os.environ.get("RECRAWL_OFFSETS_HORAS", "24,168").split(",") if x
]


# ---------------------------------------------------------------------------
# Cupos y uso
# ---------------------------------------------------------------------------


def registrar_uso(proveedor, operacion, cantidad=1, costo=0.0):
    obj, _ = UsoProveedor.objects.get_or_create(
        fecha=timezone.localdate(), proveedor=proveedor, operacion=operacion
    )
    UsoProveedor.objects.filter(pk=obj.pk).update(
        cantidad=F("cantidad") + cantidad, costo_usd=F("costo_usd") + costo
    )


def extracciones_hoy():
    return sum(
        UsoProveedor.objects.filter(
            fecha=timezone.localdate(), operacion="extraer"
        ).values_list("cantidad", flat=True)
    )


# ---------------------------------------------------------------------------
# 1. Descubrimiento (gratis: RSS + sitemaps)
# ---------------------------------------------------------------------------


def _parse_fecha(entry):
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=dt_tz.utc)
    return None


def _items_rss(url):
    feed = feedparser.parse(url, agent=USER_AGENT)
    for e in feed.entries:
        link = e.get("link")
        if not link:
            continue
        bajada = re.sub(r"<[^>]+>", " ", e.get("summary", "") or "")
        yield {
            "url": link,
            "titulo": (e.get("title") or "").strip(),
            "bajada": re.sub(r"\s+", " ", bajada).strip()[:1000],
            "publicada_en": _parse_fecha(e),
            "seccion": ", ".join(t.get("term", "") for t in e.get("tags", []))[:120],
        }


NS = {
    "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "news": "http://www.google.com/schemas/sitemap-news/0.9",
}


def _items_sitemap(url):
    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    for u in root.findall("sm:url", NS):
        loc = u.findtext("sm:loc", default="", namespaces=NS).strip()
        if not loc:
            continue
        titulo = u.findtext("news:news/news:title", default="", namespaces=NS)
        fecha = u.findtext(
            "news:news/news:publication_date", default="", namespaces=NS
        ) or u.findtext("sm:lastmod", default="", namespaces=NS)
        publicada = None
        if fecha:
            try:
                publicada = datetime.fromisoformat(fecha.replace("Z", "+00:00"))
                if publicada.tzinfo is None:
                    publicada = publicada.replace(tzinfo=dt_tz.utc)
            except ValueError:
                pass
        yield {
            "url": loc,
            "titulo": titulo.strip(),
            "bajada": "",
            "publicada_en": publicada,
            "seccion": "",
        }


def descubrir(medio: Medio) -> list[Fuente]:
    """Lee RSS/sitemaps del medio y crea Fuentes nuevas. Devuelve las nuevas."""
    nuevas = []
    items = []
    for url in medio.rss_urls:
        try:
            items.extend(_items_rss(url))
        except Exception as e:
            logger.warning("RSS %s falló: %s", url, e)
    for url in medio.sitemap_urls:
        try:
            items.extend(_items_sitemap(url))
        except Exception as e:
            logger.warning("Sitemap %s falló: %s", url, e)

    for it in items:
        url = normalize_url(it["url"])
        host = urlparse(url).netloc.lower().removeprefix("www.")
        if not host.endswith(medio.dominio.removeprefix("www.")):
            continue
        if Fuente.objects.filter(url_hash=sha256(url)).exists():
            continue
        f = Fuente.objects.create(
            medio=medio,
            url=url,
            titulo=it["titulo"][:500],
            bajada=it["bajada"],
            seccion=it["seccion"],
            publicada_en=it["publicada_en"],
        )
        nuevas.append(f)
    medio.ultimo_descubrimiento = timezone.now()
    medio.save(update_fields=["ultimo_descubrimiento"])
    return nuevas


# ---------------------------------------------------------------------------
# 2. Filtro (gratis primero, después decisión tipada)
# ---------------------------------------------------------------------------


def _descartar(fuente, motivo):
    fuente.estado = "descartada"
    fuente.motivo_descarte = motivo[:255]
    fuente.save(update_fields=["estado", "motivo_descarte"])
    return False


def filtrar(fuente: Fuente) -> bool:
    """True si la fuente debe extraerse."""
    medio = fuente.medio
    path = urlparse(fuente.url).path.lower()

    if en_seccion_excluida(fuente):
        return _descartar(fuente, "sección excluida")
    if medio.secciones_incluidas and not any(
        p in path for p in medio.secciones_incluidas
    ):
        return _descartar(fuente, "sección no incluida")
    if fuente.publicada_en and fuente.publicada_en < timezone.now() - timedelta(
        hours=MAX_EDAD_HORAS()
    ):
        return _descartar(fuente, "antigua")

    if medio.tipo == "oficial":
        fuente.interes = 1.0
        fuente.save(update_fields=["interes"])
        return True

    titulo = fuente.titulo or path.rsplit("/", 1)[-1].replace("-", " ")
    fuente.interes = decidir(
        "interes_publico",
        {
            "medio": f"{medio.nombre} (Uruguay)",
            "titulo": titulo,
            "bajada": fuente.bajada[:500],
            "seccion": fuente.seccion or path,
        },
    )
    fuente.save(update_fields=["interes"])
    if fuente.interes < UMBRAL_INTERES():
        return _descartar(fuente, f"interés {fuente.interes:.2f}")
    return True


def en_seccion_excluida(fuente: Fuente) -> bool:
    path = urlparse(fuente.url).path.lower()
    return any(p in path for p in fuente.medio.secciones_excluidas)


def sacar_fuente(fuente: Fuente, motivo: str) -> Historia | None:
    """Descarta una fuente que ya entró (p.ej. una nota de humor): saca su
    procedencia, sus tonos y la desvincula de su historia. Devuelve la
    historia, que hay que reprocesar u ocultar."""
    historia = fuente.historia
    with transaction.atomic():
        HechoFuente.objects.filter(fuente=fuente).delete()
        fuente.tonos.all().delete()
        fuente.historia = None
        fuente.estado = "descartada"
        fuente.motivo_descarte = motivo[:255]
        fuente.proximo_recrawl = None
        fuente.save(
            update_fields=["historia", "estado", "motivo_descarte", "proximo_recrawl"]
        )
    return historia


def elegir_ancla(fuentes):
    """La nota más vieja con embedding (o la más vieja, si ninguna tiene)."""
    fuentes = sorted(
        fuentes, key=lambda f: (not f.embedding, f.publicada_en or f.descubierta_en)
    )
    return fuentes[0] if fuentes else None


def rehacer_historia(historia: Historia) -> str:
    """Después de sacarle fuentes: reprocesa con las que quedan, o la oculta
    si no queda ninguna. Las proposiciones con votos o jornada no se borran."""
    historia.recalcular_n_medios()
    restantes = list(historia.fuentes.filter(estado__in=["extraida", "procesada"]))
    if not restantes:
        if proposiciones_fijas(historia).exists():
            historia.hechos.all().delete()
            historia.procesada_en = None
            historia.save(update_fields=["n_medios", "procesada_en"])
            return "oculta"
        historia.delete()
        return "borrada"
    if historia.ancla_id not in {f.pk for f in restantes}:
        historia.ancla = elegir_ancla(restantes)
    historia.relevancia = None
    historia.save(update_fields=["n_medios", "ancla", "relevancia"])
    if not procesar_historia(historia, completa=True):
        historia.procesada_en = None
        historia.save(update_fields=["procesada_en"])
        return "oculta"
    return "reprocesada"


def entidades_de(historias, fuentes) -> set[int]:
    """Entidades que tocan estas historias o fuentes: las únicas que una purga
    puede dejar huérfanas."""
    return set(
        Entidad.objects.filter(
            Q(hechos__historia__in=historias)
            | Q(proposiciones__historia__in=historias)
            | Q(tonos__fuente__in=fuentes)
        ).values_list("pk", flat=True)
    )


def entidades_huerfanas(ids):
    return Entidad.objects.filter(
        pk__in=ids, hechos__isnull=True, proposiciones__isnull=True, tonos__isnull=True
    )


# ---------------------------------------------------------------------------
# 3. Extracción + snapshot
# ---------------------------------------------------------------------------


def guardar_snapshot(fuente, res) -> Snapshot:
    clave = get_storage().put(res.html.encode("utf-8"))
    return Snapshot.objects.create(
        fuente=fuente,
        storage_key=clave,
        contenido_hash=sha256(res.texto),
        titulo=res.titulo[:500],
        http_status=res.status,
        proveedor=res.proveedor,
    )


def extraer(fuente: Fuente, respetar_cupo=True) -> bool:
    if respetar_cupo and extracciones_hoy() >= MAX_EXTRACCIONES_DIA():
        logger.info("Cupo diario de extracción agotado")
        return False
    extractor = get_extractor()
    fuente.intentos += 1
    try:
        res = extractor.extract(fuente.url)
    except ExtractError as e:
        fuente.estado = (
            "error" if (e.permanente or fuente.intentos >= 3) else fuente.estado
        )
        fuente.motivo_descarte = str(e)[:255]
        fuente.save(update_fields=["estado", "motivo_descarte", "intentos"])
        return False
    registrar_uso(extractor.nombre, "extraer")
    res.texto = limpiar(res.texto, lineas_del_medio(fuente.medio, res.texto))

    snap = guardar_snapshot(fuente, res)
    fuente.ultimo_snapshot = snap
    fuente.texto = res.texto
    fuente.titulo = res.titulo[:500] or fuente.titulo
    fuente.autor = res.autor[:255]
    if not fuente.publicada_en and res.fecha:
        try:
            fuente.publicada_en = datetime.fromisoformat(res.fecha).replace(
                tzinfo=dt_tz.utc
            )
        except ValueError:
            pass
    fuente.estado = "extraida"
    fuente.save()
    return True


# ---------------------------------------------------------------------------
# 4. Agrupamiento en historias
# ---------------------------------------------------------------------------


def _texto_para_embedding(fuente):
    # El primer párrafo con contenido: un saludo o una línea suelta de la
    # página no alcanza para saber de qué trata la nota.
    lineas = [x for x in (fuente.texto or fuente.bajada).split("\n") if x.strip()]
    primer_parrafo = next(
        (x for x in lineas if len(x) >= 40), lineas[0] if lineas else ""
    )[:600]
    return f"{fuente.titulo}\n{primer_parrafo}"


def _ancla_emb(historia):
    return (
        historia.ancla.embedding
        if historia.ancla_id and historia.ancla.embedding
        else None
    )


def _lado_hecho(f: Fuente) -> dict:
    datos = {"titulo": f.titulo, "texto": (f.texto or f.bajada)[:800]}
    if f.publicada_en:
        datos["fecha"] = f"{timezone.localtime(f.publicada_en):%Y-%m-%d}"
    return datos


def mismo_hecho(a: Fuente, b: Fuente) -> float:
    return decidir("mismo_hecho", {"A": _lado_hecho(a), "B": _lado_hecho(b)})


def _mismo_dia_que_ancla(fuente: Fuente, historia: Historia) -> bool:
    """True si la nota y el ancla están dentro de ASENTADA_HORAS entre sí."""
    t_ancla = (
        historia.ancla.publicada_en if historia.ancla else None
    ) or historia.primera_fuente_en
    t_fuente = fuente.publicada_en or fuente.descubierta_en or timezone.now()
    if not t_ancla or not t_fuente:
        return False
    return abs((t_fuente - t_ancla).total_seconds()) <= ASENTADA_HORAS() * 3600


def pertenece(fuente: Fuente, historia: Historia, sim: float | None = None) -> bool:
    """¿La nota cuenta el mismo hecho que la nota ancla de la historia?

    Siempre contra el ancla, nunca contra la última nota ni un promedio: así
    una historia no se corre de tema de a una nota por vez (0020). bge-m3 no
    separa bien entre SIM_DUDA y SIM_MISMA; ahí decide Jev. Si la nota está a
    más de ASENTADA_HORAS del ancla, no alcanza con un coseno alto: episodios
    repetidos (p. ej. alertas meteorológicas) tienen textos casi idénticos en
    días distintos, así que Jev confirma con la fecha."""
    emb = _ancla_emb(historia)
    if emb is None or not fuente.embedding:
        return False
    if historia.ancla_id == fuente.pk:
        return True
    sim = coseno(fuente.embedding, emb) if sim is None else sim
    if sim < SIM_DUDA():
        return False
    if sim >= SIM_MISMA() and _mismo_dia_que_ancla(fuente, historia):
        return True
    return mismo_hecho(historia.ancla, fuente) >= 0.5


def _candidatas_agrupar(fuente, reagrupar, excluir=None):
    if not reagrupar:
        ahora = timezone.now()
        desde = ahora - timedelta(hours=VENTANA_HISTORIA_HORAS)
        tope_vida = ahora - timedelta(hours=MAX_VIDA_HISTORIA_HORAS())
        return Historia.objects.filter(
            estado="abierta", ultima_fuente_en__gte=desde
        ).filter(Q(primera_fuente_en__gte=tope_vida) | Q(creada_en__gte=tope_vida))
    # Reagrupar una nota vieja: historias cuya ancla es de su época, abiertas o no.
    t = fuente.publicada_en or fuente.descubierta_en
    ventana = timedelta(hours=VENTANA_HISTORIA_HORAS)
    return Historia.objects.filter(
        ancla__publicada_en__gte=t - ventana, ancla__publicada_en__lte=t + ventana
    ).exclude(pk=excluir or 0)


def agrupar(
    fuente: Fuente, reagrupar: bool = False, excluir: int | None = None
) -> Historia | None:
    """Asigna la nota a la historia de su hecho, o abre una nueva con la nota
    como ancla. Con reagrupar=True (comando separar_historias) busca entre las
    historias de la época de la nota y no la marca como reciente."""
    if fuente.estado not in ("extraida", "procesada") or not fuente.texto:
        return None
    # Una nota guardada antes de que su aviso se repitiera lo bastante como
    # para reconocerlo.
    limpio = limpiar(fuente.texto, lineas_del_medio(fuente.medio))
    if limpio != fuente.texto:
        fuente.texto = limpio
        fuente.embedding = None
        fuente.save(update_fields=["texto"])
    if not fuente.embedding:
        fuente.embedding = get_embedder().embed([_texto_para_embedding(fuente)])[0]
        registrar_uso("embed", "embed")

    candidatas = _candidatas_agrupar(fuente, reagrupar, excluir).select_related("ancla")
    ranking = sorted(
        (
            (coseno(fuente.embedding, emb), h)
            for h in candidatas
            if (emb := _ancla_emb(h))
        ),
        key=lambda t: -t[0],
    )
    historia = None
    for sim, h in ranking[:MAX_CANDIDATAS_DUDA]:
        if sim < SIM_DUDA():
            break
        if pertenece(fuente, h, sim):
            historia = h
            break

    momento = timezone.now()
    if reagrupar:
        momento = fuente.publicada_en or fuente.descubierta_en
    with transaction.atomic():
        if historia is None:
            vieja = momento < timezone.now() - timedelta(hours=VENTANA_HISTORIA_HORAS)
            historia = Historia.objects.create(
                primera_fuente_en=fuente.publicada_en or momento,
                ultima_fuente_en=momento,
                ancla=fuente,
                estado="cerrada" if vieja else "abierta",
            )
        historia.ultima_fuente_en = max(historia.ultima_fuente_en, momento)
        fuente.historia = historia
        fuente.save(update_fields=["embedding", "historia"])
        historia.recalcular_n_medios()
        historia.save()
    return historia


# ---------------------------------------------------------------------------
# 5. Procesamiento de historia (LLM + verificación)
# ---------------------------------------------------------------------------


def historias_listas(quieta_horas=2, min_medios_inmediato=3):
    """Historias abiertas con fuentes nuevas sin procesar, ya 'quietas'."""
    ahora = timezone.now()
    qs = Historia.objects.filter(
        estado="abierta", fuentes__estado="extraida"
    ).distinct()
    for h in qs:
        if (
            h.n_medios >= min_medios_inmediato
            or h.ultima_fuente_en <= ahora - timedelta(hours=quieta_horas)
        ):
            yield h


def _entidad(nombre, tipo="otro"):
    from core.models import normalize_entity_name

    nombre = nombre.strip()[:255]
    if not nombre:
        return None
    existente = Entidad.objects.filter(
        normalized_name=normalize_entity_name(nombre)
    ).first()
    if existente:
        return existente
    return Entidad.objects.create(nombre=nombre, tipo=tipo)


def asentada(historia: Historia, ahora=None) -> bool:
    """Se cuenta desde la nota más vieja o desde que la historia existe, lo
    último: una nota que llega con un día de atraso no nace asentada."""
    ahora = ahora or timezone.now()
    desde = max(
        historia.primera_fuente_en, historia.creada_en or historia.primera_fuente_en
    )
    return bool(historia.procesada_en) and desde <= ahora - timedelta(
        hours=ASENTADA_HORAS()
    )


def sumar_procedencia(historia: Historia, fuentes) -> None:
    """Historia asentada: las notas nuevas no reescriben título ni hechos;
    solo se suman como fuente de los hechos que respaldan."""
    umbral = UMBRAL_FIEL()
    hechos = list(historia.hechos.filter(oculto=False))
    for f in fuentes:
        if not f.texto:
            continue
        for hecho in hechos:
            p = decidir(
                "fuente_respalda", {"afirmacion": hecho.texto, "fuente": f.texto[:4000]}
            )
            if p >= umbral:
                HechoFuente.objects.get_or_create(
                    hecho=hecho, fuente=f, defaults={"fiel": p}
                )
    Fuente.objects.filter(pk__in=[f.pk for f in fuentes]).update(estado="procesada")
    historia.recalcular_n_medios()
    historia.save(update_fields=["n_medios"])


def elegir_fuentes(historia: Historia, fuentes):
    """Una nota por medio: la más parecida a la ancla (antes, la más larga,
    que en historias largas solía ser una columna sobre otra cosa). Ordenadas
    por parecido, así el corte a MAX_FUENTES deja las más cercanas."""
    emb = _ancla_emb(historia)

    def cercania(f):
        if f.pk == historia.ancla_id:
            return 2.0
        if emb is not None and f.embedding:
            return coseno(f.embedding, emb)
        return len(f.texto) / 1e6

    por_medio = {}
    for f in sorted(fuentes, key=lambda f: -cercania(f)):
        por_medio.setdefault(f.medio_id, f)
    return list(por_medio.values())


def procesar_historia(historia: Historia, completa: bool = False) -> bool:
    """Arma título, resumen, hechos y frases. Una historia asentada solo suma
    procedencia de sus notas nuevas, salvo completa=True (rehacer_historia)."""
    fuentes = list(
        historia.fuentes.filter(estado__in=["extraida", "procesada"])
        .select_related("medio", "historia__ancla")
        .order_by("medio_id", "publicada_en")
    )
    if not fuentes:
        return False
    if not completa and asentada(historia):
        sumar_procedencia(historia, [f for f in fuentes if f.estado == "extraida"])
        return True
    elegidas = elegir_fuentes(historia, fuentes)

    # Filtro 2: ¿vale una historia? (solo si cobertura baja)
    if historia.n_medios <= 1 and historia.relevancia is None:
        f0 = elegidas[0]
        historia.relevancia = decidir(
            "vale_historia",
            {"titulo": f0.titulo, "texto": (f0.texto or f0.bajada)[:1200]},
        )
        historia.save(update_fields=["relevancia"])
    if historia.n_medios <= 1 and (historia.relevancia or 0) < UMBRAL_VALE_HISTORIA():
        Fuente.objects.filter(pk__in=[f.pk for f in fuentes]).update(estado="procesada")
        return False

    temas = list(
        Proposicion.objects.exclude(tema="")
        .values_list("tema", flat=True)
        .distinct()[:50]
    )
    # Las proposiciones con votos o en una jornada se quedan; el resto se
    # reemplaza en cada reproceso (antes se acumulaban: ver docs/decisiones/0011).
    fijas = list(
        proposiciones_fijas(historia)
        .filter(estado="publicada")
        .values_list("texto", flat=True)
    )
    procesador = get_procesador()
    salida = procesador.procesar(elegidas, temas, proposiciones_existentes=fijas)
    registrar_uso("llm", "historia", costo=getattr(procesador, "ultimo_costo", 0.0))

    with transaction.atomic():
        historia.hechos.all().delete()
        historia.proposiciones.exclude(pk__in=proposiciones_fijas(historia)).delete()

        historia.titulo = salida.titulo[:300]
        historia.resumen = salida.resumen
        historia.categoria = salida.categoria
        historia.asignar_slug()
        historia.procesada_en = timezone.now()
        historia.save()

        tipos = {e.nombre.strip().lower(): e.tipo for e in salida.entidades}
        cache_ent = {}

        def ent(nombre):
            k = nombre.strip().lower()
            if k not in cache_ent:
                cache_ent[k] = _entidad(nombre, tipos.get(k, "otro"))
            return cache_ent[k]

        for e in salida.entidades:
            ent(e.nombre)

        hechos = []
        for i, h in enumerate(salida.hechos):
            hecho = Hecho.objects.create(
                historia=historia, texto=h.texto[:400], orden=i, disputado=h.disputado
            )
            for j, idx in enumerate(h.fuentes):
                if 0 <= idx < len(elegidas):
                    cita = h.citas[j] if j < len(h.citas) else ""
                    HechoFuente.objects.get_or_create(
                        hecho=hecho, fuente=elegidas[idx], defaults={"cita": cita[:400]}
                    )
            hecho.entidades.set([x for x in (ent(n) for n in h.entidades) if x])
            hechos.append(hecho)

        for p in salida.proposiciones:
            prop = Proposicion.objects.create(
                historia=historia, texto=p.texto[:250], tema=p.tema[:80]
            )
            prop.hechos.set([hechos[i] for i in p.hechos if 0 <= i < len(hechos)])
            prop.entidades.set([x for x in (ent(n) for n in p.entidades) if x])

        Fuente.objects.filter(pk__in=[f.pk for f in fuentes]).update(estado="procesada")

    verificar_historia(historia)
    fijar_contexto(historia)
    return True


def contexto_de(proposicion: Proposicion) -> dict:
    hechos = (
        proposicion.hechos.filter(oculto=False)
        .order_by("orden")
        .prefetch_related("hechofuente_set__fuente__medio")
    )
    return {
        "titulo": proposicion.historia.titulo,
        "hechos": [
            {
                "texto": h.texto,
                "disputado": h.disputado,
                "medios": list(
                    dict.fromkeys(
                        hf.fuente.medio.nombre for hf in h.hechofuente_set.all()
                    )
                ),
            }
            for h in hechos
        ],
    }


def fijar_contexto(historia: Historia) -> None:
    """Guarda en cada frase recién publicada los hechos de los que salió. Los
    hechos de la historia se rehacen; el contexto de la frase no (0020). Una
    frase sin hechos que la respalden no se publica."""
    nuevas = historia.proposiciones.filter(estado="publicada", contexto={}).exclude(
        pk__in=proposiciones_fijas(historia)
    )
    for prop in nuevas:
        prop.contexto = contexto_de(prop)
        if not prop.contexto["hechos"]:
            prop.estado = "descartada"
        prop.save(update_fields=["contexto", "estado"])


def verificar_historia(historia: Historia):
    """Verifica procedencia de hechos, completa atribuciones, chequea el
    resumen y puntúa proposiciones."""
    fuentes = [
        f
        for f in historia.fuentes.filter(estado__in=["extraida", "procesada"])
        .select_related("medio")
        .order_by("-publicada_en")[:8]
        if f.texto
    ]
    umbral = UMBRAL_FIEL()
    for hecho in historia.hechos.all():
        fieles = set()
        for hf in HechoFuente.objects.filter(hecho=hecho).select_related("fuente"):
            hf.fiel = decidir(
                "fuente_respalda",
                {"afirmacion": hecho.texto, "fuente": hf.fuente.texto[:4000]},
            )
            if hf.fiel >= umbral:
                hf.save(update_fields=["fiel"])
                fieles.add(hf.fuente_id)
            else:
                hf.delete()
        # Atribuir el hecho a otras fuentes de la historia que también lo respaldan.
        for f in fuentes:
            if f.pk in fieles:
                continue
            p = decidir(
                "fuente_respalda", {"afirmacion": hecho.texto, "fuente": f.texto[:4000]}
            )
            if p >= umbral:
                HechoFuente.objects.create(hecho=hecho, fuente=f, fiel=p)
                fieles.add(f.pk)
        if not fieles:
            hecho.delete()

    hechos = list(historia.hechos.order_by("orden"))
    if historia.resumen and hechos:
        p = decidir(
            "resumen_fiel",
            {"resumen": historia.resumen, "hechos": [h.texto for h in hechos]},
        )
        if p < 0.5:
            # El resumen afirma algo no verificado: lo rearmamos con hechos verificados.
            historia.resumen = " ".join(h.texto for h in hechos[:3])
            historia.save(update_fields=["resumen"])

    for prop in historia.proposiciones.filter(estado="candidata").order_by("pk"):
        repetida = proposicion_repetida(prop)
        if repetida:
            logger.info("Proposición %s repite a %s; descartada", prop.pk, repetida.pk)
            prop.estado = "descartada"
            prop.save(update_fields=["estado"])
            continue
        estado = {"proposicion": prop.texto, "contexto": historia.resumen}
        prop.calidad = decidir("calidad_proposicion", estado)
        prop.divisividad = decidir("divisividad", estado)
        prop.estado = "publicada" if prop.calidad >= UMBRAL_CALIDAD() else "descartada"
        prop.save(update_fields=["calidad", "divisividad", "estado"])


MAX_COMPARACIONES_PROPOSICION = 12


def proposiciones_fijas(historia):
    """Proposiciones que no se pueden reemplazar: tienen votos o están en una jornada."""
    return historia.proposiciones.filter(
        Q(votos__isnull=False) | Q(jornadas__isnull=False)
    ).distinct()


def proposicion_repetida(prop: Proposicion) -> Proposicion | None:
    """Devuelve una proposición publicada que plantea la misma discusión, o None.

    Compara con las publicadas de la misma historia y con las de otras
    historias recientes del mismo tema. Jev decide; la caché es simétrica."""
    misma = Proposicion.objects.filter(historia=prop.historia, estado="publicada")
    otras = Proposicion.objects.none()
    if prop.tema:
        otras = Proposicion.objects.filter(
            estado="publicada",
            tema=prop.tema,
            creada_en__gte=timezone.now() - timedelta(days=14),
        ).exclude(historia=prop.historia)
    candidatas = list(misma.exclude(pk=prop.pk).order_by("pk")) + list(
        otras.order_by("-creada_en")[:MAX_COMPARACIONES_PROPOSICION]
    )
    for otra in candidatas:
        a, b = sorted([prop.texto, otra.texto])
        if decidir("misma_proposicion", {"A": a, "B": b}) >= UMBRAL_MISMA_PROPOSICION():
            return otra
    return None


# ---------------------------------------------------------------------------
# 6. Top del día, recrawl y cambios
# ---------------------------------------------------------------------------


def con_medios_recientes(qs, prefijo="", ahora=None):
    """Anota `medios_recientes`: medios con una nota en las últimas
    VENTANA_MEDIOS_HORAS. La cobertura acumulada (n_medios) premiaba a las
    historias largas aunque hoy solo las nombre una columna (0020). Una nota
    sin fecha de publicación cuenta por cuándo la descubrimos."""
    from django.db.models import Count

    hasta = ahora or timezone.now()
    desde = hasta - timedelta(hours=VENTANA_MEDIOS_HORAS)
    f = f"{prefijo}fuentes__"
    en_ventana = Q(
        **{f"{f}publicada_en__gte": desde, f"{f}publicada_en__lte": hasta}
    ) | Q(
        **{
            f"{f}publicada_en__isnull": True,
            f"{f}descubierta_en__gte": desde,
            f"{f}descubierta_en__lte": hasta,
        }
    )
    return qs.annotate(
        medios_recientes=Count(
            f"{f}medio",
            filter=en_ventana & Q(**{f"{f}medio__tipo": "medio"}),
            distinct=True,
        )
    )


def score_historia(h: Historia, ahora=None) -> float:
    ahora = ahora or timezone.now()
    horas = max(1.0, (ahora - h.ultima_fuente_en).total_seconds() / 3600)
    div = max(
        [p.divisividad or 0 for p in h.proposiciones.filter(estado="publicada")] or [0]
    )
    return h.medios_recientes * (1 + div) / (horas**0.5)


def historias_top(n=20, horas=48):
    desde = timezone.now() - timedelta(hours=horas)
    qs = con_medios_recientes(
        Historia.objects.filter(procesada_en__isnull=False, ultima_fuente_en__gte=desde)
    )
    return sorted(qs, key=score_historia, reverse=True)[:n]


def programar_recrawls(n=20):
    """Programa recrawl de las fuentes de las historias top que no lo tengan."""
    offsets = RECRAWL_OFFSETS_HORAS()
    if not offsets:
        return 0
    total = 0
    for h in historias_top(n):
        for f in h.fuentes.filter(
            proximo_recrawl__isnull=True,
            recrawls_hechos=0,
            ultimo_snapshot__isnull=False,
        ):
            base = f.ultimo_snapshot.capturado_en
            f.proximo_recrawl = base + timedelta(hours=offsets[0])
            f.save(update_fields=["proximo_recrawl"])
            total += 1
    return total


def _diff(a: str, b: str):
    sm = difflib.SequenceMatcher(None, a.split(), b.split(), autojunk=False)
    ops = []
    wa, wb = a.split(), b.split()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            ops.append(["=", " ".join(wa[i1:i2])])
        else:
            if i2 > i1:
                ops.append(["-", " ".join(wa[i1:i2])])
            if j2 > j1:
                ops.append(["+", " ".join(wb[j1:j2])])
    return ops


def _tokens(texto: str) -> list[str]:
    return re.findall(r"\w+", texto.lower())


def _hunks(ops):
    """Agrupa las operaciones del diff en bloques de cambio. Un tramo igual de
    hasta 3 palabras entre dos cambios queda dentro del bloque (difflib parte
    un titular reemplazado por otro en las palabras que comparten)."""
    hunks, actual = [], None
    for i, (op, texto) in enumerate(ops):
        if op == "=":
            sigue = i + 1 < len(ops) and ops[i + 1][0] != "="
            if actual and sigue and len(texto.split()) <= 3:
                actual["-"].append(texto)
                actual["+"].append(texto)
                continue
            if actual:
                hunks.append(actual)
                actual = None
            continue
        actual = actual or {"-": [], "+": []}
        actual[op].append(texto)
    if actual:
        hunks.append(actual)
    return [{k: " ".join(v) for k, v in h.items()} for h in hunks]


def _es_titular(texto: str, titulares: list[set]) -> bool:
    toks = ediciones.tokens(texto)
    if not toks:
        return True
    if len(toks) < 4:
        return False
    return any(sum(t in tit for t in toks) / len(toks) >= 0.85 for tit in titulares)


def titulares_del_medio(fuente, dias=7) -> list[set]:
    """Titulares de otras notas del mismo medio en esos días: los sitios los
    muestran en bloques de «últimas noticias» que el extractor a veces incluye."""
    desde = (
        fuente.publicada_en or fuente.descubierta_en or timezone.now()
    ) - timedelta(days=dias)
    titulos = (
        Fuente.objects.filter(medio_id=fuente.medio_id, descubierta_en__gte=desde)
        .exclude(pk=fuente.pk)
        .exclude(titulo="")
        .values_list("titulo", flat=True)
    )
    return [set(ediciones.tokens(t)) for t in titulos]


def clasificar_cambio_cuerpo(antes: str, despues: str, fuente) -> str:
    """«igual», «recorte» (la nueva captura es mucho más corta: muro de pago o
    captura parcial), «completa» (la anterior era la recortada), «ruido» (solo
    cambian titulares de otras notas del medio) o «real»."""
    if " ".join(antes.split()) == " ".join(despues.split()):
        return "igual"
    ratio = len(despues) / max(1, len(antes))
    if ratio < RATIO_RECORTE():
        return "recorte"
    if ratio > 1 / RATIO_RECORTE():
        return "completa"
    hunks = _hunks(_diff(antes, despues))
    # Muro de pago: el texto se corta en una palabra seguida de «…».
    if ratio < 0.9 and any(
        re.search(r"\w…", h["+"]) and not re.search(r"\w…", h["-"]) for h in hunks
    ):
        return "recorte"
    titulares = titulares_del_medio(fuente)
    if hunks and all(
        _es_titular(h["-"], titulares) and _es_titular(h["+"], titulares) for h in hunks
    ):
        return "ruido"
    return "real"


def _siguiente_recrawl(fuente):
    offsets = RECRAWL_OFFSETS_HORAS()
    fuente.recrawls_hechos += 1
    if fuente.recrawls_hechos < len(offsets):
        primera = fuente.snapshots.order_by("capturado_en").first()
        fuente.proximo_recrawl = primera.capturado_en + timedelta(
            hours=offsets[fuente.recrawls_hechos]
        )
    else:
        fuente.proximo_recrawl = None


def recrawl(fuente: Fuente) -> Cambio | None:
    anterior = fuente.ultimo_snapshot
    if anterior is None:
        return None
    cambio = None

    status = comprobar_publicada(fuente.url)
    if status in (404, 410):
        cambio = Cambio.objects.create(
            fuente=fuente,
            antes=anterior,
            tipo="despublicada",
            titulo_antes=anterior.titulo,
            resumen="La nota ya no está disponible en el sitio del medio.",
        )
        fuente.estado = "despublicada"
        fuente.proximo_recrawl = None
        fuente.save(update_fields=["estado", "proximo_recrawl"])
        return cambio

    extractor = get_extractor()
    try:
        res = extractor.extract(fuente.url)
    except ExtractError as e:
        logger.info("Recrawl falló %s: %s", fuente.url, e)
        _siguiente_recrawl(fuente)
        fuente.save(update_fields=["recrawls_hechos", "proximo_recrawl"])
        return None
    registrar_uso(extractor.nombre, "recrawl")
    # Las dos versiones se comparan limpias: si no, un aviso nuevo del medio
    # (o uno que antes no se limpiaba) parece una edición.
    lineas = lineas_del_medio(fuente.medio, res.texto)
    res.texto = limpiar(res.texto, lineas)
    fuente.texto = limpiar(fuente.texto, lineas)

    # El último titular conocido: si una captura recortada trajo un titular
    # nuevo, el cambio quedó registrado pero la captura de referencia sigue
    # siendo la completa.
    previo = (
        fuente.cambios.exclude(tipo="despublicada").order_by("-detectado_en").first()
    )
    titulo_ref = (
        previo.titulo_despues
        if previo and previo.detectado_en > anterior.capturado_en
        else anterior.titulo
    )
    cambio_titulo = not ediciones.titulo_equivalente(titulo_ref, res.titulo)
    clase, pares = "igual", []
    if sha256(res.texto) != anterior.contenido_hash:
        clase = clasificar_cambio_cuerpo(fuente.texto, res.texto, fuente)
        if clase == "real":
            pares = ediciones.comparar(
                fuente.texto, res.texto, titulares_del_medio(fuente)
            )
            if not pares:
                clase = "estilo"
    if clase in ("completa", "estilo") or (
        clase == "igual" and res.titulo != anterior.titulo
    ):
        # Captura más completa que la anterior, o solo cambios de estilo:
        # guardamos la versión nueva sin registrar un cambio.
        nuevo = guardar_snapshot(fuente, res)
        fuente.ultimo_snapshot = nuevo
        fuente.texto = res.texto
    elif clase in ("recorte", "ruido"):
        logger.info("Recrawl %s: captura %s, no es un cambio", fuente.url, clase)
    if cambio_titulo or pares:
        cambio = registrar_cambio(
            fuente,
            anterior,
            res,
            titulo_ref,
            cambio_titulo,
            pares,
            recorte=clase == "recorte",
        )

    _siguiente_recrawl(fuente)
    fuente.save()
    return cambio


def registrar_cambio(
    fuente, anterior, res, titulo_antes, cambio_titulo, pares, recorte=False
) -> Cambio | None:
    """Guarda la captura nueva y el cambio, salvo que sea el mismo que ya
    registramos para esta nota. Todo o nada: si Jev falla no queda un cambio
    sin clasificar, y el próximo tick lo reintenta."""
    previo = (
        fuente.cambios.exclude(tipo="despublicada").order_by("-detectado_en").first()
    )
    if (
        previo
        and previo.clase
        and previo.oraciones == pares
        and previo.titulo_despues == res.titulo
    ):
        logger.info("Recrawl %s: el mismo cambio ya está registrado", fuente.url)
        return None
    with transaction.atomic():
        nuevo = fuente.snapshots.filter(
            contenido_hash=sha256(res.texto),
            titulo=res.titulo[:500],
            capturado_en__gt=anterior.capturado_en,
        ).first()
        nuevo = nuevo or guardar_snapshot(fuente, res)
        cambio = Cambio.objects.create(
            fuente=fuente,
            antes=anterior,
            despues=nuevo,
            tipo="titulo" if cambio_titulo else "cuerpo",
            titulo_antes=titulo_antes,
            titulo_despues=res.titulo,
            oraciones=pares,
            diff=_diff(fuente.texto, res.texto)
            if pares
            else _diff(titulo_antes, res.titulo),
        )
        analizar_cambio(cambio)
    # Una captura recortada no pasa a ser la referencia: la nota conserva la
    # completa y su texto.
    if not recorte:
        fuente.ultimo_snapshot = nuevo
        fuente.texto = res.texto
    return cambio


def analizar_cambio(cambio: Cambio):
    """Jev dice qué tipo de edición es; `cambia_sentido` queda como la
    probabilidad de que no sea menor."""
    estado = {"oraciones": cambio.oraciones[:12]}
    if cambio.tipo == "titulo":
        estado["titulo_antes"] = cambio.titulo_antes
        estado["titulo_despues"] = cambio.titulo_despues
    probs = elegir("tipo_de_cambio", estado)
    cambio.clase = max(probs, key=probs.get)
    cambio.cambia_sentido = round(1 - probs.get("menor", 0), 3)
    if cambio.tipo == "titulo":
        cambio.resumen = (
            f"Título cambiado: «{cambio.titulo_antes}» → «{cambio.titulo_despues}»"[
                :300
            ]
        )
    else:
        n = len(cambio.oraciones)
        cambio.resumen = (
            f"{n} oración{'es' if n != 1 else ''} editada{'s' if n != 1 else ''}."
        )
    cambio.save(update_fields=["clase", "cambia_sentido", "resumen"])


def fusionar_duplicadas() -> int:
    """Fusiona historias abiertas que resultan ser el mismo hecho (p.ej. notas
    que llegaron antes de que existiera la otra). La más nueva se absorbe en
    la más vieja, salvo que sus proposiciones ya tengan votos o estén en una
    jornada (no perdemos votos). Se comparan las notas ancla."""
    abiertas = list(
        Historia.objects.filter(estado="abierta", ancla__isnull=False)
        .select_related("ancla")
        .order_by("pk")
    )
    absorbidas, fusiones = set(), 0
    for i, vieja in enumerate(abiertas):
        if vieja.pk in absorbidas or _ancla_emb(vieja) is None:
            continue
        for nueva in abiertas[i + 1 :]:
            if nueva.pk in absorbidas or _ancla_emb(nueva) is None:
                continue
            if coseno(_ancla_emb(vieja), _ancla_emb(nueva)) < SIM_DUDA():
                continue
            if nueva.proposiciones.filter(
                Q(votos__isnull=False) | Q(jornadas__isnull=False)
            ).exists():
                continue
            if mismo_hecho(vieja.ancla, nueva.ancla) < 0.5:
                continue
            with transaction.atomic():
                nueva.fuentes.update(historia=vieja, estado="extraida")
                vieja.ultima_fuente_en = max(
                    vieja.ultima_fuente_en, nueva.ultima_fuente_en
                )
                if (nueva.ancla.publicada_en or nueva.primera_fuente_en) < (
                    vieja.ancla.publicada_en or vieja.primera_fuente_en
                ):
                    vieja.ancla = nueva.ancla
                    vieja.primera_fuente_en = nueva.primera_fuente_en
                    # Cambió la nota que define la historia: el próximo
                    # proceso la reescribe aunque estuviera asentada.
                    vieja.procesada_en = None
                vieja.recalcular_n_medios()
                vieja.save()
                nueva.delete()
            absorbidas.add(nueva.pk)
            fusiones += 1
    return fusiones


def cerrar_historias():
    ahora = timezone.now()
    limite = ahora - timedelta(hours=VENTANA_HISTORIA_HORAS)
    tope_vida = ahora - timedelta(hours=MAX_VIDA_HISTORIA_HORAS())
    return (
        Historia.objects.filter(estado="abierta")
        .filter(
            Q(ultima_fuente_en__lt=limite)
            | (Q(primera_fuente_en__lt=tope_vida) & Q(creada_en__lt=tope_vida))
        )
        .update(estado="cerrada")
    )
