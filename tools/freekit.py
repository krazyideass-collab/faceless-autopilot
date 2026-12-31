"""Free kit: the jobs we used vidIQ for, done with the project's own free keys.

python tools/freekit.py '<json list of jobs>'   → files in kit-out/
Jobs (each has "job" and optionally "name"):
  voice       {"turns":[["Sia","text","style"]], "voices":{"Sia":"Leda","Raju":"Puck"}}  two speakers, one take + word times
              one name in "voices" = a single narrator (one style for the take)
  footage     {"queries":["mountain lake snow"], "each":2}   free vertical stock clips (Pexels or Pixabay), 1080x1920, no sound
  commons     {"queries":["Roopkund"], "each":3}             freely licensed Wikimedia Commons photos, with the credit each needs
  words       {"url":"https://...mp4"}            what is spoken, with word times
  breakouts   {"queries":["..."], "lang":"hi", "region":"IN", "days":30, "shorts":true}  views against that channel's usual views
  channel     {"handle":"@name"}                  subscribers, uploads, usual views
  transcript  {"url":"https://youtu.be/..."}      what is said in a YouTube video
  watch       {"url":"https://youtu.be/..."}      hook, structure and why it works
  instagram   {"users":["name"]}                  followers and recent reels of public business/creator accounts
  mine        {"limit":10}                        our own reels: views, reach, shares, saves, watch time
"""
from __future__ import annotations
import base64, json, os, re, statistics as st, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
GEM = "https://generativelanguage.googleapis.com/v1beta"
YT = "https://www.googleapis.com/youtube/v3"
OUT = Path("kit-out"); OUT.mkdir(exist_ok=True)
for _k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "IG_USER_ID", "IG_ACCESS_TOKEN"):
    os.environ[_k] = re.sub(r"\s+", "", os.getenv(_k, "")).strip("\"'")      # saved with stray spaces or line breaks, as run.py allows for
KEYS = [k for k in (os.getenv("GEMINI_API_KEY"), os.getenv("GEMINI_API_KEY_2")) if k]
TTS = ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]
WATCH = ["gemini-flash-latest", "gemini-3.8-flash", "gemini-flash-lite-latest"]


def gem(models, body, wait=150):
    err = []
    for m in models:
        for k in KEYS:
            try:
                r = requests.post(f"{GEM}/models/{m}:generateContent", headers={"x-goog-api-key": k}, json=body, timeout=wait)
            except requests.exceptions.RequestException as e:      # a model that hangs: go on to the next key or model
                err.append(f"{m} {type(e).__name__}"); continue
            if r.ok:
                return m, r.json()["candidates"][0]["content"]["parts"]
            err.append(f"{m} {r.status_code} {r.text[:200]}")
            time.sleep(3)
    raise RuntimeError(" | ".join(err))


def voice(j, out):
    if len(j["voices"]) == 1:
        from autopilot.voice import _gemini_tts
        wav = out.with_suffix(".wav"); text = " ".join(t[1] for t in j["turns"]); err = []
        for k in KEYS:
            try:
                m = _gemini_tts("\n\n".join(t[1] for t in j["turns"]), next(iter(j["voices"].values())), j.get("style", ""), k, j.get("models", TTS), wav)
                return {"model": m, "file": wav.name, **hear(wav, text)}
            except RuntimeError as e: err.append(str(e))
        raise RuntimeError(" | ".join(err))
    parts = [{"text": t[1], "speech_metadata": {"speaker": t[0], **({"style": t[2]} if len(t) > 2 and t[2] else {})}} for t in j["turns"]]
    t0 = time.time()
    m, p = gem(j.get("models", TTS), {"contents": [{"role": "user", "parts": parts}], "generationConfig": {
        "responseModalities": ["AUDIO"], "speechConfig": {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [
            {"speaker": s, "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": v}}} for s, v in j["voices"].items()]}}}})
    raw = base64.b64decode(p[0]["inlineData"]["data"]); wav = out.with_suffix(".wav")
    if raw[:4] == b"RIFF":
        wav.write_bytes(raw)
    else:
        from autopilot.voice import _pcm_to_wav
        _pcm_to_wav(raw, wav)
    took = round(time.time() - t0, 1)
    return {"model": m, "made_in_seconds": took, "file": wav.name, **hear(wav, " ".join(t[1] for t in j["turns"]))}


def footage(j, out):
    import subprocess
    from autopilot.visuals import _download, find_video
    src = next((f"{n}:{v}" for n in ("pexels", "pixabay") if (v := os.getenv(n.upper() + "_API_KEY", "").strip())), None)
    if not src: raise RuntimeError("no Pexels or Pixabay key")
    used, got = set(), []
    for n, q in enumerate(j["queries"][:14]):
        for i in range(min(j.get("each", 1), 3)):
            h = find_video(q, src, 5, used, "portrait")
            if not h: continue
            raw, f = _download(h["url"], OUT / "raw.mp4"), OUT / f"{out.name}-{n}{'abc'[i]}.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-t", "8", "-an", "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "fast", "-crf", "23", str(f)], check=True)
            raw.unlink(); got.append({"query": q, "file": f.name, "page": h["page"], "author": h["author"], "source": h.get("source", "Pexels")})
    return got


def commons(j, out):
    from autopilot.visuals import _download
    got = []
    for n, q in enumerate(j["queries"][:6]):
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers={"User-Agent": "IronAgoraAutopilot/1.0"}, timeout=30, params={"action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 20, "gsrsearch": q + " filetype:bitmap", "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 1920})
        r.raise_for_status(); k = 0
        for p in sorted(r.json().get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99)):
            i = p["imageinfo"][0]; m = i.get("extmetadata", {}); lic = m.get("LicenseShortName", {}).get("value", "")
            if i["width"] < 1000 or not re.match(r"(CC0|Public domain|CC BY(-SA)? \d)", lic, re.I) or k >= j.get("each", 3): continue
            f = _download(i.get("thumburl") or i["url"], OUT / f"{out.name}-{n}{k}{Path(i['url'].split('?')[0]).suffix.lower()}"); k += 1
            got.append({"query": q, "file": f.name, "title": p["title"], "license": lic, "author": re.sub(r"<[^>]+>", "", m.get("Artist", {}).get("value", "")).strip()[:120], "page": i["descriptionurl"]})
    return got


_w = None
def hear(path, said=None):
    global _w
    from faster_whisper import WhisperModel
    _w = _w or WhisperModel("large-v3-turbo", device="cpu", compute_type="int8")
    import subprocess, numpy as np
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, check=True).stdout
    segs, info = _w.transcribe(np.frombuffer(pcm, np.int16).astype(np.float32) / 32768, language="hi", word_timestamps=True)
    words = [[round(w.start, 2), round(w.end, 2), w.word.strip()] for s in segs for w in s.words]
    return {"seconds": round(info.duration, 2), "heard": " ".join(w[2] for w in words), "words": words, **({"script": said} if said else {})}


def words(j, out):
    p = OUT / "in.mp4"; r = requests.get(j["url"], timeout=120); r.raise_for_status(); p.write_bytes(r.content)
    x = hear(p); p.unlink(); return x


_t = None
def yt(path, **q):
    global _t
    if not _t:
        from autopilot.youtube import access_token
        from autopilot.sealed import unseal
        sealed, sec = Path("data/yt_refresh.sealed"), os.environ["YT_CLIENT_SECRET"]
        token = unseal(sealed.read_text(), sec) if sealed.exists() else os.environ["YT_REFRESH_TOKEN"]
        _t = access_token(os.environ["YT_CLIENT_ID"], sec, token)
    r = requests.get(f"{YT}/{path}", headers={"Authorization": f"Bearer {_t}"}, params=q, timeout=30)
    if not r.ok:
        raise RuntimeError(f"YouTube {path} {r.status_code}: {r.text[:200]}")
    return r.json().get("items", [])


def secs(d):
    a = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or ""); n = [int(x or 0) for x in a.groups()] if a else [0] * 4
    return n[0] * 86400 + n[1] * 3600 + n[2] * 60 + n[3]


def vids(ids):
    o = []
    for i in range(0, len(ids), 50):
        for v in yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])):
            s = v["snippet"]; n = v.get("statistics", {}); age = (datetime.now(timezone.utc) - datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00"))).total_seconds() / 3600
            o.append({"id": v["id"], "title": s["title"], "channel": s["channelTitle"], "cid": s["channelId"], "views": int(n.get("viewCount") or 0), "likes": int(n.get("likeCount") or 0),
                      "comments": int(n.get("commentCount") or 0), "seconds": secs(v["contentDetails"].get("duration")), "published": s["publishedAt"][:10], "views_per_hour": round(int(n.get("viewCount") or 0) / max(age, 1), 1)})
    return o


def usual(cid, short, skip=None):
    """Middle value of the channel's last 30 uploads of the same kind (short or long)."""
    its = yt("playlistItems", part="contentDetails", playlistId="UU" + cid[2:], maxResults=30)
    v = [x["views"] for x in vids([i["contentDetails"]["videoId"] for i in its]) if x["id"] != skip and (x["seconds"] <= 180) == short]
    return st.median(v) if len(v) >= 3 else None


def breakouts(j, out):
    since = (datetime.now(timezone.utc) - timedelta(days=j.get("days", 30))).strftime("%Y-%m-%dT%H:%M:%SZ"); short = j.get("shorts", True); ids = {}
    qs = list(j["queries"][:4])
    if j.get("expand"):              # what people really type around the topic (free, uses no YouTube allowance)
        from autopilot.seo import youtube_suggest
        for q in list(qs):
            qs += [x for x in youtube_suggest(q, j.get("region", "IN"), 8) if x.lower() not in {y.lower() for y in qs}]
        qs = qs[:6]
    for q, order in [(q, o) for q in qs for o in (("viewCount",) if j.get("expand") else ("viewCount", "relevance"))]:
        for i in yt("search", part="snippet", q=q, type="video", order=order, publishedAfter=since, regionCode=j.get("region", "IN"), relevanceLanguage=j.get("lang", "hi"), maxResults=50, safeSearch="strict", **({"videoDuration": "short"} if short else {})):
            ids[i["id"]["videoId"]] = q
    v = [x for x in vids(list(ids)) if (x["seconds"] <= 180) == short and x["views"] >= j.get("min_views", 5000)]; subs = {}
    c = list({x["cid"] for x in v})
    for i in range(0, len(c), 50):
        for x in yt("channels", part="statistics", id=",".join(c[i:i + 50])):
            subs[x["id"]] = int(x["statistics"].get("subscriberCount") or 0)
    v.sort(key=lambda x: -x["views"] / max(subs.get(x["cid"], 0), 1000)); done = {}
    for x in v[:50]:
        if x["cid"] not in done:
            try: done[x["cid"]] = usual(x["cid"], short, x["id"])
            except RuntimeError: done[x["cid"]] = None
        u = done[x["cid"]]; x.update(subscribers=subs.get(x["cid"]), usual_views=u, breakout=round(x["views"] / max(u, 100), 1) if u is not None else None, url="https://youtu.be/" + x["id"])
    r = sorted((x for x in v[:50] if x["breakout"]), key=lambda x: -x["breakout"])
    return {"searched": qs, "found": len(v), "results": r[:j.get("limit", 20)]}


def channel(j, out):
    c = yt("channels", part="snippet,statistics", forHandle=j["handle"])[0]; s = c["statistics"]
    its = yt("playlistItems", part="contentDetails", playlistId="UU" + c["id"][2:], maxResults=30); v = vids([i["contentDetails"]["videoId"] for i in its])
    return {"title": c["snippet"]["title"], "since": c["snippet"]["publishedAt"][:10], "subscribers": int(s.get("subscriberCount") or 0), "views": int(s.get("viewCount") or 0), "videos": int(s.get("videoCount") or 0),
            "usual_views": st.median([x["views"] for x in v]) if v else None, "recent": v[:15]}


def ask(url, prompt):
    m, p = gem(WATCH, {"contents": [{"role": "user", "parts": [{"fileData": {"fileUri": url, "mimeType": "video/*"}}, {"text": prompt}]}]})
    return {"model": m, "text": "".join(x.get("text", "") for x in p)}


def transcript(j, out): return ask(j["url"], "Write down exactly what is spoken, in the language spoken, one line per sentence, each starting with its time as mm:ss. Add nothing else.")
def watch(j, out): return ask(j["url"], "In plain words: the first 3 seconds (picture, words on screen, spoken line), the structure with times, how often the picture changes, the ending, and which parts most likely made people keep watching. Say what you can't tell from the video.")


def ig(path, **q):
    r = requests.get(f"https://graph.facebook.com/v25.0/{path}", params={**q, "access_token": os.environ["IG_ACCESS_TOKEN"]}, timeout=30)
    if not r.ok:
        raise RuntimeError(f"Instagram {r.status_code}: " + r.json().get("error", {}).get("message", "")[:200])
    return r.json()


def instagram(j, out):
    o = {}
    for u in j["users"]:
        try:
            b = ig(os.environ["IG_USER_ID"], fields=f"business_discovery.username({u.lstrip('@')}){{username,followers_count,media_count,media.limit(30){{caption,like_count,comments_count,view_count,media_product_type,permalink,timestamp}}}}")["business_discovery"]
            m = [{"caption": (x.get("caption") or "")[:140], "views": x.get("view_count"), "likes": x.get("like_count"), "comments": x.get("comments_count"), "url": x.get("permalink"), "date": x["timestamp"][:10]} for x in b.get("media", {}).get("data", []) if x.get("media_product_type") == "REELS"]
            n = [x["views"] for x in m if x["views"]]; mid = st.median(n) if n else None
            for x in m: x["breakout"] = round(x["views"] / mid, 1) if mid and x["views"] else None
            o[u] = {"followers": b.get("followers_count"), "posts": b.get("media_count"), "usual_views": mid, "reels": m}
        except RuntimeError as e: o[u] = {"error": str(e)}
    return o


def mine(j, out):
    from autopilot.instagram import IG
    g = IG(os.environ["IG_USER_ID"], os.environ["IG_ACCESS_TOKEN"])
    d = ig(os.environ["IG_USER_ID"] + "/media", fields="id,caption,permalink,timestamp,media_product_type", limit=j.get("limit", 10))["data"]
    return [{"caption": (x.get("caption") or "")[:80], "url": x["permalink"], "posted": x["timestamp"], **g.insights(x["id"])} for x in d]


if __name__ == "__main__":
    bad = 0
    for n, j in enumerate(json.loads(sys.argv[1])):
        name = re.sub(r"[^\w-]", "", j.get("name") or f"{n}-{j['job']}"); t0 = time.time()
        try:
            r = {"voice": voice, "footage": footage, "commons": commons, "words": words, "breakouts": breakouts, "channel": channel, "transcript": transcript, "watch": watch, "instagram": instagram, "mine": mine}[j["job"]](j, OUT / name)
        except Exception as e:  # noqa: BLE001  one failed job must not lose the others
            r, bad = {"error": re.sub(r"(key|access_token)=[^&\s]+", r"\1=…", str(e))[:900]}, bad + 1
        (OUT / f"{name}.json").write_text(json.dumps({"job": j["job"], "took": round(time.time() - t0, 1), "result": r}, ensure_ascii=False, indent=1))
        print(name, "failed: " + r["error"][:200] if isinstance(r, dict) and "error" in r else "ok")
    sys.exit(1 if bad else 0)
