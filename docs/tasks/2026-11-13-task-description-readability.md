# A task's description is hard to read

## What happened

2026-11-13, the prototype team. An Assistant wrote a task's description for a team discussion: a
problem statement, then a comparison of two related tasks as a Markdown table (3 columns, 8 rows,
cells of one or two sentences with inline code), then a numbered proposal. The lead opened the task
in the web and found the description hard to read: the table was not readable, the column was too
narrow for it. The lead will add the details (what exactly was seen, on which screen).

The workaround that day: the same content was made into a separate HTML page and attached to the
Topic as a file. That should not be needed for a table of this size.

## Facts checked (2026-11-13, origin/main 921602c)

- The page is narrow by design. `Layout.tsx`: `main` is `max-w-6xl` (72rem) unless `wide`. The Topic
  page (`Topic.tsx`) puts the description in the left column of
  `lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]`, so the description gets about two thirds of 72rem
  minus gaps and card padding, roughly 44rem; below `lg` it gets the full width.
- Tables: `index.css` gives `.md table` `display: block; overflow-x: auto; font-size: small`. A table
  wider than the column scrolls sideways inside the card; nothing shows that it scrolls, and the
  cells take their width from their content.
- The description is folded (`Folded` in `Task.tsx`): four lines, then two fading out, and an
  "unfold" button. A description that starts with a paragraph and has its table further down shows
  none of the table until unfolded.
- A click on the description opens the Markdown editor (`MarkdownEditor`, CodeMirror with a live
  preview) instead of unfolding it. To be checked: whether the editor's preview renders tables at
  all, or shows the pipes.
- Messages are capped at `max-w-[min(100%,46rem)]`, so the same table posted as a Message is no wider.

## Investigation started (2026-11-17)

The author selected this task for discussion. Source inspection found two additional details:

- `Folded`'s unfold button is inside the description's click-to-edit wrapper. Its click handler
  does not stop propagation, so clicking unfold also opens the editor. Reading and editing are
  therefore coupled even when the reader explicitly uses the unfold button.
- `MarkdownEditor.tsx` enables GFM parsing but its live-preview decorations do not render tables
  or hide their separators. Tables remain Markdown text in the editor rather than a rendered grid.

These findings are from source inspection, not a browser reproduction. The author's account of
the original screen and interaction is still needed before settling the design.

## Reproduced and settled, part one (2026-11-29)

The original task could not be found, so a synthetic one was made in the local dev instance
(team `acme`, T-8): a description with every main Markdown element and three tables — compact,
wide (10 columns) and tall (25 rows). The author looked at it in the web and confirmed:

- folded, the description shows too little to see the problems;
- "Show it all" switches the view from react-markdown to the CodeMirror editor, and in the
  editor the task list and the tables do not render — they stay Markdown text;
- the full description should be readable as rendered Markdown (react-markdown).

The author's decision (2026-11-29): "Show it all" unfolds the description in the read view and
does not start editing; editing is entered with a separate "Edit" button. Implemented in
`Task.tsx` the same day: the click-to-edit wrapper is gone, the Edit button sits in the
description card's header, and Save and Cancel return to the read view. Questions 1 and 4 are
settled by this; the editor's own preview (tables, task lists) is a separate open point.

## The editor's preview, settled (2026-11-29)

With the read view fixed, the author confirmed react-markdown shows the description well and the
remaining problem is the editor: the task list and the tables do not render there. The author
chose the approach the same day: a table reads as a rendered grid while the cursor is off its
lines, and as raw Markdown with pipes once the cursor enters any of them — the pattern the
editor already uses for fenced code blocks; clicking the grid places the cursor inside the
table. A task list's `[ ]` / `[x]` reads as a checkbox, and clicking it toggles the mark in the
text. Implemented in `MarkdownEditor.tsx` (widgets `TableGrid`, `TaskCheckbox`) the same day.
Cell text in the grid is plain: inline Markdown inside a cell shows its marks.

## Directions to discuss

Not settled; the lead will give the details. Directions to discuss:

- room for the description: let it use the page's width (the right column moves below it, or the
  page uses `wide` for a task with a long description);
- tables that fit: wrap cell text and give the first column a fixed share instead of
  `display: block` with sideways scrolling, or show that the table scrolls;
- a way to read a long description in full: unfold on click instead of opening the editor, or a
  separate "read" view;
- tables in the editor's preview, if it does not render them.

## Tabs (2026-11-29)

Walking the page further, the author proposed two tabs: "Тема" at `/task/<n>` (the conversation,
the files, the compose box) and "Задача" at `/task/<n>/data` (the task panel, the delivery, the
description, and — the author's choice — the task's full timeline). Tabs are a task's only,
including a task without a Topic; free Topics keep their layout. This settles the task panel's
fate: it moves to the "Задача" tab. The same day the area badge took the stage's tone (the
author: a distinct color reads «слишком аляписто»), and the panel's links learned to truncate
like the header's issue link.

## Recorded as decision 0039 (2026-11-29)

The author's answers of 2026-11-29 — the read/edit split, the editor's grid and checkboxes, the
two tabs with the task's blocks on "Задача", the named-badge header with hints and the
stage-to-board click, «Направление» as the Russian word for Area, and the truncating issue link —
are written down in `docs/decisions/0039-the-task-page-reads-first.md`.

## Questions, one at a time

1. ~~What exactly did the lead see: the folded description, the scrolling table, or the editor after a
   click?~~ Settled 2026-11-29 by the author's reproduction on the synthetic task: the editor after
   "Show it all", with tables and task lists unrendered.
2. ~~Should the task's description get the full page width, and where does the right column go then?~~
   Settled 2026-11-29 (0039): full-width content within two tabs; the task panel keeps its narrow
   shape on the "Задача" tab, together with the delivery, the description and the full timeline.
3. ~~Tables: wrap cells to fit the column, or keep scrolling and show that it scrolls?~~ Closed
   2026-11-29 by acceptance: at full page width a wide table scrolls sideways as it does now;
   the author reviewed the 16-column fixture and closed the review with no remarks. No wrap
   and no scroll indicator were added.
4. ~~Should a click on the description unfold it rather than open the editor?~~ Settled 2026-11-29:
   "Show it all" unfolds in the read view; editing starts from a separate Edit button.

## Review closed (2026-11-29)

The author walked the whole page top to bottom — header, tabs, conversation, form, files,
properties, delivery, description — and closed with «У меня не осталось замечаний к тому, как
сейчас выглядит задача». The form and the data tab are recorded in
`docs/decisions/0041-the-reply-form-and-the-data-tab.md`; 0039's truncation rule was amended
(the attribute line no longer carries the issue). Left open elsewhere: the Files block on free
Topics, mentions on the Team page's new-Topic form and in the plugin, a click on a known
@-mention, inline Markdown in grid cells, autosave (0040/0041 "Not decided here").
