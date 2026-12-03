# Recommended production AI architecture (PROVISIONAL)

_Provisional until the Phase-1 videos are evaluated against HeyGen and Hedra. The model choice below will be
replaced by whichever candidate wins that evaluation. No Android, backend or billing work starts before
developer approval._

## Shape of the system

```
Android app ──upload (consent screen, TLS, signed URL)──► Object storage (private, 24 h TTL)
     ▲                                                          │
     │ push notification + signed download URL                  ▼
     │                                                API / job queue (FastAPI + Redis/SQS)
     │                                                          │
     │                     ┌────────────────────────────────────┼─────────────────────────────┐
     │                     ▼                                    ▼                             ▼
     │          CPU/GPU-light worker                 GPU worker (H100 / L40S)       Post-process worker
     │          - face checks (YuNet/SFace)          - winning model (e.g. LongCat  - original soundtrack mux
     │          - Demucs vocal separation              1.6, INT8/FP8, distilled)    - H.264/AAC, exact frames
     │          - VAD + vocal gating                 - optional lip refinement      - AI-disclosure watermark +
     │          - audio features                                                      C2PA / metadata
     └──────────────────────────────────────────────── results ◄──────────────────────────────────┘
```

## Key decisions

1. **Generation stays server-side.** These 13–16 B-parameter video models cannot run on phones. The Android app is
   a thin client: capture/upload, segment picker with waveform, progress, playback, share.
2. **Serverless GPUs while volume is low** (Modal or RunPod Serverless, billed per second, scale to zero). Switch to
   reserved H100/L40S capacity once utilisation justifies it.
3. **Keep the Phase-1 pipeline:** vocals are separated before generation, pauses are silenced (gated), the song is
   the master clock, the full soundtrack is re-muxed at the end, every output is auto-assessed, and identity and
   sync gates block bad outputs before they reach the user.
4. **Cost levers** (to be measured): INT8/FP8 weights, distilled 4–8-step sampling (already used for LongCat),
   TeaCache-style caching, 480p generation plus an optional, clearly labelled upscaler, and warm-pool sizing.
5. **Privacy:** media is deleted automatically after 24 h, never used for training without explicit opt-in, and
   every output is labelled as AI-generated. Upload only the user's own photo, with a consent check.
6. **Licensing gates before launch:** resolve every **verify** item in `MODEL_SELECTION_AND_LICENSING.md`,
   especially the Demucs weights' training data and LongCat's bundled Kim_Vocal_2 separator. Song rights (users
   uploading commercial music) need a separate legal review for the app.

## Generator: paid provider first, own GPU as fallback (calm paid-service phase, 2026-12-03)

The GPU worker in the diagram becomes a **generator interface** (`singmotion/providers.py` + `cloud.py`):

```
job queue ──► generator.generate(provider, selfie_png, vocals_wav, 10 s, style)
                 ├─ main: paid provider API (upload → submit → poll → download → delete)
                 └─ fallback: own LongCat "calm fast" on serverless 2×H100 (480p, FA3, guidance)
              ──► our soundtrack mux + AI label ──► gates (accuracy, calm) ──► user
```

- Only the prepared selfie and the gated vocal stem of the clip leave our backend, never the full song. Uploads and
  outputs are deleted after the job where the provider allows it.
- Every call is costed before submit (list price or the provider's own estimate) and logged with its billed amount.
- **No main provider is chosen yet.** In the 10 s calm bake-off (`reports/PAID_VS_SELF_HOSTED.md`), no option passed
  both gates:
  - The prompt-only providers (WaveSpeed, H3, Hedra) are fast and cheap ($0.40–0.50, 48–194 s) but not calm.
  - FlashTalk is calm except for mouth size, but it is deprecated.
  - Our own calm fast path reproduces the approved look and passes accuracy, but costs about $0.98 and takes 7 min.
- Until the developer decides, our own GPU path is the only one that delivers the calm style. A paid provider
  (H3 Max: 48 s, $0.50, passes accuracy) is the candidate main generator for a livelier style.

**Update 2026-12-03:** the developer made our own LongCat `calm fast` (text guidance 2.5) the default generator. It is the only option that passed both gates (yaw <= 4.5 deg and brows <= 0.135, as relaxed by the developer). It costs about $0.98 and takes about 7 min per 10 s. For now the main generator is our own GPU path, and no paid fallback passes the calm gate.

**Update 2026-12-03 (evening):** the default is now **calm budget** (`longcat_calm1`). It runs the same settings on one H100 instead of two.
- **Cost:** $0.82 per 10 s instead of $1.15 at current Modal rates.
- **Time:** about 9.7 min instead of 7.7 min.
- **Checks:** the same results within noise.
- **When to use calm fast:** when speed matters more than cost. Serverless GPUs scale per request, so the per-clip cost holds as volume grows.
