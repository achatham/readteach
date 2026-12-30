#!/usr/bin/env python3
"""Manage Firebase Auth authorized domains for the readquest-294 project.

Firebase seeds authorizedDomains with localhost and the two *.firebaseapp.com /
*.web.app names only, so Google sign-in from a custom domain (e.g.
app.example.com) fails with auth/unauthorized-domain until added here.

The config does not exist until Firebase Auth has been turned on once in the
console:
  https://console.firebase.google.com/project/readquest-294/authentication/providers

Credentials come from the firebase CLI's stored login
(~/.config/configstore/firebase-tools.json) or GOOGLE_OAUTH_ACCESS_TOKEN.

Usage:
    ./tools/authdomain.py --domain app.example.com                  # check domain
    ./tools/authdomain.py --account you@example.com --domain app.example.com --apply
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

DEFAULT_PROJECT = os.environ.get("FIREBASE_PROJECT_ID", "readquest-294")
DEFAULT_ACCOUNT = os.environ.get("GOOGLE_ACCOUNT", "").strip()
DEFAULT_DOMAIN = os.environ.get("READTEACH_AUTH_DOMAIN", "").strip()
CONFIGSTORE = os.path.expanduser("~/.config/configstore/firebase-tools.json")
# Public OAuth client ID of firebase-tools CLI; supply matching secret via
# FIREBASE_CLI_CLIENT_SECRET only when refreshing an expired token directly.
CLIENT_ID = "563584335869-fgrhgmd47bqnekij5i8b5pr03ho849e6.apps.googleusercontent.com"


def _select_account_tokens(cfg: dict, account: str | None) -> dict:
    if not account:
        return cfg.get("tokens") or {}
    target = account.strip().lower()
    primary_email = str((cfg.get("user") or {}).get("email") or "").strip().lower()
    if primary_email == target:
        return cfg.get("tokens") or {}
    for entry in cfg.get("additionalAccounts") or []:
        email = str((entry.get("user") or {}).get("email") or "").strip().lower()
        if email == target:
            return entry.get("tokens") or {}
    sys.exit(
        f"Account {account!r} not found in {CONFIGSTORE}. "
        f"Run `npx firebase-tools login:add` or pass --account with a logged-in email."
    )


def get_access_token(account: str | None = None) -> str:
    env_tok = os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok

    if not os.path.exists(CONFIGSTORE):
        sys.exit(
            f"Missing {CONFIGSTORE}. Run `npx firebase-tools login` or set GOOGLE_OAUTH_ACCESS_TOKEN."
        )

    with open(CONFIGSTORE, encoding="utf-8") as fh:
        cfg = json.load(fh)
    tokens = _select_account_tokens(cfg, account)

    access_token = str(tokens.get("access_token") or "")
    expires_at_ms = float(tokens.get("expires_at") or 0)
    if access_token and (expires_at_ms - time.time() * 1000) > 60_000:
        return access_token

    client_secret = os.environ.get("FIREBASE_CLI_CLIENT_SECRET", "").strip()
    refresh_token = str(tokens.get("refresh_token") or "")
    if not client_secret or not refresh_token:
        acct_flag = f" --account {account}" if account else ""
        sys.exit(
            "Stored firebase-tools access_token is expired. Refresh it by running "
            f"`npx firebase-tools projects:list{acct_flag}` (or set FIREBASE_CLI_CLIENT_SECRET)."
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


def call(url: str, tok: str, project: str, payload: dict | None = None, method: str = "GET") -> dict:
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
                f"  https://console.firebase.google.com/project/{project}/authentication/providers\n"
                "then re-run this script with --apply."
            )
        sys.exit(f"HTTP {exc.code}: {body[:400]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect or update Firebase Auth authorizedDomains.")
    parser.add_argument("--project", default=DEFAULT_PROJECT, help=f"Firebase project ID (default: {DEFAULT_PROJECT})")
    parser.add_argument(
        "--account",
        default=DEFAULT_ACCOUNT or None,
        help="Firebase CLI account email to authenticate as (or set GOOGLE_ACCOUNT)",
    )
    parser.add_argument(
        "--domain",
        default=DEFAULT_DOMAIN or None,
        help="Domain to authorize (or set READTEACH_AUTH_DOMAIN)",
    )
    parser.add_argument("--apply", action="store_true", help="Patch authorizedDomains if missing")
    args = parser.parse_args()

    base = f"https://identitytoolkit.googleapis.com/admin/v2/projects/{args.project}/config"
    tok = get_access_token(args.account)
    cfg = call(base, tok, args.project)
    domains = list(cfg.get("authorizedDomains", []))
    print("current:", ", ".join(domains) or "(none)")

    if not args.domain:
        if args.apply:
            sys.exit("--domain (or READTEACH_AUTH_DOMAIN) is required with --apply.")
        return

    if args.domain in domains:
        print(f"{args.domain} is already authorized.")
        return
    if not args.apply:
        print(f"{args.domain} is MISSING. Re-run with --apply to add it.")
        return

    updated = call(
        f"{base}?updateMask=authorizedDomains",
        tok,
        args.project,
        {"authorizedDomains": domains + [args.domain]},
        method="PATCH",
    )
    print("now:", ", ".join(updated.get("authorizedDomains", [])))


if __name__ == "__main__":
    main()
