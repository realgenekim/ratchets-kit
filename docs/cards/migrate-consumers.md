# Later card: migrate consumers onto ratchets-kit

Status: queued; not part of v1 construction. Owner: Gene to assign.

Copy first, migrate later (Gene, 2026-12-07 14:28Z). CDC's real checkouts and kaocha-sublime's `ratchet/` library
remain unchanged. Adopt CDC first using INSTALL.md, present the JS debt counts for Gene's decision, and preserve
its existing checks until the integration is reviewed. Move other consumers one at a time. Any kit bump exposing
new findings is HOLD for Gene with the count. No automatic baseline adoption and no waivers.

Acceptance: local verify, pushed snapshots and required CI use the same pinned kit; existing baselines need no
identity churn; newly visible findings receive an explicit decision; old copies retire only in the migration card.
