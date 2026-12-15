#!/usr/bin/env python3
"""One-time YouTube authorisation. Run on your own computer:

    python tools/youtube_auth.py --client-id XXX --client-secret YYY

A browser opens → sign in with the channel's Google account → allow.
It prints YT_REFRESH_TOKEN — store it as a GitHub secret (and in .env for local runs).
"""
import argparse
import http.server
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from autopilot.youtube import SCOPES, TOKEN_URL  # noqa: E402

PORT = 8765
REDIRECT = f"http://127.0.0.1:{PORT}/"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--client-id", required=True)
    ap.add_argument("--client-secret", required=True)
    a = ap.parse_args()
    state = secrets.token_urlsafe(16)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": a.client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state})
    result = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            result.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h2>Done - you can close this tab and return to the terminal.</h2>")

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    print("Opening browser. If it doesn't open, visit:\n", url)
    webbrowser.open(url)
    while "code" not in result and "error" not in result:
        threading.Event().wait(0.5)
    if result.get("state") != state or "code" not in result:
        sys.exit(f"Authorisation failed: {result}")
    r = requests.post(TOKEN_URL, data={"code": result["code"], "client_id": a.client_id,
                                       "client_secret": a.client_secret,
                                       "redirect_uri": REDIRECT, "grant_type": "authorization_code"})
    r.raise_for_status()
    tok = r.json()
    if "refresh_token" not in tok:
        sys.exit("No refresh token returned — remove the app at myaccount.google.com/permissions and retry.")
    print("\nYT_REFRESH_TOKEN=" + tok["refresh_token"])


if __name__ == "__main__":
    main()
