# 0038. The board shows the hierarchy: groups, highlighting, colors

**Date:** 2026-11-29 · **Question:** the board lists tasks and subtasks flat, so the hierarchy
is not readable; the author proposed groups, hover highlighting and colors, after a Jira-style
board he pointed to · **Refines:** decisions 0031, 0032

The working file is `docs/tasks/2026-11-17-board-tasks-and-subtasks.md`; it records the
reference board's behavior (inspected 2026-11-29) and the author's answers. The reference
groups subtasks under their parent, heads a group whose parent is elsewhere with a dashed
"ghost" of the parent, and on hover rings the group while the other cards dim; its card
headers are pastel by issue type.

## Decision

**Groups.** A subtask stands in the column of its own stage. Where its parent stands in the
same column, the subtask is placed directly under the parent's card, indented, with a vertical
line at the left of the group. Where the parent stands in another column — or is not on the
board at all (filtered out, or finished longer than the board keeps it) — the group is headed
by a ghost placeholder of the parent: a dashed card in the parent's muted color, marked "in
another column", showing the parent's ref and title; clicking it opens the parent. The server
adds the parent's title to the card payload for the ghost.

**Hover highlighting.** Hovering over any member of a group — the task or any of its subtasks —
rings the whole group across all columns in emerald and dims the other cards; the group's
indent line turns emerald too. The group is the whole branch from the top-level task; under
0031's one-level subtasks this is the task and its direct subtasks. Hovering over a person's
avatar rings all of that person's tasks across the columns the same way, and the unassigned
"?" rings the unassigned tasks; the avatar's highlight takes precedence over the card's group
highlight, and the click still filters the board. A refinement the author asked for — holding
Ctrl (Cmd on macOS) to highlight only the nearest group — is deferred until subtasks nest
deeper than 0031 allows: today the branch and the nearest group coincide.

**Colors of the hierarchy.** The color sits in a pastel header band carrying the task's ref;
a subtask's band is labeled "Subtask". The card's body stays white, so the waiting task's sky
tone does not conflict.

- **Green** — a top-level task with subtasks; a task turns green when its first subtask
  appears.
- **Blue** — a top-level task without subtasks, and every subtask.
- **Violet** — a Promise; **maroon** — a Goal (a promise holding promises).

Promises stay off the board (0032). Violet and maroon live in the promise line of a board
card — the nearest promise above it, in its color — and in the Promises page's Goal/Promise
badges, replacing amber/green. The emerald of the highlight ring is free now that the promise
line left emerald; one visual language of highlighting serves groups and people alike.

**Order within a column.** Dragging a parent moves its whole group within the column; a
subtask can be reordered only among its siblings in the group and cannot be dragged out of
it. The `⊂ T-n` badge leaves the board card — the group or the ghost shows the parent — and
stays in the other lists.

## Why

- The column stays the truth about the stage: the hierarchy is read from groups and ghosts,
  not by moving a card away from the column of its stage.
- The ghost keeps a group readable even when the parent is elsewhere, and opens it in one
  click; a subtask never loses its own stage.
- One ring color for every highlight keeps the language simple; the hierarchy colors name a
  task's place (a branch, a leaf, a promise, a goal), the ring names what the cursor is on.
- A task's color follows its place in the hierarchy rather than a fixed type, so a branch
  reads as a branch at a glance, the way the reference's epic/story/task colors do.

## Not decided here

- Deeper nesting of subtasks (a change of 0031) was not opened; the Ctrl/Cmd refinement waits
  for it.
- Promises and goals as cards on the board: they stay off it (0032).