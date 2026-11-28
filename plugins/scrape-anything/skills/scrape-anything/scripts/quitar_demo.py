#!/usr/bin/env python3
"""Quita la fuente de ejemplo (books.toscrape.com) de un agregador creado con Scrape Anything, sin dejar cabos sueltos.

    python3 quitar_demo.py <carpeta del proyecto>

Borra scraper/sources/demo.py, su test y sus fixtures; la quita del registro (scraper/sources/__init__.py); quita `make demo` del
Makefile y las menciones de README.md, CLAUDE.md y AGENTS.md (su fila en «Fuentes»). Se puede repetir: lo que ya no está, lo salta.
Lo que no encuentra tal cual (porque se ha editado a mano) lo avisa para que se quite a mano. No toca catalog/schema.py.
"""

import os
import re
import shutil
import sys


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    root = os.path.abspath(os.path.expanduser(args[0]))
    if not os.path.exists(os.path.join(root, "scraper", "sources", "base.py")):
        print(f"{root} no parece un proyecto de Scrape Anything (falta scraper/sources/base.py)", file=sys.stderr)
        return 1
    done, warnings = [], []

    for relative in ("scraper/sources/demo.py", "scraper/tests/test_sources_demo.py"):
        path = os.path.join(root, relative)
        if os.path.exists(path):
            os.remove(path)
            done.append(f"borrado {relative}")
    fixtures = os.path.join(root, "scraper", "tests", "fixtures", "demo")
    if os.path.isdir(fixtures):
        shutil.rmtree(fixtures)
        done.append("borrado scraper/tests/fixtures/demo/")

    def edit(relative, changes, required=True):
        path = os.path.join(root, relative)
        if not os.path.exists(path):
            return
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        original = text
        for pattern, replacement, label in changes:
            text, count = re.subn(pattern, replacement, text, flags=re.MULTILINE)
            if count:
                done.append(f"{relative}: {label}")
            elif required and _mentions_demo(original, pattern):
                warnings.append(f"{relative}: no encuentro «{label}» tal cual; quítalo a mano")
        if text != original:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)

    edit("scraper/sources/__init__.py", [
        (r"^from \.demo import DemoSource\n", "", "import de DemoSource"),
        (r"^[ \t]*DemoSource,[ \t]*\n", "", "DemoSource en SOURCES"),
    ])
    edit("Makefile", [
        (r"^demo:.*\n\t.*\n", "", "objetivo demo"),
        (r"^(\.PHONY:.*?) demo\b", r"\1", "demo en .PHONY"),
    ])
    edit("README.md", [(r"^make demo .*\n", "", "make demo")])
    edit("CLAUDE.md", [(r"`make demo` o `make scrape S=<fuente>`", "`make scrape S=<fuente>`", "make demo")])
    edit("AGENTS.md", [(r"^\| Books to Scrape \(demo\) \|.*\n", "", "fila de la demo en «Fuentes»")])
    for env_file in (".env.example", ".env"):
        edit(env_file, [(r"^# SCRAPER_EXCLUDED_SOURCES=demo$", "# SCRAPER_EXCLUDED_SOURCES=<fuente>", "ejemplo con demo")], required=False)

    registry = os.path.join(root, "scraper", "sources", "__init__.py")
    if os.path.exists(registry):
        with open(registry, encoding="utf-8") as handle:
            if "DemoSource" in handle.read():
                warnings.append("scraper/sources/__init__.py: sigue nombrando DemoSource; quítalo a mano")
    for line in done:
        print(f"  ✓ {line}")
    for line in warnings:
        print(f"  ⚠ {line}", file=sys.stderr)
    print("Fuente de ejemplo quitada." if not warnings else "Fuente de ejemplo quitada, con avisos.")
    if not done and not warnings:
        print("  (ya no estaba)")
    return 0


def _mentions_demo(text: str, pattern: str) -> bool:
    """¿Hay aún algo de la demo que el patrón no ha encontrado? (si no hay nada, no es un aviso: ya estaba quitado)."""
    if "DemoSource" in pattern:
        return "DemoSource" in text
    if "Books to Scrape" in pattern:
        return "Books to Scrape (demo)" in text
    return re.search(r"\bmake demo\b|^demo:", text, re.MULTILINE) is not None


if __name__ == "__main__":
    sys.exit(main())
