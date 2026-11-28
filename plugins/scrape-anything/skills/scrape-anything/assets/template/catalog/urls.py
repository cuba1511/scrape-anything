from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("", views.item_list, name="list"),
    path("i/<int:pk>/", views.item_detail, name="detail"),
    path("api/items", views.api_items, name="api_items"),
    path("api/items/<int:pk>", views.api_item, name="api_item"),
    path("api/sources", views.api_sources, name="api_sources"),
]
