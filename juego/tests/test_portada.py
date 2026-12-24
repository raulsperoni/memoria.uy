"""El juego dentro de la portada."""

import pytest
from django.test import Client
from django.urls import reverse

from juego import logica
from juego.models import VotoProposicion

from .test_juego import _prop

HX = {"HTTP_HX_REQUEST": "true"}
URL = "/hoy/portada/"


@pytest.fixture
def jornada(db):
    for i, cat in enumerate(
        ["politica", "politica", "economia", "sociedad", "salud"], 1
    ):
        _prop(i, cat, div=0.1 if i == 4 else 0.7)
    return logica.armar_jornada()


def _items(jornada):
    return list(jornada.items_ordenados())


def test_la_portada_pide_el_juego_y_deja_el_enlace(client, jornada):
    html = client.get(reverse("archivo:home")).content.decode()
    assert f'hx-get="{URL}"' in html
    assert f'href="{reverse("juego:hoy")}"' in html and "jugar la de hoy" in html
    assert html.count('id="intro"') == 1 and html.index("jugar la de hoy") < html.index(
        'id="intro"'
    )
    assert "csrfmiddlewaretoken" not in html  # la portada se cachea


def test_muestra_la_primera_frase_con_el_contexto_cerrado(client, jornada):
    r = client.get(URL, **HX)
    html = r.content.decode()
    assert _items(jornada)[0].proposicion.texto in html
    assert "1 de 5" in html and "<h1" not in html
    assert "open data-contexto" not in html
    assert "no-store" in r["Cache-Control"]
    assert "sessionid" not in r.cookies
    # en /hoy/ el contexto de la primera sigue abierto
    assert "open data-contexto" in client.get(reverse("juego:hoy")).content.decode()


def test_se_juega_entero_en_la_portada(jornada):
    c = Client(enforce_csrf_checks=True)
    token = c.get(URL, **HX).cookies["csrftoken"].value
    items = _items(jornada)
    for i, it in enumerate(items, 1):
        r = c.post(
            reverse("juego:votar-item", args=[it.pk]),
            {
                "opinion": "acuerdo",
                "prediccion": "2",
                "portada": "1",
                "csrfmiddlewaretoken": token,
            },
            **HX,
        )
        if i < len(items):
            html = r.content.decode()
            assert (
                f"{i + 1} de 5" in html
                and 'name="portada"' in html
                and "<h1" not in html
            )
            assert (
                items[i].proposicion.texto in c.get(URL, **HX).content.decode()
            )  # retoma donde quedó
    assert r.status_code == 204 and r["HX-Redirect"] == reverse("juego:resultado")
    assert VotoProposicion.objects.count() == 5
    html = c.get(URL, **HX).content.decode()
    assert "ver mi resultado" in html and "<form" not in html
    assert "hx-get" not in c.get(reverse("archivo:home")).content.decode()


def test_sin_htmx_lleva_al_juego_y_sin_jornada_no_cambia_nada(client, db):
    r = client.get(URL)
    assert r.status_code == 302 and r.url == reverse("juego:hoy")
    assert client.get(URL, **HX).status_code == 204
    assert "Disallow: /hoy/portada/" in client.get("/robots.txt").content.decode()
