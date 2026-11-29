# 0039. The task page reads first: description, header, tabs

**Date:** 2026-11-29 · **Question:** the lead found a task's description hard to read in the web
(2026-11-13); the author reproduced it on a synthetic task and settled the read/edit split, the
editor's preview, and the task page's header and layout, walking the page top to bottom; later
the same day the author proposed tabs — "Тема" and "Задача" — and the task's blocks moved there ·
**Refines:** decisions 0031, 0032

The working file is `docs/tasks/2026-11-13-task-description-readability.md`; it records the
findings, the reproduction on the local dev fixture (team `acme`, T-8: every main Markdown
element, a compact table, a 16-column table, a 25-row table) and the author's answers.

## Decision

**Reading and editing are separate acts.** The description reads as rendered Markdown
(react-markdown). "Show it all" unfolds it in the read view and does not start editing. Editing
is entered with an explicit Edit button in the description card's header; Save and Cancel return
to the read view. Each saved text is kept in its history (0033, unchanged). A click on the
description body no longer opens the editor.

**The editor's preview renders tables and task lists.** While the cursor is off a table's lines,
the table reads as a rendered grid; once the cursor enters any of its lines, the grid gives way
to the raw Markdown with pipes, and clicking the grid places the cursor inside the table — the
pattern the editor already used for fenced code blocks. A task list's `[ ]` / `[x]` reads as a
checkbox, and clicking it toggles the mark in the text. The grid's cell text is plain.

**A task's page has two tabs.** "Тема" (Topic) at `/team/<team>/task/<n>` and "Задача" (Task) at
`/team/<team>/task/<n>/data`; the tab bar stands under the shared header. The "Тема" tab holds
the conversation (with its messages/timeline switch), the files and the compose box. The
"Задача" tab holds the task panel (keeping its narrow shape), the delivery, the description and
the task's full timeline as a block of its own. Tabs are a task's only: a task without a Topic
shows them too (its "Тема" tab says there is no Topic yet), a free Topic has none and keeps its
two-column layout. Within a tab the content takes the page's full width.

**One header line, named attributes.** The sticky bar (ref · area · title) is gone: it duplicated
the header line and the title. The header line carries the ref, then named badges —
"Area: <name>", "Topic: <open/closed>", "Stage: <name>" — each label in plain text, each value a
badge. The area badge links to the Area's page; the stage badge links to the board filtered by
the task's Area, landing on the column that holds the stage and highlighting it briefly. The
status badge keeps its meaning: open until the question is settled, closed with the outcome.
Non-obvious elements of the header (ref, area, status, stage, assignee, waiting, holder, turns)
carry hover hints explaining them, in both languages.

**«Направление» is the Russian interface word for Area.** The header label reads "Направление:"
in Russian and "Area:" in English; the hover hint follows the same word. The product vocabulary
of the docs stays Area.

**A long external issue link truncates.** In the task panel's links, a long address shows on
one line with an ellipsis; the full address is in the hover hint, and the click follows the
link. The attribute line under the title no longer carries the issue at all (0041): the
link lives only in the panel, so the line is not duplicated.

## Why

- Reading is the primary act on a task page: the lead's complaint was that a description with a
  table could not be read, and unfolding dropped the reader into an editor that rendered neither
  tables nor task lists. The read view now shows everything, and editing cannot start by accident.
- The grid-outside-cursor pattern keeps the editor's live-preview promise — the text reads as
  rendered — while the pipes stay available exactly where they are edited.
- Full-width content gives a long description and its tables the room the page has; the task
  panel's few attributes do not need a column of their own.
- The tabs separate the two things a task page carries: the conversation people read and write,
  and the task's own data. The description is opened deliberately, on its tab, instead of
  standing between the reader and the conversation; the task panel's fate is settled by the
  move — it lives on the "Задача" tab with the delivery and the description.
- Named badges and hover hints let a newcomer understand the header without asking: each value
  says what it is, and the hint says what it means. The stage badge connects the task to its
  place on the board in one click.

## Not decided here

- The topic's `issue` is a one-time snapshot of the task's first link; a later change of the link
  leaves the header stale. Found 2026-11-29, not settled.
- Inline Markdown inside a grid cell's text in the editor preview.
- Autosave or drafts of an unsaved description.
- Badge tones are styling and live in the code; this record does not fix them.
