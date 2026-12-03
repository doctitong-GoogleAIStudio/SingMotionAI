"""Calm paid-service bake-off (SingMotion_Calm_Paid_Service_Prompt.md, step 5).

Same inputs for every option: inputs/HaAuhLKY_noicon.png + "Making Love Out of Nothing at All" from 0:00, 10 s, calm.
Outputs: outputs/<Option>_calm_10sec.mp4 (+ _uncorrected copy when a sync correction is applied), per-option results
in reports/bakeoff/<Option>.json, and a Compare view with calm v2 (first 10 s) as the reference.

  .venv\\Scripts\\python scripts\\paid_bakeoff.py --plan                    # free: planned runs and cost, no calls
  .venv\\Scripts\\python scripts\\paid_bakeoff.py --run WaveSpeed-LongCat16 fal-H3Max ...
  .venv\\Scripts\\python scripts\\paid_bakeoff.py --run WaveSpeed-LongCat16 --tag tuned --opts "{\\"resolution\\": \\"720p\\"}"
  .venv\\Scripts\\python scripts\\paid_bakeoff.py --reference                # free: cut + assess calm v2 first 10 s
  .venv\\Scripts\\python scripts\\paid_bakeoff.py --compare                  # free: build the Compare view
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

# Every record of this phase is tagged, and the phase cap ($8) is enforced on top of the total budget.
os.environ.setdefault("SINGMOTION_PHASE", "paid_calm")
os.environ.setdefault("SINGMOTION_PHASE_BUDGET_USD", "8")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from singmotion import assess as A  # noqa: E402
from singmotion import cloud, providers  # noqa: E402
from singmotion.config import INPUTS, JOBS, OUTPUTS, PHASE, PHASE_BUDGET_USD, REPORTS  # noqa: E402
from singmotion.media import run as ffrun, video_info  # noqa: E402
from singmotion.config import FFMPEG  # noqa: E402

SELFIE = INPUTS / "HaAuhLKY_noicon.png"
SONG = INPUTS / "songs" / "Making Love Out of Nothing at All.mp4"
DURATION = 10
SEED = providers.DEFAULT_SEED
OUT_DIR = REPORTS / "bakeoff"
REF_SRC = OUTPUTS / "SingMotionAI_selfie_calm_v2_12sec.mp4"   # approved calm v2 look (same selfie, song, start)
REF_NAME = "Reference-CalmV2_calm_10sec"

# name -> (model key, quality, generator options, prompt)
OPTIONS = {
    "fal-LongCat": ("fal_longcat", "-", {}, None),   # brief's #1: endpoint does not exist on fal (not invented)
    "WaveSpeed-LongCat16": ("wavespeed_longcat16", "-", {"resolution": "480p", "seed": SEED}, providers.CALM_PROMPT),
    "Hedra-Character3": ("hedra_character3", "-", {"resolution": "720p"}, providers.CALM_PROMPT),
    "fal-H3Max": ("fal_h3", "-", {"resolution": "480P", "seed": SEED}, None),
    "fal-FlashTalk": ("fal_flashtalk", "-", {"seed": SEED}, None),
    "LongCat-CalmFast": ("longcat_fast", "Draft (480p)", {}, providers.CALM_PROMPT),
}


def plan() -> dict:
    rows, total = [], 0.0
    for name, (m, q, o, _) in OPTIONS.items():
        if providers.is_provider(m):
            spec = providers.PROVIDERS[m]
            usd = 0.0 if spec.status == "unavailable" else spec.price(DURATION, o.get("resolution"))
            rows.append({"option": name, "model": m, "status": spec.status, "usd": usd,
                         "key": spec.key_env, "key_present": bool(os.environ.get(spec.key_env))})
        else:
            e = cloud.estimate(m, DURATION, q)
            usd = e["usd"]
            rows.append({"option": name, "model": m, "status": "ok", "usd": usd, "basis": e["basis"]})
        total += usd
    return {"runs": rows, "first_pass_usd": round(total, 2), "phase": PHASE, "phase_cap_usd": PHASE_BUDGET_USD,
            "phase_spent_usd": round(cloud.spent_usd(PHASE), 2), "total_spent_usd": round(cloud.spent_usd(), 2)}


def _gates_for(job_dir: Path, stem: str, selfie_fr: dict) -> dict | None:
    p = job_dir / f"assessment_{stem}.json"
    return A.gates(json.loads(p.read_text()), selfie_fr) if p.exists() else None


def run(name: str, tag: str = "", extra: dict | None = None, gain_db: float = 0.0) -> dict:
    from singmotion.pipeline import run_one
    model, quality, opts, prompt = OPTIONS[name]
    opts = {**opts, **(extra or {})}
    out_name = f"{name}{'-' + tag if tag else ''}_calm_{DURATION}sec"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    res = {"option": name, "tag": tag, "model": model, "opts": opts, "cond_gain_db": gain_db, "output": f"{out_name}.mp4"}
    try:
        r = run_one(SELFIE, SONG, 0.0, DURATION, "Minimal movement", model, quality, None,
                    log=lambda m: print(m, flush=True), prompt=prompt, output_name=out_name, identity_ref=SELFIE,
                    gen_opts=opts, cond_gain_db=gain_db)
    except providers.ProviderUnavailable as e:
        res.update({"status": "unavailable", "error": str(e)})
    except Exception as e:
        res.update({"status": "failed", "error": f"{type(e).__name__}: {e}"[:800]})
    else:
        fr = A.selfie_framing(SELFIE)
        rec = r["record"]
        res.update({"status": "ok", "record": rec, "gates": A.gates(r["report"], fr),
                    "gates_before_correction": (_gates_for(r["job_dir"], Path(r["correction"]["uncorrected_file"]).stem, fr)
                                                if r["correction"] else None),
                    "summary": r["summary"]})
    (OUT_DIR / f"{out_name}.json").write_text(json.dumps(res, indent=2, default=A._json))
    g = res.get("gates")
    print(f"RESULT {out_name}: {res['status']}"
          + (f" | accuracy {'PASS' if g['accuracy_pass'] else 'FAIL'} | calm {'PASS' if g['calm_pass'] else 'FAIL'}"
             f" | failed: {g['failed']}" if g else f" | {res.get('error', '')[:300]}"))
    return res


def _latest_bakeoff_job() -> Path:
    jobs = sorted(p for p in JOBS.glob(f"*_{DURATION}s") if (p / "final_soundtrack.wav").exists())
    if not jobs:
        raise SystemExit("No 10 s job yet: run at least one bake-off option first.")
    return jobs[-1]


def reference() -> dict:
    """First 10 s (250 frames) of the approved calm v2 video, with the same original soundtrack, assessed and gated."""
    job = _latest_bakeoff_job()
    out = OUTPUTS / f"{REF_NAME}.mp4"
    ffrun([FFMPEG, "-y", "-v", "error", "-i", str(REF_SRC), "-i", str(job / "final_soundtrack.wav"), "-map", "0:v:0",
           "-map", "1:a:0", "-frames:v", "250", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-c:a", "aac",
           "-b:a", "256k", "-ar", "48000", "-t", "10", "-movflags", "+faststart",
           "-metadata", "comment=AI-generated animation (SingMotion AI proof of concept). Not real footage.", str(out)])
    import numpy as np
    from singmotion import face as F
    emb = F.analyse_selfie(SELFIE).embedding
    rep = A.assess(out, job, np.asarray(emb), DURATION)
    res = {"option": "Reference calm v2 (first 10 s of the approved 12 s video)", "output": out.name, "status": "ok",
           "gates": A.gates(rep, A.selfie_framing(SELFIE)), "summary": A.summary_markdown(rep),
           "record": {"usd_estimated_from_wallclock": 3.49 * 10 / 12, "note": "H200, 720p, guided distill, 12 s run"}}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"{REF_NAME}.json").write_text(json.dumps(res, indent=2, default=A._json))
    print(res["summary"]); print(json.dumps(res["gates"]["failed"]))
    return res


def compare() -> str:
    """Compare view (served by app.py at /compare/): reference first, then every bake-off output."""
    job = _latest_bakeoff_job()
    comp = OUTPUTS / "compare"
    comp.mkdir(parents=True, exist_ok=True)
    from singmotion.media import wav_to_m4a_preview
    audio = wav_to_m4a_preview(job / "final_soundtrack.wav", comp / f"audio_{DURATION}s.m4a")
    shutil.copy2(job / "reference.png", comp / "selfie.png")
    clips = []
    for p in [OUTPUTS / f"{REF_NAME}.mp4"] + sorted(OUTPUTS.glob(f"*_calm_{DURATION}sec.mp4")):
        if p.exists() and not any(c["src"].endswith(p.name) for c in clips):
            note = "approved calm v2 reference" if p.stem == REF_NAME else "AI-generated (bake-off)"
            clips.append({"label": p.stem, "src": f"/media/{p.name}", "note": note})
    (comp / "manifest.json").write_text(json.dumps({"audio": f"/media/compare/{audio.name}",
                                                    "selfie": "/media/compare/selfie.png", "fps": 25, "clips": clips}))
    print(f"Compare view: {len(clips)} clips -> http://127.0.0.1:7860/compare/")
    return "ok"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--run", nargs="+", choices=list(OPTIONS))
    ap.add_argument("--tag", default="")
    ap.add_argument("--opts", help="JSON generator options that override the defaults (tuned rerun)")
    ap.add_argument("--gain-db", type=float, default=0.0, help="conditioning vocal level change (<= 0 dB)")
    ap.add_argument("--reference", action="store_true")
    ap.add_argument("--compare", action="store_true")
    a = ap.parse_args()
    if a.plan:
        print(json.dumps(plan(), indent=2))
    for n in a.run or []:
        run(n, a.tag, json.loads(a.opts) if a.opts else None, a.gain_db)
    if a.reference:
        reference()
    if a.compare:
        compare()
