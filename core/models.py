"""Modelos compartidos. El archivo y el juego viven en sus propias apps."""

from django.db import models


def normalize_entity_name(name: str) -> str:
    """
    Normalize entity name for deduplication.
    - Lowercase
    - Remove accents/diacritics
    - Strip whitespace
    """
    import unicodedata
    # Normalize unicode, decompose accents, remove combining chars
    nfkd = unicodedata.normalize('NFKD', name)
    ascii_name = ''.join(c for c in nfkd if not unicodedata.combining(c))
    return ascii_name.lower().strip()


class Entidad(models.Model):
    """
    Persona, organización o lugar que aparece en los hechos del archivo
    (archivo.Hecho.entidades, archivo.Proposicion.entidades).
    """
    nombre = models.CharField(max_length=255)
    normalized_name = models.CharField(
        max_length=255,
        blank=True,
        db_index=True,
        help_text="Normalized name for deduplication (lowercase, no accents)"
    )
    tipo = models.CharField(
        max_length=100,
        choices=[
            ("persona", "Persona"),
            ("organizacion", "Organización"),
            ("lugar", "Lugar"),
            ("otro", "Otro"),
        ],
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['normalized_name', 'tipo'],
                name='unique_normalized_entity'
            )
        ]

    def save(self, *args, **kwargs):
        self.normalized_name = normalize_entity_name(self.nombre)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nombre


class TareaCorrida(models.Model):
    """Última corrida de cada tarea de `manage.py tick`."""

    nombre = models.CharField(max_length=50, primary_key=True)
    ultima = models.DateTimeField()

    def __str__(self):
        return f"{self.nombre} @ {self.ultima:%Y-%m-%d %H:%M}"


class UsoDiario(models.Model):
    """Personas por día, solo totales (docs/decisiones/0023). Ver core/uso.py."""

    fecha = models.DateField(primary_key=True)
    personas = models.PositiveIntegerField(default=0)
    vuelven = models.PositiveIntegerField(default=0, help_text="De esas personas, las que ya habían entrado otro día")

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "uso diario"
        verbose_name_plural = "uso diario"

    def __str__(self):
        return f"{self.fecha}: {self.personas} personas, {self.vuelven} vuelven"
