# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build recipe for the VideoCaptioner desktop bundle.

Produces two executables sharing one COLLECT (``lib`` runtime dir):
- VideoCaptioner.exe     windowed GUI entry (videocaptioner/gui_entry.py)
- VideoCaptioner-cli.exe console CLI entry (videocaptioner/__main__.py)
"""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

block_cipher = None

ROOT = Path(SPECPATH)
RUNTIME_DIR = Path(os.environ.get("VIDEOCAPTIONER_DESKTOP_RUNTIME_DIR", ROOT / "build" / "desktop-runtime"))


def _data(src: Path, dest: str):
    return (str(src), dest)


datas = [
    _data(ROOT / "resource" / "assets", "resource/assets"),
    _data(ROOT / "resource" / "fonts", "resource/fonts"),
    _data(ROOT / "resource" / "subtitle_style", "resource/subtitle_style"),
    _data(ROOT / "resource" / "translations", "resource/translations"),
    _data(ROOT / "videocaptioner" / "core" / "prompts", "videocaptioner/core/prompts"),
]

runtime_bin = RUNTIME_DIR / "resource" / "bin"
if runtime_bin.exists():
    datas.append(_data(runtime_bin, "resource/bin"))

hiddenimports = [
    "PyQt5",
    "PyQt5.QtCore",
    "PyQt5.QtGui",
    "PyQt5.QtWidgets",
    "PyQt5.QtMultimedia",
    "PyQt5.QtMultimediaWidgets",
    "PyQt5.QtSvg",
    "PyQt5.sip",
    "openai",
    "requests",
    "edge_tts",
    "diskcache",
    "yt_dlp",
    "modelscope",
    "psutil",
    "json_repair",
    "langdetect",
    "pydub",
    "tenacity",
    "GPUtil",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFont",
    "fontTools",
    "fontTools.ttLib",
]
hiddenimports += collect_submodules("qfluentwidgets")

excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "numpy.testing",
    "pytest",
    "pyright",
    "ruff",
    "test",
    "unittest",
    # PyAV is only used by faster_whisper.audio.decode_audio(). The app decodes
    # audio through the bundled ffmpeg binary instead (see
    # videocaptioner/core/asr/faster_whisper.py), so shipping PyAV's FFmpeg
    # libraries would duplicate ~135 MB of codecs already present in ffmpeg.
    # packaging/pyinstaller_hooks/av_stub.py keeps the import working.
    "av",
    # Optional Hugging Face Xet transfer backend; huggingface_hub falls back to
    # regular HTTP downloads when the package is absent.
    "hf_xet",
    # pywin32's IDE subpackage, pulled in by PyInstaller's pywin32 hook. The
    # window-effects code only uses the win32api/win32gui modules. The on-disk
    # package name is lowercase; both spellings are listed because module name
    # matching is case-sensitive.
    "Pythonwin",
    "pythonwin",
    # modelscope/__init__.py imports its inference/training subpackages inside
    # a TYPE_CHECKING block. PyInstaller follows that block and bundles the
    # whole model zoo (~1900 modules). The app only uses hub downloads, which
    # live in modelscope.hub and do not touch these packages.
    "modelscope.exporters",
    "modelscope.metrics",
    "modelscope.models",
    "modelscope.msdatasets",
    "modelscope.pipelines",
    "modelscope.preprocessors",
    "modelscope.trainers",
]

# numpy registers its package-local DLL directory (numpy.libs) at runtime with
# os.add_dll_directory. PyInstaller also copies the same DLLs to the bundle
# root, duplicating ~21 MB; keep the package-local copies and drop the root
# duplicates.
runtime_hooks = [str(ROOT / "packaging" / "pyinstaller_hooks" / "av_stub.py")]


def _drop_libs_dir_duplicates(analysis):
    """Drop redundant DLLs from the bundle root and unused pywin32 IDE binaries.

    numpy's package-local directory is registered with os.add_dll_directory at
    import time, so the duplicate at the bundle root is redundant. Entries whose
    destination already points into the *.libs directory are kept. Pythonwin's
    win32ui.pyd is reached only through the excluded IDE package (its MFC
    dependency comes along with it).
    """
    kept = []
    for dest, src, typecode in analysis.binaries:
        src_parent = Path(src).parent.name
        dest_path = Path(dest.replace("\\", "/"))
        is_root_copy = len(dest_path.parts) == 1
        if src_parent.endswith(".libs") and is_root_copy:
            continue
        if dest_path.parts and dest_path.parts[0].lower() == "pythonwin":
            continue
        kept.append((dest, src, typecode))
    analysis.binaries = kept
    return analysis

# MSVC runtime DLLs must not be UPX-compressed (loader compatibility)
upx_exclude = [
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "concrt140.dll",
    "ucrtbase.dll",
]

icon = str(ROOT / "resource" / "assets" / "logo.ico")
if not Path(icon).exists():
    icon = None


def _analysis(entry: str):
    return Analysis(
        [str(ROOT / entry)],
        pathex=[str(ROOT)],
        binaries=[],
        datas=datas,
        hiddenimports=hiddenimports,
        hookspath=[],
        hooksconfig={},
        runtime_hooks=runtime_hooks,
        excludes=excludes,
        win_no_prefer_redirects=False,
        win_private_assemblies=False,
        cipher=block_cipher,
        noarchive=False,
    )


gui_a = _drop_libs_dir_duplicates(_analysis("videocaptioner/gui_entry.py"))
cli_a = _drop_libs_dir_duplicates(_analysis("videocaptioner/__main__.py"))

gui_pyz = PYZ(gui_a.pure, gui_a.zipped_data, cipher=block_cipher)
cli_pyz = PYZ(cli_a.pure, cli_a.zipped_data, cipher=block_cipher)

gui_exe = EXE(
    gui_pyz,
    gui_a.scripts,
    [],
    exclude_binaries=True,
    name="VideoCaptioner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    contents_directory="lib",
)

cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name="VideoCaptioner-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    contents_directory="lib",
)

coll = COLLECT(
    gui_exe,
    cli_exe,
    gui_a.binaries,
    gui_a.zipfiles,
    gui_a.datas,
    cli_a.binaries,
    cli_a.zipfiles,
    cli_a.datas,
    strip=False,
    upx=True,
    upx_exclude=upx_exclude,
    name="VideoCaptioner",
)

if sys.platform == "darwin":
    # build_desktop.py renders resource/assets logo into a .icns and exports
    # its path here; without it the bundle falls back to PyInstaller's
    # default Python icon.
    bundle_icon = os.environ.get("VIDEOCAPTIONER_APP_ICON", "")
    bundle_kwargs = {"icon": bundle_icon} if bundle_icon and Path(bundle_icon).exists() else {}
    bundle_version = os.environ.get("VIDEOCAPTIONER_APP_VERSION", "") or "0.0.0"
    app = BUNDLE(
        coll,
        name="VideoCaptioner.app",
        version=bundle_version,
        bundle_identifier="com.weifeng.videocaptioner",
        info_plist={
            "CFBundleName": "VideoCaptioner",
            "CFBundleDisplayName": "VideoCaptioner",
            "NSHighResolutionCapable": True,
            # The COLLECT contains the console CLI executable, so PyInstaller
            # marks the whole bundle LSBackgroundOnly (no Dock icon, no
            # Cmd-Tab). The GUI is a regular windowed app — override it.
            "LSBackgroundOnly": False,
        },
        **bundle_kwargs,
    )
