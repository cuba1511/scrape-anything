"""El panel del motor (solo personal) y /healthz."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from catalog.tests.schema_for_tests import TestSchemaMixin
from scraper import crawl
from scraper.models import ScrapeRun, Source
from scraper.sources import SOURCES

from .fakes import fake_source, make_item


class PanelTests(TestSchemaMixin, TestCase):
    def setUp(self):
        super().setUp()
        patcher = patch.dict(SOURCES, {"fake": fake_source(pages=[[make_item(1)]])}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        crawl.sync_sources()
        self.staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)

    def test_solo_personal(self):
        response = self.client.get(reverse("scraper:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(get_user_model().objects.create_user("normal", password="x"))
        self.assertEqual(self.client.get(reverse("scraper:dashboard")).status_code, 302)

    def test_enseña_las_fuentes(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("scraper:dashboard"))
        self.assertContains(response, "Fuente fake")
        self.assertContains(response, "De mentira, para los tests")
        self.assertContains(response, "Carga completa")
        SOURCES["fake"].backfill_max_pages = 0
        self.assertNotContains(self.client.get(reverse("scraper:dashboard")), "Carga completa", msg_prefix="Sin carga completa, sin botón")

    def test_rastrear_desde_el_panel(self):
        self.client.force_login(self.staff)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("scraper:trigger", args=["fake"]))
        self.assertRedirects(response, reverse("scraper:dashboard"))
        run = ScrapeRun.objects.get()
        self.assertEqual((run.trigger, run.status), (ScrapeRun.Trigger.WEB, ScrapeRun.Status.SUCCESS))  # Tests: cola en el acto
        response = self.client.post(reverse("scraper:trigger", args=["fake"]), follow=True)
        self.assertContains(response, "se rastreó hace poco")

    def test_apagar_y_pausar_todo(self):
        self.client.force_login(self.staff)
        self.client.post(reverse("scraper:toggle", args=["fake"]))
        self.assertFalse(Source.objects.get(slug="fake").enabled)
        self.client.post(reverse("scraper:pause_all"))
        self.assertTrue(crawl.is_paused())
        self.client.post(reverse("scraper:pause_all"))
        self.assertFalse(crawl.is_paused())

    def test_solo_por_post(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("scraper:trigger", args=["fake"])).status_code, 405)

    def test_healthz(self):
        response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
