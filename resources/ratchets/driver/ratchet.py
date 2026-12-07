#!/usr/bin/env python3
"""Check or update the CI complexity and duplicate-pair baselines."""

# INTENT: CD-QUALITY-RATCHET-001
CONTROL_OBJECTIVE = "Function cyclomatic complexity and code duplication never grow past the committed baseline."

import argparse
import ast
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import fnmatch
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from time import monotonic

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = "clj-web-app/resources/public"
CLJ = "clj-web-app/src"
SCOPE = ("bin", "*.py", CLJ, PUBLIC)
# A mass-vanish check needs a population: in a small group, fixing one entry is not a broken scan.
MASS_VANISH_MIN_GROUP = 10
LIMIT = 15
TOOLS = {}
CONFIG = {}
SKIP_DIRS = set(
    ".clj-kondo .git .hg .idea .metrics .svn .venv __pycache__ __tests__ build coverage "
    "dist node_modules out spec specs target test testdata tests vendor venv".split()
)
CLJ_EXTENSIONS = {".clj", ".cljs", ".cljc", ".cljd", ".bb"}
JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs"}
SCRIPT_EXTENSIONS = JS_EXTENSIONS | {".ts", ".tsx", ".mts", ".cts"}
EDN_TOKEN = re.compile(r'\s+|,+|;[^\n]*|"(?:\\.|[^"\\])*"|#\{|[{}\[\]]|[^\s,;{}\[\]"]+')


# INTENT: CD-QUALITY-RATCHET-001
def quality_venv():
    manifest = Path(__file__).parents[1] / "tools.edn"
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()[:12]
    return Path.home() / ".cache/ratchets-kit" / digest


def read_edn(text):
    """Read the data types emitted by the pinned tools and used by our baselines."""
    tokens = []
    end = 0
    for match in EDN_TOKEN.finditer(text):
        token = match[0]
        if match.start() != end:
            raise ValueError("invalid EDN token")
        end = match.end()
        if not (token.isspace() or token.startswith((",", ";"))):
            tokens.append(token)
    if end != len(text):
        raise ValueError("invalid EDN token")

    stack = [(None, [])]
    for token in tokens:
        if token in ("{", "#{", "["):
            stack.append((token, []))
            continue
        if token in ("}", "]"):
            opener, values = stack.pop()
            if opener is None or (opener == "[") != (token == "]"):
                raise ValueError("mismatched EDN delimiters")
            if opener == "{":
                if len(values) % 2:
                    raise ValueError("EDN map is missing a value")
                value = dict(zip(values[::2], values[1::2]))
                unique = len(values) // 2
            elif opener == "#{":
                value = set(values)
                unique = len(values)
            else:
                value = tuple(values)
                unique = len(values)
            if len(value) != unique:
                raise ValueError("repeated EDN key or set member")
        elif token.startswith('"'):
            value = json.loads(token)
        elif token.startswith(":"):
            value = token
        elif token == "nil":
            value = None
        elif re.fullmatch(r"-?\d+", token):
            value = int(token)
        elif re.fullmatch(r"-?\d+\.\d+", token):
            value = float(token)
        else:
            raise ValueError(f"unsupported EDN token {token}")
        stack[-1][1].append(value)
    if len(stack) != 1 or len(stack[0][1]) != 1:
        raise ValueError("expected exactly one complete EDN value")
    return stack[0][1][0]


def quoted(value):
    return json.dumps(value, ensure_ascii=False)


def baseline_path(kind):
    return CONFIG.get(":baselines", {}).get(":" + kind, f"quality/{kind}-baseline.edn")


def edn_key(key):
    if isinstance(key, tuple):
        return "[" + " ".join(map(quoted, key)) + "]"
    return quoted(key)


def render_baseline(kind, entries, waivers=None):
    lines = [f"{{:tool-commit {quoted(TOOLS[kind][1])}", f" :scope {edn_key(SCOPE)}", " :entries " + ("{" if kind == "crap" else "#{")]
    for key in sorted(entries):
        lines.append("  " + edn_key(key) + (f" {entries[key]}" if kind == "crap" else ""))
    return "\n".join(lines + [" }}", ""])


def parse_baseline(kind, text):
    data = read_edn(text)
    if data.get(":waivers"):
        raise ValueError("waivers are not accepted (Gene decision 24)")
    if set(data) - {":tool-commit", ":scope", ":entries", ":waivers"} or data.get(":tool-commit") != TOOLS[kind][1] or data.get(":scope") != SCOPE:
        raise ValueError(f"{baseline_path(kind)} has an invalid header or tool pin")
    entries = data[":entries"]
    if not isinstance(entries, dict if kind == "crap" else set):
        raise ValueError("invalid baseline entries")
    if kind == "crap" and any(type(v) is not int or v <= LIMIT for v in entries.values()):
        raise ValueError("baseline complexities must exceed the limit")
    return entries, {}


def walk_files(root, patterns, skip=True):
    files = set()
    for pattern in patterns:
        for path in root.glob(pattern):
            candidates = path.rglob("*") if path.is_dir() else [path]
            for f in candidates:
                if f.is_file() and (not skip or not set(f.relative_to(root).parts) & SKIP_DIRS):
                    files.add(f)
    return sorted(files)


def source_files(root):
    coverage = CONFIG.get(":coverage")
    if coverage is None:
        return walk_files(root, SCOPE)
    files = walk_files(root, coverage[":roots"], skip=False)
    suffixes = coverage[":suffixes"]
    return [f for f in files if f.suffix in suffixes]


def inventory_files(root, files):
    exemptions = CONFIG.get(":coverage", {}).get(":exemptions", {})
    if any(not isinstance(reason, str) or not reason.strip() for reason in exemptions.values()):
        raise ValueError("coverage exemption requires a reason")
    selected = []
    for f in files:
        rel = f.relative_to(root).as_posix()
        reason = next((v for pattern, v in exemptions.items() if fnmatch.fnmatchcase(rel, pattern)), None)
        if reason:
            print(f"NOT ANALYSED ({reason}): {rel}")
        else:
            selected.append(f)
    return selected


def relative_file(root, path):
    path = root / path
    if not path.is_file():
        raise ValueError(f"source file from report is missing: {path}")
    return path.resolve().relative_to(root).as_posix()


def module_paths(root, files):
    modules = {}
    for path in files:
        suffix = path.suffix
        if suffix not in SCRIPT_EXTENSIONS | {".py"}:
            continue
        relative = path.relative_to(root)
        name = relative.with_suffix("").as_posix()
        name = name.split("/src/", 1)[-1]
        if suffix == ".py":
            name = name.removesuffix("/__init__")
        dotted = name.replace("/", ".")
        if dotted in modules:
            raise ValueError(f"ambiguous crapper module name: {dotted}")
        modules[dotted] = (relative.as_posix(), suffix)
    return modules


def crapper_report(text, root, files):
    modules = module_paths(root, files)
    prefix = root.as_posix().replace("/", ".") + "."
    entries = read_edn(text)[":entries"]
    if not isinstance(entries, tuple) or not entries:
        raise ValueError("crapper returned no function entries")
    result, seen_js = {}, set()
    for entry in entries:
        name, namespace, cc = (entry[field] for field in (":name", ":namespace", ":complexity"))
        if not isinstance(name, str) or not isinstance(namespace, str) or type(cc) is not int or cc < 1:
            raise ValueError(f"invalid crapper entry {entry!r}")
        module = namespace.removeprefix(prefix)
        if root == Path("/"):
            module = module.lstrip(".")
        search = module
        while search and search not in modules:
            search = search.rpartition(".")[0]
        if search:
            path, suffix = modules[search]
            language = "python" if suffix == ".py" else "typescript"
            if suffix in JS_EXTENSIONS:
                language = "javascript"
                seen_js.add(path)
            owner = path + module[len(search):]
        else:
            if namespace.startswith((".", "/")):
                raise ValueError(f"cannot map crapper namespace to a source file: {namespace}")
            language, owner = "clojure", namespace
        key = f"{language} {owner}::{name}"
        if key in result and language in {"javascript", "typescript"}:
            print(f"NOT ANALYSED (name collisions): {key}")
            raise ValueError("name collisions")
        result[key] = max(cc, result.get(key, 0))
    return result, seen_js


CLJ_TOKEN = re.compile(
    r'\s+|,+|;[^\n]*|#?"(?:\\.|[^"\\])*"|\\(?:[^\w\s]|[^\s,;(){}\[\]]+)'
    r'|#_|[(){}\[\]^]|[^\s,;(){}\[\]^"]+'
)
CLOSER = {"(": ")", "[": "]", "{": "}"}
NAMED_FORM = re.compile(r"(?:[^/]+/)?(?:>?def[\w*!+?-]*|deftask)")


def clojure_spans(source):
    """Index balanced source forms for dryer spans. Preserve Clojure tokens without evaluating them."""
    tokens = [match for match in CLJ_TOKEN.finditer(source)
              if not (match[0].isspace() or match[0].startswith((",", ";")))]
    ends, parents, stack = {}, {}, []
    for i, token in enumerate(tokens):
        if token[0] in CLOSER:
            parents[i] = stack[-1] if stack else None
            stack.append(i)
        elif token[0] in CLOSER.values():
            if not stack or CLOSER[tokens[stack[-1]][0]] != token[0]:
                raise ValueError("unbalanced Clojure form")
            ends[stack.pop()] = i
    if stack:
        raise ValueError("unclosed Clojure form")
    return tokens, ends, parents


def clojure_identity(tokens, ends, parents, i):
    head = tokens[i + 1][0]
    j = i + 2
    while tokens[j][0] in ("^", "#_"):
        metadata = j + 1
        j = ends.get(metadata, metadata) + 1
    if NAMED_FORM.fullmatch(head) and j < ends[i] and re.fullmatch(r'[^"(){}\[\]]+', tokens[j][0]):
        name = tokens[j][0]
        if head.split("/")[-1] == "defmethod":
            dispatch = " ".join(token[0] for token in tokens[j + 1:ends.get(j + 1, j + 1) + 1])
            name += " " + dispatch
        return name
    parent = parents[i]
    if parent is not None and j < ends[i] and tokens[j][0] == "[":
        # Dryer emits individual lifecycle methods. Qualify them with the enclosing type and interface.
        carrier = tokens[parent + 1][0].split("/")[-1]
        sibling = parent + (2 if carrier == "reify" else 3)
        interface = None
        owner_index = parent
        if carrier in ("reify", "proxy"):
            owner_index = parents[parent]
        if carrier == "proxy":
            interfaces = parent + 2
            interface = " ".join(token[0] for token in tokens[interfaces:ends[interfaces] + 1])
        while sibling < i:
            token = tokens[sibling][0]
            if sibling not in ends and token not in ("^", "#_"):
                interface = token
            sibling = ends.get(sibling, sibling) + 1
        owner = clojure_identity(tokens, ends, parents, owner_index) if owner_index is not None else None
        return ".".join(part for part in (owner, interface, head) if part)
    digest = hashlib.sha256(" ".join(t[0] for t in tokens[i:ends[i] + 1]).encode()).hexdigest()
    return f"{head}@{digest}"


def clojure_forms(source):
    tokens, ends, parents = clojure_spans(source)
    # The report supplies line spans as lookup coordinates. They never enter baseline keys.
    newlines = [m.start() for m in re.finditer("\n", source)]
    forms = defaultdict(list)
    for i, end in ends.items():
        if tokens[i][0] == "(" and end > i + 1:
            start_line = bisect_left(newlines, tokens[i].start()) + 1
            end_line = bisect_left(newlines, tokens[end].start()) + 1
            forms[start_line].append((end_line, i))
    return tokens, ends, parents, forms


def python_forms(source):
    def visit(node, owners):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                name = (*owners, child.name)
                if not isinstance(child, ast.ClassDef):
                    yield (child.lineno, child.end_lineno), ".".join(name)
                yield from visit(child, name)
            else:
                yield from visit(child, owners)
    return dict(visit(ast.parse(source), ()))


def dryer_report(text, root):
    candidates = read_edn(text)[":candidates"]
    if not isinstance(candidates, tuple):
        raise ValueError("invalid dryer candidate list")
    sources = {}

    def endpoint(span, language):
        path = relative_file(root, span[":file"])
        start, end = span[":start-line"], span[":end-line"]
        if path not in sources:
            source = (root / path).read_text(encoding="utf-8")
            if language == "clojure":
                sources[path] = clojure_forms(source)
            elif language == "python":
                sources[path] = python_forms(source)
            else:
                sources[path] = script_forms(source)
        if language == "clojure":
            tokens, ends, parents, forms = sources[path]
            matches = [index for line, index in forms[start] if line == end]
            name = clojure_identity(tokens, ends, parents, matches[0]) if len(matches) == 1 else None
        else:
            name = sources[path].get((start, end))
        if not name:
            raise ValueError(f"cannot identify dryer form at {path}:{start}-{end}")
        return f"{path}::{name}"

    result = set()
    for candidate in candidates:
        pair = tuple(sorted(endpoint(candidate[side], candidate[":language"]) for side in (":left", ":right")))
        if pair in result or pair[0] == pair[1]:
            raise ValueError(f"ambiguous dryer pair {edn_key(pair)}")
        result.add(pair)
    return result


def run_tool(kind, root, scratch, paths):
    name, _ = TOOLS[kind]
    tool = os.environ.get(name.upper()) or str(quality_venv() / "bin" / name)
    venv = Path(tool).absolute().parent.parent
    records = list(venv.glob(f"lib/python*/site-packages/{name}-*.dist-info/direct_url.json"))
    if not Path(tool).is_file() or len(records) != 1 or json.loads(records[0].read_text()).get("vcs_info", {}).get("commit_id") != TOOLS[kind][1]:
        raise ValueError("run: clojure -M:ratchets install-tools")
    options = ["--no-coverage"] if kind == "crap" else ["--threshold", str(CONFIG.get(":dryer", {}).get(":threshold", 0.82)), "--min-lines", str(CONFIG.get(":dryer", {}).get(":min-lines", 4)), "--min-nodes", str(CONFIG.get(":dryer", {}).get(":min-nodes", 20))]
    result = subprocess.run([tool, "--root", str(scratch), *options, *map(str, paths)],
                            cwd=root, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"{name} failed ({result.returncode}): {result.stderr.strip() or result.stdout.strip()}")
    report = scratch / ".metrics" / f"{kind}.edn"
    # Keep parser warnings visible even when the tool exits successfully.
    for line in result.stderr.splitlines():
        if line != f"Wrote {report.resolve()}":
            print(line, file=sys.stderr)
    return report.read_text(encoding="utf-8")


from tree_sitter_language_pack import get_parser
FUNCS = {"function_expression", "arrow_function"}
PARSER = get_parser("javascript")

def callee_fn(call):
    """The function node if `call` is an immediately invoked function, else None."""
    fn = call.child_by_field_name("function")
    while fn is not None and fn.type == "parenthesized_expression":
        fn = fn.named_children[0] if fn.named_children else None
    if fn is not None and fn.type in FUNCS:
        body = fn.child_by_field_name("body")
        if body is not None and body.type == "statement_block":
            return body
    return None


def find_iife_body(stmt):
    """First IIFE reachable from a statement without entering any function body."""
    stack = [stmt]
    while stack:
        node = stack.pop(0)
        if node.type == "call_expression":
            body = callee_fn(node)
            if body is not None:
                return body
        if node.type in FUNCS or node.type in ("function_declaration", "class_declaration", "method_definition"):
            continue
        stack.extend(node.children)
    return None


def unwrap(src: bytes):
    """Blank every byte of a top-level IIFE statement except its body block (recursively for IIFEs at the top
    of that body). Byte offsets and newlines are preserved, so line numbers do not move."""
    out = bytearray(src)
    count = 0

    def blank(a, b):
        for i in range(a, b):
            if out[i] not in (10, 13):
                out[i] = 32

    def visit(container):
        nonlocal count
        for stmt in container.named_children:
            if stmt.type not in ("expression_statement", "lexical_declaration", "variable_declaration"):
                continue
            body = find_iife_body(stmt)
            if body is None:
                continue
            count += 1
            blank(stmt.start_byte, body.start_byte)
            blank(body.end_byte, stmt.end_byte)
            visit(body)

    tree = PARSER.parse(src)
    visit(tree.root_node)
    return bytes(out), count, tree.root_node.has_error


def script_forms(source):
    data = source.encode()
    parser = get_parser("typescript")
    tree = parser.parse(data)
    newlines = [i for i, byte in enumerate(data) if byte == 10]
    result = {}
    def visit(node, owners=()):
        name = node.child_by_field_name("name")
        isfn = node.type in {"function_declaration", "function_expression", "arrow_function", "method_definition"}
        if isfn:
            if name is None and node.parent.type == "variable_declarator":
                name = node.parent.child_by_field_name("name")
            if name is not None:
                owners = (*owners, name.text.decode())
                # Byte offsets are stable; avoid the pinned binding's Point accessor corruption on large trees.
                span = (bisect_left(newlines, node.start_byte) + 1, bisect_left(newlines, node.end_byte) + 1)
                result[span] = ".".join(owners)
                if node.parent.type in {"variable_declarator", "public_field_definition", "property_definition"}:
                    parent = node.parent
                    result[(bisect_left(newlines, parent.start_byte) + 1, bisect_left(newlines, parent.end_byte) + 1)] = ".".join(owners)
        for child in node.named_children:
            visit(child, owners)
    visit(tree.root_node)
    return result


def prepare_source(root, f, work, mapped, paths, unaccounted):
    rel = f.relative_to(root).as_posix()
    language = next((lang for lang, globs in CONFIG.get(":languages", {}).items() if any(f.match(g) for g in globs)), None)
    if CONFIG.get(":languages") and language is None:
        print(f"NOT ANALYSED (outside language globs; no exemption): {rel}")
        unaccounted.append(rel)
        return
    if f.suffix in JS_EXTENSIONS:
        new, _, error = unwrap(f.read_bytes())
        if error:
            print(f"NOT ANALYSED (JavaScript unwrap failed): {rel}")
            raise ValueError("JavaScript unwrap failed")
        dest = (work / "source" / rel).with_suffix(".ts")
        if dest in mapped:
            print(f"NOT ANALYSED (name collisions): {rel}")
            raise ValueError("name collisions")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(new)
        mapped[dest] = f
        paths.append(dest)
    elif f.suffix in CLJ_EXTENSIONS | {".py", ".ts", ".tsx"}:
        if f.suffix == ".py":
            ast.parse(f.read_text(encoding="utf-8"))
        paths.append(f)
    else:
        print(f"NOT ANALYSED (unsupported file; no exemption): {rel}")
        unaccounted.append(rel)


def scan(root):
    files = source_files(root)
    selected = inventory_files(root, files)
    if not selected:
        print(f"ANALYSED 0 of {len(files)} first-party files")
        raise ValueError("0 files scanned; refusing vacuous pass")
    unaccounted = []
    complexity, pairs = {}, set()
    analysed = []
    print(f"INVENTORY: {len(files)} scoped files")
    with tempfile.TemporaryDirectory(prefix="ratchets-", dir="/var/tmp/forge") as directory:
        work = Path(directory)
        mapped = {}
        paths = []
        for f in selected:
            prepare_source(root, f, work, mapped, paths, unaccounted)
        if not paths:
            print(f"ANALYSED 0 of {len(files)} first-party files")
            raise ValueError("0 files scanned; refusing vacuous pass")
        # One invocation per analyzer; JS appears only as its unwrapped shadow.
        reports = {kind: run_tool(kind, root, work / kind, paths) for kind in TOOLS}
        # Map shadow identities before they leave the scanner.
        # Parse reports against a common filesystem root, then restore original identities.
        common = Path("/")
        c, _ = crapper_report(reports["crap"], common, paths)
        d = dryer_report(reports["dry"], common)
        def restore(key):
            for shadow, original in mapped.items():
                key = key.replace(shadow.as_posix().lstrip("/"), original.relative_to(root).as_posix())
            key = key.replace(root.as_posix().lstrip("/") + "/", "")
            if key.startswith("typescript ") and any((" " + f.relative_to(root).as_posix() + "::") in key for f in mapped.values()):
                key = "javascript " + key.split(" ", 1)[1]
            return key
        for key, cc in c.items():
            key = restore(key)
            if key in complexity:
                print("NOT ANALYSED (name collisions): " + key)
                raise ValueError("name collisions")
            complexity[key] = cc
        pairs = {tuple(sorted(restore(k) for k in pair)) for pair in d}
        for f in paths:
            original = mapped.get(f, f)
            rel = original.relative_to(root).as_posix()
            if f in mapped and not any((" " + rel + "::") in k for k in complexity):
                print(f"NOT ANALYSED (no functions after unwrap): {rel}")
                unaccounted.append(rel)
            else:
                analysed.append(rel)
        print(f"ANALYSED {len(analysed)} of {len(files)} first-party files")
        for rel in analysed:
            print("  " + rel)
    if unaccounted:
        raise ValueError("unaccounted first-party files: " + ", ".join(unaccounted))
    print(f"{len(complexity)} complexity keys, {sum(c > LIMIT for c in complexity.values())} over {LIMIT}, {len(pairs)} duplicate pairs")
    return complexity, pairs


def body_name(key):
    language, _, qualified = key.partition(" ")
    return language, qualified.split("::", 1)[1]


def complexity_changes(current, baseline):
    """Return growth, stale entries and missing keys after matching unambiguous moves."""
    over_limit = {key: cc for key, cc in current.items() if cc > LIMIT}
    vanished = defaultdict(list)
    arrived = defaultdict(list)
    for key in baseline.keys() - current.keys():
        vanished[body_name(key)].append(key)
    for key in over_limit.keys() - baseline.keys():
        arrived[body_name(key)].append(key)

    moved_from, moved_to = {}, set()
    for name in vanished.keys() & arrived.keys():
        old_keys, new_keys = vanished[name], arrived[name]
        if len(old_keys) == len(new_keys) == 1:
            old, new = old_keys[0], new_keys[0]
            if current[new] <= baseline[old]:
                moved_from[old] = new
                moved_to.add(new)

    growth = {
        key: (f"GREW {key}: CC {baseline[key]} -> {cc}" if key in baseline else f"NEW {key}: CC {cc}")
        for key, cc in over_limit.items()
        if cc > baseline.get(key, LIMIT) and key not in moved_to
    }
    stale = {
        key: f"STALE {key}: CC {cc} -> {current.get(moved_from.get(key, key), 'vanished')}"
        for key, cc in baseline.items()
        if current.get(moved_from.get(key, key), 0) < cc
    }
    return growth, stale, baseline.keys() - current.keys() - moved_from.keys()


def duplicate_changes(current, baseline):
    missing = baseline - current
    return (
        {pair: f"NEW DUPLICATE {edn_key(pair)}" for pair in current - baseline},
        {pair: f"STALE DUPLICATE {edn_key(pair)}" for pair in missing},
        missing,
    )


def baseline_groups(kind, key):
    if kind == "dry":
        return {endpoint.split("::", 1)[0] for endpoint in key}
    language, owner = key.split(" ", 1)
    if language == "clojure":
        tree = CLJ
    else:
        tree = next((path for path in SCOPE if owner.startswith(path + "/")), "*.py")
    return (f"{language} {tree}",)


def mass_vanish_errors(kind, baseline, missing):
    totals = Counter(group for key in baseline for group in baseline_groups(kind, key))
    vanished = Counter(group for key in missing for group in baseline_groups(kind, key))
    label = "complexity" if kind == "crap" else "duplicate"
    return [
        f"INVALID SCAN {group}: {count} of {totals[group]} {label} baseline entries vanished in one run; "
        "a mass disappearance means the scan is wrong"
        for group, count in sorted(vanished.items()) if totals[group] >= MASS_VANISH_MIN_GROUP and count * 2 > totals[group]
    ]


def validate_waivers(kind, waivers, today):
    if waivers:
        return ["waivers are not accepted (Gene decision 24)"], set()
    return [], set()


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def base_ref_from_env(environ):
    """The base revision for the anti-tamper comparison. In CI it is required; locally it is optional and said so."""
    ref = (environ.get("RATCHETS_BASE_REF") or environ.get("QUALITY_BASE_REF") or "").strip()
    if ref and set(ref) == {"0"}:
        ref = ""  # a push that creates a branch has no "before" commit
    if not ref:
        if environ.get("CI"):
            raise ValueError("QUALITY_BASE_REF is empty in CI; the baseline-increase check needs the base revision")
        print("NOTE: QUALITY_BASE_REF not set; baseline-increase comparison with the base revision skipped")
        return None
    return ref


def previous_baselines(root, ref):
    try:
        git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    except subprocess.CalledProcessError:
        raise ValueError(f"base revision {ref} is not in this checkout; CI must check out with fetch-depth: 0") from None
    paths = [baseline_path(kind) for kind in TOOLS]
    present = set(git(root, "ls-tree", "-r", "--name-only", ref, "--", *paths).splitlines())
    if not present:
        # The first PR introduces both baselines.
        return {}
    if present != set(paths):
        raise ValueError(f"{ref} must contain both baselines")
    return {kind: parse_baseline(kind, git(root, "show", f"{ref}:{baseline_path(kind)}"))[0]
            for kind in TOOLS}


def allowance_increases(kind, proposed, previous, measured, waived):
    """Ceilings in the PR's baseline file that exceed what main allowed or what the code measures now."""
    errors = []
    if kind == "crap":
        for key in sorted(proposed):
            # Growth in the code itself is reported by the measurement check; this one catches a
            # ceiling set above both main's ceiling and what the code measures now.
            allowed = max(previous.get(key, 0), measured.get(key, 0))
            if proposed[key] > allowed and key not in waived:
                errors.append(f"UNWAIVED BASELINE INCREASE {key}: ceiling {proposed[key]} exceeds allowed {allowed}")
    else:
        for pair in sorted(proposed - previous - measured):
            if pair not in waived:
                errors.append(f"UNWAIVED BASELINE INCREASE {edn_key(pair)}: pair is not present in the code")
    return errors


def verdict(root, operation, current, duplicates, today, base_ref=None):
    measurements = {"crap": current, "dry": duplicates}
    changes = {"crap": complexity_changes, "dry": duplicate_changes}
    baselines = {kind: parse_baseline(kind, (root / baseline_path(kind)).read_text(encoding="utf-8"))
                 for kind in TOOLS}
    previous = previous_baselines(root, base_ref) if base_ref else {}
    errors = []
    invalid_scans = []
    notes = []
    for kind, (baseline, waivers) in baselines.items():
        waiver_errors, active_waivers = validate_waivers(kind, waivers, today)
        errors.extend(waiver_errors)
        growth, stale, missing = changes[kind](measurements[kind], baseline)
        # A scan that lost most of a group is broken, in check AND update: update must not write it down.
        invalid_scans.extend(mass_vanish_errors(kind, baseline, missing))
        if kind in previous:
            # Judge the scan against main's population too, so a committed shrink of the baseline
            # cannot remove the guard's own reference (PR #77 review round 3).
            _, _, missing_from_main = changes[kind](measurements[kind], previous[kind])
            invalid_scans.extend(f"{error} (against the base revision's baseline)"
                                 for error in mass_vanish_errors(kind, previous[kind], missing_from_main))
        if operation == "check":
            errors.extend(growth[key] for key in sorted(growth))
            notes.extend(stale[key] for key in sorted(stale))
            if kind in previous:
                # Judge edits to the baseline using the actual scan, so a surviving low-CC
                # definition cannot transfer its old allowance to a new name.
                proposed, _, _ = changes[kind](measurements[kind], previous[kind])
                errors.extend(f"UNWAIVED BASELINE INCREASE {proposed[key]}"
                              for key in sorted(proposed) if key in baseline and key not in active_waivers)
                # Judge the file itself too: a ceiling raised above main's (or, for a new key, above
                # today's measurement) is pre-authorised slack that a later PR could grow into.
                errors.extend(allowance_increases(kind, baseline, previous[kind], measurements[kind], active_waivers))
    if invalid_scans:
        return invalid_scans + errors
    if notes:
        print(f"NOTE: {len(notes)} baseline entries shrank or vanished; "
              "run bin/quality-ratchet update to lock in the gain")
        print("\n".join(notes))
    if errors:
        return errors
    if operation == "update":
        over_limit = {key: cc for key, cc in current.items() if cc > LIMIT}
        for kind, entries in (("crap", over_limit), ("dry", duplicates)):
            atomic_write(root / baseline_path(kind), render_baseline(kind, entries, baselines[kind][1]))
    return []


def atomic_write(path, content):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        try:
            stream.write(content)
            stream.close()
            os.chmod(stream.name, 0o644)
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def owner_entries(text):
    entries = read_edn(text)
    if not isinstance(entries, set) or any(not isinstance(x, str) or x.startswith(":") for x in entries):
        raise ValueError("allowlist must be an EDN set of file owner keys")
    return entries


def boundary_entries(text, counted):
    if not counted:
        return dict.fromkeys(owner_entries(text), 1)
    entries = read_edn(text)
    if not isinstance(entries, dict) or any(
        not isinstance(path, str) or path.startswith(":") or type(count) is not int or count < 1
        for path, count in entries.items()
    ):
        raise ValueError("count baseline must be an EDN map of file paths to positive integers")
    return entries


def boundary_base(root, ref, path, counted):
    if not ref:
        raise ValueError("boundary requires --base-ref or RATCHETS_BASE_REF (merge-base target)")
    base = git(root, "merge-base", "HEAD", ref).strip()
    exists = git(root, "ls-tree", "--name-only", base, "--", path).strip()
    return boundary_entries(git(root, "show", f"{base}:{path}"), counted) if exists else {}


def embedded_counts(root, files, exemptions):
    reader = Path(__file__).with_name("embedded_js_css.clj")
    request = json.dumps([exemptions, [str(f) for f in files]], ensure_ascii=False)
    result = subprocess.run(["bb", reader], input=request, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(result.stderr.strip())
    counts = read_edn(result.stdout)
    return {f.relative_to(root).as_posix(): count
            for f, count in zip(files, counts, strict=True) if count}


def boundary_matches(root, rule):
    files = walk_files(root, rule[":scope"], skip=False)
    pattern = rule[":pattern"]
    if ":embedded-js-css" in pattern:
        files = [f for f in files if f.suffix in {".clj", ".cljc", ".cljs"}]
    if not files:
        raise ValueError("0 files scanned; refusing vacuous pass")
    if ":embedded-js-css" in pattern:
        return embedded_counts(root, files, pattern[":embedded-js-css"][":exempt-attributes"])
    if ":token" in pattern:
        regex = r"(?<![\w/-])" + re.escape(pattern[":token"]) + r"(?![\w/-])"
    else:
        regex = pattern[":regex"]
    matcher = re.compile(regex)
    return {f.relative_to(root).as_posix() for f in files if matcher.search(f.read_text())}


def boundaries(root, operation, ref):
    pending = []
    for rule in CONFIG.get(":boundaries", []):
        path = rule[":allowlist"]
        counted = ":embedded-js-css" in rule[":pattern"]
        allowed = boundary_entries((root / path).read_text(), counted)
        previous = boundary_base(root, ref, path, counted)
        if any(count > previous.get(owner, 0) for owner, count in allowed.items()):
            raise ValueError("allowlist grew relative to merge-base: " + path)
        current = boundary_matches(root, rule)
        if not counted:
            current = dict.fromkeys(current, 1)
        grew = sorted(owner for owner, count in current.items() if count > allowed.get(owner, 0))
        if grew:
            if counted:
                details = ", ".join(f"{owner}: {allowed.get(owner, 0)} -> {current[owner]}" for owner in grew)
                raise ValueError("embedded-js-css: " + details)
            raise ValueError("NEW forbidden occurrence: " + ", ".join(grew))
        content = ("{" + " ".join(f"{quoted(owner)} {current[owner]}" for owner in sorted(current))
                   if counted else "#{" + " ".join(quoted(owner) for owner in sorted(current)))
        pending.append((root / path, content + "}\n"))
    return pending if operation == "update" else []


def junit_count(text):
    try:
        suite = ET.fromstring(text)
    except ET.ParseError as error:
        raise ValueError("invalid JUnit summary") from error
    if suite.tag != "testsuite" or suite.findall("testsuite"):
        raise ValueError("expected exactly one JUnit testsuite")
    return int(suite.attrib["tests"]) - int(suite.get("skipped", "0"))


def summary_count(text, runner):
    if runner == ":junit":
        return junit_count(text)
    patterns = {":unittest": r"^Ran (\d+) tests? in [\d.]+s$",
                ":kaocha": r"(\d+) tests, ", ":pytest": r"(\d+) passed",
                ":junit": r'<testsuite\b[^>]*tests="(\d+)"'}
    matches = re.findall(patterns[runner], text, re.M)
    if len(matches) != 1:
        raise ValueError("expected exactly one test-count summary")
    count = int(matches[0])
    if runner == ":unittest":
        if not re.search(r"^OK(?: \(.*\))?$", text, re.M):
            raise ValueError("runner did not report OK")
        count -= sum(int(n) for n in re.findall(r"(?:skipped|expected failures)=(\d+)", text))
    return count


def test_floor(root, supplied=None):
    floor = CONFIG.get(":test-floor")
    if floor is None:
        return
    minimum = floor[":min-tests"]
    if type(minimum) is not int or minimum < 1:
        raise ValueError("test floor must be positive")
    count = supplied if supplied is not None else floor.get(":count")
    if count is None:
        count = summary_count((root / floor[":summary"]).read_text(), floor[":runner"])
    if type(count) is not int or count < minimum:
        raise ValueError(f"test count {count} below floor {minimum}")
    print(f"TESTS {count} floor {minimum}")


def prepare_baselines(root, operation):
    for kind in TOOLS:
        path = root / baseline_path(kind)
        if path.exists():
            parse_baseline(kind, path.read_text())
        elif operation == "update":
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, render_baseline(kind, {} if kind == "crap" else set()))


def main():
    global CONFIG, SCOPE, LIMIT, TOOLS, CLJ
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["check", "update"])
    parser.add_argument("--root", default=".")
    parser.add_argument("--config", default="ratchets.edn")
    parser.add_argument("--base-ref")
    parser.add_argument("--test-count", type=int)
    args = parser.parse_args()
    root = Path(args.root).resolve()
    try:
        CONFIG = read_edn((root / args.config).read_text())
        SCOPE = CONFIG[":scope"]
        LIMIT = CONFIG.get(":limit", 15)
        CLJ = CONFIG.get(":clojure-root", "clj-web-app/src")
        manifest = read_edn(Path(__file__).parents[1].joinpath("tools.edn").read_text())
        TOOLS = {kind: (name, manifest[":" + name][":git/sha"]) for kind, name in [("crap", "crapper"), ("dry", "dryer")]}
        prepare_baselines(root, args.operation)
        ref = args.base_ref or os.environ.get("RATCHETS_BASE_REF") or os.environ.get("QUALITY_BASE_REF")
        current, pairs = scan(root)
        test_floor(root, args.test_count)
        pending = boundaries(root, args.operation, ref)
        errors = verdict(root, args.operation, current, pairs, date.today(), args.base_ref or (base_ref_from_env(os.environ) if args.operation == "check" else None))
        for error in errors:
            print(error, file=sys.stderr)
        if errors:
            return 1
        for path, content in pending:
            atomic_write(path, content)
        print("Quality ratchet passed." if args.operation == "check" else "Quality baselines updated.")
        return 0
    except Exception as error:
        print("NOT ANALYSED (run failed; no complete inventory)", file=sys.stderr)
        print(f"ANALYSED 0 of {len(source_files(root)) if CONFIG else 0} first-party files (complete run not certified)", file=sys.stderr)
        if CONFIG:
            for path in source_files(root):
                print("  " + path.relative_to(root).as_posix(), file=sys.stderr)
        print(f"ratchets: {error}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
