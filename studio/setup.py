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
