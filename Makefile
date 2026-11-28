PY ?= python3.12
VENV = .venv
TEMPLATE_REQS = plugins/scrape-anything/skills/scrape-anything/assets/template/requirements.txt

.PHONY: test unit template venv validate

test: unit template ## Todo: reconocimiento, scaffold y la suite de la plantilla

unit: ## Tests del reconocimiento y del scaffold (sin dependencias)
	python3 -m unittest discover -s tests -v

venv: $(VENV)/.ok
$(VENV)/.ok: $(TEMPLATE_REQS)
	test -d $(VENV) || $(PY) -m venv $(VENV)
	$(VENV)/bin/pip install -q --disable-pip-version-check -r $(TEMPLATE_REQS)
	touch $@

template: venv ## La plantilla: genera un proyecto y pasa su check, sus migraciones y sus tests
	$(VENV)/bin/python tests/template_check.py

validate: ## Manifiestos del plugin y del marketplace
	claude plugin validate plugins/scrape-anything --strict
	claude plugin validate . --strict
