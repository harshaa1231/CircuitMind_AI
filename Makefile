# CircuitMind (TESTING_EVAL.md §1). Python from .venv if present.
PY      ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
export PYTHONPATH := services/api
export CM_TOOLCHAIN ?= $(HOME)/Library/Arduino15/packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7

.PHONY: test test-unit test-golden test-oracle test-security golden-traces oracle goldens core \
        ref-build-check eval demo-cache dev-api dev-web security-remote

## make test = unit + golden/oracle + security (+ simverify once packages/simverify exists)
test: test-unit test-security
	@if [ -f packages/simverify/package.json ]; then npm --prefix packages/simverify test; fi

test-unit:
	$(PY) -m pytest services/api/tests $(wildcard services/build/tests) -q

test-security:
	$(PY) -I reference/security/test_security.py

test-golden: test-oracle
test-oracle:
	$(PY) -m pytest services/api/tests/test_golden.py -q

core:
	toolchain/build_core.sh

goldens:
	$(PY) scripts/make_goldens.py

golden-traces: reference/node_modules
	$(PY) scripts/golden.py traces

oracle:
	$(PY) scripts/golden.py oracle

reference/node_modules: reference/package.json
	npm --prefix reference ci || npm --prefix reference install
	@touch reference/node_modules

ref-build-check:
	$(PY) scripts/ref_build_check.py

eval:
	$(PY) eval/run_eval.py

demo-cache:
	$(PY) -m cm.cli demo-cache --all

dev-api:
	cd services/api && ../../$(PY) -m uvicorn app:app --reload --port 8000

dev-web:
	npm --prefix frontend/web run dev

security-remote:
	$(PY) scripts/security_remote.py
