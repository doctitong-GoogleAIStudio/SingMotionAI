"""Calm 12 s video of the original selfie (developer request, 2026-12-02).

The original picture is used as it is (only the camera-app "VIP" icon strip at the top is cropped off). The song
starts at 0:00. Requirements: no exaggerated facial expression, mouth or lip movement; no wide-open mouth; no head
movement. LongCat runs in 8-step distilled mode with guidance re-enabled: audio guidance below 1 weakens the
audio-driven mouth motion, and text guidance above 1 activates a negative prompt against exaggeration and movement.

  .venv\\Scripts\\python scripts\\selfie_calm.py --variant v1
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from singmotion.config import INPUTS  # noqa: E402
from singmotion.providers import CALM_NEGATIVE, CALM_PROMPT  # noqa: E402,F401  (reusable calm template)

SELFIE = INPUTS / "HaAuhLKY_noicon.png"
SONG = INPUTS / "songs" / "Making Love Out of Nothing at All.mp4"

PROMPT = (
    "A woman with shoulder-length brown hair and bangs, wearing a red top and a thin necklace, sits on a cream sofa "
    "in her living room and sings the song softly and calmly, looking straight into the camera. Her head stays "
    "completely still, facing the camera, with no nodding, no tilting and no turning. Her shoulders and body stay "
    "still. Her lips move gently and subtly with the words; the mouth opens only slightly and is never wide open; "
    "relaxed lips and jaw. Her face stays calm and relaxed with a soft, gentle expression and only natural blinking. "
    "Smooth skin, soft indoor lighting, static camera. Realistic.")

NEGATIVE = (
    "exaggerated mouth movements, mouth wide open, big open mouth, exaggerated lip movements, showing many teeth, "
    "exaggerated facial expressions, grimacing, raised eyebrows, head movement, head nodding, head shaking, head "
    "tilting, head turning, swaying, body movement, shoulder movement, hand gestures, hands, camera movement, "
    "blurred details, overexposed, worst quality, low quality, JPEG compression residue, deformed face, disfigured")

# PROMPT / NEGATIVE above are the specific version for this test (this woman, this room). The reusable calm
# template that describes no particular person or room is singmotion.providers.CALM_PROMPT / CALM_NEGATIVE.

VARIANTS = {
    "v1": {"text_cfg": 1.5, "audio_cfg": 0.75},   # mild: 75 % audio pull on the mouth
    "v2": {"text_cfg": 2.0, "audio_cfg": 0.55},   # stronger: 55 % audio pull, stronger negative prompt
}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", choices=list(VARIANTS), required=True)
    ap.add_argument("--duration", type=int, default=12)
    ap.add_argument("--song", type=Path, default=SONG)
    ap.add_argument("--name", help="output file stem in outputs/")
    a = ap.parse_args()
    from singmotion.pipeline import run_one
    opts = {**VARIANTS[a.variant], "negative_prompt": NEGATIVE}
    # H200 (141 GB): guidance doubles the DiT batch, which ran out of memory on the 80 GB H100 at 720p
    r = run_one(SELFIE, a.song, 0.0, a.duration, "Minimal movement", "longcat", "High (720p)", "H200",
                log=lambda m: print(m, flush=True), prompt=PROMPT, output_name=a.name or f"SingMotionAI_selfie_calm_{a.variant}_{a.duration}sec",
                identity_ref=SELFIE, gen_opts=opts, developer=True)   # 12 s is developer-only
    print("OUTPUT", r["output"])
    print(r["summary"])
