#!/usr/bin/env python3
"""Manage Firebase Auth authorized domains for the readteach-294 project.

Firebase seeds authorizedDomains with localhost and the two *.firebaseapp.com /
*.web.app names only, so Google sign-in from a custom domain (e.g.
read.294page.net) fails with auth/unauthorized-domain until added here.

The config does not exist until Firebase Auth has been turned on once in the
console:
  https://console.firebase.google.com/project/readteach-294/authentication/providers

Credentials come from the firebase CLI's stored login
(~/.config/configstore/firebase-tools.json) or GOOGLE_OAUTH_ACCESS_TOKEN.

Usage:
    ./tools/authdomain.py                          # show current authorized domains
    ./tools/authdomain.py --apply                  # add read.294page.net
    ./tools/authdomain.py --domain example.com --apply
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PROJECT = "readteach-294"
DEFAULT_DOMAIN = "read.294page.net"
CONFIGSTORE = os.path.expanduser("~/.config/configstore/firebase-tools.json")
# Public OAuth client ID of firebase-tools CLI; supply matching secret via
# FIREBASE_CLI_CLIENT_SECRET only when refreshing an expired token directly.
CLIENT_ID = "563584335869-fgrhgmd47bqnekij5i8b5pr03ho849e6.apps.googleusercontent.com"
BASE = f"https://identitytoolkit.googleapis.com/admin/v2/projects/{PROJECT}/config"


def get_access_token() -> str:
    env_tok = os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok

    if not os.path.exists(CONFIGSTORE):
        sys.exit(
            f"Missing {CONFIGSTORE}. Run `npx firebase-tools login` or set GOOGLE_OAUTH_ACCESS_TOKEN."
        )

    with open(CONFIGSTORE, encoding="utf-8") as fh:
        tokens = json.load(fh).get("tokens", {})

    access_token = str(tokens.get("access_token") or "")
    expires_at_ms = float(tokens.get("expires_at") or 0)
    if access_token and (expires_at_ms - time.time() * 1000) > 60_000:
        return access_token

    client_secret = os.environ.get("FIREBASE_CLI_CLIENT_SECRET", "").strip()
    refresh_token = str(tokens.get("refresh_token") or "")
    if not client_secret or not refresh_token:
        sys.exit(
            "Stored firebase-tools access_token is expired. Refresh it by running "
            "`npx firebase-tools projects:list` (or set FIREBASE_CLI_CLIENT_SECRET)."
        )

    body = urllib.parse.urlencode(
        {
            "client_id": CLIENT_ID,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode()
    with urllib.request.urlopen("https://oauth2.googleapis.com/token", body) as resp:
        return str(json.load(resp)["access_token"])


def call(url: str, tok: str, payload: dict | None = None, method: str = "GET") -> dict:
    req = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        if "CONFIGURATION_NOT_FOUND" in body:
            sys.exit(
                "Firebase Auth has not been initialized for this project yet.\n"
                "Enable Google sign-in once in the Firebase Console:\n"
                f"  https://console.firebase.google.com/project/{PROJECT}/authentication/providers\n"
                "then re-run this script with --apply."
            )
        sys.exit(f"HTTP {exc.code}: {body[:400]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect or update Firebase Auth authorizedDomains.")
    parser.add_argument("--domain", default=DEFAULT_DOMAIN, help=f"Domain to authorize (default: {DEFAULT_DOMAIN})")
    parser.add_argument("--apply", action="store_true", help="Patch authorizedDomains if missing")
    args = parser.parse_args()

    tok = get_access_token()
    cfg = call(BASE, tok)
    domains = list(cfg.get("authorizedDomains", []))
    print("current:", ", ".join(domains) or "(none)")

    if args.domain in domains:
        print(f"{args.domain} is already authorized.")
        return
    if not args.apply:
        print(f"{args.domain} is MISSING. Re-run with --apply to add it.")
        return

    updated = call(
        f"{BASE}?updateMask=authorizedDomains",
        tok,
        {"authorizedDomains": domains + [args.domain]},
        method="PATCH",
    )
    print("now:", ", ".join(updated.get("authorizedDomains", [])))


if __name__ == "__main__":
    main()
