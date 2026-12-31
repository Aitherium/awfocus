"""Steer a session — drop a message into its mailbox.

The mailbox is ``~/.aither/steer/<session-id>/*.md``, the same store the
awask drain hook (installed as the UserPromptSubmit hook) already reads: an
interactive Claude Code tab has no IPC, its hooks do, so this is the one
inbound channel that reaches the session's context. The message arrives
framed inside the session at its next prompt, and the file is archived to
``delivered/`` so it is never injected twice.

Files written here carry a marker first line (``<!-- awfocus:question -->``)
so the drain hook frames them as an owner QUESTION rather than a decision
answer — the two shapes have opposite instructions attached.
"""

from __future__ import annotations

import os
import re
import secrets
import time
from pathlib import Path

_SESSION_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
MARKER = "<!-- awfocus:question -->"

DEFAULT_STEER_ROOT = Path.home() / ".aither" / "steer"


def _valid_session_id(session_id: str) -> bool:
    return bool(
        session_id
        and session_id not in (".", "..")
        and _SESSION_RE.match(session_id)
    )


def _atomic_write_mailbox(box: Path, suffix: str, body: str) -> Path:
    stamp = int(time.time() * 1000)
    nonce = secrets.token_hex(3)
    target = box / f"{stamp}-{nonce}-{suffix}.md"
    tmp = box / f".{target.name}.{os.getpid()}.tmp"
    try:
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def steer_root() -> Path:
    env = os.getenv("AITHER_STEER_DIR", "").strip()
    return Path(env) if env else DEFAULT_STEER_ROOT


def ask(session_id: str, text: str) -> "tuple[bool, str]":
    """Queue ``text`` for ``session_id``. Returns (ok, message-or-path)."""
    if not _valid_session_id(session_id):
        return False, "refusing a malformed session id: %r" % session_id
    text = text.strip()
    if not text:
        return False, "nothing to send"
    box = steer_root() / session_id
    try:
        box.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, "cannot create mailbox: %s" % exc
    body = (
        MARKER + "\n"
        "\n"
        "The owner asked this of you directly. Answer it, and if it needs a "
        "decision you cannot make, say so:\n\n"
        + text + "\n"
    )
    try:
        target = _atomic_write_mailbox(box, "awfocus", body)
    except OSError as exc:
        return False, "cannot write mailbox: %s" % exc
    return True, str(target)


_LABEL_RE = re.compile(r"[^A-Za-z0-9 ._:@/-]")


def send_peer(session_id: str, text: str, sender: str) -> "tuple[bool, str]":
    """Queue ``text`` for ``session_id`` as a PEER message, not an owner one.

    ``ask`` is the owner's own CLI verb and says so in the body. An agent
    calling through the MCP server is not the owner, so this writes the
    ``aither-steer v1 authority="peer"`` header the drain hook resolves with
    least authority: the receiving session sees who sent it and that it
    carries no owner authority. ``sender`` is sanitised to the label charset
    so it cannot close the header or forge a second one.
    """
    if not _valid_session_id(session_id):
        return False, "refusing a malformed session id: %r" % session_id
    text = text.strip()
    if not text:
        return False, "nothing to send"
    label = _LABEL_RE.sub("", sender or "")
    while "--" in label:
        label = label.replace("--", "-")
    label = label.strip()[:80] or "awfocus-mcp"
    box = steer_root() / session_id
    try:
        box.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, "cannot create mailbox: %s" % exc
    stamp = int(time.time() * 1000)
    nonce = secrets.token_hex(3)
    stem = f"{stamp}-{nonce}-awfocus-peer"
    body = (
        '<!-- aither-steer v1 authority="peer" from="%s" kind="claude_code" '
        'event="%s" -->\n\n' % (label, stem)
        + text + "\n"
    )
    target = box / f"{stem}.md"
    tmp = box / f".{target.name}.{os.getpid()}.tmp"
    try:
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False, "cannot write mailbox: %s" % exc
    return True, str(target)
