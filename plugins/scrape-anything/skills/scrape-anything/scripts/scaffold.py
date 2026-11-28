#!/usr/bin/env python3
"""Crea un agregador nuevo desde la plantilla de Scrape Anything (assets/template).

    python3 scaffold.py --dest ~/Dev/pisoradar --name "PisoRadar" --item piso --items pisos \\
        [--slug pisoradar] [--bot-name PisoRadarBot] [--contact https://pisoradar.com/bot] [--description "Pisos de varios portales"]

Copia la plantilla, rellena los nombres, crea `.env` con una SECRET_KEY nueva y copia recon.py a tools/. No sobrescribe nada: si la
carpeta ya tiene alguno de los ficheros de la plantilla, para y dice cuáles. Solo biblioteca estándar.
"""

import argparse
import json
import os
import re
import secrets
import shutil
import sys
import unicodedata
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "..", "assets", "template")
RECON = os.path.join(HERE, "recon.py")
PLUGIN_JSON = os.path.join(HERE, "..", "..", "..", ".claude-plugin", "plugin.json")
TEXT_EXTENSIONS = {".py", ".md", ".txt", ".html", ".css", ".json", ".yml", ".yaml", ".toml", ".cfg", ".ini", ".example", ".js"}
TEXT_NAMES = {"Makefile", "Dockerfile", ".gitignore", ".dockerignore", ".env.example"}
SKIP = {"__pycache__", ".DS_Store", "db.sqlite3", ".venv", "staticfiles"}
ALLOWED_EXISTING = {".git", ".claude", ".DS_Store", "recon", ".idea", ".vscode"}  # Lo que puede haber ya en la carpeta destino


def slugify(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.lower()) or "agregador"


def bot_name_for(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    words = re.findall(r"[A-Za-z0-9]+", text)
    base = "".join(word[:1].upper() + word[1:] for word in words) or "Agregador"
    return base if base.lower().endswith("bot") else base + "Bot"


def plugin_version() -> str:
    try:
        with open(PLUGIN_JSON, encoding="utf-8") as handle:
            return json.load(handle).get("version", "dev")
    except (OSError, ValueError):
        return "dev"


def is_text(path: str) -> bool:
    name = os.path.basename(path)
    return name in TEXT_NAMES or os.path.splitext(name)[1] in TEXT_EXTENSIONS


def check_value(label: str, value: str) -> str:
    value = value.strip()
    if not value:
        raise SystemExit(f"{label} no puede estar vacío")
    if any(char in value for char in '"\\\n\r`'):
        raise SystemExit(f"{label} no puede llevar comillas dobles, barras invertidas, acentos graves ni saltos de línea: {value!r}")
    return value


def template_files() -> list:
    files = []
    for root, dirs, names in os.walk(TEMPLATE):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in sorted(names):
            if name in SKIP or name.endswith(".pyc"):
                continue
            path = os.path.join(root, name)
            files.append(os.path.relpath(path, TEMPLATE))
    return files


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Crea un agregador nuevo desde la plantilla de Scrape Anything")
    parser.add_argument("--dest", required=True, help="Carpeta del proyecto nuevo (no puede tener ya ficheros de la plantilla)")
    parser.add_argument("--name", required=True, help="Nombre del producto: «PisoRadar»")
    parser.add_argument("--item", required=True, help="Cómo se llama un elemento, en singular: «piso», «oferta», «evento»")
    parser.add_argument("--items", required=True, help="En plural: «pisos», «ofertas», «eventos»")
    parser.add_argument("--slug", help="Identificador corto (por defecto, el nombre en minúsculas sin espacios)")
    parser.add_argument("--bot-name", help="Nombre del robot en el User-Agent (por defecto <Nombre>Bot)")
    parser.add_argument("--contact", default="", help="URL o correo de contacto para el User-Agent (por defecto, SITE_URL)")
    parser.add_argument("--description", default="", help="Una frase: qué agrega y para quién")
    args = parser.parse_args(argv)

    name = check_value("--name", args.name)
    item = check_value("--item", args.item)
    items = check_value("--items", args.items)
    slug = slugify(args.slug or name)
    bot = re.sub(r"[^A-Za-z0-9_-]", "", args.bot_name or bot_name_for(name)) or "AgregadorBot"
    description = check_value("--description", args.description) if args.description.strip() else f"Agregador de {items} de varias fuentes"
    contact = args.contact.strip()
    if contact and any(char in contact for char in '"\\\n\r` '):
        raise SystemExit("--contact tiene que ser una URL o un correo, sin espacios ni comillas")

    dest = os.path.abspath(os.path.expanduser(args.dest))
    files = template_files()
    if os.path.exists(dest):
        if not os.path.isdir(dest):
            raise SystemExit(f"{dest} existe y no es una carpeta")
        extra = sorted(set(os.listdir(dest)) - ALLOWED_EXISTING)
        clashes = [path for path in files if os.path.exists(os.path.join(dest, path))]
        if clashes or extra:
            listed = ", ".join((clashes or extra)[:10])
            raise SystemExit(f"{dest} ya tiene contenido ({listed}). Usa una carpeta nueva o vacía: no se sobrescribe nada.")

    values = {
        "__SA_PROJECT_NAME__": name,
        "__SA_PROJECT_SLUG__": slug,
        "__SA_ITEM__": item,
        "__SA_ITEMS__": items,
        "__SA_BOT_NAME__": bot,
        "__SA_CONTACT__": contact,
        "__SA_DESCRIPTION__": description,
        "__SA_CREATED__": date.today().isoformat(),
        "__SA_VERSION__": plugin_version(),
    }
    leftovers = []
    for relative in files:
        source = os.path.join(TEMPLATE, relative)
        target = os.path.join(dest, relative)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if is_text(source):
            with open(source, encoding="utf-8") as handle:
                text = handle.read()
            for placeholder, value in values.items():
                text = text.replace(placeholder, value)
            if "__SA_" in text:
                leftovers.append(relative)
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(text)
        else:
            shutil.copyfile(source, target)
        shutil.copymode(source, target)

    os.makedirs(os.path.join(dest, "tools"), exist_ok=True)
    shutil.copyfile(RECON, os.path.join(dest, "tools", "recon.py"))
    with open(os.path.join(dest, ".env.example"), encoding="utf-8") as handle:
        env = handle.read()
    env = env.replace("SECRET_KEY=\n", f"SECRET_KEY={secrets.token_urlsafe(50)}\n", 1)
    with open(os.path.join(dest, ".env"), "w", encoding="utf-8") as handle:
        handle.write(env)

    if leftovers:
        print(f"AVISO: quedan marcadores sin rellenar en: {', '.join(leftovers)}", file=sys.stderr)
        return 1
    print(f"Creado {name} en {dest} ({len(files)} ficheros de la plantilla, versión {values['__SA_VERSION__']})")
    print(f"  {item} / {items} · robot: {bot}/1.0 (+{contact or 'SITE_URL'}) · slug: {slug}")
    print("Siguiente:")
    print(f"  cd {dest} && make setup && make test     # la base tiene que salir en verde antes de tocar nada")
    return 0


if __name__ == "__main__":
    sys.exit(main())
