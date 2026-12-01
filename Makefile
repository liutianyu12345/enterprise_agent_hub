.PHONY: up down run-agent run-gateway test

up:
	docker compose up -d redis

down:
	docker compose down

run-agent:
	python -m uvicorn agent_service.server:app --host 127.0.0.1 --port 8000

run-gateway:
	cd gateway && go run .

test:
	python -m unittest discover -s tests -v
	cd gateway && go test ./...
