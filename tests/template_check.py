"""La plantilla, de verdad: genera proyectos en carpetas temporales y pasa sus tests.

1. Tal cual sale del scaffold (con la fuente de ejemplo): check, migraciones al día y la suite completa.
2. Como queda un proyecto real: sin la fuente de ejemplo (quitar_demo.py) y con el esquema de otro dominio. Los tests del motor y
   del catálogo tienen que seguir en verde: no pueden depender del esquema de ejemplo.

    .venv/bin/python tests/template_check.py      # con un Python que tenga las dependencias de la plantilla (make venv)
"""

import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "plugins", "scrape-anything", "skills", "scrape-anything", "scripts")
EVENTS_SCHEMA = '''FIELDS: tuple = (
    Field("starts_at", "Empieza", kind="datetime", filter="range", in_card=True),
    Field("venue", "Lugar", filter="contains", in_card=True),
    Field("free", "Gratis", kind="bool", filter="bool"),
)

CORE_FIELDS = {"image_url", "category", "description"}


def dedup_key(item):
    starts, venue = item.attributes.get("starts_at"), key_text(item.attributes.get("venue"))
    return f"{starts[:16]}|{venue}|{key_text(item.title)[:60]}" if starts and venue else None


def in_scope(item):
    return True, ""


'''


def scaffold(name: str, item: str, items: str) -> str:
    dest = os.path.join(tempfile.mkdtemp(), "proyecto")
    subprocess.run([sys.executable, os.path.join(SCRIPTS, "scaffold.py"), "--dest", dest, "--name", name, "--item", item, "--items", items],
                   check=True, stdout=subprocess.DEVNULL)
    return dest


def run_suite(dest: str, label: str) -> int:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    for command in (["manage.py", "check"], ["manage.py", "makemigrations", "--check", "--dry-run"], ["manage.py", "test"]):
        result = subprocess.run([sys.executable, *command], cwd=dest, env=env, capture_output=True, text=True)
        summary = [line for line in (result.stdout + result.stderr).splitlines() if re.match(r"^(Ran \d+|OK|FAILED|No changes|System check)", line)]
        print(f"[{label}] {' '.join(command[1:])}: {' · '.join(summary) or 'sin salida'}", flush=True)
        if result.returncode:
            print(result.stdout[-4000:], result.stderr[-6000:], sep="\n", file=sys.stderr)
            print(f"FALLA [{label}]: {' '.join(command)} en {dest}", file=sys.stderr)
            return result.returncode
    return 0


def main() -> int:
    as_scaffolded = scaffold("Comprobación", "elemento", "elementos")
    if run_suite(as_scaffolded, "tal cual"):
        return 1
    real = scaffold("Eventos Radar", "cita", "citas")
    subprocess.run([sys.executable, os.path.join(SCRIPTS, "quitar_demo.py"), real], check=True, stdout=subprocess.DEVNULL)
    schema_path = os.path.join(real, "catalog", "schema.py")
    with open(schema_path, encoding="utf-8") as handle:
        schema = handle.read()
    start, end = schema.index("FIELDS: tuple = ("), schema.index("FIELDS_BY_KEY = ")
    with open(schema_path, "w", encoding="utf-8") as handle:
        handle.write(schema[:start] + EVENTS_SCHEMA + schema[end:])
    if run_suite(real, "sin demo y otro dominio"):
        return 1
    print("Plantilla en verde en los dos casos")
    return 0


if __name__ == "__main__":
    sys.exit(main())
