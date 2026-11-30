"""Revisa las notas editadas ya registradas con las reglas actuales.

Vuelve a comparar las dos capturas de cada cambio oración por oración
(archivo/ediciones.py). Borra los que no son ediciones: capturas recortadas,
bloques de titulares de otras notas, cambios de estilo o titulares que solo
perdieron el «En vivo». A los que quedan les guarda las oraciones editadas y,
si no tienen, pide a Jev el tipo de cambio. En los recortes, la nota vuelve a
tener el texto completo. Sin --aplicar solo muestra lo que haría (y no llama
a Jev).
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from archivo import ediciones
from archivo.limpieza import limpiar
from archivo.models import Cambio
from archivo.pipeline import _diff, analizar_cambio, clasificar_cambio_cuerpo, titulares_del_medio
from archivo.providers.extract import limpiar_html
from archivo.providers.storage import get_storage


def textos(diff):
    antes = " ".join(t for op, t in diff if op in ("=", "-"))
    despues = " ".join(t for op, t in diff if op in ("=", "+"))
    return antes, despues


def texto_de(snapshot, url, lineas) -> str | None:
    """El texto de una captura, sacado de nuevo del HTML guardado y limpio
    como lo compara el recrawl. None si no se puede leer."""
    try:
        html = get_storage().get(snapshot.storage_key).decode("utf-8", "replace")
    except Exception:
        return None
    return limpiar(limpiar_html(url, html)["texto"], lineas) or None


class Command(BaseCommand):
    help = "Revisa las notas editadas con la comparación por oración"

    def add_arguments(self, parser):
        parser.add_argument("--aplicar", action="store_true", help="Guardar los cambios")
        parser.add_argument("--reclasificar", action="store_true", help="Volver a pedir el tipo a Jev aunque ya tenga")

    def handle(self, *args, aplicar=False, reclasificar=False, **opts):
        conteo = {}
        qs = Cambio.objects.exclude(tipo="despublicada").select_related("fuente__medio", "antes", "despues")
        for c in qs.order_by("pk"):
            f = c.fuente
            lineas = set(f.medio.lineas_repetidas or [])
            antes = despues = None
            if c.tipo == "cuerpo" or c.diff:
                if c.despues_id:
                    antes, despues = texto_de(c.antes, f.url, lineas), texto_de(c.despues, f.url, lineas)
                if not antes or not despues:
                    # Sin las capturas, el diff guardado (pierde los saltos de línea).
                    antes, despues = textos(c.diff) if c.tipo == "cuerpo" else ("", "")
            clase_cuerpo = clasificar_cambio_cuerpo(antes, despues, f) if antes and despues else "igual"
            pares = []
            if clase_cuerpo == "real":
                pares = ediciones.comparar(antes, despues, titulares_del_medio(f))
            titulo = not ediciones.titulo_equivalente(c.titulo_antes, c.titulo_despues)

            if not pares and not titulo:
                motivo = clase_cuerpo if clase_cuerpo in ("recorte", "completa", "ruido") else "estilo"
                conteo[motivo] = conteo.get(motivo, 0) + 1
                self.stdout.write(f"#{c.pk} {f.medio.nombre}: borrar ({motivo}) · {f.titulo[:80]}")
                if aplicar:
                    with transaction.atomic():
                        if clase_cuerpo == "recorte" and f.ultimo_snapshot_id == c.despues_id:
                            f.texto = antes
                            f.ultimo_snapshot_id = c.antes_id
                            f.save(update_fields=["texto", "ultimo_snapshot"])
                        c.delete()
                continue

            conteo["queda"] = conteo.get("queda", 0) + 1
            self.stdout.write(f"#{c.pk} {f.medio.nombre}: queda · {len(pares)} oraciones{' + titular' if titulo else ''} · {f.titulo[:70]}")
            if not aplicar:
                continue
            c.oraciones = pares
            c.tipo = "titulo" if titulo else "cuerpo"
            if pares:
                c.diff = _diff(antes, despues)
            c.save(update_fields=["oraciones", "tipo", "diff"])
            if reclasificar or not c.clase:
                analizar_cambio(c)
                self.stdout.write(f"    → {c.clase} ({c.cambia_sentido})")

        verbo = "Hecho" if aplicar else "Haría"
        self.stdout.write(self.style.SUCCESS(f"{verbo}: {conteo}"))
