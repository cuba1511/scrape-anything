PY ?= python3.12
VENV = .venv
BIN = $(VENV)/bin
PORT ?= 8000
S ?=

.PHONY: help setup run worker test scrape dry backfill crawl demo superuser shell recon capture db-up db-down check

help: ## Esta ayuda
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-11s\033[0m %s\n", $$1, $$2}'

setup: ## venv, dependencias, .env y migraciones (la primera vez)
	@command -v $(PY) >/dev/null || (echo "Falta $(PY): instala Python 3.12 o usa PY=python3 make setup" && exit 1)
	test -d $(VENV) || $(PY) -m venv $(VENV)
	$(BIN)/pip install -q --disable-pip-version-check -r requirements.txt
	test -f .env || cp .env.example .env
	$(BIN)/python manage.py migrate --noinput

run: ## Web en http://localhost:$(PORT) (PORT=9000 make run para otro)
	$(BIN)/python manage.py runserver $(PORT)

worker: ## Worker + programador de Celery (necesita Redis y CELERY_EAGER=false)
	$(BIN)/celery -A config worker -B -l info

test: ## Tests (sin red)
	$(BIN)/python manage.py test

check: ## Comprobaciones de Django y migraciones al día
	$(BIN)/python manage.py check
	$(BIN)/python manage.py makemigrations --check --dry-run

scrape: ## Rastrear una fuente ahora: make scrape S=<fuente>
	$(BIN)/python manage.py scrape $(S)

dry: ## Lo que daría una fuente, sin guardar: make dry S=<fuente>
	$(BIN)/python manage.py scrape $(S) --dry-run

backfill: ## Carga completa: make backfill S=<fuente>
	$(BIN)/python manage.py backfill $(S)

crawl: ## Lo que hace el programador: lanzar lo que toca
	$(BIN)/python manage.py crawl_all

demo: ## Rellenar con la fuente de ejemplo (books.toscrape.com, una página)
	$(BIN)/python manage.py scrape demo --force --max-pages 1

superuser: ## Usuario para /admin y /panel
	$(BIN)/python manage.py createsuperuser

shell: ## Shell de Django
	$(BIN)/python manage.py shell

recon: ## Analizar URLs con el robot del proyecto: make recon URLS="https://... https://..."
	$(BIN)/python tools/recon.py --out recon --bot-name "$$(grep -m1 '^SCRAPER_BOT_NAME=' .env | cut -d= -f2)" --contact "$$(grep -m1 '^SCRAPER_CONTACT=' .env | cut -d= -f2)" $(URLS)

capture: ## Guardar una respuesta real para los tests: make capture S=<fuente> URL="https://..." NAME=<fichero>
	$(BIN)/python manage.py capture_page $(S) "$(URL)" $(NAME)

db-up: ## Postgres y Redis en Docker (puertos 5433 y 6380)
	docker compose up -d

db-down:
	docker compose down
