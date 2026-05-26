# unliker

Systematically unlike all of your Instagram likes via the private mobile API
(using [instagrapi](https://github.com/subzeroid/instagrapi)).

## Install

```sh
pip install -r requirements.txt
```

## Configure

Either set environment variables:

```sh
export IG_USERNAME=your_username
export IG_PASSWORD=your_password
# optional, if 2FA is enabled and you want non-interactive runs:
export IG_2FA_CODE=123456
```

…or put the same keys in a JSON config file and pass it with `--config`:

```json
{
    "IG_USERNAME": "your_username",
    "IG_PASSWORD": "your_password",
    "IG_2FA_CODE": "123456"
}
```

Environment variables take precedence over values from the config file.

## Usage

```sh
python unlike.py                    # process all likes
python unlike.py --dry-run          # list likes without unliking
python unlike.py --limit 50         # only unlike 50 posts this run
python unlike.py --config cfg.json  # load credentials from a JSON file
```

## Notes

- Instagram aggressively rate-limits unlike actions. The script sleeps
  between calls and pauses longer every batch to stay under the radar. If you
  hit a "please wait a few minutes" error, it backs off for 15 minutes and
  exits — just run it again later.
- Session credentials are cached in `session.json` so 2FA / checkpoint
  challenges only need to be solved once. This file is gitignored.
- Progress is persisted in `unliked.json` so re-runs skip already-processed
  media even if Instagram's liked-feed pagination shifts. Also gitignored.

## Disclaimer

Use at your own risk. Automating actions on Instagram violates their Terms of
Service and can result in your account being rate-limited, restricted, or
banned. This tool is provided for educational purposes.
