from django.urls import path

from . import views

app_name = "scraper"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("fuentes/<slug:slug>/rastrear", views.trigger, name="trigger"),
    path("fuentes/<slug:slug>/activar", views.toggle, name="toggle"),
    path("fuentes/<slug:slug>/quitar-pausa", views.unpause, name="unpause"),
    path("pausa", views.pause_all, name="pause_all"),
]
