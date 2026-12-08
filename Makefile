.PHONY: check lint-be format-be types-be lint-fe format-fe types-fe duplication duplication-be duplication-fe slop slop-be slop-fe audit-be audit-fe test

# Override BASE_REF to compare clones with a branch or commit; no saved baseline to go stale.
BASE_REF ?= HEAD

check:
	$(MAKE) -k lint-be format-be types-be lint-fe format-fe types-fe duplication slop audit-be audit-fe test

lint-be:
	uv run --locked ruff check src tests

format-be:
	uv run --locked ruff format --check src tests

types-be:
	uv run --locked mypy

lint-fe:
	npm --prefix web run lint

format-fe:
	npm --prefix web run format:check

types-fe:
	npm --prefix web run typecheck

duplication:
	$(MAKE) -k duplication-be duplication-fe

duplication-be:
	uv run --locked jscpd --baseline-from-ref "$(BASE_REF)" --fail-on-new-clones --fail-on-empty

# Keep frontend identifiers: color tokens and signal getters with different names are distinct.
duplication-fe:
	uv run --locked jscpd --config .jscpd.frontend.json --baseline-from-ref "$(BASE_REF)" --fail-on-new-clones --fail-on-empty

slop:
	$(MAKE) -k slop-be slop-fe

slop-be:
	AISLOP_NO_TELEMETRY=1 web/node_modules/.bin/aislop ci .

slop-fe:
	cd web && AISLOP_NO_TELEMETRY=1 node_modules/.bin/aislop ci .

audit-be:
	uv export --locked --no-hashes --no-emit-project -o .audit-requirements.txt > /dev/null
	uv run --locked pip-audit -r .audit-requirements.txt --disable-pip --no-deps --progress-spinner off

audit-fe:
	npm --prefix web audit --audit-level=low

test:
	uv run --locked pytest
	npm --prefix web test
