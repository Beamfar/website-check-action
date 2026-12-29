#!/usr/bin/env python3
"""Look at a website after a deploy and fail the job when it is broken: does it answer, is its certificate valid, may search engines show it.

One HTTPS request for each look, to the free check (`GET <api-url>/check_website?url=...`, no account and no key); its answer says what was
found, part by part. Python's standard library only.

- What fails the job is what `fail-on` names (`CAN_FAIL`). Everything else that was found becomes a warning.
- No answer about the site (a limit, a fault, a network error) is a warning too, unless `require-answer` is true: it says nothing about the site.
- An address that the check refuses, and a wrong input, fail the job at once: a green job would hide that nothing was ever checked.
- Words in the answer can come from the checked page. They are written as one line of plain text: never as a workflow command, an output of
  their own, or Markdown.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Mapping

VERSION = "1.0.0"
SITE = "https://beamfar.com/?utm_source=github-action"
TIMEOUT_S = 45           # one check takes up to 15 s, and may wait for its turn
MAX_BYTES = 262_144
MAX_URL = 2048
LONGEST_WAIT_S = 120     # a limit that lasts longer is not waited for
STATUSES = ("ok", "warn", "fail", "info", "unavailable")
# the name in `fail-on`: the part of the answer, and what it is called. The other parts of the answer are never graded `fail`
CAN_FAIL = {
    "down": ("reachable", "Answer"),
    "certificate": ("tls", "SSL certificate"),
    "noindex": ("indexing", "Search engines (noindex)"),
    "robots": ("robots_txt", "Search engines (robots.txt)"),
    "redirects": ("redirects", "Redirects"),
    "dns": ("dns", "Name (DNS)"),
    "domain": ("domain", "Domain registration"),
}
CALLED = {**dict(CAN_FAIL.values()), "canonical": "Main address (canonical)"}


class Mistake(Exception):
    """Something in the workflow is wrong. The message is for the person who wrote it."""


class NotAnswered(Exception):
    """The check gave no answer about the site. `wait_s`: how long it asked us to wait."""

    def __init__(self, message: str, wait_s: int = 0) -> None:
        super().__init__(message)
        self.wait_s = wait_s


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# -- the inputs --------------------------------------------------------------------------------------------------------------------------

def _number(env: Mapping[str, str], name: str, low: int, high: int) -> int:
    raw = env.get(f"INPUT_{name.upper()}", "").strip()
    if not re.fullmatch(r"[0-9]{1,4}", raw) or not low <= int(raw) <= high:
        raise Mistake(f"{name} must be a whole number from {low} to {high}.")
    return int(raw)


def _yes(env: Mapping[str, str], name: str) -> bool:
    raw = env.get(f"INPUT_{name.upper().replace('-', '_')}", "").strip().lower()
    if raw not in ("true", "false"):
        raise Mistake(f"{name} must be true or false.")
    return raw == "true"


def _address(raw: str) -> str:
    url = raw.strip()
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
    except ValueError:
        parts, host = None, None
    if parts is not None and "@" in parts.netloc:
        raise Mistake("url must not hold a user name or a password: the check opens the page as a visitor sees it.")
    if not host or parts.scheme.lower() not in ("http", "https") or len(url) > MAX_URL or not url.isprintable() or " " in url:
        raise Mistake(f"url must be the address of a public web page, such as https://example.com/, in at most {MAX_URL} characters.")
    return url


def _fail_on(raw: str) -> list[str]:
    names = [n for n in re.split(r"[\s,]+", raw.strip().lower()) if n]
    if names == ["never"]:
        return []
    if not names or any(n not in CAN_FAIL for n in names):
        raise Mistake(f"fail-on takes one or more of {', '.join(CAN_FAIL)}, with commas between them, or only never.")
    return names


def _endpoint(raw: str) -> str:
    base = raw.strip().rstrip("/")
    parts = urllib.parse.urlsplit(base)
    here = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")
    if not parts.hostname or "@" in parts.netloc or parts.query or parts.fragment or not (parts.scheme == "https" or here):
        raise Mistake("api-url must be an https address without a user name, a query or a fragment.")
    return f"{base}/check_website"


# -- one look ----------------------------------------------------------------------------------------------------------------------------

def _line(text: Any, limit: int = 300) -> str:
    """Text of others in one line, without control characters and without characters that turn the direction of the text around. GitHub
    reads `##[command]` anywhere in a line that a job prints (and `::command::` at its start, where nothing of theirs is printed)."""
    plain = re.sub(r"#+\[", "[", "".join(c if c.isprintable() else " " for c in str(text)))   # any number of signs: `####[` holds `##[` twice
    return " ".join(plain.split())[:limit]


def _error(raw: bytes) -> str:
    try:
        return _line(json.loads(raw)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return ""


def _read(raw: bytes) -> dict[str, Any]:
    """The answer, if it has the shape that the check promises."""
    try:
        answer = json.loads(raw)
        parts = {name: (part["status"], _line(part["headline"])) for name, part in answer["parts"].items()}
        if answer["status"] not in STATUSES or any(status not in STATUSES for status, _ in parts.values()):
            raise ValueError
        at = datetime.fromisoformat(answer["checked_at"]).astimezone(timezone.utc)
        return {"status": answer["status"], "headline": _line(answer["headline"]), "parts": parts,
                "at": f"{at:%Y-%m-%d %H:%M} UTC", "place": _line(answer.get("seen_from") or "", 80)}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise NotAnswered("The check answered something that cannot be read.") from None


def look(endpoint: str, url: str) -> dict[str, Any]:
    """One check. Raises `NotAnswered`, or `Mistake` when the check refuses the address."""
    request = urllib.request.Request(f"{endpoint}?{urllib.parse.urlencode({'url': url})}", headers={
        "Accept": "application/json", "User-Agent": f"Website-Check-Action/{VERSION}"})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=TIMEOUT_S) as reply:
            answer = _read(reply.read(MAX_BYTES))
    except urllib.error.HTTPError as refused:
        words = _error(refused.read(MAX_BYTES))
        if refused.code in (400, 404, 405, 413, 414, 422):
            raise Mistake(words or f"The check refused this address (status {refused.code}).") from None
        wait = str((refused.headers or {}).get("Retry-After") or "").strip()
        raise NotAnswered(words or f"The check did not answer (status {refused.code}).", int(wait) if re.fullmatch(r"[0-9]{1,6}", wait) else 0) from None
    except OSError as failed:                     # no connection, a time-out, a certificate that is not theirs
        raise NotAnswered(f"The check could not be reached ({type(getattr(failed, 'reason', failed)).__name__}).") from None
    if answer["status"] == "unavailable":
        raise NotAnswered(answer["headline"])
    return answer


def look_until_fine(endpoint: str, url: str, fail_on: list[str], attempts: int, pause: int) -> tuple[dict[str, Any] | None, str]:
    """The last answer that there was, or None and why. A site often needs a moment after a deploy, so a broken one is looked at again."""
    answer, why = None, ""
    for left in reversed(range(attempts)):
        wait = pause
        try:
            answer = look(endpoint, url)
            broken = [name for name in fail_on if answer["parts"].get(CAN_FAIL[name][0], ("", ""))[0] == "fail"]
            if not broken:
                break
            said = f"{CAN_FAIL[broken[0]][1]}: {answer['parts'][CAN_FAIL[broken[0]][0]][1]}"
        except NotAnswered as none:
            said = why = str(none)
            wait = max(pause, none.wait_s)
        if not left or wait > LONGEST_WAIT_S and wait > pause:
            break
        print(f"Look {attempts - left} of {attempts}: {said} The next one in {wait} seconds.", flush=True)
        time.sleep(wait)
    return answer, why


# -- what the person reads ---------------------------------------------------------------------------------------------------------------

def _command(kind: str, title: str, message: str) -> str:
    """A line that GitHub shows on the run (`::error title=...::...`), with the characters escaped that would end a part of it."""
    def safe(text: str) -> str:
        return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::{kind} title={safe(title).replace(':', '%3A').replace(',', '%2C')}::{safe(message)}"


def _markdown(text: str) -> str:
    """Text of others as text: it cannot become a link, a picture, a tag, a mention of somebody or a cell of the table."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("@", "(at)")
    return re.sub(r"([\\`*_\[\]|~#!:])", r"\\\1", text).replace("www.", "www\\.")


def _summary(url: str, answer: dict[str, Any] | None, headline: str) -> str:
    lines = [f"### Website check: `{url.replace('`', '%60')}`", ""]
    if answer is None:
        return "\n".join([*lines, f"**Not checked.** {_markdown(headline)} This says nothing about the site.", ""])
    seen = f" from {_markdown(answer['place'])}" if answer["place"] else ""
    lines += [f"**{_markdown(headline)}** One look at {answer['at']}{seen}.", "", "| Part | Result | What was found |", "| --- | --- | --- |"]
    lines += [f"| {CALLED.get(part, _markdown(_line(part, 40)))} | {status} | {_markdown(words)} |" for part, (status, words) in answer["parts"].items()]
    return "\n".join([*lines, "", f"Nobody watches the site after this job. To be told when it breaks: [free monitoring for one website]({SITE}).", ""])


def _append(path: str, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8", newline="\n") as file:
            file.write(text)


def main(env: Mapping[str, str] = os.environ) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        url, endpoint = _address(env.get("INPUT_URL", "")), _endpoint(env.get("INPUT_API_URL", ""))
        fail_on, must = _fail_on(env.get("INPUT_FAIL_ON", "")), _yes(env, "require-answer")
        attempts, wait, pause = _number(env, "attempts", 1, 5), _number(env, "wait", 0, 600), _number(env, "pause", 0, 300)
        host = urllib.parse.urlsplit(url).hostname or ""
        time.sleep(wait)
        answer, why = look_until_fine(endpoint, url, fail_on, attempts, pause)
    except Mistake as wrong:
        print(_command("error", "Website check", str(wrong)))
        return 1

    status, headline = (answer["status"], answer["headline"]) if answer else ("unavailable", why)
    _append(env.get("GITHUB_OUTPUT", ""), f"status={status}\nheadline={headline}\n")
    _append(env.get("GITHUB_STEP_SUMMARY", ""), _summary(url, answer, headline))
    if answer is None:
        print(_command("error" if must else "warning", f"{host}: not checked", f"The website was not checked. {why}"))
        return 1 if must else 0

    failing = {CAN_FAIL[name][0] for name in fail_on}
    failed = False
    print(f"{host}: {headline}")
    for part, (result, words) in answer["parts"].items():
        if result in ("fail", "warn"):
            stops = result == "fail" and part in failing
            failed = failed or stops
            print(_command("error" if stops else "warning", f"{host}: {CALLED.get(part, _line(part, 40))}", words))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
