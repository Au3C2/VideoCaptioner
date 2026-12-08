"""Tests for the doctor runtime checks added with desktop bundle slimming."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_runtime_checks_available() -> None:
    """Run the native-library checks in a subprocess.

    Importing onnxruntime/ctranslate2 after other test modules have loaded
    unrelated native libraries can crash the pytest process, so keep the
    checks isolated from the main interpreter.
    """
    script = """
from videocaptioner.cli.commands.doctor import (
    _check_faster_whisper_runtime,
    _check_modelscope_runtime,
)

for check in (_check_faster_whisper_runtime(), _check_modelscope_runtime()):
    assert check.status == "ok", check.message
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
