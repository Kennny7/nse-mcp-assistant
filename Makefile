.PHONY: sync lock up obs-up down test test-unit test-adversarial test-integration eval lint fmt demo verify migrate

UV_RUN := uv run --frozen

sync:
	uv sync --frozen --extra dev

lock:
	uv lock

up:
	docker compose up -d postgres redis qdrant
	docker compose run --rm api alembic upgrade head
	docker compose up -d api worker caddy

obs-up:
	docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d

down:
	docker compose -f docker-compose.yml -f docker-compose.observability.yml down

migrate:
	docker compose run --rm api alembic upgrade head

lint:
	$(UV_RUN) python scripts/check_no_embedded_db.py
	$(UV_RUN) ruff check src tests scripts
	$(UV_RUN) mypy src

fmt:
	$(UV_RUN) ruff format src tests scripts
	$(UV_RUN) ruff check --fix src tests scripts

test: test-unit test-adversarial

test-unit:
	$(UV_RUN) pytest tests/unit tests/eval --cov=src --cov-report=term-missing --cov-fail-under=80

test-adversarial:
	$(UV_RUN) pytest tests/adversarial -m adversarial

test-integration:
	$(UV_RUN) pytest tests/integration -m integration

eval:
	$(UV_RUN) python -m src.evaluation.cli $(if $(MODEL),--model "$(MODEL)",--all-configured) $(if $(REPLAY),--replay,)

demo:
	$(UV_RUN) python scripts/demo.py

verify:
	bash scripts/verify.sh
