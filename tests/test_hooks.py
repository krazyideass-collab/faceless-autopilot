"""python -m pytest tests -q  (no network, no keys)"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autopilot import hooks
from autopilot.config import for_platform, load_config


def sc(*lines):
    return {"topic": "t", "scenes": [{"narration": x} for x in lines]}


class FakeLLM:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), 0

    def complete(self, system, prompt, max_tokens=0, temperature=0):
        self.calls += 1
        return json.dumps({"hooks": self.answers.pop(0)})


def test_split_hook():
    assert hooks.split_hook(sc("Bees can count. They really can.", "x")) == ("Bees can count. They really can.", "")
    assert hooks.split_hook(sc("This bee can count to four, honestly. Then it gets weird.", "x"))[0] == \
        "This bee can count to four, honestly."
    assert hooks.split_hook(sc("Barn owls hunt in dead silence,", "but ..."))[0] == "Barn owls hunt in dead silence,"


def test_not_scored():
    assert hooks.score("यह मधुमक्खी गिनती कर सकती है", "hinglish") is None
    assert hooks.score("Bees count", "gu") is None


def test_weak_hook_rewritten_and_better_kept():
    cfg = for_platform(load_config(), "hindi")
    s = sc("Seagulls samandar ka khara paani gatagat pee jaate hain!", "Unki aankh ke upar ek gland hai.")
    llm = FakeLLM([["Tum khara paani piyoge toh bimaar, seagull 2 litre pee jaata hai"]])
    hooks.improve(cfg, llm, s)
    hc = s["hook_check"]
    assert hc["verdict"] == "WEAK" and hc["new_score"] > hc["score"]
    assert s["scenes"][0]["narration"].startswith(hc["new_hook"])
    assert s["scenes"][1]["narration"] == "Unki aankh ke upar ek gland hai."


def test_no_better_hook_keeps_original():
    cfg = for_platform(load_config(), "english")
    s = sc("Barn owls hunt in dead silence,", "but there's a catch.")
    hooks.improve(cfg, FakeLLM([["Owls are nice birds"], ["Owls are birds"]]), s)
    assert s["scenes"][0]["narration"] == "Barn owls hunt in dead silence,"
    assert "new_hook" not in s["hook_check"]


def test_run_on_hook_capitalises_next_scene():
    s = sc("Barn owls hunt in dead silence,", "but there's a catch.")
    hooks.set_hook(s, "Your ears can't hear a barn owl at 1 metre.")
    assert s["scenes"][1]["narration"] == "But there's a catch."


def test_strong_hook_left_alone():
    cfg = for_platform(load_config(), "hindi")
    s = sc("Aapka EMI 5 saal zyada chal raha hai, aur bank nahi batayega.", "x")
    llm = FakeLLM([])
    hooks.improve(cfg, llm, s)
    assert llm.calls == 0 and s["hook_check"]["verdict"] == "STRONG"
