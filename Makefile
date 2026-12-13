.PHONY: help up down doctor sync-vendor check

help:
	@echo "PoE2 First-Principles Research Workbench"
	@echo "  make up           - Start Qdrant (and core Docker services)"
	@echo "  make down         - Stop Docker services"
	@echo "  make sync-vendor  - Fast-forward pull PathOfBuilding-PoE2 & NeverSink-Filter-for-PoE2"
	@echo "  make doctor       - Check Docker, Qdrant, RAM, vendor repos, and embedding server"
	@echo "  make check        - Run ruff lint and pytest"

up:
	docker compose up -d qdrant

down:
	docker compose down

sync-vendor:
	git -C vendor/PathOfBuilding-PoE2 pull --ff-only
	git -C vendor/NeverSink-Filter-for-PoE2 pull --ff-only

doctor:
	uv run workbench doctor

check:
	uv run ruff check src tests
	uv run pytest
