PYTHON ?= python3
DATA_DIR ?= ./.openswarm
HOST ?= 127.0.0.1
PORT ?= 8765

.PHONY: help test init serve demo docker-build docker-up docker-down
help:
	@printf '%s\n' 'test init serve demo docker-build docker-up docker-down'
test:
	$(PYTHON) -m unittest discover -s tests -v
init:
	$(PYTHON) -m openswarm init --data-dir $(DATA_DIR)
serve:
	$(PYTHON) -m openswarm serve --data-dir $(DATA_DIR) --host $(HOST) --port $(PORT)
demo:
	$(PYTHON) -m openswarm submit "OPEN-SWARM local demo task" --url http://$(HOST):$(PORT)
docker-build:
	docker compose build
docker-up:
	docker compose up -d
docker-down:
	docker compose down
