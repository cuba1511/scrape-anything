from django.contrib import admin

from .models import CrawlControl, ScrapeRun, Source


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "enabled", "paused_until", "last_run_at", "last_success_at")
    list_filter = ("enabled",)
    actions = ["enable", "disable", "unpause"]

    @admin.action(description="Activar")
    def enable(self, request, queryset):
        queryset.update(enabled=True, paused_until=None, pause_reason="")

    @admin.action(description="Apagar")
    def disable(self, request, queryset):
        queryset.update(enabled=False)

    @admin.action(description="Quitar la pausa")
    def unpause(self, request, queryset):
        queryset.update(paused_until=None, pause_reason="")


@admin.register(ScrapeRun)
class ScrapeRunAdmin(admin.ModelAdmin):
    list_display = ("source", "trigger", "status", "queued_at", "fetched", "created_items", "updated_items", "unchanged_items", "invalid", "requests_made")
    list_filter = ("status", "trigger", "source")
    readonly_fields = [field.name for field in ScrapeRun._meta.fields]
    date_hierarchy = "queued_at"

    def has_add_permission(self, request):
        return False


@admin.register(CrawlControl)
class CrawlControlAdmin(admin.ModelAdmin):
    list_display = ("__str__", "changed_at", "changed_by")
