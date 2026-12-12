"""Watched paths in garden-scan may be read only through _read_bounded_regular."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN = ROOT / "bin" / "garden-scan"

# Garden-owned locations. None of these are a folder the user asked Garden to watch.
_OWNED = frozenset({
    "STATE_DIR",
    "SETTINGS_PATH",
    "HEATMAP_PATH",
    "STATE_PATH",
    "LEDGER_PATH",
    "LOCK_PATH",
    "PLUGIN_ROOT",
    "USAGE_DIR",
    "_STATE_NAMES",
    "UNIT_FILES",
    "WEEK_NOTE_NAME",
})

# Return a Garden-owned path and take no watched input.
_OWNED_FACTORIES = frozenset({
    "notes_path",
    "_unit_src",
    "_default_user_unit_dir",
})

# Parameters that are a watched folder or a checkout discovered under one.
_WATCHED_PARAMS = frozenset({"repo", "root", "roots", "dirpath"})

# These functions open files, and every path they open is Garden-owned.
# A watched path in one of them is still an error.
# _read_json, load_ledger, and load_ledger_events are not listed: they have to
# go through _read_capped (regular file, O_NOFOLLOW, size cap).
_OWNED_READERS = frozenset({
    # The state directory itself.
    "_private_dir",
    # State files named by tighten_state_files.
    "_chmod_private_file",
    # State files, and the unit files install_timer writes under the user systemd dir.
    "_write_private",
    # settings, state, heatmap, notes, ledger, and the week note.
    "atomic_replace",
    # ledger.jsonl. The read goes through _read_capped; this only writes.
    "append_ledger",
    "cmd_forget.run",
    # scan.lock
    "with_lock",
    # Shipped unit files under PLUGIN_ROOT/systemd.
    "install_timer",
    # os.open for the readers above. _read_bounded_regular is the only watched caller,
    # and that call is exempt, so this parameter stays a Garden path.
    "_open_nofollow",
})


class _Func:
    def __init__(self, name: str, node: ast.AST):
        self.name = name
        self.node = node
        self.params = [
            arg.arg
            for arg in (*node.args.args, *node.args.posonlyargs, *node.args.kwonlyargs)
        ]
        self.calls: list[tuple[str, list[ast.expr]]] = []
        self.returns: list[ast.expr] = []


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None


def _functions(tree: ast.AST) -> dict[str, _Func]:
    found: dict[str, _Func] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}.{child.name}" if prefix else child.name
                found[name] = _Func(name, child)
                walk(child, name)
            elif not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                walk(child, prefix)

    walk(tree, "")
    for func in found.values():
        nested = [
            node
            for node in ast.walk(func.node)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node is not func.node
        ]
        for child in ast.walk(func.node):
            if any(child is inner or _contains(inner, child) for inner in nested):
                continue
            if isinstance(child, ast.Return) and child.value is not None:
                func.returns.append(child.value)
            if isinstance(child, ast.Call):
                name = _call_name(child.func)
                if name:
                    func.calls.append((name, child.args))
    return found


def _nested(func: _Func) -> list[ast.AST]:
    return [
        node
        for node in ast.walk(func.node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node is not func.node
    ]


def _in_nested(node: ast.AST, nested: list[ast.AST]) -> bool:
    return any(node is inner or _contains(inner, node) for inner in nested)


def _direct_reads(func: _Func) -> list[tuple[int, str, ast.expr]]:
    """open/read calls in this function, not in a nested function."""
    nested = _nested(func)
    reads: list[tuple[int, str, ast.expr]] = []
    for node in ast.walk(func.node):
        if _in_nested(node, nested):
            continue
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node.func)
        path: ast.expr | None = None
        label = ""
        if name in {"open", "io.open", "os.open"} and node.args:
            path = node.args[0]
            label = f"{name}()"
        elif isinstance(node.func, ast.Attribute) and node.func.attr in {"read_text", "read_bytes", "open"}:
            path = node.func.value
            label = f"Path.{node.func.attr}()"
        if path is not None:
            reads.append((node.lineno, label, path))
    return reads


def _contains(outer: ast.AST, inner: ast.AST) -> bool:
    for node in ast.walk(outer):
        if node is inner:
            return True
    return False


def _tainted_names(funcs: dict[str, _Func]) -> dict[str, set[str]]:
    tainted = {
        name: {param for param in func.params if param in _WATCHED_PARAMS}
        for name, func in funcs.items()
    }
    returns = {name: False for name in funcs}

    def expr_tainted(func: _Func, node: ast.expr) -> bool:
        names = tainted[func.name]
        if isinstance(node, ast.Name):
            return node.id in names
        if isinstance(node, ast.Attribute):
            return expr_tainted(func, node.value)
        if isinstance(node, ast.BinOp):
            return expr_tainted(func, node.left) or expr_tainted(func, node.right)
        if isinstance(node, ast.Call):
            called = _call_name(node.func)
            if called in {"discover_repos", "os.walk", "linked_gitdir", "main_checkout"}:
                return True
            if called in returns and returns[called]:
                return True
            kids = list(node.args)
            if isinstance(node.func, ast.Attribute):
                kids.append(node.func.value)
            return any(expr_tainted(func, kid) for kid in kids)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(expr_tainted(func, elt) for elt in node.elts)
        if isinstance(node, ast.IfExp):
            return expr_tainted(func, node.body) or expr_tainted(func, node.orelse)
        if isinstance(node, ast.Subscript):
            return expr_tainted(func, node.value)
        if isinstance(node, ast.JoinedStr):
            return any(expr_tainted(func, part) for part in node.values if isinstance(part, ast.expr))
        return False

    def absorb(func: _Func) -> bool:
        changed = False
        names = tainted[func.name]
        nested = _nested(func)
        for node in ast.walk(func.node):
            if _in_nested(node, nested):
                continue
            targets: list[ast.AST] = []
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
                value = node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets = [node.target]
                value = node.value
            elif isinstance(node, ast.For):
                targets = [node.target]
                value = node.iter
            if value is None or not expr_tainted(func, value):
                continue
            for target in targets:
                for name in _target_names(target):
                    if name not in names:
                        names.add(name)
                        changed = True
        ret = any(expr_tainted(func, value) for value in func.returns)
        if ret and not returns[func.name]:
            returns[func.name] = True
            changed = True
        for called, args in func.calls:
            if func.name == "_read_bounded_regular":
                continue
            callee = funcs.get(called)
            if callee is None:
                continue
            for param, arg in zip(callee.params, args):
                if expr_tainted(func, arg) and param not in tainted[called]:
                    tainted[called].add(param)
                    changed = True
        return changed

    while any(absorb(func) for func in funcs.values()):
        pass
    return tainted


def _target_names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        names: list[str] = []
        for elt in node.elts:
            names.extend(_target_names(elt))
        return names
    return []


def _safe_path(node: ast.expr, func: _Func, tainted: set[str], safe: set[str]) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        if node.id in tainted:
            return False
        if node.id in _OWNED or node.id in _OWNED_FACTORIES:
            return True
        if node.id in func.params:
            return True
        return node.id in safe
    if isinstance(node, ast.Attribute):
        if node.attr == "home" and isinstance(node.value, ast.Name) and node.value.id == "Path":
            return True
        return _safe_path(node.value, func, tainted, safe)
    if isinstance(node, ast.BinOp):
        return _safe_path(node.left, func, tainted, safe) and _safe_path(node.right, func, tainted, safe)
    if isinstance(node, ast.IfExp):
        return _safe_path(node.body, func, tainted, safe) and _safe_path(node.orelse, func, tainted, safe)
    if isinstance(node, (ast.List, ast.Tuple)):
        return all(_safe_path(elt, func, tainted, safe) for elt in node.elts)
    if isinstance(node, ast.Call):
        called = _call_name(node.func)
        if called in _OWNED_FACTORIES:
            return True
        kids = list(node.args)
        if isinstance(node.func, ast.Attribute):
            kids.append(node.func.value)
        return all(_safe_path(kid, func, tainted, safe) for kid in kids)
    if isinstance(node, ast.Subscript):
        return _safe_path(node.value, func, tainted, safe)
    return False


def _locals_safe(func: _Func, tainted: set[str]) -> set[str]:
    """Names assigned only from safe expressions."""
    safe: set[str] = set()
    nested = _nested(func)
    changed = True
    while changed:
        changed = False
        for node in ast.walk(func.node):
            if _in_nested(node, nested):
                continue
            targets: list[ast.AST] = []
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
                value = node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets = [node.target]
                value = node.value
            elif isinstance(node, ast.For):
                targets = [node.target]
                value = node.iter
            if value is None or not _safe_path(value, func, tainted, safe):
                continue
            for target in targets:
                for name in _target_names(target):
                    if name not in tainted and name not in safe:
                        safe.add(name)
                        changed = True
    return safe


def watched_read_findings(source: str) -> list[str]:
    tree = ast.parse(source)
    funcs = _functions(tree)
    tainted = _tainted_names(funcs)
    findings: list[str] = []
    for func in funcs.values():
        if func.name in ("_read_bounded_regular", "_read_capped"):
            continue
        for line, label, path in _direct_reads(func):
            owned_reader = func.name in _OWNED_READERS
            safe = _safe_path(path, func, tainted[func.name], _locals_safe(func, tainted[func.name]))
            if owned_reader and safe:
                continue
            findings.append(f"{func.name}:{line}: {label} must use _read_bounded_regular")
    return findings


class BoundedReadTests(unittest.TestCase):
    def test_garden_scan_reads_watched_paths_only_through_the_bounded_helper(self):
        findings = watched_read_findings(SCAN.read_text(encoding="utf-8"))
        self.assertEqual(findings, [], "\n".join(findings))

    def test_a_raw_open_of_a_watched_path_is_flagged(self):
        sneaked = "def file_events(repo, since_ts):\n    open(repo / '.git')\n"
        findings = watched_read_findings(sneaked)
        self.assertEqual(findings, ["file_events:2: open() must use _read_bounded_regular"])
        hidden = "def load_ledger():\n    return (repo / '.git').read_text()\n"
        hidden_findings = watched_read_findings(hidden)
        self.assertEqual(
            hidden_findings,
            ["load_ledger:2: Path.read_text() must use _read_bounded_regular"],
        )

    def test_state_readers_call_the_nofollow_reader(self):
        tree = ast.parse(SCAN.read_text(encoding="utf-8"))
        funcs = _functions(tree)
        for name in ("_read_json", "load_ledger", "load_ledger_events", "_compact_ledger"):
            calls = [called for called, _args in funcs[name].calls]
            self.assertIn("_read_capped", calls, name)
            self.assertNotIn("read_text", " ".join(calls))

    def test_ledger_and_json_reads_do_not_follow_symlinks(self):
        import importlib.machinery
        import importlib.util
        import json
        import tempfile

        loader = importlib.machinery.SourceFileLoader("garden_scan_bounds", str(SCAN))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        scan = importlib.util.module_from_spec(spec)
        loader.exec_module(scan)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            secret = root / "secret.json"
            secret.write_text('{"token":"PRIVATE-JSON-TOKEN"}\n', encoding="utf-8")
            linked = root / "settings.json"
            linked.symlink_to(secret)
            self.assertEqual(scan._read_json(linked, {}), {})
            huge = root / "huge.json"
            huge.write_bytes(b"{" + b"x" * (scan._JSON_CAP + 8))
            scan._scan_limits.clear()
            self.assertEqual(scan._read_json(huge, {"kept": True}), {"kept": True})
            self.assertIn("state", scan._scan_limits)
            ledger_secret = root / "ledger-secret.jsonl"
            ledger_secret.write_text(
                '{"day":"2026-12-12","subject":"PRIVATE-LEDGER-TOKEN"}\n',
                encoding="utf-8",
            )
            ledger = root / "ledger.jsonl"
            ledger.symlink_to(ledger_secret)
            scan.LEDGER_PATH = ledger
            self.assertEqual(scan.load_ledger(), [])
            self.assertNotIn("PRIVATE-LEDGER-TOKEN", json.dumps(scan.load_ledger()))
            self.assertNotIn("PRIVATE-JSON-TOKEN", json.dumps(scan._read_json(linked, {})))
