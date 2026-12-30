import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autopilot import writer
from autopilot.config import for_platform, load_config

C = for_platform(load_config(), "hindi")


class LLM:
    def __init__(self, *a): self.a, self.n = list(a), 0
    def complete(self, *x):
        self.n += 1
        return self.a.pop(0)


def script(*lines): return {"scenes": [{"narration": x} for x in lines]}


def test_complete_line_is_left_alone():
    llm = LLM()
    s = writer.finish_last_line(C, llm, script("A b c.", "Yeh sach hai."))
    assert llm.n == 0 and s["scenes"][-1]["narration"] == "Yeh sach hai."


def test_half_line_is_completed():
    s = writer.finish_last_line(C, LLM(json.dumps({"line": "Hum bas qudrat ko push karte hain."})),
                                script("A b c.", "Hum bas qudrat ko push karte hain, aur asmaan mein"))
    assert s["scenes"][-1]["narration"] == "Hum bas qudrat ko push karte hain."


def test_ai_fails_then_cut_back_to_the_last_full_sentence():
    s = writer.finish_last_line(C, LLM("nonsense", '{"line": "still half because"}'),
                                script("A b c.", "Yeh kaam karta hai. Kyunki jab bas ek"))
    assert s["scenes"][-1]["narration"] == "Yeh kaam karta hai."


def test_ai_fails_then_half_scene_is_dropped():
    s = writer.finish_last_line(C, LLM("x", "x"), script("A b.", "C d.", "E f.", "G h.", "because"))
    assert len(s["scenes"]) == 4
