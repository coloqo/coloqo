"""Non-secret files shared in Topics, numbered per Team (decisions 0008, 0025)."""

import hashlib
import os
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from coloqo_server.api.teams import team_for
from coloqo_server.api.topics import FileOut, Kind, check_topic, file_outs, path_kind, topic_for
from coloqo_server.images import SIGNATURE_BYTES, image_type
from coloqo_server.models import File, Team, Topic
from coloqo_server.security import DB, Actor, ActorDep, require_reader, require_writer

router = APIRouter(tags=["files"])

CHUNK = 1024 * 1024

FILE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "X-Content-Type-Options": "nosniff",
}
"""Sent with every file: whatever a file holds, a browser never runs it (decision 0018)."""


def _path(files_dir: Path, file: File, team_id: int) -> Path:
    """Return where a file's content is kept.

    Args:
        files_dir: The instance's file directory.
        file: The file.
        team_id: Its Team.
    """
    return files_dir / str(team_id) / str(file.id)


async def store_upload(
    request: Request,
    db: AsyncSession,
    actor: Actor,
    team_id: int,
    x_file_name: str,
    content_type: str,
    topic_id: int | None = None,
    task_id: int | None = None,
) -> File:
    """Keep an uploaded file of a Team; the request body is the content.

    The file takes the next number of its Team under a lock on the Team's row (decision 0025).
    Files are not secret: everyone in the Team can read them (decision 0005 covers secrets).
    An upload with neither ``topic_id`` nor ``task_id`` is not bound yet: ``create_task`` and
    ``edit_task`` bind it to the task, and its uploader may delete it while it stays unbound;
    the retention drops what nobody bound (decision 0042).

    Args:
        request: The incoming request with the content as its body.
        db: Database session.
        actor: The caller, already allowed to write in the Team.
        team_id: The Team.
        x_file_name: File name, percent-encoded.
        content_type: Media type of the content.
        topic_id: The Topic it is shared in, if it is a Topic's file.
        task_id: The task it belongs to, if it is a task's file.

    Raises:
        HTTPException: 422 for an empty name; 413 when the file or the Team's storage is over
            the limit.
        OSError: The file cannot be written.
    """
    settings = request.app.state.settings
    name = os.path.basename(unquote(x_file_name).replace("\\", "/")).strip()[:255]
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file needs a name")
    used = await _team_usage(db, team_id)
    limit = min(settings.max_file_bytes, settings.team_storage_bytes - used)
    if limit <= 0:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The Team's file storage is full")
    temp_dir = Path(settings.files_dir) / "incoming"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp = temp_dir / f"{os.getpid()}-{id(request)}"
    digest = hashlib.sha256()
    size = 0
    head = b""
    try:
        with temp.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        f"The file is larger than {limit // (1024 * 1024)} MB allowed",
                    )
                if len(head) < SIGNATURE_BYTES:
                    head += chunk[: SIGNATURE_BYTES - len(head)]
                digest.update(chunk)
                out.write(chunk)
        team = await db.scalar(select(Team).where(Team.id == team_id).with_for_update())
        assert team is not None
        team.last_file += 1
        file = File(
            team_id=team.id,
            number=team.last_file,
            topic_id=topic_id,
            task_id=task_id,
            name=name,
            size=size,
            sha256=digest.hexdigest(),
            content_type=content_type.split(";")[0].strip()[:100] or "application/octet-stream",
            image_type=image_type(head),
            uploaded_by=actor.user.id,
            uploaded_by_assistant_id=actor.assistant.id if actor.assistant else None,
        )
        db.add(file)
        await db.flush()
        target = _path(Path(settings.files_dir), file, team_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp.replace(target)
        await db.commit()
    finally:
        temp.unlink(missing_ok=True)
    return file


async def _upload(
    request: Request,
    db: AsyncSession,
    actor: Actor,
    team: str,
    number: int,
    kind: Kind,
    x_file_name: str,
    content_type: str,
) -> FileOut:
    """Upload a file into a Topic; the request body is the content.

    Args:
        request: The incoming request with the content as its body.
        db: Database session.
        actor: The caller.
        team: The Team's slug.
        number: The task's or the free Topic's number.
        kind: Which of the two.
        x_file_name: File name, percent-encoded.
        content_type: Media type of the content.

    Raises:
        HTTPException: 404 when there is no such Topic; 403 when the caller may not write
            there (decision 0020); 410 for a deleted Topic; 422 for an empty name; 413 when
            the file or the Team's storage is over the limit.
        OSError: The file cannot be written.
    """
    topic, _ = await topic_for(db, team, number, actor, kind, write=True)
    file = await store_upload(
        request, db, actor, topic.team_id, x_file_name, content_type, topic_id=topic.id
    )
    (out,) = await file_outs(db, [file], request.app.state.settings.preview_max_bytes)
    return out


@router.post("/team/{team}/file", status_code=status.HTTP_201_CREATED)
async def upload_team_file(
    request: Request,
    team: str,
    actor: ActorDep,
    db: DB,
    x_file_name: Annotated[str, Header()],
    content_type: Annotated[str, Header()] = "application/octet-stream",
) -> FileOut:
    """Upload a file of a Team, not bound yet; the request body is the content.

    ``create_task`` and ``edit_task`` bind it to the task by its number (decision 0042);
    while it is unbound, only its uploader deletes or downloads it.

    Args:
        request: The incoming request with the content as its body.
        team: The Team's slug.
        actor: The caller.
        db: Database session.
        x_file_name: File name, percent-encoded.
        content_type: Media type of the content.

    Raises:
        HTTPException: 404 when there is no such Team; 403 when the caller may not write
            there; 422 for an empty name; 413 when the file or the Team's storage is over
            the limit.
        OSError: The file cannot be written.
    """
    require_reader(actor)
    found, _ = await team_for(db, team, actor.user.id)
    await require_writer(db, actor, found.id)
    file = await store_upload(request, db, actor, found.id, x_file_name, content_type)
    (out,) = await file_outs(db, [file], request.app.state.settings.preview_max_bytes)
    return out


@router.post("/team/{team}/topic/{number}/file", status_code=status.HTTP_201_CREATED)
async def upload_file(
    request: Request,
    team: str,
    number: int,
    actor: ActorDep,
    db: DB,
    x_file_name: Annotated[str, Header()],
    content_type: Annotated[str, Header()] = "application/octet-stream",
) -> FileOut:
    """Upload a file into a free Topic; the request body is the content.

    Attach it to a Message by its number.

    Args:
        request: The incoming request with the content as its body.
        team: The Team's slug.
        number: The free Topic's number; a task's, to a plugin older than the tracker.
        actor: The caller.
        db: Database session.
        x_file_name: File name, percent-encoded.
        content_type: Media type of the content.

    Raises:
        HTTPException: 404 when there is no such Topic; 403 when the caller may not write
            there (decision 0020); 410 for a deleted Topic; 422 for an empty name; 413 when
            the file or the Team's storage is over the limit.
        OSError: The file cannot be written.
    """
    return await _upload(
        request, db, actor, team, number, path_kind(actor), x_file_name, content_type
    )


@router.post("/team/{team}/task/{number}/file", status_code=status.HTTP_201_CREATED)
async def upload_task_file(
    request: Request,
    team: str,
    number: int,
    actor: ActorDep,
    db: DB,
    x_file_name: Annotated[str, Header()],
    content_type: Annotated[str, Header()] = "application/octet-stream",
) -> FileOut:
    """Upload a file into a task's Topic; the request body is the content.

    Args:
        request: The incoming request with the content as its body.
        team: The Team's slug.
        number: The task's number.
        actor: The caller.
        db: Database session.
        x_file_name: File name, percent-encoded.
        content_type: Media type of the content.

    Raises:
        HTTPException: 404 when there is no such task or it has no Topic yet; 403 when the
            caller may not write there (decision 0020); 422 for an empty name; 413 when the
            file or the Team's storage is over the limit.
        OSError: The file cannot be written.
    """
    return await _upload(request, db, actor, team, number, "task", x_file_name, content_type)


async def _team_usage(db: AsyncSession, team_id: int) -> int:
    """Return the bytes of files a Team keeps.

    Args:
        db: Database session.
        team_id: The Team.
    """
    return int(
        await db.scalar(
            select(func.coalesce(func.sum(File.size), 0)).where(File.team_id == team_id)
        )
        or 0
    )


def serve(request: Request, file: File) -> FileResponse:
    """Serve a file's content: an image inline with its own type, anything else as an attachment.

    A raster image recognised at upload is served inline with its own type, so the web can
    show it (decision 0018); any other file is an attachment of an opaque type. Either way
    the browser never renders it as a page.

    Args:
        request: The incoming request, for the instance's file directory and ``download``.
        file: The file.

    Raises:
        HTTPException: 404 when the content is missing on disk.
    """
    path = _path(Path(request.app.state.settings.files_dir), file, file.team_id)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The file's content is missing")
    download = request.query_params.get("download", "").lower() in ("1", "true", "yes")
    inline = file.image_type is not None and not download
    return FileResponse(
        path,
        media_type=file.image_type if inline else "application/octet-stream",
        filename=file.name,
        headers={"X-Content-SHA256": file.sha256, **FILE_HEADERS},
        content_disposition_type="inline" if inline else "attachment",
    )


@router.delete("/team/{team}/file/{number}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    request: Request,
    team: str,
    number: int,
    actor: ActorDep,
    db: DB,
) -> Response:
    """Delete a file its uploader has not attached to a Message or bound to a task yet.

    The web removes a file from the compose form with this; an attached file stays with its
    Message, and a task's file stays with the task (decision 0042).

    Args:
        request: The incoming request, for the instance's file directory.
        team: The Team's slug.
        number: The file's number.
        actor: The caller, the file's uploader.
        db: Database session.

    Raises:
        HTTPException: 404 when there is no such file; 403 when the caller is not its
            uploader; 409 when the file is attached to a Message or belongs to a task.
    """
    found, _ = await team_for(db, team, actor.user.id)
    file = await db.scalar(select(File).where(File.team_id == found.id, File.number == number))
    if file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such file")
    if file.uploaded_by != actor.user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the uploader deletes a file")
    if file.topic_id is not None:
        # Attaching locks the Topic; take the same lock and re-read the file, so a concurrent
        # attach commits first and its file is not deleted out of its Message.
        await db.scalar(select(Topic).where(Topic.id == file.topic_id).with_for_update())
        await db.refresh(file)
        if file.message_id is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "The file is attached to a Message")
    else:
        # Binding a task's file locks its row; take the same lock, so a concurrent create or
        # edit commits first and its file is not deleted out of the task (decision 0042).
        file = await db.scalar(select(File).where(File.id == file.id).with_for_update())
        assert file is not None
        if file.task_id is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "The file belongs to a task")
    path = _path(Path(request.app.state.settings.files_dir), file, file.team_id)
    await db.delete(file)
    await db.commit()
    path.unlink(missing_ok=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/team/{team}/file/{number}")
async def download_file(
    request: Request,
    team: str,
    number: int,
    actor: ActorDep,
    db: DB,
    download: Annotated[bool, Query()] = False,
) -> FileResponse:
    """Download a file of one of the caller's Teams by its number in the Team.

    Only those who may read its Topic get it; a task's file is the Team's to read, and an
    upload not bound yet is its uploader's alone (decision 0042).

    Args:
        request: The incoming request.
        team: The Team's slug.
        number: The file's number.
        actor: The caller.
        db: Database session.
        download: Serve an image as an attachment too, to save it under its name.

    Raises:
        HTTPException: 404 when there is no such file for the caller; 403 for a plugin
            request without an Assistant, or for an unbound file of another uploader.
    """
    require_reader(actor)
    found, _ = await team_for(db, team, actor.user.id)
    file = await db.scalar(select(File).where(File.team_id == found.id, File.number == number))
    if file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such file")
    if file.topic_id is not None:
        await check_topic(db, await db.get(Topic, file.topic_id), actor, f"file {number}", False)
    elif file.task_id is None and file.uploaded_by != actor.user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The file is not shared yet")
    return serve(request, file)
