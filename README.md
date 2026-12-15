# Faceless Autopilot: YouTube Shorts + Instagram Reels, every day, hands-free

> **Also in this repo:** a second YouTube channel for US/UK viewers, a Telegram deals channel, Pinterest affiliate pins, X posts, a weekly AI newsletter and AI stock images, all on autopilot. Setup: [SETUP-VENTURES.md](SETUP-VENTURES.md).

Each day this program:

1. **Finds what's trending** in your region from Google Trends and YouTube's Most Popular chart.
2. **Writes an original script.** The AI writer (Google Gemini on its free tier, or Claude if you add an Anthropic key) picks a trend that fits your niche, or an evergreen topic, and writes the script in one of 5 rotating formats. A second "editor" pass sharpens the hook and pacing. It never repeats a recent topic.
3. **Voices it.** It records one natural take of the whole script with Gemini TTS (free tier), directed like a voice actor: pacing, pauses before reveals, warmth. ElevenLabs is used instead if you add a key, and free Edge voices are the backup. It then applies broadcast voice processing: EQ, de-essing and compression.
4. **Finds visuals.** It pulls HD stock footage from Pixabay or Pexels for each scene, adds slow push-in and drift motion, and colour-grades it.
5. **Edits the video:**
   - timed transitions with a whoosh on each cut
   - word-by-word karaoke captions synced to the real speech, plus a hook title card
   - background music matched to the script's mood, ducked under the voice
   - final mix set to −14 LUFS (YouTube's loudness standard)
   - 1080×1920, x264 CRF 18
6. **Posts it** to YouTube (as a Short, with the AI-content disclosure set) and to Instagram (as a Reel).
6b. **Brands it.** Your channel logo is added as a circular watermark. It's pulled from your YouTube channel automatically, or you can drop your own file in `assets/brand/logo.png`.
7. **Tracks everything** in `data/tracker.db`, `data/tracker.csv` and a dashboard at `data/dashboard.html`. The dashboard shows views, likes, failures and which formats perform best.
8. **Weekly music mix (optional).** It builds a 60-minute lo-fi/chill mix: tracks crossfaded and mastered over a seamlessly looping HD video, with a tracklist and timestamps. It posts the mix plus a 30-second teaser Short/Reel.

GitHub Actions runs it automatically every day. You don't need a server or a PC that stays on.

---

## Two independent engines

| | YouTube engine | Instagram engine |
|---|---|---|
| Workflow | `daily.yml` (17:37 IST) | `instagram.yml` (12:17 IST) |
| Trend search | Google Trends + YouTube Most Popular | Google Trends + top posts for your niche hashtags* |
| Content | Shorts of 38-58s by format (quick formats ~40s, stories ~55s), searchable titles, loop ending; **plus a weekly 9-minute 16:9 deep dive (Wednesdays)** with chapters + thumbnail | 25-35s dense Reels built for saves/sends, mini-story captions |
| Formats | facts, myth vs fact, how it works, what if, mini story | quick hits, you vs, myth busted, POV history |
| Posts to | YouTube only (+ Sunday music mix) | Instagram only |

Each engine has its own topic memory, so they never block each other. Tune them in
`config.yaml → platforms`. Run one locally with `python run.py daily --platform instagram`.
*Hashtag trends need the Meta app's "Instagram Public Content Access" feature; without it the
Instagram engine uses Google Trends + evergreen topics.

## 1. Accounts and keys you need (one-time, about 1 hour)

| What | Where | Cost |
|---|---|---|
| `GEMINI_API_KEY` **or** `ANTHROPIC_API_KEY` | aistudio.google.com → Get API key (free tier) · or console.anthropic.com (prepaid credits) | Gemini: free tier · Claude: a few cents per video |
| `PIXABAY_API_KEY` (or `PEXELS_API_KEY`) | pixabay.com/api/docs: the key is shown once you're logged in | free |
| `ELEVENLABS_API_KEY` (optional) | elevenlabs.io → Profile → API key | paid plan for commercial use |
| YouTube OAuth (3 values) | Google Cloud Console (steps below) | free |
| Instagram token (2 values) | Meta for Developers (steps below) | free |
| GitHub account | github.com | free tier is enough |

Without an ElevenLabs key it automatically uses free Edge neural voices.

### YouTube (YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN)
1. Go to console.cloud.google.com and create a project. Then go to **APIs & Services → Library** and enable **YouTube Data API v3**.
2. Open the **OAuth consent screen**, choose External, add your email as a test user, and then **click "Publish app" → In production**.
   ⚠️ If the app stays in "Testing", the refresh token expires after 7 days and posting stops. A personal, unverified app in production is fine. You'll just see a "Google hasn't verified this app" warning, which you can click through.
3. Go to **Credentials → Create credentials → OAuth client ID → Desktop app** and copy the ID and secret.
4. On your own computer, run:
   `pip install requests pyyaml && python tools/youtube_auth.py --client-id ... --client-secret ...`
   Sign in with the channel's Google account. The script prints `YT_REFRESH_TOKEN`.
5. ⚠️ **API audit:** Google keeps videos uploaded through a new, unaudited API project **private** until the project passes the free *YouTube API Services audit*. Submit it from Google's "YouTube API Services – Audit and Quota Extension" form, describing this tool. Until it's approved, you'll have to make each video public yourself in YouTube Studio. It takes 1 click per video.

### Instagram (IG_USER_ID, IG_ACCESS_TOKEN)
1. Switch your Instagram account to **Professional** (Creator or Business) and link it to a **Facebook Page**.
2. Go to developers.facebook.com, create an app (Business type), and add the Instagram API product (the Facebook Login variant).
3. In the **Graph API Explorer**, select your app and generate a user token with these permissions: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`.
4. Exchange that token for a long-lived token (Access Token Debugger → "Extend"). Then call `GET /me/accounts` and copy your Page's `access_token`. That Page token **does not expire**. Use it as `IG_ACCESS_TOKEN`.
5. Call `GET /{page-id}?fields=instagram_business_account`. The returned id is your `IG_USER_ID`.
6. While the app is in development mode, publishing works for accounts that have a role on the app, which yours does as the admin.

## 2. Put it on GitHub
1. Create a **private** repo and upload this whole folder, including `.github/`.
2. Go to **Settings → Secrets and variables → Actions → New repository secret** and add each key from `.env.example`.
3. Add licensed music to `assets/music/`. This is optional for Shorts but required for the weekly mix. See `assets/music/README.md`.
4. Go to **Actions → Daily content autopilot → Run workflow**. Run it first with `dry_run = true`, then download the video from the run's artifacts and check it.
5. Run it again with `dry_run = false` and confirm the video appears on YouTube and Instagram.

After that, it runs every day at **17:37 IST**. To change the time, edit the `cron` line in `.github/workflows/daily.yml`; it's in UTC.

## 3. Daily operation
- **Tracker:** open `data/dashboard.html` from the repo (download it, or use GitHub's raw view), or `data/tracker.csv` in Excel/Sheets. It updates after each run.
- **Rendered videos:** each run keeps them as artifacts for 7 days.
- **Failures:** if one platform fails, the run is marked `partial` with the error, and the other platform still posts.

## 4. Running it locally (optional)
```bash
pip install -r requirements.txt      # plus ffmpeg on your system
cp .env.example .env                 # fill in keys
python run.py demo                   # offline test render, no keys needed
python run.py daily --dry-run        # full pipeline, no posting
python run.py daily                  # post for real
python run.py mix                    # force this week's music mix now
python run.py stats && python run.py dashboard
```

## 5. Customising (config.yaml)
- `channel.niche`, `audience`, `language`. The language can be `en`, `hi` (Hindi, written in Devanagari) or `hinglish`. For Hindi, set the voices to `hi-IN-SwaraNeural` / `hi-IN-MadhurNeural`.
- `schedule.shorts_per_day` (keep it at 1–2), `long_music_mix_weekday`, `long_music_mix_minutes`.
- `formats`: add or edit the creative formats the writer rotates through.
- `voice.elevenlabs_voice_ids`: pick 2–4 voices from your ElevenLabs Voice Library.
- `visuals.themes`: caption highlight colours and fallback backgrounds.
- `assets/sfx/`: drop in your own `whoosh*.wav`, `pop*.wav` files to replace the built-in synthesised ones.

## 6. Monetisation rules that matter (read this)
- **YouTube's "inauthentic content" policy** removes monetisation from content that is mass-produced, template-identical or repetitive. This system is designed against that: the formats, voices, colour themes and transition styles rotate, every script is original and fact-focused, and the topics never repeat. Keep it that way:
  - post 1–2 a day, not 10
  - review the dashboard weekly
  - delete weak videos
  - now and then, add your own touches: a custom intro line, a pinned comment, a community post
- **AI disclosure** is switched on: the `containsSyntheticMedia` flag is set on upload.
- **Sensitive topics** are blocked in `safety.avoid_topics`: health, finance, legal, politics, tragedies, children. YouTube specifically demonetises AI voices or personas on sensitive topics, and AI-written facts on those topics carry real risk.
- **Music:** use only tracks you're licensed to monetise. A single Content ID claim sends that video's revenue to the claimant.
- **Facts:** the writer is told to avoid uncertain claims and breaking news. Still, spot-check the first couple of weeks of scripts. They're saved next to each video as `.json`.
