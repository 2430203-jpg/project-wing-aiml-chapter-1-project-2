.PHONY: install install-ml test lint demo demo-fire api dashboard ingest-unreal
install:
	pip install -e packages/schemas -e "python[dev]"
install-ml:
	pip install -e packages/schemas -e "python[ml,dev]"
test:
	python -m pytest packages/schemas/tests python/tests integration/tests -q
lint:
	ruff check packages python integration scripts
demo:
	python scripts/run_demo.py
demo-fire:
	python scripts/run_demo.py --scenario fire
api:
	uvicorn aerosentinel.api.app:app --reload --port 8000
ingest-unreal:
	python scripts/ingest_unreal_records.py --data unreal/AeroSentineal/Simulation/Datasets --watch
dashboard:
	npm --prefix dashboard run dev -- --host 127.0.0.1
