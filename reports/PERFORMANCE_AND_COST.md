# GPU performance and generation cost report

_Generated 2026-12-03 15:16 from `reports/runs.jsonl` (17 logged run(s)). Every row is a measured run; nothing is estimated except where marked._

| Model | Dur | Quality | GPU | Peak VRAM | Native res / fps | Remote gen s | Billed wall s | Est. USD | Output |
|---|---|---|---|---|---|---|---|---|---|
| longcat | 6s | High (720p) | NVIDIA H100 80GB HBM3 | 79.2 GB | 864x1056 @ 25 | 566.2 | 591.7 | $0.727 | LongCat-Avatar-1.6_6sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H100 80GB HBM3 | 79.2 GB | 864x1056 @ 25 | 916.3 | 938.7 | $1.153 | LongCat-Avatar-1.6_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H100 80GB HBM3 | 78.2 GB | 736x1248 @ 25 | 959.1 | 981.6 | $1.206 | SingMotionAI_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H100 80GB HBM3 | 78.2 GB | 736x1248 @ 25 | 936.5 | 956.1 | $1.175 | SingMotionAI_rooftop2A_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H100 80GB HBM3 | 78.2 GB | 736x1248 @ 25 | 950.7 | 969.6 | $1.191 | SingMotionAI_rooftop2B_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H100 80GB HBM3 | 78.2 GB | 736x1248 @ 25 | 961.2 | 983.3 | $1.208 | SingMotionAI_rooftop2B_calm_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H100 80GB HBM3 | 78.3 GB | 736x1248 @ 25 | 960.8 | 983.3 | $1.208 | SingMotionAI_rooftop2B_calm_quiet_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H200 | 92.8 GB | 864x1056 @ 25 | 2409.5 | 2461.0 | $3.476 | SingMotionAI_selfie_calm_v1_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H200 | 92.8 GB | 864x1056 @ 25 | 2401.2 | 2555.1 | $3.609 | SingMotionAI_selfie_calm_v2_12sec.mp4 |
| longcat | 12s | High (720p) | NVIDIA H200 | 92.8 GB | 864x1056 @ 25 | 2454.7 | 2472.8 | $3.492 | SingMotionAI_12sec.mp4 |
| longcat_fast | 10s | Draft (480p) | NVIDIA H100 80GB HBM3
4 | 63.8 GB | 576x672 @ 25 | 384.2 | 402.3 | $0.989 | LongCat-CalmFast_calm_10sec.mp4 |
| wavespeed_longcat16 | 10s | - | provider | 0.0 GB | 576x672 @ 25 | 156.966 | 171.7 | $0.4 | WaveSpeed-LongCat16_calm_10sec.mp4 |
| fal_h3 | 10s | - | provider | 0.0 GB | 480x640 @ 24 | 10.601999998092651 | 26.0 | $0.5 | fal-H3Max_calm_10sec.mp4 |
| fal_flashtalk | 10s | - | provider | 0.0 GB | 448x768 @ 25 | 62.1560001373291 | 123.9 | $0.2 | fal-FlashTalk_calm_10sec.mp4 |
| fal_flashtalk | 10s | - | provider | 0.0 GB | 448x768 @ 25 | 67.00600004196167 | 279.2 | $0.2 | fal-FlashTalk-quiet12_calm_10sec.mp4 |
| hedra_character3 | 10s | - | provider | 0.0 GB | 896x1024 @ 25 | None | 56.4 | $0.5 | Hedra-Character3_calm_10sec.mp4 |
| longcat_fast | 10s | Draft (480p) | NVIDIA H100 80GB HBM3
4 | 63.8 GB | 576x672 @ 25 | 375.9 | 397.7 | $0.977 | LongCat-CalmFast-text25_calm_10sec.mp4 |

USD = billed wall-clock (container start to result) × Modal list price × 1.12 CPU/RAM allowance. Check the Modal dashboard for the exact invoice.

Other logged spend (weight downloads, scene stills, failed or cancelled calls): 11 record(s), $3.04. Total logged: $25.25.

## Synchronisation and quality measurements

| Output | SyncNet offset (fr) | SyncNet conf | Jaw-vs-vocal lag ms | jawOpen sing / pause | Identity cos mean / min | Blinks/min | Head yaw range ° | Frames ok |
|---|---|---|---|---|---|---|---|---|
| LongCat-Avatar-1.6_6sec.mp4 | 0 | 4.857 | 40.0 | 0.321 / 0.013 | 0.847 / 0.644 | 50.0 | 2.36 | True |
| LongCat-Avatar-1.6_12sec.mp4 | 0 | 5.083 | 0.0 | 0.271 / 0.014 | 0.807 / 0.535 | 30.0 | 7.07 | True |
| SingMotionAI_12sec.mp4 | 1 | 5.512 | 0.0 | 0.125 / 0.002 | 0.592 / 0.458 | 40.0 | 11.32 | True |
| SingMotionAI_rooftop2A_12sec.mp4 | 0 | 5.425 | 0.0 | 0.141 / 0.008 | 0.428 / 0.182 | 55.0 | 21.54 | True |
| SingMotionAI_rooftop2B_12sec.mp4 | 0 | 5.367 | 0.0 | 0.153 / 0.003 | 0.708 / 0.574 | 60.0 | 23.45 | True |
| SingMotionAI_rooftop2B_calm_12sec.mp4 | 1 | 8.603 | 0.0 | 0.147 / 0.001 | 0.705 / 0.5 | 45.0 | 13.45 | True |
| SingMotionAI_rooftop2B_calm_quiet_12sec.mp4 | 1 | 8.596 | 0.0 | 0.143 / 0.001 | 0.71 / 0.482 | 40.0 | 12.77 | True |
| SingMotionAI_selfie_calm_v1_12sec.mp4 | 1 | 8.149 | 0.0 | 0.218 / 0.006 | 0.885 / 0.729 | 50.0 | 3.63 | True |
| SingMotionAI_selfie_calm_v2_12sec.mp4 | 1 | 7.137 | 0.0 | 0.171 / 0.006 | 0.897 / 0.698 | 55.0 | 2.27 | True |
| SingMotionAI_12sec.mp4 | 0 | 4.007 | -160.0 | 0.189 / 0.005 | 0.898 / 0.75 | 50.0 | 3.52 | True |
| LongCat-CalmFast_calm_10sec.mp4 | 0 | 7.294 | -80.0 | 0.188 / 0.006 | 0.87 / 0.703 | 72.0 | 4.65 | True |
| WaveSpeed-LongCat16_calm_10sec.mp4 | 0 | 8.438 | -40.0 | 0.259 / 0.007 | 0.851 / 0.711 | 42.0 | 6.36 | True |
| fal-H3Max_calm_10sec.mp4 | 1 | 7.981 | -83.3 | 0.319 / 0.014 | 0.852 / 0.761 | 42.0 | 11.24 | True |
| fal-FlashTalk_calm_10sec.mp4 | 0 | 7.594 | -40.0 | 0.265 / 0.006 | 0.882 / 0.757 | 66.0 | 2.74 | True |
| fal-FlashTalk-quiet12_calm_10sec.mp4 | 0 | 7.7 | -40.0 | 0.269 / 0.006 | 0.885 / 0.742 | 66.0 | 2.86 | True |
| Hedra-Character3_calm_10sec.mp4 | -1 | 7.69 | -80.0 | 0.25 / 0.226 | 0.828 / 0.552 | 36.0 | 4.4 | True |
| LongCat-CalmFast-text25_calm_10sec.mp4 | 0 | 7.226 | -80.0 | 0.193 / 0.006 | 0.87 / 0.684 | 72.0 | 4.12 | True |

## Projections for longer videos (NOT measured)

Projections use measured seconds-per-output-second where a run exists for that model/quality/GPU, otherwise the planning assumptions in `singmotion/cloud.py`. Treat them as ±2× until tested.

| Model | 6 s | 12 s | 30 s | 60 s | Basis |
|---|---|---|---|---|---|
| longcat | $0.6 / 8 min | $1.21 / 16 min | $3.02 / 41 min | $6.03 / 82 min | measured median of 7 run(s) |
| infinitetalk | $1.33 / 18 min | $2.88 / 39 min | $5.97 / 81 min | $11.13 / 151 min | PROJECTION (no measured runs yet) |
| wan22_s2v | $0.93 / 13 min | $1.25 / 17 min | $2.21 / 30 min | $4.13 / 56 min | PROJECTION (no measured runs yet) |
| longcat_fast | $0.59 / 4 min | $1.18 / 8 min | $2.95 / 20 min | $5.9 / 40 min | measured median of 2 run(s) |
| longcat+latentsync | $1.04 / 14 min | $1.69 / 23 min | $3.64 / 49 min | $6.59 / 89 min | PROJECTION (no measured runs yet) |
| infinitetalk+latentsync | $1.53 / 21 min | $3.14 / 43 min | $6.41 / 87 min | $11.87 / 161 min | PROJECTION (no measured runs yet) |
