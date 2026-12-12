# 0043. The promise's outcome is revisable

**Date:** 2026-12-12 · **Question:** a promise closed missed before handing its unfinished
tasks to a successor ends up reading «3/3 done · Not delivered» — its composition changes
freely after closing while the outcome does not follow · **Refines:** decisions 0036, 0037

## Decision

**A closed promise's outcome can be revised.** When the composition of a finished promise
no longer matches its outcome, the outcome — its state and its text — is set again; the
previous outcome stays in the task's history as a dated entry.

**Both the plugin and the web do it.** An Assistant revises at its human's word through
the plugin; the human revises on the task's page. Who may revise follows the rules of
closing a task.

**Promises only.** A closed ordinary task stays final, as now; the contradiction the
revision resolves comes from promises holding movable tasks.

## Why

- With the teams' replacement rule — close the old promise, move the unfinished tasks
  under a new one — the frozen outcome is a recurring contradiction, not a one-off.
- History keeps every outcome, so a revision corrects the reading without rewriting what
  was said when.

## Not decided here

- The fate of the closed promise's shell in the current draft (the 2026-12-04 request
  about moving promises between plans).
- Revising the outcome of a closed ordinary task.
