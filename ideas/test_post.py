"""python -m ideas.test_post"""
import datetime as dt
from ideas.post import pick, publish
D = dt.date(2026, 12, 26); P = lambda s, d: {"slug": s, "date": d, "slides": 3, "caption": "Hook\nmore"}
assert pick([P("bbb", "2026-12-26"), P("aaa", "2026-12-25")], {}, D)["slug"] == "aaa"
assert pick([P("aaa", "2026-12-27")], {}, D) is None and pick([P("aaa", "2026-12-20")], {}, D) is None and pick([P("../x", "2026-12-26")], {}, D) is None
assert pick([P("aaa", "2026-12-26")], {"aaa": {"date": "2026-12-25"}}, D) is None and pick([P("aaa", "2026-12-26")], {"zzz": {"date": "2026-12-26"}}, D) is None
class H:
    def __init__(s, recent=(), status="FINISHED"): s.recent, s.status, s.sent = recent, status, []
    def get(s, u, params, timeout): return {"data": list(s.recent)} if u.endswith("/7/media") else {"status_code": s.status, "permalink": "link"}
    def post(s, u, data, timeout): s.sent.append((u.rsplit("/", 1)[1], data)); return {"id": f"i{len(s.sent)}"}
class G: base, uid, token = "b", "7", "t"; _check = staticmethod(lambda r, w: r)
h = H(); assert publish(G, P("aaa", "x"), h, lambda s: 0) == {"id": "i5", "url": "link"}
assert h.sent[3][1]["children"] == "i1,i2,i3" and h.sent[4] == ("media_publish", {"creation_id": "i4", "access_token": "t"})
h = H([{"id": "9", "caption": "Hook\nx", "permalink": "p"}]); assert publish(G, P("aaa", "x"), h)["id"] == "9" and not h.sent
h = H(status="ERROR")
try: publish(G, P("aaa", "x"), h, lambda s: 0); assert 0
except RuntimeError: assert all(k != "media_publish" for k, _ in h.sent)
print("ideas poster: all checks passed")
