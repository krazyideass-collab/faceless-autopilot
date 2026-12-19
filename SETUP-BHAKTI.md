# Bhakti engine — "Meldi ane Chamunda no ghelo" (Instagram)

Every day, separately for **Meldi Maa** and **Chamunda Maa**:

1. **Research (04:37 IST):** reads the latest Reels of the biggest public Meldi / Chamunda pages
   (Instagram Business Discovery) and the most-viewed Gujarati Shorts of the week, then
   **watches the top 3 per Maa with Gemini** and updates a learned playbook
   (`data/bhakti/playbook-meldi.json`, `playbook-chamunda.json`): hooks, line style, music,
   visuals, comment/share triggers. It also reads this page's own results (views, likes,
   shares, saves) and favours the formats that work best here.
2. **Writes** one original Gujarati reel per Maa (6 rotating formats: shubh savar, bhakti
   shayari, mahima katha, bhakt bhavna, aaj no sandesh, dham darshan).
3. **Makes it:** original animated devotional art (Pachedi border, mandala, trishul / Chotila
   shrine, diyas, petals) with an AI-painted hero image of Maa when available, a Gujarati
   voiceover, the channel's own devotional music (dhol, manjira, bansuri, harmonium — own work,
   no copyright claims) and big Gujarati on-screen lines. The page name sits top-right.
4. **Asks you first:** both reels arrive on Telegram with **✅ Post / ❌ Skip**. Approved reels post
   at the next slot (06:43, 08:13, 10:59, 18:31, 20:29 IST). Unapproved ones expire that night.
   Without Telegram: GitHub → Actions → *Bhakti reels* → Run workflow → mode `approve`.

Safety rules built in: no chain-letter threats, no miracle/money/health promises, no politics,
no comparisons with other faiths or castes; legends are told as "manyata che ke".

## One-time setup

| Step | What |
|---|---|
| 1 | Create the Instagram account (username e.g. `meldi_ane_chamunda_no_ghelo`, name "Meldi ane Chamunda no ghelo"). If the username differs, change `channel.handle` in `bhakti.yaml`. |
| 2 | Switch it to a **Creator** account. A Facebook Page is NOT needed: posting uses the Instagram API with Instagram Login. |
| 3 | Meta app dashboard (Iron Agora app) → Instagram → API setup with Instagram business login → add the account (accept the tester invite in Instagram if asked) → **Generate token** (starts with `IG`). The engine refreshes it weekly and warns 10 days before it expires. |
| 4 | Add GitHub secret **`BK_IG_ACCESS_TOKEN`** (the new Page's token). The Instagram id and @username are found automatically; `BK_IG_USER_ID` is optional. |
| 5 | **Human-like Gujarati voice:** sign up at dashboard.sarvam.ai (₹1,000 free credits), create an API key, add GitHub secret **`SARVAM_API_KEY`**. Voice per Maa: `voice.sarvam.speakers` in `bhakti.yaml` (shreya, ishita = female; ratan, manan, shubh = male). |
| 6 | Telegram previews use the existing `TG_BOT_TOKEN` / `TG_OWNER_CHAT_ID`. Open the bot chat once so it can message you. |

Until step 4 is done, reels are still made and previewed every morning; approved ones wait and
post once the token is added.

## Tuning
- `bhakti.yaml`: watch-list accounts, formats, voice, posting slots, `art.ai_hero`.
- Re-compose the music: `python3 tools/compose_bhakti_music.py`.
- Local test without keys: `BK_VOICE_PROVIDER=tone python -m bhakti demo`.

## Sending references (training the engine)
- **Screen recording → Telegram bot** (best): record the reel on your phone and send the video
  (under 20 MB) to the bot. Add "meldi" or "chamunda" in the caption, plus what you like about it.
  At the next slot run Gemini watches it and folds the lessons into that Maa's playbook.
- **Link + @account → Telegram bot** (or to Claude in chat): e.g.
  `chamunda https://www.instagram.com/reel/XXXX/ @accountname`. Saved to `data/bhakti/refs.json`;
  the account is added to the watch-list and the reel is studied first at the next 04:37 research.
