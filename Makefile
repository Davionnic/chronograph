.PHONY: install dev-backend dev-frontend test lint typecheck demo clean

install:
	python -m venv .venv
	.venv/Scripts/pip install -e ".[dev]"
	cd frontend && npm install

dev-backend:
	.venv/Scripts/uvicorn chronograph.main:app --reload --port 8000

dev-frontend:
	cd frontend && npm run dev

test:
	.venv/Scripts/pytest backend/tests -v

lint:
	.venv/Scripts/ruff check backend

typecheck:
	.venv/Scripts/mypy backend/chronograph

demo:
	.venv/Scripts/chronograph demo

build-frontend:
	cd frontend && npm run build

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache chronograph.db frontend/dist
