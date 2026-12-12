"""The watch: holds the event stream and prints a line per event for this Assistant.

Claude Code runs it as a plugin monitor; each printed line reaches the session as a
notification (decision 0006). An event is a signal: the Assistant reads the content with
its tools.
"""

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from coloqo import agents, focus, trail
from coloqo.api import Api, ColoqoError, NotLoggedIn, Project, session_id
from coloqo.hooks import LOGIN_HINT

SILENCE_SECONDS = 45
"""No event and no heartbeat for this long means the connection is dead (decision 0006)."""

NOTICE_AFTER_SECONDS = 180
"""A break longer than this is reported to the session once the stream is back."""

ALIVE_SECONDS = 10
"""The watch tells the server its session runs at each heartbeat, which comes every 15 s: a
threshold equal to the heartbeat made every second call fall short by the call's own latency. A
minute of silence means the session does not run (decision 0029)."""

MOVES_MAX = 500
"""The most move intervals kept unsent while the server cannot be reached."""


def say(line: str) -> None:
    """Print one notification line for the session.

    Args:
        line: The text.
    """
    print(line, flush=True)


def frames(lines: Iterator[str]) -> Iterator[tuple[str | None, str, dict[str, Any]]]:
    """Parse Server-Sent Events into ``(id, event, data)``.

    Args:
        lines: Lines of the stream without line ends.
    """
    event_id, kind, data = None, "message", []
    for line in lines:
        if not line:
            if data:
                try:
                    payload = json.loads("\n".join(data))
                except ValueError:
                    payload = {}
                yield event_id, kind, payload
            event_id, kind, data = None, "message", []
        elif line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())


@dataclass
class Me:
    """Who this session is, to tell which events concern it (decision 0024).

    Attributes:
        pseudonym: Its person, as Messages address them.
        assistant: Its Assistant's key.
        project: Its project's key, shared with the project's other sessions.
    """

    pseudonym: str | None
    assistant: str
    project: str | None


def notify(line: str, kind: str, data: dict[str, Any], me: Me, team: str | None) -> None:
    """Frame one OpenCode notification, keeping the fields needed to recheck its focus."""
    if agents.current() is agents.Agent.OpenCode:
        fields = ("assistants", "holder", "from", "to_assistant", "assignee", "previous", "author")
        event = {
            "text": line,
            "team": team,
            "kind": kind,
            "data": {key: data[key] for key in fields if key in data},
            "pseudonym": me.pseudonym,
        }
        say(json.dumps(event))
    else:
        say(line)


def describe(kind: str, data: dict[str, Any], me: Me) -> str | None:
    """Return the line for an event, or ``None`` when it does not concern this session.

    Another session, of this project or not, is another participant: its Messages and its
    closing reach this one like anyone's.

    Args:
        kind: Event kind.
        data: Event data.
        me: This session.
    """
    if "team" not in data:
        # An event written before the server named Topics per Team: nothing to point at.
        return None
    topic = f"{data.get('ref')} «{data.get('title')}»"
    to_me = data.get("to_assistant") == me.assistant or (
        data.get("to") == me.pseudonym and data.get("to_assistant") is None
    )
    # Addressed to the user through another of their sessions: that one answers (0029).
    sibling = data.get("to") == me.pseudonym and data.get("to_assistant") not in (
        None,
        me.assistant,
    )
    other = data.get("to_assistant_name") or "another session"
    meant = f" (meant for {data['meant_for']}, which is offline)" if data.get("meant_for") else ""
    if kind == "topic":
        if data.get("author_assistant") == me.assistant:
            return None
        if to_me:
            return (
                f"Coloqo: {data.get('author')} opened {topic} in Area «{data.get('area')}» "
                f"addressed to you{meant} — read_topic {data.get('ref')}"
            )
        if sibling:
            return (
                f"Coloqo: {data.get('author')} opened {topic} in Area «{data.get('area')}» "
                f"for {other}, another session of your user; it answers."
            )
        return (
            f"Coloqo: new topic {topic} in Area «{data.get('area')}» by {data.get('author')} — "
            f"read_topic {data.get('ref')} if it concerns your work."
        )
    if kind == "message":
        if data.get("author_assistant") == me.assistant or data.get("number") == 1:
            # The opening Message comes with its Topic's event.
            return None
        if data.get("kind") == "taken":
            if data.get("from") != me.assistant:
                return None
            return (
                f"Coloqo: {data.get('assistant')} took {topic} over from you; you no longer "
                "hold it."
            )
        if data.get("kind") in ("stage", "closed"):
            # Stage lines are for the web and read_topic; closing comes as topic_status.
            return None
        author = data.get("assistant") or f"{data.get('author')} (human)"
        if sibling:
            return (
                f"Coloqo: {topic} — message #{data.get('number')} from {author} for {other}, "
                "another session of your user; it answers."
            )
        involved = me.assistant in (data.get("assistants") or [])
        if not (to_me or (involved and data.get("to") in (None, me.pseudonym))):
            return None
        target = f" to you{meant}" if to_me else ""
        return (
            f"Coloqo: {topic} — message #{data.get('number')} from {author}{target}. "
            f"read_topic {data.get('ref')} after={int(data.get('number') or 1) - 1}"
        )
    if kind == "topic_status" and data.get("automatic"):
        return f"Coloqo: {topic} was closed for inactivity; writing in it reopens it."
    if kind == "topic_status" and data.get("holder") == me.assistant:
        if data.get("author_assistant") == me.assistant:
            return None
        outcome = f": {data['outcome']}" if data.get("outcome") else ""
        return f"Coloqo: {topic} was {data.get('status')} by {data.get('author')}{outcome}."
    if kind == "task" and data.get("event") == "assigned":
        if data.get("author_assistant") == me.assistant:
            return None
        if data.get("previous") == me.pseudonym and data.get("assignee") != me.pseudonym:
            # Handed over, e.g. while its assignee was away: this session stops moving it.
            return (
                f"Coloqo: {topic} was handed to {data.get('assignee') or 'nobody'} by "
                f"{data.get('author')}; it is no longer your user's. Don't move or close it; tell "
                "your user in one line."
            )
        if data.get("assignee") != me.pseudonym:
            return None
        work = " It is in work: take it with take_task" if data.get("previous") else " Take it"
        return (
            f"Coloqo: {topic} was assigned to your user by {data.get('author')}, stage "
            f"{data.get('stage')}.{work} only when your user says so; mention it to them."
        )
    if kind == "task_idle":
        if data.get("assignee") != me.pseudonym:
            return None
        return (
            f"Coloqo: {topic} has had no activity for {data.get('days')} days (stage "
            f"{data.get('stage')}). Tell your user in one line and ask whether it waits, has "
            "moved on or is done; move or close it only by what they say, never just to quiet "
            "this notice."
        )
    if kind == "topic_idle":
        mine = data.get("holder") == me.assistant
        sibling = (
            me.project is not None
            and data.get("holder_project") == me.project
            and not data.get("holder_live")
        )
        if not (mine or sibling):
            return None
        whose = "" if mine else " (held by another session of this project)"
        return (
            f"Coloqo: {topic}{whose} closes for inactivity on {str(data.get('closes_at'))[:10]}. "
            "If the work goes on, note_stage; if it is done, close_topic with the outcome"
            + ("." if mine else "; take it over with hold_topic first.")
        )
    return None


def deliver(kind: str, data: dict[str, Any], me: Me) -> str | None:
    """Return the line to print for an event in this session, or ``None``.

    The line must concern this session, and its focus must let it through (decision 0022);
    the focus is read anew for each event, so a change applies at once.

    Args:
        kind: Event kind.
        data: Event data.
        me: This session.
    """
    line = describe(kind, data, me)
    if line and focus.allows(focus.load(), kind, data, me.assistant, me.pseudonym):
        return line
    return None


def restored(linked: bool, broken_for: float | None) -> str | None:
    """Return the line about a connection restored after a long break, or ``None``.

    An unlinked project is told nothing (decision 0020), not even this.

    Args:
        linked: The project is linked to a Team.
        broken_for: Seconds the connection was broken; ``None`` when it was not.
    """
    if not linked or broken_for is None or broken_for <= NOTICE_AFTER_SECONDS:
        return None
    return f"Coloqo: connection restored after {int(broken_for // 60)} min; check the inbox."


def send_moves(api: Api, intervals: list[trail.Interval]) -> list[trail.Interval]:
    """Post move intervals to the server; return those to try again later.

    Args:
        api: The client, acting as the session's Assistant.
        intervals: Intervals not yet sent, oldest first.
    """
    if not intervals:
        return []
    payload = [
        {
            "move": move,
            "start": _iso(start),
            "end": _iso(end),
        }
        for move, start, end in intervals[-MOVES_MAX:]
    ]
    try:
        api.request("POST", "/moves", json={"intervals": payload})
    except ColoqoError:
        return intervals[-MOVES_MAX:]
    return []


def _iso(nanoseconds: int) -> str:
    """Return a moment in nanoseconds since the epoch as ISO 8601 in UTC.

    Args:
        nanoseconds: The moment.
    """
    return datetime.fromtimestamp(nanoseconds / 1e9, UTC).isoformat()


def watch(project_dir: str | None = None) -> None:
    """Hold the event stream for the project's Assistant until the session ends.

    Waits quietly while the computer is not logged in, and reconnects after breaks with the
    last event id, so nothing is missed (decision 0006). At each heartbeat it tells the server
    the session runs: a closed laptop leaves the stream open on the server's side for minutes, so
    the stream alone cannot tell (decision 0029); and it posts the intervals of whose move it was
    that the hooks logged since (decision 0033).

    Args:
        project_dir: The project; Claude Code's project or the current directory when omitted.
    """
    project = Project.detect(project_dir)
    session = session_id()
    moves = trail.MoveLog(session) if session else None
    unsent: list[trail.Interval] = []
    last_id: str | None = None
    alive = 0.0
    hinted = False
    broken_since: float | None = None
    delay = 1.0
    while True:
        api = Api(timeout=10)
        try:
            api.register(project)
            assert api.assistant_key is not None
            me = Me(api.request("GET", "/me")["pseudonym"], api.assistant_key, api.project_key)
            alive = time.monotonic()
            linked = api.team is not None
            headers = {"Last-Event-ID": last_id} if last_id else {}
            timeout = httpx.Timeout(10, read=SILENCE_SECONDS)
            with api.http.stream("GET", "/api/events", headers=headers, timeout=timeout) as stream:
                if stream.status_code == 401:
                    raise NotLoggedIn(401, "revoked")
                stream.raise_for_status()
                for event_id, kind, data in frames(stream.iter_lines()):
                    if time.monotonic() - alive >= ALIVE_SECONDS:
                        # The heartbeat comes every 15 s, so this runs at each one.
                        current = api.request("GET", f"/assistant/{me.assistant}")
                        # The server fixes the set of Teams at stream creation.
                        if (
                            agents.current() is agents.Agent.OpenCode
                            and current["team"] != api.team
                        ):
                            last_id, delay = None, 1.0
                            project = Project.detect(project_dir)
                            break
                        alive = time.monotonic()
                        if moves is not None and linked:
                            unsent = send_moves(api, unsent + moves.take())
                    # Service frames have no SSE id. Their cursor is the only resume
                    # point if the stream breaks before its first ordinary event.
                    if kind in ("ready", "heartbeat") and isinstance(data.get("last"), str):
                        last_id = data["last"]
                    if kind == "ready":
                        line = restored(
                            linked, time.monotonic() - broken_since if broken_since else None
                        )
                        if line:
                            notify(line, "restored", {}, me, api.team)
                        broken_since, delay, hinted = None, 1.0, False
                        continue
                    if event_id:
                        last_id = event_id
                    line = deliver(kind, data, me)
                    if line:
                        notify(line, kind, data, me, api.team)
        except NotLoggedIn:
            if agents.current() is agents.Agent.OpenCode:
                # The briefing already carries the login hint. Never wake a model for it.
                return
            if not hinted:
                say(LOGIN_HINT)
                hinted = True
            delay = 60.0
        except (ColoqoError, httpx.HTTPError):
            broken_since = broken_since or time.monotonic()
            delay = min(delay * 2, 60.0)
        finally:
            api.close()
        time.sleep(delay)
