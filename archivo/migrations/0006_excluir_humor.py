from django.db import migrations


def agregar(apps, schema_editor):
    Medio = apps.get_model("archivo", "Medio")
    for m in Medio.objects.exclude(tipo="oficial"):
        if "/humor" not in m.secciones_excluidas:
            m.secciones_excluidas = [*m.secciones_excluidas, "/humor"]
            m.save(update_fields=["secciones_excluidas"])


def quitar(apps, schema_editor):
    Medio = apps.get_model("archivo", "Medio")
    for m in Medio.objects.all():
        if "/humor" in m.secciones_excluidas:
            m.secciones_excluidas = [s for s in m.secciones_excluidas if s != "/humor"]
            m.save(update_fields=["secciones_excluidas"])


class Migration(migrations.Migration):

    dependencies = [
        ("archivo", "0005_cambio_clase_oraciones"),
    ]

    operations = [migrations.RunPython(agregar, quitar)]
