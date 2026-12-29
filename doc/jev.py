"""Minimal System One client: stdlib only, so it runs on the host and inside
the scott container alike.

Defaults to TypeSafe Cloud (`https://api.typesafe.ai/v1/systemone`,
`TYPESAFE_API_KEY` injected via hush). Setting `DOC_JEV_URL` points it at any
System One compatible server (such as oMLX), with `DOC_JEV_MODEL`, optional
`DOC_JEV_API_KEY`, and `DOC_JEV_AUTH_HEADER` (`bearer` or `x-api-key`).
"""

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request

API = "https://api.typesafe.ai/v1/systemone"
MODEL = os.environ.get("DOC_JEV_MODEL", "jev-1.13.0")
USAGE_LOG = os.path.expanduser(os.environ.get("DOC_USAGE_LOG", "~/.cache/doc/usage.jsonl"))
AUTH_HEADERS = ("bearer", "x-api-key")
_BAD_URL_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")


class JevError(Exception):
    pass


def _ssl_context():
    # python.org builds on macOS ship without a CA bundle until their
    # certificate installer runs; fall back to the system one.
    ctx = ssl.create_default_context()
    paths = ssl.get_default_verify_paths()
    if not (paths.cafile and os.path.exists(paths.cafile)) and os.path.exists("/etc/ssl/cert.pem"):
        ctx.load_verify_locations("/etc/ssl/cert.pem")
    return ctx


def endpoint():
    """Resolve (url, model, headers) from environment, keeping TypeSafe's key
    isolated from custom endpoints."""
    raw_url = (os.environ.get("DOC_JEV_URL") or "").strip()
    url = raw_url or API
    if not url.startswith(("http://", "https://")) or _BAD_URL_CHARS.search(url):
        raise JevError("DOC_JEV_URL must be an http:// or https:// URL")
    is_default = (url == API)
    model = (os.environ.get("DOC_JEV_MODEL") or MODEL or "jev-1.13.0").strip()
    if not model:
        raise JevError("DOC_JEV_MODEL is empty")
    auth_header = (os.environ.get("DOC_JEV_AUTH_HEADER") or "bearer").strip().lower()
    if auth_header not in AUTH_HEADERS:
        raise JevError("unsupported DOC_JEV_AUTH_HEADER: %s" % auth_header)
    if is_default:
        key = (os.environ.get("DOC_JEV_API_KEY") or os.environ.get("TYPESAFE_API_KEY") or "").strip()
        if not key:
            raise JevError("TYPESAFE_API_KEY is not set: run through hush")
    else:
        key = (os.environ.get("DOC_JEV_API_KEY") or "").strip()
    headers = {"Content-Type": "application/json"}
    if key:
        if auth_header == "x-api-key":
            headers["x-api-key"] = key
        else:
            headers["Authorization"] = "Bearer " + key
    return url, model, headers


def ask(state, questions, timeout=10.0, purpose=""):
    url, model, headers = endpoint()
    body = json.dumps({"model": model, "state": state, "questions": questions}).encode()
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    ctx = _ssl_context() if url.startswith("https://") else None
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=ctx) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        raise JevError("HTTP %s" % error.code) from None
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise JevError(str(error)) from None
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
        raise JevError("invalid System One response")
    _log_usage(purpose, data.get("usage") or {}, time.time() - started)
    return data["answers"]


def _log_usage(purpose, usage, seconds):
    _append({"ts": int(time.time()), "purpose": purpose,
             "input_tokens": usage.get("input_tokens"), "ms": int(seconds * 1000)})


def note(purpose, outcome, agent=None, scores=None):
    """Record what a check decided, for which agent, and the Jev scores behind
    it, so thresholds can be tuned on real traffic — never what it read."""
    entry = {"ts": int(time.time()), "purpose": purpose, "outcome": outcome}
    if agent:
        entry["agent"] = agent
    numbers = {key: round(value, 3) for key, value in (scores or {}).items()
               if isinstance(value, (int, float)) and not isinstance(value, bool)}
    if numbers:
        entry["scores"] = numbers
    _append(entry)


def _append(entry):
    try:
        os.makedirs(os.path.dirname(USAGE_LOG), exist_ok=True)
        with open(USAGE_LOG, "a") as log:
            log.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def noul(instructions, yes=None, no=None):
    question = {"type": "noul", "instructions": instructions}
    if yes or no:
        question["criteria"] = {"true": yes or "Yes", "false": no or "No"}
    return question


def choice(instructions, options):
    return {"type": "choice", "instructions": instructions, "criteria": options}
