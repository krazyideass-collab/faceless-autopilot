"""The competitor-study rules: structure check, scheduling, destinations, off switch. No network."""
import copy
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run
from autopilot import learnings, writer
from autopilot.config import for_platform, load_config
from autopilot.tracker import Tracker

IST = ZoneInfo("Asia/Kolkata")


def cfg(platform="hindi", on=True):
    c = for_platform(load_config(), platform)
    c["learnings"] = {**c["learnings"], "enabled": on,
                      "deep_short": {**c["learnings"]["deep_short"], "enabled": True}}
    return c


FMT = load_config()["learnings"]["deep_short"]["format"]


def deep_script():
    """370 words in the right order: question at 30, answer at 30%, twist at 65%."""
    def s(beat, n, text="shabd", end="."):
        return {"beat": beat, "narration": " ".join([text] * n) + end, "visual_query": "elevator shaft"}
    sc = [s("hook", 15, "8"), s("question", 15, "kyun", "?")]
    sc += [s("wrong_belief", 20) for _ in range(3)] + [s("villain", 20)]
    sc += [s("answer", 21) for _ in range(6)] + [s("twist", 18) for _ in range(3)]
    sc += [s("final", 21) for _ in range(3)] + [s("cta", 12)]
    return {"scenes": sc, "title": "t", "topic": "Lift cable safety"}


def test_good_structure_passes():
    assert learnings.structure_problems(deep_script(), {**FMT, "min_scenes": 18}) == []


@pytest.mark.parametrize("change,expect", [
    (lambda s: s["scenes"].pop(-1), "missing beats: cta"),
    (lambda s: s["scenes"][0].update(narration="Namaste " + "shabd " * 14 + "."), "no number"),
    (lambda s: s["scenes"][1].update(narration="shabd " * 15 + "."), "asks nothing"),
    (lambda s: s["scenes"][-1].update(narration="toh agli baar jab socho ge ki"), "cut off"),
    (lambda s: s["scenes"].insert(2, s["scenes"].pop(12)), "out of order"),
    (lambda s: [x.update(narration="ek do.") for x in s["scenes"] if x["beat"] == "answer"], "words, needs"),
])
def test_bad_structure_is_named(change, expect):
    s = deep_script()
    change(s)
    assert expect in "; ".join(learnings.structure_problems(s, {**FMT, "min_scenes": 10}))


def test_early_answer_is_rejected():
    s = deep_script()
    s["scenes"][2:6] = [{"beat": "wrong_belief", "narration": "ek do teen."}, {"beat": "villain", "narration": "pressure."}]
    assert "answer starts at" in "; ".join(learnings.structure_problems(s, {**FMT, "min_scenes": 5}))


def at(h, m=0):
    return datetime.now(IST).replace(hour=h, minute=m)


def test_one_deep_short_a_day_in_the_evening(tmp_path):
    c, tr = cfg(), Tracker(str(tmp_path))
    tr.platform = "hindi"
    assert not learnings.deep_due(c, tr, at(11))
    assert learnings.deep_due(c, tr, at(16, 45))
    pid = tr.new_post(kind="short", format="hi_gehra")
    tr.update(pid, status="posted")
    now = datetime.now(IST).replace(hour=23, minute=59)
    assert not learnings.deep_due(c, tr, now)


def test_only_the_hindi_engine_and_only_when_on(tmp_path):
    tr = Tracker(str(tmp_path))
    assert not learnings.deep_due(cfg("english"), tr, at(20))
    assert not learnings.deep_due(cfg(on=False), tr, at(20))


def test_deep_is_off_by_default_and_needs_approval(tmp_path):
    c = for_platform(load_config(), "hindi")
    assert not learnings.deep_due(c, Tracker(str(tmp_path)), at(20))
    assert "deep" in c["approval"]["kinds"]


def test_deep_config_stays_under_shorts_limit_and_off_instagram():
    c = learnings.deep_config(cfg())
    assert c.render.max_short_seconds <= 175
    assert c.publish.youtube and not c.publish.instagram and not c.publish.facebook
    assert cfg().render.max_short_seconds == 34          # the other Hindi Shorts are untouched


def test_off_switch_restores_the_old_prompts():
    for p in ("hindi", "english"):
        assert learnings.prompt_block(cfg(p, on=False)) == "" == learnings.prompt_block(cfg(p, on=False), "long")
        assert "COMPETITOR LESSONS" in learnings.prompt_block(cfg(p))
        assert "COMPETITOR LESSONS" in learnings.prompt_block(cfg(p), "long")


def test_used_briefs_are_skipped_and_facts_are_guarded():
    data = learnings.load(cfg())
    b = learnings.next_brief(data, [])
    assert learnings.next_brief(data, [{"topic": "x", "script": {"brief_id": b["id"]}}])["id"] != b["id"]
    assert learnings.next_brief(data, [{"script": {"brief_id": x["id"]}} for x in data["deep_briefs"]]) is None
    sc = {"scenes": [{"narration": "Lagbhag 45% aur 9.8 aur 2000 kilo."}], "title": "8 rassi"}
    assert learnings.stray_numbers(sc, b) == ["2000"]


@pytest.mark.parametrize("last,ends", [
    ("Kyunki wahi emergency brake hai jo...", "Teesri line."),
    ("Yeh sach hai doston suno. Toh agli baar jab socho ge ki", "suno."),
    ("Poori line hai.", "Poori line hai."),
])
def test_unfinished_last_line_is_removed(last, ends):
    s = {"scenes": [{"narration": x} for x in ("Ek line.", "Doosri line.", "Teesri line.", last)]}
    assert learnings.clean_ending(cfg(), s)["scenes"][-1]["narration"].endswith(ends)
    assert learnings.clean_ending(cfg(on=False), s) == s
    part1 = {**s, "series_part": 1}
    assert learnings.clean_ending(cfg(), part1) == part1


class FakeCtx:
    demo = dry = False

    def __init__(self, c, tr):
        self.cfg, self.tracker = c, tr

    def llm(self):
        return None


@pytest.mark.parametrize("platform,on,ig", [("hindi", True, True), ("english", True, False), ("english", False, True)])
def test_destinations(platform, on, ig, tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(run, "_deep_script", lambda ctx, preset: None)
    monkeypatch.setattr(run, "_make_short", lambda ctx, *a: seen.update(copy.deepcopy(dict(ctx.cfg["publish"]))))
    c = cfg(platform, on)
    ctx = FakeCtx(c, Tracker(str(tmp_path)))
    run.make_short(ctx, [], 0)
    assert seen["instagram"] is ig and seen["youtube"] is True
    assert ctx.cfg is c and c["publish"]["instagram"] is True       # the shared config is not changed


def test_failed_deep_script_falls_back_to_a_normal_short(tmp_path, monkeypatch):
    monkeypatch.setattr(learnings, "deep_due", lambda *a: True)
    monkeypatch.setattr(learnings, "write_deep", lambda *a: (_ for _ in ()).throw(RuntimeError("no")))
    assert run._deep_script(FakeCtx(cfg(), Tracker(str(tmp_path))), None) is None


def test_write_deep_retries_until_the_structure_is_right(monkeypatch):
    import json
    good = {**deep_script(), "description": "d", "tags": ["t"], "instagram_caption": "c"}
    good["scenes"] = [dict(s) for s in good["scenes"]]
    bad = {**good, "scenes": good["scenes"][:-1]}
    monkeypatch.setitem(FMT, "min_scenes", 18)
    monkeypatch.setattr(writer, "language_ok", lambda *a: True)
    answers = [bad, good, good]
    asked = []

    class L:
        def complete(self, system, prompt, *a):
            asked.append(prompt)
            return json.dumps(answers.pop(0))
    out = learnings.write_deep(cfg(), L(), [], [])
    assert out["format"] == "hi_gehra" and len(asked) == 3
    assert "missing beats: cta" in asked[1]


def test_loop_instruction_is_gone_only_when_on():
    for text in (writer.PROMPT, writer.POLISH):
        assert "loop" in text.split("Never trail off")[0]
        new = writer._whole_ending(cfg(), text)
        assert "Never trail off" in new and "rewatches are gold" not in new and "must loop smoothly" not in new
        assert writer._whole_ending(cfg(on=False), text) == text
