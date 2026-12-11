# SingMotion AI — Android app

The phone picks a photo and a song, uploads them to the SingMotion cloud API and gets the finished video back.
The PC does not need to be on: the API and the whole pipeline (photo checks, vocal separation, the default
generator "calm budget" on one H100, sync correction, quality checks) run on Modal. The API is the "phone API"
section at the end of `singmotion/modal_app.py`.

## What the app does
- Photo: Take selfie (the phone's camera app, front camera requested; no camera permission needed) or Choose photo
  (system photo picker). Sent as an upright JPEG, at most 2048 px. Song: any audio or video file.
- Start over (top right) clears the photo, song, settings and the last video. While a video is being made the same
  button is Cancel video: it stops the cloud job (time already used is still charged).
- Start time and length (10 s or 6 s); shows the cost per video and the budget left before you start, and asks
  to confirm.
- Progress with an elapsed timer and the estimated time left. You can close the app: the video keeps being made,
  and the app picks it up again when opened.
- Plays the result; Save to Gallery (Movies/SingMotion AI) and Share. After the download the cloud copy is deleted.
- Permissions: internet, plus Google Play Billing's own (billing, network state).
- Look: gradient header with bold type; light or dark theme (sun/moon button: System default, Light or Dark,
  remembered); About (info button or Account menu) shows the version, build and "Developed by AIVICVENTURES".

## Two kinds of build
- **Developer build** (`assembleRelease`, with `apiToken` in `server.properties`): your **owner** account. No
  sign-in; it shows the monthly cloud budget, and an Account menu with Report a problem and the policies.
- **Store build** (`bundleRelease -Pstore` for Google Play, or `assembleRelease -Pstore`): no key inside. Customers
  sign in with Google, accept the terms (18+), and use the videos of their plan:
  - Account bar: plan, videos left, renewal date, extra videos; **Get videos** opens the plans (prices from Google
    Play) or, before the app is on Play, lists them.
  - Account menu: Report a problem, Privacy policy, Terms of service (built into the app from `docs/`), Manage
    subscription (Google Play), Sign out, Delete my account.
  - Two consent boxes (the person in the photo agreed; the right to use the song) must be ticked for every video.
  - Every video gets a visible "AI-generated" label. A failed video, or one cancelled before the GPU starts, is
    given back.
  Sign-in and purchases switch on from the server once they are set up: see `docs/PLAY_SETUP.md`.

## Build
1. `android/server.properties` (git-ignored):
   ```
   apiUrl=https://<workspace>--singmotion-api.us-east.modal.run
   apiToken=<SINGMOTION_API_TOKEN from the PC's .env>
   ```
2. Release signing: `android/keystore.properties` + `android/signing/release.jks` (git-ignored). Back them up:
   updates must be signed with the same key.
3. Build (JDK from Android Studio):
   ```powershell
   $env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"; cd android; .\gradlew.bat assembleRelease
   ```
   Output: `app/build/outputs/apk/release/app-release.apk`. Add `-Pstore` for a store build without the key.

## The app key
The key is built into the APK, so anyone who has the APK file can use your cloud budget. Share the APK only with
people you trust. To lock out an APK: put a new `SINGMOTION_API_TOKEN` in `.env`, run
`python -m singmotion.cloud sync-api`, update `server.properties` and build the app again.

## Budget
`SINGMOTION_TOTAL_BUDGET_USD` in `.env` mirrors the Modal usage limit (Modal does not let programs read that limit,
so it is set once in `.env` to the same amount). It is a monthly budget, like Modal's: spend is Modal's real bill
for the current month (PC and phone videos, including the hour still running) plus paid-provider spend logged on
the PC this month, so it renews on the 1st by itself. The PC and the phone show the same figure, and each video
keeps a 1.3x margin.

When you raise the Modal limit: put the same amount in `.env` and start the PC app once
(START_SINGMOTION_AI.bat copies it to the phone API), or run `python -m singmotion.cloud sync-api`. If Modal's own
limit stops a video, the app says so. A new app key takes effect when the API's containers restart (about
2 minutes without requests).
