"""Saca las fuentes que entraron antes de que su sección se excluyera (p.ej.
notas de humor tomadas como reales). Reprocesa sus historias con las fuentes
que quedan (una llamada al LLM cada una), u oculta las que se quedan sin
fuentes, y borra las entidades de esas historias que quedan sin hechos,
proposiciones ni tonos. Sin --aplicar solo lista lo que haría."""

from django.core.management.base import BaseCommand

from archivo.models import Fuente
from archivo.pipeline import (
    en_seccion_excluida,
    entidades_de,
    entidades_huerfanas,
    rehacer_historia,
    sacar_fuente,
)
from core.models import Entidad


class Command(BaseCommand):
    help = "Saca las fuentes de secciones excluidas y rehace sus historias"

    def add_arguments(self, parser):
        parser.add_argument("--aplicar", action="store_true", help="Guardar los cambios")

    def handle(self, *args, aplicar=False, **opts):
        fuentes = [
            f
            for f in Fuente.objects.exclude(estado="descartada").select_related("medio", "historia")
            if en_seccion_excluida(f)
        ]
        historias = {f.historia.pk: f.historia for f in fuentes if f.historia}
        candidatas = entidades_de(list(historias), fuentes)
        for f in fuentes:
            h = f.historia
            self.stdout.write(f"#{f.pk} {f.url}" + (f"\n    historia {h.pk}: {h.titulo}" if h else ""))
            if aplicar:
                sacar_fuente(f, "sección excluida")
        verbo = "Sacadas" if aplicar else "Se sacarían"
        self.stdout.write(self.style.SUCCESS(f"{verbo}: {len(fuentes)} fuentes, {len(historias)} historias"))
        if not aplicar:
            for e in Entidad.objects.filter(pk__in=candidatas).order_by("nombre"):
                self.stdout.write(f"entidad a revisar: {e.pk} {e.nombre}")
            self.stdout.write(f"{len(candidatas)} entidades se borran si quedan sin hechos, proposiciones ni tonos")
            return
        for h in historias.values():
            self.stdout.write(f"historia {h.pk}: {rehacer_historia(h)}")
        huerfanas = entidades_huerfanas(candidatas)
        for e in huerfanas:
            self.stdout.write(f"entidad borrada: {e.pk} {e.nombre}")
        huerfanas.delete()
