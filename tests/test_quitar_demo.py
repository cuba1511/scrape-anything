"""Tests de scripts/quitar_demo.py: quita la fuente de ejemplo sin cabos sueltos y se puede repetir."""

import ast
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "plugins", "scrape-anything", "skills", "scrape-anything", "scripts")


def run(script, *args):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], capture_output=True, text=True)


class QuitarDemoTests(unittest.TestCase):
    def setUp(self):
        self.dest = os.path.join(tempfile.mkdtemp(), "proyecto")
        result = run("scaffold.py", "--dest", self.dest, "--name", "Proyecto", "--item", "cita", "--items", "citas")
        self.assertEqual(result.returncode, 0, result.stderr)

    def read(self, relative):
        with open(os.path.join(self.dest, relative), encoding="utf-8") as handle:
            return handle.read()

    def test_quita_todo_lo_de_la_demo(self):
        result = run("quitar_demo.py", self.dest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("⚠", result.stderr)
        for relative in ("scraper/sources/demo.py", "scraper/tests/test_sources_demo.py", "scraper/tests/fixtures/demo"):
            self.assertFalse(os.path.exists(os.path.join(self.dest, relative)), relative)
        self.assertTrue(os.path.isdir(os.path.join(self.dest, "scraper/tests/fixtures/_blocked")), "Las páginas de bloqueo se quedan")
        registry = self.read("scraper/sources/__init__.py")
        ast.parse(registry)
        self.assertNotIn("DemoSource", registry)
        makefile = self.read("Makefile")
        self.assertNotIn("demo", makefile)
        self.assertNotIn("make demo", self.read("README.md"))
        self.assertNotIn("make demo", self.read("CLAUDE.md"))
        self.assertNotIn("Books to Scrape", self.read("AGENTS.md"))
        self.assertNotIn("SCRAPER_EXCLUDED_SOURCES=demo", self.read(".env"))

    def test_se_puede_repetir(self):
        run("quitar_demo.py", self.dest)
        again = run("quitar_demo.py", self.dest)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("ya no estaba", again.stdout)

    def test_respeta_otras_fuentes_registradas(self):
        path = os.path.join(self.dest, "scraper/sources/__init__.py")
        text = self.read("scraper/sources/__init__.py")
        text = text.replace("from .demo import DemoSource\n", "from .demo import DemoSource\nfrom .otra import OtraSource\n")
        text = text.replace("        DemoSource,\n", "        DemoSource,\n        OtraSource,\n")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        run("quitar_demo.py", self.dest)
        registry = self.read("scraper/sources/__init__.py")
        self.assertIn("from .otra import OtraSource", registry)
        self.assertIn("        OtraSource,", registry)

    def test_no_es_un_proyecto(self):
        self.assertEqual(run("quitar_demo.py", tempfile.mkdtemp()).returncode, 1)


if __name__ == "__main__":
    unittest.main()
