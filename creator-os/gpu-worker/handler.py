"""RunPod Serverless entry point: one clip per job. UNTESTED ON A GPU.

The app calls /run with {"input": <clip spec>} and reads {"video_b64": ...} from the job output.
An input that can never work comes back as {"error": "bad input: ..."} so the app does not retry it."""
import os

import runpod

from generate import BadInput, generate, preload


def handler(job):
    try:
        return generate(job["input"])
    except BadInput as e:
        return {"error": f"bad input: {e}"}


if __name__ == "__main__":
    if os.environ.get("PRELOAD_MODELS"):
        try:
            preload(os.environ["PRELOAD_MODELS"])  # during the worker's start, before it takes jobs
        except Exception as e:  # noqa: BLE001 - jobs load the model themselves and report the real error
            print(f"preload failed: {type(e).__name__}: {e}", flush=True)
    runpod.serverless.start({"handler": handler})
