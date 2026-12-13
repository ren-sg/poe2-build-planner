.PHONY: help up down doctor sync sync-vendor audit check

help:
	@echo "PoE2 First-Principles Research Workbench"
	@echo "  make up           - Start Qdrant (and core Docker services)"
	@echo "  make down         - Stop Docker services"
	@echo "  make sync         - Run full LuaJIT ETL -> SQLite+FTS5 -> ModParser audit"
	@echo "  make sync-vendor  - Fast-forward pull PathOfBuilding-PoE2 & NeverSink-Filter-for-PoE2"
	@echo "  make audit        - Print ModParser red-mod coverage report"
	@echo "  make doctor       - Check Docker, Qdrant, RAM, vendor repos, and embedding server"
	@echo "  make check        - Run ruff lint and pytest"

up:
	docker compose up -d qdrant

down:
	docker compose down

sync:
	uv run workbench sync

sync-vendor:
	git -C vendor/PathOfBuilding-PoE2 pull --ff-only
	git -C vendor/NeverSink-Filter-for-PoE2 pull --ff-only

audit:
	uv run workbench audit

doctor:
	uv run workbench doctor

check:
	uv run ruff check src tests
	uv run pytest
