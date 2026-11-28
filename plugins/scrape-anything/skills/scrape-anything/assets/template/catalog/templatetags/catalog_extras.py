from django import template

register = template.Library()


@register.filter
def get_item(mapping, key):
    """{{ dict|get_item:clave }}: lo que vale `clave` en un dict (None si no está)."""
    try:
        return mapping.get(key)
    except AttributeError:
        return None
