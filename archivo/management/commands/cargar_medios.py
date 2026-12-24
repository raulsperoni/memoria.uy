from django.core.management.base import BaseCommand

from archivo.medios_iniciales import EXCLUIDAS_COMUNES, MEDIOS
from archivo.models import Medio


class Command(BaseCommand):
    help = "Crea/actualiza los medios iniciales (no pisa feeds ya cargados)."

    def handle(self, *args, **opts):
        for m in MEDIOS:
            datos = dict(m)
            datos.setdefault("secciones_excluidas", EXCLUIDAS_COMUNES)
            obj, creado = Medio.objects.get_or_create(
                dominio=datos["dominio"], defaults=datos
            )
            actualizado = False
            if not creado and not obj.rss_urls and not obj.sitemap_urls:
                if datos.get("rss_urls") or datos.get("sitemap_urls"):
                    obj.rss_urls = datos.get("rss_urls", [])
                    obj.sitemap_urls = datos.get("sitemap_urls", [])
                    obj.save(update_fields=["rss_urls", "sitemap_urls"])
                    actualizado = True
            marca = "+" if creado else ("~" if actualizado else "=")
            self.stdout.write(f"{marca} {obj.nombre}")
