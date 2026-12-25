"""Local pilot. Uses curated seed data, no API keys, worker or uploads."""
import os
from pathlib import Path

from creator_os.agents import content
from creator_os.agents.common import load_json, save_json
from creator_os.quick import credits, render_plan, text
from creator_os.config import reset_settings
from creator_os.media import graphics
from creator_os.providers.tts import KokoroTTS


def main():
    os.environ.update(CREATOR_OS_LLM_CHAIN="offline", CREATOR_OS_KOKORO_MODEL_PATH="../models/kokoro.onnx",
                      CREATOR_OS_KOKORO_VOICES_PATH="../models/voices.bin")
    root = Path("data/quick-pilot").resolve()
    os.environ["CREATOR_OS_DATA_DIR"] = str(root)
    reset_settings()
    dossier = load_json("../seed/knowledge/mars-climate-orbiter-units.json")
    dossier["_provider"] = "seed_pack"
    checked = content.FactCheckingAgent().execute(content.FactCheckIn(
        dossier_path=save_json(root/"pack.json", dossier)), "mars")
    verified = load_json(checked.verified_path)
    script = content.ScriptwritingAgent._compose_offline(verified)
    board = content.StoryboardAgent().execute(content.StoryboardIn(
        script_path=save_json(root/"script.json", script), verified_path=checked.verified_path), "mars")
    tts = KokoroTTS()
    scenes, sources = [], {}
    for i, sc in enumerate(load_json(board.storyboard_path)["scenes"]):
        if sc["kind"] != "narration":
            continue
        ctx = graphics.Ctx(W=1280, H=720, theme=graphics.Theme(), section="", seed=i+1)
        frame = graphics.background_frame(ctx, 0)
        graphics.draw_scene(frame, sc["visual"], 48, 60, ctx)
        file = f"frame-{i}.png"
        frame.convert("RGB").save(root/file)
        line = sc["text"]
        audio = f"take-{i}.wav"
        if not (root/audio).exists():
            tts.synthesize(line, root/audio, voice="af_heart", speed=.96)
        scenes.append(dict(kind="photo", file=file, fit="cover", provenance="original", motion="pull" if i%2 else "push",
                           label=text(sc["section"] or "Mars Climate Orbiter",32), line=line, audio=audio,
                           source=credits(verified, sc["fact_ids"], sources)))
    print(render_plan(root, "mars", dict(title=script["title"], series="Fatal Flaws", format="film",
        sources=sources, scenes=scenes, sound={"bed":"room","bed_db":-25}), preview=True))


if __name__ == "__main__":
    main()

