"""awfocus behaviour — the CLI self-test's four halves as pytest.

`awfocus --self-test` proves the contract offline; this file is the SAME
four halves (registry parse, transcript search, steer mailbox, focus shape)
driven by pytest, so the pypi-publish workflow's `pytest tests/` gate
exercises them too. The publish gate refuses an untested package, which is
why this file exists — not because the self-test was insufficient.

Standalone by contract: nothing here imports `lib.` or `services.` (the
moat guard scans the built artifact for exactly that).
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import awfocus.focus as focus_mod
import awfocus.search as search_mod
import awfocus.sessions as sessions_mod
import awfocus.steer as steer_mod
import pytest
from awfocus.sessions import Session

LIVE_JSON = {
    "taken_at": "x",
    "sessions": [
        {"id": "abc12345-def0-0000-0000-000000000001", "title": "one",
         "cwd": "C:\\x", "branch": "dev", "lastPrompt": "hello",
         "when": "2026-08-29T00:00:00+00:00", "live": True},
        {"id": "abc12345-def0-0000-0000-000000000002", "title": "two",
         "cwd": "C:\\y", "branch": "main", "lastPrompt": "",
         "when": "2026-08-28T00:00:00+00:00", "live": False},
    ],
}

PROJECT_LINE_USER = json.dumps(
    {"type": "user", "message": {"content": "fix the flux emitter"}})
PROJECT_LINE_ASSISTANT = json.dumps(
    {"type": "assistant", "message": {"content": "done"}})
OTHER_LINE = json.dumps(
    {"type": "user", "message": {"content": "nothing here"}})


@pytest.fixture()
def awfocus_dirs(tmp_path, monkeypatch):
    """Point every awfocus module at a throwaway tree for the test."""
    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions" / "live.json").write_bytes(
        json.dumps(LIVE_JSON).encode("utf-8"))
    proj = tmp_path / "projects" / "C--Test"
    proj.mkdir(parents=True)
    (proj / "deadbeef-0000-0000-0000-000000000001.jsonl").write_text(
        PROJECT_LINE_USER + "\n" + PROJECT_LINE_ASSISTANT + "\n", encoding="utf-8")
    (proj / "cafebabe-0000-0000-0000-000000000002.jsonl").write_text(
        OTHER_LINE + "\n", encoding="utf-8")
    monkeypatch.setattr(sessions_mod, "DEFAULT_SESSIONS_DIR", tmp_path / "sessions")
    monkeypatch.setattr(sessions_mod, "DEFAULT_STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(search_mod, "DEFAULT_PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(steer_mod, "DEFAULT_STEER_ROOT", tmp_path / "steer")
    return tmp_path


def test_registry_parses_and_live_only_filters(awfocus_dirs):
    live = sessions_mod.list_sessions(live_only=True)
    all_s = sessions_mod.list_sessions(live_only=False)
    assert len(live) == 1
    assert len(all_s) == 2


def test_find_by_id_prefix_and_title_substring(awfocus_dirs):
    all_s = sessions_mod.list_sessions(live_only=False)
    assert sessions_mod.find_session("abc12345")[0].id == all_s[0].id
    assert sessions_mod.find_session("two")[0].id == all_s[1].id


def test_search_finds_matching_transcript(awfocus_dirs):
    hits = search_mod.search("flux")
    assert len(hits) == 1
    assert hits[0].matches == 1
    assert "flux" in hits[0].snippet


def test_search_respects_project_filter(awfocus_dirs):
    assert search_mod.search("flux", project="Other") == []


def test_ask_writes_into_the_mailbox(awfocus_dirs):
    ok_ask, path = steer_mod.ask("abc12345", "answer me")
    assert ok_ask
    assert path and Path(path).is_file()
    assert Path(path).read_text(encoding="utf-8").startswith(steer_mod.MARKER)


def test_ask_refuses_a_traversal_id(awfocus_dirs):
    bad, _ = steer_mod.ask("../../etc", "x")
    assert not bad


def test_open_refuses_an_already_live_session(awfocus_dirs):
    live_s = Session(id="abc12345-def0-0000-0000-000000000001", title="one",
                     cwd="C:\\x", live=True)
    assert "already live" in focus_mod.open_session(live_s)


def test_focus_payload_carries_session_id_and_scrubs_colour_vars(awfocus_dirs):
    dead_s = Session(id="abc12345-def0-0000-0000-000000000002", title="two",
                     cwd="C:\\y", live=False)
    encoded = focus_mod.open_command(dead_s)[-1]
    payload = base64.b64decode(encoded).decode("utf-16-le")
    assert "claude --resume abc12345-def0-0000-0000-000000000002" in payload
    assert "NO_COLOR" in payload
    assert "$PSStyle.OutputRendering='Ansi'" in payload
    assert "`$PSStyle" not in payload


def test_bare_cli_with_no_live_sessions_does_not_crash(tmp_path, monkeypatch, capsys):
    from awfocus.cli import main

    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions" / "live.json").write_text('{"sessions": []}', encoding="utf-8")
    monkeypatch.setenv("AWFOCUS_SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("AWFOCUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("AITHER_ANTIGRAVITY_SESSIONS_DIR", str(tmp_path / "ag"))
    assert main([]) == 0
    assert "no sessions live" in capsys.readouterr().out


def test_steer_rejects_dot_traversal_and_never_clobbers_same_ms_writes(awfocus_dirs):
    assert not steer_mod.ask(".", "x")[0]
    assert not steer_mod.ask("..", "x")[0]
    assert not steer_mod.send_peer("..", "x", "peer")[0]

    ok1, p1 = steer_mod.ask("abc12345", "first")
    ok2, p2 = steer_mod.ask("abc12345", "second")
    assert ok1 and ok2 and p1 != p2
    assert Path(p1).is_file() and Path(p2).is_file()

    okp, pp = steer_mod.send_peer("abc12345", "note", "evil--breakout")
    assert okp
    first_line = Path(pp).read_text(encoding="utf-8").splitlines()[0]
    assert first_line.count("-->") == 1


def test_focus_rejects_malformed_session_id():
    bad = Session(id="abc; Start-Process calc", title="bad", cwd=".", live=False)
    with pytest.raises(ValueError, match="malformed"):
        focus_mod.open_command(bad)
    assert focus_mod.open_session(bad, dry_run=True).startswith("failed:")


def test_search_folds_subagent_transcripts_into_owning_session(awfocus_dirs):
    owner_id = "deadbeef-0000-0000-0000-000000000001"
    sub = awfocus_dirs / "projects" / "C--Test" / owner_id / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-xyz.jsonl").write_text(
        json.dumps({"type": "user", "message": {"content": "unique-subagent-token"}}) + "\n",
        encoding="utf-8",
    )
    hits = search_mod.search("unique-subagent-token", project="C--Test")
    assert len(hits) == 1
    assert hits[0].session_id == owner_id
    assert hits[0].project == "C--Test"

