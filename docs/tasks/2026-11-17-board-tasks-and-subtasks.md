# Show tasks and subtasks on the board

Proposed by the author on 2026-11-17.

## Proposal

Show both tasks and their subtasks on the board. Place subtasks immediately next to their parent task in the list, indented to the right, so the hierarchy is visible, as is common in other task trackers.

## Reference to inspect

The author pointed to the Jira section of `smart-search-team-harmonia` on 2026-11-17. According to the author, it already handles subtasks in a different column from their parent and highlights a task together with its subtasks on hover. Inspect that behavior as a reference for this discussion; it has not yet been inspected for this proposal.

## Questions to discuss, one at a time

1. How should the board display a subtask whose stage belongs to a different column from its parent's? Review the reference's solution before proposing the behavior here.
2. Should hovering over a task highlight it and its subtasks, including those in other columns? Should hovering over a subtask highlight the same group?
3. Should hovering over a user's avatar on any task highlight all tasks assigned to that user on the board?
4. Would different colors for tasks and subtasks make the hierarchy easier to read? If adopted, how should these colors interact with hover highlighting and existing board colors?

These are discussion points, not accepted design decisions.

## Answers

### 1. A subtask in a different column (author, 2026-11-29)

As in harmonia: a subtask stands in the column of its own stage. When its parent is in the
same column, it is placed under the parent's card, indented; when the parent is in another
column, the group is headed by a dashed "ghost" placeholder of the parent, marked "in another
column", tinted in the parent's color; clicking it opens the parent.

### 2. Hover highlighting of a group (author, 2026-11-29)

As in harmonia: hovering over any member of a group — the task or any of its subtasks —
highlights the whole group across all columns with a ring; the other cards dim. The ring's
color is settled with question 4: emerald is taken by the promise line.

The group is the whole branch from the top-level task (author, 2026-11-29). Decision 0031
limits subtasks to one level — a subtask holds nothing, enforced by `check_parent` in
`server/src/coloqo_server/api/tasks.py` — so today the branch and the nearest group coincide.
The author's refinement of 2026-11-29, holding Ctrl (Cmd on macOS) to highlight only the
nearest group, is deferred until subtasks nest deeper; it was asked for under the mistaken
assumption that deeper nesting already exists.

### 3. Hover over a person's avatar (author, 2026-11-29)

Yes, the same treatment: hovering over an avatar rings all of that person's tasks across all
columns and dims the rest; hovering over the unassigned "?" rings the unassigned tasks. The
click still filters the board. The avatar's highlight takes precedence over the card's group
highlight.

### 4. Colors of the hierarchy (author, 2026-11-29)

The author's scheme, in Coloqo's vocabulary: maroon — a Goal (a promise holding promises);
violet — a Promise; green — a top-level task with subtasks; blue — a top-level task without
subtasks and every subtask at any depth. A task's color follows its place in the hierarchy,
so a task turns green when its first subtask appears.

Where maroon and violet live (author, 2026-11-29): promises stay off the board (0032). The
promise line on a board card takes the color of the nearest promise above it — violet for a
promise, maroon for a goal; the Promises page's Goal/Promise badges take the same colors in
place of amber/green. The board cards themselves are only green or blue.

The color sits in a pastel header band on the card, as in harmonia (author, 2026-11-29): the
band carries the task's ref, and a subtask's band is labeled "Subtask"; the card's body stays
white, so the waiting task's sky tone does not conflict.

The highlight ring is emerald for every mode (author, 2026-11-29): the group and the person's
tasks alike, as in harmonia; the indent line of a subtask group turns emerald too. Emerald is
free now that the promise line is violet/maroon. One visual language of highlighting.

The remaining forks, settled with the author on 2026-11-29:

- Drag-and-drop: dragging a parent moves its whole group within the column; a subtask can be
  reordered only among its siblings in the group and cannot be dragged out of it.
- The `⊂ T-n` badge leaves the board card (the group or the ghost shows the parent); it stays
  in the other lists.
- The ghost of a parent who is not on the board (filtered out, or finished long ago) shows the
  parent's ref and title — the server adds the title to the card payload; clicking opens the
  parent.
