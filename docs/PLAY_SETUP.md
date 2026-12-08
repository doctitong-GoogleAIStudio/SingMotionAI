# Selling SingMotion AI: Google sign-in and Google Play setup

The code for customer accounts, plans and purchases is finished and deployed. It stays switched off until the steps below are done. Until then the phone app keeps working in **owner mode**: your developer build uses the app key, has no sign-in and uses the monthly cloud budget.

Nothing in this guide needs a paid cloud run. Keys and passwords go only in `.env` or the git-ignored files listed here, never in the repository.

## What customers get

| Plan    | Product ID (Play Console) | Videos per month | Suggested price |
|---------|---------------------------|------------------|-----------------|
| Starter | `singmotion_starter`      | 3                | $4.99 / month   |
| Plus    | `singmotion_plus`         | 6                | $9.99 / month   |
| Pro     | `singmotion_pro`          | 12               | $19.99 / month  |
| Extra video (one-time, consumable) | `singmotion_extra_video` | 1 | $1.99 |

Unused plan videos do not carry over. Extra videos never expire. A failed video, or one cancelled before the GPU starts, is given back.

## Step 1. Google sign-in (Google Cloud, free)

1. Open https://console.cloud.google.com and create a project, for example "SingMotion AI".
2. **APIs & Services > OAuth consent screen**: choose *External*. Fill in the app name (SingMotion AI), a support email, and the privacy policy and terms links (step 4). The scopes needed are only `openid`, `email` and `profile`. Publish the app (the basic scopes need no Google review).
3. **APIs & Services > Credentials > Create credentials > OAuth client ID**:
   - **Web application**, name "SingMotion server". No redirect URIs are needed. Copy its **Client ID** (it ends in `.apps.googleusercontent.com`). This is the ID the app and the server use.
   - **Android**, package name `com.aivicventures.singmotion`, SHA-1 of the release key:
     `8A:FD:49:FC:52:09:BE:13:3E:2F:87:9C:07:37:49:39:33:01:DD:C9`
   - After step 3 (Play Console), add a **second Android client** with the SHA-1 of the **Play App Signing key** (Play Console > Test and release > App integrity). Phones that install from Google Play see that key, not yours.
4. Add to the PC's `.env`:
   ```
   SINGMOTION_GOOGLE_WEB_CLIENT_ID=<the Web client ID>
   ```
5. Start the PC app once (it syncs automatically), or run:
   ```powershell
   python -m singmotion.cloud sync-api
   ```
   `/v1/config` then reports `sign_in_enabled: true`, and store builds show "Sign in with Google".

To get the SHA-1 of a key yourself (keytool asks for the password; it is not shown):
```powershell
& "C:\Program Files\Android\Android Studio\jbr\bin\keytool.exe" -list -v -keystore "android\signing\release.jks" -alias <alias>
```

## Step 2. Publish the policies (free)

Google Play needs a public web page for the privacy policy. The text is in `docs/privacy-policy.md` and `docs/terms-of-service.md`, and the app also shows a copy built in. Publish both, for example as two GitHub Pages or Google Sites pages, then add to `.env`:
```
SINGMOTION_PRIVACY_URL=https://...
SINGMOTION_TERMS_URL=https://...
SINGMOTION_CONTACT_EMAIL=<the public support email>
```
and sync as in step 1. Use a support address you are happy to make public. Google Play shows it on the store page.

If you change the terms in a way customers must accept again, change `TERMS_VERSION` in `singmotion/accounts.py` and the date in both documents, then redeploy. The app then asks everyone to accept again.

## Step 3. Google Play Console ($25 once)

1. Create a developer account at https://play.google.com/console. Google checks your identity, and new personal accounts must run a **closed test with at least 12 testers for 14 days** before production.
2. **Create app**: name SingMotion AI, app, paid with in-app products → *Free* (the app is free to install; plans are bought inside).
3. **App content**: privacy policy URL (step 2); target audience **18+**; data safety (see below); ads: none; content rating questionnaire. The app makes AI-generated content, so answer the questions about AI-generated content accurately (the app has in-app reporting and a visible "AI-generated" label).
4. **Build for the store** (no app key inside; customers sign in):
   ```powershell
   Set-Location "E:\Claude AI\SingMotion AI\android"; $env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"; .\gradlew.bat bundleRelease -Pstore
   ```
   Upload `app/build/outputs/bundle/release/app-release.aab` to **Internal testing** first. Raise `versionCode` in `app/build.gradle.kts` for every upload.
5. **Monetize > Products**:
   - **Subscriptions**: create `singmotion_starter`, `singmotion_plus` and `singmotion_pro`, each with one auto-renewing **monthly** base plan and the price. No free trial is needed.
   - **In-app products**: create `singmotion_extra_video` (price $1.99).
   - Activate all four.
6. **Settings > License testing**: add your Google account (and testers) so test purchases are free.

### Data safety answers (matches the privacy policy)
- Collected: name, email address, user IDs (account); photos; audio files (the song); videos (generated); purchase history; other user-generated content (reports).
- Purpose: app functionality and account management; not advertising.
- Shared with third parties: no (Modal and Google act as service providers).
- Encrypted in transit: yes. Users can request deletion: yes (in the app).

## Step 4. Let the server check purchases

The server checks every purchase with Google Play before giving videos. It needs a service account:

1. In Google Cloud (same project), **IAM & Admin > Service accounts > Create**, e.g. "singmotion-play". No roles are needed in Google Cloud. Create a **JSON key** and save it outside the repository.
2. Enable the **Google Play Android Developer API** in that project.
3. Play Console > **Users and permissions > Invite new user**: the service account's email, app SingMotion AI, permissions **View financial data** and **Manage orders and subscriptions**.
4. Store the key in Modal (the file is read; its content is never printed):
   ```powershell
   python -m singmotion.cloud set-play-key "C:\path\to\service-account.json"
   ```
   `/v1/config` then reports `billing_enabled: true` (allow a few minutes for a warm server to restart).

## Step 5. Test

1. Install from the internal testing link on a phone signed in with a license tester account.
2. Sign in with Google → accept the terms (18+) → Get videos → buy Starter (test purchase, free) → the account shows 3 videos.
3. Make one video (this is a paid cloud run on your Modal bill, about $0.85).
4. Buy an extra video → +1. Cancel the subscription in Play → the plan ends at the renewal date.
5. Account > Delete my account works, and Report a problem arrives:
   ```powershell
   python -m singmotion.cloud reports
   ```

## Useful admin commands

```powershell
python -m singmotion.cloud grant-videos someone@example.com 2
```
```powershell
python -m singmotion.cloud reports
```
```powershell
python -m singmotion.cloud sync-api
```

## Capacity and cost guard

- `SINGMOTION_MAX_CONCURRENT_JOBS` (default 3) caps how many videos are made at once across all customers; more get "busy, try again". Each customer can have one video in progress.
- The monthly budget (`SINGMOTION_TOTAL_BUDGET_USD`, mirroring the Modal usage limit) still applies to everyone. When it is used up, customers see "not taking new videos right now" and keep their videos. Raise the Modal limit and the budget together as sales grow: each sold video costs about $0.85 of GPU time.
