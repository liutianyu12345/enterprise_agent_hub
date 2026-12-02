.PHONY: up down run-agent run-gateway test migrate

COMPOSE_PROJECT ?= agent-hub-workbench

up:
	docker compose -p $(COMPOSE_PROJECT) up -d --build --wait

down:
	docker compose -p $(COMPOSE_PROJECT) down

migrate:
	docker compose -p $(COMPOSE_PROJECT) run --rm agent python -m agent_service.workbench.migrate

run-agent:
	python -m uvicorn agent_service.server:app --host 127.0.0.1 --port 8000

run-gateway:
	cd gateway && go run .

test:
	python -m unittest discover -s tests -v
	cd gateway && go test ./...
