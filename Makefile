RATCHETS_TEST_PYTHON ?= /var/tmp/forge/rexaudit/venv/bin/python
.PHONY: test ratchets-check
ratchets-check:
	RATCHETS_BASE_REF="$${RATCHETS_BASE_REF:-$${QUALITY_BASE_REF:-HEAD}}" clojure -M:check
test: ratchets-check
	$(RATCHETS_TEST_PYTHON) -m unittest discover -s test -p 'test_*.py' -v
