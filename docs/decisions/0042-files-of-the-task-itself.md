# 0042. Files of the task itself

**Date:** 2026-12-12 · **Question:** a team lead creates a task with supporting material
from his local project and cannot hand the file to the assignee before someone takes the
task — files lived only in Topics, and the workaround (take, post, move back, reassign)
faked work in the feed · **Refines:** decisions 0008, 0041

## Decision

**A file can belong to the task itself.** It is bound to the task at creation or later,
is readable while the task has no Topic, and surfaces in its Topic once that opens. The
Topic stays the container of message files; the task's own files stand beside them.

**The plugin attaches through the task operations.** `create_task` and `edit_task`
accept `attach` (local paths, as `post_message` does); there is no separate upload
operation and no «open the Topic without taking» operation.

**The web shows task files in the «Файлы» view.** The view toggle of the «Тема» tab
renders without a conversation too: before the Topic opens, «Файлы» lists the task's own
files; after it opens, the files of the task and of the Topic together.

## Why

- The material belongs to the task from its first moment: the assignee gets all the
  evidence without a takeover that reflects no work.
- One way to attach — the operation that already touches the task — keeps the plugin
  surface small.
- One place for files on the page, the same view the task page already has, so no
  separate block returns (decision 0041).

## Not decided here

- Files of free Topics before any Message (free Topics open with their first Message, so
  the case does not arise the same way).
- Detaching a file from a task; a task file stays with the task.
