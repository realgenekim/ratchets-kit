# Inherit the kit

Add this alias to the consumer's root `deps.edn` (a new root file is fine for a Python repository):

```clojure
{:aliases
 {:ratchets
  {:extra-deps {io.github.realgenekim/ratchets-kit {:local/root "../ratchets-kit"}}
   :main-opts ["-m" "ratchets.main"]}}}
```

Once Gene chooses the remote owner, replace `:local/root` with `:git/url` and an exact `:git/sha`.
The kit currently has no remote. Consumers do not pin analyzers: `resources/ratchets/tools.edn` owns those pins.

1. Copy `resources/ratchets/consumer/ratchets.mk` into the consumer and include it from its Makefile. Its
   `verify: ratchets-check` prerequisite makes the full check part of local verification.
2. Copy `pre-push` into the consumer's hooks directory, make it executable, and configure `core.hooksPath` if
   needed. Merge it with existing hooks rather than replacing their checks. It checks every introduced commit
   in a clean detached worktree against `merge-base(commit, origin/main)`. A missing base fails closed.
3. Copy the steps from `ci-step.yml` into required CI, after checkout with `fetch-depth: 0` and Clojure setup.
4. Copy `ratchets.example.edn` to `ratchets.edn` and set source roots/globs, limit, dryer options, baseline paths,
   and the Clojure source root used to group mass disappearances. Scope is a vector of repository-relative glob
   patterns; language globs select files within scope. Omit `:languages` to select all supported extensions.
5. Run `clojure -M:ratchets install-tools`, then `clojure -M:ratchets update` **once for first adoption** to record
   today's findings. First adoption records debt; it never rewrites sources. Review and commit the full inventory
   and baselines with the integration. No waivers are accepted. An existing empty CDC `:waivers {}` is readable;
   nonempty waiver maps are refused. Generated baselines omit that key.
6. Run `clojure -M:ratchets check` or `make verify`. Set `RATCHETS_BASE_REF` (or legacy `QUALITY_BASE_REF`) to the
   trusted base revision to prevent baseline increases. CI requires a base. Local checks print a note if absent.

A kit bump that makes new findings visible is **HOLD for Gene**, with the finding count. Do not run `update` to
make such a bump green. Existing debt may shrink or disappear (STALE is a note); use `update` to lock in that gain.
Updates retain the mass-vanish guard. Both old and proposed baselines are judged during a base-relative check.

`check` and `update` run the same full scan locally and in CI. `explain` prints the EDN catalog. Tool installation
uses `python3 -m venv`, falling back to `--without-pip` and an existing `pip --python` when ensurepip is unavailable.
The cache is `~/.cache/ratchets-kit/<first 12 SHA-256 characters of tools.edn>`. Installation is idempotent and
checks installed git provenance. A missing or mismatched installation refuses with:

```
run: clojure -M:ratchets install-tools
```

For this checkout, `clojure -M:check --base-ref HEAD` checks the current configuration; `clojure -M:check install-tools`
is also supported. The kit's tests run with `make test`; set `RATCHETS_TEST_PYTHON` to a Python with the pinned
packages when the audit venv is unavailable. `CRAPPER` and `DRYER` may select another provenance-checked installation.
Temporary files on this Anvil deployment live under `/var/tmp/forge`; create that directory on other machines.

Baseline keys and EDN data shapes follow CDC: complexity maps use language + qualified function identity,
while duplicate sets hold sorted pairs of file + function identities. No line numbers enter keys. JS is scanned
once per analyzer as byte-preserving unwrapped TypeScript, then identities map back to the original `.js` paths.
Unsupported files, language exclusions, unwrap failures, name collisions, and JS files with no reported functions
are visible in the inventory. This is not a coverage claim: CSS, embedded programs and extensionless Python remain
outside v1. See `resources/ratchets/catalog.edn` for executable witnesses.

To add a catalog ratchet backed by the existing driver, add one catalog record pointing to `test_catalog` and
one fixture directory containing `red/`, `clean/`, and `expected.txt` (the expected refusal message). The catalog
test discovers and executes those twins automatically. A new measurement rule still requires its driver implementation.

Consumer controls (v1b) are data in `ratchets.edn`:

```clojure
:coverage {:roots ["src" "bin"]
           :suffixes [".clj" ".py" ".css" ""]
           :exemptions {"src/vendor/*" "Vendored dependencies."
                        "src/*.css" "Stylesheets are outside analyzer support."}}
:boundaries [{:id :boundary/direct-io
              :pattern {:token "direct_io"} ; alternatively {:regex "..."}
              :scope ["src/**/*.py"]
              :allowlist "quality/direct-io.edn"}]
:test-floor {:min-tests 100 :count 105}
```

Coverage roots and suffixes define first-party inventory independently of analyzer language globs.
Use `""` for extensionless files. Every included file must be analysed or match an exemption with a
nonblank reason. Exemptions are printed; unsupported or excluded files without a reason refuse.
Every scan must select at least one file. Legacy consumers without `:coverage` retain their `:scope`
inventory, with unsupported files now refusing instead of silently passing.

Boundary owners are repository-relative **file paths**, stored as an EDN set of strings (`#{"src/old.py"}`).
Patterns scan file text, including comments and strings; token matching uses identifier boundaries.
Declare initial debt explicitly at adoption. `check` and `update` require `--base-ref REF` or
`RATCHETS_BASE_REF` / `QUALITY_BASE_REF`, compare against `git merge-base HEAD REF`, and refuse any added
owner (including an allowlist newly introduced with debt). Establish initial debt in a reviewed adoption
commit before enabling the rule. `update` only removes owners whose occurrences disappeared, and never
adds occurrences. Scope is a list of root paths or Python Path glob patterns. A zero-file boundary scan refuses.

The `:embedded-js-css` boundary uses Babashka (`bb` on PATH) and its bundled rewrite-clj reader to scan
string literals in `.clj`, `.cljc`, and `.cljs` files. Its baseline is a map such as
`{"src/old.clj" 2}`, counting each matching literal once. Configure Datastar attribute keys with
`:pattern {:embedded-js-css {:exempt-attributes ["data-on-*" "data-signals"]}}`.
The trailing `*` matches an attribute key prefix. Use the same reviewed adoption process as other boundaries,
then run `update` whenever counts drop to record the lower ceiling.

Pass the current runner count with `check --test-count N` and declare `:test-floor {:min-tests 100}`.
`:count` in the example is useful for generated consumer data and fixtures; regenerate it after each run.
Instead of passing a runner count, use `:test-floor {:min-tests 100 :runner :unittest :summary "test.log"}`.
Supported summaries: `:unittest` (`Ran N tests in ...s` plus `OK`, subtracting skipped/expected failures),
`:kaocha` (`N tests, ...`), `:pytest` (`N passed`), or `:junit` (one `<testsuite tests="N">`, subtracting skipped tests).
A missing or ambiguous summary refuses. Run the runner successfully first, then check its captured summary;
a count is evidence of execution, not a replacement for the runner's success verdict. Set positive floors.

Catalog additions require a one-sentence `:objective`, `:ears`, a real `:witness` test, `:fixture` with RED
and clean twins, and `:since "v1"`. `make test` executes every catalog fixture and refuses missing links or
objectives. The kit's `catalog-meta` planted fixture verifies the meta-check itself refuses a missing objective.
