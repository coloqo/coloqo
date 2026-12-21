"""Tasks: the tracker's API (decisions 0031, 0032, 0033).

A task is ``T-<number>`` in its Team. Only the assignee's Assistant moves and closes it; a human
plans — assigns and orders — in the web or, for assigning, through their own Assistant. Planning
needs the tracker on, moving a task to another parent included (decision 0034); taking, moving by
stages and closing work without it. Every change goes to the task's timeline.
"""

from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from coloqo_server.api.teams import find_area, team_for
from coloqo_server.api.topics import (
    FEED_LIMIT,
    FileOut,
    TopicDetail,
    assistants_by_id,
    feed,
    file_outs,
    hold,
    post,
    pseudonyms,
    ref,
    status_event,
    topic_detail,
    topic_head,
)
from coloqo_server.events import add_event
from coloqo_server.models import (
    CATEGORY,
    Area,
    Category,
    File,
    Member,
    MessageKind,
    Move,
    Stage,
    StageKind,
    Task,
    TaskEvent,
    TaskLink,
    TaskType,
    Team,
    Topic,
    TopicStatus,
    User,
    Workflow,
)
from coloqo_server.planning import join_by_parent
from coloqo_server.security import DB, Actor, ActorDep, now, require_reader, require_writer
from coloqo_server.tracker import add_link, first_link, new_task, record
from coloqo_server.workflows import first_of, first_of_kind, stages_of, start_of, workflow_for

router = APIRouter(tags=["tasks"])

MOVE_MAX = timedelta(hours=12)
"""The longest move interval accepted; a longer one is a session left open overnight."""


class LinkOut(BaseModel):
    """A link to an issue of an external tracker.

    Attributes:
        key: The issue's key.
        url: Its address, if known.
    """

    key: str
    url: str


class Progress(BaseModel):
    """What a promise holds, done against all.

    Attributes:
        done: Done or delivered.
        total: All but the cancelled and withdrawn.
    """

    done: int
    total: int


class TaskOut(BaseModel):
    """A task in a list.

    Attributes:
        team: The Team's slug.
        number: Its number in the Team.
        ref: Short reference, ``T-<number>``.
        type: ``task`` or ``promise``.
        area: The Area's slug.
        area_name: The Area's name.
        title: One line.
        stage: Its stage's name.
        stage_kind: That stage's fixed kind.
        category: ``to_do``, ``in_progress`` or ``finished``.
        assignee: Pseudonym of the human it is assigned to.
        waiting: What it waits for, while it waits.
        outcome: How it ended.
        parent: The number of the task or promise it belongs to.
        parent_title: Its title, so a reader knows what it is without opening it.
        source: The number of the task within which it was created.
        source_title: Its title, so a reader knows what it is without opening it.
        delivery: The task's meaning in the business's language (decision 0036).
        works_for: The number of the task whose delivery this one works for.
        working_for_it: The numbers of the tasks that work for this one's delivery.
        subtask: Its parent is a task: it works for that task's delivery (decision 0036).
        links: Its links to external issues.
        has_topic: It has a Topic.
        holder: Name of the Assistant holding its Topic.
        holder_key: Its key.
        created_by: Pseudonym of whoever created it.
        rank: Its place within its status: smaller stands higher.
        period_start: A promise's first day.
        period_end: A promise's last day.
        progress: For a promise, what it holds: done against all, the cancelled and withdrawn
            left out (decision 0031).
        created_at: Creation time.
        updated_at: Time of its newest activity.
        started_at: Its first move into work.
        finished_at: When it was finished.
    """

    team: str
    number: int
    ref: str
    type: TaskType
    area: str
    area_name: str
    title: str
    stage: str
    stage_kind: StageKind
    category: Category
    assignee: str | None
    waiting: str | None
    outcome: str
    parent: int | None
    parent_title: str | None = None
    source: int | None
    source_title: str | None = None
    delivery: str = ""
    works_for: int | None = None
    working_for_it: list[int] = Field(default_factory=list)
    subtask: bool = False
    links: list[LinkOut]
    has_topic: bool
    holder: str | None
    holder_key: str | None
    created_by: str | None
    rank: float
    period_start: date | None = None
    period_end: date | None = None
    progress: Progress | None = None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class TimelineOut(BaseModel):
    """An entry of a task's timeline (decision 0033).

    Attributes:
        kind: ``created``, ``stage``, ``skipped``, ``assigned``, ``waiting``, ``resumed``,
            ``described``, ``linked``, ``retitled``, ``area``, ``period``, ``parent``,
            ``child_in``, ``child_out``, ``delivery``, ``works_for``, ``attached``, ``closed``,
            ``revised``.
        author: Pseudonym of the human on whose behalf it happened; ``None`` for Coloqo.
        assistant: Name of the Assistant that did it, if any.
        data: What the kind carries.
        created_at: When it happened.
    """

    kind: str
    author: str | None
    assistant: str | None
    data: dict
    created_at: datetime


class TaskDetail(TaskOut):
    """A task with its description, timeline and Topic.

    Attributes:
        description: Markdown.
        timeline: Its timeline, oldest first.
        files: The task's own files (decision 0042).
        topic: Its Topic with some Messages, if it has one.
    """

    description: str
    timeline: list[TimelineOut]
    files: list[FileOut] = Field(default_factory=list)
    topic: TopicDetail | None


class StageOut(BaseModel):
    """A stage of a workflow.

    Attributes:
        name: Its name.
        kind: Its fixed kind.
        category: Its kind's category.
    """

    name: str
    kind: StageKind
    category: Category


class WorkflowOut(BaseModel):
    """A workflow with its stages in order.

    Attributes:
        type: The type of task it serves.
        areas: Slugs of the Areas whose tasks move by it; empty for the promise workflow.
        stages: Its stages.
    """

    type: TaskType
    areas: list[str]
    stages: list[StageOut]


class TaskIn(BaseModel):
    """A new task in the backlog: planning, so the tracker must be on (decision 0032).

    Attributes:
        area: The Area's slug.
        title: One line.
        description: Markdown.
        type: ``task`` or ``promise``.
        parent: The number of the task or promise it belongs to.
        source: The number of the task within which it is created; by default the task whose
            Topic the calling Assistant holds, if exactly one.
        assignee: Pseudonym of the human to assign it to.
        links: Keys or addresses of external issues.
        period_start: A promise's first day.
        period_end: A promise's last day.
        delivery: The task's meaning in the business's language (decision 0036).
        works_for: The number of the task whose delivery it works for.
        files: Numbers of files uploaded to the Team to bind to the task (decision 0042).
    """

    area: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=50_000)
    type: TaskType = TaskType.Task
    period_start: date | None = None
    period_end: date | None = None
    parent: int | None = None
    source: int | None = None
    assignee: str | None = None
    links: list[str] = Field(default_factory=list, max_length=20)
    delivery: str = Field(default="", max_length=2000)
    works_for: int | None = None
    files: list[int] = Field(default_factory=list, max_length=20)


class TakeIn(BaseModel):
    """Taking a task into work (decision 0032).

    Attributes:
        body: The first Message of its Topic, when the Topic is opened now.
        reassign: Take a task assigned to another human, as an explicit reassignment.
        with_human: The Assistant's human asked for the first Message or saw its text.
    """

    body: str | None = Field(default=None, max_length=50_000)
    reassign: bool = False
    with_human: bool = False


class StageIn(BaseModel):
    """Moving a task to another stage of work.

    Attributes:
        stage: The stage's name, any case.
        skip: Stages passed at once, by name, each with its reason ("no documentation
            changes"); the timeline keeps them.
        comment: A line about the move.
    """

    stage: str = Field(min_length=1, max_length=60)
    skip: dict[str, str] = Field(default_factory=dict, max_length=20)
    comment: str = Field(default="", max_length=300)


class WaitIn(BaseModel):
    """An external wait over the task's stage (decision 0033).

    Attributes:
        what: Whom or what the task waits for.
    """

    what: str = Field(min_length=1, max_length=300)


class CloseIn(BaseModel):
    """Closing a task or a promise.

    Attributes:
        outcome: A line or two, with the MR or issue links.
        cancelled: Closed without a result: a task cancelled, a promise withdrawn.
        missed: A promise whose period ended without the delivery: not delivered (0032).
    """

    outcome: str = Field(min_length=1, max_length=5000)
    cancelled: bool = False
    missed: bool = False


class TaskPatch(BaseModel):
    """Editing a task; every description is kept in the timeline.

    Attributes:
        title: A new title.
        description: A new description.
        area: A new Area, by slug; the number stays.
        period_start: A promise's first day.
        period_end: A promise's last day.
        parent: The number of the task or promise to move it under; ``null`` takes it out of its
            parent (decision 0034).
        delivery: Its delivery's new text; empty clears it (decision 0036).
        works_for: The number of the task whose delivery it works for; ``null`` unlinks it.
        files: Numbers of files uploaded to the Team to bind to the task (decision 0042).
    """

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=50_000)
    area: str | None = Field(default=None, min_length=1, max_length=40)
    period_start: date | None = None
    period_end: date | None = None
    parent: int | None = None
    delivery: str | None = Field(default=None, max_length=2000)
    works_for: int | None = None
    files: list[int] | None = Field(default=None, max_length=20)


class LinkIn(BaseModel):
    """A link to an external issue.

    Attributes:
        key: The issue's key or address.
        url: Its address.
    """

    key: str = Field(min_length=1, max_length=500)
    url: str = Field(default="", max_length=500)


class AssignIn(BaseModel):
    """Assigning a task: planning (decision 0031), by a human or their Assistant (0032).

    Attributes:
        assignee: Pseudonym of a human of the Team; ``None`` to unassign.
        hand_over: Take a task in work away from its assignee, after the human confirmed it.
    """

    assignee: str | None = None
    hand_over: bool = False


class OrderIn(BaseModel):
    """Placing a task within its status: higher matters more (decision 0031).

    Attributes:
        before: The number of the task it goes right above.
        after: The number of the task it goes right below.
    """

    before: int | None = None
    after: int | None = None


class MoveIn(BaseModel):
    """An interval of whose move it was, between an Assistant and its human (decision 0033).

    Attributes:
        move: ``assistant`` from a human's prompt to the Assistant's stop, ``human`` from the
            stop to the next prompt.
        start: When it began.
        end: When it ended.
    """

    move: Literal["assistant", "human"]
    start: datetime
    end: datetime


class MovesIn(BaseModel):
    """Move intervals of the calling session.

    Attributes:
        intervals: The intervals, any order.
    """

    intervals: list[MoveIn] = Field(max_length=500)


class MovesOut(BaseModel):
    """What was recorded.

    Attributes:
        recorded: Intervals kept; a repeated or a malformed one is not.
    """

    recorded: int


async def task_outs(db: AsyncSession, tasks: list[Task]) -> list[TaskOut]:
    """Build the list view of tasks.

    Args:
        db: Database session.
        tasks: The tasks.
    """
    if not tasks:
        return []
    ids = [task.id for task in tasks]
    teams = {
        t.id: t
        for t in await db.scalars(select(Team).where(Team.id.in_({x.team_id for x in tasks})))
    }
    areas = {
        a.id: a
        for a in await db.scalars(select(Area).where(Area.id.in_({x.area_id for x in tasks})))
    }
    stages = {
        s.id: s
        for s in await db.scalars(select(Stage).where(Stage.id.in_({x.stage_id for x in tasks})))
    }
    related = (
        {x.parent_id for x in tasks}
        | {x.source_id for x in tasks}
        | {x.works_for_id for x in tasks}
    ) - {None}
    numbers: dict[int, int] = {}
    titles: dict[int, str] = {}
    tasks_above: set[int] = set()
    for task_id, number, type_, title in await db.execute(
        select(Task.id, Task.number, Task.type, Task.title).where(Task.id.in_(related))
    ):
        numbers[task_id] = number
        titles[task_id] = title
        if type_ == TaskType.Task:
            tasks_above.add(task_id)
    links: dict[int, list[LinkOut]] = {}
    for link in await db.scalars(
        select(TaskLink).where(TaskLink.task_id.in_(ids)).order_by(TaskLink.id)
    ):
        links.setdefault(link.task_id, []).append(LinkOut(key=link.key, url=link.url))
    topics = {t.task_id: t for t in await db.scalars(select(Topic).where(Topic.task_id.in_(ids)))}
    holders = await assistants_by_id(db, {t.holder_assistant_id for t in topics.values()})
    working: dict[int, list[int]] = {}
    for target, number in await db.execute(
        select(Task.works_for_id, Task.number)
        .where(Task.works_for_id.in_(ids))
        .order_by(Task.number)
    ):
        working.setdefault(target, []).append(number)
    progress: dict[int, Progress] = {}
    promises = [x.id for x in tasks if x.type == TaskType.Promise]
    if promises:
        counts: dict[int, list[int]] = {pid: [0, 0] for pid in promises}
        rows = await db.execute(
            select(Task.parent_id, Stage.kind)
            .join(Stage, Stage.id == Task.stage_id)
            .where(Task.parent_id.in_(promises))
        )
        for parent_id, kind in rows:
            if kind in (StageKind.Cancelled, StageKind.Withdrawn):
                continue
            counts[parent_id][1] += 1
            if kind in (StageKind.Done, StageKind.Delivered):
                counts[parent_id][0] += 1
        progress = {pid: Progress(done=d, total=t) for pid, (d, t) in counts.items()}
    users = await pseudonyms(db, {x.assignee_id for x in tasks} | {x.created_by for x in tasks})
    result = []
    for task in tasks:
        stage = stages[task.stage_id]
        area = areas.get(task.area_id)
        topic = topics.get(task.id)
        holder = holders.get(topic.holder_assistant_id or 0) if topic else None
        result.append(
            TaskOut(
                team=teams[task.team_id].slug,
                number=task.number,
                ref=ref(task.number),
                type=task.type,
                area=area.slug if area else "",
                area_name=area.name if area else "",
                title=task.title,
                stage=stage.name,
                stage_kind=stage.kind,
                category=CATEGORY[stage.kind],
                assignee=users.get(task.assignee_id) if task.assignee_id else None,
                waiting=task.waiting,
                outcome=task.outcome,
                parent=numbers.get(task.parent_id) if task.parent_id else None,
                parent_title=titles.get(task.parent_id) if task.parent_id else None,
                source=numbers.get(task.source_id) if task.source_id else None,
                source_title=titles.get(task.source_id) if task.source_id else None,
                delivery=task.delivery,
                works_for=numbers.get(task.works_for_id) if task.works_for_id else None,
                subtask=task.parent_id in tasks_above,
                working_for_it=working.get(task.id, []),
                links=links.get(task.id, []),
                has_topic=topic is not None,
                holder=holder.name if holder else None,
                holder_key=holder.key if holder else None,
                created_by=users.get(task.created_by),
                rank=task.rank,
                period_start=task.period_start,
                period_end=task.period_end,
                progress=progress.get(task.id),
                created_at=task.created_at,
                updated_at=task.updated_at,
                started_at=task.started_at,
                finished_at=task.finished_at,
            )
        )
    return result


async def timeline(db: AsyncSession, task: Task) -> list[TimelineOut]:
    """Return a task's timeline, oldest first.

    Args:
        db: Database session.
        task: The task.
    """
    events = list(
        await db.scalars(
            select(TaskEvent)
            .where(TaskEvent.task_id == task.id)
            .order_by(TaskEvent.created_at, TaskEvent.id)
        )
    )
    named = {e.data.get(key) for e in events if e.kind == "assigned" for key in ("from", "to")}
    users = await pseudonyms(db, {e.author_user_id for e in events} | named)
    assistants = await assistants_by_id(db, {e.author_assistant_id for e in events})

    def shown(event: TaskEvent) -> dict:
        """Return an entry's data as readers see it: people by pseudonym, never by id (0025).

        Args:
            event: The entry.
        """
        if event.kind != "assigned":
            return event.data
        return {
            key: users.get(value) if key in ("from", "to") and value else value
            for key, value in event.data.items()
        }

    return [
        TimelineOut(
            kind=e.kind,
            author=users.get(e.author_user_id) if e.author_user_id else None,
            assistant=a.name if (a := assistants.get(e.author_assistant_id or 0)) else None,
            data=shown(e),
            created_at=e.created_at,
        )
        for e in events
    ]


async def task_for(
    db: AsyncSession, team: str, number: int, actor: Actor, write: bool = False
) -> tuple[Task, Team]:
    """Return a task by its Team's slug and number, locked when it is to be changed.

    Args:
        db: Database session.
        team: The Team's slug, current or former.
        number: The task's number.
        actor: The caller.
        write: The caller is about to change it: an Assistant must be linked to its Team.

    Raises:
        HTTPException: 404 when there is no such task in the caller's Teams; 403 when the
            caller may not write there.
    """
    require_reader(actor)
    found, _ = await team_for(db, team, actor.user.id)
    query = select(Task).where(Task.team_id == found.id, Task.number == number)
    task = await db.scalar(query.with_for_update() if write else query)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No such task {found.slug}/{ref(number)}")
    if write:
        await require_writer(db, actor, found.id)
    return task, found


def need_tracker(team: Team) -> None:
    """Refuse planning in a Team without the tracker (decision 0032).

    Args:
        team: The Team.

    Raises:
        HTTPException: 409 ``no_tracker``.
    """
    if not team.tracker:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "code": "no_tracker",
                "message": f"«{team.name}» has no tracker: no backlog and no assigning. A Team "
                "owner turns the tracker on in the Team's settings; until then mention found "
                "work in the Topic.",
            },
        )


def need_assignees_assistant(actor: Actor, task: Task, label: str, topic: Topic | None) -> None:
    """Refuse anyone but an Assistant of the task's assignee (decision 0032).

    The Assistant holding the task's Topic may close it too, as plugins older than the tracker
    do through the Topic.

    Args:
        actor: The caller.
        task: The task.
        label: How the caller names the task.
        topic: The task's Topic, when the holder is allowed.

    Raises:
        HTTPException: 403 for a human; 409 ``not_assignee`` for another Assistant.
    """
    if actor.assistant is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Only the assignee's Assistant moves {label}: ask yours (decision 0032)",
        )
    # The holder of its Topic closes it too, as plugins older than the tracker do, but only while
    # the task has no other assignee: a task handed over is no longer the former holder's.
    holder = (
        topic is not None
        and topic.holder_assistant_id == actor.assistant.id
        and task.assignee_id is None
    )
    if task.assignee_id != actor.user.id and not holder:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "code": "not_assignee",
                "message": f"{label} is not assigned to your user; write in its Topic instead, "
                "or take it with reassign=true if your user takes it over.",
            },
        )


async def task_event(
    db: AsyncSession, actor: Actor | None, task: Task, change: str, **more: object
) -> set[int]:
    """Tell the Team that a task changed.

    Args:
        db: Database session.
        actor: Who changed it; ``None`` for Coloqo.
        task: The task, in its new state.
        change: ``created``, ``stage``, ``assigned``, ``waiting``, ``resumed``, ``closed``, ...
        more: More data.

    Returns:
        The Users who got the event, to wake after the commit.
    """
    team = await db.get(Team, task.team_id)
    area = await db.get(Area, task.area_id)
    stage = await db.get(Stage, task.stage_id)
    assert team is not None and stage is not None
    users = await pseudonyms(db, {task.assignee_id})
    author = None
    if actor is not None and actor.assistant is not None:
        author = (await assistants_by_id(db, {actor.assistant.id})).get(actor.assistant.id)
    data = {
        "team": team.slug,
        "topic_kind": "task",
        "task": task.number,
        "ref": ref(task.number),
        "title": task.title,
        "area": area.name if area else "",
        "event": change,
        "stage": stage.name,
        "stage_kind": stage.kind.value,
        "assignee": users.get(task.assignee_id or 0),
        "author": author.name if author else (actor.user.pseudonym if actor else "Coloqo"),
        "author_assistant": author.key if author else None,
    } | more
    return await add_event(db, team.id, "task", data)


async def stage_by_name(db: AsyncSession, task: Task, name: str, label: str) -> Stage:
    """Return a stage of the task's workflow by its name, any case.

    Args:
        db: Database session.
        task: The task.
        name: The stage's name.
        label: How the caller names the task.

    Raises:
        HTTPException: 422 when the workflow has no such stage; the detail lists them.
    """
    current = await db.get(Stage, task.stage_id)
    assert current is not None
    stages = await stages_of(db, current.workflow_id)
    for stage in stages:
        if stage.name.lower() == name.strip().lower():
            return stage
    raise HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        f"{label} has no stage {name!r}; its stages: {', '.join(s.name for s in stages)}",
    )


async def topic_of(db: AsyncSession, task: Task, lock: bool = False) -> Topic | None:
    """Return a task's Topic, if it has one.

    Args:
        db: Database session.
        task: The task.
        lock: Lock its row, to number a new Message.
    """
    query = select(Topic).where(Topic.task_id == task.id)
    return await db.scalar(query.with_for_update() if lock else query)


async def move_to(
    db: AsyncSession, actor: Actor, task: Task, stage: Stage, line: str, data: dict
) -> set[int]:
    """Move a locked task to a stage: timeline, Topic line, event.

    Args:
        db: Database session.
        actor: Who moves it.
        task: The task.
        stage: The new stage.
        line: The service line its Topic shows.
        data: More timeline data.

    Returns:
        The Users who got events, to wake after the commit.
    """
    former = await db.get(Stage, task.stage_id)
    assert former is not None
    task.stage_id = stage.id
    if CATEGORY[stage.kind] == Category.InProgress and task.started_at is None:
        task.started_at = now()
    record(
        db,
        task,
        "stage",
        actor,
        {"from": former.name, "to": stage.name, "kind": stage.kind.value} | data,
    )
    recipients: set[int] = set()
    topic = await topic_of(db, task, lock=True)
    if topic is not None:
        _, recipients = await post(db, actor, topic, line, MessageKind.Stage, None, [])
    return recipients | await task_event(db, actor, task, "stage")


async def close_task(
    db: AsyncSession,
    actor: Actor,
    task: Task,
    outcome: str,
    cancelled: bool,
    label: str,
    topic: Topic | None = None,
    missed: bool = False,
) -> set[int]:
    """Finish a locked task as done or cancelled, a promise as delivered, not delivered or
    withdrawn; its Topic closes with it (decision 0032).

    Args:
        db: Database session.
        actor: The assignee's Assistant, or the holder of its Topic.
        task: The task.
        outcome: A line or two with the links.
        cancelled: Closed without a result.
        label: How the caller names the task.
        topic: Its Topic, already locked, if the caller came through it.
        missed: A promise not delivered in its period.

    Returns:
        The Users who got events, to wake after the commit.

    Raises:
        HTTPException: 403 for a human; 409 ``not_assignee`` for another Assistant, or
            ``finished`` when it is finished already; 422 without an outcome or without a
            finished stage of the kind asked.
    """
    topic = topic or await topic_of(db, task, lock=True)
    need_assignees_assistant(actor, task, label, topic)
    current = await db.get(Stage, task.stage_id)
    assert current is not None
    if CATEGORY[current.kind] == Category.Finished:
        message = f"{label} is finished already: {task.outcome}"
        if task.type == TaskType.Promise:
            message += ". A closed promise's outcome is revisable: revise it, not a new task"
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "finished", "message": message})
    if not outcome.strip():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Close with an outcome: a line or two and the MR or issue link",
        )
    stages = await stages_of(db, current.workflow_id)
    if task.type == TaskType.Promise:
        kind = (
            StageKind.Withdrawn
            if cancelled
            else StageKind.NotDelivered
            if missed
            else StageKind.Delivered
        )
    else:
        kind = StageKind.Cancelled if cancelled else StageKind.Done
    stage = first_of_kind(stages, kind)
    if stage is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"The workflow of {label} has no {kind} stage"
        )
    moment = now()
    task.stage_id = stage.id
    task.outcome = outcome.strip()
    task.finished_at = moment
    task.waiting = None
    record(
        db,
        task,
        "closed",
        actor,
        {"from": current.name, "to": stage.name, "kind": stage.kind.value, "outcome": task.outcome},
    )
    recipients = await task_event(db, actor, task, "closed", outcome=task.outcome)
    if topic is not None:
        topic.outcome = task.outcome
        if topic.status != TopicStatus.Closed:
            _, more = await post(db, actor, topic, task.outcome, MessageKind.Closed, None, [])
            recipients |= more
            topic.status = TopicStatus.Closed
            topic.closed_at = moment
            topic.updated_at = moment
            recipients |= await status_event(db, actor, topic)
    return recipients


async def revise_outcome(
    db: AsyncSession,
    actor: Actor,
    task: Task,
    outcome: str,
    cancelled: bool,
    missed: bool,
    label: str,
) -> set[int]:
    """Set a closed promise's outcome again; its history keeps the previous one (decision 0043).

    The composition of a promise changes after it closes when its unfinished tasks move under
    a successor; the outcome follows. Promises only: a finished task stays final.

    Args:
        db: Database session.
        actor: The promise's assignee's Assistant, or the assignee in the web.
        task: The task.
        outcome: The new text, a line or two with the links.
        cancelled: The promise is withdrawn.
        missed: The promise is not delivered.
        label: How the caller names the task.

    Returns:
        The Users who got events, to wake after the commit.

    Raises:
        HTTPException: 403 for a human but the assignee; 409 ``not_promise`` for a task,
            ``not_finished`` for a promise that is not closed, ``not_assignee`` for another
            Assistant; 422 without an outcome or without a finished stage of the kind asked.
    """
    if task.type != TaskType.Promise:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"code": "not_promise", "message": f"{label} is a task: a finished task is final"},
        )
    current = await db.get(Stage, task.stage_id)
    assert current is not None
    if CATEGORY[current.kind] != Category.Finished:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"code": "not_finished", "message": f"{label} is not finished: close it first"},
        )
    topic = await topic_of(db, task, lock=True)
    if actor.assistant is None:
        if task.assignee_id != actor.user.id:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, f"Only the assignee of {label} revises its outcome"
            )
    else:
        need_assignees_assistant(actor, task, label, topic)
    if not outcome.strip():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Revise with an outcome: a line or two and the MR or issue link",
        )
    kind = (
        StageKind.Withdrawn
        if cancelled
        else StageKind.NotDelivered
        if missed
        else StageKind.Delivered
    )
    stages = await stages_of(db, current.workflow_id)
    stage = first_of_kind(stages, kind)
    if stage is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"The workflow of {label} has no {kind} stage"
        )
    previous = task.outcome
    task.stage_id = stage.id
    task.outcome = outcome.strip()
    record(
        db,
        task,
        "revised",
        actor,
        {
            "from": current.name,
            "to": stage.name,
            "kind": stage.kind.value,
            "outcome": task.outcome,
            "previous": previous,
        },
    )
    recipients = await task_event(db, actor, task, "revised", outcome=task.outcome)
    if topic is not None:
        topic.outcome = task.outcome
    return recipients


async def detail(
    request: Request,
    db: AsyncSession,
    actor: Actor,
    task: Task,
    limit: int = 50,
    from_unread: bool = False,
) -> TaskDetail:
    """Build a task with its description, timeline, own files and Topic.

    Args:
        request: The incoming request, for the instance's settings.
        db: Database session.
        actor: The caller.
        task: The task.
        limit: How many of its Topic's Messages.
        from_unread: Start at the caller's first unread Message when more are unread.
    """
    (summary,) = await task_outs(db, [task])
    topic = await topic_of(db, task)
    shown = None
    if topic is not None:
        messages = await feed(db, actor, topic, None, None, limit, from_unread)
        shown = await topic_detail(request, db, actor, topic, messages)
    file_rows = list(
        await db.scalars(select(File).where(File.task_id == task.id).order_by(File.number))
    )
    return TaskDetail(
        **summary.model_dump(),
        description=task.description,
        timeline=await timeline(db, task),
        files=await file_outs(db, file_rows, request.app.state.settings.preview_max_bytes),
        topic=shown,
    )


async def assignee_by_name(db: AsyncSession, team_id: int, name: str) -> User:
    """Return a human of the Team by pseudonym, any case.

    Args:
        db: Database session.
        team_id: The Team.
        name: The pseudonym.

    Raises:
        HTTPException: 422 when nobody in the Team is called so; the detail lists the Members.
    """
    members = list(
        await db.scalars(
            select(User).join(Member, Member.user_id == User.id).where(Member.team_id == team_id)
        )
    )
    wanted = name.strip().lstrip("@").lower()
    for user in members:
        if user.pseudonym and user.pseudonym.lower() == wanted:
            return user
    raise HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        f"Nobody in the Team is called {name!r}. Members: "
        + ", ".join(sorted(u.pseudonym for u in members if u.pseudonym)),
    )


async def held_task(db: AsyncSession, actor: Actor) -> Task | None:
    """Return the one unfinished task whose Topic the calling Assistant holds, if exactly one.

    Args:
        db: Database session.
        actor: The caller.
    """
    if actor.assistant is None:
        return None
    rows = list(
        await db.scalars(
            select(Task)
            .join(Topic, Topic.task_id == Task.id)
            .where(Topic.holder_assistant_id == actor.assistant.id, Task.finished_at.is_(None))
            .limit(2)
        )
    )
    return rows[0] if len(rows) == 1 else None


@router.get("/team/{team}/workflow")
async def list_workflows(team: str, actor: ActorDep, db: DB) -> list[WorkflowOut]:
    """Return the Team's workflows with their stages, and which Areas use each.

    Args:
        team: The Team's slug.
        actor: The caller.
        db: Database session.

    Raises:
        HTTPException: 404 when the caller is not in the Team.
    """
    require_reader(actor)
    found, _ = await team_for(db, team, actor.user.id)
    workflows = list(
        await db.scalars(select(Workflow).where(Workflow.team_id == found.id).order_by(Workflow.id))
    )
    areas = list(await db.scalars(select(Area).where(Area.team_id == found.id).order_by(Area.id)))
    result = []
    for workflow in workflows:
        stages = await stages_of(db, workflow.id)
        result.append(
            WorkflowOut(
                type=workflow.type,
                areas=[a.slug for a in areas if a.workflow_id == workflow.id],
                stages=[
                    StageOut(name=s.name, kind=s.kind, category=CATEGORY[s.kind]) for s in stages
                ],
            )
        )
    return result


@router.get("/team/{team}/task")
async def list_tasks(
    team: str,
    actor: ActorDep,
    db: DB,
    area: Annotated[str | None, Query()] = None,
    category: Annotated[Category | None, Query()] = None,
    assignee: Annotated[str | None, Query()] = None,
    type_filter: Annotated[TaskType | None, Query(alias="type")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[TaskOut]:
    """List a Team's tasks, highest first within their order.

    Args:
        team: The Team's slug.
        actor: The caller.
        db: Database session.
        area: Only this Area, by slug.
        category: Only to do, in progress or finished.
        assignee: Only those assigned to this pseudonym; ``-`` for unassigned.
        type_filter: Only tasks or only promises.
        limit: At most this many.

    Raises:
        HTTPException: 404 when the caller is not in the Team or there is no such Area.
    """
    require_reader(actor)
    found, _ = await team_for(db, team, actor.user.id)
    query = select(Task).join(Stage, Stage.id == Task.stage_id).where(Task.team_id == found.id)
    if area is not None:
        row = await find_area(db, found.id, area)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such Area")
        query = query.where(Task.area_id == row.id)
    if category is not None:
        query = query.where(
            Stage.kind.in_([kind for kind, cat in CATEGORY.items() if cat == category])
        )
    if assignee == "-":
        query = query.where(Task.assignee_id.is_(None))
    elif assignee is not None:
        user = await assignee_by_name(db, found.id, assignee)
        query = query.where(Task.assignee_id == user.id)
    if type_filter is not None:
        query = query.where(Task.type == type_filter)
    tasks = list(await db.scalars(query.order_by(Task.rank, Task.number).limit(limit)))
    return await task_outs(db, tasks)


async def bind_files(
    db: AsyncSession, actor: Actor, team_id: int, task: Task, numbers: list[int]
) -> None:
    """Bind uploaded files to a task, keeping the ones it has (decision 0042).

    Args:
        db: Database session.
        actor: Who binds them.
        team_id: The Team.
        task: The task.
        numbers: Numbers of files of the Team, uploaded and not bound yet.

    Raises:
        HTTPException: 422 when there is no such file in the Team; 409 when a file is shared
            already; 403 when a file was uploaded by someone else.
    """
    unique = list(dict.fromkeys(numbers))
    if not unique:
        return
    rows = list(
        await db.scalars(
            select(File).where(File.team_id == team_id, File.number.in_(unique)).with_for_update()
        )
    )
    by_number = {f.number: f for f in rows}
    bound = []
    for number in unique:
        file = by_number.get(number)
        if file is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"There is no file {number} in the Team"
            )
        if file.topic_id is not None or file.task_id is not None or file.message_id is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"file {number} is shared already: bind only a file uploaded for this",
            )
        if file.uploaded_by != actor.user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Only the uploader binds file {number}")
        file.task_id = task.id
        bound.append(file)
    record(
        db,
        task,
        "attached",
        actor,
        {"files": [{"number": f.number, "name": f.name} for f in bound]},
    )


@router.post("/team/{team}/task", status_code=status.HTTP_201_CREATED)
async def create_task(
    request: Request, team: str, body: TaskIn, actor: ActorDep, db: DB
) -> TaskDetail:
    """Put a task in the backlog: planning, so the tracker must be on (decision 0032).

    Its source is the task within which it is created: the one given, or the one whose Topic
    the calling Assistant holds (decision 0031).

    Args:
        request: The incoming request.
        team: The Team's slug.
        body: The task.
        actor: The caller.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such Team, Area, parent, source, task to work for
            or file; 403 when the caller may not write there, or a file was uploaded by
            someone else; 409 ``no_tracker`` without the tracker, or a file shared already;
            422 for an unknown assignee or a parent that cannot hold it.
    """
    require_reader(actor)
    found, _ = await team_for(db, team, actor.user.id)
    await require_writer(db, actor, found.id)
    locked = await db.scalar(select(Team).where(Team.id == found.id).with_for_update())
    assert locked is not None
    need_tracker(locked)
    area = await find_area(db, found.id, body.area)
    if area is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No Area {body.area!r} in the Team")
    parent = None
    if body.parent is not None:
        parent, _ = await task_for(db, team, body.parent, actor)
        await check_parent(db, parent, body.type)
    source = None
    if body.source is not None:
        source, _ = await task_for(db, team, body.source, actor)
    else:
        source = await held_task(db, actor)
    assignee = await assignee_by_name(db, found.id, body.assignee) if body.assignee else None
    workflow = await workflow_for(db, found.id, body.type, area)
    stage = first_of(await stages_of(db, workflow.id), Category.ToDo)
    task = await new_task(
        db,
        actor,
        locked,
        area,
        body.title,
        body.type,
        stage,
        assignee.id if assignee else None,
        body.description,
        parent.id if parent else None,
        source.id if source else None,
    )
    task.period_start, task.period_end = body.period_start, body.period_end
    # Only a source the creator named makes the task found in a plan (decision 0037).
    task.source_given = body.source is not None
    if parent is not None:
        await join_by_parent(db, actor, task)
    if body.delivery.strip() or body.works_for is not None:
        await change_delivery(db, team, actor, task, body.delivery, body.works_for, link=True)
        await check_delivery(db, task)
    for key in body.links:
        await add_link(db, actor, task, key)
    await bind_files(db, actor, locked.id, task, body.files)
    recipients = await task_event(db, actor, task, "created")
    await db.commit()
    request.app.state.bus.wake(recipients)
    return await detail(request, db, actor, task)


async def check_parent(db: AsyncSession, parent: Task, type_: TaskType) -> None:
    """Refuse a parent that cannot hold a child of this type (decision 0031).

    A promise holds either promises or tasks, never both; a task holds only subtasks, one level
    deep; a subtask holds nothing.

    Args:
        db: Database session.
        parent: The would-be parent.
        type_: The child's type.

    Raises:
        HTTPException: 422 with the rule broken.
    """
    if parent.type == TaskType.Task:
        if type_ != TaskType.Task or (
            parent.parent_id is not None
            and (
                await db.scalar(select(Task.type).where(Task.id == parent.parent_id))
                == TaskType.Task
            )
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "A task holds only subtasks, and a subtask holds nothing",
            )
        return
    kinds = set(await db.scalars(select(Task.type).where(Task.parent_id == parent.id).distinct()))
    if kinds and type_ not in kinds:
        held = "promises" if TaskType.Promise in kinds else "tasks"
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{ref(parent.number)} holds {held}; a promise holds either promises or tasks, never "
            "both. Move its tasks into sub-promises first.",
        )


@router.get("/team/{team}/task/{number}")
async def read_task(
    request: Request,
    team: str,
    number: int,
    actor: ActorDep,
    db: DB,
    limit: Annotated[int, Query(ge=1, le=FEED_LIMIT)] = 50,
    from_unread: Annotated[bool, Query()] = False,
) -> TaskDetail:
    """Return a task with its description, timeline and Topic.

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        actor: The caller.
        db: Database session.
        limit: How many of its Topic's Messages.
        from_unread: Start at the first unread Message when more than ``limit`` are unread.

    Raises:
        HTTPException: 404 when there is no such task in the caller's Teams.
    """
    task, _ = await task_for(db, team, number, actor)
    return await detail(request, db, actor, task, limit, from_unread)


@router.patch("/team/{team}/task/{number}")
async def edit_task(
    request: Request, team: str, number: int, body: TaskPatch, actor: ActorDep, db: DB
) -> TaskOut:
    """Edit a task's title, description, Area, period or parent; the timeline keeps each change.

    ``files`` binds files uploaded to the Team to the task (decision 0042).

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: What changes.
        actor: The caller.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task, Area, parent, task to work for or file;
            403 when the caller may not write there, or a file was uploaded by someone else;
            409 ``no_tracker`` for a move or a link without the tracker, or a file shared
            already; 422 for a parent that cannot hold it (decision 0034) or a delivery the
            rules refuse (decision 0036).
    """
    task, found = await task_for(db, team, number, actor, write=True)
    topic = await topic_of(db, task, lock=True)
    moved: dict[str, int | None] = {}
    if "parent" in body.model_fields_set:
        # Moving is planning (decision 0032).
        need_tracker(found)
        moved = await move_task(db, team, actor, task, body.parent)
    linking = "works_for" in body.model_fields_set
    if linking:
        # Linking to a delivery is planning too (decision 0036).
        need_tracker(found)
    if body.delivery is not None or linking:
        await change_delivery(db, team, actor, task, body.delivery, body.works_for, link=linking)
    if moved or body.delivery is not None or linking:
        await check_delivery(db, task)
    if body.title is not None and body.title.strip() != task.title:
        record(db, task, "retitled", actor, {"from": task.title, "to": body.title.strip()})
        task.title = body.title.strip()
        if topic is not None:
            topic.title = task.title
    if body.description is not None and body.description != task.description:
        record(db, task, "described", actor, {"text": body.description})
        task.description = body.description
    for field in ("period_start", "period_end"):
        value = getattr(body, field)
        if field in body.model_fields_set and value != getattr(task, field):
            record(db, task, "period", actor, {field: value.isoformat() if value else None})
            setattr(task, field, value)
    if body.area is not None:
        area = await find_area(db, found.id, body.area)
        if area is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No Area {body.area!r} in the Team")
        if area.id != task.area_id:
            former = await db.get(Area, task.area_id)
            record(
                db, task, "area", actor, {"from": former.name if former else "", "to": area.name}
            )
            task.area_id = area.id
            if topic is not None:
                topic.area_id = area.id
    if body.files:
        await bind_files(db, actor, found.id, task, body.files)
    more = {"parent_from": moved["from"], "parent_to": moved["to"]} if moved else {}
    recipients = await task_event(db, actor, task, "edited", **more)
    await db.commit()
    request.app.state.bus.wake(recipients)
    (out,) = await task_outs(db, [task])
    return out


async def change_delivery(
    db: AsyncSession,
    team: str,
    actor: Actor,
    task: Task,
    delivery: str | None,
    works_for: int | None,
    link: bool,
) -> None:
    """Set a task's delivery and the delivery it works for, each change in its timeline (0036).

    The rules are checked afterwards on the whole task, by ``check_delivery``. The task to work for
    is locked, so a delivery is not cleared while a task is being linked to it.

    Args:
        db: Database session.
        team: The Team's slug.
        actor: The caller.
        task: The task, locked for the edit.
        delivery: The delivery's new text; ``None`` leaves it, empty clears it.
        works_for: The number of the task whose delivery it works for; ``None`` unlinks.
        link: Whether ``works_for`` was given at all.

    Raises:
        HTTPException: 404 when there is no such task to work for in the Team.
    """
    text = delivery.strip() if delivery is not None else None
    if text is not None and text != task.delivery:
        record(db, task, "delivery", actor, {"text": text})
        task.delivery = text
    if not link:
        return
    target = None
    if works_for is not None:
        target, _ = await task_for(db, team, works_for, actor, write=True)
    if (target.id if target else None) == task.works_for_id:
        return
    former = await db.get(Task, task.works_for_id) if task.works_for_id is not None else None
    record(
        db,
        task,
        "works_for",
        actor,
        {"from": former.number if former else None, "to": target.number if target else None},
    )
    task.works_for_id = target.id if target else None


async def check_delivery(db: AsyncSession, task: Task) -> None:
    """Refuse a task whose delivery and link break decision 0036's rules.

    A promise states no delivery and works for none; a subtask works for its task's delivery by
    being its subtask; a task states its own delivery or works for another's, not both; the task
    worked for states a delivery; a delivery is not cleared while tasks work for it.

    Args:
        db: Database session.
        task: The task in its new state.

    Raises:
        HTTPException: 422 with the rule broken.
    """
    states, linked = bool(task.delivery), task.works_for_id is not None
    if not (states or linked):
        others = list(
            await db.scalars(
                select(Task.number).where(Task.works_for_id == task.id).order_by(Task.number)
            )
        )
        if others:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"{', '.join(ref(n) for n in others)} work for the delivery of {ref(task.number)}; "
                "unlink them first",
            )
        return
    if task.type == TaskType.Promise:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "A promise states no delivery and works for none: deliveries belong to tasks",
        )
    parent_type = (
        await db.scalar(select(Task.type).where(Task.id == task.parent_id))
        if task.parent_id is not None
        else None
    )
    if parent_type == TaskType.Task:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{ref(task.number)} is a subtask: it works for its task's delivery by being its "
            "subtask, and states or links to none",
        )
    if states and linked:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{ref(task.number)} either states a delivery of its own or works for another's, not "
            "both",
        )
    if linked:
        target = await db.get(Task, task.works_for_id)
        assert target is not None
        if target.id == task.id or not target.delivery:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"{ref(target.number)} states no delivery to work for",
            )


async def move_task(
    db: AsyncSession, team: str, actor: Actor, task: Task, number: int | None
) -> dict[str, int | None]:
    """Move a task under another parent, or out of its parent (decision 0034).

    The checks of creation apply (``check_parent``), and those only a move needs: no cycle, a
    task with subtasks does not become a subtask. The parent is looked up in the task's Team, so
    another Team's is not found. The task keeps its Area; finished tasks and parents move too.
    The task's timeline gets ``parent``, the former parent ``child_out``, the new one
    ``child_in``; nobody is notified.

    The checks read a tree no other move changes meanwhile. The task is locked by the caller,
    and the former and the new parent are locked here, in the order of their ids, before the
    checks: two moves into one promise take turns, so it cannot end up holding both promises and
    tasks. A crossing move (the parent being moved under the task) holds the parent's row, which
    this move locks, and sets a ``parent_id`` that holds the task's key, which the caller
    locked; either lock alone makes one move wait for the other or the database refuse one of
    the two: no cycle. A task created under the parent at the same moment is
    not held back: creation locks the Team, not the parent.

    Args:
        db: Database session.
        team: The Team's slug.
        actor: The caller.
        task: The task, locked for the edit.
        number: The new parent's number; ``None`` takes the task out of its parent.

    Returns:
        ``from`` and ``to``: the former and the new parent's numbers; empty when nothing moved.

    Raises:
        HTTPException: 404 when there is no such parent in the Team; 422 for a parent that
            cannot hold the task.
    """
    parent = None
    if number is not None:
        parent, _ = await task_for(db, team, number, actor)
    if (parent.id if parent else None) == task.parent_id:
        return {}
    touched = sorted({x for x in (task.parent_id, parent.id if parent else None) if x is not None})
    held = {
        t.id: t
        for t in await db.scalars(
            select(Task)
            .where(Task.id.in_(touched))
            .order_by(Task.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    }
    former = held.get(task.parent_id or 0)
    if parent is not None:
        ancestor: Task | None = parent
        while ancestor is not None:
            if ancestor.id == task.id:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"{ref(parent.number)} is {ref(task.number)} or lies under it; a task does "
                    "not go under itself",
                )
            ancestor = (
                await db.get(Task, ancestor.parent_id) if ancestor.parent_id is not None else None
            )
        if (
            parent.type == TaskType.Task
            and task.type == TaskType.Task
            and await db.scalar(select(Task.id).where(Task.parent_id == task.id).limit(1))
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"{ref(task.number)} has subtasks, so it cannot become a subtask; a subtask "
                "holds nothing",
            )
        await check_parent(db, parent, task.type)
    old = former.number if former else None
    new = parent.number if parent else None
    record(db, task, "parent", actor, {"from": old, "to": new})
    if former is not None:
        record(db, former, "child_out", actor, {"task": task.number, "to": new})
    if parent is not None:
        record(db, parent, "child_in", actor, {"task": task.number, "from": old})
    task.parent_id = parent.id if parent else None
    if parent is not None:
        # Work moved under planned work joins the plan (decision 0037).
        await join_by_parent(db, actor, task)
    return {"from": old, "to": new}


@router.post("/team/{team}/task/{number}/take")
async def take_task(
    request: Request, team: str, number: int, body: TakeIn, actor: ActorDep, db: DB
) -> TaskDetail:
    """Take a task into work: assigned, moved to work, its Topic opened and held (0032).

    A task in the backlog moves to the first stage of work. A task with no assignee is assigned
    to the caller's human; one assigned to another human only with ``reassign``.

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: The first Message and whether to reassign.
        actor: The Assistant.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 without an Assistant, or when it may
            not write there; 409 ``finished`` for a finished task, ``assigned`` for one assigned
            to another human without ``reassign``.
    """
    if actor.assistant is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an Assistant takes a task")
    task, found = await task_for(db, team, number, actor, write=True)
    label = f"{found.slug}/{ref(task.number)}"
    current = await db.get(Stage, task.stage_id)
    assert current is not None
    if CATEGORY[current.kind] == Category.Finished:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"code": "finished", "message": f"{label} is finished; a fix is a new task"},
        )
    recipients: set[int] = set()
    if task.assignee_id not in (None, actor.user.id) and not body.reassign:
        owner = await db.get(User, task.assignee_id)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "code": "assigned",
                "message": f"{label} is assigned to {owner.pseudonym if owner else 'someone'}; "
                "take it only if your user takes it over, with reassign=true.",
            },
        )
    if task.assignee_id != actor.user.id:
        former = await pseudonyms(db, {task.assignee_id})
        record(db, task, "assigned", actor, {"from": task.assignee_id, "to": actor.user.id})
        previous = former.get(task.assignee_id or 0)
        task.assignee_id = actor.user.id
        recipients |= await task_event(db, actor, task, "assigned", previous=previous)
    if CATEGORY[current.kind] == Category.ToDo:
        stage = start_of(await stages_of(db, current.workflow_id))
        if stage.id != current.id:
            recipients |= await move_to(db, actor, task, stage, stage.name, {})
    topic = await topic_of(db, task, lock=True)
    if topic is None:
        area = await db.get(Area, task.area_id)
        assert area is not None
        topic = Topic(
            team_id=found.id,
            number=None,
            task_id=task.id,
            area_id=task.area_id,
            title=task.title,
            issue=await first_link(db, task.id),
            status=TopicStatus.Open,
            outcome="",
            created_by=actor.user.id,
            holder_assistant_id=actor.assistant.id,
            last_number=0,
            turns_since_human=0,
        )
        db.add(topic)
        await db.flush()
        holder = (await assistants_by_id(db, {actor.assistant.id}))[actor.assistant.id]
        recipients |= await add_event(
            db,
            found.id,
            "topic",
            topic_head(topic, found, area, task.number)
            | {
                "author": actor.user.pseudonym,
                "author_assistant": holder.key,
                "holder": holder.key,
                "to": None,
                "to_assistant": None,
                "to_assistant_name": None,
                "meant_for": None,
            },
        )
        _, more = await post(
            db,
            actor,
            topic,
            body.body or f"Took {ref(task.number)}: {task.title}",
            MessageKind.Message,
            None,
            [],
            with_human=body.with_human,
            counts_as_turn=False,
        )
        recipients |= more
    else:
        recipients |= await hold(db, actor, topic)
    await db.commit()
    request.app.state.bus.wake(recipients)
    return await detail(request, db, actor, task)


@router.post("/team/{team}/task/{number}/stage")
async def change_stage(
    request: Request, team: str, number: int, body: StageIn, actor: ActorDep, db: DB
) -> TaskOut:
    """Move a task to another stage of work, maybe passing some at once (decision 0032).

    Moves are free within work, back ones included; a finished task is final, and finishing
    one goes through ``close``.

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: The stage, the stages skipped with reasons, and a comment.
        actor: The assignee's Assistant.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 for a human or when the caller may
            not write there; 409 ``not_assignee`` for another Assistant, ``finished`` for a
            finished task; 422 for an unknown stage, a finished one, or a skipped stage that is
            not in the workflow.
    """
    task, found = await task_for(db, team, number, actor, write=True)
    label = f"{found.slug}/{ref(task.number)}"
    need_assignees_assistant(actor, task, label, None)
    current = await db.get(Stage, task.stage_id)
    assert current is not None
    if CATEGORY[current.kind] == Category.Finished:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"code": "finished", "message": f"{label} is finished; a fix is a new task"},
        )
    stage = await stage_by_name(db, task, body.stage, label)
    if CATEGORY[stage.kind] == Category.Finished:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Finish {label} with close, which takes the outcome",
        )
    skipped = []
    for name, reason in body.skip.items():
        passed = await stage_by_name(db, task, name, label)
        record(
            db,
            task,
            "skipped",
            actor,
            {"stage": passed.name, "kind": passed.kind.value, "reason": reason.strip()},
        )
        skipped.append(f"{passed.name}: {reason.strip()}" if reason.strip() else passed.name)
    line = stage.name
    if skipped:
        line += f" (skipped {'; '.join(skipped)})"
    if body.comment.strip():
        line += f" — {body.comment.strip()}"
    recipients = await move_to(
        db, actor, task, stage, line, {"comment": body.comment.strip()} if body.comment else {}
    )
    await db.commit()
    request.app.state.bus.wake(recipients)
    (out,) = await task_outs(db, [task])
    return out


async def _wait(
    request: Request, db: AsyncSession, actor: Actor, team: str, number: int, what: str | None
) -> TaskOut:
    """Mark or end an external wait over a task's stage (decision 0033).

    Args:
        request: The incoming request.
        db: Database session.
        actor: The assignee's Assistant.
        team: The Team's slug.
        number: The task's number.
        what: Whom or what it waits for; ``None`` when the wait is over.

    Raises:
        HTTPException: 404 when there is no such task; 403 for a human or when the caller may
            not write there; 409 ``not_assignee`` for another Assistant, ``finished`` for a
            finished task.
    """
    task, found = await task_for(db, team, number, actor, write=True)
    label = f"{found.slug}/{ref(task.number)}"
    need_assignees_assistant(actor, task, label, None)
    if task.finished_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, {"code": "finished", "message": f"{label} is finished"}
        )
    recipients: set[int] = set()
    if what is not None:
        task.waiting = what.strip()
        record(db, task, "waiting", actor, {"what": task.waiting})
        line = f"Waiting: {task.waiting}"
        recipients |= await task_event(db, actor, task, "waiting", what=task.waiting)
    elif task.waiting is not None:
        record(db, task, "resumed", actor, {"what": task.waiting})
        line = f"Resumed after waiting: {task.waiting}"
        task.waiting = None
        recipients |= await task_event(db, actor, task, "resumed")
    else:
        line = ""
    topic = await topic_of(db, task, lock=True)
    if topic is not None and line:
        _, more = await post(db, actor, topic, line, MessageKind.Progress, None, [])
        recipients |= more
    await db.commit()
    request.app.state.bus.wake(recipients)
    (out,) = await task_outs(db, [task])
    return out


@router.post("/team/{team}/task/{number}/wait")
async def wait_task(
    request: Request, team: str, number: int, body: WaitIn, actor: ActorDep, db: DB
) -> TaskOut:
    """Mark that a task waits for something outside the Team; its stage stays (decision 0033).

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: Whom or what it waits for.
        actor: The assignee's Assistant.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 for a human or when the caller may
            not write there; 409 ``not_assignee`` for another Assistant, ``finished`` for a
            finished task.
    """
    return await _wait(request, db, actor, team, number, body.what)


@router.post("/team/{team}/task/{number}/resume")
async def resume_task(request: Request, team: str, number: int, actor: ActorDep, db: DB) -> TaskOut:
    """Mark that a task's external wait is over.

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        actor: The assignee's Assistant.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 for a human or when the caller may
            not write there; 409 ``not_assignee`` for another Assistant, ``finished`` for a
            finished task.
    """
    return await _wait(request, db, actor, team, number, None)


@router.post("/team/{team}/task/{number}/close")
async def close(
    request: Request, team: str, number: int, body: CloseIn, actor: ActorDep, db: DB
) -> TaskOut:
    """Finish a task as done or cancelled, with an outcome; its Topic closes (decision 0032).

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: The outcome, and whether it is cancelled.
        actor: The assignee's Assistant.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 for a human or when the caller may
            not write there; 409 ``not_assignee`` for another Assistant, ``finished`` when it is
            finished already; 422 without an outcome.
    """
    task, found = await task_for(db, team, number, actor, write=True)
    recipients = await close_task(
        db,
        actor,
        task,
        body.outcome,
        body.cancelled,
        f"{found.slug}/{ref(task.number)}",
        missed=body.missed,
    )
    await db.commit()
    request.app.state.bus.wake(recipients)
    (out,) = await task_outs(db, [task])
    return out


@router.post("/team/{team}/task/{number}/outcome")
async def revise(
    request: Request, team: str, number: int, body: CloseIn, actor: ActorDep, db: DB
) -> TaskOut:
    """Set a closed promise's outcome again; its history keeps the previous one (decision 0043).

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The promise's number.
        body: The new outcome, and whether it is withdrawn or not delivered.
        actor: The promise's assignee's Assistant, or the assignee in the web.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such promise; 403 for a human but the assignee or
            when the caller may not write there; 409 ``not_promise`` for a task,
            ``not_finished`` for a promise that is not closed, ``not_assignee`` for another
            Assistant; 422 without an outcome.
    """
    task, found = await task_for(db, team, number, actor, write=True)
    recipients = await revise_outcome(
        db,
        actor,
        task,
        body.outcome,
        body.cancelled,
        body.missed,
        f"{found.slug}/{ref(task.number)}",
    )
    await db.commit()
    request.app.state.bus.wake(recipients)
    (out,) = await task_outs(db, [task])
    return out


@router.post("/team/{team}/task/{number}/link")
async def link_task(
    request: Request, team: str, number: int, body: LinkIn, actor: ActorDep, db: DB
) -> TaskOut:
    """Link a task to an external issue; no sync (decision 0031).

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: The issue's key and address.
        actor: The caller.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 when the caller may not write there.
    """
    task, _ = await task_for(db, team, number, actor, write=True)
    await add_link(db, actor, task, body.key, body.url)
    topic = await topic_of(db, task, lock=True)
    await db.flush()
    if topic is not None and not topic.issue:
        topic.issue = await first_link(db, task.id)
    await db.commit()
    (out,) = await task_outs(db, [task])
    return out


@router.post("/team/{team}/task/{number}/assign")
async def assign_task(
    request: Request, team: str, number: int, body: AssignIn, actor: ActorDep, db: DB
) -> TaskOut:
    """Assign a task to a human of the Team, or unassign it: planning (decisions 0031, 0032).

    A human assigns in the web or through their own Assistant. A task in work may be handed over
    too, e.g. when its assignee is ill, only with ``hand_over``: the web asks first, an Assistant
    asks its human after the refusal. The event names the former assignee, whose sessions are told
    to stop, and the new one's to take it.

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: The assignee's pseudonym, or ``None``.
        actor: The caller.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 when the caller may not write there;
            409 ``no_tracker`` without the tracker, ``finished`` for a finished task,
            ``hand_over`` for a task in work of another human without ``hand_over``; 422 for an
            unknown pseudonym.
    """
    task, found = await task_for(db, team, number, actor, write=True)
    need_tracker(found)
    label = f"{found.slug}/{ref(task.number)}"
    if task.finished_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, {"code": "finished", "message": f"{label} is finished"}
        )
    user = await assignee_by_name(db, found.id, body.assignee) if body.assignee else None
    new_id = user.id if user else None
    recipients: set[int] = set()
    if new_id != task.assignee_id:
        former = await pseudonyms(db, {task.assignee_id})
        stage = await db.get(Stage, task.stage_id)
        assert stage is not None
        # Another human's work: their sessions are told to stop, so their consent is asked first.
        # A human handing over their own task has said so; nothing to confirm (0032, 2026-11-11).
        held = task.assignee_id not in (None, actor.user.id)
        in_work = CATEGORY[stage.kind] == Category.InProgress and held
        if in_work and not body.hand_over:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                {
                    "code": "hand_over",
                    "message": (
                        f"{label} is in work by {former.get(task.assignee_id or 0)}, stage "
                        f"{stage.name}: handing it over tells their sessions to stop. Ask your "
                        "human; only if they confirm, assign again with hand_over=true."
                    ),
                },
            )
        record(db, task, "assigned", actor, {"from": task.assignee_id, "to": new_id})
        previous = former.get(task.assignee_id or 0)
        task.assignee_id = new_id
        # A task in work handed over: the new assignee's sessions take it, the former's stop.
        recipients = await task_event(db, actor, task, "assigned", previous=previous)
    await db.commit()
    request.app.state.bus.wake(recipients)
    (out,) = await task_outs(db, [task])
    return out


@router.post("/team/{team}/task/{number}/order")
async def order_task(
    request: Request, team: str, number: int, body: OrderIn, actor: ActorDep, db: DB
) -> TaskOut:
    """Place a task right above or below another: planning by a human (decision 0032).

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The task's number.
        body: The task it goes above or below.
        actor: A human of the Team in the web.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such task; 403 for a plugin; 409 ``no_tracker``
            without the tracker; 422 without exactly one of ``before`` and ``after``.
    """
    if not actor.is_human:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Ordering tasks is done in the web")
    if (body.before is None) == (body.after is None):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Give exactly one of before and after"
        )
    task, found = await task_for(db, team, number, actor, write=True)
    need_tracker(found)
    other, _ = await task_for(db, team, body.before or body.after or 0, actor)
    if body.before is not None:
        neighbour = await db.scalar(
            select(func.max(Task.rank)).where(
                Task.team_id == found.id, Task.id != task.id, Task.rank < other.rank
            )
        )
        task.rank = (other.rank + neighbour) / 2 if neighbour is not None else other.rank - 1.0
    else:
        neighbour = await db.scalar(
            select(func.min(Task.rank)).where(
                Task.team_id == found.id, Task.id != task.id, Task.rank > other.rank
            )
        )
        task.rank = (other.rank + neighbour) / 2 if neighbour is not None else other.rank + 1.0
    await db.commit()
    (out,) = await task_outs(db, [task])
    return out


@router.post("/moves")
async def post_moves(body: MovesIn, actor: ActorDep, db: DB) -> MovesOut:
    """Keep the intervals of whose move it was in the calling session (decision 0033).

    The plugin's hooks mark the human's prompts and the Assistant's stops; the session's watch
    turns them into intervals and posts them here. They are kept as the raw fact, by session:
    which task the time belongs to is decided when the measurement reads it. An interval longer
    than 12 hours, ending before it starts, or posted twice is dropped.

    Args:
        body: The intervals.
        actor: The session's Assistant.
        db: Database session.

    Raises:
        HTTPException: 403 without an Assistant.
    """
    if actor.assistant is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an Assistant's session has moves")
    rows = [
        {
            "assistant_id": actor.assistant.id,
            "user_id": actor.user.id,
            "move": interval.move,
            "started_at": interval.start,
            "ended_at": interval.end,
        }
        for interval in body.intervals
        if timedelta(0) < interval.end - interval.start <= MOVE_MAX
    ]
    recorded = 0
    if rows:
        result = await db.execute(
            insert(Move).values(rows).on_conflict_do_nothing().returning(Move.id)
        )
        recorded = len(result.all())
    await db.commit()
    return MovesOut(recorded=recorded)
