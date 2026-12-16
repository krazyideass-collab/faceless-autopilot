# Music library

Only put tracks here that you are allowed to **monetise** on YouTube and use on Instagram.
A track that triggers a Content ID claim sends that video's ad money to someone else.

Good sources:
- **YouTube Audio Library** (YouTube Studio → Audio Library): free to monetise on YouTube.
  Some tracks need an attribution line. Copy it into the `attribution` column.
- **Music you made yourself**, or music made with an AI music tool whose plan gives you
  commercial rights. Check that tool's current terms first.
- **Paid stock libraries** with a creator licence that covers YouTube monetisation.
  Whitelist your channel with them if they offer it.

Every file must have a row in `credits.csv`. Files without a row are skipped on purpose,
because an unknown licence is a risk:

```
file,title,artist,license,attribution,mood,use
calm_piano.mp3,Calm Piano,Artist Name,YouTube Audio Library,,calm,both
lofi_rain.mp3,Lofi Rain,Me,Own work,,calm,mix
```

- `mood`: one of upbeat, curious, epic, calm, mysterious, playful. Shorts get a track
  that matches the mood of their script.
- `use`: `shorts` (background for Shorts), `mix` (the weekly long music mix), or `both`.
- For a 60-minute mix, aim for 20 or more `mix` tracks so the mix doesn't repeat. If
  there are fewer, the mix loops them in shuffled order.

## Built-in library (Own work)

The 12 `*.mp3` beds already here were composed for this channel by `tools/compose_music.py`
(original, royalty-free, no Content ID). Two per mood, all seamless loops. Re-run the script to
regenerate them, or add licensed tracks alongside them with their own `credits.csv` rows.
