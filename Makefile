.PHONY: install run test migrate seed openapi
install:
	python -m pip install -r requirements.txt
run:
	uvicorn app.main:app --reload
migrate:
	alembic upgrade head
seed:
	python -m scripts.seed
test:
	pytest
openapi:
	python scripts/export_openapi.py
