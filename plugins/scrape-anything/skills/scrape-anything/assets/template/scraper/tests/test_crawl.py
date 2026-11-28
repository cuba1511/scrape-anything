"""El motor: cuándo se puede rastrear, qué pasa con cada respuesta y qué se guarda. Sin red: fuentes de mentira (fakes.fake_source)."""

from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from catalog.models import Appearance, Item
from catalog.tests.schema_for_tests import TestSchemaMixin
from catalog.signals import items_ingested
from scraper import crawl
from scraper.models import ScrapeRun, Source
from scraper.sources import SOURCES, SourceBlocked, SourceError

from .fakes import fake_source, make_item


class CrawlTestCase(TestSchemaMixin, TestCase):
    """Cada test con su propio registro de fuentes: no depende de las que haya de verdad en scraper/sources/."""

    def setUp(self):
        super().setUp()
        patcher = patch.dict(SOURCES, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def register(self, adapter):
        SOURCES[adapter.slug] = adapter
        crawl.sync_sources()
        return Source.objects.get(slug=adapter.slug)

    def run_now(self, source, trigger=ScrapeRun.Trigger.CLI, **kwargs):
        run, created = crawl.request_run(source, trigger, "test", force=kwargs.pop("force", False))
        self.assertTrue(created)
        return crawl.execute_run(run.pk, **kwargs)


class RequestRunTests(CrawlTestCase):
    def test_respeta_el_intervalo_minimo_salvo_force(self):
        source = self.register(fake_source(pages=[[make_item(1)]]))
        self.run_now(source)
        source.refresh_from_db()
        with self.assertRaisesMessage(crawl.RunNotAllowed, "se rastreó hace poco"):
            crawl.request_run(source, ScrapeRun.Trigger.WEB)
        run, created = crawl.request_run(source, ScrapeRun.Trigger.CLI, force=True)
        self.assertTrue(created)

    def test_si_ya_hay_uno_en_marcha_devuelve_ese(self):
        source = self.register(fake_source())
        first, created = crawl.request_run(source, ScrapeRun.Trigger.WEB)
        again, created_again = crawl.request_run(source, ScrapeRun.Trigger.WEB)
        self.assertEqual((first.pk, created, created_again), (again.pk, True, False))

    def test_apagada_en_pausa_sin_configurar_o_manual(self):
        source = self.register(fake_source())
        source.enabled = False
        source.save()
        with self.assertRaisesMessage(crawl.RunNotAllowed, "apagada"):
            crawl.request_run(source, ScrapeRun.Trigger.WEB)
        source.enabled = True
        source.paused_until = timezone.now() + timedelta(hours=3)
        source.pause_reason = "HTTP 403"
        source.save()
        with self.assertRaisesMessage(crawl.RunNotAllowed, "en pausa"):
            crawl.request_run(source, ScrapeRun.Trigger.WEB)
        needs_key = self.register(fake_source(slug="needs-key", required_settings=("NO_EXISTE_ESTA_CLAVE",), setup_hint="Pon la clave."))
        with self.assertRaisesMessage(crawl.RunNotAllowed, "Pon la clave."):
            crawl.request_run(needs_key, ScrapeRun.Trigger.WEB)
        manual = self.register(fake_source(slug="manual", kind="manual"))
        with self.assertRaisesMessage(crawl.RunNotAllowed, "a mano"):
            crawl.request_run(manual, ScrapeRun.Trigger.WEB)

    def test_pausa_general(self):
        source = self.register(fake_source())
        crawl.set_paused(True, "test")
        with self.assertRaisesMessage(crawl.RunNotAllowed, "pausa desde el panel"):
            crawl.request_run(source, ScrapeRun.Trigger.WEB)
        crawl.set_paused(False)
        crawl.request_run(source, ScrapeRun.Trigger.WEB)

    def test_carga_completa_solo_si_la_admite(self):
        source = self.register(fake_source(slug="sin-backfill", backfill_max_pages=0))
        with self.assertRaisesMessage(crawl.RunNotAllowed, "no admite carga completa"):
            crawl.request_run(source, ScrapeRun.Trigger.BACKFILL)


class ExecuteRunTests(CrawlTestCase):
    def test_guarda_y_cuenta(self):
        source = self.register(fake_source(pages=[[make_item(1), make_item(2)], [make_item(3)]]))
        run = self.run_now(source)
        self.assertEqual(run.status, ScrapeRun.Status.SUCCESS)
        self.assertEqual((run.fetched, run.created_items, run.updated_items, run.invalid), (3, 3, 0, 0))
        self.assertEqual(run.details["pages"], 2)
        self.assertEqual(Item.objects.count(), 3)
        source.refresh_from_db()
        self.assertIsNotNone(source.last_success_at)

    def test_solo_una_vez_aunque_dos_workers_lo_cojan(self):
        source = self.register(fake_source(pages=[[make_item(1)]]))
        run, _ = crawl.request_run(source, ScrapeRun.Trigger.WEB)
        crawl.execute_run(run.pk)
        again = crawl.execute_run(run.pk)
        self.assertEqual(again.status, ScrapeRun.Status.SUCCESS)
        self.assertEqual(Appearance.objects.count(), 1)

    def test_un_no_de_la_fuente_la_pausa(self):
        source = self.register(fake_source(pages=[[make_item(1)]], errors={0: SourceBlocked("HTTP 403", status=403)}))
        run = self.run_now(source)
        self.assertEqual(run.status, ScrapeRun.Status.BLOCKED)
        source.refresh_from_db()
        self.assertTrue(source.is_paused)
        self.assertIn("403", source.pause_reason)
        with self.assertRaisesMessage(crawl.RunNotAllowed, "en pausa"):
            crawl.request_run(source, ScrapeRun.Trigger.WEB)

    def test_lo_guardado_se_queda_si_falla_a_mitad(self):
        source = self.register(fake_source(pages=[[make_item(1)], [make_item(2)]], errors={1: SourceError("HTTP 500 tras 3 intentos")}))
        run = self.run_now(source)
        self.assertEqual(run.status, ScrapeRun.Status.PARTIAL)
        self.assertEqual(Item.objects.count(), 1)
        failing = self.register(fake_source(slug="falla", errors={0: SourceError("DNS")}))
        self.assertEqual(self.run_now(failing).status, ScrapeRun.Status.FAILED)

    def test_si_casi_nada_se_entiende_la_fuente_ha_cambiado(self):
        broken = [{"id": f"b{i}", "url": "no-es-un-enlace", "title": "x"} for i in range(3)] + [make_item(1)]
        source = self.register(fake_source(pages=[broken]))
        run = self.run_now(source)
        self.assertEqual(run.status, ScrapeRun.Status.PARTIAL)
        self.assertIn("¿ha cambiado el formato", run.error)
        self.assertEqual(run.invalid, 3)
        self.assertTrue(run.details["invalid_samples"])

    def test_repetidos_en_el_mismo_rastreo(self):
        source = self.register(fake_source(pages=[[make_item(1), make_item(1)]]))
        run = self.run_now(source)
        self.assertEqual((run.fetched, run.created_items, run.details["repeated"]), (2, 1, 1))

    def test_para_de_pasar_paginas_cuando_ya_lo_tenia(self):
        pages = [[make_item(i) for i in range(4)], [make_item(i) for i in range(4, 8)], [make_item(i) for i in range(8, 12)]]
        source = self.register(fake_source(pages=pages, max_pages=3))
        self.run_now(source)
        self.assertEqual(Appearance.objects.count(), 12)
        new_first_page = [make_item(100), make_item(0), make_item(1), make_item(2)]
        SOURCES["fake"].pages = [new_first_page, pages[1], pages[2]]
        run = self.run_now(source, force=True)
        self.assertEqual(run.details["pages"], 1, "Tres de cuatro ya los tenía: lo de detrás también")
        self.assertEqual(run.created_items, 1)
        self.assertFalse(run.details["complete"])

    def test_la_señal_de_cambios(self):
        received = []
        handler = lambda sender, **kwargs: received.append(kwargs["created"])  # noqa: E731
        items_ingested.connect(handler)
        self.addCleanup(items_ingested.disconnect, handler)
        source = self.register(fake_source(pages=[[make_item(1)]]))
        self.run_now(source)
        self.assertEqual(received, [1])

    def test_un_receptor_que_falla_no_rompe_el_rastreo(self):
        def broken(sender, **kwargs):
            raise RuntimeError("receptor roto")

        items_ingested.connect(broken)
        self.addCleanup(items_ingested.disconnect, broken)
        source = self.register(fake_source(pages=[[make_item(1)]]))
        self.assertEqual(self.run_now(source).status, ScrapeRun.Status.SUCCESS)


class DetailsTests(CrawlTestCase):
    """Listado + ficha: solo se pide la ficha de lo nuevo o de lo que ha cambiado en el listado (`signature`)."""

    def details_source(self, pages, **attributes):
        def fetch_details(self, payload):
            type(self).detail_calls.append(payload["id"])
            return {**payload, "description": f"Ficha de {payload['id']}"}

        return self.register(fake_source(slug="detalles", pages=pages, details=True, details_per_run=10,
                                         fetch_details=fetch_details, signature=lambda self, payload: payload.get("price", ""), **attributes))

    def test_solo_pide_la_ficha_de_lo_nuevo_o_cambiado(self):
        source = self.details_source([[make_item(1), make_item(2)]])
        self.run_now(source)
        adapter = SOURCES["detalles"]
        self.assertEqual(adapter.detail_calls, ["x1", "x2"])
        self.assertEqual(Item.objects.get(appearances__external_id="x1").description_text, "Ficha de x1")
        adapter.detail_calls.clear()
        adapter.pages = [[make_item(1), make_item(2, price="99,00 €")]]
        run = self.run_now(source, force=True)
        self.assertEqual(adapter.detail_calls, ["x2"], "x1 sigue igual: solo se marca como visto")
        self.assertEqual((run.unchanged_items, run.updated_items), (1, 1))
        self.assertEqual(str(Item.objects.get(appearances__external_id="x2").price), "99.00")

    def test_tope_de_fichas_por_rastreo(self):
        source = self.details_source([[make_item(i) for i in range(15)]])
        run = self.run_now(source)
        self.assertEqual(run.created_items, 10)
        self.assertEqual(run.details["deferred"], 1)
        self.assertFalse(run.details["complete"])
        run = self.run_now(source, force=True)
        self.assertEqual((run.created_items, run.unchanged_items), (5, 10), "El siguiente recoge lo que faltaba")

    def test_una_ficha_que_falla_no_para_el_rastreo(self):
        def fetch_details(self, payload):
            if payload["id"] == "x1":
                raise SourceError("HTTP 404 en la ficha")
            return payload

        source = self.register(fake_source(slug="ficha-rota", pages=[[make_item(1), make_item(2)]], details=True, fetch_details=fetch_details))
        run = self.run_now(source)
        self.assertEqual((run.status, run.created_items, run.invalid), (ScrapeRun.Status.SUCCESS, 1, 1))

    def test_un_bloqueo_en_una_ficha_para_todo(self):
        def fetch_details(self, payload):
            raise SourceBlocked("HTTP 429")

        source = self.register(fake_source(slug="ficha-bloqueada", pages=[[make_item(1)]], details=True, fetch_details=fetch_details))
        self.assertEqual(self.run_now(source).status, ScrapeRun.Status.BLOCKED)


class BackfillTests(CrawlTestCase):
    def test_carga_completa_retira_lo_que_ya_no_publica(self):
        pages = [[make_item(i) for i in range(10)]]
        source = self.register(fake_source(pages=pages, is_exhaustive=True))
        self.run_now(source, ScrapeRun.Trigger.BACKFILL)
        SOURCES["fake"].pages = [[make_item(i) for i in range(1, 10)]]  # El 0 ya no sale
        run = self.run_now(source, ScrapeRun.Trigger.BACKFILL, force=True)
        self.assertEqual(run.details["closed"], 1)
        gone = Item.objects.get(appearances__external_id="x0")
        self.assertFalse(gone.is_active)
        self.assertFalse(Appearance.objects.get(external_id="x0").is_listed)

    def test_no_retira_nada_si_falta_demasiado(self):
        source = self.register(fake_source(pages=[[make_item(i) for i in range(10)]], is_exhaustive=True))
        self.run_now(source, ScrapeRun.Trigger.BACKFILL)
        SOURCES["fake"].pages = [[make_item(1), make_item(2)]]
        run = self.run_now(source, ScrapeRun.Trigger.BACKFILL, force=True)
        self.assertEqual(run.status, ScrapeRun.Status.PARTIAL)
        self.assertEqual(Item.objects.filter(is_active=True).count(), 10)

    def test_lo_que_publica_otra_fuente_sigue_activo(self):
        first = self.register(fake_source(slug="una", pages=[[make_item(i) for i in range(10)]], is_exhaustive=True))
        other = self.register(fake_source(slug="otra", pages=[[make_item(0, id="o0", url="https://otra.example/0")]]))
        self.run_now(first, ScrapeRun.Trigger.BACKFILL)
        run = self.run_now(other)
        self.assertEqual((run.created_items, run.updated_items, run.details["joined"]), (0, 1, 1))
        self.assertEqual(Item.objects.get(appearances__external_id="o0").appearances.count(), 2, "Mismo UPC: el mismo elemento")
        SOURCES["una"].pages = [[make_item(i) for i in range(1, 10)]]
        self.run_now(first, ScrapeRun.Trigger.BACKFILL, force=True)
        self.assertTrue(Item.objects.get(appearances__external_id="o0").is_active)

    def test_no_exhaustiva_no_retira(self):
        source = self.register(fake_source(pages=[[make_item(i) for i in range(10)]]))
        self.run_now(source, ScrapeRun.Trigger.BACKFILL)
        SOURCES["fake"].pages = [[make_item(i) for i in range(1, 10)]]
        self.assertEqual(self.run_now(source, ScrapeRun.Trigger.BACKFILL, force=True).details["closed"], 0)

    def test_le_toca_la_carga_completa(self):
        source = self.register(fake_source(backfill_every_days=7, pages=[[make_item(1)]]))
        self.assertEqual(crawl.trigger_for(source), ScrapeRun.Trigger.BACKFILL)
        self.run_now(source, ScrapeRun.Trigger.BACKFILL)
        self.assertEqual(crawl.trigger_for(source), ScrapeRun.Trigger.SCHEDULE)


class ScheduleTests(CrawlTestCase):
    @override_settings(CRAWL_ENABLED=True)
    def test_crawl_all_lanza_lo_que_toca(self):
        self.register(fake_source(pages=[[make_item(1)]]))
        with patch("scraper.crawl.dispatch", return_value=True) as dispatch:
            sent = crawl.crawl_all()
        self.assertEqual(len(sent), 1)
        dispatch.assert_called_once()
        with patch("scraper.crawl.dispatch", return_value=True):
            self.assertEqual(crawl.crawl_all(), [], "Ya hay uno en cola: no se pide otro")

    @override_settings(CRAWL_ENABLED=False)
    def test_crawl_all_apagado_no_lanza_nada(self):
        self.register(fake_source())
        with patch("scraper.crawl.dispatch") as dispatch:
            self.assertEqual(crawl.crawl_all(), [])
        dispatch.assert_not_called()

    @override_settings(CRAWL_ENABLED=True)
    def test_reenvia_lo_que_se_quedo_en_cola(self):
        source = self.register(fake_source())
        run, _ = crawl.request_run(source, ScrapeRun.Trigger.WEB)
        ScrapeRun.objects.filter(pk=run.pk).update(queued_at=timezone.now() - timedelta(minutes=30))
        with patch("scraper.crawl.dispatch", return_value=True) as dispatch:
            self.assertIn(run.pk, crawl.crawl_all())
        dispatch.assert_called()

    def test_recoge_los_rastreos_muertos(self):
        source = self.register(fake_source())
        run = ScrapeRun.objects.create(source=source, trigger=ScrapeRun.Trigger.WEB, status=ScrapeRun.Status.RUNNING,
                                       started_at=timezone.now() - timedelta(hours=5), progress_at=timezone.now() - timedelta(hours=5))
        self.assertEqual(crawl.recover_stale(), 1)
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.Status.FAILED)

    def test_dispatch_sin_cola_no_rompe(self):
        source = self.register(fake_source())
        run, _ = crawl.request_run(source, ScrapeRun.Trigger.WEB)
        with patch("scraper.tasks.crawl_source_task.delay", side_effect=ConnectionError("sin Redis")):
            self.assertFalse(crawl.dispatch(run))
        run.refresh_from_db()
        self.assertEqual(run.status, ScrapeRun.Status.QUEUED)


class DryRunAndReparseTests(CrawlTestCase):
    def test_dry_run_no_guarda_nada(self):
        self.register(fake_source(pages=[[make_item(1), make_item(2), make_item(3)]]))
        results, adapter = crawl.dry_run("fake", limit=2)
        self.assertEqual([raw.external_id for _, raw in results], ["x1", "x2"])
        self.assertEqual(Item.objects.count(), 0)

    def test_reparse_vuelve_a_leer_sin_pedir_ni_reactivar(self):
        source = self.register(fake_source(pages=[[make_item(1, rating="4")]]))
        self.run_now(source)
        item = Item.objects.get()
        Item.objects.filter(pk=item.pk).update(is_active=False, attributes={})
        stats = crawl.reparse()
        item.refresh_from_db()
        self.assertEqual(stats.updated, 1)
        self.assertEqual(item.attributes["rating"], 4)
        self.assertFalse(item.is_active, "Volver a leer no es volver a verlo")
