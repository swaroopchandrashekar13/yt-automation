"""One-time setup: fetches the free Kokoro voice model and checks for FFmpeg."""
from __future__ import annotations

import hashlib
import shutil
import urllib.request

from . import config

BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
FILES = {
    "kokoro-v1.0.onnx": "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def lower_priority() -> None:
    """Below-normal priority for this process and the FFmpeg runs it starts, so the computer stays responsive while
    videos are made. They still use every core that's free; they just give way to whatever you're doing."""
    import os
    import sys

    if sys.platform == "win32":
        import ctypes

        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE          # a 64-bit handle: the default int would cut it in half
        k32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
    else:
        os.nice(10)


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run_setup() -> None:
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        path = config.MODELS_DIR / name
        if path.exists() and sha256(path) == digest:
            print(f"ok      {name}")
            continue
        print(f"fetch   {name} (one time, free)")
        tmp = path.with_suffix(".part")
        urllib.request.urlretrieve(BASE + name, tmp)
        if sha256(tmp) != digest:
            tmp.unlink()
            raise SystemExit(f"{name} didn't match its checksum, so it wasn't saved. Try again later.")
        tmp.replace(path)
        print(f"ok      {name}")
    print("ok      ffmpeg" if shutil.which("ffmpeg") else "missing ffmpeg: install it and make sure it's on your PATH")
    print("\nSetup finished. Start the dashboard with:  python -m studio serve")


def doctor() -> bool:
    """Checks everything the studio needs on this computer and says how to fix what's missing."""
    import importlib
    import sys

    from .stages import voice
    from .youtube import auth

    ok = True

    def line(good: bool, what: str, fix: str = "") -> None:
        nonlocal ok
        ok &= good
        print(f"{'ok     ' if good else 'MISSING'} {what}" + ("" if good or not fix else f"\n        -> {fix}"))

    line(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}", "install Python 3.11 or newer from python.org")
    for mod in ("fastapi", "uvicorn", "yaml", "PIL", "numpy", "soundfile", "kokoro_onnx",
                "googleapiclient", "google_auth_oauthlib"):
        try:
            importlib.import_module(mod)
            line(True, f"package {mod}")
        except ImportError:
            line(False, f"package {mod}", "pip install -r requirements.txt")
    line(shutil.which("ffmpeg") is not None, "ffmpeg", "winget install --id Gyan.FFmpeg -e  (then open a new terminal)")
    line(voice.espeak_ready(), "espeak-ng (draft voice, only used when Kokoro isn't set up)",
         "winget install --id eSpeak-NG.eSpeak-NG -e  (optional)")
    line(voice.kokoro_ready(), f"Kokoro voice model in {config.MODELS_DIR}", "python -m studio setup")
    try:
        importlib.import_module("creator_os.studio_export")
        line(True, "Creator OS (for make --from-creator-os)")
    except ImportError:
        print("note    Creator OS isn't installed here; only needed for make --from-creator-os")
    secrets = auth.client_secrets_file()
    line(secrets.exists(), f"OAuth client file {secrets}", "see WINDOWS.md, 'Connect your channels' (needed only to upload)")
    for slug, st in auth.status().items():
        if st["problem"]:
            line(False, f"YouTube token for {st['name']}: {st['problem']}", f"python -m studio connect {slug}")
        elif st["connected"]:
            line(True, f"YouTube token for {st['name']} ({st['identity']['handle']})")
        else:
            print(f"note    {st['name']} isn't connected to YouTube (python -m studio connect {slug})")
    return ok
