.DEFAULT_GOAL := check
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

LYCHEE ?= lychee
ACTIONLINT ?= actionlint

.PHONY: check lint typecheck test architecture build docs-check workflow-check shell-check

check: lint typecheck test docs-check workflow-check shell-check

lint:
	uv run --locked ruff check src scripts tests

typecheck:
	uv run --locked mypy

test:
	uv run --locked python -m pytest tests

architecture:
	uv run --locked python -m pytest tests/architecture/test_architecture.py

build:
	uv build

docs-check:
	git ls-files --cached --others --exclude-standard --deduplicate -z -- '*.md' | \
		while IFS= read -r -d '' path; do \
			if [ -f "$$path" ]; then printf '%s\0' "$$path"; fi; \
		done | xargs -0 $(LYCHEE) --offline --include-fragments --no-progress --format detailed

workflow-check:
	$(ACTIONLINT)

shell-check:
	bash -n scripts/vmp
