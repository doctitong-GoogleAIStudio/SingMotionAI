"""Build reports/PERFORMANCE_AND_COST.md and reports/COMPARISON.md from logged runs.

Only logged runs and saved assessments are used; nothing is filled in by hand.
Usage: python -m singmotion.report
"""
from __future__ import annotations

import json
from datetime import datetime

from . import cloud
from .config import JOBS, REPORTS


def _runs() -> list[dict]:
    if not cloud.RUNS_LOG.exists():
        return []
    return [json.loads(l) for l in cloud.RUNS_LOG.read_text().splitlines() if l.strip()]


def _assessment(r: dict) -> dict:
    p = JOBS / r["job_dir"] / f"assessment_{r['output'].rsplit('.', 1)[0]}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def build() -> str:
    allrec = _runs()
    # generation rows only; downloads, scene stills and failed calls are summed separately (they still count as spend)
    runs = [r for r in allrec if r.get("output") and r.get("duration_s") and r.get("status") != "failed"]
    other = [r for r in allrec if r not in runs]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    L = [f"# GPU performance and generation cost report\n\n_Generated {now} from `reports/runs.jsonl` "
         f"({len(runs)} logged run(s)). Every row is a measured run; nothing is estimated except where marked._\n"]
    if runs:
        L.append("| Model | Dur | Quality | GPU | Peak VRAM | Native res / fps | Remote gen s | Billed wall s | Est. USD | Output |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in runs:
            L.append(f"| {r['model_key']} | {r['duration_s']:g}s | {r.get('quality')} | {r.get('gpu_reported') or r.get('gpu_requested')} | "
                     f"{(r.get('peak_vram_mb') or 0) / 1024:.1f} GB | {r.get('native_resolution')} @ {r.get('native_fps') or 0:g} | "
                     f"{r.get('seconds_generation_remote')} | {r.get('seconds_total')} | ${cloud.record_usd(r)} | {r['output']} |")
        L.append("\nUSD = billed wall-clock (container start to result) × Modal list price × 1.12 CPU/RAM allowance. "
                 "Check the Modal dashboard for the exact invoice.\n")
        if other:
            L.append(f"Other logged spend (weight downloads, scene stills, failed or cancelled calls): {len(other)} record(s), "
                     f"${sum(cloud.record_usd(r) for r in other):.2f}. Total logged: ${cloud.spent_usd():.2f}.\n")
        L.append("## Synchronisation and quality measurements\n")
        L.append("| Output | SyncNet offset (fr) | SyncNet conf | Jaw-vs-vocal lag ms | jawOpen sing / pause | Identity cos mean / min | Blinks/min | Head yaw range ° | Frames ok |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for r in runs:
            a = _assessment(r)
            if not a:
                continue
            sn, lv, idn = a.get("syncnet_vocals", {}), a.get("lip_vs_vocals", {}), a.get("identity", {})
            fd, hm = a.get("face_dynamics", {}), a.get("head_motion", {})
            L.append(f"| {r['output']} | {sn.get('av_offset_frames_25fps', 'n/a')} | {sn.get('confidence_LSE_C', 'n/a')} | "
                     f"{lv.get('best_lag_ms', 'n/a')} | {lv.get('jawOpen_mean_while_singing')} / {lv.get('jawOpen_mean_in_pauses')} | "
                     f"{idn.get('cosine_mean')} / {idn.get('cosine_min')} | {fd.get('blinks_per_min')} | "
                     f"{hm.get('yaw_range_deg')} | {a['integrity']['frame_count_ok']} |")
    else:
        L.append("**No cloud generations have been run yet**, so there are no measured numbers. "
                 "The table below is a projection only.\n")
    L.append("\n## Projections for longer videos (NOT measured)\n")
    L.append("Projections use measured seconds-per-output-second where a run exists for that model/quality/GPU, "
             "otherwise the planning assumptions in `singmotion/cloud.py`. Treat them as ±2× until tested.\n")
    L.append("| Model | 6 s | 12 s | 30 s | 60 s | Basis |")
    L.append("|---|---|---|---|---|---|")
    for m in cloud.MODEL_CHOICES:
        es = {d: cloud.estimate(m, d, "High (720p)") for d in (6, 12, 30, 60)}
        L.append(f"| {m} | " + " | ".join(f"${es[d]['usd']} / {es[d]['seconds'] / 60:.0f} min" for d in (6, 12, 30, 60))
                 + f" | {es[6]['basis']} |")
    text = "\n".join(L) + "\n"
    (REPORTS / "PERFORMANCE_AND_COST.md").write_text(text, encoding="utf-8")
    return text


if __name__ == "__main__":
    print(build())
