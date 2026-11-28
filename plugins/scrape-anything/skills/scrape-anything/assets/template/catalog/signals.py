"""Señales del catálogo, para colgar lo propio del dominio (avisos por correo, recalcular algo) sin tocar el motor.

    from catalog.signals import items_ingested

    @receiver(items_ingested)
    def avisar(sender, source, run, created, updated, closed, **kwargs): ...

Se manda con `send_robust` al acabar cada rastreo con cambios: si un receptor falla, el rastreo ya está guardado y no se pierde.
"""

from django.dispatch import Signal

items_ingested = Signal()
