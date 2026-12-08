# SingMotion AI — Android app

The phone picks a photo and a song, uploads them to the SingMotion cloud API and gets the finished video back.
The PC does not need to be on: the API and the whole pipeline (photo checks, vocal separation, the default
generator "calm budget" on one H100, sync correction, quality checks) run on Modal. The API is the "phone API"
section at the end of `singmotion/modal_app.py`.

## What the app does
- Photo (system photo picker; sent as an upright JPEG, at most 2048 px) and song (any audio or video file).
- Start time and length (10 s or 6 s); shows the cost per video and the budget left before you start, and asks
  to confirm.
- Progress with an elapsed timer and the estimated time left. You can close the app: the video keeps being made,
  and the app picks it up again when opened.
- Plays the result; Save to Gallery (Movies/SingMotion AI) and Share. After the download the cloud copy is deleted.
- Permissions: internet only.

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
   Output: `app/build/outputs/apk/release/app-release.apk`.

## The app key
The key is built into the APK, so anyone who has the APK file can use your cloud budget. Share the APK only with
people you trust. To lock out an APK: put a new `SINGMOTION_API_TOKEN` in `.env`, run
`python -m singmotion.cloud sync-api`, update `server.properties` and build the app again.

## Budget
The cloud checks Modal's real bill (including the current hour) plus the paid-provider spend logged on the PC
against `SINGMOTION_TOTAL_BUDGET_USD`, with a 1.3x margin per video. After changing the budget in `.env`, run
`python -m singmotion.cloud sync-api` (the API uses the new budget at once; a new app key takes effect when the
API's containers restart, about 2 minutes without requests).
