# Faceless ventures: one-time setup

The code runs itself on GitHub Actions. Every venture **stays switched off until its secrets
exist**, so you can set them up one at a time, in any order. Add each value under
**GitHub → this repo → Settings → Secrets and variables → Actions → New repository secret**.
All of it works from a phone browser, except the US YouTube channel (step 4).

| Venture | Audience / currency | Runs | Fully automatic? |
|---|---|---|---|
| Telegram deals channel | India, ₹ | every 2 h (quiet 00:00–07:00 IST) | yes |
| Pinterest affiliate pins | US, $ | 3 pins a day | yes, once Pinterest approves the app |
| US YouTube Shorts channel | US/UK/AU, $ | daily | yes, once YouTube's API audit passes |
| X (Twitter) posts | global, $ | 3 a day | yes |
| Weekly AI newsletter | global, $ | Fridays | draft is automatic; you tap Send (≈1 min) |
| AI stock images | global, $ | Mon + Thu, **off by default** | ≈2 min per batch to submit |

You get a Telegram message whenever something fails (max once a day per venture) and a
summary every Sunday.

---

## 0. Shared (do first, 10 min)

1. **Alerts bot.** In Telegram, open **@BotFather** → `/newbot` → pick a name → copy the token
   → secret `TG_BOT_TOKEN`. Send your new bot any message, then open **@userinfobot** to get
   your numeric id → secret `TG_OWNER_CHAT_ID`.
2. **AI key.** You probably already have `GEMINI_API_KEY` (free) from the YouTube setup. The
   ventures reuse it. `PIXABAY_API_KEY` is reused for pin and deal photos.
3. **GH_PAT** (lets Pinterest's rotating login save itself): github.com → Settings → Developer
   settings → Fine-grained tokens → Generate. Repository access: only `faceless-autopilot`.
   Permissions: **Secrets: Read and write** (nothing else). Expiry: 1 year. Secret `GH_PAT`.

## 1. Telegram deals channel (India, 15 min)

1. Telegram → New Channel → public, e.g. `@gadgetloot_in`. Add your bot as **admin** (post messages).
   Secret `TG_DEALS_CHANNEL` = `@gadgetloot_in`.
2. Join **Amazon Associates India** (affiliate-program.amazon.in) with krazyideass@gmail.com.
   Give the Telegram channel link as your website/app. Your tag looks like `name-21` → secret
   `AMAZON_IN_TAG`. Amazon reviews the account after your first sales, so keep the channel real.
3. Optional, more deals: **Flipkart Affiliate** (affiliate.flipkart.com) → secrets
   `FLIPKART_AFFILIATE_ID`, `FLIPKART_AFFILIATE_TOKEN`. Without it the bot posts AI "smart picks"
   that link to live Amazon searches (no invented prices). You can also list deal RSS feeds in
   `ventures.yaml`.

## 2. Pinterest affiliate (US $, 30 min + Pinterest's review)

1. Create a free **Pinterest Business** account (krazyideass@gmail.com). Change `brand:` in
   `ventures.yaml` to your Pinterest handle.
2. Join **Amazon Associates US** (affiliate-program.amazon.com) and list the Pinterest profile as your
   site → secret `AMAZON_US_TAG` (ends in `-20`). Amazon closes accounts with fewer than 3 qualifying sales in the
   first 180 days, so you could start pinning a few weeks before you apply.
3. developers.pinterest.com → My apps → Connect app. Redirect URI: `https://hisaab-tools.netlify.app/`
   → secrets `PINTEREST_APP_ID`, `PINTEREST_APP_SECRET`. New apps start on **Trial access**; request
   **Standard access** from the same page so pins are published normally.
4. Connect it from your phone: **Actions → Ventures autopilot → Run workflow**, task
   `pinterest_auth_url`. Open the run log, tap the link, approve. You land on Hisaab Tools; copy
   the address bar. Run the workflow again with task `pinterest_auth` and paste it in **code**.
   ✅ in the log = connected. Boards are created automatically on the first pin.

## 3. X (Twitter) account (global, 15 min)

1. Create the account (krazyideass@gmail.com). Then developer.x.com → create a Project + App →
   User authentication settings → **Read and write**.
2. Keys and tokens → copy API Key/Secret and generate Access Token/Secret → secrets `X_API_KEY`,
   `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_SECRET`.
3. ⚠️ X's API access tiers and prices change often; check what posting 90 times a month costs
   before adding the keys. Revenue sharing needs X Premium and a minimum number of impressions.

## 4. US YouTube channel (US/UK $, 20 min, needs a computer once)

1. YouTube → profile → Settings → **Add or manage channels → Create a channel**: a second
   (brand) channel on the same Google account. Name it to match `config_us.yaml`.
2. Run `tools/youtube_auth.py` exactly as in README step "YouTube", with the same client id
   and secret. When Google asks, **pick the new channel**. Save the printed token as secret
   `YT2_REFRESH_TOKEN`.
3. The same "unaudited API project = private uploads" rule applies until Google approves the audit.

## 5. Weekly newsletter (global, 10 min)

1. Create a free newsletter on **beehiiv.com** (or Substack), named as in `ventures.yaml`.
2. Optional: beehiiv Settings → API → secrets `BEEHIIV_API_KEY`, `BEEHIIV_PUBLICATION_ID`. If your
   plan doesn't allow creating posts by API, nothing breaks: every Friday the finished issue
   arrives in Telegram as a file. Paste it into a new post and send.
3. Money: turn on beehiiv's ad network / boosts once you have subscribers, or sell sponsor slots.


### 5b. Paid members' issue (£9/year on Gumroad)
Every Friday the same run also writes **The 5-Minute AI Brief Pro**: 3 copy-paste AI workflows with
prompts, a tool verdict and what to ignore. It arrives on Telegram as an .html file.
1. Gumroad → Products → New → **Membership**, name "The 5-Minute AI Brief Pro", £9, billed **yearly**.
2. Paste its link into `ventures.yaml` → `newsletter.pro.url`. The free issue then ends with an upgrade note.
3. Each Friday: Gumroad → Emails → New email → send to that membership's customers → paste the file → Publish.

## 6. AI stock images (global $, off by default because it costs money)

Gemini's image model usually needs billing turned on (a few US cents per image, about
₹300–600 a month at the default 16 images a week). Only switch this on once you're happy with that.
1. Become an **Adobe Stock contributor** (contributor.stock.adobe.com) → find the SFTP
   upload details in the contributor portal → secrets `ADOBE_SFTP_USER`, `ADOBE_SFTP_PASSWORD`.
2. In `ventures.yaml` set `stock_images: enabled: true`.
3. Each Mon/Thu you'll get the CSV on Telegram: portal → Upload CSV → select all → tick
   **Created using generative AI tools** → Submit. Adobe requires that disclosure. Upscaled AI images
   are sometimes rejected for quality. Watch the first batches' acceptance rate.

---

## Testing anything without posting
Actions → Ventures autopilot → Run workflow → task `deals` (or `pinterest`, `x`, `newsletter`,
`stock`) with dry_run `true`. Pins, newsletters and stock images appear under the run's
**Artifacts**.

## GitHub minutes
Private repos get 2,000 free Actions minutes a month. Rough use: ventures ≈ 360, India channel
≈ 300–450, US channel ≈ 300–450. If you hit the limit, make the repo public (secrets stay
private) or reduce `shorts_per_day`.
