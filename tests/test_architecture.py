"""S1.8 architecture tests (CLAUDE.md invariants 2 and 4; SPEC §5 "pure reads").

Ported from compound-intake-demo ``tests/test_architecture.py`` (S1.10 there).

1. Import graph. Every module under ``src/recall`` is scanned statically (AST: absolute, relative and literal
   dynamic imports; a non-literal dynamic import counts as forbidden). From each agent module (``recall.agent``,
   ``recall.adapters.*``) no chain of imports may reach ``recall.audit``, ``recall.decision`` or ``recall.names``.
2. Tool registry. ``recall.tools`` exposes no name containing write/update/delete/insert and holds no store
   mutation (SQL write statements, ``commit``/``executemany``/``executescript`` calls, calls to write-named helpers).

The checkers run against synthetic packages in ``tmp_path`` (and a copy of the real tree with a planted import) to
show they fail on each forbidden form and pass on clean code. Real-repo checks for modules that are not written yet
are skipped with ``pytest.skip`` naming the module, never passed silently.
"""

import ast
import re
import shutil
import subprocess
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
TOP = "recall"

FORBIDDEN = ("recall.audit", "recall.decision", "recall.names")
DYNAMIC_UNRESOLVED = "<unresolvable dynamic import>"
AGENT_MODULES = ("recall.agent",)
AGENT_PACKAGES = ("recall.adapters",)
TOOLS_MODULE = "recall.tools"

WRITE_WORDS = ("write", "update", "delete", "insert")
SQL_WRITE = re.compile(
    r"\b(INSERT\s+(OR\s+\w+\s+)?INTO|REPLACE\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM"
    r"|DROP\s+(TABLE|INDEX|VIEW|TRIGGER)|CREATE\s+(TEMP\w*\s+)?(TABLE|INDEX|VIEW|TRIGGER)|ALTER\s+TABLE"
    r"|ATTACH\s+DATABASE|VACUUM)\b",
    re.IGNORECASE,
)
MUTATING_CALLS = {"commit", "executemany", "executescript", "rollback"}
READ_SAFE_CALLS = {"update"}  # dict.update / set.update / hashlib's update build results; store writes are SQL


# --- import-graph checker ------------------------------------------------------------------------


@dataclass(frozen=True)
class Module:
    name: str
    path: Path
    is_package: bool

    @property
    def package(self) -> str:
        """The package that relative imports are resolved against."""
        return self.name if self.is_package else self.name.rpartition(".")[0]


def discover(src_root: Path, top: str = TOP) -> dict[str, Module]:
    """Map dotted module name -> Module for every .py file under src_root/top."""
    modules: dict[str, Module] = {}
    for path in sorted((src_root / top).rglob("*.py")):
        parts = list(path.relative_to(src_root).with_suffix("").parts)
        is_package = parts[-1] == "__init__"
        if is_package:
            parts = parts[:-1]
        name = ".".join(parts)
        modules[name] = Module(name, path, is_package)
    return modules


def resolve_relative(package: str, level: int, module: str | None) -> str:
    """Absolute name for ``from <level dots><module> import ...`` inside ``package``."""
    if level == 0:
        return module or ""
    parts = package.split(".") if package else []
    if level - 1 > len(parts):
        return DYNAMIC_UNRESOLVED  # beyond the top-level package; Python would raise
    base = parts[: len(parts) - (level - 1)]
    if module:
        base.append(module)
    return ".".join(base)


def _str_const(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _call_name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _dynamic_targets(call: ast.Call, package: str) -> set[str]:
    """Modules named by importlib.import_module(...) or __import__(...)."""
    name = _call_name(call.func)
    if name not in {"import_module", "__import__"}:
        return set()
    target = _str_const(call.args[0]) if call.args else None
    if target is None:
        return {DYNAMIC_UNRESOLVED}
    kwargs = {kw.arg: kw.value for kw in call.keywords}
    if name == "import_module":
        if not target.startswith("."):
            return {target}
        pkg_node = call.args[1] if len(call.args) > 1 else kwargs.get("package")
        pkg = _str_const(pkg_node) if pkg_node is not None else None
        if pkg is None:
            return {DYNAMIC_UNRESOLVED}
        stripped = target.lstrip(".")
        return {resolve_relative(pkg, len(target) - len(stripped), stripped or None)}
    # __import__(name, globals, locals, fromlist, level)
    level_node = call.args[4] if len(call.args) > 4 else kwargs.get("level")
    level = level_node.value if isinstance(level_node, ast.Constant) and isinstance(level_node.value, int) else 0
    base = resolve_relative(package, level, target or None)
    found = {base}
    fromlist = call.args[3] if len(call.args) > 3 else kwargs.get("fromlist")
    if isinstance(fromlist, (ast.List, ast.Tuple)):
        for elt in fromlist.elts:
            item = _str_const(elt)
            found.add(f"{base}.{item}" if item is not None else DYNAMIC_UNRESOLVED)
    elif fromlist is not None and not (isinstance(fromlist, ast.Constant) and fromlist.value is None):
        found.add(DYNAMIC_UNRESOLVED)
    return found


def imports_of(module: Module) -> set[str]:
    """Every module name this file may import: static, relative and literal dynamic imports.

    ``from X import y`` yields both ``X`` and ``X.y`` because ``y`` may be a submodule.
    """
    tree = ast.parse(module.path.read_text(), filename=str(module.path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = resolve_relative(module.package, node.level, node.module)
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
        elif isinstance(node, ast.Call):
            found.update(_dynamic_targets(node, module.package))
    return found


def _with_parents(name: str) -> list[str]:
    """Importing a.b.c also executes a and a.b."""
    parts = name.split(".")
    return [".".join(parts[: i + 1]) for i in range(len(parts))]


def is_forbidden(name: str) -> bool:
    return name == DYNAMIC_UNRESOLVED or any(name == f or name.startswith(f + ".") for f in FORBIDDEN)


def build_graph(modules: dict[str, Module]) -> dict[str, set[str]]:
    """Edges to in-package modules, plus any forbidden target even if its file doesn't exist yet."""
    graph: dict[str, set[str]] = {}
    for name, module in modules.items():
        edges: set[str] = set()
        for target in imports_of(module):
            if is_forbidden(target):
                edges.add(target)
                continue
            edges.update(p for p in _with_parents(target) if p in modules and p != name)
        graph[name] = edges
    return graph


def path_to_forbidden(graph: dict[str, set[str]], start: str) -> list[str] | None:
    """Shortest import chain from start to a forbidden module, or None."""
    queue: deque[list[str]] = deque([[start]])
    seen = {start}
    while queue:
        chain = queue.popleft()
        for nxt in sorted(graph.get(chain[-1], ())):
            if is_forbidden(nxt):
                return [*chain, nxt]
            if nxt not in seen:
                seen.add(nxt)
                queue.append([*chain, nxt])
    return None


def agent_modules(modules: dict[str, Module]) -> list[str]:
    names = [m for m in AGENT_MODULES if m in modules]
    for pkg in AGENT_PACKAGES:
        names += [m for m in modules if m == pkg or m.startswith(pkg + ".")]
    return sorted(set(names))


def violations(src_root: Path) -> dict[str, list[str]]:
    """Agent module -> import chain that reaches a forbidden module."""
    modules = discover(src_root)
    graph = build_graph(modules)
    found: dict[str, list[str]] = {}
    for start in agent_modules(modules):
        chain = path_to_forbidden(graph, start)
        if chain:
            found[start] = chain
    return found


# --- tool-registry checker -----------------------------------------------------------------------


def has_write_word(name: str) -> bool:
    return any(word in name.lower() for word in WRITE_WORDS)


def exposed_names(tree: ast.Module) -> set[str]:
    """Names a tools module exposes: public top-level functions and classes, ``__all__``, and the string keys of
    module-level dicts (a ``{"tool_name": fn}`` registry)."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
            names.add(node.name)
        if isinstance(node, ast.Assign):
            value, targets = node.value, node.targets
        elif isinstance(node, ast.AnnAssign):
            value, targets = node.value, [node.target]
        else:
            continue
        if isinstance(value, ast.Dict):
            names.update(k for k in map(_str_const, value.keys) if k is not None)
        if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets) and isinstance(
            value, (ast.List, ast.Tuple)
        ):
            names.update(k for k in map(_str_const, value.elts) if k is not None)
    return names


def mutations(tree: ast.Module) -> list[str]:
    """Store-mutation evidence in a tools module: SQL write statements, mutating DB-API calls, write-named calls."""
    found: list[str] = []
    for node in ast.walk(tree):
        text = _str_const(node) if isinstance(node, ast.Constant) else None
        hit = SQL_WRITE.search(text) if text is not None else None
        if hit:
            found.append(f"line {node.lineno}: SQL write {hit.group(0).upper()!r}")
        if isinstance(node, ast.Call):
            called = _call_name(node.func)
            if called in MUTATING_CALLS or (has_write_word(called) and called not in READ_SAFE_CALLS):
                found.append(f"line {node.lineno}: call {called}()")
    return found


def registry_problems(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    problems = [f"exposes write-named {n!r}" for n in sorted(exposed_names(tree)) if has_write_word(n)]
    return problems + mutations(tree)


# --- the real repo -------------------------------------------------------------------------------


def _skip_if_absent(name: str, modules: dict[str, Module]) -> None:
    if name not in modules:
        pytest.skip(f"{name} does not exist yet; check runs once it is written")


@pytest.mark.parametrize("name", [*AGENT_MODULES, *AGENT_PACKAGES])
def test_agent_module_cannot_reach_audit_decision_or_names(name: str) -> None:
    modules = discover(SRC)
    _skip_if_absent(name, modules)
    found = {k: v for k, v in violations(SRC).items() if k == name or k.startswith(name + ".")}
    assert not found, "invariant 2 broken: " + "; ".join(" -> ".join(c) for c in found.values())


def test_every_adapter_file_is_scanned() -> None:
    modules = discover(SRC)
    _skip_if_absent(AGENT_PACKAGES[0], modules)
    files = {p.relative_to(SRC).with_suffix("") for p in (SRC / "recall/adapters").rglob("*.py")}
    expected = {".".join(f.parts[:-1] if f.name == "__init__" else f.parts) for f in files}
    assert expected <= set(agent_modules(modules))


@pytest.mark.parametrize("name", FORBIDDEN)
def test_forbidden_module_lives_where_the_scan_expects_it(name: str) -> None:
    """Guards against a vacuous scan: if a forbidden module is renamed, FORBIDDEN must follow it."""
    _skip_if_absent(name, discover(SRC))
    assert (SRC / Path(*name.split("."))).with_suffix(".py").exists()


def test_importing_agent_modules_loads_none_of_the_forbidden_modules() -> None:
    """Runtime cross-check in a fresh interpreter."""
    names = agent_modules(discover(SRC))
    if not names:
        pytest.skip(f"no agent modules exist yet ({', '.join(AGENT_MODULES + AGENT_PACKAGES)})")
    code = "import importlib, sys\n" + "".join(f"importlib.import_module({n!r})\n" for n in names)
    code += f"bad = [m for m in {FORBIDDEN!r} if m in sys.modules]\nassert not bad, bad\n"
    result = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True, cwd=REPO)
    assert result.returncode == 0, result.stderr


def test_tool_registry_exposes_only_reads() -> None:
    modules = discover(SRC)
    _skip_if_absent(TOOLS_MODULE, modules)
    problems = registry_problems(modules[TOOLS_MODULE].path)
    assert not problems, "tools must be pure reads (SPEC §5): " + "; ".join(problems)


def test_documented_tool_names_are_read_names() -> None:
    """The contract the registry implements (docs/TOOLS.md) names no write tool."""
    names = re.findall(r"^### `([a-z_]+)`", (REPO / "docs/TOOLS.md").read_text(), flags=re.MULTILINE)
    assert names, "no tool headings found in docs/TOOLS.md"
    assert [n for n in names if has_write_word(n)] == []


# --- planted imports: the checker fails on each forbidden form -----------------------------------


def _make_pkg(root: Path, files: dict[str, str]) -> Path:
    """Write a synthetic ``recall`` package under root/src; return the src root."""
    src = root / "src"
    base = {
        "recall/__init__.py": "",
        "recall/audit.py": "def append(conn, record):\n    pass\n",
        "recall/decision.py": "def decide(packet):\n    pass\n",
        "recall/names.py": "def display_name(patient_id):\n    pass\n",
        "recall/schema.py": "",
        "recall/tools.py": "",
        "recall/adapters/__init__.py": "",
    }
    for rel, text in {**base, **files}.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return src


FORBIDDEN_CASES = {
    "absolute import audit": ("recall/agent.py", "import recall.audit\n"),
    "absolute import decision as": ("recall/agent.py", "import recall.decision as d\n"),
    "from package import names": ("recall/agent.py", "from recall import schema, names\n"),
    "from module import fn": ("recall/agent.py", "from recall.audit import append\n"),
    "relative from package": ("recall/adapters/x.py", "from .. import decision\n"),
    "relative from module": ("recall/adapters/x.py", "from ..names import display_name\n"),
    "relative sibling of agent": ("recall/agent.py", "from . import audit\n"),
    "relative module from agent": ("recall/agent.py", "from .decision import decide as d\n"),
    "import inside function": ("recall/agent.py", "def f():\n    from recall.names import display_name\n"),
    "importlib.import_module": ("recall/adapters/x.py", "import importlib\nimportlib.import_module('recall.audit')\n"),
    "import_module relative": (
        "recall/adapters/x.py",
        "from importlib import import_module\nimport_module('..decision', package='recall.adapters')\n",
    ),
    "import_module non-literal": ("recall/adapters/x.py", "import importlib\nimportlib.import_module(NAME)\n"),
    "__import__ dotted": ("recall/adapters/x.py", "__import__('recall.names')\n"),
    "__import__ fromlist": ("recall/adapters/x.py", "__import__('recall', fromlist=['audit'])\n"),
    "__import__ relative level": ("recall/adapters/x.py", "__import__('decision', globals(), None, [], 2)\n"),
    "nested adapter package": ("recall/adapters/sub/y.py", "from ... import names\n"),
    "forbidden module not written yet": ("recall/agent.py", "from recall.names import display_name\n"),
}


@pytest.mark.parametrize("case", sorted(FORBIDDEN_CASES))
def test_checker_flags_planted_forbidden_import(tmp_path: Path, case: str) -> None:
    rel, text = FORBIDDEN_CASES[case]
    extra = {"recall/adapters/sub/__init__.py": ""} if "/sub/" in rel else {}
    src = _make_pkg(tmp_path, {rel: text, **extra})
    if case == "forbidden module not written yet":
        (src / "recall/names.py").unlink()
    found = violations(src)
    assert found, f"{case}: forbidden import not detected"
    assert all(is_forbidden(chain[-1]) for chain in found.values())


def test_checker_flags_transitive_import_via_helper(tmp_path: Path) -> None:
    src = _make_pkg(
        tmp_path,
        {
            "recall/packet.py": "from .names import display_name\n",
            "recall/agent.py": "from recall.packet import build\n",
        },
    )
    assert violations(src) == {"recall.agent": ["recall.agent", "recall.packet", "recall.names"]}


def test_checker_flags_forbidden_reached_through_package_init(tmp_path: Path) -> None:
    src = _make_pkg(
        tmp_path,
        {
            "recall/helpers/__init__.py": "from .. import decision\n",
            "recall/helpers/text.py": "",
            "recall/adapters/x.py": "from recall.helpers import text\n",
        },
    )
    assert violations(src)["recall.adapters.x"][-1] == "recall.decision"


def test_planted_import_in_a_copy_of_the_real_tree_is_caught(tmp_path: Path) -> None:
    """The real src tree plus one planted line in recall/agent.py fails the check; without the line it passes."""
    src = tmp_path / "src"
    shutil.copytree(SRC / TOP, src / TOP, ignore=shutil.ignore_patterns("__pycache__"))
    agent = src / "recall/agent.py"
    original = agent.read_text() if agent.exists() else ""
    agent.write_text(original)
    assert "recall.agent" not in violations(src)
    agent.write_text(original + "\nfrom recall import audit  # planted\n")
    assert violations(src)["recall.agent"][-1] == "recall.audit"


def test_checker_passes_clean_synthetic_package(tmp_path: Path) -> None:
    src = _make_pkg(
        tmp_path,
        {
            "recall/audit_notes.py": "",
            "recall/agent.py": "from recall import schema, tools\nfrom . import audit_notes\nfrom .adapters import x\n",
            "recall/adapters/x.py": "from . import y\nfrom ..schema import *\nimport json\n",
            "recall/adapters/y.py": "__import__('json')\nimport importlib\nimportlib.import_module('recall.tools')\n",
            "recall/cli.py": "from recall import audit, decision, names, agent\n",  # non-agent modules may use them
        },
    )
    assert violations(src) == {}


@pytest.mark.parametrize(
    ("package", "level", "module", "expected"),
    [
        ("recall.adapters", 1, None, "recall.adapters"),
        ("recall.adapters", 2, None, "recall"),
        ("recall.adapters", 2, "audit", "recall.audit"),
        ("recall", 1, "names", "recall.names"),
        ("recall", 0, "recall.decision", "recall.decision"),
        ("recall", 3, "audit", DYNAMIC_UNRESOLVED),
    ],
)
def test_resolve_relative(package: str, level: int, module: str | None, expected: str) -> None:
    assert resolve_relative(package, level, module) == expected


# --- planted tool-registry violations ------------------------------------------------------------

CLEAN_TOOLS = '''\
TOOLS = {"get_trigger": None, "find_lots": None, "trace_forward": None}
__all__ = ["get_trigger", "trace_forward"]
_registry: dict[str, object] = {}


def get_trigger(store, trigger_id):
    return store.execute("SELECT * FROM alerts WHERE id = ?", (trigger_id,)).fetchone()


def trace_forward(store, lot_ids):
    """Create a trace entry; update nothing in the store."""
    _registry["TR-1"] = lot_ids  # the trace registry lives outside the store
    out = {"trace_id": "TR-1"}
    out.update({"lots": sorted(lot_ids)})
    return out
'''

REGISTRY_CASES = {
    "write-named function": "def write_note(store):\n    pass\n",
    "update-named registry key": 'TOOLS = {"update_lot": None}\n',
    "delete-named __all__ entry": '__all__ = ["delete_batch"]\n',
    "insert-named class": "class InsertHelper:\n    pass\n",
    "SQL INSERT": 'def find_lots(store):\n    store.execute("INSERT INTO lots VALUES (1)")\n',
    "SQL UPDATE lower case": 'def find_lots(store):\n    store.execute("  update lots set x = 1")\n',
    "SQL DELETE": 'Q = """DELETE FROM batches"""\n',
    "SQL DROP": 'def find_lots(store):\n    store.execute("DROP TABLE lots")\n',
    "SQL INSERT after a CTE": 'Q = "WITH x AS (SELECT 1) INSERT INTO lots SELECT * FROM x"\n',
    "commit call": "def find_lots(store):\n    store.commit()\n",
    "executescript call": "def find_lots(store):\n    store.executescript(SQL)\n",
    "write-named store helper": "def find_lots(store):\n    store.insert_lot({})\n",
}


@pytest.mark.parametrize("case", sorted(REGISTRY_CASES))
def test_registry_checker_flags_planted_write(tmp_path: Path, case: str) -> None:
    path = tmp_path / "tools.py"
    path.write_text(CLEAN_TOOLS + "\n" + REGISTRY_CASES[case])
    assert registry_problems(path), f"{case}: write not detected"


def test_registry_checker_passes_clean_read_tools(tmp_path: Path) -> None:
    path = tmp_path / "tools.py"
    path.write_text(CLEAN_TOOLS)
    assert registry_problems(path) == []
