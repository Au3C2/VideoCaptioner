"""Regression tests for the desktop bundle dependency pin."""

import ast
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "VideoCaptioner.spec"
PYPROJECT_PATH = ROOT / "pyproject.toml"


def _list_assignment(tree: ast.Module, name: str) -> list[object]:
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == name:
                assert isinstance(node.value, ast.List)
                return [ast.literal_eval(item) for item in node.value.elts]
    raise AssertionError(f"Assignment {name} not found in spec")


def test_onnxruntime_is_pinned_for_packaging() -> None:
    """onnxruntime 1.32 crashes PyInstaller analysis on Windows/Python 3.12."""
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    assert "onnxruntime==1.23.2" in data["project"]["dependencies"]


def test_onnxruntime_not_excluded_from_desktop_bundle() -> None:
    """faster-whisper's built-in VAD needs onnxruntime at runtime."""
    tree = ast.parse(SPEC_PATH.read_text(encoding="utf-8"))
    assert "onnxruntime" not in _list_assignment(tree, "excludes")
    assert "onnxruntime" not in _list_assignment(tree, "hiddenimports")


def test_modelscope_download_support_stays_hidden() -> None:
    """The ModelScope download thread still needs its library bundled."""
    tree = ast.parse(SPEC_PATH.read_text(encoding="utf-8"))
    assert "modelscope" in _list_assignment(tree, "hiddenimports")
