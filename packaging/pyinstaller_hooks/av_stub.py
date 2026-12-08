"""Install a minimal ``av`` stub when PyAV is excluded from the bundle.

``faster_whisper.audio`` imports PyAV at module import time, but the app always
decodes audio through ffmpeg and passes a NumPy array to
``WhisperModel.transcribe()``. PyAV is excluded from the desktop bundle to
avoid shipping a second FFmpeg stack, so this runtime hook satisfies the
module-level import. Any unexpected call into PyAV fails with an explicit
RuntimeError instead of an obscure ImportError.
"""

import importlib
import sys
import types


def _install_av_stub() -> None:
    if "av" in sys.modules:
        return
    try:
        importlib.import_module("av")
        return
    except ModuleNotFoundError:
        pass

    av = types.ModuleType("av")
    av.__path__ = []  # type: ignore[attr-defined]

    audio = types.ModuleType("av.audio")
    audio.__path__ = []  # type: ignore[attr-defined]
    resampler = types.ModuleType("av.audio.resampler")
    fifo = types.ModuleType("av.audio.fifo")
    error = types.ModuleType("av.error")

    class _Unavailable:
        def __init__(self, *args, **kwargs):
            del args, kwargs
            raise RuntimeError(
                "PyAV is not bundled in this build; audio is decoded via ffmpeg."
            )

    class AudioResampler(_Unavailable):
        pass

    class AudioFifo(_Unavailable):
        pass

    class InvalidDataError(Exception):
        pass

    resampler.AudioResampler = AudioResampler
    fifo.AudioFifo = AudioFifo
    error.InvalidDataError = InvalidDataError
    audio.resampler = resampler
    audio.fifo = fifo

    def _open(*args, **kwargs):
        del args, kwargs
        raise RuntimeError(
            "PyAV is not bundled in this build; audio is decoded via ffmpeg."
        )

    av.open = _open
    av.audio = audio
    av.error = error

    sys.modules["av"] = av
    sys.modules["av.audio"] = audio
    sys.modules["av.audio.resampler"] = resampler
    sys.modules["av.audio.fifo"] = fifo
    sys.modules["av.error"] = error


_install_av_stub()
