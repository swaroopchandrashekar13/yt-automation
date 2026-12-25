#!/usr/bin/env bash
# Downloads the Kokoro-82M voice model (Apache-2.0) used for narration.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p models
BASE=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
[ -f models/kokoro.onnx ] || curl -fL -o models/kokoro.onnx "$BASE/kokoro-v1.0.onnx"
[ -f models/voices.bin ]  || curl -fL -o models/voices.bin  "$BASE/voices-v1.0.bin"
ls -lh models
