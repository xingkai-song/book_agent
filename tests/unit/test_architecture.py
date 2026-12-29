"""引擎可单独导入，各层只依赖下层的公开接口。"""
import ast
from importlib.util import resolve_name
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "backend" / "engine"
ALLOWED = {
    "domain": set(),
    "ports": {"domain"},
    "parsers": set(),
    "retrieval": {"domain", "ports"},
    "tools": {"domain", "ports", "retrieval"},
    "strategies": {"domain", "ports", "tools"},
    "validation": {"domain", "ports", "strategies", "tools"},
}

MODULES = {
    "infrastructure": {"engine"},
    "accounts": set(),
    "billing": set(),
    "providers": {"accounts", "billing", "engine", "infrastructure"},
    "library": {"accounts", "engine", "infrastructure"},
    "conversation": {"library", "engine", "infrastructure", "providers"},
    "application": {"accounts", "library", "conversation", "providers", "billing", "infrastructure", "engine"},
    "workers": {"application", "engine", "library", "infrastructure"},
}


def imports(path: Path):
    package = ".".join(path.parent.relative_to(ROOT).parts)
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            name = resolve_name("." * node.level + (node.module or ""), package)
            if name in {"backend", "backend.engine"} or any(a.name == "views" for a in node.names):
                yield from (f"{name}.{alias.name}" for alias in node.names)
            else:
                yield name


class ArchitectureGuardTest(unittest.TestCase):
    def test_only_one_backend(self):
        for old in ("reader", "shuban"):
            self.assertFalse(list((ROOT / old).rglob("*.py")))
        for old in ("web/_http.py", "server.py", "epub/_store.py", "llm/_settings.py",
                    "application/_reading.py", "retrieval/_indexer.py"):
            self.assertFalse((ENGINE / old).exists(), old)

    def test_every_layer_has_public_exports(self):
        for layer in ALLOWED:
            path = ENGINE / layer / "__init__.py"
            tree = ast.parse(path.read_text())
            self.assertTrue(any(isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
            ) for node in tree.body), path)

    def test_engine_is_independent_of_web_and_database(self):
        for path in ENGINE.rglob("*.py"):
            for name in imports(path):
                if not name.startswith("backend.engine."):
                    self.assertNotIn(name.split(".")[0], {"backend", "django", "psycopg", "sqlite3",
                                                          "reader", "shuban", "agent", "requests", "httpx",
                                                          "FlagEmbedding", "torch"}, (path, name))

    def test_layer_dependencies_use_public_interfaces(self):
        for path in ENGINE.rglob("*.py"):
            if path.parent == ENGINE:
                self.assertEqual(path.name, "__init__.py")
                continue
            source = path.relative_to(ENGINE).parts[0]
            self.assertIn(source, ALLOWED)
            for name in imports(path):
                if not name.startswith("backend.engine."):
                    continue
                target, dot, _ = name.removeprefix("backend.engine.").partition(".")
                if target != source:
                    self.assertIn(target, ALLOWED[source], (path, name))
                    self.assertFalse(dot, (path, name))

    def test_business_dependencies_are_one_way(self):
        for source, allowed in MODULES.items():
            for path in (ROOT / "backend" / source).rglob("*.py"):
                if path.name == "views.py":
                    continue
                for name in imports(path):
                    self.assertFalse(name.startswith(("django.http", "django.views")), (path, name))
                    if name.startswith("backend."):
                        target = name.split(".")[1]
                        self.assertIn(target, allowed | {source, "errors"}, (path, name))
                        self.assertNotIn("views", name.split("."), (path, name))
