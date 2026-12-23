PYTHON ?= python3
VOLUME ?= 1
PAGE ?= 25
DB ?= kokusho_ocr
MODEL_REV := 339d8e458774f8f63b833135df16ccae500eb04a
MODEL := .tools/ndlocr-lite

# Prefer an existing project venv. uv otherwise keeps dependencies outside the checkout.
ifneq ($(wildcard .tools/venv/bin/python),)
OCR_PYTHON ?= .tools/venv/bin/python
else ifneq ($(shell command -v uv),)
OCR_PYTHON ?= uv run --quiet --no-project --python 3.12 --with-requirements ocr/requirements.txt python
else
OCR_PYTHON ?= $(PYTHON)
endif

.PHONY: setup pdf check ocr embedded batch import-pg links full test

check:
	$(OCR_PYTHON) -B ocr/run.py --check

pdf:
	$(OCR_PYTHON) -B ocr/download.py

setup: pdf $(MODEL)/src/deim.py ocr/page-extract ocr/extract-volume
	$(OCR_PYTHON) -B -c 'import cv2, numpy, onnxruntime, PIL, yaml'
	$(OCR_PYTHON) -B ocr/run.py --check

$(MODEL)/src/deim.py:
	@mkdir -p .tools
	@set -eu; \
	  tmp=$$(mktemp -d .tools/model.XXXXXXXX); \
	  trap 'rm -rf "$$tmp"' EXIT; \
	  git init -q "$$tmp/repo"; \
	  git -C "$$tmp/repo" fetch -q --depth 1 https://github.com/ndl-lab/ndlocr-lite.git $(MODEL_REV); \
	  git -C "$$tmp/repo" archive -o ../model.tar $(MODEL_REV) src/deim.py src/parseq.py src/config src/model LICENCE LICENCE_DEPENDENCEIES; \
	  mkdir -p $(MODEL); \
	  tar -xf "$$tmp/model.tar" -C $(MODEL)

ocr/page-extract: ocr/page-extract.swift
	swiftc $< -o $@

ocr/extract-volume: ocr/extract-volume.swift
	swiftc $< -o $@

ocr: ocr/page-extract $(MODEL)/src/deim.py
	$(OCR_PYTHON) -B ocr/run.py "$(VOLUME)" "$(PAGE)"

embedded: check ocr/extract-volume
	$(OCR_PYTHON) -B ocr/kokusho-db.py embedded

batch: ocr/page-extract ocr/extract-volume $(MODEL)/src/deim.py
	$(OCR_PYTHON) -B ocr/run.py --all

import-pg:
	$(OCR_PYTHON) -B ocr/import-pg.py "$(DB)"

links:
	$(PYTHON) -B scripts/work_links.py
	$(PYTHON) -B scripts/site_links.py

full:
	$(PYTHON) -B scripts/full_snapshot.py
	$(PYTHON) -B scripts/full_ocr.py
	$(PYTHON) -B scripts/full_catalog.py
	$(PYTHON) -B scripts/site_links.py
	$(PYTHON) -B -m unittest discover -s scripts

test: check
	$(PYTHON) -B -m unittest discover -s scripts
