"""Local client for the cloud GPU generators: model registry, cost estimates, spend guard.

CLI:
  python -m singmotion.cloud status
  python -m singmotion.cloud download --model longcat|infinitetalk|wan22_s2v|latentsync   (CPU only)
  python -m singmotion.cloud reconcile [--apply]   (Modal's real bill vs runs.jsonl; --apply logs the gap)
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import (CLOUD_ENABLED, MAX_JOB_COST_USD, MODAL_APP_NAME, PHASE, PHASE_BUDGET_USD, REPORTS,
                     TOTAL_BUDGET_USD)

# Modal GPU prices (USD per GPU-second) from `modal billing rates` on 2026-12-03: H100 $4.29/h, H200 $4.99/h,
# L40S $1.99/h, A100-80GB $2.69/h.
# CPU and RAM are billed on top: Modal's bill for 2026-12-02..03 had CPU + memory = 20.4 % of the GPU cost, so we
# add 21 % (it was 12 %, and the old GPU prices were ~9 % low: the log under-counted Modal by $9.09; see reconcile).
GPU_USD_PER_S = {"H100": 4.29 / 3600, "A100-80GB": 2.69 / 3600, "L40S": 1.99 / 3600,
                 "H200": 4.99 / 3600,   # H200 (141 GB): needed for LongCat with guidance at 720p
                 "H100:2": 2 * 4.29 / 3600}   # two H100s in one container (LongCat context parallel, "calm fast")
CPU_RAM_OVERHEAD = 1.21
RUNS_LOG = REPORTS / "runs.jsonl"

# Developer feedback on the first LongCat run (2026-12-02): no hand movements; mouth, lips and expressions were a
# little exaggerated. LongCat-Avatar 1.6 runs CFG-free in its 8-step distilled mode (negative prompt and audio CFG
# are ignored), so restraint has to come from the positive prompt and from a head-and-shoulders reference framing.
_NO_HANDS = ("Their arms rest down below the frame; hands and fingers never appear and there are no hand gestures. "
             "Head-and-shoulders framing, static camera, realistic skin texture, soft indoor lighting.")
STYLE_PROMPTS = {
    "Minimal movement": (
        "The person sings softly while looking into the camera, calm and focused, head almost still, "
        "small relaxed lip movements, mouth opening only slightly, natural blinking, relaxed face. " + _NO_HANDS),
    "Natural expressive movement": (
        "The person sings the song naturally and gently, like a relaxed amateur singer at home. The lip movements are "
        "natural and understated, the mouth opens moderately and never wide, lips stay relaxed. Subtle facial "
        "expressions, eyebrows move slightly with the melody, natural blinking, small gentle head nods and slight "
        "tilts in rhythm with the music. " + _NO_HANDS),
    "Emotional performance": (
        "The person sings with heartfelt emotion, eyes sometimes closing gently on long notes, eyebrows and forehead "
        "moving with the feeling of the song, the head moving softly with the musical phrasing; expressions stay "
        "natural and believable, not theatrical. " + _NO_HANDS),
}


@dataclass
class ModelSpec:
    key: str
    label: str
    licence: str
    native_fps: int
    gen_seconds: Callable[[float], float]          # audio length the model must be conditioned on
    projected_s: Callable[[float, str], float]     # projected wall-clock seconds on H100 (duration, quality)
    gpu: str = "H100"
    notes: str = ""


def _longcat_segments(d: float) -> int:
    return 1 + max(0, math.ceil((d * 25 - 93) / 80))


MODELS: dict[str, ModelSpec] = {
    "longcat": ModelSpec(
        "longcat", "LongCat-Video-Avatar 1.6 (Meituan)", "MIT (code + weights)", 25,
        gen_seconds=lambda d: (93 + 80 * (_longcat_segments(d) - 1)) / 25 + 0.2,
        projected_s=lambda d, q: 200 + _longcat_segments(d) * (240 if q == "High (720p)" else 90),
        notes="Continuous generation: 93-frame first window + 80-frame continuation windows, 8-step distilled "
              "DMD+OPSD LoRA mix (official 1.6 setting). Whisper-large-v3 audio encoder."),
    "infinitetalk": ModelSpec(
        "infinitetalk", "InfiniteTalk (MeiGen, Wan2.1-I2V-14B)", "Apache-2.0 (weights + Wan2.1 base)", 25,
        gen_seconds=lambda d: d + 1.0,
        projected_s=lambda d, q: 240 + math.ceil((d * 25 - 81) / 72 + 1) * (420 if q == "High (720p)" else 180),
        notes="Streaming mode, 81-frame chunks with 9 motion frames, 40 steps, text CFG 5 / audio CFG 4."),
    "wan22_s2v": ModelSpec(
        "wan22_s2v", "Wan2.2-S2V-14B (Alibaba)", "Apache-2.0", 16,
        gen_seconds=lambda d: d + 0.5,
        projected_s=lambda d, q: 240 + math.ceil(d / 5) * 260,
        notes="Speech-to-video; output area 1024*704 with the selfie's aspect ratio; 80 frames per clip."),
    # "calm fast" preset (SingMotion_Calm_Paid_Service_Prompt.md, step 4): 480p, 2 x H100 context parallel,
    # FlashAttention 3, calm guidance v2. Projection until measured: ~3 min load + 3 segments x 8 steps x ~9 s.
    "longcat_fast": ModelSpec(
        "longcat_fast", "LongCat-Video-Avatar 1.6 · calm fast (own GPU, 2xH100, 480p, FA3, ~$1.15 per 10 s, ~7.5 min)", "MIT (code + weights)", 25,
        gen_seconds=lambda d: (93 + 80 * (_longcat_segments(d) - 1)) / 25 + 0.2,
        projected_s=lambda d, q: 180 + _longcat_segments(d) * 8 * 9,
        gpu="H100:2",
        notes="Default generator (developer, 2026-12-03): the only bake-off option that passed both gates. Calm "
              "guidance text 2.5 / audio 0.55 with the calm negative prompt, 480p on two H100s, context parallel 2, "
              "FlashAttention 3."),
    # "calm budget" trial (2026-12-03): the calm-fast settings on one H100. Projection until measured: ~150 s load
    # + 3 segments x 8 steps x ~17 s (twice the 2-GPU step time) + ~30 s start/transfer.
    "longcat_calm1": ModelSpec(
        "longcat_calm1", "LongCat-Video-Avatar 1.6 · calm budget — DEFAULT (own GPU, 1xH100, 480p, FA3, ~$0.82 per 10 s, ~10 min)",
        "MIT (code + weights)", 25,
        gen_seconds=lambda d: (93 + 80 * (_longcat_segments(d) - 1)) / 25 + 0.2,
        projected_s=lambda d, q: 180 + _longcat_segments(d) * 8 * 17,
        gpu="H100",
        notes="Same model, guidance, prompts and FA3 as calm fast, without context parallel: cheaper, slower."),
}
# calm presets: fixed GPU and 480p, the UI's GPU and quality pickers do not apply
CALM_PRESETS = {"longcat_fast": "gen_longcat_fast", "longcat_calm1": "gen_longcat_calm1"}
# Calm guidance v2, approved by the developer (scripts/selfie_calm.py)
CALM_V2 = {"text_cfg": 2.0, "audio_cfg": 0.55}
# Default calm-fast guidance: text 2.5 was the only bake-off option that passed both gates (2026-12-03; developer
# made it the default). The stronger text guidance pushes harder against the negative prompt (head and brow motion).
CALM_FAST = {"text_cfg": 2.5, "audio_cfg": 0.55}
# Default generator: calm budget (developer, 2026-12-03, after the single-H100 test: same checks within noise as
# calm fast, $0.82 vs $1.15 per 10 s, 9.7 vs 7.7 min). Calm fast stays available as the faster option.
DEFAULT_MODEL = "longcat_calm1"
HYBRIDS = {"longcat+latentsync": ("longcat", "LatentSync-1.6 lip refinement (ByteDance, OpenRAIL++)"),
           "infinitetalk+latentsync": ("infinitetalk", "LatentSync-1.6 lip refinement (ByteDance, OpenRAIL++)")}
MODEL_CHOICES = {**{k: v.label for k, v in MODELS.items()},
                 **{k: f"Hybrid: {MODELS[b].label} + LatentSync 1.6" for k, (b, _) in HYBRIDS.items()}}
QUALITIES = ["High (720p)", "Draft (480p)"]


def _measured(model: str, quality: str, gpu: str) -> list[float]:
    """Measured wall-clock seconds per output second from previous successful runs."""
    if not RUNS_LOG.exists():
        return []
    out = []
    for line in RUNS_LOG.read_text().splitlines():
        r = json.loads(line)
        if (r.get("model_key") == model and r.get("quality") == quality and r.get("gpu_requested") == gpu
                and r.get("status") != "failed" and r.get("seconds_total") and r.get("duration_s")):
            out.append(r["seconds_total"] / r["duration_s"])
    return out


def estimate(model: str, duration: float, quality: str, gpu: str | None = None) -> dict:
    from . import providers
    if providers.is_provider(model):
        return providers.estimate(model, duration)
    base = HYBRIDS.get(model, (model,))[0]
    spec = MODELS[base]
    gpu = spec.gpu if ":" in spec.gpu or base in CALM_PRESETS else (gpu or spec.gpu)   # presets ignore the picker
    if base in CALM_PRESETS:
        quality = "Draft (480p)"   # always 480p
    meas = _measured(model, quality, gpu)
    if meas:
        secs, basis = statistics.median(meas) * duration, f"measured median of {len(meas)} run(s)"
    else:
        secs = spec.projected_s(duration, quality) * (1.0 if gpu in ("H100", "H100:2") else 1.9)
        if model in HYBRIDS:
            secs += 120 + 8 * duration
        basis = "PROJECTION (no measured runs yet)"
    usd = secs * GPU_USD_PER_S[gpu] * CPU_RAM_OVERHEAD
    return {"seconds": round(secs), "usd": round(usd, 2), "gpu": gpu, "basis": basis}


def log_run(record: dict):
    if PHASE and "phase" not in record:
        record = {**record, "phase": PHASE}
    with RUNS_LOG.open("a") as f:
        f.write(json.dumps(record) + "\n")


def _fn(name: str, gpu: str | None = None):
    import modal

    f = modal.Function.from_name(MODAL_APP_NAME, name)
    return f.with_options(gpu=gpu) if gpu else f


def check_spend(model: str, duration: float, quality: str, gpu: str):
    if not CLOUD_ENABLED:
        raise PermissionError("Cloud generation is disabled. The developer must approve GPU spending and set "
                              "SINGMOTION_CLOUD_ENABLED=1 in .env (see README, 'Cloud GPU').")
    est = estimate(model, duration, quality, gpu)
    if est["usd"] > MAX_JOB_COST_USD:
        raise PermissionError(f"Estimated cost ${est['usd']} exceeds SINGMOTION_MAX_JOB_COST_USD="
                              f"${MAX_JOB_COST_USD}. Raise the limit in .env if you approve it.")
    spent = budget_spent_usd()
    # 2x safety margin on the estimate while it is still a projection; 1.1x on a provider list price
    margin = 2.0 if est["basis"].startswith("PROJECTION") else 1.1 if est["gpu"] == "provider" else 1.3
    if spent + est["usd"] * margin > TOTAL_BUDGET_USD:
        raise PermissionError(f"Budget stop: ${spent:.2f} already spent + this job (~${est['usd']}, x{margin} margin) "
                              f"would exceed this month's budget of ${TOTAL_BUDGET_USD} (your Modal usage limit; "
                              "SINGMOTION_TOTAL_BUDGET_USD in .env).")
    if PHASE:
        ps = spent_usd(PHASE)
        if ps + est["usd"] * margin > PHASE_BUDGET_USD:
            raise PermissionError(f"Phase budget stop ({PHASE}): ${ps:.2f} spent + this job (~${est['usd']}, x{margin}) "
                                  f"would exceed ${PHASE_BUDGET_USD}. Ask the developer.")
    return {**est, "spent_so_far_usd": round(spent, 2), "budget_usd": TOTAL_BUDGET_USD,
            "phase": PHASE, "phase_spent_usd": round(spent_usd(PHASE), 2) if PHASE else None}


def record_usd(r: dict) -> float:
    """Cost of one logged record: the provider's billed amount where known, else our estimate."""
    v = r.get("usd_billed")
    return float(v) if v is not None else float(r.get("usd_estimated_from_wallclock", 0) or 0)


def spent_usd(phase: str | None = None) -> float:
    """All logged spend (Modal generations, weight downloads, paid provider calls including failed ones), from
    reports/runs.jsonl. With `phase`, only the records of that phase."""
    if not RUNS_LOG.exists():
        return 0.0
    recs = [json.loads(l) for l in RUNS_LOG.read_text().splitlines() if l.strip()]
    return sum(record_usd(r) for r in recs if phase is None or r.get("phase") == phase)


def month_start_utc():
    """Start of Modal's current billing cycle (the calendar month, UTC)."""
    import datetime as dt
    return dt.datetime.now(dt.timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def modal_billed_usd(since=None) -> float:
    """Modal's own bill from `since` (default: this month) up to now, including the hour still running (Modal
    fills it in as usage happens). Includes runs made from the phone, which the PC's runs.jsonl never sees."""
    import datetime as dt
    import modal
    since = since or month_start_utc()
    now = dt.datetime.now(dt.timezone.utc)
    end = now.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    billing = modal.Workspace.from_context().billing
    # Modal refuses hourly reports longer than 7 days: whole days before today by day, today by the hour.
    split = max(since, today)
    usd = 0.0
    if split > since:
        usd += sum(float(r.cost) for r in billing.report(start=since, end=split, resolution="d"))
    usd += sum(float(r.cost) for r in billing.report(start=split, end=end, resolution="h"))
    return usd


def provider_spent_month_usd() -> float:
    """Paid-provider spend (fal, WaveSpeed, Hedra) logged on this PC in the current month."""
    if not RUNS_LOG.exists():
        return 0.0
    m = month_start_utc().astimezone().strftime("%Y%m%d_%H%M%S")
    recs = [json.loads(l) for l in RUNS_LOG.read_text().splitlines() if l.strip()]
    return sum(record_usd(r) for r in recs if not _is_modal_record(r) and r.get("time", "") >= m)


_BUDGET_CACHE: dict = {}
# Set by the phone API runner: called with the GPU call id right after a calm-preset job is spawned.
ON_SPAWN: Callable[[str], None] | None = None


def budget_spent_usd() -> float:
    """Spend counted against SINGMOTION_TOTAL_BUDGET_USD, which mirrors the Modal usage limit: this month only (it
    renews on the 1st like Modal's), Modal's real bill (PC and phone runs) + paid providers. Falls back to this
    month's runs.jsonl records if the bill cannot be read. Cached for 60 s."""
    if time.time() - _BUDGET_CACHE.get("t", 0) < 60:
        return _BUDGET_CACHE["usd"]
    try:
        usd = modal_billed_usd() + provider_spent_month_usd()
    except Exception:
        m = month_start_utc().astimezone().strftime("%Y%m%d_%H%M%S")
        recs = [json.loads(l) for l in RUNS_LOG.read_text().splitlines() if l.strip()] if RUNS_LOG.exists() else []
        usd = sum(record_usd(r) for r in recs if r.get("time", "") >= m)
    _BUDGET_CACHE.update(t=time.time(), usd=usd)
    return usd


def _wait_call(call, deadline_s: float, poll_s: float = 30.0):
    """Wait for a spawned Modal call, but never forever. On 2026-12-03 a container went silent mid-segment, Modal
    marked the input FAILURE, and a plain call.get() kept waiting for hours. Poll the call status instead; cancel
    and raise on a failed or terminated input or once the deadline passes."""
    from modal.call_graph import InputStatus
    t_end = time.time() + deadline_s
    while True:
        try:
            return call.get(timeout=poll_s)
        except TimeoutError:
            pass
        try:
            status = call.get_call_graph()[0].status
        except Exception:
            status = None
        if status in (InputStatus.FAILURE, InputStatus.TERMINATED, InputStatus.TIMEOUT, InputStatus.INIT_FAILURE):
            try:
                return call.get(timeout=5)   # surfaces the remote exception, if Modal has one
            except TimeoutError:
                call.cancel()
                raise RuntimeError(f"Cloud job {call.object_id} ended with status {status.name} and returned no "
                                   "result (the container stopped). Nothing to download; run it again.")
        if time.time() > t_end:
            call.cancel()
            raise RuntimeError(f"Cloud job {call.object_id} exceeded {deadline_s / 60:.0f} min; cancelled.")


def generate(model: str, ref_png: Path, cond_wav: Path, style: str, duration: float, quality: str,
             gpu: str | None = None, prompt: str | None = None, gen_opts: dict | None = None) -> dict:
    """Run one cloud generation; returns the result dict with raw 'video' bytes.
    `prompt` (optional) replaces the style prompt, e.g. for a re-staged scene."""
    base = HYBRIDS.get(model, (model,))[0]
    spec = MODELS[base]
    gpu = spec.gpu if base in CALM_PRESETS else (gpu or spec.gpu)
    img, wav = ref_png.read_bytes(), cond_wav.read_bytes()
    prompt = prompt or STYLE_PROMPTS[style]
    t0 = time.time()
    if base in CALM_PRESETS:
        from .providers import CALM_NEGATIVE
        opts = {**CALM_FAST, "negative_prompt": CALM_NEGATIVE, **(gen_opts or {})}
        # spawn + get: the job keeps running on Modal even if this client exits; its call id is saved so the
        # result can still be fetched (modal.FunctionCall.from_id(id).get())
        call = _fn(CALM_PRESETS[base]).spawn(img, wav, prompt, _longcat_segments(duration), **opts)
        if ON_SPAWN:   # the phone API records the GPU call so "Cancel video" can stop it
            ON_SPAWN(call.object_id)
        with (REPORTS / "pending_calls.jsonl").open("a") as f:
            f.write(json.dumps({"time": time.strftime("%Y%m%d_%H%M%S"), "function": CALM_PRESETS[base],
                                "call_id": call.object_id, "duration_s": duration}) + "\n")
        res = _wait_call(call, deadline_s=30 * 60)
    elif base == "longcat":
        res = _fn("gen_longcat", gpu).remote(img, wav, prompt, _longcat_segments(duration),
                                             "720p" if quality.startswith("High") else "480p", True, **(gen_opts or {}))
    elif base == "infinitetalk":
        res = _fn("gen_infinitetalk", gpu).remote(img, wav, prompt,
                                                  "infinitetalk-720" if quality.startswith("High") else "infinitetalk-480")
    elif base == "wan22_s2v":
        res = _fn("gen_wan22_s2v", gpu).remote(img, wav, prompt, "1024*704")
    else:
        raise ValueError(model)
    stages = [{k: v for k, v in res.items() if k != "video"}]
    if model in HYBRIDS:
        ref = _fn("refine_latentsync").remote(res["video"], wav)
        stages.append({k: v for k, v in ref.items() if k != "video"})
        res = {**res, "video": ref["video"]}
    res["stages"] = stages
    res["seconds_wall_local"] = round(time.time() - t0, 1)
    if res.get("seconds_total") is not None:   # container start + image load + transfers (cold start part)
        res["seconds_container_start_and_transfer"] = round(res["seconds_wall_local"] - res["seconds_total"], 1)
    return res


def scene_images(ref_png: Path | list[Path], prompt: str | list[str], seeds: list[int], out_dir: Path, gpu: str = "H100",
                 width: int = 928, height: int = 1664, names: list[str] | None = None) -> dict:
    """Re-stage the selfie in new scenes (Qwen-Image-Edit-2511 on the cloud GPU).
    Saves <name>.png per seed (default scene_seed<N>.png); `prompt` may be a list aligned with `seeds`."""
    if not CLOUD_ENABLED:
        raise PermissionError("Cloud generation is disabled (SINGMOTION_CLOUD_ENABLED=0).")
    est_usd = (150 + 75 * len(seeds)) * GPU_USD_PER_S[gpu] * CPU_RAM_OVERHEAD   # projection: load + ~75 s/image
    if budget_spent_usd() + 2 * est_usd > TOTAL_BUDGET_USD:
        raise PermissionError(f"Budget stop: ${budget_spent_usd():.2f} spent this month of ${TOTAL_BUDGET_USD}.")
    t0 = time.time()
    imgs = [p.read_bytes() for p in ref_png] if isinstance(ref_png, list) else ref_png.read_bytes()
    res = _fn("gen_scene_images", gpu).remote(imgs, prompt, seeds, width, height)
    secs = time.time() - t0
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, (s, img) in enumerate(zip(seeds, res.pop("images"))):
        p = out_dir / (f"{names[i]}.png" if names else f"scene_seed{s}.png")
        p.write_bytes(img)
        paths.append(p)
    usd = round(secs * GPU_USD_PER_S[gpu] * CPU_RAM_OVERHEAD, 3)
    log_run({"time": time.strftime("%Y%m%d_%H%M%S"), "model_key": "scene:qwen_edit", "gpu_requested": gpu,
             "seconds_total": round(secs, 1), "usd_estimated_from_wallclock": usd, "prompt": prompt,
             "outputs": [p.name for p in paths], "detail": res})
    return {**res, "paths": paths, "usd_estimated": usd, "seconds_wall_local": round(secs, 1)}


def _is_modal_record(r: dict) -> bool:
    return r.get("gpu_requested") != "provider"   # everything else in runs.jsonl ran on Modal (incl. reconciles)


def reconcile(since: str = "2026-12-01", apply: bool = False) -> dict:
    """Compare Modal's own bill (Workspace billing report, full hours only) with the Modal records in runs.jsonl,
    and with apply=True log the difference as a 'billing:reconcile' record so spent_usd() matches the real bill.
    Our per-run figures are estimates from wall-clock time; idle/retried containers and rate changes are only
    visible on Modal's bill (2026-12-03: a failed call was re-run by Modal unseen, ~$1)."""
    import datetime as dt
    import modal
    start = dt.datetime.fromisoformat(since).replace(tzinfo=dt.timezone.utc)
    end = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    billed = sum(float(r.cost) for r in modal.Workspace.from_context().billing.report(start=start, end=end,
                                                                                      resolution="h"))
    end_local = end.astimezone().strftime("%Y%m%d_%H%M%S")
    since_local = start.astimezone().strftime("%Y%m%d_%H%M%S")
    recs = [json.loads(l) for l in RUNS_LOG.read_text().splitlines() if l.strip()] if RUNS_LOG.exists() else []
    logged = sum(record_usd(r) for r in recs if _is_modal_record(r) and since_local <= r["time"] < end_local)
    out = {"modal_billed_usd": round(billed, 2), "logged_modal_usd": round(logged, 2),
           "difference_usd": round(billed - logged, 2), "window": f"{start.isoformat()} .. {end.isoformat()}"}
    if apply and abs(billed - logged) >= 0.01:
        log_run({"time": (end.astimezone() - dt.timedelta(seconds=1)).strftime("%Y%m%d_%H%M%S"),
                 "model_key": "billing:reconcile", "gpu_requested": "modal-bill",
                 "usd_estimated_from_wallclock": round(billed - logged, 3), **out})
    out["spent_total_usd"] = round(spent_usd(), 2)
    return out


def sync_api_secret() -> dict:
    """Copy the phone API's settings from .env to the Modal secret "singmotion-api": the app key
    (SINGMOTION_API_TOKEN), the total budget, the per-video cap, and the paid-provider spend from runs.jsonl (the
    cloud sees Modal's own bill but not fal/WaveSpeed/Hedra). Run it after changing the budget in .env.
    Prints no key."""
    import os
    import subprocess
    import sys
    import tempfile

    from dotenv import dotenv_values
    from .config import ROOT
    env = dotenv_values(ROOT / ".env")
    if not env.get("SINGMOTION_API_TOKEN"):
        raise SystemExit("SINGMOTION_API_TOKEN is missing from .env")
    provider = round(provider_spent_month_usd(), 2)
    # provider spend counts for its month only: the cloud treats it as 0 once a new month starts
    vals = {"SINGMOTION_API_TOKEN": env["SINGMOTION_API_TOKEN"], "SINGMOTION_TOTAL_BUDGET_USD": TOTAL_BUDGET_USD,
            "SINGMOTION_MAX_JOB_COST_USD": MAX_JOB_COST_USD, "SINGMOTION_PROVIDER_SPENT_USD": provider,
            "SINGMOTION_PROVIDER_SPENT_MONTH": month_start_utc().strftime("%Y-%m")}
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "api.env"
        p.write_text("".join(f"{k}={v}\n" for k, v in vals.items()), encoding="utf-8")
        modal_cli = Path(sys.executable).with_name("modal.exe" if os.name == "nt" else "modal")
        r = subprocess.run([str(modal_cli), "secret", "create", "singmotion-api", "--from-dotenv", str(p), "--force"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit("modal secret create failed: " + r.stderr.replace(env["SINGMOTION_API_TOKEN"], "***")[-400:])
    # The budget values also go to a Modal Dict that the API reads on every request, so they apply at once.
    # (The key stays in the secret only; running containers pick up a new key when they restart.)
    import modal
    cfg = modal.Dict.from_name("singmotion-api-config", create_if_missing=True)
    for k, v in vals.items():
        if k != "SINGMOTION_API_TOKEN":
            cfg[k] = str(v)
    # public settings for customers (not secrets): Google sign-in client id, policy links, contact, capacity
    for k in ("SINGMOTION_GOOGLE_WEB_CLIENT_ID", "SINGMOTION_PRIVACY_URL", "SINGMOTION_TERMS_URL",
              "SINGMOTION_CONTACT_EMAIL", "SINGMOTION_MAX_CONCURRENT_JOBS"):
        if env.get(k):
            cfg[k] = env[k].strip()
        else:
            cfg.pop(k, None)
    return {"secret": "singmotion-api", "budget_usd": TOTAL_BUDGET_USD, "max_job_cost_usd": MAX_JOB_COST_USD,
            "provider_spent_usd": provider}


def set_play_key(json_path: str | None) -> dict:
    """Stores the Google Play service-account key (JSON file from Google Cloud) in the Modal secret "singmotion-play",
    which switches purchases on in the phone API. Without a path: an empty secret (purchases off)."""
    import os
    import subprocess
    import sys
    import tempfile
    js = ""
    if json_path:
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        if data.get("type") != "service_account":
            raise SystemExit("That file is not a Google service-account key (type must be service_account).")
        js = json.dumps(data, separators=(",", ":"))
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "play.json"
        p.write_text(json.dumps({"PLAY_PACKAGE_NAME": "com.aivicventures.singmotion",
                                 "PLAY_SERVICE_ACCOUNT_JSON": js}), encoding="utf-8")
        modal_cli = Path(sys.executable).with_name("modal.exe" if os.name == "nt" else "modal")
        r = subprocess.run([str(modal_cli), "secret", "create", "singmotion-play", "--from-json", str(p), "--force"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit("modal secret create failed: " + r.stderr[-300:])
    return {"secret": "singmotion-play", "purchases": "on" if js else "off",
            "service_account": (json.loads(js).get("client_email") if js else None),
            "note": "the phone API uses it after its containers restart (about 2 minutes without requests)"}


def grant_videos(email: str, n: int) -> dict:
    """Gives a signed-in customer n extra videos (testers, refunds, goodwill). The customer must have signed in once."""
    import modal
    users = modal.Dict.from_name("singmotion-api-users", create_if_missing=True)
    for uid, u in users.items():
        if (u.get("email") or "").lower() == email.lower():
            u["extra_videos"] = max(0, int(u.get("extra_videos") or 0) + n)
            users[uid] = u
            return {"email": email, "extra_videos": u["extra_videos"]}
    raise SystemExit(f"No account with {email}: the customer must sign in to the app once first.")


def list_reports() -> list:
    """Abuse and problem reports sent from the app (newest first)."""
    import modal
    reps = modal.Dict.from_name("singmotion-api-reports", create_if_missing=True)
    return sorted((v for _, v in reps.items()), key=lambda r: r.get("created", 0), reverse=True)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("sync-api", help="copy the budget and app key from .env to the phone API (Modal secret)")
    pk = sub.add_parser("set-play-key", help="store the Google Play service-account JSON (switches purchases on)")
    pk.add_argument("json_path", nargs="?", help="omit to switch purchases off")
    gv = sub.add_parser("grant-videos", help="give a customer extra videos")
    gv.add_argument("email")
    gv.add_argument("n", type=int)
    sub.add_parser("reports", help="show reports sent from the app")
    rc = sub.add_parser("reconcile", help="compare with Modal's bill; --apply logs the difference")
    rc.add_argument("--since", default="2026-12-01")
    rc.add_argument("--apply", action="store_true")
    dl = sub.add_parser("download")
    dl.add_argument("--model", required=True, choices=["longcat", "infinitetalk", "wan22_s2v", "latentsync", "qwen_edit"])
    a = ap.parse_args()
    if a.cmd == "status":
        print(json.dumps({"cloud_enabled": CLOUD_ENABLED, "max_job_cost_usd": MAX_JOB_COST_USD,
                          "estimates": {m: {d: estimate(m, d, "High (720p)") for d in (6, 12, 30, 60)}
                                        for m in MODEL_CHOICES}}, indent=2))
    elif a.cmd == "reconcile":
        print(json.dumps(reconcile(a.since, a.apply), indent=2))
    elif a.cmd == "sync-api":
        print(json.dumps(sync_api_secret(), indent=2))
    elif a.cmd == "set-play-key":
        print(json.dumps(set_play_key(a.json_path), indent=2))
    elif a.cmd == "grant-videos":
        print(json.dumps(grant_videos(a.email, a.n), indent=2))
    elif a.cmd == "reports":
        import datetime as dt
        for r in list_reports():
            when = dt.datetime.fromtimestamp(r["created"]).strftime("%Y-%m-%d %H:%M")
            print(f"{when}  {r['reason']}  from {r.get('email') or r['uid']}  video {r.get('job_id') or '-'}\n"
                  f"    {r.get('details', '')}")
    elif a.cmd == "download":
        if not CLOUD_ENABLED:
            raise SystemExit("Cloud is disabled (SINGMOTION_CLOUD_ENABLED=0).")
        if budget_spent_usd() + 1.0 > TOTAL_BUDGET_USD:
            raise SystemExit(f"Budget stop: ${budget_spent_usd():.2f} spent this month of ${TOTAL_BUDGET_USD}.")
        t0 = time.time()
        res = _fn("download_weights").remote(a.model)
        secs = time.time() - t0
        # CPU container: 4 cores + 8 GiB at Modal list prices (~$0.0000131/core-s, ~$0.00000222/GiB-s)
        usd = secs * (4 * 0.0000131 + 8 * 0.00000222)
        log_run({"time": time.strftime("%Y%m%d_%H%M%S"), "model_key": f"download:{a.model}", "seconds_total": round(secs, 1),
                 "usd_estimated_from_wallclock": round(usd, 3), "detail": res})
        print(json.dumps({**res, "usd_estimated": round(usd, 3), "spent_total_usd": round(spent_usd(), 2)}, indent=2))


if __name__ == "__main__":
    main()
