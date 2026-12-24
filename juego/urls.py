from django.urls import path

from . import views

app_name = "juego"

urlpatterns = [
    path("hoy/", views.HoyView.as_view(), name="hoy"),
    path("hoy/portada/", views.PortadaView.as_view(), name="portada"),
    path("hoy/resultado/", views.ResultadoView.as_view(), name="resultado"),
    path("hoy/votar/<int:item_id>/", views.VotarItemView.as_view(), name="votar-item"),
    path("og/hoy.png", views.og_hoy, name="og-hoy"),
    path("og/memoria.png", views.og_default, name="og-default"),
    path("burbujas/", views.BurbujasView.as_view(), name="burbujas"),
    path("p/<int:pk>/votar/", views.VotarProposicionView.as_view(), name="votar-proposicion"),
]
