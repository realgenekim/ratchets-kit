.PHONY: ratchets-tools ratchets-check
ratchets-tools:
	clojure -M:ratchets install-tools
ratchets-check:
	clojure -M:ratchets check
verify: ratchets-check
