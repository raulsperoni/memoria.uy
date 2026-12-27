"""Uso humano por día: solo totales, sin IP ni identificador (decisión 0023).

El navegador avisa una vez por día, recién cuando alguien toca, hace clic, usa
la rueda o el teclado (`base.html`). «Vuelve» lo sabe el propio navegador: guarda
la fecha de su última visita y manda solo sí o no. Los que juegan y terminan
salen de los votos."""

import re
from collections import defaultdict
from datetime import timedelta

from django.db.models import Count, F
from django.http import HttpResponse, HttpResponseBadRequest
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from .models import UsoDiario

BOT = re.compile(r"bot|crawl|spider|headless|externalhit|webindexer", re.I)


def contar(vuelve: bool, fecha=None):
    fecha = fecha or timezone.localdate()
    UsoDiario.objects.get_or_create(fecha=fecha)
    UsoDiario.objects.filter(fecha=fecha).update(
        personas=F("personas") + 1, vuelven=F("vuelven") + (1 if vuelve else 0)
    )


# Sin token CSRF: la página que avisa se cachea igual para todos y esto no toca
# datos de nadie, solo suma uno. El límite es alto porque en el celular mucha
# gente comparte IP.
@csrf_exempt
@require_POST
@ratelimit(key="core.ratelimit.clave", rate="60/h", method="POST", block=True)
def registrar(request):
    vuelve = request.POST.get("vuelve")
    if vuelve not in ("0", "1"):
        return HttpResponseBadRequest("falta vuelve")
    ajeno = request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
    ua = request.headers.get("User-Agent", "")
    if not (ajeno or not ua or BOT.search(ua) or request.user.is_staff):
        contar(vuelve == "1")
    return HttpResponse(status=204)


def ultimos_dias(n=7, hasta=None):
    """Una fila por día, del más nuevo al más viejo, terminando ayer (el último
    día completo). `personas` es None si ese día no se midió."""
    from juego.models import VotoProposicion

    hasta = hasta or timezone.localdate() - timedelta(days=1)
    desde = hasta - timedelta(days=n - 1)
    medidos = {u.fecha: u for u in UsoDiario.objects.filter(fecha__range=(desde, hasta))}
    juegan, terminan = defaultdict(int), defaultdict(int)
    votantes = (
        VotoProposicion.objects.filter(jornada__fecha__range=(desde, hasta))
        .exclude(usuario__is_staff=True)
        .values("jornada__fecha", "usuario", "session_key")
        .annotate(votos=Count("pk", distinct=True), frases=Count("jornada__items", distinct=True))
        .order_by()
    )
    for v in votantes:
        juegan[v["jornada__fecha"]] += 1
        terminan[v["jornada__fecha"]] += v["votos"] >= v["frases"]
    filas = []
    for i in range(n):
        d = hasta - timedelta(days=i)
        u = medidos.get(d)
        filas.append({
            "fecha": d,
            "personas": u.personas if u else None,
            "vuelven": u.vuelven if u else None,
            "juegan": juegan[d],
            "terminan": terminan[d],
        })
    return filas


COLUMNAS = ["personas", "vuelven", "juegan", "terminan"]


def _valor(v):
    return "—" if v is None else str(v)


def lineas_texto(filas):
    out = ["", "Uso humano (últimos 7 días completos):"]
    for f in filas:
        out.append(f"  {f['fecha']:%d/%m}: " + " · ".join(f"{c} {_valor(f[c])}" for c in COLUMNAS))
    return out


def lineas_html(filas):
    celdas = lambda etiqueta, valores: "".join(f'<{etiqueta} align="right">{v}</{etiqueta}>' for v in valores)  # noqa: E731
    return [
        "<h3>Uso humano (últimos 7 días completos)</h3>",
        '<table cellpadding="4"><tr>' + celdas("th", ["día", *COLUMNAS]) + "</tr>",
        *["<tr>" + celdas("td", [f"{f['fecha']:%d/%m}", *(_valor(f[c]) for c in COLUMNAS)]) + "</tr>" for f in filas],
        "</table>",
    ]
