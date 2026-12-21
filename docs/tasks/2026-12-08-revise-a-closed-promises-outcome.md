# Revising the outcome of a closed promise after its tasks have moved

**Opened:** 2026-12-08, from the smart-search team's December planning (team «Умный Поиск»,
plan 2 «Декабрь 2026»). Follows the 2026-12-04 request «Moving a promise and its tasks
between plans»: the team's replacement rule — close the old promise together with its
finished tasks, move the unfinished ones under a new promise — leaves the closed promise's
outcome frozen while its composition keeps changing. Facts below were checked live through
the plugin on 2026-12-08; the web attempt is the team lead's own report. The request is
written by the lead's Assistant at his direction; nothing here is accepted or rejected.

## Scenario

November promise В (T-88 «Поиск охватывает Jira, SharePoint, сетевые диски и GitLab»,
period 2026-11-02..27) was closed missed on 2026-12-04 with November's fact (3/7 done at
period end). The same day a December promise И (T-259) was created, and В's unfinished
tasks — T-60, T-66, T-104 — were reparented under it; the finished T-53, T-58, T-105 stayed
under В. The promise now reads «3/3 done» yet its state is «Not delivered»: the outcome
fixed at closing no longer matches the composition. The team lead asked to correct it to
delivered on 2026-12-08.

## Facts checked 2026-12-08

1. `close_task(T-88, delivered, new outcome)` refuses: «smart-search/T-88 is finished
   already: <the November outcome>». A finished task is final; the plugin has no operation
   to revise a closed promise's outcome or to reopen it.
2. Web: the team lead tried to change the outcome himself on 2026-12-08 and reports he
   could not. Editing a closed promise's description in the web does work (he edited closed
   promises А/Д on 2026-12-06), so closed promises are partially editable in the web, but
   the outcome/state appears frozen there too.
3. Reparenting tasks away from a closed promise is allowed (`edit_task parent`, done
   2026-12-04): the composition changes freely after closing while the outcome does not
   follow. Any promise closed missed before handing its leftovers to a successor ends up in
   this state — with the replacement rule this is a recurring case, not a one-off.

## What the team asks

- A settled way to revise a closed promise's outcome when its composition has changed: a
  plugin operation (human-directed), a web affordance, or both — keeping the previous
  outcome in history.
- Or, if the outcome is immutable history by design: a rendering that says so (e.g. the
  outcome shown as a dated snapshot with a note that tasks moved since), so «3/3 done ·
  Not delivered» does not read as a contradiction.

## Questions for the author, one at a time

1. Is a closed promise's outcome immutable by design, or should it follow the composition?
2. If revisable: plugin op, web action, or both — and who may do it (a human only, the
   promise's owner)?
3. If immutable: should the web render the outcome as a dated snapshot with a moved-tasks
   note?
4. Does this belong with the 2026-12-04 request (the closed promise shell's fate in the
   current draft), or is it a separate decision?

Each point waits for its discussion before code.

## Settled 2026-12-12 (the author)

1. A closed promise's outcome is revisable; the previous outcome stays in the task's
   history. Question 3 falls away.
2. The operation lives both in the plugin (an Assistant at its human's word) and in the
   web (the human); who may do it follows the rules of closing a task.
3. Promises only: a closed ordinary task stays final as now.
4. Separate from the 2026-12-04 request; that one is not part of this release.

To ship in one release together with 2026-12-08-attach-files-to-a-task-before-its-topic-opens.md.