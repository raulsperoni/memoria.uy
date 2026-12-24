"""Historias con ancla, que se asientan, y frases con su propio contexto (0020)."""

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from archivo import pipeline
from archivo.models import Decision, Fuente, HechoFuente, Historia, Medio, Proposicion

from .test_pipeline import TEXTO_PRAXIS, _extraida, _historia_procesada, fakes, medios  # noqa: F401


def _nota(medio, path, titulo, emb, horas=0, historia=None):
    return Fuente.objects.create(
        medio=medio,
        url=f"https://{medio.dominio}{path}",
        titulo=titulo,
        texto=f"{titulo}. " * 10,
        estado="extraida",
        embedding=emb,
        historia=historia,
        publicada_en=timezone.now() - timedelta(hours=horas),
    )


def _norm(v):
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


A = _norm([1, 0, 0])
B = _norm([0.6, 0.8, 0])  # 0.60 de A: zona de duda
C = _norm([0, 1, 0])  # 0.80 de B, 0 de A


def test_una_nota_no_arrastra_la_historia_a_otro_tema(fakes, medios):
    _, dec = fakes
    a, b = medios
    dec.respuestas["mismo_hecho"] = 0.9
    fa = _nota(a, "/a", "Roqueta electa en el BPS", A)
    fb = _nota(b, "/b", "Orsi sobre Roqueta y sus ministros", B)
    fc = _nota(a, "/c", "Lustemberg y la censura", C)
    h = pipeline.agrupar(fa)
    assert h.ancla_id == fa.pk
    assert pipeline.agrupar(fb).pk == h.pk
    # Antes C se comparaba con B (la última) y entraba.
    assert pipeline.agrupar(fc).pk != h.pk
    # Jev comparó B con la ancla, no con otra nota.
    pregunta, estado = next(x for x in dec.llamadas if x[0] == "mismo_hecho")
    assert estado["A"]["titulo"] == fa.titulo


def test_fusion_compara_anclas_y_conserva_la_mas_vieja(fakes, medios):
    _, dec = fakes
    a, b = medios
    dec.respuestas["mismo_hecho"] = 0.9
    dec.respuestas["vale_historia"] = 0.9
    vieja = _nota(a, "/v", "Primera nota", A, horas=5)
    nueva = _nota(b, "/n", "Segunda nota", B, horas=1)
    h2 = pipeline.agrupar(nueva)
    dec.respuestas["mismo_hecho"] = 0.1  # se crearon separadas
    h1 = pipeline.agrupar(vieja)
    assert h1.pk != h2.pk
    Decision.objects.all().delete()  # la caché de Jev guardó el «no»
    dec.respuestas["mismo_hecho"] = 0.9
    assert pipeline.fusionar_duplicadas() == 1
    queda = Historia.objects.get()
    assert queda.ancla_id == vieja.pk and queda.fuentes.count() == 2


def test_historia_asentada_solo_suma_procedencia(fakes, medios):
    ext, dec = fakes
    a, b = medios
    h = _historia_procesada(ext, medios)
    titulo, hechos = h.titulo, list(h.hechos.values_list("texto", flat=True))
    hace = timezone.now() - timedelta(hours=30)
    Historia.objects.filter(pk=h.pk).update(primera_fuente_en=hace, creada_en=hace)
    h.refresh_from_db()
    tercera = Medio.objects.create(nombre="Diario C", slug="c", dominio="c.uy")
    nueva = _nota(
        tercera, "/x", "Otra nota del mismo hecho", h.ancla.embedding, historia=h
    )

    assert pipeline.procesar_historia(h)
    h.refresh_from_db()
    assert h.titulo == titulo
    assert list(h.hechos.values_list("texto", flat=True)) == hechos
    assert HechoFuente.objects.filter(fuente=nueva).exists()
    assert h.n_medios == 3
    nueva.refresh_from_db()
    assert nueva.estado == "procesada"


def test_historia_nueva_elige_las_notas_mas_cercanas_a_la_ancla(fakes, medios):
    a, b = medios
    h = Historia.objects.create()
    ancla = _nota(a, "/a", "Ancla", A, historia=h)
    h.ancla = ancla
    h.save()
    _nota(b, "/lejos", "Columna larga sobre otra cosa " * 20, C, historia=h)
    cerca = _nota(b, "/cerca", "Misma noticia", B, historia=h)
    h.refresh_from_db()
    elegidas = pipeline.elegir_fuentes(h, list(h.fuentes.all()))
    assert [f.pk for f in elegidas] == [ancla.pk, cerca.pk]


def test_la_frase_guarda_su_contexto_y_sobrevive_al_reproceso(fakes, medios):
    from juego.models import VotoProposicion

    ext, dec = fakes
    h = _historia_procesada(ext, medios)
    frase = h.proposiciones.get(estado="publicada")
    assert frase.contexto["titulo"] == h.titulo
    assert frase.contexto["hechos"] and frase.contexto["hechos"][0]["medios"]
    guardado = frase.contexto
    VotoProposicion.objects.create(
        proposicion=frase, opinion="acuerdo", session_key="x"
    )

    Historia.objects.filter(pk=h.pk).update(titulo="Otro título")
    h.refresh_from_db()
    pipeline.rehacer_historia(h)
    frase.refresh_from_db()
    assert frase.contexto == guardado and frase.estado == "publicada"


def test_frase_sin_hechos_no_se_publica(fakes, medios):
    ext, dec = fakes
    a, b = medios
    from archivo.llm import FakeProcesador, set_procesador

    set_procesador(
        FakeProcesador(
            {
                "titulo": "T",
                "resumen": "R",
                "categoria": "politica",
                "hechos": [{"texto": "Algo pasó", "fuentes": [0], "citas": ["x"]}],
                "proposiciones": [
                    {"texto": "Una frase sin hechos", "hechos": [], "tema": "general"}
                ],
                "entidades": [],
            }
        )
    )
    f1 = _extraida(
        ext, a, "/p/1", "Sánchez se reunió con ediles por Praxis", TEXTO_PRAXIS
    )
    f2 = _extraida(ext, b, "/p/2", "Sánchez y ediles hablaron de Praxis", TEXTO_PRAXIS)
    h = pipeline.agrupar(f1)
    pipeline.agrupar(f2)
    h.refresh_from_db()
    pipeline.procesar_historia(h)
    assert Proposicion.objects.get(historia=h).estado == "descartada"


def test_ranking_cuenta_medios_recientes(fakes, medios):
    a, b = medios
    otros = [
        Medio.objects.create(nombre=f"M{i}", slug=f"m{i}", dominio=f"m{i}.uy")
        for i in range(3)
    ]
    larga = Historia.objects.create(
        titulo="Larga", slug="larga", procesada_en=timezone.now()
    )
    for i, m in enumerate([a, b, *otros]):
        _nota(m, f"/l{i}", "vieja", A, horas=24 * 6, historia=larga)
    _nota(a, "/l-hoy", "columna de hoy", A, horas=1, historia=larga)
    larga.recalcular_n_medios()
    larga.save()
    nueva = Historia.objects.create(
        titulo="Nueva", slug="nueva", procesada_en=timezone.now()
    )
    _nota(a, "/n1", "hoy", B, horas=3, historia=nueva)
    _nota(b, "/n2", "hoy", B, horas=3, historia=nueva)
    nueva.recalcular_n_medios()
    nueva.save()
    assert larga.n_medios == 5
    assert [h.pk for h in pipeline.historias_top()] == [nueva.pk, larga.pk]


def test_separar_historias_saca_la_nota_de_otro_hecho(fakes, medios):
    _, dec = fakes
    a, b = medios
    dec.respuestas["mismo_hecho"] = lambda e: (
        0.9 if "Roqueta" in e["B"]["titulo"] else 0.1
    )
    h = Historia.objects.create(
        titulo="Roqueta", primera_fuente_en=timezone.now() - timedelta(hours=40)
    )
    ancla = _nota(a, "/a", "Roqueta electa en el BPS", A, horas=40, historia=h)
    h.ancla = ancla
    h.save()
    _nota(b, "/b", "Orsi sobre Roqueta", B, horas=30, historia=h)
    otra = _nota(a, "/c", "Lustemberg y la censura", C, horas=20, historia=h)

    out = StringIO()
    call_command("separar_historias", stdout=out)
    assert "Lustemberg" in out.getvalue() and "Salen 1" in out.getvalue()
    assert (
        Fuente.objects.get(pk=otra.pk).historia_id == h.pk
    )  # sin --aplicar no cambia nada

    call_command("separar_historias", "--aplicar", stdout=StringIO())
    otra.refresh_from_db()
    assert otra.historia_id not in (None, h.pk)
    assert otra.historia.ancla_id == otra.pk
    assert h.fuentes.count() == 2


def test_separar_no_deja_notas_sin_historia(fakes, medios, monkeypatch):
    _, dec = fakes
    a, b = medios
    dec.respuestas["mismo_hecho"] = 0.1
    h = Historia.objects.create(
        titulo="Roqueta", primera_fuente_en=timezone.now() - timedelta(hours=40)
    )
    ancla = _nota(a, "/a", "Roqueta electa en el BPS", A, horas=40, historia=h)
    h.ancla = ancla
    h.save()
    bajada = _nota(b, "/b", "Nota que el medio bajó", B, horas=30, historia=h)
    Fuente.objects.filter(pk=bajada.pk).update(estado="despublicada")
    rompe = _nota(a, "/c", "Lustemberg y la censura", B, horas=20, historia=h)

    def falla(*args, **kwargs):
        raise RuntimeError("Jev caído")

    monkeypatch.setattr(pipeline, "agrupar", falla)
    monkeypatch.setattr(pipeline, "rehacer_historia", lambda h: "no se llamó")
    out = StringIO()
    call_command("separar_historias", "--aplicar", stdout=out)
    assert "Nota que el medio bajó" not in out.getvalue()  # despublicada: no se evalúa
    assert "se queda en" in out.getvalue()
    for f in (bajada, rompe):
        f.refresh_from_db()
        assert f.historia_id == h.pk


def test_separar_ignora_historias_con_ancla_sin_embedding(fakes, medios):
    a, b = medios
    h = Historia.objects.create(titulo="Sin embeddings")
    ancla = _nota(a, "/a", "Ancla", [], historia=h)
    h.ancla = ancla
    h.save()
    _nota(b, "/b", "Otra", B, historia=h)
    out = StringIO()
    call_command("separar_historias", "--aplicar", stdout=out)
    assert "Salen 0" in out.getvalue()
    assert h.fuentes.count() == 2


def test_nota_tardia_no_nace_asentada(fakes, medios):
    a, _ = medios
    h = Historia.objects.create(
        primera_fuente_en=timezone.now() - timedelta(hours=30),
        procesada_en=timezone.now(),
    )
    assert not pipeline.asentada(h)
    Historia.objects.filter(pk=h.pk).update(
        creada_en=timezone.now() - timedelta(hours=25)
    )
    h.refresh_from_db()
    assert pipeline.asentada(h)


def test_fusion_con_ancla_mas_vieja_reescribe_la_historia(fakes, medios):
    _, dec = fakes
    a, b = medios
    dec.respuestas["mismo_hecho"] = 0.1
    nueva = _nota(b, "/n", "Segunda nota", B, horas=1)
    h_vieja = pipeline.agrupar(nueva)
    Historia.objects.filter(pk=h_vieja.pk).update(procesada_en=timezone.now())
    tardia = _nota(a, "/v", "Primera nota, llegó tarde", A, horas=5)
    pipeline.agrupar(tardia)
    Decision.objects.all().delete()
    dec.respuestas["mismo_hecho"] = 0.9
    assert pipeline.fusionar_duplicadas() == 1
    queda = Historia.objects.get()
    assert queda.ancla_id == tardia.pk and queda.procesada_en is None


def test_nota_sin_fecha_cuenta_por_cuando_se_descubrio(fakes, medios):
    a, _ = medios
    h = Historia.objects.create(
        titulo="Sin fecha", slug="sin-fecha", procesada_en=timezone.now()
    )
    f = _nota(a, "/s", "sin fecha", A, historia=h)
    Fuente.objects.filter(pk=f.pk).update(publicada_en=None)
    assert pipeline.historias_top()[0].medios_recientes == 1


def test_historia_asentada_confirma_con_jev_y_fecha_aunque_coseno_sea_alto(
    fakes, medios
):
    _, dec = fakes
    a, b = medios
    hace = timezone.now() - timedelta(hours=30)
    h = Historia.objects.create(
        titulo="Inumet alerta naranja",
        primera_fuente_en=hace,
        ultima_fuente_en=timezone.now() - timedelta(hours=2),
        procesada_en=hace,
        estado="abierta",
    )
    Historia.objects.filter(pk=h.pk).update(creada_en=hace)
    h.refresh_from_db()
    ancla = _nota(
        a, "/alerta-1", "Inumet elevó a naranja la advertencia", A, horas=30, historia=h
    )
    h.ancla = ancla
    h.save()
    nueva_alerta = _nota(
        b, "/alerta-2", "Inumet actualizó la advertencia naranja", A, horas=1
    )

    dec.respuestas["mismo_hecho"] = 0.1
    h_nueva = pipeline.agrupar(nueva_alerta)
    assert h_nueva.pk != h.pk
    pregunta, estado = next(x for x in dec.llamadas if x[0] == "mismo_hecho")
    assert "fecha" in estado["A"] and "fecha" in estado["B"]


def test_cerrar_historias_cierra_por_vida_maxima(fakes, medios):
    a, _ = medios
    hace_8d = timezone.now() - timedelta(days=8)
    h = Historia.objects.create(
        titulo="Tormenta eterna",
        primera_fuente_en=hace_8d,
        ultima_fuente_en=timezone.now() - timedelta(hours=1),
        estado="abierta",
    )
    Historia.objects.filter(pk=h.pk).update(creada_en=hace_8d)
    f = _nota(a, "/nueva", "Alerta de hoy", A, horas=1)
    assert h.pk not in list(
        pipeline._candidatas_agrupar(f, False).values_list("pk", flat=True)
    )
    assert pipeline.cerrar_historias() == 1
    h.refresh_from_db()
    assert h.estado == "cerrada"
