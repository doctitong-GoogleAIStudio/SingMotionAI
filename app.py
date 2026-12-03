"""SingMotion AI - local testing interface (Gradio + FastAPI), bound to 127.0.0.1 only.

Run: START_SINGMOTION_AI.bat   (or  .venv\\Scripts\\python app.py)
"""
from __future__ import annotations

import json
import queue
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

import gradio as gr
import numpy as np
import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from singmotion import assess as A
from singmotion import cloud, providers, report
from singmotion import face as F
from singmotion.audio_analysis import process_segment, song_overview_png
from singmotion.config import (CLOUD_ENABLED, DEVELOPER, INPUTS, JOBS, MAX_JOB_COST_USD, OUTPUTS, ROOT,
                               SUPPORTED_AUDIO)
from singmotion.media import SR, cut, wav_to_m4a_preview, write_wav
from singmotion.pipeline import load_song, run_one

WEB = ROOT / "singmotion" / "web"
COMPARE = OUTPUTS / "compare"
REFS = OUTPUTS / "reference"
for d in (COMPARE, REFS):
    d.mkdir(parents=True, exist_ok=True)
STYLES = list(cloud.STYLE_PROMPTS)
# 10 s is the default and the maximum; 12 s only in developer mode (SINGMOTION_DEVELOPER=1)
DUR_CHOICES = ["10 seconds", "6 seconds"] + (["12 seconds", "Both (6 + 12)"] if DEVELOPER else [])
ALL_MODELS = {**cloud.MODEL_CHOICES, **{k: v for k, v in providers.PROVIDER_CHOICES.items()
                                        if providers.PROVIDERS[k].status != "unavailable"}}


def _durs(choice: str) -> list[int]:
    return [6, 12] if choice.startswith("Both") else [int(choice.split()[0])]


def _matrix_models() -> list[str]:
    """Full comparison: our own GPU models plus every live paid provider (deprecated/unavailable ones excluded)."""
    return list(cloud.MODELS) + [k for k, v in providers.PROVIDERS.items() if v.status == "ok"]


def _keep(src: str | None, sub: str) -> Path | None:
    """Copy an upload into the private inputs/ folder (stays on this PC)."""
    if not src:
        return None
    src = Path(src)
    dst = INPUTS / sub / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists() or dst.stat().st_size != src.stat().st_size:
        shutil.copy2(src, dst)
    return dst


# ------------------------------------------------------------------ callbacks
def on_selfie(path):
    if not path:
        return None, ""
    p = _keep(path, "selfies")
    rep = F.analyse_selfie(p)
    m = rep.metrics
    md = ("### " + ("✅ Face found" if rep.ok else "❌ Not usable") + "\n" + "\n".join(f"- {x}" for x in rep.messages)
          + f"\n\n`{m['width']}x{m['height']}` · face {m.get('face_height_px', '?')} px tall · sharpness "
          f"{m.get('face_sharpness_laplacian_var', '?')} · brightness {m.get('face_mean_brightness', '?')}"
          + (f" · head pose {m['head_pose_deg']}" if "head_pose_deg" in m else ""))
    return rep.annotated, md


def on_song(path):
    if not path:
        return "", None, gr.update(), gr.update()
    p = _keep(path, "songs")
    if p.suffix.lower() not in SUPPORTED_AUDIO:
        return f"Unsupported format {p.suffix}", None, gr.update(), gr.update()
    song = load_song(p)
    length = len(song) / SR
    png = song_overview_png(song, COMPARE / "song_overview.png", 0, 6)
    return (f"**{p.name}** · {length:.2f} s · decoded at 44.1 kHz stereo", str(png),
            gr.update(maximum=max(0.0, round(length - 6, 2)), value=0), gr.update(value=0))


def preview(song_path, start, dur_choice):
    if not song_path:
        raise gr.Error("Upload a song first")
    song = load_song(_keep(song_path, "songs"))
    d = max(_durs(dur_choice))
    seg = cut(song, float(start), d)
    wav = write_wav(COMPARE / "preview.wav", seg)
    m4a = wav_to_m4a_preview(wav, COMPARE / f"preview_{int(time.time())}.m4a")
    png = song_overview_png(song, COMPARE / "song_overview.png", float(start), d)
    return str(m4a), str(png)


def analyse(song_path, start, dur_choice):
    if not song_path:
        raise gr.Error("Upload a song first")
    song = load_song(_keep(song_path, "songs"))
    d = max(_durs(dur_choice))
    wd = JOBS / f"preview_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    t0 = time.time()
    seg = process_segment(song, float(start), d, d, wd)
    a = seg.analysis
    md = (f"Separated in **{time.time() - t0:.1f} s** locally. Separation alignment lag: "
          f"**{a['separation_alignment_lag_ms']} ms** (0 = sample-aligned).\n\n"
          f"- Vocal activity: {a['vocal_activity_fraction'] * 100:.0f}% of the segment, {len(a['phrases'])} phrase(s), "
          f"{len(a['pauses'])} pause(s) ≥0.25 s\n- Pitch: {a['pitch_hz']}\n- Sustained notes: {len(a['sustained_notes'])}, "
          f"vibrato regions: {len(a['vibrato_regions'])}, fast-lyric phrases: {len(a['fast_lyric_phrases'])}\n"
          f"- Tempo ≈ {a['tempo_bpm']} BPM")
    if a["vocal_activity_fraction"] < 0.15:
        md += "\n\n⚠️ Very little singing in this window — pick a start time where the vocals are present."
    return (str(wav_to_m4a_preview(wd / "vocals.wav", wd / "vocals.m4a")),
            str(wav_to_m4a_preview(wd / "accompaniment.wav", wd / "accompaniment.m4a")),
            str(wav_to_m4a_preview(wd / "vocals_gated_conditioning.wav", wd / "gated.m4a")),
            str(wd / "audio_analysis.png"), md)


def cost_md(model, dur_choice, quality, gpu):
    lines = [f"**Cloud generation: {'ENABLED' if CLOUD_ENABLED else 'DISABLED — awaiting developer approval of GPU spend'}** "
             f"· per-job cap ${MAX_JOB_COST_USD}"]
    for d in _durs(dur_choice):
        e = cloud.estimate(model, d, quality, gpu)
        if e["gpu"] == "provider":
            spec = providers.PROVIDERS[model]
            have = "key set" if providers.os.environ.get(spec.key_env) else f"**{spec.key_env} missing in .env**"
            lines.append(f"- {d} s on {spec.company}: **${e['usd']}** per clip _({e['basis']}; {have})_")
        else:
            lines.append(f"- {d} s on {e['gpu']}: ≈ {e['seconds'] / 60:.1f} min, ≈ **${e['usd']}** _({e['basis']})_")
    lines.append("\n**Price per 10 s clip** (full comparison): " + " · ".join(
        f"{ALL_MODELS[m].split(' — ')[0]} ${cloud.estimate(m, 10, quality, None)['usd']}" for m in _matrix_models()))
    return "\n".join(lines)


def _stream(fn, *args):
    """Run fn in a thread, streaming its log lines to the UI."""
    q: queue.Queue = queue.Queue()
    box: dict = {}

    def target():
        try:
            box["result"] = fn(*args, log=lambda s: q.put(f"[{time.strftime('%H:%M:%S')}] {s}"))
        except Exception as e:  # surface the real error
            box["error"] = e
    t = threading.Thread(target=target, daemon=True)
    t.start()
    lines: list[str] = []
    while t.is_alive() or not q.empty():
        try:
            lines.append(q.get(timeout=1))
        except queue.Empty:
            pass
        yield "\n".join(lines[-200:]), box
    yield "\n".join(lines[-200:]), box


def generate(selfie, song, start, dur_choice, style, model, quality, gpu, autocorrect, matrix=False):
    if not selfie or not song:
        raise gr.Error("Upload a selfie and a song first")
    sp, gp = _keep(selfie, "selfies"), _keep(song, "songs")
    models = _matrix_models() if matrix else [model]
    outs: dict[int, str | None] = {}
    summaries, reports, t0 = [], {}, time.time()

    def work(log):
        for m in models:
            for d in _durs(dur_choice):
                log(f"=== {ALL_MODELS[m]} · {d} s · {quality} · {style} ===")
                r = run_one(sp, gp, float(start), d, style, m, quality, None if providers.is_provider(m) or m in cloud.CALM_PRESETS
                            else gpu, bool(autocorrect), log=log, developer=DEVELOPER)
                outs[d] = str(r["output"])
                summaries.append(r["summary"] + (f"\n- Sync correction: {r['correction']['reason']}" if r["correction"] else ""))
                reports[r["output"].name] = r["report"]
                log(f"Saved {r['output'].name} ({r['record']['seconds_end_to_end']} s end-to-end)")
        report.build()

    for log_text, box in _stream(work):
        err = box.get("error")
        md = f"⏱ {time.time() - t0:.0f} s elapsed\n\n" + "\n\n".join(summaries)
        if err:
            md += f"\n\n❌ **{type(err).__name__}:** {err}"
        main = outs.get(10) or outs.get(12)
        yield log_text, outs.get(6), main, main or outs.get(6), md, json.dumps(reports, indent=1, default=A._json)


def generate_matrix(*args):
    yield from generate(*args, matrix=True)


def list_outputs():
    vids = sorted(p.name for p in OUTPUTS.glob("*.mp4"))
    refs = sorted(f"reference/{p.name}" for p in REFS.glob("*.mp4"))
    return gr.update(choices=vids + refs, value=vids + refs)


def save_refs(heygen, hedra):
    saved = []
    for f, name in ((heygen, "HeyGen"), (hedra, "Hedra")):
        if f:
            dst = REFS / f"{name}_{Path(f).stem}.mp4"
            shutil.copy2(f, dst)
            saved.append(dst.name)
    return f"Saved: {', '.join(saved) or 'nothing'}", list_outputs()


def _latest_job(duration: int) -> Path | None:
    jobs = sorted((p for p in JOBS.glob(f"*_{duration}s") if (p / "final_soundtrack.wav").exists()), reverse=True)
    return jobs[0] if jobs else None


def build_compare(selected, duration):
    duration = int(duration)
    job = _latest_job(duration)
    if not job:
        raise gr.Error(f"No {duration}-second job yet: generate one first so the original audio segment exists.")
    audio = wav_to_m4a_preview(job / "final_soundtrack.wav", COMPARE / f"audio_{duration}s.m4a")
    shutil.copy2(job / "reference.png", COMPARE / "selfie.png")
    fps = json.loads((job / "manifest.json").read_text()).get("native_fps", 25) if (job / "manifest.json").exists() else 25
    clips = []
    for s in selected or []:
        note = "authorised reference" if s.startswith("reference/") else "SingMotion AI (AI-generated)"
        clips.append({"label": Path(s).stem, "src": f"/media/{s}", "note": note})
    (COMPARE / "manifest.json").write_text(json.dumps(
        {"audio": f"/media/compare/{audio.name}", "selfie": "/media/compare/selfie.png", "fps": fps, "clips": clips}))
    return "[▶ Open the side-by-side comparison in a new tab](/compare/)  — Space = play/pause, ←/→ = frame step"


def assess_refs(duration):
    duration = int(duration)
    job = _latest_job(duration)
    if not job:
        raise gr.Error("Generate a SingMotion clip of this duration first.")
    emb = np.load(job / "identity_embedding.npy")
    out = []
    for p in sorted(REFS.glob("*.mp4")):
        r = A.assess(p, job, emb, duration)
        out.append(A.summary_markdown(r))
    return "\n\n".join(out) or "No reference videos uploaded."


def promote(name):
    if not name:
        raise gr.Error("Pick a clip")
    d = next((x for x in ("12", "10") if f"_{x}sec" in name), "6")
    dst = OUTPUTS / f"SingMotionAI_{d}sec.mp4"
    shutil.copy2(OUTPUTS / name, dst)
    return f"Copied {name} → {dst.name}"


# ------------------------------------------------------------------ UI
def build_ui() -> gr.Blocks:
    with gr.Blocks(title="SingMotion AI — Phase 1 PoC") as ui:
        gr.Markdown("## SingMotion AI — Phase 1 proof of concept\nSelfie + song → AI singing video. "
                    "Local steps run on this PC; video generation runs on an approved cloud GPU. "
                    "**All generated videos are AI-created animation.**")
        with gr.Tab("Generate"):
            with gr.Row():
                selfie = gr.Image(type="filepath", label="Selfie (JPG/PNG/WEBP)", height=320)
                selfie_ann = gr.Image(label="Detected face + landmarks", height=320, interactive=False)
                selfie_md = gr.Markdown()
            song = gr.Audio(type="filepath", label="Song (MP3/WAV/M4A/AAC/FLAC)", sources=["upload"])
            song_md = gr.Markdown()
            overview = gr.Image(label="Song timeline (orange = selected window)", height=150, interactive=False)
            with gr.Row():
                start = gr.Slider(0, 600, value=0, step=0.01, label="Start time (s)")
                start_num = gr.Number(value=0, label="Start time (exact, s)", precision=3)
                dur = gr.Radio(DUR_CHOICES, value="10 seconds", label="Duration (10 s maximum)")
            with gr.Row():
                prev_btn = gr.Button("▶ Preview selected audio")
                ana_btn = gr.Button("🎤 Separate vocals + analyse (local, free)")
            prev_audio = gr.Audio(label="Selected segment (original mix)", interactive=False)
            with gr.Accordion("Vocal separation and singing analysis", open=False):
                with gr.Row():
                    a_voc = gr.Audio(label="Isolated vocals", interactive=False)
                    a_acc = gr.Audio(label="Instrumental", interactive=False)
                    a_gate = gr.Audio(label="Conditioning (gated vocals sent to the model)", interactive=False)
                a_png = gr.Image(label="Analysis", interactive=False)
                a_md = gr.Markdown()
            with gr.Row():
                style = gr.Radio(STYLES, value="Minimal movement", label="Performance style (Minimal = calm)")
                model = gr.Dropdown([(v, k) for k, v in ALL_MODELS.items()], value=cloud.DEFAULT_MODEL,
                                    label="AI model (own cloud GPU, or paid provider with price per clip)")
                quality = gr.Dropdown(cloud.QUALITIES, value="Draft (480p)", label="Quality (calm budget and calm fast are always 480p)")
                gpu = gr.Dropdown(list(cloud.GPU_USD_PER_S), value="H100", label="Cloud GPU")
                autoc = gr.Checkbox(True, label="Correct measured AV offset (keeps uncorrected copy)")
            cost = gr.Markdown(cost_md(cloud.DEFAULT_MODEL, "10 seconds", "Draft (480p)", "H100"))
            with gr.Row():
                gen_btn = gr.Button("🎬 Generate video", variant="primary")
                matrix_btn = gr.Button("Run full model comparison (own GPU models + paid providers, same inputs)")
            log = gr.Textbox(label="Progress", lines=8, max_lines=20, autoscroll=True)
            with gr.Row():
                v6 = gr.Video(label="6-second result")
                v12 = gr.Video(label="10-second result" + (" (12 s in developer mode)" if DEVELOPER else ""))
            dl = gr.File(label="Download video")
            summary = gr.Markdown()
            with gr.Accordion("Full assessment JSON", open=False):
                rep_json = gr.Code(language="json")

            selfie.change(on_selfie, selfie, [selfie_ann, selfie_md])
            song.change(on_song, song, [song_md, overview, start, start_num])
            start.release(lambda v: v, start, start_num)
            start_num.submit(lambda v: v, start_num, start)
            prev_btn.click(preview, [song, start_num, dur], [prev_audio, overview])
            ana_btn.click(analyse, [song, start_num, dur], [a_voc, a_acc, a_gate, a_png, a_md])
            for c in (model, dur, quality, gpu):
                c.change(cost_md, [model, dur, quality, gpu], cost)
            ins = [selfie, song, start_num, dur, style, model, quality, gpu, autoc]
            outs = [log, v6, v12, dl, summary, rep_json]
            gen_btn.click(generate, ins, outs)
            matrix_btn.click(generate_matrix, ins, outs)

        with gr.Tab("Compare (HeyGen / Hedra)"):
            gr.Markdown("Upload reference clips **you generated yourself** on HeyGen / Hedra with the same selfie and "
                        "song segment. They stay on this PC.")
            with gr.Row():
                heygen = gr.File(label="HeyGen reference (.mp4)", file_types=[".mp4"])
                hedra = gr.File(label="Hedra reference (.mp4)", file_types=[".mp4"])
            save_btn = gr.Button("Save references")
            save_md = gr.Markdown()
            clips = gr.CheckboxGroup(label="Clips to compare")
            with gr.Row():
                refresh = gr.Button("↻ Refresh clip list")
                cdur = gr.Radio(["10", "6"] + (["12"] if DEVELOPER else []), value="10",
                                label="Segment duration (master audio)")
                cmp_btn = gr.Button("Build side-by-side view", variant="primary")
            cmp_md = gr.Markdown()
            ass_btn = gr.Button("Run the same automated measurements on the reference clips")
            ass_md = gr.Markdown()
            with gr.Row():
                promote_dd = gr.Dropdown(label="Promote the chosen clip to the final deliverable name")
                promote_btn = gr.Button("Save as SingMotionAI_<length>sec.mp4")
            promote_md = gr.Markdown()
            save_btn.click(save_refs, [heygen, hedra], [save_md, clips])
            refresh.click(list_outputs, None, clips)
            refresh.click(lambda: gr.update(choices=sorted(p.name for p in OUTPUTS.glob("*.mp4")
                                                           if not p.name.startswith("SingMotionAI_"))), None, promote_dd)
            cmp_btn.click(build_compare, [clips, cdur], cmp_md)
            ass_btn.click(assess_refs, cdur, ass_md)
            promote_btn.click(promote, promote_dd, promote_md)

        with gr.Tab("Reports"):
            rb = gr.Button("Rebuild performance + cost report from logged runs")
            rmd = gr.Markdown(report.build())
            rb.click(report.build, None, rmd)
            for name in ("MODEL_SELECTION_AND_LICENSING.md", "PRODUCTION_ARCHITECTURE.md"):
                p = ROOT / "reports" / name
                if p.exists():
                    with gr.Accordion(name, open=False):
                        gr.Markdown(p.read_text(encoding="utf-8"))
    return ui


def build_app() -> FastAPI:
    app = FastAPI()
    app.mount("/media", StaticFiles(directory=str(OUTPUTS)), name="media")

    @app.get("/compare")
    def _c():
        return RedirectResponse("/compare/")

    @app.get("/compare/")
    def compare_page():
        return FileResponse(WEB / "compare.html")

    @app.get("/compare/manifest.json")
    def compare_manifest():
        p = COMPARE / "manifest.json"
        return FileResponse(p) if p.exists() else JSONResponse({"clips": [], "audio": ""})

    return gr.mount_gradio_app(app, build_ui(), path="/", allowed_paths=[str(OUTPUTS), str(JOBS), str(INPUTS)])


if __name__ == "__main__":
    print("SingMotion AI running at http://127.0.0.1:7860  (local only)")
    uvicorn.run(build_app(), host="127.0.0.1", port=7860, log_level="warning")
