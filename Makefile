DOCKER ?= /Applications/Docker.app/Contents/Resources/bin/docker
COMPOSE = $(DOCKER) compose -p ledger-pulse

.PHONY: up down logs lint typecheck test benchmark tf-validate

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down -v

logs:
	$(COMPOSE) logs -f

lint:
	$(COMPOSE) run --rm --no-deps api ruff check app tests scripts

typecheck:
	$(COMPOSE) run --rm --no-deps api mypy --strict app tests scripts

test:
	$(COMPOSE) run --rm api pytest -v

benchmark:
	$(COMPOSE) run --rm api python scripts/run_benchmarks.py

tf-validate:
	$(DOCKER) run --rm -v "$(PWD)/infra/terraform:/workspace" -w /workspace hashicorp/terraform:1.9 fmt -check -recursive
	$(DOCKER) run --rm -v "$(PWD)/infra/terraform:/workspace" -w /workspace hashicorp/terraform:1.9 init -backend=false
	$(DOCKER) run --rm -v "$(PWD)/infra/terraform:/workspace" -w /workspace hashicorp/terraform:1.9 validate
