#!/usr/bin/env python3
"""
Systematically unlike all of your Instagram likes.

Setup:
    pip install instagrapi
    export IG_USERNAME=your_username
    export IG_PASSWORD=your_password

Usage:
    python unlike.py              # process all likes; runs until done or Ctrl-C
    python unlike.py --dry-run    # list likes without unliking
    python unlike.py --limit 50   # only unlike 50 posts this run
    python unlike.py --config cfg.json  # load IG_USERNAME / IG_PASSWORD / IG_2FA_CODE from JSON

Config file format (JSON object, all keys optional):
    {
        "IG_USERNAME": "your_username",
        "IG_PASSWORD": "your_password",
        "IG_2FA_CODE": "123456"
    }
Environment variables take precedence over values in the config file.

Notes:
  - Instagram aggressively rate-limits unlike actions. The script sleeps
    between calls and pauses longer every batch to stay under the radar.
    On rate-limit errors it waits and resumes instead of exiting.
  - Press Ctrl-C at any time to stop; progress is saved to unliked.json.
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
from datetime import datetime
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
RATE_LIMIT_SLEEP = 15 * 60  # how long to wait when IG rate-limits us


def log(msg: str) -> None:
    """Timestamped stdout line, flushed so progress shows live."""
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def sleep_with_notice(seconds: float, reason: str) -> None:
    """Sleep but announce it first so the user knows the script is alive."""
    log(f"Sleeping {seconds:.0f}s — {reason}")
    time.sleep(seconds)


def _login_with_2fa(cl: Client, username: str, password: str) -> None:
    try:
        cl.login(username, password)
    except TwoFactorRequired:
        code = os.environ.get("IG_2FA_CODE") or input("2FA code: ").strip()
        cl.login(username, password, verification_code=code)


def login(username: str, password: str) -> Client:
    cl = Client()
    if SESSION_FILE.exists():
        log("Found cached session, attempting to reuse...")
        try:
            cl.load_settings(SESSION_FILE)
            _login_with_2fa(cl, username, password)
            cl.get_timeline_feed()  # validate session
            log("Cached session is valid — logged in.")
            return cl
        except (LoginRequired, ClientError) as e:
            log(f"Cached session invalid ({e.__class__.__name__}); logging in fresh.")
            SESSION_FILE.unlink(missing_ok=True)
            cl = Client()
    log("Performing fresh login...")
    _login_with_2fa(cl, username, password)
    cl.dump_settings(SESSION_FILE)
    log("Login successful; session cached to session.json.")
    return cl


def load_state() -> set[str]:
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text()))
    return set()


def save_state(processed: set[str]) -> None:
    STATE_FILE.write_text(json.dumps(sorted(processed)))


def iter_liked_media(cl: Client):
    """Yield liked media one page at a time via the private feed/liked endpoint.

    Retries the page fetch on rate-limit errors so the run survives IG throttling.
    """
    max_id = None
    page = 0
    while True:
        page += 1
        params = {}
        if max_id:
            params["max_id"] = max_id
        log(f"Fetching liked-feed page {page}{f' (cursor {max_id})' if max_id else ''}...")
        while True:
            try:
                result = cl.private_request("feed/liked/", params=params)
                break
            except (PleaseWaitFewMinutes, RateLimitError) as e:
                log(f"Rate-limited while fetching page {page} ({e}).")
                sleep_with_notice(RATE_LIMIT_SLEEP, "cooling off before retrying page fetch")
        items = result.get("items") or []
        log(f"Page {page} returned {len(items)} item(s); more_available={bool(result.get('more_available'))}.")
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
    ap.add_argument(
        "--config",
        type=Path,
        help="path to JSON config file with IG_USERNAME / IG_PASSWORD / IG_2FA_CODE "
             "(env vars override values from the file)",
    )
    args = ap.parse_args()

    file_cfg: dict[str, str] = {}
    if args.config:
        if not args.config.exists():
            print(f"Config file not found: {args.config}", file=sys.stderr)
            return 2
        try:
            loaded = json.loads(args.config.read_text())
        except json.JSONDecodeError as e:
            print(f"Config file is not valid JSON: {e}", file=sys.stderr)
            return 2
        if not isinstance(loaded, dict):
            print("Config file must contain a JSON object.", file=sys.stderr)
            return 2
        file_cfg = {str(k): str(v) for k, v in loaded.items() if v is not None}
        log(f"Loaded config from {args.config} ({len(file_cfg)} key(s)).")

    def cfg(key: str) -> str | None:
        return os.environ.get(key) or file_cfg.get(key)

    username = cfg("IG_USERNAME")
    password = cfg("IG_PASSWORD")
    if not username or not password:
        print(
            "Set IG_USERNAME and IG_PASSWORD via env vars or --config file.",
            file=sys.stderr,
        )
        return 2
    if file_cfg.get("IG_2FA_CODE") and not os.environ.get("IG_2FA_CODE"):
        os.environ["IG_2FA_CODE"] = file_cfg["IG_2FA_CODE"]

    log(f"Logging in as {username}...")
    cl = login(username, password)

    processed = load_state()
    log(f"Loaded state: {len(processed)} media already processed in previous runs.")
    if args.dry_run:
        log("Dry-run mode: no unlikes will actually be sent.")
    if args.limit:
        log(f"Run limit: {args.limit} unlikes.")
    else:
        log("No run limit set — will keep going until done or interrupted (Ctrl-C).")

    count = 0      # actions this run
    skipped = 0    # already-processed items seen this run
    batch = 0
    interrupted = False

    try:
        for media in iter_liked_media(cl):
            mid = str(media.id)
            if mid in processed:
                skipped += 1
                if skipped % 50 == 0:
                    log(f"Skipped {skipped} already-processed items so far.")
                continue

            label = f"{media.user.username}/{media.code}"
            if args.dry_run:
                log(f"[dry-run] would unlike {label}")
                processed.add(mid)
                count += 1
            else:
                while True:
                    try:
                        cl.media_unlike(media.id)
                        processed.add(mid)
                        count += 1
                        batch += 1
                        log(f"[{count}] unliked {label} (id={mid})")
                        break
                    except (PleaseWaitFewMinutes, RateLimitError) as e:
                        log(f"Rate-limited on {label} ({e}). Saving progress and cooling off.")
                        save_state(processed)
                        sleep_with_notice(RATE_LIMIT_SLEEP, "Instagram rate limit — will retry this item")
                        log("Resuming after rate-limit cooldown.")
                        # loop retries the same media
                    except ClientError as e:
                        log(f"Skipping {label}: {e}")
                        processed.add(mid)
                        break

                delay = random.uniform(MIN_DELAY, MAX_DELAY)
                log(f"Waiting {delay:.1f}s before next action...")
                time.sleep(delay)
                if batch >= BATCH_SIZE:
                    pause = random.uniform(*BATCH_PAUSE)
                    log(f"Batch of {BATCH_SIZE} done — saving progress and pausing.")
                    save_state(processed)
                    sleep_with_notice(pause, "long inter-batch pause to avoid rate limits")
                    batch = 0

            if args.limit and count >= args.limit:
                log(f"Hit run limit of {args.limit}.")
                break
    except KeyboardInterrupt:
        interrupted = True
        log("Interrupted by user (Ctrl-C). Saving progress and exiting...")
    finally:
        save_state(processed)
        log(f"State saved to {STATE_FILE.name}.")

    status = "interrupted" if interrupted else "complete"
    log(
        f"Run {status}. Unliked {count} this run; skipped {skipped} already-done; "
        f"{len(processed)} total recorded."
    )
    return 130 if interrupted else 0


if __name__ == "__main__":
    sys.exit(main())
