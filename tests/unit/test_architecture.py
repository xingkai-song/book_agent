# 静态架构守卫：校验模块化单体边界、显式 __all__ 导出、无跨包私有导入以及单向分层 DAG。
import ast
from pathlib import Path
import unittest


PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
READER_ROOT: Path = PROJECT_ROOT / "reader"

ALLOWED_DEPS: dict[str, set[str]] = {
    "library": set(),
    "llm": set(),
    "retrieval": {"library"},
    "tools": {"library", "retrieval", "llm"},
    "strategies": {"library", "retrieval", "llm", "tools"},
    "application": {"library", "llm", "strategies", "tools"},
    "web": {"library", "retrieval", "llm", "strategies", "application"},
    "server": {"library", "retrieval", "llm", "strategies", "web"},
}


def _module_parts(path: Path) -> list[str]:
    rel: Path = path.relative_to(PROJECT_ROOT).with_suffix("")
    parts: list[str] = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return parts


class ArchitectureGuardTest(unittest.TestCase):
    def test_legacy_flat_files_are_removed(self) -> None:
        self.assertFalse((PROJECT_ROOT / "agent.py").exists(), "根目录 agent.py 应已被移除")
        legacy_reader_files: list[str] = [
            "answers.py", "answering.py", "epub.py", "index.py",
            "retrieval.py", "store.py", "tools.py",
        ]
        for filename in legacy_reader_files:
            self.assertFalse((READER_ROOT / filename).exists(), f"旧平铺文件 reader/{filename} 应已被移除")
        self.assertFalse((READER_ROOT / "static").exists(), "旧静态目录 reader/static 应已迁移至 reader/web/static")
        for legacy_strategy in ("fixed.py", "tools.py"):
            self.assertFalse((READER_ROOT / "strategies" / legacy_strategy).exists(), f"旧策略 reader/strategies/{legacy_strategy} 应已被移除")

    def test_every_subpackage_defines_explicit_public_exports(self) -> None:
        for pkg in ("library", "retrieval", "llm", "tools", "strategies", "application", "web"):
            init_file: Path = READER_ROOT / pkg / "__init__.py"
            self.assertTrue(init_file.is_file(), f"缺少 reader/{pkg}/__init__.py")
            tree: ast.Module = ast.parse(init_file.read_text(encoding="utf-8"))
            has_all: bool = any(
                isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
                for node in tree.body
            )
            self.assertTrue(has_all, f"reader/{pkg}/__init__.py 必须定义 __all__")

    def test_strict_layering_and_no_cross_module_private_imports(self) -> None:
        for file_path in sorted(READER_ROOT.rglob("*.py")):
            parts: list[str] = _module_parts(file_path)
            if len(parts) < 2 or parts[0] != "reader":
                continue
            current_layer: str = parts[1]
            self.assertIn(current_layer, ALLOWED_DEPS, f"未在分层表登记的模块: {file_path}")
            allowed: set[str] = ALLOWED_DEPS[current_layer]
            tree: ast.Module = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "agent" or alias.name.startswith("agent."):
                            self.fail(f"{file_path} 禁止导入已移除的 agent 模块")
                        if alias.name.startswith("reader."):
                            target_parts: list[str] = alias.name.split(".")
                            target_layer: str = target_parts[1]
                            if target_layer != current_layer:
                                self.assertIn(target_layer, allowed, f"{file_path} 违规越层导入 {alias.name}")
                                self.assertEqual(
                                    len(target_parts), 2,
                                    f"{file_path} 禁止跨模块导入内部子模块 {alias.name}",
                                )
                elif isinstance(node, ast.ImportFrom):
                    if node.module == "agent" or (node.module or "").startswith("agent."):
                        self.fail(f"{file_path} 禁止导入已移除的 agent 模块")
                    if node.level == 0 and node.module and node.module.startswith("reader."):
                        target_parts = node.module.split(".")
                        target_layer = target_parts[1]
                        if target_layer != current_layer:
                            self.assertIn(target_layer, allowed, f"{file_path} 违规越层导入 {node.module}")
                            self.assertEqual(
                                len(target_parts), 2,
                                f"{file_path} 禁止跨模块直接导入内部文件 {node.module}",
                            )
                    elif node.level >= 2:
                        # 如从 reader/tools/_x.py 用 ..library 导入
                        parent_depth: int = len(parts) - node.level
                        if parent_depth == 1 and node.module:
                            target_parts = node.module.split(".")
                            target_layer = target_parts[0]
                            if target_layer != current_layer:
                                self.assertIn(target_layer, allowed, f"{file_path} 违规相对越层导入 ..{node.module}")
                                self.assertEqual(
                                    len(target_parts), 1,
                                    f"{file_path} 禁止跨模块相对导入内部文件 ..{node.module}",
                                )
