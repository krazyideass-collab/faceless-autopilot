#!/usr/bin/env python3
"""One-time Pinterest connection, phone-friendly (run from GitHub → Actions → "Ventures autopilot").

  1. Run the workflow with task = pinterest_auth_url. Open the link it prints, approve.
  2. Pinterest sends you to your redirect page; copy the `code=...` value from the address bar.
  3. Run the workflow with task = pinterest_auth and paste the code.
     The refresh token is saved straight into the PINTEREST_REFRESH_TOKEN secret (needs GH_PAT).
"""
from __future__ import annotations

import base64
import os
import sys
from urllib.parse import urlencode

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ventures.core import env, http, update_github_secret  # noqa: E402

SCOPES = "boards:read,boards:write,pins:read,pins:write,user_accounts:read"


def main():
    redirect = env("PINTEREST_REDIRECT_URI") or "https://hisaab-tools.netlify.app/"
    app_id, secret = env("PINTEREST_APP_ID"), env("PINTEREST_APP_SECRET")
    if not (app_id and secret):
        sys.exit("Add PINTEREST_APP_ID and PINTEREST_APP_SECRET secrets first.")
    code = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    if not code:
        print("Open this link, approve, then copy the code= value from the address bar:\n")
        print("https://www.pinterest.com/oauth/?" + urlencode({
            "client_id": app_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES}))
        return
    if "code=" in code:  # whole URL pasted
        code = code.split("code=", 1)[1].split("&", 1)[0]
    basic = base64.b64encode(f"{app_id}:{secret}".encode()).decode()
    r = http("POST", "https://api.pinterest.com/v5/oauth/token",
             headers={"Authorization": f"Basic {basic}",
                      "Content-Type": "application/x-www-form-urlencoded"},
             data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect})
    if r.status_code >= 400:
        sys.exit(f"Pinterest rejected the code ({r.status_code}): {r.text[:300]}")
    rt = r.json()["refresh_token"]
    print(f"::add-mask::{rt}")
    if update_github_secret("PINTEREST_REFRESH_TOKEN", rt):
        print("✅ Saved PINTEREST_REFRESH_TOKEN. Pinterest is connected.")
    else:
        sys.exit("Got the token but couldn't save it: add the GH_PAT secret (see SETUP-VENTURES.md) and retry "
                 "with a NEW code (codes work once).")


if __name__ == "__main__":
    main()
