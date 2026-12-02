"""Separa las notas que entraron a una historia sin contar su mismo hecho
(antes de 0020 se comparaba cada nota con la última, no con la primera, y las
historias se corrían de tema). Revisa cada nota contra la ancla con la misma
regla que agrupar(); las que no pertenecen se reagrupan entre las historias de
su época o abren una propia. Después rehace, con el LLM, cada historia que
perdió o ganó notas. Las frases con votos o jornada se quedan donde están.
Sin --aplicar solo lista lo que haría (las respuestas de Jev quedan en caché)."""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Count
from django.utils import timezone

from archivo import pipeline
from archivo.models import HechoFuente, Historia


def _corto(t, n=75):
    t = t or ""
    return t if len(t) <= n else t[: n - 1] + "…"


class Command(BaseCommand):
    help = "Saca de cada historia las notas que no cuentan el hecho de su ancla"

    def add_arguments(self, parser):
        parser.add_argument("--dias", type=int, default=30, help="Historias con notas en estos días")
        parser.add_argument("--historia", type=int, action="append", help="Solo estas historias")
        parser.add_argument("--aplicar", action="store_true", help="Guardar los cambios")

    def handle(self, *args, dias=30, historia=None, aplicar=False, **opts):
        w = self.stdout.write
        qs = Historia.objects.filter(ancla__isnull=False).select_related("ancla")
        if historia:
            qs = qs.filter(pk__in=historia)
        else:
            qs = qs.filter(ultima_fuente_en__gte=timezone.now() - timedelta(days=dias))
        qs = qs.annotate(n=Count("fuentes")).filter(n__gt=1).order_by("pk")

        salen = []
        for h in qs:
            fuera = [
                f
                for f in h.fuentes.exclude(pk=h.ancla_id).exclude(estado="descartada").order_by("publicada_en")
                if not pipeline.pertenece(f, h)
            ]
            if not fuera:
                continue
            w(f"h{h.pk} «{_corto(h.titulo, 60)}»: salen {len(fuera)} de {h.n}")
            w(f"    ancla: {_corto(h.ancla.titulo)}")
            for f in fuera:
                w(f"    − {_corto(f.titulo)}")
            salen += fuera
        w(f"\nSalen {len(salen)} notas de su historia.")
        if not aplicar:
            w("Sin --aplicar no se guardó nada.")
            return

        tocadas = {f.historia_id for f in salen}
        for f in salen:
            HechoFuente.objects.filter(fuente=f).delete()
            f.historia = None
            f.save(update_fields=["historia"])
        for f in sorted(salen, key=lambda f: f.publicada_en or f.descubierta_en):
            nueva = pipeline.agrupar(f, reagrupar=True)
            if nueva:
                tocadas.add(nueva.pk)
                w(f"  «{_corto(f.titulo, 60)}» → h{nueva.pk}")
        for h in Historia.objects.filter(pk__in=tocadas).order_by("pk"):
            w(f"historia {h.pk}: {pipeline.rehacer_historia(h)}")
