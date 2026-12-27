"""Uso humano por día: solo totales."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from archivo.models import Historia, Proposicion
from core import uso
from core.models import UsoDiario
from juego.models import Jornada, JornadaItem, VotoProposicion

CEL = {"HTTP_USER_AGENT": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) Mobile Safari"}
URL = "/uso/"


def test_suma_personas_y_las_que_vuelven_sin_cookies(db):
    c = Client(enforce_csrf_checks=True)
    for v in ("0", "1", "0"):
        r = c.post(URL, {"vuelve": v}, **CEL)
        assert r.status_code == 204 and not r.cookies
    u = UsoDiario.objects.get()
    assert (u.fecha, u.personas, u.vuelven) == (timezone.localdate(), 3, 1)


@pytest.mark.parametrize("extra", [
    {"HTTP_USER_AGENT": "Mozilla/5.0 (compatible; meta-webindexer/1.1)"},
    {"HTTP_USER_AGENT": "Mozilla/5.0 HeadlessChrome/140"},
    {"HTTP_USER_AGENT": ""},
    {**CEL, "HTTP_SEC_FETCH_SITE": "cross-site"},
])
def test_no_cuenta_bots_ni_otros_sitios(client, db, extra):
    assert client.post(URL, {"vuelve": "0"}, **extra).status_code == 204
    assert not UsoDiario.objects.exists()


def test_no_cuenta_al_staff_ni_pedidos_invalidos(client, db):
    assert client.get(URL).status_code == 405
    assert client.post(URL, {"vuelve": "x"}, **CEL).status_code == 400
    client.force_login(User.objects.create_user("s", is_staff=True))
    client.post(URL, {"vuelve": "0"}, **CEL)
    assert not UsoDiario.objects.exists()


@pytest.fixture
def ayer_con_votos(db):
    ayer = timezone.localdate() - timedelta(days=1)
    j = Jornada.objects.create(fecha=ayer, publicada=True)
    h = Historia.objects.create(titulo="h", slug="h", resumen="r", categoria="politica")
    props = [Proposicion.objects.create(historia=h, texto=f"p{i}", estado="publicada") for i in range(2)]
    for i, p in enumerate(props):
        JornadaItem.objects.create(jornada=j, proposicion=p, orden=i)
    votar = lambda p, **k: VotoProposicion.objects.create(proposicion=p, opinion="acuerdo", jornada=j, **k)  # noqa: E731
    votar(props[0], session_key="a")
    votar(props[1], session_key="a")
    votar(props[0], session_key="b")
    votar(props[0], usuario=User.objects.create_user("ana"))
    votar(props[1], usuario=User.objects.create_user("jefa", "jefa@x.uy", is_staff=True))
    uso.contar(True, ayer)
    return ayer


def test_filas_por_dia(ayer_con_votos):
    filas = uso.ultimos_dias()
    assert len(filas) == 7
    assert filas[0] == {"fecha": ayer_con_votos, "personas": 1, "vuelven": 1, "juegan": 3, "terminan": 1}
    assert filas[1]["personas"] is None and filas[1]["juegan"] == 0


def test_va_en_el_resumen_de_staff(ayer_con_votos, settings):
    from core.tasks import send_daily_staff_summary

    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    assert send_daily_staff_summary()["sent"]
    m = mail.outbox[0]
    assert f"{ayer_con_votos:%d/%m}: personas 1 · vuelven 1 · juegan 3 · terminan 1" in m.body
    assert "Uso humano" in m.alternatives[0][0]


def test_la_pagina_avisa_y_privacidad_lo_cuenta(client, db):
    assert f"fetch('{reverse('uso')}'" in client.get("/").content.decode()
    assert "umami.track('persona'" in client.get("/").content.decode()
    assert "Cuántas personas entran por día" in client.get(reverse("privacidad")).content.decode()
