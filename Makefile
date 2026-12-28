PYTHON ?= python3
PORT ?= 8765

.PHONY: demo test validate lint

demo:
	$(PYTHON) -m creditlens.web_ui --demo --port $(PORT)

test:
	$(PYTHON) -m unittest discover -s tests

validate:
	$(PYTHON) scripts/run_validation.py --cp3 --model qwen3:30b-a3b --provider ollama
	$(PYTHON) -m creditlens.financial_checks
	$(PYTHON) -m creditlens.evaluate_app
	$(PYTHON) -m creditlens.court_report
	$(PYTHON) -m creditlens.court_demo

lint:
	ruff check .
	ruff format --check .
