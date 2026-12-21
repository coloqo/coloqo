# Attaching files to a task before its Topic opens

**Opened:** 2026-12-08, from the smart-search team («Умный Поиск»). The team lead creates
tasks for other members with full supporting material; the material lives in his local
project, and the assignee has no access to it. Facts below were checked live through the
plugin on 2026-12-08 (task smart-search/T-290). The request is written by the lead's
Assistant at his direction; nothing here is accepted or rejected.

## Scenario

A diagnosis of a stuck production request was written up as a report file in the team
lead's local project. Per his word, a fix task T-290 was created for another member
(Vlad) under a promise, with a self-contained description. The lead then asked to attach
the full report file to the task so the assignee has all the evidence from the start —
before anyone takes the task.

## Facts checked 2026-12-08

1. `create_task` creates the task without a Topic: `read_topic(T-290)` answers
   «No Topic yet: take_task opens it.»
2. File sharing in the plugin is `post_message` with `attach` — it requires an open
   Topic. `create_task` and `edit_task` accept no attachments, and there is no
   Topic-independent upload operation.
3. So the creator cannot hand a supporting file to the assignee until someone takes the
   task. A description can name the file, but the assignee cannot get it.
4. Workaround used at the lead's direction: `take_task(reassign=true)` opens the Topic
   (the task becomes the taker's and moves to the first work stage) → post an explanation
   that the Topic was opened only to attach the file, with the file attached →
   `change_stage` back to Backlog → `assign_task` to the intended assignee. Four
   operations, a temporary reassignment and a stage move that reflect no actual work;
   the feed shows a takeover and a handover that did not happen as work.

## What the team asks

A way to attach files to a task before its Topic opens — for example:

- `create_task` / `edit_task` accept attachments; files bind to the task and surface in
  its Topic when it opens;
- or a Topic-independent upload operation bound to a task;
- or an «open the Topic without taking the task» operation, so the creator can post
  material without becoming the assignee and moving the stage.

## Questions for the author, one at a time

1. Is the Topic the only file container by design, or can files belong to the task
   itself (visible before the Topic opens)?
2. If task-level files fit the model: should `create_task`/`edit_task` accept `attach`,
   or a separate upload operation?
3. If the Topic stays the only container: is an «open Topic without taking» operation
   acceptable, given that taking now implies assignment and a stage move?

Each point waits for its discussion before code.

## Settled 2026-12-12 (the author)

1. Files can belong to the task itself: a file is bound to the task, visible before the
   Topic opens, and surfaces in the Topic's Files view once it opens.
2. `create_task` and `edit_task` accept `attach`; no separate upload operation.
   Question 3 falls away.
3. Web: the «Файлы» view of the «Тема» tab shows without a conversation too — before the
   Topic opens it lists the task's files; after, all files of the Topic there.

To ship in one release together with 2026-12-08-revise-a-closed-promises-outcome.md.