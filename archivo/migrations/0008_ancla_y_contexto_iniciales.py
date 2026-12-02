"""Ancla de cada historia (su nota más vieja con embedding) y contexto de las
frases publicadas que todavía tienen sus hechos (docs/decisiones/0020)."""

from django.db import migrations


def llenar(apps, schema_editor):
    Historia = apps.get_model("archivo", "Historia")
    Fuente = apps.get_model("archivo", "Fuente")
    Proposicion = apps.get_model("archivo", "Proposicion")
    HechoFuente = apps.get_model("archivo", "HechoFuente")

    for h in Historia.objects.filter(ancla__isnull=True).iterator():
        fuentes = Fuente.objects.filter(historia=h).order_by("publicada_en", "descubierta_en")
        ancla = fuentes.exclude(embedding=[]).first() or fuentes.first()
        if ancla:
            Historia.objects.filter(pk=h.pk).update(ancla=ancla)

    for p in Proposicion.objects.filter(estado="publicada").select_related("historia").iterator():
        hechos = list(p.hechos.filter(oculto=False).order_by("orden"))
        if not hechos:
            continue
        medios = {}
        for hf in HechoFuente.objects.filter(hecho__in=hechos).select_related("fuente__medio"):
            medios.setdefault(hf.hecho_id, {})[hf.fuente.medio.nombre] = None
        p.contexto = {
            "titulo": p.historia.titulo,
            "hechos": [
                {"texto": h.texto, "disputado": h.disputado, "medios": list(medios.get(h.pk, {}))}
                for h in hechos
            ],
        }
        p.save(update_fields=["contexto"])


class Migration(migrations.Migration):
    dependencies = [("archivo", "0007_historia_ancla")]

    operations = [migrations.RunPython(llenar, migrations.RunPython.noop)]
