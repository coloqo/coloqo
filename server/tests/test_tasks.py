"""Tests of the tracker: tasks, stages, waits, closing, planning, names (decisions 0031-0033)."""

import threading
from collections.abc import Callable
from datetime import timedelta
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from coloqo_server.security import now
from coloqo_server.settings import Settings
from tests.conftest import Plugin, Setup, _connect

NEW = "0.7.0"
"""A plugin release that knows tasks and free Topics."""


@pytest.fixture
def new(setup: Setup, plugin: Callable[..., Plugin]) -> tuple[Plugin, Plugin]:
    """Give Alice and Bob Assistants of a plugin that knows tasks.

    Args:
        setup: The Team.
        plugin: Factory of plugin installations.
    """
    return (
        plugin(setup.alice, "billing-api", setup.team, session="n1", version=NEW),
        plugin(setup.bob, "web", setup.team, session="n2", version=NEW),
    )


def _task(setup: Setup, assistant: Plugin, title: str = "Rename field amount") -> dict:
    """Open a Topic for a new task, as new work with no task.

    Args:
        setup: The Team.
        assistant: The Assistant opening it.
        title: The task's title.
    """
    response = assistant.client.post(
        f"/api/team/{setup.team}/topic",
        json={"area": setup.area, "title": title, "body": "Taking it", "issue": "ACME-42"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _path(setup: Setup, number: int) -> str:
    """Return a task's address in the API.

    Args:
        setup: The Team.
        number: The task's number.
    """
    return f"/api/team/{setup.team}/task/{number}"


def _tracker(setup: Setup) -> None:
    """Turn the Team's tracker on.

    Args:
        setup: The Team.
    """
    response = setup.alice.patch(f"/api/team/{setup.team}", json={"tracker": True})
    assert response.json()["tracker"] is True


def test_opening_a_topic_for_work_creates_a_task_in_work(
    setup: Setup, new: tuple[Plugin, Plugin]
) -> None:
    """A Topic for new work is a task in its first stage of work, assigned to the opener's human.

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    opened = _task(setup, alice)
    task = setup.alice.get(_path(setup, opened["number"])).json()

    assert (opened["kind"], opened["ref"], opened["stage"]) == ("task", "T-1", "Analysis")
    assert (task["assignee"], task["category"], task["has_topic"]) == (
        "alice",
        "in_progress",
        True,
    )
    assert task["links"] == [{"key": "ACME-42", "url": ""}]
    assert task["started_at"] is not None
    assert [e["kind"] for e in task["timeline"]] == ["created", "stage", "assigned", "linked"]
    assert task["timeline"][2]["data"] == {"to": "alice"}
    assert task["topic"]["messages"][0]["body"] == "Taking it"


def test_free_topics_and_tasks_are_numbered_apart(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """A free Topic is F-1 even after tasks T-1 and T-2; each series has its own counter.

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    _task(setup, alice)
    _task(setup, alice, "Second")
    free = alice.client.post(
        f"/api/team/{setup.team}/topic",
        json={"area": setup.area, "title": "Date format?", "body": "?", "free": True},
    ).json()
    listed = setup.alice.get(f"/api/team/{setup.team}/topic", params={"kind": "free"}).json()

    assert (free["kind"], free["ref"], free["number"], free["task"]) == ("free", "F-1", 1, None)
    assert [t["ref"] for t in listed] == ["F-1"]
    assert setup.alice.get(f"/api/team/{setup.team}/topic/1").json()["ref"] == "F-1"
    assert setup.alice.get(f"/api/team/{setup.team}/task/1/topic").json()["ref"] == "T-1"


def test_an_old_plugin_sees_no_free_topic(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """A plugin older than the tracker reads /topic/N as T-N and never sees a free Topic.

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    _task(setup, alice)
    alice.client.post(
        f"/api/team/{setup.team}/topic",
        json={"area": setup.area, "title": "Date format?", "body": "?", "to": "bob", "free": True},
    )
    old = setup.bob_web.client

    listed = old.get(f"/api/team/{setup.team}/topic").json()
    inbox = old.get("/api/inbox").json()
    read = old.get(f"/api/team/{setup.team}/topic/1").json()
    asked_free = old.post(
        f"/api/team/{setup.team}/topic",
        json={"area": setup.area, "title": "Q", "body": "?", "free": True},
    ).json()

    assert [t["ref"] for t in listed] == ["T-1"]
    assert inbox == []
    assert read["ref"] == "T-1"
    assert asked_free["ref"] == "T-2"


def test_planning_needs_the_tracker(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """Without the tracker no backlog and no assigning; with it, both (decision 0032).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    number = _task(setup, alice)["number"]
    body = {"area": setup.area, "title": "Found along the way"}

    refused = alice.client.post(f"/api/team/{setup.team}/task", json=body)
    unassign = setup.alice.post(f"{_path(setup, number)}/assign", json={"assignee": "bob"})
    _tracker(setup)
    created = alice.client.post(f"/api/team/{setup.team}/task", json=body)

    assert refused.json()["detail"]["code"] == "no_tracker"
    assert unassign.json()["detail"]["code"] == "no_tracker"
    assert created.status_code == 201, created.text
    task = created.json()
    assert (task["stage"], task["category"], task["assignee"]) == ("Backlog", "to_do", None)
    assert task["source"] == number
    assert task["timeline"][0]["data"]["source"] == number


def test_taking_a_task_assigns_moves_and_opens_its_topic(
    setup: Setup, new: tuple[Plugin, Plugin]
) -> None:
    """Taking a backlog task assigns it, moves it to work and opens its Topic; a task planned
    for another human is taken only by an explicit reassignment.

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, bob = new
    _tracker(setup)
    free = setup.alice.post(
        f"/api/team/{setup.team}/task", json={"area": setup.area, "title": "Free one"}
    ).json()
    planned = setup.alice.post(
        f"/api/team/{setup.team}/task",
        json={"area": setup.area, "title": "Bob's", "assignee": "bob"},
    ).json()

    taken = bob.client.post(f"{_path(setup, free['number'])}/take", json={}).json()
    refused = alice.client.post(f"{_path(setup, planned['number'])}/take", json={})
    reassigned = alice.client.post(
        f"{_path(setup, planned['number'])}/take", json={"reassign": True, "body": "Mine now"}
    ).json()

    assert (taken["assignee"], taken["stage"], taken["holder"]) == (
        "bob",
        "Analysis",
        bob.assistant,
    )
    assert taken["topic"]["messages"][0]["body"] == f"Took T-{free['number']}: Free one"
    assert refused.json()["detail"]["code"] == "assigned"
    assert (reassigned["assignee"], reassigned["topic"]["messages"][0]["body"]) == (
        "alice",
        "Mine now",
    )


def test_only_the_assignee_s_assistant_moves_a_task(
    setup: Setup, new: tuple[Plugin, Plugin]
) -> None:
    """Stages move by the assignee's Assistant; another Assistant or a human cannot (0032).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, bob = new
    number = _task(setup, alice)["number"]
    move = {"stage": "design"}

    by_bob = bob.client.post(f"{_path(setup, number)}/stage", json=move)
    by_human = setup.alice.post(f"{_path(setup, number)}/stage", json=move)
    unknown = alice.client.post(f"{_path(setup, number)}/stage", json={"stage": "Testing"})
    to_done = alice.client.post(f"{_path(setup, number)}/stage", json={"stage": "Done"})
    moved = alice.client.post(f"{_path(setup, number)}/stage", json=move)

    assert by_bob.json()["detail"]["code"] == "not_assignee"
    assert by_human.status_code == 403
    assert unknown.status_code == 422 and "Backlog, Analysis" in unknown.json()["detail"]
    assert to_done.status_code == 422
    assert (moved.json()["stage"], moved.json()["stage_kind"]) == ("Design", "design")


def test_a_skipped_stage_is_kept_with_its_reason(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """Passing a stage at once leaves it in the timeline and the Topic's feed (decision 0032).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    number = _task(setup, alice)["number"]
    path = _path(setup, number)
    alice.client.post(f"{path}/stage", json={"stage": "Design"})

    moved = alice.client.post(
        f"{path}/stage",
        json={
            "stage": "Agreement",
            "skip": {"Documentation": "no documentation changes"},
            "comment": "asked the lead",
        },
    )
    back = alice.client.post(f"{path}/stage", json={"stage": "Design"})
    task = setup.alice.get(path).json()

    assert moved.status_code == 200, moved.text
    assert back.status_code == 200
    skipped = [e for e in task["timeline"] if e["kind"] == "skipped"]
    assert [(e["data"]["stage"], e["data"]["reason"]) for e in skipped] == [
        ("Documentation", "no documentation changes")
    ]
    lines = [m["body"] for m in task["topic"]["messages"] if m["kind"] == "stage"]
    assert lines == [
        "Design",
        "Agreement (skipped Documentation: no documentation changes) — asked the lead",
        "Design",
    ]


def test_a_wait_stays_over_the_stage(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """A wait is a mark over the stage, with its start, end and reason (decision 0033).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    number = _task(setup, alice)["number"]
    path = _path(setup, number)

    waiting = alice.client.post(f"{path}/wait", json={"what": "a token from infra"}).json()
    resumed = alice.client.post(f"{path}/resume").json()
    task = setup.alice.get(path).json()

    assert (waiting["stage"], waiting["waiting"]) == ("Analysis", "a token from infra")
    assert (resumed["stage"], resumed["waiting"]) == ("Analysis", None)
    assert [e["kind"] for e in task["timeline"]][-2:] == ["waiting", "resumed"]


def test_a_finished_task_is_final(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """Closing finishes the task and its Topic; then nothing moves it (decision 0032).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    done = _task(setup, alice)["number"]
    cancelled = _task(setup, alice, "Not needed")["number"]

    no_outcome = alice.client.post(f"{_path(setup, done)}/close", json={"outcome": " "})
    closed = alice.client.post(
        f"{_path(setup, done)}/close", json={"outcome": "Merged in !17"}
    ).json()
    dropped = alice.client.post(
        f"{_path(setup, cancelled)}/close", json={"outcome": "Dup of T-1", "cancelled": True}
    ).json()
    again = alice.client.post(f"{_path(setup, done)}/close", json={"outcome": "x"})
    moved = alice.client.post(f"{_path(setup, done)}/stage", json={"stage": "Code"})
    taken = alice.client.post(f"{_path(setup, done)}/take", json={})
    message = setup.bob.post(f"{_path(setup, done)}/message", json={"number": 3, "body": "Why?"})
    task = setup.alice.get(_path(setup, done)).json()

    assert no_outcome.status_code == 422
    assert (closed["stage"], closed["outcome"], closed["finished_at"] is not None) == (
        "Done",
        "Merged in !17",
        True,
    )
    assert (dropped["stage"], dropped["category"]) == ("Cancelled", "finished")
    assert again.json()["detail"]["code"] == "finished"
    assert moved.json()["detail"]["code"] == "finished"
    assert taken.json()["detail"]["code"] == "finished"
    assert message.status_code == 201
    assert (task["stage"], task["topic"]["status"]) == ("Done", "closed")


def test_the_description_keeps_its_history(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """Every edit of the description is a timeline entry with the text (decision 0033).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    number = _task(setup, alice)["number"]
    path = _path(setup, number)

    alice.client.patch(path, json={"description": "Rename amount"})
    setup.alice.patch(path, json={"description": "Rename amount to total", "title": "Rename"})
    task = setup.alice.get(path).json()
    topic = setup.alice.get(f"{path}/topic").json()

    texts = [e["data"]["text"] for e in task["timeline"] if e["kind"] == "described"]
    assert texts == ["Rename amount", "Rename amount to total"]
    assert (task["description"], task["title"], topic["title"]) == (
        "Rename amount to total",
        "Rename",
        "Rename",
    )


def test_a_human_orders_tasks(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """A human places a task above another; an Assistant cannot (decision 0032).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    _tracker(setup)
    for title in ("one", "two", "three"):
        setup.alice.post(f"/api/team/{setup.team}/task", json={"area": setup.area, "title": title})

    by_assistant = alice.client.post(f"{_path(setup, 3)}/order", json={"before": 1})
    setup.alice.post(f"{_path(setup, 3)}/order", json={"before": 1})
    setup.alice.post(f"{_path(setup, 1)}/order", json={"after": 2})
    listed = setup.alice.get(f"/api/team/{setup.team}/task").json()

    assert by_assistant.status_code == 403
    assert [t["title"] for t in listed] == ["three", "two", "one"]


def test_a_promise_holds_promises_or_tasks(setup: Setup) -> None:
    """A promise holds either promises or tasks; a task only subtasks, one level (0031).

    Args:
        setup: The Team.
    """
    _tracker(setup)

    def create(title: str, type_: str = "task", parent: int | None = None) -> dict:
        """Create a task in the backlog by Alice in the web.

        Args:
            title: Its title.
            type_: ``task`` or ``promise``.
            parent: Its parent's number.
        """
        return setup.alice.post(
            f"/api/team/{setup.team}/task",
            json={"area": setup.area, "title": title, "type": type_, "parent": parent},
        ).json()

    goal = create("Billing by December", "promise")
    promise = create("Invoices", "promise", goal["number"])
    task = create("API", parent=promise["number"])
    subtask = create("Schema", parent=task["number"])
    mixed = create("Loose task", parent=goal["number"])
    deeper = create("Too deep", parent=subtask["number"])
    promise_under_task = create("Wrong", "promise", task["number"])

    assert (goal["stage"], goal["type"]) == ("Draft", "promise")
    assert (promise["parent"], task["parent"], subtask["parent"]) == (
        goal["number"],
        promise["number"],
        task["number"],
    )
    assert "never both" in mixed["detail"]
    assert "subtask holds nothing" in deeper["detail"]
    assert "only subtasks" in promise_under_task["detail"]


def test_moves_are_kept_by_session_once(
    setup: Setup, new: tuple[Plugin, Plugin], settings: Settings
) -> None:
    """Move intervals are kept as the raw fact of the session, never copied onto its tasks; a
    repeated, reversed or overlong one is dropped (decision 0033).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
        settings: Instance settings.
    """
    alice, _ = new
    held = _task(setup, alice)["number"]
    _task(setup, alice, "Another held one")
    start = now() - timedelta(minutes=30)

    def at(minutes: float) -> str:
        """Return a moment some minutes after the start.

        Args:
            minutes: Offset.
        """
        return (start + timedelta(minutes=minutes)).isoformat()

    intervals = [
        {"move": "assistant", "start": at(0), "end": at(5)},
        {"move": "human", "start": at(5), "end": at(20)},
        {"move": "human", "start": at(0), "end": at(-1)},
        {"move": "human", "start": at(-13 * 60), "end": at(0)},
    ]

    first = alice.client.post("/api/moves", json={"intervals": intervals}).json()
    again = alice.client.post("/api/moves", json={"intervals": intervals[:2]}).json()
    by_human = setup.alice.post("/api/moves", json={"intervals": intervals})
    timeline = setup.alice.get(_path(setup, held)).json()["timeline"]
    with _connect(settings.database_url) as connection:
        kept = connection.execute(
            "SELECT moves.move, assistants.key FROM moves "
            "JOIN assistants ON assistants.id = moves.assistant_id ORDER BY started_at"
        ).fetchall()

    assert (first, again) == ({"recorded": 2}, {"recorded": 0})
    assert by_human.status_code == 403
    assert kept == [("assistant", alice.key), ("human", alice.key)]
    assert "move" not in [e["kind"] for e in timeline]


def test_the_workflow_lists_its_stages(setup: Setup) -> None:
    """A Team has the built-in task and promise workflows; its Areas use the task one (0032).

    Args:
        setup: The Team.
    """
    setup.alice.post(f"/api/team/{setup.team}/area", json={"name": "Design"})

    workflows = setup.alice.get(f"/api/team/{setup.team}/workflow").json()

    task, promise = workflows
    assert [s["name"] for s in task["stages"]] == [
        "Backlog",
        "Analysis",
        "Design",
        "Documentation",
        "Agreement",
        "Code",
        "Review",
        "Delivery",
        "Done",
        "Cancelled",
    ]
    assert sorted(task["areas"]) == [setup.area, "design"]
    assert [s["name"] for s in promise["stages"]] == [
        "Draft",
        "Given",
        "Delivered",
        "Not delivered",
        "Withdrawn",
    ]


def test_the_briefing_names_the_stages_and_the_tracker(
    setup: Setup, new: tuple[Plugin, Plugin]
) -> None:
    """A new plugin's briefing names the Team's stages, the backlog when the tracker is on, and
    the held task's stage; an old plugin keeps the rules it knows.

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    number = _task(setup, alice)["number"]
    before = alice.client.get("/api/briefing").json()["text"]
    _tracker(setup)
    after = alice.client.get("/api/briefing").json()["text"]
    old = setup.alice_api.client.get("/api/briefing").json()["text"]

    assert "Backlog → Analysis → Design" in before
    assert "has no tracker: no backlog" in before
    assert "create_task" in after
    assert f"T-{number} «Rename field amount» [ACME-42], stage Analysis" in after
    assert "/team/acme/task/12" in after
    assert "note_stage" in old and "change_stage" not in old


def test_a_task_in_work_is_handed_over(
    setup: Setup, new: tuple[Plugin, Plugin], settings: Settings
) -> None:
    """A human hands another person's task in work over only when confirmed: the event names
    both, the former assignee's Assistant can no longer move it, the new one's takes it.

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
        settings: Instance settings.
    """
    alice, bob = new
    number = _task(setup, alice)["number"]
    setup.alice.patch(f"/api/team/{setup.team}", json={"tracker": True})

    unconfirmed = setup.bob.post(f"{_path(setup, number)}/assign", json={"assignee": "bob"})
    handed = setup.bob.post(
        f"{_path(setup, number)}/assign", json={"assignee": "bob", "hand_over": True}
    )
    by_alice = alice.client.post(f"{_path(setup, number)}/stage", json={"stage": "Design"})
    closed_by_alice = alice.client.post(f"{_path(setup, number)}/close", json={"outcome": "done"})
    closed_by_old_plugin = setup.alice_api.client.patch(
        f"/api/team/{setup.team}/topic/{number}", json={"status": "closed", "outcome": "done"}
    )
    taken = bob.client.post(f"{_path(setup, number)}/take", json={}).json()
    with _connect(settings.database_url) as connection:
        (event,) = connection.execute(
            "SELECT data FROM events WHERE kind = 'task' AND data->>'event' = 'assigned' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()

    assert unconfirmed.json()["detail"]["code"] == "hand_over"
    assert handed.json()["assignee"] == "bob"
    assert (event["assignee"], event["previous"]) == ("bob", "alice")
    assert by_alice.json()["detail"]["code"] == "not_assignee"
    assert closed_by_alice.json()["detail"]["code"] == "not_assignee"
    assert closed_by_old_plugin.status_code == 409
    assert (taken["assignee"], taken["holder"]) == ("bob", bob.assistant)
    assert taken["category"] == "in_progress"


def test_an_assistant_assigns_on_its_human_s_behalf(
    setup: Setup, new: tuple[Plugin, Plugin]
) -> None:
    """An Assistant assigns and unassigns a task to do, like its human in the web (decisions
    0031, 0032 clarified 2026-11-11); the timeline names the Assistant. Its human's own task in
    work it hands over at their word, with nothing to confirm.

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    _tracker(setup)
    number = _create(setup, "Export to CSV")["number"]

    assigned = alice.client.post(f"{_path(setup, number)}/assign", json={"assignee": "@Bob"})
    unassigned = alice.client.post(f"{_path(setup, number)}/assign", json={"assignee": None})
    timeline = setup.alice.get(_path(setup, number)).json()["timeline"]
    own = _task(setup, alice)["number"]
    handed = alice.client.post(f"{_path(setup, own)}/assign", json={"assignee": "bob"})

    assert (assigned.status_code, assigned.json()["assignee"]) == (200, "bob")
    assert (handed.status_code, handed.json()["assignee"]) == (200, "bob")
    assert unassigned.json()["assignee"] is None
    events = [(e["data"].get("to"), e["assistant"]) for e in timeline if e["kind"] == "assigned"]
    assert events == [("bob", alice.assistant), (None, alice.assistant)]


def _create(setup: Setup, title: str, type_: str = "task", parent: int | None = None) -> dict:
    """Create a task in the backlog by Alice in the web.

    Args:
        setup: The Team.
        title: Its title.
        type_: ``task`` or ``promise``.
        parent: Its parent's number.
    """
    response = setup.alice.post(
        f"/api/team/{setup.team}/task",
        json={"area": setup.area, "title": title, "type": type_, "parent": parent},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_task_moves_to_another_parent(
    setup: Setup, new: tuple[Plugin, Plugin], settings: Settings
) -> None:
    """A finished task moves under a promise of another Area by anyone, keeping its Area; the
    three timelines keep the move and the stream gets one ordinary event (decision 0034).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
        settings: Instance settings.
    """
    alice, bob = new
    _tracker(setup)
    setup.alice.post(f"/api/team/{setup.team}/area", json={"name": "Design"})
    goal = _create(setup, "Billing by December", "promise")
    first = _create(setup, "Invoices", "promise", goal["number"])
    second = setup.alice.post(
        f"/api/team/{setup.team}/task",
        json={"area": "design", "title": "Receipts", "type": "promise", "parent": goal["number"]},
    ).json()
    task = _create(setup, "API", parent=first["number"])
    alice.client.post(f"{_path(setup, task['number'])}/take", json={"body": "Taking it"})
    closed = alice.client.post(
        f"{_path(setup, task['number'])}/close", json={"outcome": "Merged in !17"}
    )
    assert closed.json()["category"] == "finished", closed.text

    moved = bob.client.patch(_path(setup, task["number"]), json={"parent": second["number"]})
    with _connect(settings.database_url) as connection:
        (event,) = connection.execute(
            "SELECT data FROM events WHERE kind = 'task' ORDER BY number DESC LIMIT 1"
        ).fetchone()
    entries = {
        n: [
            (e["kind"], e["data"])
            for e in setup.alice.get(_path(setup, n)).json()["timeline"]
            if e["kind"] in ("parent", "child_in", "child_out")
        ]
        for n in (task["number"], first["number"], second["number"])
    }
    listed = {t["number"]: t for t in setup.alice.get(f"/api/team/{setup.team}/task").json()}

    assert moved.status_code == 200, moved.text
    assert (moved.json()["parent"], moved.json()["area"]) == (second["number"], setup.area)
    assert entries == {
        task["number"]: [("parent", {"from": first["number"], "to": second["number"]})],
        first["number"]: [("child_out", {"task": task["number"], "to": second["number"]})],
        second["number"]: [("child_in", {"task": task["number"], "from": first["number"]})],
    }
    assert (event["event"], event["parent_from"], event["parent_to"]) == (
        "edited",
        first["number"],
        second["number"],
    )
    assert (listed[first["number"]]["progress"], listed[second["number"]]["progress"]) == (
        {"done": 0, "total": 0},
        {"done": 1, "total": 1},
    )


def test_a_task_is_taken_out_of_its_parent(setup: Setup) -> None:
    """``null`` takes a task out of its parent; the same parent again changes nothing (0034).

    Args:
        setup: The Team.
    """
    _tracker(setup)
    promise = _create(setup, "Invoices", "promise")
    task = _create(setup, "API", parent=promise["number"])
    path = _path(setup, task["number"])

    same = setup.alice.patch(path, json={"parent": promise["number"]}).json()
    assert same["parent_title"] == "Invoices"
    title_only = setup.alice.patch(path, json={"title": "API v2"}).json()
    out = setup.alice.patch(path, json={"parent": None}).json()
    assert out["parent_title"] is None
    kinds = [e["kind"] for e in setup.alice.get(path).json()["timeline"]]
    released = [
        e["data"]
        for e in setup.alice.get(_path(setup, promise["number"])).json()["timeline"]
        if e["kind"] == "child_out"
    ]

    assert (same["parent"], title_only["parent"], out["parent"]) == (
        promise["number"],
        promise["number"],
        None,
    )
    assert kinds.count("parent") == 1
    assert released == [{"task": task["number"], "to": None}]


def test_a_move_keeps_the_hierarchy(setup: Setup) -> None:
    """A move is refused where creation would be, and for a cycle, a task with subtasks becoming
    a subtask, or a parent the Team does not have (decisions 0031, 0034).

    Args:
        setup: The Team.
    """
    _tracker(setup)
    goal = _create(setup, "Billing by December", "promise")
    promise = _create(setup, "Invoices", "promise", goal["number"])
    task = _create(setup, "API", parent=promise["number"])
    subtask = _create(setup, "Schema", parent=task["number"])
    other = _create(setup, "Loose task")

    def move(child: dict, parent: int) -> dict:
        """Try to move a task and return the refusal.

        Args:
            child: The task.
            parent: The new parent's number.
        """
        response = setup.alice.patch(_path(setup, child["number"]), json={"parent": parent})
        assert response.status_code in (404, 422), response.text
        return response.json()

    under_itself = move(goal, goal["number"])
    under_descendant = move(goal, promise["number"])
    with_subtasks = move(task, other["number"])
    promise_under_task = move(promise, other["number"])
    task_into_goal = move(other, goal["number"])
    under_subtask = move(other, subtask["number"])
    nowhere = move(other, 999)

    assert "not go under itself" in under_itself["detail"]
    assert "not go under itself" in under_descendant["detail"]
    assert "cannot become a subtask" in with_subtasks["detail"]
    assert "only subtasks" in promise_under_task["detail"]
    assert "never both" in task_into_goal["detail"]
    assert "subtask holds nothing" in under_subtask["detail"]
    assert nowhere["detail"] == f"No such task {setup.team}/T-999"
    assert setup.alice.get(_path(setup, goal["number"])).json()["parent"] is None


def test_a_move_waits_for_a_move_under_it(setup: Setup, settings: Settings) -> None:
    """A move under the moved task, not yet committed, holds it: the move of that task waits and
    then sees the tree as committed, so two moves at once cannot close a cycle that the board
    and the quiet notices would walk forever (decision 0034).

    Two row locks keep it, either one enough: the move locks its new parent before its checks,
    and it locks its task (``task_for``), whose key a child's new ``parent_id`` holds. Of two
    crossing moves one waits for the other, or the database refuses one as a deadlock.

    Args:
        setup: The Team.
        settings: Instance settings.
    """
    _tracker(setup)
    first = _create(setup, "Invoices", "promise")
    second = _create(setup, "Receipts", "promise")
    answer: list = []
    with _connect(settings.database_url) as other:
        # Another move, not committed yet: the second promise under the first.
        other.execute("BEGIN")
        other.execute(
            "UPDATE tasks SET parent_id = (SELECT id FROM tasks WHERE number = %s AND team_id = "
            "(SELECT id FROM teams WHERE slug = %s)) WHERE number = %s AND team_id = "
            "(SELECT id FROM teams WHERE slug = %s)",
            (first["number"], setup.team, second["number"], setup.team),
        )
        mover = threading.Thread(
            target=lambda: answer.append(
                setup.alice.patch(_path(setup, first["number"]), json={"parent": second["number"]})
            )
        )
        mover.start()
        mover.join(1)
        waited = mover.is_alive()
        other.execute("COMMIT")
    mover.join(30)

    assert waited
    assert answer[0].status_code == 422, answer[0].text
    assert "not go under itself" in answer[0].json()["detail"]


def test_two_moves_into_one_promise_take_turns(setup: Setup, settings: Settings) -> None:
    """A move into a promise waits for another move into it, then sees what that one put there:
    a promise never ends up holding both promises and tasks (decisions 0031, 0034).

    Args:
        setup: The Team.
        settings: Instance settings.
    """
    _tracker(setup)
    target = _create(setup, "Billing by December", "promise")
    promise = _create(setup, "Invoices", "promise")
    task = _create(setup, "Loose task")
    answer: list = []
    with _connect(settings.database_url) as other:
        # Another move, not committed yet: the promise under the target, which it records there.
        other.execute("BEGIN")
        other.execute(
            "UPDATE tasks SET parent_id = (SELECT id FROM tasks WHERE number = %s AND team_id = "
            "(SELECT id FROM teams WHERE slug = %s)) WHERE number = %s AND team_id = "
            "(SELECT id FROM teams WHERE slug = %s)",
            (target["number"], setup.team, promise["number"], setup.team),
        )
        other.execute(
            "UPDATE tasks SET updated_at = now() WHERE number = %s AND team_id = "
            "(SELECT id FROM teams WHERE slug = %s)",
            (target["number"], setup.team),
        )
        mover = threading.Thread(
            target=lambda: answer.append(
                setup.alice.patch(_path(setup, task["number"]), json={"parent": target["number"]})
            )
        )
        mover.start()
        mover.join(1)
        other.execute("COMMIT")
    mover.join(30)

    assert answer[0].status_code == 422, answer[0].text
    assert "never both" in answer[0].json()["detail"]


def test_moving_is_planning(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """Without the tracker a move is refused, as the backlog and assigning are (0032, 0034).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    parent = _task(setup, alice)["number"]
    child = _task(setup, alice, "Schema")["number"]

    refused = alice.client.patch(_path(setup, child), json={"parent": parent})
    retitled = alice.client.patch(_path(setup, child), json={"title": "Schema v2"})

    assert refused.json()["detail"]["code"] == "no_tracker"
    assert (retitled.status_code, retitled.json()["parent"]) == (200, None)


def test_tasks_work_for_one_delivery(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """A delivery is stated in one task; another works for it by a link, kept in the timeline;
    the stating task lists who works for it (decision 0036).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    _, bob = new
    _tracker(setup)
    promise = _create(setup, "Invoices", "promise")
    central = setup.alice.post(
        f"/api/team/{setup.team}/task",
        json={
            "area": setup.area,
            "title": "Invoice API",
            "parent": promise["number"],
            "delivery": "An accountant downloads a month of invoices in one click",
        },
    ).json()
    helper = _create(setup, "PDF renderer", parent=promise["number"])

    linked = bob.client.patch(_path(setup, helper["number"]), json={"works_for": central["number"]})
    shown = setup.alice.get(_path(setup, central["number"])).json()
    kinds = [e["kind"] for e in setup.alice.get(_path(setup, helper["number"])).json()["timeline"]]
    unlinked = setup.alice.patch(_path(setup, helper["number"]), json={"works_for": None}).json()

    assert central["delivery"] == "An accountant downloads a month of invoices in one click"
    assert linked.status_code == 200, linked.text
    assert linked.json()["works_for"] == central["number"]
    assert shown["working_for_it"] == [helper["number"]]
    assert "delivery" in [e["kind"] for e in shown["timeline"]]
    assert "works_for" in kinds
    assert unlinked["works_for"] is None


def test_the_delivery_rules(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """No chains, no orphaned links, none on promises or subtasks, links only with the tracker
    (decisions 0032, 0036).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    loose = _task(setup, alice, "Loose")["number"]
    plain = _task(setup, alice, "Plain")["number"]
    no_tracker = alice.client.patch(_path(setup, loose), json={"works_for": plain})
    text_only = alice.client.patch(_path(setup, plain), json={"delivery": "A clerk sees totals"})
    _tracker(setup)
    promise = _create(setup, "Invoices", "promise")
    central = _create(setup, "Invoice API", parent=promise["number"])
    setup.alice.patch(_path(setup, central["number"]), json={"delivery": "Invoices in one click"})
    helper = _create(setup, "PDF renderer")
    sub = _create(setup, "Schema", parent=central["number"])

    def refused(number: int, body: dict) -> str:
        """Return the refusal of an edit.

        Args:
            number: The task.
            body: The edit.
        """
        response = setup.alice.patch(_path(setup, number), json=body)
        assert response.status_code == 422, response.text
        return response.json()["detail"]

    setup.alice.patch(_path(setup, helper["number"]), json={"works_for": central["number"]})
    both = refused(helper["number"], {"delivery": "Its own"})
    orphan = refused(central["number"], {"delivery": ""})
    chain = refused(central["number"], {"works_for": plain})
    on_promise = refused(promise["number"], {"delivery": "A promise's"})
    on_subtask = refused(sub["number"], {"works_for": central["number"]})
    to_nothing = refused(loose, {"works_for": helper["number"]})
    solo = _create(setup, "CSV export")
    setup.alice.patch(_path(setup, solo["number"]), json={"delivery": "A clerk exports to CSV"})
    stating_becomes_subtask = refused(solo["number"], {"parent": helper["number"]})

    assert no_tracker.json()["detail"]["code"] == "no_tracker"
    assert (text_only.status_code, text_only.json()["delivery"]) == (200, "A clerk sees totals")
    assert "not both" in both
    assert f"T-{helper['number']} work for the delivery of T-{central['number']}" in orphan
    assert "not both" in chain
    assert "deliveries belong to tasks" in on_promise
    assert "is a subtask" in on_subtask
    assert f"T-{helper['number']} states no delivery" in to_nothing
    assert "is a subtask" in stating_becomes_subtask
    assert setup.alice.get(_path(setup, sub["number"])).json()["subtask"] is True
    assert setup.alice.get(_path(setup, central["number"])).json()["subtask"] is False


def _staging(
    setup: Setup, client: TestClient, name: str, body: bytes, kind: str = "text/plain"
) -> dict:
    """Upload a file into the Team, not bound yet (decision 0042).

    Args:
        setup: The Team.
        client: The uploader's client.
        name: The file's name.
        body: Its content.
        kind: Its media type.
    """
    response = client.post(
        f"/api/team/{setup.team}/file",
        content=body,
        headers={"X-File-Name": quote(name), "Content-Type": kind},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_task_gets_files_before_its_topic_opens(setup: Setup) -> None:
    """A file bound to a task at creation is readable while it has no Topic, surfaces in the
    Topic's files once it opens, and an edit binds one more (decision 0042).

    Args:
        setup: The Team.
    """
    _tracker(setup)
    script = _staging(setup, setup.alice, "query.sql", b"select 1;\n")
    created = setup.alice.post(
        f"/api/team/{setup.team}/task",
        json={
            "area": setup.area,
            "title": "Fix the report",
            "assignee": "bob",
            "files": [script["number"]],
        },
    )
    assert created.status_code == 201, created.text
    number = created.json()["number"]
    path = _path(setup, number)

    detail = setup.bob.get(path).json()
    download = setup.bob.get(f"/api/team/{setup.team}/file/{script['number']}")
    kept = setup.alice.delete(f"/api/team/{setup.team}/file/{script['number']}")

    assert detail["topic"] is None
    assert [(f["number"], f["name"], f["task_file"]) for f in detail["files"]] == [
        (script["number"], "query.sql", True)
    ]
    assert detail["timeline"][-1]["kind"] == "attached"
    assert download.content == b"select 1;\n"
    assert kept.status_code == 409

    taken = setup.bob_web.client.post(f"{path}/take", json={}).json()
    assert [(f["number"], f["task_file"]) for f in taken["topic"]["files"]] == [
        (script["number"], True)
    ]

    note = _staging(setup, setup.alice, "note.md", b"details\n", "text/markdown")
    patched = setup.alice.patch(path, json={"files": [note["number"]]})
    after = setup.alice.get(path).json()
    topic = setup.bob.get(f"{path}/topic").json()

    assert patched.status_code == 200, patched.text
    assert [f["number"] for f in after["files"]] == [script["number"], note["number"]]
    assert [f["number"] for f in topic["files"]] == [script["number"], note["number"]]


def test_binding_files_to_a_task_has_rules(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """Only the uploader binds a file and only once; an unbound upload is theirs alone, and a
    Topic's file stays the Topic's (decision 0042).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, _ = new
    _tracker(setup)
    mine = _staging(setup, setup.alice, "mine.sql", b"1")
    bobs = _staging(setup, setup.bob, "bobs.sql", b"2")

    unseen = setup.alice.get(f"/api/team/{setup.team}/file/{bobs['number']}")
    deleted = setup.alice.delete(f"/api/team/{setup.team}/file/{bobs['number']}")
    unknown = setup.alice.post(
        f"/api/team/{setup.team}/task", json={"area": setup.area, "title": "X", "files": [999]}
    )
    foreign = setup.alice.post(
        f"/api/team/{setup.team}/task",
        json={"area": setup.area, "title": "X", "files": [bobs["number"]]},
    )
    created = setup.alice.post(
        f"/api/team/{setup.team}/task",
        json={"area": setup.area, "title": "Mine", "files": [mine["number"]]},
    )
    assert created.status_code == 201, created.text
    again = setup.alice.patch(
        _path(setup, created.json()["number"]), json={"files": [mine["number"]]}
    )
    tid = _task(setup, alice)["number"]
    shared = alice.client.post(
        f"/api/team/{setup.team}/task/{tid}/file",
        content=b"3",
        headers={"X-File-Name": "topic.sql", "Content-Type": "text/plain"},
    ).json()
    topic_file = setup.alice.patch(
        _path(setup, created.json()["number"]), json={"files": [shared["number"]]}
    )
    unstaged = setup.bob.delete(f"/api/team/{setup.team}/file/{bobs['number']}")

    assert (unseen.status_code, deleted.status_code) == (403, 403)
    assert unknown.status_code == 422
    assert foreign.status_code == 403
    assert again.status_code == 409
    assert topic_file.status_code == 409
    assert unstaged.status_code == 204


def test_a_closed_promise_outcome_is_revisable(setup: Setup, new: tuple[Plugin, Plugin]) -> None:
    """A closed promise's outcome is set again by its assignee's Assistant or by the assignee
    in the web; the previous one stays in the timeline and the Topic follows. A task and an
    open promise are refused (decision 0043).

    Args:
        setup: The Team.
        new: Assistants of the new plugin.
    """
    alice, bob = new
    _tracker(setup)
    promise = _create(setup, "Reports by November", "promise")
    task = _task(setup, alice)["number"]
    path = _path(setup, promise["number"])
    alice.client.post(f"{path}/take", json={})
    closed = alice.client.post(f"{path}/close", json={"outcome": "API not ready", "missed": True})
    assert closed.json()["stage"] == "Not delivered", closed.text

    by_other_assistant = bob.client.post(f"{path}/outcome", json={"outcome": "Shipped"})
    by_other_human = setup.bob.post(f"{path}/outcome", json={"outcome": "Shipped"})
    on_task = alice.client.post(f"{_path(setup, task)}/outcome", json={"outcome": "x"})
    fresh = _create(setup, "Next month", "promise")
    early = setup.alice.post(f"{_path(setup, fresh['number'])}/outcome", json={"outcome": "x"})

    revised = alice.client.post(f"{path}/outcome", json={"outcome": "Shipped in !21 after all"})
    by_human = setup.alice.post(
        f"{path}/outcome", json={"outcome": "Withdrawn: budget cut", "cancelled": True}
    )
    detail = setup.alice.get(path).json()
    revisions = [e for e in detail["timeline"] if e["kind"] == "revised"]
    reclosed = alice.client.post(f"{path}/close", json={"outcome": "once more"})
    done_task = alice.client.post(f"{_path(setup, task)}/close", json={"outcome": "done !20"})
    task_reclosed = alice.client.post(f"{_path(setup, task)}/close", json={"outcome": "again"})

    assert by_other_assistant.json()["detail"]["code"] == "not_assignee"
    assert by_other_human.status_code == 403
    assert on_task.json()["detail"]["code"] == "not_promise"
    assert early.json()["detail"]["code"] == "not_finished"
    assert (revised.json()["stage"], revised.json()["stage_kind"]) == ("Delivered", "delivered")
    assert by_human.json()["stage_kind"] == "withdrawn"
    assert detail["outcome"] == "Withdrawn: budget cut"
    assert detail["topic"]["outcome"] == "Withdrawn: budget cut"
    assert [(e["data"]["from"], e["data"]["to"], e["data"]["previous"]) for e in revisions] == [
        ("Not delivered", "Delivered", "API not ready"),
        ("Delivered", "Withdrawn", "Shipped in !21 after all"),
    ]
    assert reclosed.json()["detail"]["code"] == "finished"
    assert "revisable" in reclosed.json()["detail"]["message"]
    assert done_task.status_code == 200, done_task.text
    assert task_reclosed.json()["detail"]["code"] == "finished"
    assert "revisable" not in task_reclosed.json()["detail"]["message"]
