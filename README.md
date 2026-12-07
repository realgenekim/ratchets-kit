# ratchets-kit

A shared kit of quality ratchets that any of Gene's repositories can inherit, so a hard-won fix in one repository
reaches every consumer automatically.

**Status: v1 implemented locally.** The design is the brain-fleet synthesis `~/handoffs/ratchets-kit-fleet-2026-12-07.md`
(sections 4 and 5 hold the v1 spec). It stays local with no remote until Gene answers decisions D-1 to D-3 (anvil-cos
numbers them 23 to 25). v1 accepts no waivers. See [INSTALL.md](INSTALL.md) for adoption and `make test` for executable witnesses.

## Purpose, in Gene's words (voice transcripts, 2026-12-07)

> "maybe one of an action item we should add is create the ratchets kit project so we can actually start
> accumulating something we can share across repos so that hard-won battles like this are are automatically
> inherited across all consumers."

> "Basically, the notion was that... ExtendStar will have their own RADCIPs built in and RADCIPs. And basically
> everything is data, just like RADCIP would want. lives because there's some things that don't have a home. Like
> crap run dryer, we don't have control over. So it would have things like crap run dryer and also other stuff that
> we have in our documentation. That could be enough of a design doc for how to build the RacketSplit. And we would
> just include it as DevStack Eden. And somehow this would expose tools that we could run. Oh, like another one would
> be directly included in force that Crapin and Dryer are run in our are run in our CI no, not the CI, but also in our
> local test"

(The transcript garbles some words. "RADCIPs" and "RacketSplit" mean ratchets / the ratchets kit, "DevStack Eden"
means deps.edn, and "crap run dryer" and "Crapin and Dryer" mean crapper and dryer.)

## Shape (from Gene's words; the fleet's design decides the details)

- A Clojure library that a consumer adds as a `deps.edn` git dependency.
- Ratchets are data (EDN): each one names its tool, its scope, its baseline file and its executable witness.
- It exposes runnable tools, such as Babashka tasks or a `:ratchets` alias, for example `check`, `update` and
  `install-tools`.
- It is the home for the checks that have no other home: it pins and wraps crapper and dryer, and it carries the
  documented ratchet conventions.
- It is enforced in LOCAL tests (the pre-push hook and the test target) as well as in CI.

## First source of reusable pieces

The pieces come from code-directory-cluster's quality ratchet once its blind-spot PRs land (branches `ratchet/*`,
2026-12-07):

- the `quality-check` / `quality-tools` Makefile targets;
- the pre-push step that judges the pushed commits;
- the CI step;
- the EDN baseline format with base-relative anti-increase;
- the no-waivers policy (Gene decision 24).

## Open questions for Gene

1. **Owner.** Which GitHub account owns this repository, and who creates it: Gene or skiff-cos? It stays local at
   `~/src/ratchets-kit` on Anvil until then.
2. **D-3, resolved.** Gene decision 25 A: build this new local repository; copy first, migrate later.
3. **D-2, resolved for v1.** Gene decision 24: no waivers. Any future authority mechanism remains a question for Gene.
4. **D-1.** What does "100%" mean: the gate runs locally and in CI, or full file coverage as well?

The verdict implementation is `resources/ratchets/driver/ratchet.py`; the Clojure entry point owns installation and
provenance checks. Analyzer pins live only in `resources/ratchets/tools.edn`. The EDN catalog carries EARS rules,
misreadings, live witnesses and planted RED/clean fixtures. Migration is tracked in
[the later consumer card](docs/cards/migrate-consumers.md). CSS, embedded strings, sum-CC, coverage, plugin loading
and automated bumps remain outside v1. No source repository was migrated.

v1b adds catalog objectives with executable RED/clean witnesses, consumer-declared first-party coverage
inventory, a generic merge-base shrink-only file-owner allowlist engine, and test-count/zero-scan guards.
See INSTALL.md for the EDN controls and summary formats. Analyzer pins use the realgenekim remotes because
CDC is the only blocking gate; tools.edn records why other copies use unclebob at the same SHAs.
The checks were copied and adapted from CDC, kiloclaw, and maven; their source repositories remain unchanged.
