from django.contrib import admin
from django.db.models import Count

from .models import Appearance, Item


class AppearanceInline(admin.TabularInline):
    model = Appearance
    extra = 0
    fields = ("source", "external_id", "url", "price", "currency", "is_listed", "first_seen_at", "last_seen_at")
    readonly_fields = fields
    can_delete = False
    show_change_link = True


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ("title", "price", "currency", "category", "sources", "is_active", "published_at", "last_seen_at")
    list_filter = ("is_active", "appearances__source", "category")
    search_fields = ("title", "search_text")
    readonly_fields = ("fingerprint", "first_seen_at", "last_seen_at", "search_text")
    inlines = [AppearanceInline]
    date_hierarchy = "published_at"

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(sources_total=Count("appearances", distinct=True))

    @admin.display(description="fuentes", ordering="sources_total")
    def sources(self, obj):
        return obj.sources_total


@admin.register(Appearance)
class AppearanceAdmin(admin.ModelAdmin):
    list_display = ("title", "source", "external_id", "price", "currency", "is_listed", "last_seen_at")
    list_filter = ("source", "is_listed")
    search_fields = ("title", "external_id", "url")
    raw_id_fields = ("item",)
    readonly_fields = ("first_seen_at", "last_seen_at", "raw")
