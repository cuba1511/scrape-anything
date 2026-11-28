"""Un esquema fijo para los tests del motor y del catálogo, para que no dependan del dominio que haya en catalog/schema.py.

    class MisTests(TestSchemaMixin, TestCase):
        def setUp(self):
            super().setUp()      # primero: a partir de aquí catalog.schema es este
            ...

Los tests de cada fuente (su SourceContract) no lo usan: comprueban la fuente contra el esquema de verdad.
"""

from contextlib import ExitStack
from unittest.mock import patch

from catalog import schema
from catalog.normalize import key_text

FIELDS = (
    schema.Field("upc", "UPC"),
    schema.Field("rating", "Valoración", kind="int", filter="range", merge="max", unit="★", in_card=True),
    schema.Field("availability", "Disponibilidad", filter="choice", merge="latest", in_card=True),
)


def dedup_key(item):
    upc = key_text(item.attributes.get("upc"))
    return f"upc:{upc}" if upc else None


def in_scope(item):
    return True, ""


TEST_SCHEMA = {
    "FIELDS": FIELDS,
    "FIELDS_BY_KEY": {field.key: field for field in FIELDS},
    "CORE_FIELDS": {"price", "image_url", "location", "category", "description", "tags"},
    "dedup_key": dedup_key,
    "in_scope": in_scope,
    "ITEM_LABEL": "elemento",
    "ITEMS_LABEL": "elementos",
}


class TestSchemaMixin:
    def setUp(self):
        super().setUp()
        stack = ExitStack()
        for name, value in TEST_SCHEMA.items():
            stack.enter_context(patch.object(schema, name, value))
        self.addCleanup(stack.close)
