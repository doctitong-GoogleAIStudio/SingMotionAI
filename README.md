# SingMotion AI — Phase 1 proof of concept

Turns **one selfie and one song** into an AI-generated singing video (6 s and 12 s), then measures the result.
This is a research PoC to decide whether open models can reach HeyGen/Hedra quality before any Android work starts.

> **Status:** the local pipeline, interface, assessment and comparison tools are built and self-tested.
> **No singing video has been generated yet.** That needs (1) developer approval for cloud GPU spend and
> (2) the developer's own selfie and song. See "Cloud GPU" below.

## What runs where

| Step | Where | Cost |
|---|---|---|
| Face detection, landmarks, quality, identity embedding | This PC (CPU) | free |
| Song decode, segment cut, **Demucs vocal separation**, vocal activity, pitch/vibrato/phrasing analysis | This PC (RTX 3050 / CPU) | free |
| **Video generation** (LongCat-Video-Avatar 1.6, InfiniteTalk, Wan2.2-S2V) and LatentSync refinement | Modal cloud GPU (H100 / L40S) | per second, only while running |
| Soundtrack restore, exact-frame H.264/AAC MP4, SyncNet + facial/identity/temporal measurements | This PC | free |

Why cloud: these models need 24–80 GB of VRAM; this PC has 4 GB. See `reports/MODEL_SELECTION_AND_LICENSING.md`.

## Setup (once)

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

Everything is installed inside this folder: `.venv`, `tools\ffmpeg`, `tools\models`, `tools\syncnet_python`,
`tools\torch_hub`. No system-wide changes are made. The script ends with `python -m singmotion.selftest`.

Start the interface:

```powershell
.\START_SINGMOTION_AI.bat
```

It opens http://127.0.0.1:7860, which is reachable from this PC only.

## Cloud GPU (requires developer approval before any spend)

1. Create a Modal account at https://modal.com (the Starter plan includes $30/month of free compute credit).
2. `.\.venv\Scripts\modal token new` stores the token in `%USERPROFILE%\.modal.toml`, never in this repo.
3. Deploy the GPU functions (this builds the container images; nothing runs on a GPU yet):
   `.\.venv\Scripts\modal deploy singmotion\modal_app.py`
4. Download the model weights into a Modal volume. This runs in CPU-only containers:
   ```
   .\.venv\Scripts\python -m singmotion.cloud download --model longcat
   .\.venv\Scripts\python -m singmotion.cloud download --model infinitetalk
   .\.venv\Scripts\python -m singmotion.cloud download --model wan22_s2v
   .\.venv\Scripts\python -m singmotion.cloud download --model latentsync
   ```
5. In `.env`, set `SINGMOTION_CLOUD_ENABLED=1`. `SINGMOTION_MAX_JOB_COST_USD` blocks any single job whose estimate
   is above the cap.

### Model weights downloaded (Hugging Face)

| Model | Repos |
|---|---|
| LongCat-Video-Avatar 1.6 | `meituan-longcat/LongCat-Video` (tokenizer, text encoder, VAE only), `meituan-longcat/LongCat-Video-Avatar-1.6` (BF16 DiT, LoRAs, Whisper-large-v3, separator) |
| InfiniteTalk | `Wan-AI/Wan2.1-I2V-14B-480P`, `TencentGameMate/chinese-wav2vec2-base` (+ `model.safetensors` from `refs/pr/1`), `MeiGen-AI/InfiniteTalk` (`single/` only) |
| Wan2.2-S2V | `Wan-AI/Wan2.2-S2V-14B` |
| LatentSync | `ByteDance/LatentSync-1.6` (`latentsync_unet.pt`, `whisper/tiny.pt`) |
| Local | Demucs `htdemucs_ft` (auto), OpenCV YuNet + SFace, MediaPipe Face Landmarker, SyncNet v2 (`install.ps1`) |

## Using the interface

1. **Generate tab:**
   - Upload a selfie; the face check runs immediately.
   - Upload a song, pick the start time, then click **Preview** to hear the segment.
   - Optionally click **Separate vocals + analyse** (local and free) to hear the isolated vocals and see the pitch, vibrato, pause and phrase analysis.
   - Choose the style, model, quality and GPU, check the cost estimate, then click **Generate**.
   - **Run full model comparison** generates every candidate with identical inputs.
2. Outputs are saved in `outputs\` as `<Model>_6sec.mp4` / `<Model>_12sec.mp4`. Each job folder in `jobs\` keeps the
   stems, analysis, raw model output, manifest, and an `assessment_*.json`.
3. **Compare tab:**
   - Upload your own HeyGen and Hedra clips.
   - Tick the clips you want and click **Build side-by-side view**. The view plays everything against the original audio clock, with play/pause/restart, 0.5×–0.1× speed, frame stepping and full screen.
   - Run the same measurements on the reference clips.
   - Promote the winner to `SingMotionAI_6sec.mp4` / `SingMotionAI_12sec.mp4`.
4. **Reports tab:** the performance and cost report is rebuilt from logged runs only.

## Measured vs judged

`singmotion/assess.py` measures:
- integrity: frames, fps, codecs, duration error
- soundtrack: lag, SNR against the original
- SyncNet offset and confidence on the isolated vocals
- jaw-opening vs vocal-energy lag and correlation, and mouth opening in pauses vs while singing
- blink rate, brow and cheek activity and asymmetry
- head-pose range and speed
- identity similarity to the selfie, and drift over the clip
- background stability and flicker

Realism, vowel shapes, teeth/tongue quality and emotional fit are listed as **requires human evaluation**. They are never scored automatically.

## Honest limitations

- SyncNet was trained on speech. On singing it is an indicator, not ground truth.
- Self-test against synthetic ground truth: vocal-activity boundaries are within 30 ms; vibrato rate is within ±0.1 Hz in 3 of 4
  phrases; vibrato *depth* under-reads by ~30%. Separation quality can only be judged on a real song, because Demucs
  (correctly) does not treat a synthetic tone as a voice.
- Native frame rates are 25 fps (LongCat, InfiniteTalk) and 16 fps (Wan2.2-S2V). Outputs are kept at native fps:
  6 s = 150 frames and 12 s = 300 frames at 25 fps. No interpolation or upscaling is applied. If 30 fps is required, it will be added as a separate, clearly labelled file.
- The performance style is passed to the models as a text prompt. How much each model follows it must be judged on
  the actual videos.
- Cloud code paths (`singmotion/modal_app.py`) follow each project's official README. They have not run yet, so the
  first run may need small fixes.

## Privacy

- Your files stay in `inputs\`, `jobs\` and `outputs\` on this PC.
- Modal receives only the prepared selfie PNG and the isolated vocal WAV of the selected segment, and only on a job you start.
- No media is used for training.
- Every MP4 carries an "AI-generated" metadata comment.
- Use only photos and audio you own or have permission to use.
