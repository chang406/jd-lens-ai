.PHONY: install test run docker-build docker-run eval eval-compare

PY ?= python
PORT ?= 8000
IMAGE ?= jd-lens

install:
	$(PY) -m pip install -r requirements-dev.txt

test:
	$(PY) -m pytest

run:
	PYTHONPATH=src $(PY) -m uvicorn jdlens.web.app:app --host 127.0.0.1 --port $(PORT) --reload

docker-build:
	docker build -t $(IMAGE) .

docker-run:
	docker run --rm -p $(PORT):8000 $$( [ -f .env ] && echo --env-file .env ) $(IMAGE)

eval:
	PYTHONPATH=src $(PY) -m jdlens.eval --system ours --split all

# 초기 프로토타입과 비교: git worktree add ../jd-lens-prototype v1-archive
eval-compare:
	PYTHONPATH=src $(PY) -m jdlens.eval --system both --split all --prototype-dir ../jd-lens-prototype
