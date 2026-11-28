from django.contrib import admin
from django.urls import include, path

from scraper.views import healthz

admin.site.site_header = "__SA_PROJECT_NAME__"
admin.site.site_title = "__SA_PROJECT_NAME__"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("panel/", include("scraper.urls")),
    path("healthz", healthz, name="healthz"),
    path("", include("catalog.urls")),
]
