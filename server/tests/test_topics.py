"""Tests of Teams, Areas, Topics, Messages, the Inbox and files."""

import time
from collections.abc import Callable, Iterator

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from coloqo_server.db import MIGRATIONS_DIR, migrate
from coloqo_server.settings import Settings
from tests.conftest import Plugin, Setup


def _open(setup: Setup, to: str | None = None) -> dict:
    """Open a Topic by Alice's Assistant.

    Args:
        setup: The Team.
        to: Addressee of the first Message.
    """
    response = setup.alice_api.client.post(
        f"/api/team/{setup.team}/topic",
        json={
            "area": setup.area,
            "title": "Rename field amount",
            "body": "Can we rename it?",
            "to": to,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_invite_works_once(setup: Setup, human: Callable[[str], TestClient]) -> None:
    """A used invitation link does not let anyone else in.

    Args:
        setup: The Team.
        human: Factory of logged-in web clients.
    """
    url = setup.alice.post(f"/api/team/{setup.team}/invite").json()["url"]
    token = url.rsplit("/", 1)[1]
    carol, dave = human("carol"), human("dave")

    assert carol.post(f"/api/invite/{token}/accept").status_code == 200
    assert dave.get(f"/api/invite/{token}").json()["valid"] is False
    assert dave.post(f"/api/invite/{token}/accept").status_code == 410
    assert dave.get(f"/api/team/{setup.team}").status_code == 404


def test_only_owner_configures(setup: Setup) -> None:
    """A member cannot create Areas or invite.

    Args:
        setup: The Team.
    """
    assert setup.bob.post(f"/api/team/{setup.team}/area", json={"name": "X"}).status_code == 403
    assert setup.bob.post(f"/api/team/{setup.team}/invite").status_code == 403


def test_team_shows_members_and_assistants(setup: Setup) -> None:
    """The Team lists its Members with their Assistants and its Areas.

    Args:
        setup: The Team.
    """
    team = setup.bob_web.client.get(f"/api/team/{setup.team}").json()

    assert [(m["pseudonym"], m["role"]) for m in team["members"]] == [
        ("alice", "owner"),
        ("bob", "member"),
    ]
    assert [a["name"] for a in team["members"][0]["assistants"]] == [setup.alice_api.assistant]
    assert team["areas"][0]["name"] == "Contracts"


def test_topic_opened_by_assistant_is_held_by_it(setup: Setup) -> None:
    """The opening Assistant holds the Topic; the first Message is number 1.

    Args:
        setup: The Team.
    """
    topic = _open(setup)

    assert topic["ref"] == f"T-{topic['number']}"
    assert topic["holder"] == setup.alice_api.assistant
    assert topic["holder_agent"] == "claude"
    assert topic["opened_by_agent"] == "claude"
    assert topic["last_number"] == 1
    assert topic["turns_since_human"] == 0
    assert topic["messages"][0]["assistant"] == setup.alice_api.assistant
    assert topic["messages"][0]["agent"] == "claude"


def test_addressed_topic_lands_in_inbox_until_read(setup: Setup) -> None:
    """A Topic addressed to bob is in his Inbox until he reads it through.

    Args:
        setup: The Team.
    """
    topic = _open(setup, to="bob")
    bob = setup.bob_web.client

    (entry,) = bob.get("/api/inbox").json()
    assert (entry["number"], entry["unread"], entry["addressed"]) == (topic["number"], 1, True)
    bob.post(f"/api/team/{setup.team}/task/{topic['number']}/read", json={"number": 1})
    assert bob.get("/api/inbox").json() == []


def test_mentions_notify_the_named_people(setup: Setup) -> None:
    """A mentioned person gets the Message addressed; an unknown nick notifies no one (0040).

    Args:
        setup: The Team.
    """
    topic = _open(setup)
    reply = setup.alice.post(
        f"/api/team/{setup.team}/task/{topic['number']}/message",
        json={"number": 2, "body": "@bob @nobody look", "mentions": ["bob", "nobody"]},
    )
    assert reply.status_code == 201, reply.text
    assert reply.json()["mentions"] == ["bob"]
    assert reply.json()["mention_all"] is False

    (entry,) = setup.bob_web.client.get("/api/inbox").json()
    assert (entry["number"], entry["addressed"]) == (topic["number"], True)


def test_mention_all_notifies_the_whole_team(setup: Setup) -> None:
    """@all addresses every member of the Team (0040).

    Args:
        setup: The Team.
    """
    topic = _open(setup)
    reply = setup.alice.post(
        f"/api/team/{setup.team}/task/{topic['number']}/message",
        json={"number": 2, "body": "@all heads up", "mentions": ["all"]},
    )
    assert reply.status_code == 201, reply.text
    assert reply.json()["mention_all"] is True

    (entry,) = setup.bob_web.client.get("/api/inbox").json()
    assert entry["addressed"] is True


def test_reply_with_taken_number_returns_unread(setup: Setup) -> None:
    """A Message with a number that is not next is refused with what was missed (0007).

    Args:
        setup: The Team.
    """
    topic = _open(setup)
    bob = setup.bob_web.client
    first = bob.post(
        f"/api/team/{setup.team}/task/{topic['number']}/message",
        json={"number": 2, "body": "Yes", "to": "alice"},
    )
    assert first.status_code == 201, first.text

    late = setup.alice_api.client.post(
        f"/api/team/{setup.team}/topic/{topic['number']}/message",
        json={"number": 2, "body": "Also..."},
    )

    assert late.status_code == 409
    detail = late.json()["detail"]
    assert (detail["code"], detail["next_number"]) == ("number_taken", 3)
    assert [m["body"] for m in detail["unread"]] == ["Yes"]
    assert detail["unread"][0]["to"] == "alice"


def test_reply_points_to_an_earlier_message(setup: Setup) -> None:
    """A reply names an earlier Message of the Topic; itself or a later one is refused.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]
    bob = setup.bob_web.client

    reply = bob.post(
        f"/api/team/{setup.team}/task/{tid}/message",
        json={"number": 2, "body": "Yes", "reply_to": 1},
    )
    to_itself = bob.post(
        f"/api/team/{setup.team}/task/{tid}/message",
        json={"number": 3, "body": "?", "reply_to": 3},
    )
    to_none = bob.post(
        f"/api/team/{setup.team}/task/{tid}/message",
        json={"number": 3, "body": "?", "reply_to": 0},
    )
    topic = setup.alice.get(f"/api/team/{setup.team}/task/{tid}/topic").json()

    assert reply.status_code == 201, reply.text
    assert reply.json()["reply_to"] == 1
    assert to_itself.status_code == 422
    assert to_none.status_code == 422
    assert [m["reply_to"] for m in topic["messages"]] == [None, 1]


def test_messages_of_the_holder_are_marked(setup: Setup) -> None:
    """A Message is marked when its Assistant held the Topic then; the mark stays after a hold.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]
    alice, bob = setup.alice_api.client, setup.bob_web.client
    bob.post(f"/api/team/{setup.team}/task/{tid}/message", json={"number": 2, "body": "Before"})
    bob.post(f"/api/team/{setup.team}/task/{tid}/hold")
    bob.post(f"/api/team/{setup.team}/task/{tid}/message", json={"number": 3, "body": "Holding"})
    alice.post(
        f"/api/team/{setup.team}/task/{tid}/message", json={"number": 4, "body": "Not any more"}
    )
    setup.alice.post(
        f"/api/team/{setup.team}/task/{tid}/message", json={"number": 5, "body": "Human"}
    )

    messages = setup.alice.get(f"/api/team/{setup.team}/task/{tid}/topic").json()["messages"]

    assert [m["by_holder"] for m in messages] == [True, False, True, False, False]
    assert [m["assistant_key"] for m in messages] == [
        setup.alice_api.key,
        setup.bob_web.key,
        setup.bob_web.key,
        setup.alice_api.key,
        None,
    ]


def test_migration_marks_messages_of_the_current_holder(setup: Setup, settings: Settings) -> None:
    """Messages written before the mark existed get it when their Assistant holds the Topic now.

    Args:
        setup: The Team.
        settings: Instance settings.
    """
    tid = _open(setup)["number"]
    setup.bob_web.client.post(
        f"/api/team/{setup.team}/topic/{tid}/message", json={"number": 2, "body": "Hi"}
    )
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.downgrade(config, "0004")

    migrate(settings.database_url, settings.files_dir)
    messages = setup.alice.get(f"/api/team/{setup.team}/task/{tid}/topic").json()["messages"]

    assert [m["by_holder"] for m in messages] == [True, False]


def test_unknown_addressee_lists_names(setup: Setup) -> None:
    """Addressing nobody in the Team is refused with the names that work.

    Args:
        setup: The Team.
    """
    topic = _open(setup)

    response = setup.bob_web.client.post(
        f"/api/team/{setup.team}/topic/{topic['number']}/message",
        json={"number": 2, "body": "Hi", "to": "carol"},
    )

    assert response.status_code == 422
    assert setup.alice_api.assistant in response.json()["detail"]


def test_message_to_an_assistant_by_name(setup: Setup) -> None:
    """A Message can be addressed to a specific Assistant.

    Args:
        setup: The Team.
    """
    topic = _open(setup)

    response = setup.bob_web.client.post(
        f"/api/team/{setup.team}/topic/{topic['number']}/message",
        json={"number": 2, "body": "Hi", "to": setup.alice_api.assistant},
    )

    assert (response.json()["to"], response.json()["to_assistant"]) == (
        "alice",
        setup.alice_api.assistant,
    )


def test_turn_limit_waits_for_a_human(setup: Setup) -> None:
    """At the limit Assistants' turns are refused until a human writes (decision 0007).

    Args:
        setup: The Team.
    """
    setup.alice.patch(f"/api/team/{setup.team}", json={"turn_limit": 2})
    topic = _open(setup)
    tid = topic["number"]
    alice, bob = setup.alice_api.client, setup.bob_web.client

    assert (
        bob.post(
            f"/api/team/{setup.team}/task/{tid}/message", json={"number": 2, "body": "a"}
        ).status_code
        == 201
    )
    assert (
        alice.post(
            f"/api/team/{setup.team}/task/{tid}/message", json={"number": 3, "body": "b"}
        ).status_code
        == 201
    )
    blocked = bob.post(
        f"/api/team/{setup.team}/task/{tid}/message", json={"number": 4, "body": "c"}
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "turn_limit"
    progress = alice.post(
        f"/api/team/{setup.team}/task/{tid}/message",
        json={"number": 4, "body": "working", "kind": "progress"},
    )
    assert progress.status_code == 201
    assert (
        setup.bob.post(
            f"/api/team/{setup.team}/task/{tid}/message", json={"number": 5, "body": "go on"}
        ).status_code
        == 201
    )
    assert (
        bob.post(
            f"/api/team/{setup.team}/task/{tid}/message", json={"number": 6, "body": "c"}
        ).status_code
        == 201
    )


def test_relayed_human_words_reset_the_turns(setup: Setup) -> None:
    """An Assistant posting its human's words with ``as_human`` resets the count.

    Args:
        setup: The Team.
    """
    setup.alice.patch(f"/api/team/{setup.team}", json={"turn_limit": 1})
    tid = _open(setup)["number"]
    bob = setup.bob_web.client
    bob.post(f"/api/team/{setup.team}/task/{tid}/message", json={"number": 2, "body": "a"})

    relayed = bob.post(
        f"/api/team/{setup.team}/task/{tid}/message",
        json={"number": 3, "body": "Bob says: go", "as_human": True},
    )

    assert relayed.status_code == 201
    assert relayed.json()["human_part"] == "words"
    assert bob.get(f"/api/team/{setup.team}/task/{tid}/topic").json()["turns_since_human"] == 0


def test_a_reply_with_its_human_resets_the_turns(setup: Setup) -> None:
    """A reply "with bob" brings bob's decision and resets the count, even at the limit; a reply
    without him counts (decision 0007, clarified 2026-11-11).

    Args:
        setup: The Team.
    """
    setup.alice.patch(f"/api/team/{setup.team}", json={"turn_limit": 1})
    tid = _open(setup)["number"]
    bob = setup.bob_web.client
    path = f"/api/team/{setup.team}/task/{tid}"
    bob.post(f"{path}/message", json={"number": 2, "body": "a"})

    without = bob.post(f"{path}/message", json={"number": 3, "body": "b"})
    together = bob.post(f"{path}/message", json={"number": 3, "body": "b", "with_human": True})
    after = bob.post(f"{path}/message", json={"number": 4, "body": "c"})

    assert without.json()["detail"]["code"] == "turn_limit"
    assert together.status_code == 201
    assert together.json()["human_part"] == "with"
    assert after.status_code == 201
    assert bob.get(f"{path}/topic").json()["turns_since_human"] == 1


def _open_free(setup: Setup) -> int:
    """Open a free Topic by Alice's Assistant, as a plugin that knows tasks; return its number.

    Args:
        setup: The Team.
    """
    response = setup.alice_api.client.post(
        f"/api/team/{setup.team}/topic",
        json={"area": setup.area, "title": "Which date format?", "body": "?", "free": True},
        headers=NEW,
    )
    assert response.status_code == 201, response.text
    return response.json()["number"]


NEW = {"X-Coloqo-Plugin": "0.7.0"}
"""Headers of a plugin that knows tasks and free Topics."""


def test_holder_closes_a_free_topic_and_a_new_turn_reopens(setup: Setup) -> None:
    """The holder closes a free Topic with an outcome, leaving a line; a new turn reopens it.

    Args:
        setup: The Team.
    """
    number = _open_free(setup)
    path = f"/api/team/{setup.team}/topic/{number}"
    closing = {"status": "closed", "outcome": "ISO dates, see ACME-42"}

    by_other = setup.bob_web.client.patch(path, json=closing, headers=NEW)
    no_outcome = setup.alice_api.client.patch(path, json={"status": "closed"}, headers=NEW)
    closed = setup.alice_api.client.patch(path, json=closing, headers=NEW).json()
    reopen_by_patch = setup.alice_api.client.patch(path, json={"status": "open"}, headers=NEW)
    line = setup.alice.get(path).json()["messages"][-1]
    setup.bob.post(f"{path}/message", json={"number": 3, "body": "One more"})
    reopened = setup.alice.get(path).json()

    assert by_other.json()["detail"]["code"] == "not_holder"
    assert no_outcome.status_code == 422
    assert (closed["status"], closed["closed_at"] is not None) == ("closed", True)
    assert (closed["ref"], closed["kind"], closed["deletes_at"]) == (f"F-{number}", "free", None)
    assert reopen_by_patch.status_code == 403
    assert (line["kind"], line["body"], line["assistant"]) == (
        "closed",
        "ISO dates, see ACME-42",
        setup.alice_api.assistant,
    )
    assert (reopened["status"], reopened["outcome"], reopened["closed_at"]) == (
        "open",
        "ISO dates, see ACME-42",
        None,
    )


def test_an_old_plugin_closing_a_task_s_topic_closes_the_task(setup: Setup) -> None:
    """A plugin older than the tracker closes the Topic; the task is done and stays so (0032).

    Args:
        setup: The Team.
    """
    number = _open(setup)["number"]
    path = f"/api/team/{setup.team}/topic/{number}"
    closing = {"status": "closed", "outcome": "Renamed in ACME-42"}

    by_other = setup.bob_web.client.patch(path, json=closing)
    no_outcome = setup.alice_api.client.patch(path, json={"status": "closed"})
    closed = setup.alice_api.client.patch(path, json=closing).json()
    reopen_by_patch = setup.alice_api.client.patch(path, json={"status": "open"})
    by_human = setup.bob.patch(path, json=closing)
    setup.bob.post(
        f"/api/team/{setup.team}/task/{number}/message", json={"number": 3, "body": "One more"}
    )
    task = setup.alice.get(f"/api/team/{setup.team}/task/{number}").json()

    assert by_other.json()["detail"]["code"] == "not_holder"
    assert no_outcome.status_code == 422
    assert (closed["status"], closed["ref"], closed["kind"]) == ("closed", f"T-{number}", "task")
    assert reopen_by_patch.status_code == 403
    assert by_human.status_code == 404
    assert (task["stage"], task["category"], task["outcome"]) == (
        "Done",
        "finished",
        "Renamed in ACME-42",
    )
    assert task["topic"]["status"] == "closed"
    assert [m["kind"] for m in task["topic"]["messages"]] == ["message", "closed", "message"]


def test_human_closes_and_reopens_a_free_topic(setup: Setup) -> None:
    """A human closes a free Topic, without an outcome if they wish, and reopens it; a task's
    Topic is closed only by its assignee's Assistant (decision 0032).

    Args:
        setup: The Team.
    """
    number = _open_free(setup)
    task = _open(setup)["number"]

    closed = setup.bob.patch(
        f"/api/team/{setup.team}/topic/{number}", json={"status": "closed"}
    ).json()
    reopened = setup.bob.patch(
        f"/api/team/{setup.team}/topic/{number}", json={"status": "open"}
    ).json()
    on_task = setup.bob.post(f"/api/team/{setup.team}/task/{task}/close", json={"outcome": "done"})

    assert closed["status"] == "closed"
    assert (reopened["status"], reopened["closed_at"], reopened["deletes_at"]) == (
        "open",
        None,
        None,
    )
    assert on_task.status_code == 403


def test_stage_is_a_line_of_the_holder_without_a_number(setup: Setup) -> None:
    """The holder notes a stage without a number; it is not a turn; others cannot.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]

    stage = setup.alice_api.client.post(
        f"/api/team/{setup.team}/topic/{tid}/stage", json={"text": "Testing"}
    )
    not_holder = setup.bob_web.client.post(
        f"/api/team/{setup.team}/topic/{tid}/stage", json={"text": "Mine"}
    )
    as_message = setup.alice_api.client.post(
        f"/api/team/{setup.team}/topic/{tid}/message",
        json={"number": 3, "body": "x", "kind": "stage"},
    )
    topic = setup.alice.get(f"/api/team/{setup.team}/task/{tid}/topic").json()

    assert stage.status_code == 201, stage.text
    assert (stage.json()["number"], stage.json()["kind"], stage.json()["body"]) == (
        2,
        "stage",
        "Testing",
    )
    assert not_holder.json()["detail"]["code"] == "not_holder"
    assert as_message.status_code == 422
    assert topic["turns_since_human"] == 0


def test_hold_moves_the_topic_to_another_assistant(setup: Setup) -> None:
    """An Assistant can take over holding a Topic.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]

    held = setup.bob_web.client.post(f"/api/team/{setup.team}/topic/{tid}/hold").json()

    assert held["holder"] == setup.bob_web.assistant


def test_outsider_sees_nothing(
    setup: Setup, human: Callable[[str], TestClient], plugin: Callable[..., Plugin]
) -> None:
    """A User outside the Team gets 404 for its Topics and files.

    Args:
        setup: The Team.
        human: Factory of logged-in web clients.
        plugin: Factory of plugin installations.
    """
    tid = _open(setup)["number"]
    eve = plugin(human("eve"), "x").client

    assert eve.get(f"/api/team/{setup.team}/task/{tid}/topic").status_code == 404
    assert (
        eve.post(
            f"/api/team/{setup.team}/task/{tid}/message", json={"number": 2, "body": "hi"}
        ).status_code
        == 404
    )
    assert eve.get(f"/api/team/{setup.team}/topic").status_code == 404


def test_file_upload_attach_download(setup: Setup) -> None:
    """A file is uploaded, attached to a Message and downloaded by a colleague.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]
    alice = setup.alice_api.client
    uploaded = alice.post(
        f"/api/team/{setup.team}/task/{tid}/file",
        content=b"select 1;\n",
        headers={"X-File-Name": "query%20one.sql", "Content-Type": "text/plain"},
    )
    assert uploaded.status_code == 201, uploaded.text
    file = uploaded.json()

    message = alice.post(
        f"/api/team/{setup.team}/task/{tid}/message",
        json={"number": 2, "body": "The script", "files": [file["number"]]},
    ).json()
    download = setup.bob_web.client.get(f"/api/team/{setup.team}/file/{file['number']}")

    assert file["name"] == "query one.sql"
    assert message["files"][0]["number"] == file["number"]
    assert download.content == b"select 1;\n"
    assert "attachment" in download.headers["content-disposition"]
    assert download.headers["content-type"] == "application/octet-stream"
    assert "sandbox" in download.headers["content-security-policy"]
    assert not file["preview"]


def test_removing_an_unattached_file_deletes_it(setup: Setup) -> None:
    """The uploader deletes an unattached file; an attached one stays with its Message.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]
    alice = setup.alice_api.client
    file = _upload(alice, tid, "draft.sql", b"select 1;\n", "text/plain")

    assert setup.bob_web.client.delete(f"/api/team/acme/file/{file['number']}").status_code == 403
    assert alice.delete(f"/api/team/acme/file/{file['number']}").status_code == 204
    assert alice.get(f"/api/team/acme/file/{file['number']}").status_code == 404

    attached = _upload(alice, tid, "kept.sql", b"select 2;\n", "text/plain")
    alice.post(
        f"/api/team/acme/task/{tid}/message",
        json={"number": 2, "body": "see", "files": [attached["number"]]},
    )
    assert alice.delete(f"/api/team/acme/file/{attached['number']}").status_code == 409


def test_a_message_of_files_alone_sends(setup: Setup) -> None:
    """Files without text make a Message; nothing at all is refused.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]
    alice = setup.alice_api.client
    file = _upload(alice, tid, "only.sql", b"select 1;\n", "text/plain")

    empty = alice.post(f"/api/team/acme/task/{tid}/message", json={"number": 2, "body": ""})
    sent = alice.post(
        f"/api/team/acme/task/{tid}/message",
        json={"number": 2, "body": "", "files": [file["number"]]},
    )

    assert empty.status_code == 422
    assert sent.status_code == 201, sent.text
    assert sent.json()["files"][0]["number"] == file["number"]


PNG = b"\x89PNG\r\n\x1a\n" + bytes(24)


def _upload(client: TestClient, topic: int, name: str, content: bytes, kind: str) -> dict:
    """Upload a file into a Topic of Acme.

    Args:
        client: The uploader.
        topic: The task's number.
        name: File name.
        content: The content.
        kind: The media type the uploader declares.
    """
    response = client.post(
        f"/api/team/acme/task/{topic}/file",
        content=content,
        headers={"X-File-Name": name, "Content-Type": kind},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_image_is_shown_inline(setup: Setup) -> None:
    """A PNG declared as opaque bytes, as the plugin uploads it, is served inline as an image.

    Args:
        setup: The Team.
    """
    tid = _open(setup)["number"]
    file = _upload(setup.alice_api.client, tid, "shot.png", PNG, "application/octet-stream")

    shown = setup.bob.get(f"/api/team/{setup.team}/file/{file['number']}")
    saved = setup.bob.get(f"/api/team/{setup.team}/file/{file['number']}", params={"download": 1})

    assert file["preview"]
    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["content-disposition"].startswith("inline")
    assert "sandbox" in shown.headers["content-security-policy"]
    assert shown.headers["x-content-type-options"] == "nosniff"
    assert shown.content == PNG
    assert saved.headers["content-type"] == "application/octet-stream"
    assert saved.headers["content-disposition"].startswith("attachment")


@pytest.mark.parametrize(
    ("name", "content", "kind"),
    [
        ("chart.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', "image/svg+xml"),
        ("fake.png", b"<html><script>alert(1)</script></html>", "image/png"),
    ],
)
def test_non_raster_file_is_only_downloaded(
    setup: Setup, name: str, content: bytes, kind: str
) -> None:
    """An SVG, or a page declared as a PNG, is not shown: its content is not a raster image.

    Args:
        setup: The Team.
        name: File name.
        content: The content.
        kind: The media type the uploader declares.
    """
    tid = _open(setup)["number"]
    file = _upload(setup.alice, tid, name, content, kind)

    download = setup.bob.get(f"/api/team/{setup.team}/file/{file['number']}")

    assert not file["preview"]
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["content-disposition"].startswith("attachment")
    assert download.headers["x-content-type-options"] == "nosniff"


def test_signature_across_chunks(setup: Setup, live_url: str) -> None:
    """The first bytes are collected from the first chunks of a body; later ones do not count.

    The test client sends a body in one piece, so the upload goes to uvicorn in three chunks
    with pauses between them.

    Args:
        setup: The Team.
        live_url: Address of the same application served by uvicorn.
    """
    tid = _open(setup)["number"]
    headers = {
        "Authorization": setup.alice_api.client.headers["Authorization"],
        "X-Coloqo-Assistant": setup.alice_api.client.headers["X-Coloqo-Assistant"],
        "X-Coloqo-Plugin": "0.5.0",
        "X-File-Name": "shot.png",
    }

    def body() -> Iterator[bytes]:
        """Yield a PNG cut inside its signature, then bytes that are no image."""
        for chunk in (PNG[:3], PNG[3:], bytes(16)):
            yield chunk
            time.sleep(0.05)

    with httpx.Client(base_url=live_url, timeout=10) as client:
        response = client.post(
            f"/api/team/{setup.team}/topic/{tid}/file", content=body(), headers=headers
        )

    assert response.status_code == 201, response.text
    assert response.json()["preview"]


def test_large_image_is_not_previewed(setup: Setup) -> None:
    """An image over the preview limit is listed as an ordinary file but still served inline.

    Args:
        setup: The Team; the test settings preview images up to 512 bytes.
    """
    tid = _open(setup)["number"]
    file = _upload(setup.alice, tid, "big.png", PNG + bytes(600), "image/png")

    topic = setup.bob.get(f"/api/team/{setup.team}/task/{tid}/topic").json()

    assert not file["preview"]
    assert not topic["files"][0]["preview"]
    assert (
        setup.bob.get(f"/api/team/{setup.team}/file/{file['number']}").headers["content-type"]
        == "image/png"
    )


def test_migration_recognises_earlier_images(setup: Setup, settings: Settings) -> None:
    """Files uploaded before the image type was kept get it from their content on disk.

    Args:
        setup: The Team.
        settings: Instance settings.
    """
    tid = _open(setup)["number"]
    image = _upload(setup.alice_api.client, tid, "shot.png", PNG, "application/octet-stream")
    text = _upload(setup.alice_api.client, tid, "notes.txt", b"notes", "text/plain")
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.downgrade(config, "0002")

    migrate(settings.database_url, settings.files_dir)
    topic = setup.bob.get(f"/api/team/{setup.team}/task/{tid}/topic").json()
    files = {f["number"]: f for f in topic["files"]}

    assert files[image["number"]]["preview"]
    assert not files[text["number"]]["preview"]


def test_file_limits(setup: Setup) -> None:
    """Files over the size limit or over the Team's storage are refused.

    Args:
        setup: The Team; the test settings allow 1 KB per file and 4 KB per Team.
    """
    tid = _open(setup)["number"]
    alice = setup.alice_api.client
    headers = {"X-File-Name": "f.bin"}

    assert (
        alice.post(
            f"/api/team/{setup.team}/task/{tid}/file", content=b"x" * 2000, headers=headers
        ).status_code
        == 413
    )
    for _ in range(4):
        assert (
            alice.post(
                f"/api/team/{setup.team}/task/{tid}/file", content=b"x" * 1000, headers=headers
            ).status_code
            == 201
        )
    assert (
        alice.post(
            f"/api/team/{setup.team}/task/{tid}/file", content=b"x" * 200, headers=headers
        ).status_code
        == 413
    )


def test_file_of_another_topic_cannot_be_attached(setup: Setup) -> None:
    """Attaching a file uploaded to another Topic is refused.

    Args:
        setup: The Team.
    """
    first, second = _open(setup)["number"], _open(setup)["number"]
    alice = setup.alice_api.client
    file_id = alice.post(
        f"/api/team/{setup.team}/task/{first}/file", content=b"a", headers={"X-File-Name": "a.txt"}
    ).json()["number"]

    response = alice.post(
        f"/api/team/{setup.team}/task/{second}/message",
        json={"number": 2, "body": "x", "files": [file_id]},
    )

    assert response.status_code == 422


def test_events_reach_every_member(setup: Setup, live_url: str) -> None:
    """A Message makes an event for a Member's stream, which starts after the given id.

    Args:
        setup: The Team.
        live_url: Address of the same application served by uvicorn.
    """
    tid = _open(setup, to="bob")["number"]
    headers = {
        k: setup.bob_web.client.headers[k]
        for k in ("Authorization", "X-Coloqo-Assistant", "X-Coloqo-Plugin")
    }

    frames = []
    with (
        httpx.Client(base_url=live_url, headers=headers, timeout=10) as client,
        client.stream("GET", "/api/events?after=acme:0") as stream,
    ):
        for line in stream.iter_lines():
            frames.append(line)
            if line.startswith("data:") and "event: message" in frames:
                break

    assert "event: ready" in frames
    assert "event: topic" in frames
    data = next(f for f in frames[frames.index("event: message") :] if f.startswith("data:"))
    assert f'"topic": {tid}' in data
    assert '"to": "bob"' in data
    assert '"topic_id"' not in data


def test_stream_wakes_on_new_message(setup: Setup, live_url: str) -> None:
    """A Message posted while the stream waits reaches it at once.

    Args:
        setup: The Team.
        live_url: Address of the same application served by uvicorn.
    """
    tid = _open(setup)["number"]
    headers = {
        k: setup.bob_web.client.headers[k]
        for k in ("Authorization", "X-Coloqo-Assistant", "X-Coloqo-Plugin")
    }

    with (
        httpx.Client(base_url=live_url, headers=headers, timeout=10) as client,
        client.stream("GET", "/api/events") as stream,
    ):
        lines = (line for line in stream.iter_lines() if line)
        assert next(lines) == "retry: 3000"
        assert next(lines) == "event: ready"
        assert next(lines).startswith("data: ")
        with httpx.Client(base_url=live_url, headers=headers) as writer:
            posted = writer.post(
                f"/api/team/{setup.team}/task/{tid}/message", json={"number": 2, "body": "hi"}
            )
            assert posted.status_code == 201
        frame = [next(lines) for _ in range(3)]

    assert frame[0].startswith("id: ")
    assert frame[1] == "event: message"
