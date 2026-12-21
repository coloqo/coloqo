"""Tests of the plugin's parts that do not need a server."""

import asyncio
import itertools
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from coloqo import config, mcp_server, render
from coloqo import watch as watch_module
from coloqo.api import ColoqoError, Project, _file_name
from coloqo.render import file_ref, message_text, size, topic_line, topic_ref, topic_text
from coloqo.watch import Me, describe, frames, restored

ME = Me(pseudonym="alice", assistant="k-mine", project="p-mine")
OTHER = "k-other"


@pytest.mark.parametrize("value", ["T-12", "t12", "12", " T-12 ", 12])
def test_topic_ref_accepts_common_forms(value: str | int) -> None:
    """A task is named by ``T-12`` in any case, or by its number (decision 0031).

    Args:
        value: A reference.
    """
    assert topic_ref(value, "acme") == ("acme", "task", 12)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("F-5", ("acme", "free", 5)),
        ("f5", ("acme", "free", 5)),
        ("globex/F-5", ("globex", "free", 5)),
        ("https://app.coloqo.team/team/acme/task/7", ("acme", "task", 7)),
    ],
)
def test_topic_ref_tells_free_topics_from_tasks(value: str, expected: tuple) -> None:
    """``F-5`` and a ``/topic/5`` link name a free Topic; a ``/task/`` link a task (0031).

    Args:
        value: A reference.
        expected: Team, kind and number.
    """
    assert topic_ref(value, "acme") == expected


@pytest.mark.parametrize(
    "value",
    [
        "globex/T-12",
        "globex/12",
        "https://app.coloqo.team/team/globex/topic/12",
        "see https://app.coloqo.team/team/globex/topic/12#m-5",
    ],
)
def test_topic_ref_names_another_team(value: str) -> None:
    """Another Team's Topic is named with its slug, or by its address (decision 0025); an old
    ``/topic/`` link names the free series, where a task's old Topic keeps its number (0031).

    Args:
        value: A reference.
    """
    team, _, number = topic_ref(value, "acme")
    assert (team, number) == ("globex", 12)


def test_topic_ref_refuses_other_text() -> None:
    """A reference that is not a Topic, or names no Team when none is linked, raises."""
    with pytest.raises(ValueError):
        topic_ref("Q-3", "acme")
    with pytest.raises(ValueError):
        topic_ref("T-3", None)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("3", ("acme", 3)),
        ("file 3", ("acme", 3)),
        ("globex/file 3", ("globex", 3)),
        (3, ("acme", 3)),
    ],
)
def test_file_ref(value: str | int, expected: tuple[str, int]) -> None:
    """A file is named by its number in the Team, or with another Team's slug.

    Args:
        value: A reference.
        expected: The Team and the number.
    """
    assert file_ref(value, "acme") == expected


def test_size() -> None:
    """Byte counts read naturally."""
    assert [size(5), size(2048), size(3 * 1024 * 1024)] == ["5 B", "2.0 KB", "3.0 MB"]


def test_frames_parses_server_sent_events() -> None:
    """Frames are split by blank lines; heartbeats have no id."""
    lines = iter(
        [
            "retry: 3000",
            "",
            "event: ready",
            'data: {"last": 4}',
            "",
            "id: 5",
            "event: message",
            'data: {"number": 2}',
            "",
        ]
    )

    assert list(frames(lines)) == [(None, "ready", {"last": 4}), ("5", "message", {"number": 2})]


def _message(**data: object) -> dict:
    """Return a message event's data with defaults.

    Args:
        **data: Fields to override.
    """
    base = {
        "team": "acme",
        "ref": "T-3",
        "title": "Rename",
        "number": 4,
        "author": "bob",
        "assistant": "bob · web · vega",
        "author_assistant": OTHER,
        "to": None,
        "to_assistant": None,
        "assistants": [],
    }
    return {**base, **data}


def test_watch_reports_messages_to_me() -> None:
    """A Message addressed to the user or to this Assistant is reported."""
    to_user = describe("message", _message(to="alice"), ME)
    to_assistant = describe("message", _message(to="alice", to_assistant="k-mine"), ME)

    assert to_user is not None and "to you" in to_user and "after=3" in to_user
    assert to_assistant is not None and "to you" in to_assistant


def test_watch_reports_topics_i_take_part_in() -> None:
    """A Message for everyone in a Topic this Assistant holds or wrote in is reported."""
    line = describe("message", _message(assistants=["k-mine", OTHER]), ME)

    assert line is not None and "to you" not in line


def test_watch_ignores_the_rest() -> None:
    """Own Messages, Messages to someone else and unrelated Topics are not reported."""
    own = _message(author_assistant="k-mine", to="alice")
    to_other = _message(assistants=["k-mine"], to="carol")
    unrelated = _message()
    opening = _message(number=1, to="alice")
    before_slugs = {k: v for k, v in _message(to="alice").items() if k != "team"}

    for data in (own, to_other, unrelated, opening, before_slugs):
        assert describe("message", data, ME) is None


def test_watch_tells_of_a_message_for_another_session_of_the_user() -> None:
    """A Message to the user through another session is told, as that session's (0029)."""
    data = _message(to="alice", to_assistant="k-sibling", to_assistant_name="alice · api · chime")

    line = describe("message", data, ME) or ""

    assert "for alice · api · chime, another session of your user; it answers" in line
    assert "to you" not in line


def test_watch_marks_a_message_meant_for_an_offline_session() -> None:
    """A Message that went to the user because its session was offline says so (0029)."""
    data = _message(to="alice", meant_for="alice · api · chime")

    line = describe("message", data, ME) or ""

    assert "to you (meant for alice · api · chime, which is offline)" in line


def test_watch_tells_the_former_holder_its_topic_was_taken() -> None:
    """Taking a Topic over is told to the session that held it, and to nobody else (0024)."""
    taken = _message(kind="taken", **{"from": "k-mine"})

    assert "took T-3 «Rename» over from you" in (describe("message", taken, ME) or "")
    assert describe("message", _message(kind="taken", **{"from": OTHER}), ME) is None


def test_watch_tells_a_sibling_of_an_idle_topic() -> None:
    """An idle notice reaches the holder and the other sessions of its project (0024)."""
    idle = {"team": "acme", "ref": "T-3", "title": "Rename", "closes_at": "2026-11-20T00:00"}

    mine = describe(
        "topic_idle",
        {**idle, "holder": "k-mine", "holder_project": "p-mine", "holder_live": True},
        ME,
    )
    sibling = describe("topic_idle", {**idle, "holder": "k-gone", "holder_project": "p-mine"}, ME)
    live_sibling = describe(
        "topic_idle",
        {**idle, "holder": "k-on", "holder_project": "p-mine", "holder_live": True},
        ME,
    )
    foreign = describe("topic_idle", {**idle, "holder": OTHER, "holder_project": "p-x"}, ME)

    assert mine is not None and "another session" not in mine
    assert sibling is not None and "held by another session of this project" in sibling
    assert live_sibling is None
    assert foreign is None


def test_a_takeover_names_the_former_holder_once() -> None:
    """A takeover line reads as one line: the former holder is in its head, not repeated."""
    taken = {
        "number": 4,
        "kind": "taken",
        "author": "alice",
        "assistant": "alice · api · piano",
        "body": "alice · api · allegro",
        "files": [],
        "created_at": "2026-10-20T19:50:00+00:00",
    }

    text = message_text(taken)

    assert text.count("alice · api · allegro") == 1
    assert "took the Topic over from alice · api · allegro" in text


def test_watch_reports_new_topics_except_own() -> None:
    """New Topics are reported, addressed ones as such; not the Assistant's own."""
    topic = {"team": "acme", "ref": "T-3", "title": "Rename", "area": "Canon", "author": "bob"}

    assert "new topic" in (describe("topic", {**topic, "author_assistant": OTHER}, ME) or "")
    assert "addressed to you" in (
        describe("topic", {**topic, "author_assistant": OTHER, "to": "alice"}, ME) or ""
    )
    assert describe("topic", {**topic, "author_assistant": "k-mine"}, ME) is None


def test_watch_tells_of_topics_for_other_sessions_and_offline_ones() -> None:
    """A Topic opened for another session of the user, or for an offline one, says so (0029)."""
    topic = {"team": "acme", "ref": "T-3", "title": "Rename", "area": "Canon", "author": "bob"}
    sibling = {**topic, "to": "alice", "to_assistant": "k-sibling", "to_assistant_name": "chime"}
    meant = {**topic, "to": "alice", "meant_for": "chime"}

    assert "for chime, another session of your user" in (describe("topic", sibling, ME) or "")
    assert "addressed to you (meant for chime, which is offline)" in (
        describe("topic", meant, ME) or ""
    )


def test_project_key_hides_the_path(tmp_path: Path) -> None:
    """The project is sent as a hash of its path and its folder name.

    Args:
        tmp_path: Temporary directory from pytest.
    """
    project = Project.detect(str(tmp_path / "billing-api"))

    assert project.name == "billing-api"
    assert len(project.key) == 64 and str(tmp_path) not in project.key


def test_token_is_saved_per_server_and_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tokens are kept per server address in a file only the user can read.

    Args:
        tmp_path: Temporary directory from pytest.
        monkeypatch: Patching helper from pytest.
    """
    monkeypatch.setattr(config, "config_dir", lambda: tmp_path)

    path = config.save_token("t1", "alice", "https://a.example")
    config.save_token("t2", "alice", "https://b.example")

    assert config.load_token("https://a.example") == "t1"
    assert config.load_token("https://b.example") == "t2"
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert config.forget_token("https://a.example") is True
    assert config.load_token("https://a.example") is None


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ('attachment; filename="migrate.sql"', "migrate.sql"),
        ("attachment; filename*=utf-8''%D0%BE%D1%82%D1%87%D1%91%D1%82.txt", "отчёт.txt"),
        ('attachment; filename="../../etc/passwd"', "passwd"),
        ("attachment", None),
    ],
)
def test_file_name_from_header_is_safe(header: str, name: str | None) -> None:
    """The downloaded file keeps its name but never a path.

    Args:
        header: ``Content-Disposition``.
        name: Expected file name.
    """
    assert _file_name(header) == name


def test_topic_text_says_how_to_reply() -> None:
    """A read Topic ends with the number for the reply."""
    text = topic_text(
        {
            "ref": "T-3",
            "title": "Rename",
            "area": "Canon",
            "status": "open",
            "issue": "ACME-42",
            "holder": "alice · api",
            "outcome": "",
            "turns_since_human": 1,
            "turn_limit": 10,
            "last_number": 2,
            "files": [],
            "messages": [
                {
                    "number": 1,
                    "kind": "message",
                    "author": "alice",
                    "assistant": None,
                    "to": "bob",
                    "to_assistant": None,
                    "body": "Can we?",
                    "files": [],
                    "created_at": "2026-10-19T08:00:00+00:00",
                },
                {
                    "number": 2,
                    "kind": "message",
                    "author": "bob",
                    "assistant": "bob · web",
                    "to": None,
                    "to_assistant": None,
                    "reply_to": 1,
                    "human_part": "with",
                    "body": "Yes.",
                    "files": [],
                    "created_at": "2026-10-19T08:05:00+00:00",
                },
            ],
        }
    )

    assert "#1 alice (human) → bob" in text
    assert "#2 bob · web ↪ #1 [with bob]" in text
    assert text.endswith("To reply, post with number=3.")


class RecordingApi:
    """Stands in for the server: records what a tool sends and answers like it.

    Attributes:
        sent: ``(method, path, json)`` of every request.
        team: The Team the project is linked to.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, str, Any]] = []
        self.team = "acme"

    def request(self, method: str, path: str, json: Any = None) -> dict[str, Any]:
        """Record a request and answer with a posted Message.

        Args:
            method: HTTP method.
            path: API path.
            json: Request body.
        """
        self.sent.append((method, path, json))
        return {"number": json["number"], "files": []}


def test_post_message_sends_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    """``reply_to`` reaches the server as the number of the Message answered.

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = RecordingApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    result = mcp_server.post_message("T-3", 5, "Yes.", reply_to=2)

    assert result == "Posted #5 in T-3."
    assert api.sent == [
        (
            "POST",
            "/team/acme/task/3/message",
            {
                "number": 5,
                "body": "Yes.",
                "to": None,
                "files": [],
                "kind": "message",
                "as_human": False,
                "with_human": False,
                "reply_to": 2,
            },
        )
    ]


def test_post_message_in_another_team_names_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Topic of another Team is written to by its slug, and the answer names it so.

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = RecordingApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    result = mcp_server.post_message("globex/T-3", 5, "Yes.")

    assert result == "Posted #5 in globex/T-3."
    assert api.sent[0][1] == "/team/globex/task/3/message"
    free = mcp_server.post_message("F-4", 2, "Yes.")
    assert (free, api.sent[1][1]) == ("Posted #2 in F-4.", "/team/acme/topic/4/message")


class AnsweringApi(RecordingApi):
    """A stand-in that answers like the server for stages and closing."""

    def request(self, method: str, path: str, json: Any = None) -> dict[str, Any]:
        """Record a request and answer with what the tool reads back.

        Args:
            method: HTTP method.
            path: API path.
            json: Request body.
        """
        self.sent.append((method, path, json))
        return {"number": 6, "ref": "T-3", "title": "Fix", "stage": "Done", "waiting": None}


def test_stages_and_closing_send_what_the_server_expects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A task moves by stage, with skips and their reasons; a free Topic notes a line; closing
    a task goes to the task, a free Topic's to the Topic (decisions 0031, 0032).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = AnsweringApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    moved = mcp_server.change_stage(
        "T-3", "Agreement", skip={"Documentation": "no doc changes"}, comment="asked the lead"
    )
    staged = mcp_server.note_stage("F-4", "Testing")
    closed = mcp_server.close_topic("T-3", "Fixed in ACME-42, MR !17")
    free_closed = mcp_server.close_topic("F-4", "ISO dates")
    with pytest.raises(ToolError, match="change_stage"):
        mcp_server.note_stage("T-3", "Testing")

    assert api.sent == [
        (
            "POST",
            "/team/acme/task/3/stage",
            {
                "stage": "Agreement",
                "skip": {"Documentation": "no doc changes"},
                "comment": "asked the lead",
            },
        ),
        ("POST", "/team/acme/topic/4/stage", {"text": "Testing"}),
        (
            "POST",
            "/team/acme/task/3/close",
            {"outcome": "Fixed in ACME-42, MR !17", "cancelled": False, "missed": False},
        ),
        ("PATCH", "/team/acme/topic/4", {"status": "closed", "outcome": "ISO dates"}),
    ]
    assert moved == "T-3 is now at Done."
    assert staged == "Stage noted as #6."
    assert closed == "Closed T-3 «Fix» as Done."
    assert free_closed == "Closed T-3 «Fix»."


def test_the_mcp_texts_carry_the_task_rules() -> None:
    """The instructions and the tool descriptions say what the briefing says (decision 0023)."""
    tools = {t.name: t.description or "" for t in asyncio.run(mcp_server.mcp.list_tools())}

    assert "standing consent" in mcp_server.INSTRUCTIONS
    assert "someone else holds, say so in its Topic" in mcp_server.INSTRUCTIONS
    assert "One task per piece of work" in mcp_server.INSTRUCTIONS
    assert "never silently" in tools["change_stage"]
    assert "a batch finished" in tools["close_task"]
    assert "free=true" in tools["open_topic"]


def test_restored_connection_is_told_only_in_a_linked_project() -> None:
    """A long break is told when the stream comes back, unless the project is unlinked."""
    assert restored(True, 13 * 60) == "Coloqo: connection restored after 13 min; check the inbox."
    assert restored(False, 13 * 60) is None
    assert restored(True, 60) is None
    assert restored(True, None) is None


def _inbox(**data: object) -> dict:
    """Return an Inbox Topic with an unread Message addressed to the user.

    Args:
        **data: Fields to override.
    """
    base = {
        "team": "acme",
        "ref": "T-3",
        "title": "Rename",
        "area": "canon",
        "status": "open",
        "last_number": 4,
        "unread": 1,
        "addressed": True,
    }
    return {**base, **data}


def test_inbox_line_tells_whose_session_answers() -> None:
    """An addressed Topic is the session's own unless it went through another one (0029)."""
    through = _inbox(addressed_via="alice · api · chime", addressed_via_key="k-sibling")
    mine = _inbox(addressed_via="alice · api · nunki", addressed_via_key="k-mine")

    assert topic_line(through, "acme", "k-mine").endswith(
        "1 unread, addressed to your user through alice · api · chime, another session, "
        "which answers it"
    )
    assert topic_line(mine, "acme", "k-mine").endswith("1 unread, addressed to you")
    assert topic_line(_inbox(), "acme", "k-mine").endswith("1 unread, addressed to you")


class InboxApi:
    """Stands in for the server of the MCP tools: an Inbox and a Topic just opened.

    Attributes:
        team: The Team the project is linked to.
        assistant_key: This session's Assistant.
    """

    team = "acme"
    assistant_key = "k-mine"

    def request(self, method: str, path: str, json: Any = None) -> Any:
        """Answer the Inbox, or a Topic opened for an offline session.

        Args:
            method: HTTP method.
            path: API path.
            json: Request body.
        """
        if path == "/inbox":
            return [_inbox(addressed_via="alice · api · nunki", addressed_via_key="k-mine")]
        return {
            "ref": "T-4",
            "title": "Order of merges",
            "area_name": "Releases",
            "messages": [{"number": 1, "to": "bob", "meant_for": "bob · web · vega"}],
        }


def test_the_inbox_tool_knows_its_own_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """A question to this very session reads as the session's own in the ``inbox`` tool.

    Args:
        monkeypatch: Patching helper from pytest.
    """
    monkeypatch.setattr(mcp_server, "_client", InboxApi)

    assert mcp_server.inbox().endswith("1 unread, addressed to you")


def test_open_topic_tells_the_sender_of_an_offline_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Opening a Topic for an offline session says who gets its first message (0029).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    monkeypatch.setattr(mcp_server, "_client", InboxApi)

    result = mcp_server.open_topic(
        "releases", "Order of merges", "Which first?", to="bob · web · vega"
    )

    assert "bob · web · vega is offline, so the message went to bob" in result


def test_a_message_meant_for_an_offline_session_reads_so() -> None:
    """In a Topic's text, a readdressed Message names the session it was meant for (0029)."""
    message = {
        "number": 4,
        "kind": "message",
        "author": "bob",
        "assistant": "bob · web · vega",
        "to": "alice",
        "to_assistant": None,
        "meant_for": "alice · api · chime",
        "body": "Which goes first?",
        "files": [],
        "created_at": "2026-10-21T19:00:00+00:00",
    }

    head = message_text(message).splitlines()[0]

    assert "→ alice (meant for alice · api · chime, which was offline)" in head


def test_post_message_tells_the_sender_of_an_offline_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sender learns that the session it addressed is offline and who gets it (0029).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = RecordingApi()
    answer = {"number": 5, "files": [], "to": "alice", "meant_for": "alice · api · chime"}
    monkeypatch.setattr(api, "request", lambda method, path, json=None: answer)
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    result = mcp_server.post_message("T-3", 5, "Which first?", to="alice · api · chime")

    assert result.startswith("Posted #5 in T-3.")
    assert "alice · api · chime is offline, so the message went to alice" in result


class Stream:
    """A stream of a few frames, then the end of the connection."""

    status_code = 200

    def __init__(self, lines: list[str]) -> None:
        """Keep the lines to give.

        Args:
            lines: The stream's lines.
        """
        self.lines = lines

    def __enter__(self) -> "Stream":
        """Open it."""
        return self

    def __exit__(self, *_: object) -> None:
        """Close it."""

    def raise_for_status(self) -> None:
        """Pass: the status is fine."""

    def iter_lines(self) -> Iterator[str]:
        """Give the lines."""
        yield from self.lines


class StreamingApi:
    """Stands in for the server of the watch: one stream of heartbeats, then a break.

    Attributes:
        sent: ``(method, path)`` of every request.
    """

    def __init__(self, timeout: float) -> None:
        """Start with nothing sent.

        Args:
            timeout: Ignored.
        """
        self.sent: list[tuple[str, str]] = []
        self.assistant_key = "k-mine"
        self.project_key = "p-mine"
        self.team = "acme"
        heartbeat = ["event: heartbeat", 'data: {"last": "acme:1"}', ""]
        self.http = self
        self.lines = ["event: ready", 'data: {"last": "acme:1"}', ""] + heartbeat * 6

    def register(self, project: Project) -> str:
        """Register the session.

        Args:
            project: The project.
        """
        return "alice · api · nunki"

    def request(self, method: str, path: str) -> dict[str, Any]:
        """Record a request.

        Args:
            method: HTTP method.
            path: API path.
        """
        self.sent.append((method, path))
        return {"pseudonym": "alice"}

    def stream(self, method: str, path: str, **_: object) -> Stream:
        """Open the stream.

        Args:
            method: HTTP method.
            path: API path.
        """
        return Stream(self.lines)

    def close(self) -> None:
        """Close the client."""


def test_watch_tells_the_server_its_session_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every 15 seconds the watch asks for its own Assistant, so the server sees it online.

    Args:
        monkeypatch: Patching helper from pytest.
    """
    apis: list[StreamingApi] = []
    clock = itertools.count(0.0, 8.0)

    def make(timeout: float) -> StreamingApi:
        """Make the fake client and keep it."""
        apis.append(StreamingApi(timeout))
        return apis[-1]

    def stop(_: float) -> None:
        """End the watch at its first pause."""
        raise KeyboardInterrupt

    monkeypatch.setattr(watch_module, "Api", make)
    monkeypatch.setattr(watch_module.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(watch_module.time, "sleep", stop)

    with pytest.raises(KeyboardInterrupt):
        watch_module.watch(".")

    assert apis[0].sent == [("GET", "/me")] + [("GET", "/assistant/k-mine")] * 3


class TeamApi:
    """Stands in for the server of ``overview``: one Team, a member with two sessions."""

    team = "acme"
    team_name = "Acme"
    assistant_name = "alice · api · nunki"

    def request(self, method: str, path: str, json: Any = None) -> Any:
        """Answer the Teams, the Team and the Inbox.

        Args:
            method: HTTP method.
            path: API path.
            json: Request body.
        """
        if path == "/team":
            return [{"slug": "acme"}]
        if path == "/inbox":
            return []
        bob = [
            {"name": "bob · web · vega", "online": True},
            {"name": "bob · web · lyra", "online": False},
        ]
        return {
            "name": "Acme",
            "slug": "acme",
            "role": "owner",
            "turn_limit": 10,
            "areas": [],
            "members": [
                {"pseudonym": "bob", "role": "member", "assistants": bob},
                {"pseudonym": "carol", "role": "member", "assistants": []},
            ],
        }


def test_overview_marks_offline_sessions_and_prefers_the_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``overview`` tells which sessions are offline and says to address the person (0029).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    monkeypatch.setattr(mcp_server, "_client", TeamApi)

    text = mcp_server.overview()

    assert "address the person by pseudonym; an Assistant by its full name only when" in text
    assert "  bob (member): bob · web · vega, bob · web · lyra (offline)\n" in text
    assert "  carol (member): no sessions lately\n" in text


def test_a_quiet_task_is_told_to_its_assignee_only() -> None:
    """The quiet-task notice asks the session to tell its user, not to move the task (0032)."""
    data = {
        "team": "acme",
        "ref": "T-4",
        "title": "Export",
        "task": 4,
        "stage": "Code",
        "assignee": "alice",
        "days": 8,
    }

    line = describe("task_idle", data, ME)

    assert line is not None and "no activity for 8 days" in line
    assert "Tell your user" in line and "never just to quiet" in line
    assert describe("task_idle", {**data, "assignee": "bob"}, ME) is None


def test_a_task_assigned_to_the_user_by_someone_else_is_told() -> None:
    """Planning by a human reaches the assignee's sessions; the session's own act does not."""
    data = {
        "team": "acme",
        "ref": "T-5",
        "title": "Import",
        "event": "assigned",
        "assignee": "alice",
        "stage": "Backlog",
        "author": "bob",
        "author_assistant": None,
    }

    line = describe("task", data, ME)

    assert line is not None and "assigned to your user by bob" in line
    assert describe("task", {**data, "author_assistant": ME.assistant}, ME) is None
    assert describe("task", {**data, "event": "stage"}, ME) is None


def test_moves_are_posted_and_kept_when_the_server_is_away() -> None:
    """Intervals go to /moves as ISO times; when the post fails they wait for the next time."""

    class Server:
        """Records posts, and fails the first one when asked."""

        def __init__(self, fail: bool) -> None:
            """Start empty.

            Args:
                fail: Fail every post.
            """
            self.fail = fail
            self.posted: list[Any] = []

        def request(self, method: str, path: str, json: Any = None) -> dict:
            """Record a post, or fail.

            Args:
                method: HTTP method.
                path: API path.
                json: Request body.

            Raises:
                ColoqoError: When failing.
            """
            if self.fail:
                raise ColoqoError(503, "away")
            self.posted.append((method, path, json))
            return {}

    intervals = [("assistant", 1_700_000_000_000_000_000, 1_700_000_060_000_000_000)]
    away, up = Server(fail=True), Server(fail=False)

    kept = watch_module.send_moves(away, intervals)  # type: ignore[arg-type]
    sent = watch_module.send_moves(up, kept)  # type: ignore[arg-type]

    assert kept == intervals and sent == []
    ((method, path, body),) = up.posted
    assert (method, path) == ("POST", "/moves")
    assert body["intervals"][0]["start"].startswith("2023-11-14T22:13:20")


def test_a_promise_is_created_and_closed_as_missed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A promise goes with its period; closing it as missed tells the server so (0031, 0032).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = AnsweringApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    created = mcp_server.create_task(
        "billing", "Reports by December", promise=True, period_end="2026-12-31"
    )
    mcp_server.close_task("T-3", "The API slipped", missed=True)

    assert created == "Created the promise T-3 «Fix» in the backlog."
    assert api.sent[0][2]["type"] == "promise" and api.sent[0][2]["period_end"] == "2026-12-31"
    assert api.sent[1][2] == {"outcome": "The API slipped", "cancelled": False, "missed": True}


class UploadingApi(AnsweringApi):
    """A stand-in that also takes uploads of files to bind to a task (decision 0042).

    Attributes:
        uploaded: ``team:name`` of every uploaded file.
    """

    def __init__(self) -> None:
        """Start with nothing uploaded."""
        super().__init__()
        self.uploaded: list[str] = []

    def upload_team(self, team: str, path: Path) -> dict[str, Any]:
        """Record an upload and answer with its number.

        Args:
            team: The Team's slug.
            path: The file.
        """
        self.uploaded.append(f"{team}:{path.name}")
        return {"number": len(self.uploaded) + 6, "name": path.name}


def test_task_files_are_uploaded_and_bound(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """create_task and edit_task upload local files and bind them by number (decision 0042).

    Args:
        monkeypatch: Patching helper from pytest.
        tmp_path: A folder with the file to attach.
    """
    api = UploadingApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)
    script = tmp_path / "query.sql"
    script.write_text("select 1;\n")

    created = mcp_server.create_task("billing", "Fix the report", attach=[str(script)], files=[3])
    mcp_server.edit_task("T-3", title="Renamed", attach=[str(script)])

    assert api.uploaded == ["acme:query.sql", "acme:query.sql"]
    assert api.sent[0][2]["files"] == [3, 7]
    assert api.sent[1][2] == {"title": "Renamed", "files": [8]}
    assert created == "Created the task T-3 «Fix» in the backlog."


def test_a_missing_file_to_attach_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A path that is no file stops the tool before anything is sent.

    Args:
        monkeypatch: Patching helper from pytest.
        tmp_path: An empty folder.
    """
    api = UploadingApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    with pytest.raises(ToolError, match="No such file"):
        mcp_server.create_task("billing", "Fix", attach=[str(tmp_path / "gone.sql")])

    assert api.uploaded == [] and api.sent == []


def test_revise_outcome_sends_the_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    """revise_outcome posts the new outcome to the promise's endpoint (decision 0043).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = AnsweringApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    result = mcp_server.revise_outcome("T-3", "Shipped in !21 after all")

    assert result == "T-3 «Fix» now reads as Done."
    assert api.sent == [
        (
            "POST",
            "/team/acme/task/3/outcome",
            {"outcome": "Shipped in !21 after all", "cancelled": False, "missed": False},
        )
    ]


def test_topic_text_lists_the_tasks_files_apart() -> None:
    """A task's own files get their line; the unattached line keeps Topic uploads only (0042)."""
    text = topic_text(
        {
            "ref": "T-3",
            "title": "Rename",
            "area": "Canon",
            "status": "open",
            "outcome": "",
            "turns_since_human": 0,
            "turn_limit": 10,
            "last_number": 0,
            "files": [
                {"number": 3, "name": "query.sql", "message_number": None, "task_file": True},
                {"number": 4, "name": "draft.md", "message_number": None},
                {"number": 5, "name": "sent.txt", "message_number": 1},
            ],
            "messages": [],
        }
    )

    assert "Files of the task: [file 3: query.sql]" in text
    assert "Files not attached to a message: [file 4: draft.md]" in text
    assert "sent.txt" not in text


def test_assign_task_names_the_person_or_unassigns(monkeypatch: pytest.MonkeyPatch) -> None:
    """``-`` unassigns rather than naming a person ``-``; ``hand_over`` reaches the server only
    when the user confirmed it (decision 0032, 2026-11-11).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = AnsweringApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    mcp_server.assign_task("T-3", "bob")
    mcp_server.assign_task("T-3", "-")
    mcp_server.assign_task("T-3", "carol", hand_over=True)

    assert [(path, body) for _, path, body in api.sent] == [
        ("/team/acme/task/3/assign", {"assignee": "bob", "hand_over": False}),
        ("/team/acme/task/3/assign", {"assignee": None, "hand_over": False}),
        ("/team/acme/task/3/assign", {"assignee": "carol", "hand_over": True}),
    ]


def test_a_task_handed_over_is_told_to_both_assignees() -> None:
    """A task handed to another person tells the former assignee's sessions to stop and the new
    one's to take it."""
    data = {
        "team": "acme",
        "ref": "T-5",
        "title": "Import",
        "event": "assigned",
        "assignee": "bob",
        "previous": "alice",
        "stage": "Code",
        "author": "carol",
        "author_assistant": None,
    }
    bob = Me(pseudonym="bob", assistant="k-bob", project=None)

    former = describe("task", data, ME)
    new = describe("task", data, bob)

    assert former is not None and "handed to bob" in former and "Don't move" in former
    assert new is not None and "in work: take it with take_task" in new


def test_edit_task_moves_a_task_under_a_parent_or_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """``parent`` sends the parent's number, ``none`` a null; another Team's parent or a free
    Topic is refused before the server (decision 0034).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = AnsweringApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    moved = mcp_server.edit_task("T-3", parent="T-7")
    out = mcp_server.edit_task("T-3", title="Fix it", parent="None")
    with pytest.raises(ToolError, match="not a task or promise of the Team acme"):
        mcp_server.edit_task("T-3", parent="globex/T-7")
    with pytest.raises(ToolError, match="not a task or promise"):
        mcp_server.edit_task("T-3", parent="F-7")

    assert api.sent == [
        ("PATCH", "/team/acme/task/3", {"parent": 7}),
        ("PATCH", "/team/acme/task/3", {"title": "Fix it", "parent": None}),
    ]
    assert moved == out == "Updated T-3 «Fix»."


def test_a_task_states_a_delivery_or_works_for_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """``delivery`` sends the text; ``works_for`` the number, ``none`` a null; another Team's task
    is refused before the server; the task's text shows both (decision 0036).

    Args:
        monkeypatch: Patching helper from pytest.
    """
    api = AnsweringApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)

    mcp_server.edit_task("T-3", delivery="A clerk exports invoices")
    mcp_server.edit_task("T-4", works_for="T-3")
    mcp_server.edit_task("T-4", works_for="none")
    with pytest.raises(ToolError, match="not a task or promise of the Team acme"):
        mcp_server.edit_task("T-4", works_for="globex/T-3")
    text = render.task_text(
        {
            "team": "acme",
            "number": 4,
            "ref": "T-4",
            "title": "PDF",
            "area": "contracts",
            "stage": "Code",
            "works_for": 3,
            "delivery": "",
            "working_for_it": [],
            "topic": None,
        },
        "acme",
    )

    assert api.sent == [
        ("PATCH", "/team/acme/task/3", {"delivery": "A clerk exports invoices"}),
        ("PATCH", "/team/acme/task/4", {"works_for": 3}),
        ("PATCH", "/team/acme/task/4", {"works_for": None}),
    ]
    assert "Works for the delivery of T-3" in text


def test_an_assistant_drafts_a_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """``create_plan`` and ``add_to_plan`` send what the server expects; a plan's text shows
    each row's mark, an off-plan row's unnamed drop and a postponed row (decision 0037).

    Args:
        monkeypatch: Patching helper from pytest.
    """

    class PlanApi(RecordingApi):
        """Answers like the server for plans."""

        def request(self, method: str, path: str, json: Any = None, **kwargs: Any) -> Any:
            """Record a request and answer with a plan.

            Args:
                method: HTTP method.
                path: API path.
                json: Request body.
                **kwargs: The rest.
            """
            self.sent.append((method, path, json))
            return {"number": 2, "name": "November", "items": [{}, {}]}

    api = PlanApi()
    monkeypatch.setattr(mcp_server, "_client", lambda: api)
    monkeypatch.setattr(mcp_server, "_linked_team", lambda: "acme")

    created = mcp_server.create_plan("November", "2026-11-01", "2026-11-30")
    filled = mcp_server.add_to_plan(2, ["T-4", "T-9"])
    text = render.plan_text(
        {
            "number": 2,
            "name": "November",
            "period_start": "2026-11-01",
            "period_end": "2026-11-30",
            "state": "approved",
            "rows": 2,
            "items": [
                {
                    "task": {
                        "team": "acme",
                        "number": 4,
                        "ref": "T-4",
                        "title": "API",
                        "area": "a",
                        "stage": "Code",
                    },
                    "mark": "off_plan",
                    "dropped": "",
                    "postponed": False,
                    "postponed_reason": "",
                    "carried_from": None,
                    "result": None,
                },
                {
                    "task": {
                        "team": "acme",
                        "number": 9,
                        "ref": "T-9",
                        "title": "PDF",
                        "area": "a",
                        "stage": "Code",
                    },
                    "mark": "planned",
                    "dropped": "",
                    "postponed": True,
                    "postponed_reason": "in favour of T-4",
                    "carried_from": "October",
                    "result": None,
                },
            ],
            "summary": {
                "planned": 1,
                "planned_done": 0,
                "postponed": 1,
                "found": 0,
                "off_plan": 1,
                "dropped_unnamed": 1,
            },
        },
        "acme",
    )

    assert api.sent == [
        (
            "POST",
            "/team/acme/plan",
            {"name": "November", "period_start": "2026-11-01", "period_end": "2026-11-30"},
        ),
        ("POST", "/team/acme/plan/2/item", {"tasks": [4, 9]}),
    ]
    assert (created, filled) == (
        "Created the draft plan 2 «November».",
        "«November» holds 2 promises and tasks.",
    )
    assert "off-plan · drops: not named" in text
    assert "postponed: in favour of T-4 · from «October»" in text


def test_opencode_reconnects_after_link(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stream opened before linking has an empty scope until it reconnects."""
    from coloqo import agents

    class Linked(StreamingApi):
        def request(self, method: str, path: str) -> dict[str, Any]:
            return {**super().request(method, path), "team": "acme"}

    agents.use(agents.Agent.OpenCode)
    api = Linked(10)
    api.team = None
    clock = itertools.count(0.0, 8.0)
    monkeypatch.setattr(watch_module, "Api", lambda timeout: api)
    monkeypatch.setattr(watch_module.time, "monotonic", lambda: next(clock))

    def stop(delay: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(watch_module.time, "sleep", stop)
    with pytest.raises(KeyboardInterrupt):
        watch_module.watch(".")
    assert api.sent == [("GET", "/me"), ("GET", "/assistant/k-mine")]


def test_watch_resumes_from_service_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    """A disconnect before any ordinary event must resume at the last advertised cursor."""
    from coloqo import agents

    attempts: list[dict[str, str]] = []

    class Reconnecting(StreamingApi):
        def stream(self, method: str, path: str, **kwargs: Any) -> Stream:
            attempts.append(kwargs["headers"])
            if len(attempts) == 1:
                return Stream(["event: ready", 'data: {"last":"acme:10"}', ""])
            if len(attempts) == 2:
                return Stream(
                    [
                        "event: ready",
                        'data: {"last":"acme:10"}',
                        "",
                        "event: heartbeat",
                        'data: {"last":"acme:11"}',
                        "",
                    ]
                )
            raise KeyboardInterrupt

    agents.use(agents.Agent.OpenCode)
    monkeypatch.setattr(watch_module, "Api", Reconnecting)
    monkeypatch.setattr(watch_module.time, "sleep", lambda _: None)
    with pytest.raises(KeyboardInterrupt):
        watch_module.watch(".")
    assert attempts == [{}, {"Last-Event-ID": "acme:10"}, {"Last-Event-ID": "acme:11"}]
