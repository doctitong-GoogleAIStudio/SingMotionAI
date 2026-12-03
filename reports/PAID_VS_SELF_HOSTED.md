# Paid online services vs our own GPU: calm 10 s clip

**Status (2026-12-03, 15:45): the bake-off is complete.**
- **Gates:** after the bake-off, the developer relaxed two calm gates slightly: yaw from 4° to 4.5°, and brow std from 0.12 to 0.135. With these, **one option passes both gates: our own LongCat "calm fast" with text guidance 2.5.** No paid provider passes the calm gate.
- **Default:** after seeing the results, the developer made it the default (2026-12-03), with text guidance 2.5, audio guidance 0.55, the reusable calm prompt and negative prompt, the "Minimal movement" style and 10 s.
- **Default update (developer, 2026-12-03 evening): "calm budget" (`longcat_calm1`).** It uses the same settings on **one** H100 instead of two (no context parallel).
  - Tested on "Always on My Mind" from 0:00. Calm fast is shown in brackets.
  - **Cost:** $0.82 ($1.15 at current Modal rates). **App time:** 9 min 45 s (7 min 39 s). **Peak VRAM:** 69.7 GB (64 GB per GPU).
  - **Checks:** the same within noise. Lip-sync score 2.90 (2.97), jaw–voice 0.60 (0.59), mouth 0.19 (0.18), yaw 2.1° (2.2°), roll 5.3° (5.2°), likeness 0.91 (0.91).
  - **Pitch:** 10.17° against calm fast's 9.91°, just over the 10° gate.
  - **Files:** side by side in `outputs/compare_AlwaysOnMyMind_calmfast_vs_calmbudget.mp4`.
  - Calm fast stays available as the faster option.
- **Spend:** $4.85 of the $8 cap for this phase.
- **Singing lip-sync rule (developer, 2026-12-03):** SyncNet confidence now also passes at ≥ 2.5 when the jaw follows the vocals (jaw–vocal correlation ≥ 0.4). The plain ≥ 5.0 rule still applies otherwise, and the offset limit (≤ 1 frame) is unchanged.
  - **Why:** SyncNet is trained on speech, and soft singing scores low even when the lips follow the voice.
  - **Evidence:** "Always on My Mind" from 0:00 scored 3.0 with calm fast. Its own source video (an AI-generated singer) scores 2.7. A LatentSync 1.6 mouth pass ($0.11) gave 2.8, so no gain.
  - **Effect on this bake-off:** none. Every option above scores ≥ 7.2.
  - **Effect on later videos:** `SingMotionAI_AlwaysOnMyMind_calmfast_10sec.mp4` now passes both gates. The LatentSync version passes accuracy but fails calm on pitch (10.1°).
- **No-pause rule (developer, 2026-12-03):** "mouth closed in pauses" now passes as n/a when the clip has no vocal pauses. A missing lip-vs-vocals measurement still fails.
  - **Effect on this bake-off:** none.
  - **Effect on later videos:** `SingMotionAI_NangDahilSaPagibig_calmfast_10sec.mp4` now passes accuracy. It fails calm only on roll (6.54°).

| # in brief | Brief says | Live docs say | What we do |
|---|---|---|---|
| 1 | fal `fal-ai/longcat-single-avatar/image-audio-to-video`, $0.15/s at 480p | **Does not exist on fal.** The model page returns 404, and fal's search lists only `fal-ai/longcat-video` (text/image-to-video, no audio) | Not run. Its parameters were not invented. The adapter raises "unavailable" |
| 2 | WaveSpeed `longcat-avatar-1.5`, billed for at least 5 s | 1.5 is live, and **1.6 is also live** (same inputs and price). Billing is per started second, **minimum 3 s**, maximum 64 s. $0.04/s at 480p, $0.08/s at 720p | Use **1.6** (our own model version). 1.5 stays selectable |
| 3 | Hedra Character-3, $0.025/s at 540p, $0.05/s at 720p, supports singing | API v3 (`api.hedra.com/v3`): file upload, `POST /models/hedra-character-3` with prompt, `aspect_ratio` (9:16 available), `resolution` (540p/720p/1080p), `start_image`, `audio`, optional `duration_ms`. **No public API price**; there is a free `/estimate` call, and each job reports its cost. **Singing support is not stated** in the API docs. **No delete endpoint** | Run once at 720p 9:16. The cost is taken from the estimate and the job's reported cost; the brief's price is used only as the budget placeholder |
| 4 | fal `minimax/h3-max/lip-sync/image-to-video`, $0.05/s at 480P | Matches: `image_url`, `audio_url` (5 s–15 min), `resolution` 480P/768P/1080P/2K, `enable_transcription`, `seed`. $0.05/s at 480P (1.2× over 15 s) | `enable_transcription=false` for singing |
| 5 | fal `fal-ai/flashtalk`, $0.02/s | **Deprecated:** marked "no longer supported". 768x448 landscape | Tried once if fal still accepts the job; not billed if it refuses at submit. Shape flagged |

The brief's spend figure: it says about $16.9 of $30 was logged. The log now shows **$20.41**, because the last
12 s "You Don't Have to Say You Love Me" video ($3.49) came after the brief was written. The $8 phase cap fits in
the $9.59 left.

## What was built (no spend)

- `singmotion/providers.py`: one `generate(provider, selfie_png, vocals_wav, duration_s, style="calm", **opts)`
  interface, with adapters for WaveSpeed (1.6/1.5), Hedra v3, fal H3 Max and fal FlashTalk.
  - fal LongCat is flagged unavailable.
  - Each job is submitted, then polled.
  - At most one retry, and only for uploads, polls and downloads. A submit is never retried.
  - Uploads and outputs are deleted afterwards where the API allows it, even if the job fails.
  - Keys come from `.env` only. URLs and key-like fields are stripped from what is logged.
- **Calm template:**
  - Reusable version: `providers.CALM_PROMPT` / `CALM_NEGATIVE`. It describes no particular person or room, and the "head still, mouth only slightly open" parts come first.
  - Specific version: `scripts/selfie_calm.py` is unchanged.
  - Seed: 20261203 for every provider that takes one.
- **Budget:**
  - Provider list prices feed into `cloud.estimate` / `check_spend`.
  - The billed amount is logged where the API returns one in USD.
  - Failed paid calls are logged at list price unless the provider rejected them at submit.
  - Records are tagged `phase: paid_calm`, with an **$8 phase cap** on top of the $30 total.
- **Timing:** recorded in separate parts: local prep, upload, queue, generation (as the provider reports it), provider total, download and mux. App end-to-end time (submit → finished MP4) is reported separately from the developer-only assessment.
- **10 s limit:**
  - 10 s is the default and maximum in the UI and `run_one`.
  - 12 s needs `SINGMOTION_DEVELOPER=1` or `developer=True`; the two existing 12 s scripts pass it.
  - LongCat 10 s = 3 segments (253 frames), trimmed to 250.
  - If a provider's video is a frame or two short, its last frame is repeated, and the count is logged.
- **"Calm fast" LongCat** (`gen_longcat_fast`, deployed):
  - 480p on `H100:2` with `torchrun --nproc_per_node=2 --context_parallel_size=2`.
  - Calm guidance v2 (text 2.0, audio 0.55, the calm negative prompt). No `--use_int8`.
  - FlashAttention 3 comes from the prebuilt `kernels-community/flash-attn3` kernel (BSD-3, pinned revision) for torch 2.6 / cu124, plus a `flash_attn_interface` shim. If it fails to load, the run falls back to FA2 and the report says so.
  - Cold start (container start and transfer, then model load until the first denoising step) is reported separately.
  - CacheDiT and guidance-on-first-steps-only were **not** added (optional in the brief).
- **Gates:** `assess.gates()` implements the brief's accuracy and calm gates. "Face not squashed" compares the eye-to-chin ratio with the selfie (±15 %; singing alone moves it about 7 %); "not cropped" requires the face box to stay inside the frame.
- **UI:**
  - Providers are in the Generate tab's model list, with the price per 10 s clip.
  - "Run full model comparison" includes every live provider.
  - The default length is 10 s.

## Note on the calm gate (needs the developer's decision)

On a free test, the approved calm v2 video's **first 10 s** measure a pitch range of **10.25°**, just over the 10°
gate (the full 12 s measured 9.7°). The reference look itself sits on the gate edge, so a provider can fail on
pitch by a fraction of a degree. The gate stays at 10° unless the developer changes it.

## Results

Inputs for every option: `inputs/HaAuhLKY_noicon.png` + "Making Love Out of Nothing at All" from 0:00, 10 s, calm.
Same seed (20261203) wherever the API takes one. Compare view: `http://127.0.0.1:7860/compare/` (run `app.py`),
with the selfie, the calm v2 reference and all 7 bake-off clips on one master clock.

| Option | Output | App time (submit → MP4) | Cost / 10 s | Accuracy gate | Calm gate | Failed metrics |
|---|---|---|---|---|---|---|
| Reference: approved calm v2, first 10 s (H200, 720p) | 864x1056 | ~40 min (12 s run) | ~$2.91 | PASS | FAIL | pitch 10.13° |
| **Our LongCat calm fast, tuned (text guidance 2.5)** | 576x672 | 425 s | $0.98 | **PASS** | FAIL | **yaw 4.12°, brows 0.131 (narrow)** |
| Our LongCat calm fast (guidance v2) | 576x672 | 513 s | $0.99 | PASS | FAIL | yaw 4.65°, roll 6.42°, brows 0.129 |
| fal FlashTalk (deprecated) | 448x768 (crops the sides of the selfie; face intact) | 132 s | **$0.20** | **PASS** | FAIL | **jaw while singing 0.265 (only)** |
| fal FlashTalk, vocals −12 dB (tuned) | 448x768 | 302 s (queue) | $0.20 | PASS | FAIL | jaw 0.269: no effect (input is normalised) |
| WaveSpeed LongCat 1.6, 480p (prompt only) | 576x672 | 194 s | $0.40 | PASS | FAIL | jaw 0.26, yaw 6.4°, pitch 15.1°, roll 6.8°, speed 25°/s, brows 0.18 |
| fal MiniMax H3 Max, 480P | 480x640 | **48 s** | $0.50 | PASS | FAIL | jaw 0.32, yaw 11.2°, roll 9.2°, speed 16.1°/s |
| Hedra Character-3, 720p (billed $0.50 USD) | 896x1024 | 79 s | $0.50 | FAIL | FAIL | mouth open in pauses 0.226, identity 0.83 / min 0.55 / drift 0.06; jaw 0.25, yaw 4.4°, pitch 15.2°, brows 0.126 |
| fal LongCat avatar | — | — | — | — | — | Does not exist on fal |

### Gate metrics (after sync correction; ✗ = fails the ORIGINAL gates: yaw ≤ 4°, brows ≤ 0.12)

With the relaxed gates (yaw ≤ 4.5°, brows ≤ 0.135), calm fast text 2.5 passes its yaw (4.12°) and brows (0.131),
and Hedra passes yaw (4.40°) and brows (0.126). See the recommendation.

| Metric (gate) | Calm v2 ref | Calm fast text 2.5 | Calm fast v2 | FlashTalk | WaveSpeed 1.6 | H3 Max | Hedra |
|---|---|---|---|---|---|---|---|
| Frames / duration error | 250 / 0 | 250 / 0 | 250 / 0 | 250 / 0 | 250 / 0 | 240 @ 24 fps / 0 | 250 / 0 |
| Soundtrack corr (≥ 0.99) | 0.9999 | 0.9999 | 0.9999 | 0.9999 | 0.9999 | 0.9999 | 0.9999 |
| SyncNet offset (≤ 1) | 1 | 0 (−2 before fix) | 0 (−2 before) | 0 | 0 (before: −2) | 1 | −1 |
| SyncNet confidence (≥ 5) | 7.30 | 7.23 | 7.29 | 7.59 | 8.44 | 7.98 | 7.69 |
| jawOpen in pauses (≤ 0.03) | 0.006 | 0.006 | 0.006 | 0.006 | 0.007 | 0.014 | 0.226 ✗ |
| Identity mean (≥ 0.85) | 0.895 | 0.870 | 0.870 | 0.882 | 0.851 | 0.852 | 0.828 ✗ |
| Identity min (≥ 0.60) | 0.702 | 0.684 | 0.703 | 0.757 | 0.711 | 0.761 | 0.552 ✗ |
| Identity drift (±0.05) | −0.002 | 0.016 | — | 0.011 | −0.009 | 0.005 | 0.062 ✗ |
| jawOpen singing (≤ 0.20) | 0.194 | 0.193 | 0.188 | 0.265 ✗ | 0.259 ✗ | 0.319 ✗ | 0.250 ✗ |
| Yaw range (≤ 4°) | 2.38 | 4.12 ✗ | 4.65 ✗ | 2.74 | 6.36 ✗ | 11.24 ✗ | 4.40 ✗ |
| Pitch range (≤ 10°) | 10.13 ✗ | 8.89 | 8.52 | 8.02 | 15.07 ✗ | 9.05 | 15.18 ✗ |
| Roll range (≤ 6°) | 5.18 | 5.93 | 6.42 ✗ | 5.53 | 6.75 ✗ | 9.20 ✗ | 5.77 |
| Head speed (≤ 15°/s) | 12.76 | 12.98 | 13.60 | 13.66 | 25.05 ✗ | 16.13 ✗ | 14.06 |
| Brow std (≤ 0.12) | 0.107 | 0.131 ✗ | 0.129 ✗ | 0.084 | 0.181 ✗ | 0.108 | 0.126 ✗ |

Needs human judgement for every video: photorealism, vowel shapes and lip closure, teeth and tongue, emotional fit,
naturalness of head motion, hair. The 480p outputs (calm fast, WaveSpeed, H3, FlashTalk) look softer than the 720p
reference.

Sync corrections: calm fast was shifted by +2 frames (by SyncNet), and so was WaveSpeed. The other outputs needed
none. Uncorrected copies are kept as `outputs/*_uncorrected.mp4`.

### Time breakdown (app time = what the phone app would wait for)

| Option | Local prep* | Upload | Queue | Generation (provider-reported) | Provider total | Download | Mux | **App total** |
|---|---|---|---|---|---|---|---|---|
| fal H3 Max | 21.1 | 5.6 | 0.9 | 10.6 | 14.6 | 2.9 | 1.2 | **48.3** |
| Hedra | 17.3 | 5.2 | 9.4 | not reported | 47.1 | 2.9 | 4.7 | **78.5** |
| fal FlashTalk | 6.4 | 3.9 | 51.2 | 62.2 | 114.9 | 2.1 | 1.3 | **131.6** |
| WaveSpeed 1.6 | 20.7 | 5.7 | 0.6 | 157.0 | 163.3 | 2.1 | 1.9 | **194.2** |
| Calm fast (text 2.5) | 25.9 | — | — | 375.9 inside the container; Modal call 397.8 in total (cold start: model load and LongCat's own vocal separation, about 145 s, measured on the earlier attempt; denoising 8.6 s/step) | — | — | 1.6 | **425.2** |

\* Local prep = face check, Demucs vocals and gating on this laptop's RTX 3050. Assessment (developer-only) is
excluded: 14–70 s per clip.

## Spend (all logged in `reports/runs.jsonl`, phase `paid_calm`)

| Item | USD |
|---|---|
| Calm fast: crash-looping first attempt (image bug, conservative allowance) | 0.25 |
| Calm fast: orphaned duplicate, cancelled during model load | 0.10 |
| Calm fast: attempt cancelled when the earlier session ended | 0.73 |
| Calm fast (guidance v2) | 0.99 |
| WaveSpeed LongCat 1.6 | 0.40 |
| fal H3 Max | 0.50 |
| fal FlashTalk | 0.20 |
| Hedra: first try rejected at submit (wallet $0) | 0.00 |
| Hedra Character-3 (billed, reported by Hedra) | 0.50 |
| fal FlashTalk −12 dB (tuned rerun) | 0.20 |
| Calm fast text 2.5 (tuned rerun) | 0.98 |
| **Phase total** (cap $8) | **4.85** |
| All logged spend (total budget $30) | 25.25 |

fal and WaveSpeed costs are list prices; Hedra reports its billed amount. Check each provider's dashboard for the
exact invoice.

## Recommendation (gates as relaxed by the developer: yaw ≤ 4.5°, brows ≤ 0.135)

| Option | Accuracy | Calm | Still failing |
|---|---|---|---|
| **LongCat calm fast, text 2.5** | PASS | **PASS** | — |
| LongCat calm fast, v2 | PASS | FAIL | yaw 4.65°, roll 6.42° |
| Reference calm v2 (first 10 s) | PASS | FAIL | pitch 10.13° |
| fal FlashTalk (both runs) | PASS | FAIL | jaw while singing 0.265 / 0.269 |
| fal H3 Max | PASS | FAIL | jaw 0.32, yaw 11.2°, roll 9.2°, speed 16.1°/s |
| WaveSpeed LongCat 1.6 | PASS | FAIL | jaw, yaw, pitch, roll, speed, brows |
| Hedra Character-3 | FAIL | FAIL | mouth open in pauses, identity, jaw, pitch |

- **Default generator for the calm style: our own LongCat "calm fast"**:
  - Settings: 2×H100, 480p, FlashAttention 3, text guidance 2.5, audio guidance 0.55, the calm negative prompt, and the SyncNet sync correction.
  - It is the only option that passes both gates, so the "cheapest that passes" rule picks it by default.
  - It **misses both targets**: $0.98 per 10 s (target $0.50), and 425 s app time (target 180 s).
- **Fallback: none passes both gates.**
  - The next calm-capable option is calm fast with guidance v2, which fails yaw and roll.
  - FlashTalk fails on mouth size only, but it is deprecated on fal, so it cannot serve as a production fallback.
- **Cost per 1,000 clips:**
  - Calm fast text 2.5: about **$980** cold (measured $0.98 per clip), or about $600 with a warm GPU pool (estimate).
  - The next two closest options, for planning: FlashTalk about $200 (deprecated), and H3 Max about $500.
- **Paid providers:** none can reach the calm look, because WaveSpeed, H3 and Hedra take a prompt only. H3 Max is the candidate for a livelier style: 48 s, $0.50, passes accuracy.
- **Watch the Compare view before deciding.** Teeth, tongue, vowel shapes, realism and emotional fit still need the developer's eyes. Calm fast is 480p, softer than the 720p reference.

### Next options

1. ~~Make calm fast the app's default~~: done on 2026-12-03, at the developer's request.
2. **Bring calm fast towards the $0.50 and 3 min targets**, each change behind a flag and measured once (about $1–2):
   - skip LongCat's internal vocal re-separation (the input is already isolated vocals);
   - apply guidance on only the first steps;
   - CacheDiT;
   - a warm container.
3. **Watch for a FlashTalk successor** on fal that has a mouth-size control.