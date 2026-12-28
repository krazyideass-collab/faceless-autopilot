# Vendored: hookscore.py

- `hookscore.py` comes from github.com/Jakeschincariol/instagram-agent-skill, commit d03c56b,
  file `skills/ig-reel/hookscore.py`, MIT license (`LICENSE-hookscore`, copyright Jake Schincariol).
- Changed here: Hinglish (Roman-script Hindi) support. `hinglish.json` holds the extra word lists;
  `hookscore.py` loads it, accepts ₹ as money, and adds two Hinglish dealbreakers (video preamble,
  greeting) and Hinglish weak openers. English hooks score exactly as upstream.
- Delete `hinglish.json` and the scorer is English-only again.
- Pure local Python: no network, no keys.
