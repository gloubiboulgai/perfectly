.PHONY: up down logs configure backfill-feedback bench optimize lint test
up:        ; docker compose up --build -d
down:      ; docker compose down
logs:      ; docker compose logs -f
configure: ; uv run --env-file .env --group ops vivia-configure
backfill-feedback: ; uv run --env-file .env --group ops vivia-feedback-backfill
bench:     ; uv run --env-file .env --group dev vivia-bench
optimize:  ; uv run --env-file .env vivia-optimize $(FLUX)
lint:      ; uv run ruff check . && uv run ruff format --check .
test:      ; uv run pytest -q
