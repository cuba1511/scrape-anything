"""Tests del scaffold (scripts/scaffold.py): rellena la plantilla, no sobrescribe nada y el resultado es Python válido.

    python3 -m unittest discover -s tests -v
"""

import importlib.util
import os
import py_compile
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "plugins", "scrape-anything", "skills", "scrape-anything", "scripts")
SCAFFOLD = os.path.join(SCRIPTS, "scaffold.py")
spec = importlib.util.spec_from_file_location("scaffold", SCAFFOLD)
scaffold = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scaffold)


def run(*args):
    return subprocess.run([sys.executable, SCAFFOLD, *args], capture_output=True, text=True)


class ScaffoldTests(unittest.TestCase):
    def test_crea_el_proyecto_relleno(self):
        dest = os.path.join(tempfile.mkdtemp(), "pisoradar")
        result = run("--dest", dest, "--name", "Piso Radar", "--item", "piso", "--items", "pisos", "--contact", "https://pisoradar.com/bot")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PisoRadarBot", result.stdout)
        for root, _, names in os.walk(dest):
            for name in names:
                path = os.path.join(root, name)
                if scaffold.is_text(path):
                    with open(path, encoding="utf-8") as handle:
                        self.assertNotIn("__SA_", handle.read(), path)
        with open(os.path.join(dest, ".env"), encoding="utf-8") as handle:
            env = handle.read()
        secret = next(line for line in env.splitlines() if line.startswith("SECRET_KEY="))
        self.assertGreater(len(secret), 40)
        self.assertIn("SCRAPER_BOT_NAME=PisoRadarBot", env)
        self.assertIn("SCRAPER_CONTACT=https://pisoradar.com/bot", env)
        self.assertTrue(os.path.exists(os.path.join(dest, "tools", "recon.py")))
        self.assertTrue(os.access(os.path.join(dest, "manage.py"), os.X_OK))
        with open(os.path.join(dest, "catalog", "schema.py"), encoding="utf-8") as handle:
            self.assertIn('ITEM_LABEL = "piso"', handle.read())

    def test_python_valido_aunque_el_nombre_lleve_apostrofo(self):
        dest = os.path.join(tempfile.mkdtemp(), "offres")
        result = run("--dest", dest, "--name", "L'Offre Radar", "--item", "l'offre", "--items", "les offres")
        self.assertEqual(result.returncode, 0, result.stderr)
        for root, _, names in os.walk(dest):
            for name in names:
                if name.endswith(".py"):
                    py_compile.compile(os.path.join(root, name), doraise=True)

    def test_no_sobrescribe_nada(self):
        dest = tempfile.mkdtemp()
        with open(os.path.join(dest, "notas.txt"), "w") as handle:
            handle.write("mío")
        result = run("--dest", dest, "--name", "X", "--item", "x", "--items", "xs")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ya tiene contenido", result.stderr)
        self.assertEqual(os.listdir(dest), ["notas.txt"])

    def test_admite_una_carpeta_con_git_claude_y_recon(self):
        dest = tempfile.mkdtemp()
        for name in (".git", ".claude", "recon"):
            os.makedirs(os.path.join(dest, name))
        result = run("--dest", dest, "--name", "X", "--item", "x", "--items", "xs")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rechaza_comillas(self):
        result = run("--dest", os.path.join(tempfile.mkdtemp(), "x"), "--name", 'Mi "Radar"', "--item", "x", "--items", "xs")
        self.assertNotEqual(result.returncode, 0)

    def test_nombres_derivados(self):
        self.assertEqual(scaffold.slugify("Piso Radar Perú"), "pisoradarperu")
        self.assertEqual(scaffold.bot_name_for("Piso Radar Perú"), "PisoRadarPeruBot")
        self.assertEqual(scaffold.bot_name_for("JobBot"), "JobBot")


if __name__ == "__main__":
    unittest.main()
