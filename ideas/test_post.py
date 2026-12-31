"""python -m ideas.test_post"""
import datetime as dt
from ideas.post import pick, publish, teaser
D = dt.date(2026, 12, 26); P = lambda s, d: {"slug": s, "date": d, "reel": True, "tested": "2026-12-25", "on_sale": "2026-12-26", "caption": "Hook\nmore"}
assert pick([P("bbb", "2026-12-26"), P("aaa", "2026-12-25")], {}, D)["slug"] == "aaa"
assert pick([{**P("aaa", "2026-12-26"), "reel": False}], {}, D) is None   # pictures only: the owner wants reels
for t in (None, "", True, "no"): assert pick([{**P("aaa", "2026-12-26"), "tested": t}], {}, D) is None   # no real test, no reel
assert pick([{k: v for k, v in P("aaa", "2026-12-26").items() if k != "tested"}], {}, D) is None
for t in (None, "", True, "no"): assert pick([{**P("aaa", "2026-12-26"), "on_sale": t}], {}, D) is None   # no yes to sell it, no reel
assert pick([P("aaa", "2026-12-27")], {}, D) is None and pick([P("aaa", "2026-12-20")], {}, D) is None and pick([P("../x", "2026-12-26")], {}, D) is None
assert pick([P("aaa", "2026-12-26")], {"aaa": {"date": "2026-12-25"}}, D) is None and pick([P("aaa", "2026-12-26")], {"zzz": {"date": "2026-12-26"}}, D) is None
class R(dict):
    content = b"video"
    def raise_for_status(s): pass
class H:
    def __init__(s, recent=()): s.recent, s.urls = recent, []
    def get(s, u, params=None, timeout=0): s.urls.append(u); return R(data=list(s.recent))
class G:
    base, uid, token = "b", "7", "t"; _check = staticmethod(lambda r, w: r)
    def __init__(s): s.sent = []
    def publish_reel(s, f, caption): s.sent.append((f.read_bytes(), caption)); return {"id": "5", "url": "link"}
h, g = H(), G(); assert publish(g, P("aaa", "x"), h) == {"id": "5", "url": "link"} and g.sent == [(b"video", "Hook\nmore")] and h.urls[-1].endswith("/ig/aaa/reel.mp4")
h, g = H([{"id": "9", "caption": "Hook\nx", "permalink": "p"}]), G(); assert publish(g, P("aaa", "x"), h)["id"] == "9" and not g.sent
T = [{"slug": "aaa-teaser", "approved": "2026-12-31", "caption": "x"}, {"slug": "bbb-teaser", "approved": "", "caption": "x"}]
assert teaser(T, {}, "aaa-teaser")["caption"] == "x"
for s, st in (("bbb-teaser", {}), ("ccc", {}), ("aaa-teaser", {"aaa-teaser": {"url": "u"}})):   # no yes, unknown, already posted
    try: teaser(T, st, s); raise AssertionError(s)
    except SystemExit: pass
print("ideas poster: all checks passed")
