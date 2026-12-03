# SingMotion AI: calm mode with paid online services (accurate, cheap, fast)

You are working in `E:\Claude AI\SingMotion AI`. Read `README.md`, `outputs/FINAL_SELECTION.md`, `reports/runs.jsonl`,
`singmotion/cloud.py`, `singmotion/pipeline.py`, `singmotion/modal_app.py`, `singmotion/assess.py` and
`scripts/selfie_calm.py` before changing anything.

## Goal

Make a **10-second calm singing video** from one selfie and one song. It must be:

1. **Accurate:** good lip sync and the same face as the selfie.
2. **Cheap:** target **≤ $0.50 per 10-second clip**.
3. **Fast:** target **≤ 3 minutes** from submit to finished MP4.

Do this mainly with **paid online services**, so no GPU of our own is needed. Also speed up our own LongCat
path as a benchmark and fallback.

**How to choose the winner:** accuracy and calm are pass/fail gates (see "Gates"). Among the options that pass
both, pick the **cheapest**. If two cost about the same, pick the **fastest**. Never pick an option that fails a gate
because it is cheaper or faster.

## What we already know (measured, do not re-measure)

- Our model: LongCat-Video-Avatar 1.6 on Modal, 8-step distilled, 720p.
- **Normal mode,** 12 s on an H100: 24 s per step × 8 steps × 4 segments. That is about 15 min of GPU time and
  about $1.15.
- **Calm mode,** 12 s on an H200 (`selfie_calm.py --variant v2`: text guidance 2.0, audio guidance 0.55, negative
  prompt): about 70 s per step, because guidance needs 3 model passes per step. That is about 40 min and about $3.50.
  Guided 720p ran out of memory on the H100.
- 12 s needs 4 segments (333 frames, 13.3 s). **10 s needs only 3** (253 frames).
- The developer approved calm v2 as the look to match. Its measured values were: jawOpen while singing 0.171;
  head range yaw 2.3°, pitch 9.7°, roll 5.9°; mean head speed 12.6°/s; SyncNet offset 1 frame, confidence 7.1;
  identity 0.90.
- Logged spend so far is about $16.9 of the $30 `TOTAL_BUDGET_USD`.

## Hard rules

- **Ask the developer before the first paid run.** Show the planned runs and the total estimated cost. This phase may
  spend at most **$8**. Count every paid call, including failed ones, in `reports/runs.jsonl` so the existing budget
  guard in `cloud.check_spend` includes them.
- API keys go in `.env` only: `FAL_KEY`, `WAVESPEED_API_KEY`, `HEDRA_API_KEY`. Add empty placeholders to
  `.env.example`. Never put a key in code, logs or reports.
- **Privacy:** send each provider only the prepared selfie PNG and the gated isolated vocal WAV
  (`conditioning_vocals.wav`) for the clip. Never send the full song. Upload through each provider's own file
  upload, and delete uploaded files afterwards where the API allows it. Record each provider's data retention,
  training use and commercial-use terms in `reports/MODEL_SELECTION_AND_LICENSING.md`.
- Keep the existing pipeline steps: local face check, Demucs vocals, gating, original soundtrack re-muxed at the end,
  AI-generated metadata, assessment. Do not break the existing LongCat 720p path.
- No Android, backend or billing work in this phase.

## Step 0: check the providers' current docs

Prices and parameters change often. Before you write any client code, open each provider's current API page or
OpenAPI schema and confirm the endpoint ID, inputs, limits and price listed below. If something differs, use the
live docs and write down the difference in the report. If a parameter listed below does not exist, do not invent it.

These are the candidates as checked on 2026-12-03:

| # | Provider / endpoint | Calm controls | Notes | Price |
|---|---|---|---|---|
| 1 | fal `fal-ai/longcat-single-avatar/image-audio-to-video` | `prompt`, `negative_prompt`, `text_guidance_scale` (default 4), `audio_guidance_scale` (default 4; the docs say higher values can exaggerate the mouth), `num_inference_steps` (default 50), `seed` | Takes `resolution` (480p/720p) and `num_segments` (first ≈5.8 s, +≈5 s each, so 2 segments for 10 s). The model version is not stated. | $0.15/s at 480p, $0.30/s at 720p |
| 2 | WaveSpeed `wavespeed-ai/longcat-avatar-1.5` | `prompt` only | Takes `resolution` (480p/720p) and `seed`. Billed for at least 5 s. | $0.04/s at 480p, $0.08/s at 720p |
| 3 | Hedra Character 3 (`hedra-character-3`, api.hedra.com/v3; read the model contract there) | text prompt (can describe demeanor and hold back gestures) | Supports singing; 540p/720p/1080p. Use 9:16 portrait if offered. | $0.025/s at 540p, $0.05/s at 720p |
| 4 | fal `minimax/h3-max/lip-sync/image-to-video` | none documented (expression stays as in the photo) | Audio 5–15 s; `resolution` 480P/768P/1080P/2K; set `enable_transcription=false` for singing. | $0.05/s at 480P |
| 5 | fal `fal-ai/flashtalk` | none | Output is 768x448 landscape at 25 fps, which may crop a portrait selfie. Include it, but flag the shape. | $0.02/s |

## Step 1: provider layer

- Add `singmotion/providers.py` with one interface:
  `generate(provider, selfie_png, vocals_wav, duration_s, style="calm", **opts) -> {video, seconds_*, usd, raw_response}`.
  Make one adapter per provider. Use queue/submit + poll (or a webhook if offered) and never block on a single long
  HTTP request. Retry a transient error once at most, and never resubmit a job that may already be billing.
- Add each provider's price per second to the cost estimate, so `check_spend` works for paid APIs as it does for Modal.
  Where the API returns the real billed amount, log it.
- Log timing in separate parts: upload, queue wait, generation (if the provider reports it), download, and our
  soundtrack mux. Report **end-to-end app time** (submit → finished MP4) separately from our developer-only
  assessment (SyncNet etc.), which the phone app will not run.
- Add the providers to the Generate tab's model list and to "Run full model comparison", with the price per clip shown.

## Step 2: calm mode for each provider

- Use `PROMPT` and `NEGATIVE` from `scripts/selfie_calm.py`, rewritten as a **reusable calm template** that does not
  describe this one woman or room. Keep the specific version for this test.
- **fal LongCat (1):** calm prompt + negative prompt, text guidance 4, audio guidance 2.0 for the first try. If the
  mouth still opens too wide, lower it to 1.5. Leave `enable_prompt_expansion` off. Steps affect only speed (billing is
  per second): try 50 first, then 30 if the quality holds.
- **WaveSpeed (2) and Hedra (3):** calm prompt only. Put the "no head movement, mouth only slightly open" parts first.
- **H3 (4) and FlashTalk (5):** no controls. Test them as they are. If they pass the calm gates on their own, that is fine.
- Same seed for every provider where seeds exist, so reruns are comparable.

## Step 3: 10-second limit

- Default and maximum length = **10 s** in the UI and the API layer. 12 s stays available only for the developer.
- Our LongCat path: `_longcat_segments(10)` must give 3 segments (253 frames), trimmed to exactly 250 frames at 25 fps.
- For providers that bill a minimum (e.g. 5 s), note it in the cost.

## Step 4: speed up our own LongCat path (benchmark and fallback)

Add a **"calm fast"** preset in `modal_app.py` / `cloud.py` and measure it once:

- `--resolution=480p` (the upstream script supports 480p and 720p).
- 10 s = 3 segments.
- **2 GPUs:** Modal `gpu="H100:2"`, `torchrun --nproc_per_node=2 ... --context_parallel_size=2` (as in the LongCat
  README). For more than 2 GPUs, set `LONGCAT_A2A_WORKSPACE=1`.
- **FlashAttention 3** on Hopper GPUs. The image currently installs only FlashAttention 2. Install FA3 and set
  `enable_flashattn3: true` / `enable_flashattn2: false` in the DiT config, as the LongCat README describes.
- Calm guidance as in v2 (text 2.0, audio 0.55, the same negative prompt). Check whether guided 480p with 2-GPU
  context parallel fits on H100s, so the H200 is not needed.
- Optional, only if time and budget allow: CacheDiT (the LongCat README mentions about 1.7x) and guidance on only the
  first few of the 8 steps. Keep each change behind a flag and measure it separately.
- Do **not** use `--use_int8`: the README says it is supported with avatar-v1.5, not 1.6.
- Measure cold start (container start + model load) separately from generation, so we know what a warm container
  would save in production.

## Step 5: bake-off

Use the same inputs for every option:

- Selfie: `inputs/HaAuhLKY_noicon.png`
- Song: `inputs/songs/Making Love Out of Nothing at All.mp4`, starting at 0:00, 10 s
- Style: calm

Run providers 1–5 once each, plus our "calm fast" preset once. Then rerun only the **two best** options once with tuned
settings. Name outputs `outputs/<Provider>_calm_10sec.mp4`, keep the uncorrected copies, and build the side-by-side
Compare view with calm v2 (first 10 s) as the reference.

### Gates (from `assess.py`; adjust only with the developer's approval)

**Accuracy gate.** All must pass:
- Correct frame count and duration (error ≤ 40 ms); no decode errors; soundtrack correlation ≥ 0.99.
- SyncNet offset ≤ 1 frame (report before and after the auto-correction) and confidence ≥ 5.0. SyncNet is an
  indicator on singing, not ground truth.
- Mouth mostly closed in pauses: jawOpen in pauses ≤ 0.03.
- Identity vs the original selfie: mean ≥ 0.85, min ≥ 0.60, no drift beyond ±0.05.
- The face is not cropped or squashed by the output shape.

**Calm gate.** Matches the approved v2 look; all must pass:
- jawOpen while singing ≤ 0.20
- Head range: yaw ≤ 4°, pitch ≤ 10°, roll ≤ 6°
- Mean head speed ≤ 15°/s
- Brow movement std ≤ 0.12

**Targets** (report them, but they are not gates): cost ≤ $0.50 per 10 s; end-to-end app time ≤ 3 min.

Teeth, tongue, vowel shapes, realism and emotional fit still need the developer's eyes. List them as "needs human
judgement" for each video, as `assess.py` already does.

## Step 6: report and recommendation

Write `reports/PAID_VS_SELF_HOSTED.md`. Include:

- **A results table:** provider, resolution, end-to-end app time (and its parts), cost per 10 s, accuracy gate, calm
  gate, each gate metric, output shape, and notes.
- **Recommendation:** the default provider for the phone app (cheapest that passes both gates; fastest on a tie) and
  a fallback provider. Say plainly if no option passes, and which gate failed.
- **Cost per 1,000 clips:** for the top two, for planning.
- Each provider's privacy, data retention and commercial terms, and any song-rights notes.

Also update `reports/PRODUCTION_ARCHITECTURE.md` to show the paid provider as the main generator, with our own GPU
path as the fallback.

## Done when

- [ ] The provider layer works for all 5 providers, and keys are read only from `.env`.
- [ ] The 10 s limit is in place, and LongCat uses 3 segments for 10 s.
- [ ] The "calm fast" LongCat preset is measured once.
- [ ] The bake-off videos, assessments and Compare view exist.
- [ ] `PAID_VS_SELF_HOSTED.md` names the winner and the fallback, with measured time and cost.
- [ ] Total spend for this phase is ≤ $8 and logged in `reports/runs.jsonl`.
- [ ] You stopped and showed the developer the results before making any provider the default.
