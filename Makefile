.PHONY: up down logs configure backfill-feedback stats bench lint test
up:        ; docker compose up --build -d
down:      ; docker compose down
logs:      ; docker compose logs -f
configure: ; uv run --env-file .env --group ops vivia-configure
backfill-feedback: ; uv run --env-file .env --group ops vivia-feedback-backfill
stats:     ; uv run --group stats --with jupyterlab jupyter lab notebooks/openwebui_stats.ipynb
bench:     ; uv run --env-file .env --group dev vivia-bench benchmark_campaigns/default.toml
lint:      ; uv run ruff check . && uv run ruff format --check .
test:      ; uv run pytest -q
