"""Repeat checker: stops a new Short/Reel about a subject we already posted.

Asking the AI not to repeat itself was not enough (bats, garlic, quicksand, barn owls, vanilla and the
colossal squid all went out twice in one week), so every new script is compared in code with
everything already published by every engine: English and Hindi share one Instagram and Facebook page.

A script is a repeat when its subject matches an earlier post, or when its wording does.
Part 2 of a two-part story is the only allowed exception (it never comes through this check).
"""
from __future__ import annotations

import json
import re

# words that say nothing about WHICH subject a video covers
GENERIC = set("""
a an and are at be before but by can do does for from has have how in into is it its more most no not of off on
or our out own so than that the their them they this to truth up vs very was what when where which who
why will with without you your if would could ever never every any other all only just really actually
science scientific physics biology biological chemistry mechanic mechanics mechanism engineering
technology fact facts myth myths busted secret secrets surprising amazing hidden real explained story
mystery reason way ways thing things world part inside behind making made make work works working
process system type kind effect effects power speed size time year years day new old big small
grow grows growing growth production farming harvesting structure function design formation
pressure survival survive survives regeneration regrow ring rings water heat cold speed trait defense
sleep flight flying eye eyes size weight color colour sound light composition expansion pregnancy
animal animals plant plants human body bodies nature natural life living india indian
""".split())
HINGLISH = set("""
hai hain ka ki ke ko nahi nahin kya toh to mein me aur ye yeh woh wo jo se tha thi the hota hoti hote karo kar
karta karte karti tum aap apna apni apne bhi sirf ek bahut kyun kaise agar socho yaar matlab lekin par hi
jab tab ab isse isme iska iski iske inka inke inki unka unke unki tumhara tumhari tumhare tumhe tumhein kabhi
raha rahe rahi jata jati jaate jaati jaata hua hue hui gaya gaye gayi aise aisa aisi itna itne itni phir
bas bina baad andar sach asli wala wale wali koi kuch sab bata batao bhejo comment share dost ha na yes
liye tak pe pata hoga hogi dekho deta deti dete leta leti lete le de ho wahi iss is us khud log chahiye
sakte sakta sakti har saare poora poore puri seedha seedhe alag jaise jaisa waqt chhota chota bada bade
""".split())
WORDING_LIMIT = 0.32     # share of meaningful words; unrelated past scripts reach 0.28 at most
_ALIAS = {"lahsun": "garlic", "adrak": "ginger", "chamakadad": "bat", "daldal": "quicksand",
          "ulloo": "owl", "ullu": "owl", "makhana": "foxnut", "kaju": "cashew", "ganna": "sugarcane",
          "ganne": "sugarcane", "chai": "tea", "shehad": "honey", "shahad": "honey", "cooker": "cooker",
          "patri": "rail", "patriyan": "rail", "railway": "rail", "chinti": "ant", "chintiyan": "ant"}


def _stem(w: str) -> str:
    w = _ALIAS.get(w, w)
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    return _ALIAS.get(w, w)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z\u0900-\u097f]+", (text or "").lower().replace("'s", "").replace("’s", ""))


def subject(text: str) -> set[str]:
    return {s for w in _words(text) if w not in GENERIC and w not in HINGLISH and len(w) > 2
            for s in [_stem(w)] if s not in GENERIC}


def wording(script: dict) -> set[str]:
    text = " ".join(s.get("narration", "") for s in script.get("scenes") or [])
    return {_stem(w) for w in _words(text) if w not in GENERIC and w not in HINGLISH and len(w) > 2}


def _share(a: set, b: set) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def repeat_of(script: dict, posted: list[dict]) -> tuple[dict, str] | None:
    """(earlier post, reason) when `script` repeats something in `posted`, else None.
    `posted` rows: {"id", "topic", "title", "script": {...}}."""
    topic, look = subject(script.get("topic", "")), subject(script.get("visual_topic", ""))
    said = wording(script)
    for p in posted:
        old = p.get("script") or {}
        old_topic, old_look = subject(p.get("topic") or ""), subject(old.get("visual_topic", ""))
        if _share(topic, old_topic) >= 0.5:
            return p, "same subject"
        # different label, same thing on screen, and the label names it too
        if look and look == old_look and (look & (old_topic | subject(p.get("title") or ""))):
            return p, "same subject on screen"
        old_said = wording(old)
        if min(len(said), len(old_said)) >= 12 and _share(said, old_said) >= WORDING_LIMIT:
            return p, "same lines"
    return None


def load_posted(tracker, limit: int = 1000) -> list[dict]:
    """Everything live on any of our accounts, newest first (all engines, both languages)."""
    out = []
    for r in tracker.db.execute(
            "SELECT id, topic, title, script_json FROM posts WHERE kind IN ('short','long') AND topic IS NOT NULL "
            "AND (status IN ('posted','partial') OR yt_id IS NOT NULL OR ig_id IS NOT NULL OR fb_id IS NOT NULL) "
            "AND status != 'removed' ORDER BY id DESC LIMIT ?", (limit,)):
        try:
            script = json.loads(r["script_json"] or "{}")
        except ValueError:
            script = {}
        out.append({"id": r["id"], "topic": r["topic"], "title": r["title"], "script": script})
    return out
