"""Scene options for the final video (developer request, 2026-12-02).

The same person from the selfie is re-photographed (Qwen-Image-Edit-2511) in several scenes; the developer picks one;
that still is animated with LongCat-Video-Avatar 1.6 and the original soundtrack.

Step 1  stills:  .venv\\Scripts\\python scripts\\street_scene.py stills            (2 versions per scene)
Step 2  video:   .venv\\Scripts\\python scripts\\street_scene.py video --scene avenue --still jobs\\scenes\\avenue_b.png
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from singmotion import cloud, face as F  # noqa: E402
from singmotion.config import INPUTS, JOBS  # noqa: E402

SELFIE = INPUTS / "HaAuhLKY_noicon.png"        # developer's current selfie, camera-app icon cropped off
# (first selfie cheche_noicon.png was replaced by the developer on 2026-12-02)
SONG = INPUTS / "songs" / "Making Love Out of Nothing at All.mp4"   # was "Bakit Pa(1).mp4" until 2026-12-02 21:15
OUT = JOBS / "scenes"
SEEDS = {"a": 11, "b": 22}

KEEP = ("Re-photograph the same woman from the input photo as a realistic photograph. Keep her face, facial "
        "features, skin tone, age, brown hairstyle with bangs, small hoop earrings, thin necklace and red "
        "short-sleeved top exactly the same. ")
FRAMING = ("The camera is slightly to her side at hip height: a medium shot framed from just above her head down to "
           "her hips. Her head is turned three-quarters toward the camera, looking just past the camera, calm natural "
           "expression, lips gently closed. Photorealistic, natural skin texture, sharp focus on her face, shallow "
           "depth of field, 50mm lens. ")
VIDEO_COMMON = ("She sings the song gently and naturally. Static camera beside her at hip height. She mostly looks "
                "away from the camera, and now and then turns her head to glance at the camera before looking away "
                "again. Her lip movements are natural and understated, the mouth opens moderately and never wide, "
                "subtle facial expressions, natural blinking. {hands} ")

# scene key -> (still description, hands in the still, video description)
SCENES = {
    "avenue": (
        "She stands outdoors with her back and shoulders leaning against the wall of a city building on the "
        "sidewalk of a busy avenue, wearing dark blue jeans. Behind her, a busy multi-lane avenue with cars and taxis "
        "driving by, city buildings and a few distant pedestrians, warm late-afternoon golden-hour sunlight.",
        "both hands resting in the front pockets of her jeans",
        "A woman with brown hair and bangs, wearing a red top and jeans, stands with her back against the wall of a "
        "city building on a busy avenue. Behind her, cars and taxis keep driving past and pedestrians walk in the "
        "distance, warm golden-hour sunlight, shallow depth of field."),
    "rooftop": (
        "She stands on a modern rooftop terrace at sunset, wearing dark blue jeans, a glass railing behind her and a "
        "wide city skyline with tall towers glowing in orange and pink sunset light, a few lights starting to turn "
        "on in the buildings.",
        "both hands resting in the front pockets of her jeans",
        "A woman with brown hair and bangs, wearing a red top and jeans, stands on a rooftop terrace at sunset with "
        "the city skyline behind her. A light evening breeze moves her hair slightly, clouds drift slowly, the city "
        "lights twinkle, warm orange and pink sunset light."),
    "beach": (
        "She stands barefoot on a sandy beach at golden hour, wearing white linen trousers, the ocean behind her with "
        "gentle waves rolling onto the shore, the low sun near the horizon, a soft breeze lifting a few strands of "
        "her hair.",
        "her arms relaxed with both hands loosely clasped behind her back",
        "A woman with brown hair and bangs, wearing a red top and white linen trousers, stands on a sandy beach at "
        "golden hour. Behind her the ocean waves roll gently onto the shore and sparkle in the low sun, a soft sea "
        "breeze moves her hair."),
    "neon_night": (
        "She stands on a city street at night after the rain, wearing a black leather jacket open over the red top and "
        "dark jeans, colourful neon shop signs in pink, blue and purple behind her, wet pavement reflecting the neon "
        "lights, cinematic music-video lighting with soft neon glow on her face.",
        "both hands in the pockets of her leather jacket",
        "A woman with brown hair and bangs, wearing a black leather jacket over a red top, stands on a city street at "
        "night after the rain, colourful neon signs glowing behind her. Cars with headlights pass slowly in the "
        "background, neon reflections shimmer on the wet pavement, cinematic music-video lighting."),
    "garden": (
        "She stands on a path in a lush flower garden in soft morning daylight, wearing dark blue jeans, blooming "
        "pink and white flowers and green trees behind her, gentle sunlight filtering through the leaves.",
        "both hands resting in the front pockets of her jeans",
        "A woman with brown hair and bangs, wearing a red top and jeans, stands in a lush flower garden in soft "
        "daylight. Leaves and flowers sway gently in the breeze behind her, sunlight filters through the trees, a "
        "few petals drift by."),
}


def still_prompt(key: str) -> str:
    scene, hands, _ = SCENES[key]
    return KEEP + scene + f" She has {hands}. " + FRAMING


HANDS_VIDEO = {
    "avenue": "Her hands stay in the front pockets of her jeans the whole time, no hand gestures.",
    "rooftop": "Her hands stay in the front pockets of her jeans the whole time, no hand gestures.",
    "beach": "Her hands stay loosely clasped behind her back the whole time, no hand gestures.",
    "neon_night": "Her hands stay in the pockets of her leather jacket the whole time, no hand gestures.",
    "garden": "Her hands stay in the front pockets of her jeans the whole time, no hand gestures.",
}


def video_prompt(key: str) -> str:
    if key in CALM_VIDEO:
        return CALM_VIDEO[key]
    return SCENES[key][2] + " " + VIDEO_COMMON.format(hands=HANDS_VIDEO[key]) + "Realistic."


# Developer feedback on 2B (2026-12-02): head, mouth, lips and body still exaggerated; abdomen protrudes; shirt should
# fit; less head movement; smooth face. -> retouch the still (fitted shirt, flat stomach, smooth skin taken from the
# real selfie) and animate with a calm, near-still prompt.
RETOUCH_PROMPT = (
    "Edit image 1. Keep the woman's pose with both hands in her jeans pockets, the rooftop terrace, the glass railing, "
    "the sunset city skyline, the lighting, the framing and the camera angle of image 1 exactly the same. Make her "
    "face look like the woman in image 2: smooth, soft, even skin with a gentle soft-focus glow, fewer wrinkles and "
    "fine lines, the same face shape, eyes, nose and lips as image 2. Keep her brown hairstyle with bangs, hoop "
    "earrings and thin necklace. Replace the loose red t-shirt with a neatly fitted red crew-neck t-shirt that follows "
    "her figure, full length, its hem reaching down over the waistband of her jeans so her stomach is completely "
    "covered (not a crop top, no bare midriff), with a flat stomach and no bulge or protruding belly. "
    "Photorealistic, natural.")
CALM_VIDEO = {
    "rooftop_calm": (
        "A woman with brown hair and bangs and smooth skin, wearing a fitted red t-shirt and jeans, stands still and "
        "upright on a rooftop terrace at sunset with the city skyline behind her. She sings the song softly and calmly, "
        "like quietly singing along. Her head stays almost still, with only very small, slow movements; her shoulders "
        "and body stay still, no swaying, no leaning. Her lips move gently and subtly with the words, the mouth opens "
        "only a little, relaxed lips, no exaggerated mouth shapes. Calm, soft, gentle facial expression, natural "
        "blinking. She looks toward the camera, now and then glancing slightly to the side with her eyes. Her hands "
        "stay in the front pockets of her jeans the whole time, no hand gestures. Static camera at hip height. A light "
        "evening breeze moves her hair slightly, the city lights twinkle softly, warm orange and pink sunset light. "
        "Realistic."),
}


def retouch(still: Path, seeds: list[int]):
    res = cloud.scene_images([still, SELFIE], RETOUCH_PROMPT, seeds, OUT,
                             names=[f"{still.stem}_retouch_s{s}" for s in seeds])
    ref = F.analyse_selfie(SELFIE).embedding
    for p in res["paths"]:
        r = F.analyse_selfie(p)
        sim = F.cosine(ref, r.embedding) if r.embedding is not None else None
        print({"file": p.name, "identity_cosine": None if sim is None else round(float(sim), 3),
               "face_height_px": r.metrics.get("face_height_px"), "pose": r.metrics.get("head_pose_deg"),
               "notes": r.messages})
    print("usd", res["usd_estimated"], "seconds", res["seconds_wall_local"])


def stills(keys: list[str]):
    jobs = [(k, v, s) for k in keys for v, s in SEEDS.items()]
    res = cloud.scene_images(SELFIE, [still_prompt(k) for k, _, _ in jobs], [s for _, _, s in jobs], OUT,
                             names=[f"{k}_{v}" for k, v, _ in jobs])
    ref = F.analyse_selfie(SELFIE).embedding
    rows = []
    for p in res["paths"]:
        r = F.analyse_selfie(p)
        sim = F.cosine(ref, r.embedding) if r.embedding is not None else None
        rows.append({"file": p.name, "face_ok": r.ok, "identity_cosine": None if sim is None else round(float(sim), 3),
                     "face_height_px": r.metrics.get("face_height_px"), "pose": r.metrics.get("head_pose_deg"),
                     "notes": r.messages})
    (OUT / "stills_report.json").write_text(json.dumps({"run": {k: v for k, v in res.items() if k != "paths"},
                                                        "stills": rows}, indent=2, default=str))
    for r in rows:
        print(r)
    print("usd", res["usd_estimated"], "seconds", res["seconds_wall_local"], "gen", res.get("seconds_generation"))


def video(scene: str, still: Path, duration: int, name: str, gain_db: float = 0.0):
    from singmotion.pipeline import run_one
    r = run_one(still, SONG, 0.0, duration, "Natural expressive movement", "longcat", "High (720p)", "H100",
                log=lambda m: print(m, flush=True), prompt=video_prompt(scene), output_name=name, identity_ref=SELFIE,
                cond_gain_db=gain_db, developer=True)   # 12 s is developer-only
    print("OUTPUT", r["output"])
    print(r["summary"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["stills", "video", "prompts", "retouch"])
    ap.add_argument("--gain-db", type=float, default=0.0, help="conditioning-vocal level change (<= 0)")
    ap.add_argument("--seeds", type=int, nargs="*", default=[7, 22, 51])
    ap.add_argument("--scenes", nargs="*", default=list(SCENES))
    ap.add_argument("--scene")
    ap.add_argument("--still", type=Path)
    ap.add_argument("--duration", type=int, default=12)
    ap.add_argument("--name", default="SingMotionAI_12sec")
    a = ap.parse_args()
    if a.step == "stills":
        stills(a.scenes)
    elif a.step == "prompts":
        for k in SCENES:
            print(k, "\n  STILL:", still_prompt(k), "\n  VIDEO:", video_prompt(k))
    elif a.step == "retouch":
        retouch(a.still, a.seeds)
    else:
        video(a.scene, a.still, a.duration, a.name, a.gain_db)
