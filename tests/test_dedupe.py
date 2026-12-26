"""python -m pytest tests -q  (no network, no keys)"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autopilot import dedupe, writer
from autopilot.config import for_platform, load_config
from autopilot.tracker import Tracker


def sc(topic, look, said):
    return {"topic": topic, "visual_topic": look, "title": topic, "description": "d", "tags": ["t"],
            "instagram_caption": "c", "scenes": [{"narration": s, "visual_query": look} for s in said]}


BAT = sc("Bat Sleep Physics", "bat", ["Chamakadad marne ke baad bhi latke rehte hain", "Tendons panjo ko lock kar deta hai",
                                      "Isi wajah se grip khulti nahi hai"])
POSTED = [{"id": 82, "topic": "Bat Sleep Physics", "title": "Chamakadad", "script": BAT}]


@pytest.mark.parametrize("topic", ["Bat Sleep Physics", "How bats sleep upside down", "Chamakadad ulte kyun latakte hain"])
def test_same_subject(topic):
    assert dedupe.repeat_of(sc(topic, "bat", ["a b c"]), POSTED)


@pytest.mark.parametrize("a,b", [("Pressure Cooker Science", "how underwater tunnels withstand water pressure"),
                                 ("Bathtub Ring Science", "Saturn rings composition"),
                                 ("Tardigrade survival mechanics", "The barking deer's hidden survival trait"),
                                 ("Axolotl regeneration science", "Human Liver Regeneration")])
def test_different_subjects_pass(a, b):
    assert not dedupe.repeat_of({"topic": a}, [{"id": 1, "topic": b, "title": b, "script": {}}])


def test_same_lines_under_a_new_label():
    lines = ["Tendons vajan panjo automatically lock grip gravity muscles energy latakna girte zinda mechanical tala chaabi"]
    old = [{"id": 1, "topic": "Alpha", "title": "Alpha", "script": sc("Alpha", "x", lines)}]
    assert dedupe.repeat_of(sc("Beta", "y", lines), old)[1] == "same lines"


class LLM:
    provider = "fake"

    def __init__(self, scripts):
        self.scripts, self.prompts = list(scripts), []

    def complete(self, system, prompt, *a):
        self.prompts.append(prompt)
        return json.dumps(self.scripts.pop(0) if len(self.scripts) > 1 else self.scripts[0])


def cfg():
    c = for_platform(load_config(), "hindi")
    c["llm"]["polish_pass"] = False
    return c


def test_writer_rejects_the_repeat_and_uses_the_next_idea():
    new = sc("Octopus camouflage", "octopus", ["Octopus ek second mein gayab ho jata hai", "Iski skin mein color cells hote hain",
                                               "Yeh sab dimag se nahi karta hai"])
    llm, c = LLM([BAT, new]), cfg()
    out = writer.write_script(c, llm, c.formats[0], [], ["Bat Sleep Physics"], posted=POSTED)
    assert out["topic"] == "Octopus camouflage"
    assert "REJECTED" in llm.prompts[1]


def test_nothing_is_made_when_every_idea_repeats():
    llm, c = LLM([BAT]), cfg()
    with pytest.raises(RuntimeError):
        writer.write_script(c, llm, c.formats[0], [], [], posted=POSTED)
    assert len(llm.prompts) == 6


def test_real_repeats_from_the_tracker():
    posted = dedupe.load_posted(Tracker("data"))
    by = {p["id"]: p for p in posted}
    for new, old in ((92, 82), (89, 66), (84, 71), (78, 62), (60, 33), (50, 34), (51, 25), (39, 38)):
        s = dict(by[new]["script"], topic=by[new]["topic"])
        assert dedupe.repeat_of(s, [by[old]]), (new, old)
