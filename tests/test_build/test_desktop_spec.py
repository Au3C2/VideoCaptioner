"""Regression tests for the desktop bundle dependency pin."""

import ast
import subprocess
import sys
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "VideoCaptioner.spec"
PYPROJECT_PATH = ROOT / "pyproject.toml"
AV_STUB_PATH = ROOT / "packaging" / "pyinstaller_hooks" / "av_stub.py"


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


def test_pyav_is_excluded_with_runtime_stub() -> None:
    """ASR decodes through ffmpeg; shipping PyAV duplicates the FFmpeg stack."""
    tree = ast.parse(SPEC_PATH.read_text(encoding="utf-8"))
    excludes = _list_assignment(tree, "excludes")
    assert "av" in excludes
    assert AV_STUB_PATH.is_file()
    spec_text = SPEC_PATH.read_text(encoding="utf-8")
    assert "av_stub.py" in spec_text
    assert "runtime_hooks=runtime_hooks" in spec_text


def test_optional_and_unused_packages_are_excluded() -> None:
    tree = ast.parse(SPEC_PATH.read_text(encoding="utf-8"))
    excludes = _list_assignment(tree, "excludes")
    assert "Pythonwin" in excludes
    assert "pythonwin" in excludes
    assert "hf_xet" in excludes


def test_modelscope_model_zoo_is_excluded_from_bundle() -> None:
    """Only modelscope.hub download support is needed; the zoo is reachable
    solely through a TYPE_CHECKING block that PyInstaller misreads."""
    tree = ast.parse(SPEC_PATH.read_text(encoding="utf-8"))
    excludes = _list_assignment(tree, "excludes")
    for package in [
        "modelscope.models",
        "modelscope.pipelines",
        "modelscope.preprocessors",
        "modelscope.trainers",
        "modelscope.metrics",
        "modelscope.exporters",
        "modelscope.msdatasets",
    ]:
        assert package in excludes


def test_av_stub_supports_faster_whisper_import() -> None:
    """The stub must satisfy both import-time and call-time PyAV references."""
    script = f"""
import importlib.abc
import runpy
import sys


class BlockAv(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "av" or fullname.startswith("av."):
            raise ModuleNotFoundError(fullname)


sys.meta_path.insert(0, BlockAv())
runpy.run_path({str(AV_STUB_PATH)!r})

import av
import faster_whisper.audio as fw_audio

assert av.audio.resampler.AudioResampler
assert av.audio.fifo.AudioFifo
assert issubclass(av.error.InvalidDataError, Exception)
for factory in (av.audio.resampler.AudioResampler, av.audio.fifo.AudioFifo):
    try:
        factory()
    except RuntimeError:
        pass
    else:
        raise AssertionError("stub constructors must fail loudly")
try:
    av.open("sample.wav")
except RuntimeError:
    pass
else:
    raise AssertionError("stub av.open must fail loudly")
try:
    fw_audio.decode_audio(b"")
except RuntimeError:
    pass
else:
    raise AssertionError("decode_audio must not silently use the stub")
print("ok")
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
