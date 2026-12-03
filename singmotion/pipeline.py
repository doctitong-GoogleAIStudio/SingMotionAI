"""End-to-end job: selfie + song + start time -> generated, synchronised, assessed MP4.

Steps (numbers follow the Phase-1 brief, section 11):
  1-4  inputs + parameters               5  segment cut with separation context
  6    vocal separation (local GPU/CPU)  7-9 vocal activity, features, phrasing
  10   cloud generation (full face + head animation)    11 optional LatentSync refinement
  12-14 identity / temporal / AV-sync assessment        15 measured-offset correction (opt-in, logged)
  16-18 original soundtrack restored, H.264/AAC MP4, saved to outputs/
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile as sf

from . import assess as A
from . import cloud
from . import face as F
from . import providers as P
from .audio_analysis import process_segment
from .config import DEVELOPER, DEVELOPER_MAX_DURATION_S, JOBS, MAX_DURATION_S, OUTPUTS
from .media import SR, decode_audio, finalize_video, video_info

OUTPUT_NAMES = {"longcat": "LongCat-Avatar-1.6", "infinitetalk": "InfiniteTalk", "wan22_s2v": "Wan2.2-S2V",
                "longcat+latentsync": "Hybrid-LongCat+LatentSync", "infinitetalk+latentsync": "Hybrid-InfiniteTalk+LatentSync",
                "longcat_fast": "LongCat-CalmFast",
                "wavespeed_longcat16": "WaveSpeed-LongCat16", "wavespeed_longcat15": "WaveSpeed-LongCat15",
                "hedra_character3": "Hedra-Character3", "fal_h3": "fal-H3Max", "fal_flashtalk": "fal-FlashTalk",
                "fal_longcat": "fal-LongCat"}


def max_duration(developer: bool = False) -> int:
    return DEVELOPER_MAX_DURATION_S if (developer or DEVELOPER) else MAX_DURATION_S


def gen_seconds(model: str, duration: float) -> float:
    """Audio length the generator is conditioned on. Paid providers get exactly the clip (they bill per second)."""
    if P.is_provider(model):
        return duration
    base = cloud.HYBRIDS.get(model, (model,))[0]
    return cloud.MODELS[base].gen_seconds(duration)
_SONG_CACHE: dict[str, np.ndarray] = {}


def load_song(path: str | Path) -> np.ndarray:
    key = f"{path}:{Path(path).stat().st_mtime}"
    if key not in _SONG_CACHE:
        _SONG_CACHE.clear()
        _SONG_CACHE[key] = decode_audio(path)
    return _SONG_CACHE[key]


def prepare(selfie: Path, song: Path, start_s: float, duration: float, model: str, job_dir: Path, log,
            cond_gain_db: float = 0.0) -> dict:
    """Local steps 1-9 (no cloud, no cost)."""
    job_dir.mkdir(parents=True, exist_ok=True)
    log("Analysing selfie (face detection, landmarks, quality, identity)...")
    rep = F.analyse_selfie(selfie)
    if not rep.ok:
        raise ValueError(" ".join(rep.messages))
    F.prepare_reference(selfie, job_dir / "reference.png")
    np.save(job_dir / "identity_embedding.npy", rep.embedding)
    (job_dir / "selfie_report.json").write_text(json.dumps({"messages": rep.messages, "metrics": rep.metrics}, indent=2))

    song_audio = load_song(song)
    song_len = len(song_audio) / SR
    if start_s < 0 or start_s + duration > song_len + 1e-6:
        raise ValueError(f"Start {start_s:.2f}s + {duration}s exceeds song length {song_len:.2f}s")
    gen_len = gen_seconds(model, duration)
    seg = process_segment(song_audio, start_s, duration, gen_len, job_dir, progress=log)
    if abs(seg.analysis["separation_alignment_lag_ms"]) > 0.5:
        log(f"WARNING: separated vocals are offset by {seg.analysis['separation_alignment_lag_ms']} ms")
    # conditioning audio for the model = gated vocals over the full generation length (PCM16 for compatibility)
    # cond_gain_db < 0 feeds the model a quieter (not otherwise altered) vocal: LongCat 1.6 does no loudness
    # normalisation, so the level reaches its Whisper encoder; used to try for smaller mouth movements.
    gain = 10 ** (min(cond_gain_db, 0.0) / 20)
    sf.write(job_dir / "conditioning_vocals.wav", seg.vocals_gated * gain, SR, subtype="PCM_16")
    sf.write(job_dir / "vocals_trimmed.wav", seg.vocals[: int(round(duration * SR))], SR, subtype="PCM_16")
    return {"selfie": rep, "segment": seg, "gen_len": gen_len}


def run_one(selfie: Path, song: Path, start_s: float, duration: float, style: str, model: str, quality: str,
            gpu: str | None = None, auto_correct_sync: bool = True, run_syncnet: bool = True, log=print,
            prompt: str | None = None, output_name: str | None = None, identity_ref: Path | None = None,
            cond_gain_db: float = 0.0, gen_opts: dict | None = None, developer: bool = False) -> dict:
    """gen_opts: extra generator options (LongCat text_cfg / audio_cfg / negative_prompt; provider resolution / seed /
    prompt). developer=True allows the developer-only 12 s length (the app and API maximum is 10 s).
    prompt: replaces the style prompt; output_name: file stem in outputs/ (default <Model>_<d>sec);
    identity_ref: image whose face is the identity reference for assessment (default: the animated still)."""
    if duration > max_duration(developer) + 1e-6:
        raise ValueError(f"Clip length {duration} s is above the {max_duration(developer)} s maximum.")
    t_start = time.time()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_dir = JOBS / f"{stamp}_{model.replace('+', '-')}_{int(duration)}s"
    prep = prepare(selfie, song, start_s, duration, model, job_dir, log, cond_gain_db=cond_gain_db)
    if identity_ref:  # measure identity against the real photo, not a re-staged still
        np.save(job_dir / "identity_embedding.npy", F.analyse_selfie(identity_ref).embedding)
    t_prep = time.time() - t_start

    paid = P.is_provider(model)
    if model == "longcat_fast" and prompt is None and style == "Minimal movement":
        prompt = P.CALM_PROMPT   # default calm generator: reusable calm template (+ calm negative prompt in cloud.py)
    if paid:
        gpu = "provider"
        est = cloud.check_spend(model, duration, quality, gpu)
        log(f"Submitting to {P.PROVIDERS[model].label}; list price ${est['usd']} ({est['basis']})...")
    else:
        base = cloud.HYBRIDS.get(model, (model,))[0]
        gpu = gpu or cloud.MODELS[base].gpu
        est = cloud.check_spend(model, duration, quality, gpu)
        log(f"Submitting to cloud GPU ({gpu}); estimate {est['seconds']}s / ${est['usd']} ({est['basis']})...")
    t_cloud = time.time()
    try:
        if paid:
            res = P.generate(model, job_dir / "reference.png", job_dir / "conditioning_vocals.wav", duration,
                             "calm" if prompt is None and style == "Minimal movement" else style, log=log,
                             **({"prompt": prompt} if prompt else {}), **(gen_opts or {}))
        else:
            res = cloud.generate(model, job_dir / "reference.png", job_dir / "conditioning_vocals.wav",
                                 style, duration, quality, gpu, prompt=prompt, gen_opts=gen_opts)
    except P.ProviderUnavailable:
        raise
    except Exception as e:
        # failed runs can still cost money: log them so the budget guard counts them
        secs = time.time() - t_cloud
        rec = {"time": stamp, "model_key": model, "quality": quality, "duration_s": duration,
               "gpu_requested": gpu, "status": "failed", "error": str(e)[-500:], "seconds_total": round(secs, 1),
               "job_dir": job_dir.name, "gen_opts": gen_opts}
        if paid:
            billed = getattr(e, "may_have_billed", True)
            rec.update({"usd_estimated_from_wallclock": est["usd"] if billed else 0.0, "may_have_billed": billed,
                        "provider_partial": getattr(e, "partial", None)})
        else:
            rec["usd_estimated_from_wallclock"] = round(secs * cloud.GPU_USD_PER_S[gpu] * cloud.CPU_RAM_OVERHEAD, 3)
        cloud.log_run(rec)
        raise
    t_gen_done = time.time()
    raw = job_dir / "raw_model_output.mp4"
    raw.write_bytes(res.pop("video"))
    raw_info = video_info(raw)
    log(f"Model output: {raw_info['width']}x{raw_info['height']} @ {raw_info['fps']:g} fps, "
        f"{raw_info['decoded_frames']} frames. Restoring original soundtrack...")

    name = OUTPUT_NAMES[model]
    out = OUTPUTS / f"{output_name or f'{name}_{int(duration)}sec'}.mp4"
    t_mux, fin = time.time(), {}
    finalize_video(raw, job_dir / "final_soundtrack.wav", out, duration, fps=raw_info["fps"], pad_end=True, info=fin)
    if fin.get("padded_end_frames"):
        log(f"Video was {fin['padded_end_frames']} frame(s) short of {duration} s: last frame repeated.")
    secs_mux = time.time() - t_mux
    # end-to-end app time = what the phone app would wait for: local prep + generation + download + mux.
    # Assessment (SyncNet etc.) below is developer-only and reported separately.
    secs_app = round(t_prep + (t_gen_done - t_cloud) + secs_mux, 1)
    log(f"Finished MP4 after {secs_app} s of app time (prep {t_prep:.0f} s, generation {t_gen_done - t_cloud:.0f} s, "
        f"mux {secs_mux:.1f} s). Assessment follows (developer-only).")
    t_assess = time.time()
    emb = np.load(job_dir / "identity_embedding.npy")
    log("Assessing output (integrity, soundtrack, SyncNet, lips vs vocals, identity, motion, temporal)...")
    report = A.assess(out, job_dir, emb, duration, run_syncnet=run_syncnet)

    correction = None
    lv, sn = report.get("lip_vs_vocals", {}), report.get("syncnet_vocals", {})
    lag = lv.get("best_lag_frames", 0)
    gain = (lv.get("corr_at_best_lag") or 0) - (lv.get("corr_at_zero_lag") or 0)
    if auto_correct_sync and lag and abs(lag) <= 4 and gain >= 0.05 and abs(sn.get("av_offset_frames_25fps", 0)) >= 1:
        # mouth trails sound by `lag` frames -> drop `lag` leading frames (video earlier); audio never moves.
        # When SyncNet agrees on the direction, use its offset: on the calm-fast run the jaw lag said 4 frames,
        # SyncNet said 2, and shifting 4 overshot to SyncNet +2 while shifting 2 gave 0 (2026-12-03).
        so = sn.get("av_offset_frames_25fps", 0)
        if so and (so > 0) == (lag > 0) and abs(so) <= 4:
            lag = so
        unc = out.with_name(out.stem + "_uncorrected.mp4")
        shutil.move(out, unc)
        a_json = job_dir / f"assessment_{out.stem}.json"   # keep the before-correction assessment under its own name
        if a_json.exists():
            a_json.replace(job_dir / f"assessment_{unc.stem}.json")
        finalize_video(raw, job_dir / "final_soundtrack.wav", out, duration, fps=raw_info["fps"], shift_frames=-lag,
                       pad_end=True)
        report_unc = report
        report = A.assess(out, job_dir, emb, duration, run_syncnet=run_syncnet)
        correction = {"applied_shift_frames": -lag, "reason": f"jaw/vocal lag {lag} frames (+{gain:.2f} corr), "
                      f"SyncNet offset {sn.get('av_offset_frames_25fps')}", "uncorrected_file": unc.name,
                      "before": A.summary_markdown(report_unc), "after": A.summary_markdown(report)}
        log(f"Applied measured sync correction of {-lag} frames (uncorrected copy kept).")

    total = time.time() - t_start
    usd = (res.get("usd_billed_reported") if isinstance(res.get("usd_billed_reported"), (int, float)) else None)
    timing = {"seconds_local_prep": round(t_prep, 1), "seconds_upload": res.get("seconds_upload"),
              "seconds_queue": res.get("seconds_queue"), "seconds_generation_reported": res.get("seconds_generation"),
              "seconds_provider_total": res.get("seconds_provider_total"), "seconds_download": res.get("seconds_download"),
              "seconds_generate_call": round(t_gen_done - t_cloud, 1), "seconds_mux": round(secs_mux, 1),
              "seconds_app_end_to_end": secs_app, "seconds_assessment_dev_only": round(time.time() - t_assess, 1)}
    rec = {
        "time": stamp, "model_key": model, "model": res.get("model"), "quality": quality, "style": style,
        "duration_s": duration, "start_s": start_s, "gpu_requested": gpu, "gpu_reported": res.get("gpu"),
        "peak_vram_mb": res.get("peak_vram_mb"), "seconds_total": res.get("seconds_wall_local"),
        "seconds_generation_remote": res.get("seconds_generation"), "seconds_local_prep": round(t_prep, 1),
        "seconds_end_to_end": round(total, 1),
        "usd_estimated_from_wallclock": (res["usd"] if paid else
                                         round(res.get("seconds_wall_local", 0) * cloud.GPU_USD_PER_S[gpu]
                                               * cloud.CPU_RAM_OVERHEAD, 3)),
        "usd_billed": usd, "usd_basis": res.get("usd_basis"), "timing": timing,
        "provider": ({k: res.get(k) for k in ("provider", "endpoint", "resolution", "request_id", "prediction_id",
                                               "job_id", "request_args", "cleanup", "raw_response", "billed")}
                     if paid else None),
        "native_resolution": f"{raw_info['width']}x{raw_info['height']}", "native_fps": raw_info["fps"],
        "raw_frames": raw_info["decoded_frames"], "output": out.name, "job_dir": job_dir.name,
        "stages": res.get("stages"), "sync_correction": correction, "padded_end_frames": fin.get("padded_end_frames"), "prompt": prompt or cloud.STYLE_PROMPTS[style], "cond_gain_db": cond_gain_db, "gen_opts": gen_opts,
    }
    cloud.log_run(rec)
    (job_dir / "manifest.json").write_text(json.dumps(rec, indent=2, default=str))
    return {"output": out, "report": report, "record": rec, "job_dir": job_dir,
            "summary": A.summary_markdown(report), "correction": correction}
