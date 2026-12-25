"""Offline comparison cuts using original takes and the editor's reference assets."""
from pathlib import Path
from creator_os.agents.common import load_json
from creator_os.quick import render_plan


def reference(root, genesis):
    if genesis:
        stem = "Genesis/Backwards"
        folder = "Genesis/"
        media = "impact orbit 26-961 impact 27-129 29-143 30-148 brake switch switch choice test test reverse 41-184 compare impact 26-961 orbit"
        labels = "No parachute|Which test was missing?|Solar wind|A midair catch|The recovery plan|Inside the capsule|The switch X-ray|Inertia|Contact closes|The timer starts|One last test|The cancelled test|What did it miss?|Turn the switch around|Built to the drawing|A shared failure|Utah, 2004|A second ending|What defeats both backups?"
        urls = [l for l in (root / folder / "Description.txt").read_text(encoding="utf8").splitlines() if l.startswith("https://")]
        sources = {k: dict(label="NASA / " + title, url=url, credit=credit) for k, title, url, credit in zip(
            ["report","mission","landing"], ["Mishap report","Genesis","Landing"], urls,
            ["NASA Genesis Mishap Investigation Board, sections 1, 4 and 5. Simplified explanatory animations.",
             "NASA Science. Mission overview and spacecraft concept.", "Genesis Mission / NASA. Utah, 8 September 2004."], strict=True)}
    else:
        stem = "The Warning"
        folder = "engine/backend/creator_os/photo_doc/films/teton/photos/"
        media = "hole1 breach aerial hole2 aerial page67 page67 page67 choice rexburg rexburg hole4 breach timeline after aerial"
        labels = "Two sheriffs|How much time?|Teton Dam, Idaho|Watch the dark patch|10:43 AM|The federal audit|The engineer recalls|The sheriff recalls|You take the call|Two responses|Still on the air|The callback|11:57 AM|74 minutes|Time downstream|What happens next?"
        ledger = load_json(root / folder / "../photos.json")
        sources = {k:dict(label=v["author"][:52], url=v["page"], credit=" ".join(v.values())[:1200])
                   for k,v in ledger["photos"].items() if k in media.split()+["hole3"]}
        sources["audit"] = dict(label="US GAO / June 1977",url="https://www.gao.gov/assets/ced-77-85.pdf",credit="CED-77-85, pp. 66-68")
    scenes = []
    for r, item, label in zip(load_json(root / (stem+".json"))["lines"], media.split(), labels.split("|"), strict=True):
        src = ("landing" if item=="impact" else "mission" if item=="orbit" else "report") if genesis else (item if item in sources else "audit")
        scene = dict(line=r["caption"], label=label, audio=r["audio"], source=src)
        if item == "choice":
            scene.update(kind=item, options=["Check wiring","Spin the unit"] if genesis else ["Alert families","Send a deputy"])
        elif item == "timeline":
            scene.update(kind=item, events=[["10:43","Alert"],["11:57","Breach"]])
        elif item in ("brake","switch","compare","reverse"):
            scene.update(kind=item)
        else:
            doc = item in ("page67","test","27-129","29-143","30-148","41-184")
            scene.update(kind="photo", file=folder+item+(".png" if item=="test" else ".jpg"),
                         fit="contain" if doc else "cover", provenance="document" if doc else "archive")
            excerpts={"words":[444,90,1278,292],"twist":[444,472,1278,725],
                      "paper":[154,99,1225,203],"test":[155,391,993,456]}
            if r["id"] in excerpts:
                scene.update(excerpt=excerpts[r["id"]],motion="none")
            if item=="hole2":
                scene["files"]=[folder+f"hole{i}.jpg" for i in range(1,5)]
        scenes.append(scene)
    return dict(title=Path(stem).name, series="Fatal Flaws", format="film", scenes=scenes,
                sources=sources, sound={"bed":"room","bed_db":-25})


if __name__ == "__main__":
    root = Path("data/fatal-preview")
    for genesis in (True,False):
        print(render_plan(root, "genesis" if genesis else "warning", reference(root,genesis), preview=True))

