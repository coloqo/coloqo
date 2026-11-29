# 0041. The reply form and the task's data tab

**Date:** 2026-11-29 · **Question:** the top-down review of the task page continued after
0039 and 0040: the reply form, the files, and the «Задача» tab; the author closed the review
with no further remarks about how the task looks · **Refines:** decisions 0039, 0040

## Decision

**The reply form is a messenger bar.** Minimal and always at the screen's bottom edge,
adjoining the conversation card as its continuation (no gap, no rounded corners at the join):
a clip to attach on the left, the input, a send arrow on the right — not Telegram's plane.
The input grows with the text up to a cap. Enter sends; Shift+Enter or Ctrl+Enter makes a new
line. Files drag-and-drop onto the bar uploads them. The @-mention menu opens above it. The
bar shows only in the «Переписка» view; «Хронология» and «Файлы» have no form. The scroll jump
buttons go to the page's edges: down to the document's end so the last message clears the
bar, up to the page's very top.

**Files live with messages.** The task page has no standalone Files block: a «Файлы» view in
the conversation toggle (Переписка · Хронология · Файлы) lists all files of the Topic, with
their uploader, time and the Message they sit in. Removing a file's chip from the form deletes
the upload from the server (`DELETE /api/team/{team}/file/{number}`: its uploader only, and
only while unattached; an attached file stays with its Message). A Message with attached
files may carry no text at all; a Message with neither text nor files is refused.

**The agent's technology shows in the Message header.** An Assistant's Message carries the
icon of its agent (Claude Code, Codex, Qwen Code, decision 0035) before the session name;
`MessageOut.agent` serves it. The attribute line shows the holder's and the opener's agent
icons likewise (`TopicOut.holder_agent`, `opened_by_agent`), the opener's taken from the
Topic's first Message.

**The data tab's properties block is «Свойства».** Full width like the other blocks (this
supersedes 0039's narrow panel), titled «Свойства» / Properties so it does not repeat the
tab's name; promises keep «Обещание». No stage row — the header already carries the stage.
The assignee stays a select: the place a human reassigns the task by hand. The links row is
«Внешние задачи» / External issues: an entry with an address is a link, a bare key stays
text; no per-team address template.

**Task references fill themselves in.** A reference to another task («Входит в», «Найдена
в», the delivery's works-for and working-for-it) renders its number first with a spinning
loader, then fetches the task after the page paints and appends its title — the number
stays. The hover hint carries the number, stage, assignee and the first 240 characters of
the description. In dev only, the fetch waits 1.5 s so the progressive load can be watched.

**The folded description shows twenty lines** (plus two fading) before «Show it all», so a
long description's structure and tables are visible without unfolding.

## Why

- The form is always at hand, like a messenger's: writing a reply never needs scrolling to
  find the form, and the form never covers the last Message.
- Files belong to the Messages that carry them; a separate list duplicated them and its
  «not attached» label misled. Deleting the chip deletes the upload, so no orphan files
  accumulate from abandoned drafts.
- Names say what a thing is: «Свойства» for attributes, «Внешние задачи» for tracker issues;
  a number alone says nothing, so references carry titles and a hint with the essence.
- Progressive filling keeps the first paint fast: the page renders with what it has, the
  rest arrives visibly.

## Not decided here

- The Files block on free Topics (still present) and mentions on the Team page's new-Topic
  form (still the old addressee select).
- A mentions argument in the plugin's `post_message`.
- What a click on a known @-mention in a sent Message does.
- Inline Markdown inside a grid cell in the editor preview; autosave of drafts.
- Badge tones and other cosmetics live in the code, not in records.
