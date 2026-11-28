from django.conf import settings

from . import schema


def site(request):
    return {"SITE_NAME": settings.SITE_NAME, "ITEM_LABEL": schema.ITEM_LABEL, "ITEMS_LABEL": schema.ITEMS_LABEL}
