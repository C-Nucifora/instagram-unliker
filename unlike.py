#!/usr/bin/env python3
"""
Systematically unlike all of your Instagram likes.

Setup:
    pip install instagrapi
    export IG_USERNAME=your_username
    export IG_PASSWORD=your_password

Usage:
    python unlike.py              # process all likes
    python unlike.py --dry-run    # list likes without unliking
    python unlike.py --limit 50   # only unlike 50 posts this run

Notes:
  - Instagram aggressively rate-limits unlike actions. The script sleeps
    between calls and pauses longer every batch to stay under the radar.
  - Session credentials are cached in session.json so 2FA / checkpoint
    challenges only need to be solved once.
  - State is persisted in unliked.json so re-runs skip already-processed
    media even if Instagram's liked-feed pagination shifts.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

from instagrapi import Client
from instagrapi.exceptions import (
    ClientError,
    LoginRequired,
    PleaseWaitFewMinutes,
    RateLimitError,
    TwoFactorRequired,
)
from instagrapi.extractors import extract_media_v1

ROOT = Path(__file__).resolve().parent
SESSION_FILE = ROOT / "session.json"
STATE_FILE = ROOT / "unliked.json"

# Pacing — tune down if you start getting "please wait a few minutes".
MIN_DELAY = 4.0
MAX_DELAY = 9.0
BATCH_SIZE = 25
BATCH_PAUSE = (60, 120)  # long pause between batches (seconds)


def _login_with_2fa(cl: Client, username: str, password: str) -> None:
    try:
        cl.login(username, password)
    except TwoFactorRequired:
        code = os.environ.get("IG_2FA_CODE") or input("2FA code: ").strip()
        cl.login(username, password, verification_code=code)


def login(username: str, password: str) -> Client:
    cl = Client()
    if SESSION_FILE.exists():
        try:
            cl.load_settings(SESSION_FILE)
            _login_with_2fa(cl, username, password)
            cl.get_timeline_feed()  # validate session
            return cl
        except (LoginRequired, ClientError):
            print("Cached session invalid, logging in fresh...", file=sys.stderr)
            SESSION_FILE.unlink(missing_ok=True)
            cl = Client()
    _login_with_2fa(cl, username, password)
    cl.dump_settings(SESSION_FILE)
    return cl


def load_state() -> set[str]:
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text()))
    return set()


def save_state(processed: set[str]) -> None:
    STATE_FILE.write_text(json.dumps(sorted(processed)))


def iter_liked_media(cl: Client):
    """Yield liked media one page at a time via the private feed/liked endpoint."""
    max_id = None
    while True:
        params = {}
        if max_id:
            params["max_id"] = max_id
        result = cl.private_request("feed/liked/", params=params)
        items = result.get("items") or []
        if not items:
            return
        for item in items:
            yield extract_media_v1(item)
        if not result.get("more_available"):
            return
        max_id = result.get("next_max_id")
        if not max_id:
            return


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="list without unliking")
    ap.add_argument("--limit", type=int, default=0, help="max unlikes this run (0 = no cap)")
    args = ap.parse_args()

    username = os.environ.get("IG_USERNAME")
    password = os.environ.get("IG_PASSWORD")
    if not username or not password:
        print("Set IG_USERNAME and IG_PASSWORD env vars.", file=sys.stderr)
        return 2

    print(f"Logging in as {username}...")
    cl = login(username, password)

    processed = load_state()
    count = 0
    batch = 0

    try:
        for media in iter_liked_media(cl):
            mid = str(media.id)
            if mid in processed:
                continue

            label = f"{media.user.username}/{media.code}"
            if args.dry_run:
                print(f"[dry-run] would unlike {label}")
                processed.add(mid)
                count += 1
            else:
                try:
                    cl.media_unlike(media.id)
                    processed.add(mid)
                    count += 1
                    batch += 1
                    print(f"[{count}] unliked {label}")
                except (PleaseWaitFewMinutes, RateLimitError) as e:
                    print(f"Rate limited ({e}); sleeping 15 min and stopping batch.")
                    save_state(processed)
                    time.sleep(15 * 60)
                    return 1
                except ClientError as e:
                    print(f"Skipping {label}: {e}")
                    processed.add(mid)

                time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
                if batch >= BATCH_SIZE:
                    pause = random.uniform(*BATCH_PAUSE)
                    print(f"Batch of {BATCH_SIZE} done — pausing {pause:.0f}s.")
                    save_state(processed)
                    time.sleep(pause)
                    batch = 0

            if args.limit and count >= args.limit:
                print(f"Hit limit of {args.limit}.")
                break
    finally:
        save_state(processed)

    print(f"Done. Processed {count} media this run; {len(processed)} total recorded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
