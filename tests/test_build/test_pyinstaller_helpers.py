"""Tests for PyInstaller bundle helpers used by VideoCaptioner.spec."""

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from build_desktop import _bundle_version  # noqa: E402
from pyinstaller_helpers import drop_libs_dir_duplicates  # noqa: E402


def test_bundle_version_strips_pep440_suffixes() -> None:
    assert _bundle_version("1.4.4+au3c2") == "1.4.4"
    assert _bundle_version("1.4.5.dev8+g2b92ec0") == "1.4.5"
    assert _bundle_version("not-a-version") == "0.0.0"


def _analysis(binaries, datas=()):
    return SimpleNamespace(binaries=list(binaries), datas=list(datas))


def test_drops_root_level_entries_when_package_local_copy_exists() -> None:
    analysis = _analysis(
        binaries=[
            ("libop.dll", r"C:\pkg\pkg.libs\libop.dll", "BINARY"),
            ("libop.dll", r"C:\pkg\libop.dll", "BINARY"),
            ("other.dll", r"C:\pkg\other.dll", "BINARY"),
        ],
        datas=[("pkg.libs/libop.dll", r"C:\pkg\pkg.libs\libop.dll", "DATA")],
    )

    result = drop_libs_dir_duplicates(analysis)

    assert not any(dest == "libop.dll" for dest, _src, _kind in result.binaries)
    assert ("other.dll", r"C:\pkg\other.dll", "BINARY") in result.binaries


def test_keeps_explicit_package_local_destination() -> None:
    analysis = _analysis(
        binaries=[("pkg.libs/libop.dll", r"C:\pkg\pkg.libs\libop.dll", "BINARY")],
        datas=[("pkg.libs/libop.dll", r"C:\pkg\pkg.libs\libop.dll", "DATA")],
    )

    result = drop_libs_dir_duplicates(analysis)

    assert (
        "pkg.libs/libop.dll",
        r"C:\pkg\pkg.libs\libop.dll",
        "BINARY",
    ) in result.binaries


def test_keeps_root_copy_without_package_local_copy() -> None:
    analysis = _analysis(
        binaries=[("libop.dll", r"C:\pkg\libop.dll", "BINARY")],
        datas=[("numpy.libs/other.dll", r"C:\pkg\other.dll", "DATA")],
    )

    result = drop_libs_dir_duplicates(analysis)

    assert ("libop.dll", r"C:\pkg\libop.dll", "BINARY") in result.binaries


def test_supports_macos_dylibs_directory() -> None:
    analysis = _analysis(
        binaries=[
            ("libop.dylib", "/pkg/numpy/.dylibs/libop.dylib", "BINARY"),
            ("libop.dylib", "/pkg/libop.dylib", "BINARY"),
            ("keep.dylib", "/pkg/keep.dylib", "BINARY"),
        ],
        datas=[("numpy/.dylibs/libop.dylib", "/pkg/numpy/.dylibs/libop.dylib", "DATA")],
    )

    result = drop_libs_dir_duplicates(analysis)

    assert not any(dest == "libop.dylib" for dest, _src, _kind in result.binaries)
    assert ("keep.dylib", "/pkg/keep.dylib", "BINARY") in result.binaries


def test_drops_pythonwin_binaries_case_insensitively() -> None:
    analysis = _analysis(
        binaries=[
            (r"Pythonwin\win32ui.pyd", r"C:\pkg\Pythonwin\win32ui.pyd", "EXTENSION"),
            ("win32api.pyd", r"C:\pkg\win32\win32api.pyd", "EXTENSION"),
        ]
    )

    result = drop_libs_dir_duplicates(analysis)

    assert not any("pythonwin" in dest.lower() for dest, _src, _kind in result.binaries)
    assert ("win32api.pyd", r"C:\pkg\win32\win32api.pyd", "EXTENSION") in result.binaries
