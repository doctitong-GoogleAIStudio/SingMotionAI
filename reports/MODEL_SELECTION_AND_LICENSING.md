# Model selection and commercial licensing report

_Research date: 2 December 2026. Sources: official GitHub READMEs, Hugging Face model cards, and published papers.
Licence statements marked **(verified)** were read from the official model card or README. Items marked **verify**
come from secondary sources or memory, and must be checked against the LICENSE file before a commercial release.
This is engineering due diligence, not legal advice._

## 1. Hardware finding that shapes everything

| Item | This PC |
|---|---|
| OS | Windows 11 Home Single Language 10.0.26300 |
| CPU / RAM | Intel i7-12650H (10C/16T) / 15.7 GB |
| GPU | NVIDIA RTX 3050 Laptop, **4 GB VRAM**, driver 621.01 (CUDA 13.5 UMD) |
| Storage | E: 808 GB free, C: 60 GB free |
| Tooling | Python 3.13/3.14, Git 2.49, CUDA toolkit 12.0; FFmpeg not installed (a project-local copy was added) |

Every model that can plausibly reach HeyGen/Hedra quality is a 13–16 B-parameter video diffusion transformer.
They need 24–80 GB of VRAM; officially, Wan2.2-S2V needs 80 GB, and LongCat 1.6 needs ≥48 GB in BF16 or 32 GB on INT8 with block streaming.
**Local generation on a 4 GB GPU is not practical.** The local GPU is used for vocal separation and assessment.
Video generation runs on a rented cloud GPU, and only after the developer approves it.

## 2. Candidates evaluated

| Model (release) | What it does | Licence (code / weights) | Singing | Eyes/brows/head | Native output | GPU need | Decision |
|---|---|---|---|---|---|---|---|
| **LongCat-Video-Avatar 1.6** (Meituan, Nov 2026) | Audio + image → video, 13.6 B DiT, Whisper-large-v3 audio | **MIT / MIT (verified)** | Explicit singing scenario | Full face, head, upper body | 480p (832×480) or 720p (1280×768), 25 fps, continuous >10 min | ≥48 GB BF16 (A100-80GB/H100) | **Selected (A)** |
| **InfiniteTalk** (MeiGen, 2025) | Audio + image/video → video, sparse-frame dubbing on Wan2.1-I2V-14B | Weights **Apache-2.0 (verified)**; Wan2.1 Apache-2.0; chinese-wav2vec2-base **verify** | Talking + singing | Full face, head, body | 480p / 720p, 25 fps, streaming (long) | 24–80 GB (fp8 / offload options) | **Selected (B)** |
| **Wan2.2-S2V-14B** (Alibaba, Aug 2025) | Speech/singing-to-video | **Apache-2.0 (verified)** | Official singing examples | Full face, body, camera | ~1024×704 area, keeps the photo's aspect ratio | 80 GB single GPU (stated) | **Selected (C)** |
| LatentSync 1.6 (ByteDance, Jun 2025) | Mouth-region lip-sync on an existing video (512 px) | Weights OpenRAIL++ (use restrictions, commercial use allowed); code **verify** (Apache-2.0 expected); its face detector dependency **verify** (InsightFace would be non-commercial) | Speech-trained | Mouth only | 512 px mouth crop, 25 fps | 18 GB | **Hybrid refinement stage** |
| Hallo3 (Fudan) | CogVideoX-5B portrait animation | CogVideoX licence restricts commercial use; InsightFace (non-commercial) **verify** | Yes | Yes | 480p | ~40 GB+ | Excluded (licence) |
| Hallo / Hallo2 | SD1.5-based portrait animation | Code MIT; depends on InsightFace (non-commercial weights) | Partial | Yes | 512 px | 10–24 GB | Excluded (licence, older quality) |
| EchoMimic V1/V2 | SD-based talking head / half body | Apache-2.0 code | Partial | Yes | 512–768 px | 12–24 GB | Not selected (older quality); V3 (1.3 B Wan) is a cheap fallback, licence **verify** |
| MuseTalk 1.5 | Real-time mouth inpainting on a video | MIT | Speech | Mouth only, 256 px | — | ~4–8 GB | Not selected: can't animate eyes, brows or head; too low-res for refinement |
| LivePortrait | Video/motion-driven portrait retargeting | Code MIT; InsightFace detector non-commercial | No audio input | Yes | 512 px | ~4 GB | Excluded: not audio-driven; licence |
| HunyuanVideo-Avatar (Tencent) | Audio-driven avatar | Tencent Hunyuan Community Licence: territorial exclusions (EU/UK/KR) and a large-MAU clause **verify** | Yes | Yes | 704 px | 24–80 GB | Excluded for a worldwide Play Store app |
| Sonic (Tencent), Wav2Lip | Talking head / lip-sync | Non-commercial | — | — | — | — | Excluded (licence) |

**Why these three:** they are the strongest open audio-driven full-portrait models I could find whose weights are
MIT or Apache-2.0. LongCat 1.6 is the newest; it explicitly targets singing and long, drift-free video. InfiniteTalk and
Wan2.2-S2V are the strongest Wan-based alternatives. Popularity and price were not selection criteria. The winner is
chosen only after the generated videos have been evaluated.

## 3. Audio models

| Use | Model | Licence | Status |
|---|---|---|---|
| Vocal separation (our pipeline) | Demucs v4 `htdemucs_ft` | Code MIT. Weights tagged MIT, but trained partly on MUSDB18 (research-only data); this is disputed in a public HF discussion **verify** | Used in the PoC; needs legal review before release. A commercially licensed separator, or one trained on licensed data, may be needed |
| Vocal separation (alternative) | Mel-Band RoFormer / BS-RoFormer community checkpoints | Labelled CC-BY-NC-SA-4.0 in release metadata | Excluded (non-commercial) |
| Bundled inside LongCat 1.6 | `Kim_Vocal_2.onnx` (UVR MDX-Net) | Unclear **verify** | Our input is already separated vocals; for production, patch the LongCat script to skip this stage |
| Audio encoders | Whisper-large-v3 (LongCat), Whisper-tiny (LatentSync), chinese-wav2vec2-base (InfiniteTalk) | Whisper MIT; wav2vec2 **verify** | — |

## 4. Assessment-only tools (run locally, never shipped)

| Tool | Licence |
|---|---|
| SyncNet (`joonson/syncnet_python`, weights from Oxford VGG) | Code MIT (verified, LICENSE file); weights are research releases |
| MediaPipe Face Landmarker | Apache-2.0 |
| OpenCV YuNet (detector) / SFace (identity) | MIT / Apache-2.0 (OpenCV Zoo) |

## 5. Third parties that receive media

| Service | Receives | When | Retention |
|---|---|---|---|
| Modal (modal.com) GPU containers | Prepared selfie PNG + isolated vocal WAV for the selected segment only | Only on a cloud job the developer starts, after spend approval | Container `/tmp` only, discarded when the call ends; nothing is written to the weights volume |
| Hugging Face, GitHub, PyTorch, OpenCV, Google storage, Oxford VGG | Nothing (downloads only) | Setup | — |
| fal.ai (queue API) | Prepared selfie PNG + gated isolated vocals of the clip (never the full song) | Calm paid-service bake-off only, after the developer's approval | See section 6 |
| WaveSpeedAI | Same two files | Same | See section 6 |
| Hedra | Same two files | Same | See section 6 |

## 6. Paid online avatar providers (calm paid-service phase, checked 2026-12-03)

Only the prepared selfie PNG and the gated isolated vocal WAV of the 10 s clip are sent, through each provider's
own file upload. Keys live only in `.env`. `singmotion/providers.py` deletes uploads and stored outputs afterwards
where the API allows it, and records the cleanup result in `reports/runs.jsonl`.

| Provider / model | Commercial use of outputs | Training on our media | Retention, and what we delete | Notes |
|---|---|---|---|---|
| **fal.ai**: MiniMax H3 Max lip-sync (`minimax/h3-max/lip-sync/image-to-video`), FlashTalk (`fal-ai/flashtalk`) | H3 Max is listed with a "commercial" licence on fal. FlashTalk is deprecated ("no longer supported") | fal's terms: no training on Client Content, except models marked "Pending Enterprise Ready" **verify per model** | Request and response payloads are kept 90 days by default. We send `X-Fal-Store-IO: 0` (do not store payloads), then delete the uploaded files (`POST rest.fal.ai/storage/files/delete`) and the request payloads (`DELETE api.fal.ai/v1/models/requests/{id}/payloads`). Uploaded files are public by unguessable URL until deleted | H3 is a MiniMax model: fal likely forwards the media to MiniMax **verify** MiniMax's own retention terms. The terms say nothing explicit about who owns the outputs **verify** |
| **WaveSpeedAI**: LongCat-Avatar 1.6 (`wavespeed-ai/longcat-avatar-1.6`) | The customer owns inputs and outputs. LongCat itself is MIT | WaveSpeed's licence is limited to providing the service | We delete the prediction (`POST /api/v3/predictions/delete`). There is no delete endpoint for uploaded files; WaveSpeed expires them after 7 days | — |
| **Hedra**: Character-3 (`hedra-character-3`, API v3) | Allowed on paid plans **verify** in the API terms | Hedra's terms grant Hedra a broad, perpetual licence to content, and allow training on de-identified data | No delete endpoint for files or generations in the v3 API. Upload URLs are valid for 1 h | **Highest privacy risk of the three.** Get written API terms (no training, deletion on request) before production use |
| fal LongCat single avatar | — | — | — | Not on fal (404); not used |

Song rights: the providers receive only the isolated vocal stem of a 10 s clip. It is still a derivative of a
commercial recording ("Making Love Out of Nothing at All"), used here only for the developer's own test. Public or
commercial use needs a licence for the song.
