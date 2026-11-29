import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'

import { api, boardPath, call, topicPath, type Card as CardData } from '../api/client'
import { useBoard, useTasks, useTeam, type BoardFilter } from '../api/queries'
import { PersonAvatar } from '../components/Avatar'
import { Gear } from '../components/Gear'
import { Hourglass } from '../components/Hourglass'
import { Page } from '../components/Layout'
import { TeamPageFrame } from '../components/TeamBar'
import { BoardSettings } from '../components/TrackerSettings'
import { Badge, ErrorNote, Loading, Notice, Select } from '../components/ui'
import { errorText } from '../lib/format'

/** The board's filters live in the address, so a link keeps them (decision 0032). */
function useBoardFilter(): [BoardFilter, (next: BoardFilter) => void] {
  const [params, setParams] = useSearchParams()
  const promise = Number(params.get('promise'))
  const filter: BoardFilter = {
    area: params.get('area') ?? undefined,
    assignee: params.get('assignee') ?? undefined,
    promise: promise > 0 ? promise : undefined,
  }
  const set = (next: BoardFilter) => {
    const updated = new URLSearchParams()
    if (next.area) updated.set('area', next.area)
    if (next.assignee) updated.set('assignee', next.assignee)
    if (next.promise) updated.set('promise', String(next.promise))
    setParams(updated, { replace: true })
  }
  return [filter, set]
}

/** What the cursor highlights: a task's whole group, or one person's tasks (decision 0038). */
type Hover = { kind: 'group'; root: number } | { kind: 'person'; who: string } | null

/** Whether a card is lit by the current hover. */
function lit(card: CardData, hover: Hover): boolean {
  if (!hover) return false
  if (hover.kind === 'person') return (card.assignee ?? '-') === hover.who
  return card.number === hover.root || card.parent === hover.root
}

/** Whose move it is, in a line (decision 0033). */
function Move({ card }: { card: CardData }) {
  const { t } = useTranslation()
  if (!card.move) return null
  const tone = card.move === 'external' ? 'text-sky-700 dark:text-sky-400' : card.move === 'assistant' ? 'text-stone-500 dark:text-stone-400' : 'text-amber-700 dark:text-amber-400'
  return <span className={`text-xs ${tone}`}>{t(`board.move.${card.move}`, { who: card.move_who ?? '' })}</span>
}

/** One block of a column: a lone card, or a task with its subtasks (decision 0038). */
type Block =
  | { kind: 'single'; card: CardData }
  | {
      kind: 'group'
      root: number
      /** The parent, when it stands in this column; otherwise a ghost heads the group. */
      parent: CardData | null
      parentTitle: string | null
      subs: CardData[]
    }

/** A card's group root for hover: its parent for a subtask, itself when it has subtasks. */
function groupRootOf(card: CardData, withSubs: Set<number>): number | null {
  if (card.subtask) return card.parent ?? null
  return withSubs.has(card.number) ? card.number : null
}

/** Lay a column's cards out in blocks: subtasks stick to their parent; a parent who stands
 *  elsewhere heads its group as a ghost. The cards keep their order of rank. */
function layoutColumn(cards: CardData[]): Block[] {
  const here = new Set(cards.map((card) => card.number))
  const subsByParent = new Map<number, CardData[]>()
  for (const card of cards) {
    if (card.subtask && card.parent) {
      const arr = subsByParent.get(card.parent)
      if (arr) arr.push(card)
      else subsByParent.set(card.parent, [card])
    }
  }
  const emitted = new Set<number>()
  const blocks: Block[] = []
  for (const card of cards) {
    if (card.subtask && card.parent) {
      if (here.has(card.parent)) continue
      if (!emitted.has(card.parent)) {
        emitted.add(card.parent)
        blocks.push({
          kind: 'group',
          root: card.parent,
          parent: null,
          parentTitle: card.parent_title ?? null,
          subs: subsByParent.get(card.parent)!,
        })
      }
      continue
    }
    const subs = subsByParent.get(card.number)
    if (subs && subs.length > 0) {
      blocks.push({ kind: 'group', root: card.number, parent: card, parentTitle: card.title, subs })
    } else {
      blocks.push({ kind: 'single', card })
    }
  }
  return blocks
}

/** The ghost of a parent who stands in another column or is not on the board: dashed, in the
 *  parent's muted color (a parent of subtasks is always green), opening the parent (0038). */
function ParentGhost({
  team,
  root,
  title,
  active,
  dimmed,
  accepts,
  onHover,
  onDrop,
}: {
  team: string
  root: number
  title: string | null
  active: boolean
  dimmed: boolean
  accepts: boolean
  onHover: (hover: Hover) => void
  onDrop: () => void
}) {
  const { t } = useTranslation()
  const [over, setOver] = useState(false)
  return (
    <Link
      to={topicPath(team, root, 'task')}
      onMouseEnter={() => onHover({ kind: 'group', root })}
      onMouseLeave={() => onHover(null)}
      onDragOver={(event) => {
        if (!accepts) return
        event.preventDefault()
        setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault()
        setOver(false)
        onDrop()
      }}
      className={`block rounded-md border border-dashed bg-emerald-50 px-3 py-1.5 text-emerald-700 transition dark:bg-emerald-950/40 dark:text-emerald-400 ${
        over ? 'border-amber-500' : 'border-emerald-300 dark:border-emerald-800'
      } ${active ? 'ring-2 ring-emerald-300 dark:ring-emerald-700' : dimmed ? 'opacity-40' : ''}`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-mono text-xs font-semibold">T-{root}</span>
        <span className="shrink-0 text-[10px] font-medium opacity-70">{t('board.ghost')}</span>
      </div>
      {title && <p className="mt-0.5 line-clamp-1 text-xs opacity-80">{title}</p>}
    </Link>
  )
}

function BoardCard({
  card,
  avatar,
  groupRoot,
  promiseGoal,
  hover,
  draggable,
  accepts,
  anchor,
  onHover,
  onDragStart,
  onDragEnd,
  onDrop,
  onAssignee,
}: {
  card: CardData
  avatar: string | null | undefined
  /** The root of the group this card lights on hover; null for a card outside groups. */
  groupRoot: number | null
  /** The nearest promise above is a goal: its line is maroon, not violet (decision 0038). */
  promiseGoal: boolean
  hover: Hover
  draggable: boolean
  /** A dragged card may be put above this one (decision 0038). */
  accepts: boolean
  /** The card whose rank the dragged one takes when dropped here: the block's place. */
  anchor: number
  onHover: (hover: Hover) => void
  onDragStart: () => void
  onDragEnd: () => void
  onDrop: (anchor: number) => void
  /** Show only this person's tasks; ``-`` for the unassigned. */
  onAssignee: (assignee: string) => void
}) {
  const { t } = useTranslation()
  const [over, setOver] = useState(false)
  const active = lit(card, hover)
  const dimmed = hover != null && !active
  const band = groupRoot != null && !card.subtask
    ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
    : 'bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300'
  return (
    <div
      draggable={draggable}
      onDragStart={(event) => {
        event.dataTransfer.effectAllowed = 'move'
        onDragStart()
      }}
      onDragEnd={onDragEnd}
      onDragOver={(event) => {
        // Not preventing the default leaves the browser's "no drop" cursor on another column.
        if (!draggable || !accepts) return
        event.preventDefault()
        setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault()
        setOver(false)
        onDrop(anchor)
      }}
      onMouseEnter={() => onHover(groupRoot != null ? { kind: 'group', root: groupRoot } : null)}
      onMouseLeave={() => onHover(null)}
      className={`relative flex flex-col overflow-hidden rounded-md border shadow-sm transition ${
        // A waiting task reads apart at once: a cooler tone and an hourglass in its band.
        card.waiting ? 'bg-sky-50 dark:bg-sky-950/40' : 'bg-white dark:bg-stone-900'
      } ${
        over
          ? 'border-amber-500'
          : active
            ? 'border-emerald-400 ring-2 ring-emerald-300 dark:border-emerald-600 dark:ring-emerald-700'
            : card.waiting
              ? 'border-sky-200 dark:border-sky-800/70'
              : 'border-stone-200 dark:border-stone-800'
      } ${dimmed ? 'opacity-40' : ''} ${draggable ? 'cursor-grab' : ''}`}
    >
      <div className={`flex items-center justify-between gap-2 px-3 py-1.5 ${band}`}>
        <span className="truncate font-mono text-xs font-semibold">{card.ref}</span>
        <span className="flex shrink-0 items-center gap-1.5">
          {card.waiting && (
            <span className="text-sky-600 dark:text-sky-400" title={t('board.move.external', { who: card.waiting })}>
              <Hourglass className="size-3.5" />
            </span>
          )}
          {card.subtask && <span className="text-[11px] font-medium">{t('board.subtask')}</span>}
        </span>
      </div>
      <div className="flex gap-2 p-3">
        <Link to={topicPath(card.team, card.number, 'task')} className="flex min-w-0 flex-1 flex-col gap-1.5" draggable={false}>
          <span className="min-w-0 text-sm font-medium break-words">{card.title}</span>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-stone-500 dark:text-stone-400">
            <Badge tone="stone">{card.stage}</Badge>
          </div>
          {card.promise && (
            <span
              className={`truncate text-xs ${promiseGoal ? 'text-rose-800 dark:text-rose-400' : 'text-violet-700 dark:text-violet-400'}`}
              title={card.promise.title}
            >
              ◇ {card.promise.title}
            </span>
          )}
          <Move card={card} />
        </Link>
        {/* Who works on it; a hover lights their tasks, a click shows only them. */}
        <button
          type="button"
          onClick={() => onAssignee(card.assignee ?? '-')}
          onMouseEnter={() => onHover({ kind: 'person', who: card.assignee ?? '-' })}
          onMouseLeave={() => onHover(groupRoot != null ? { kind: 'group', root: groupRoot } : null)}
          className="shrink-0 self-center rounded-full p-0.5 transition-transform hover:scale-110 focus-visible:outline-2 focus-visible:outline-stone-400"
          title={card.assignee ? t('board.onlyOf', { who: card.assignee }) : t('board.onlyUnassigned')}
          aria-label={card.assignee ? t('board.onlyOf', { who: card.assignee }) : t('board.onlyUnassigned')}
        >
          {card.assignee ? (
            <PersonAvatar name={card.assignee} size={36} src={avatar} />
          ) : (
            <span
              className="flex size-9 items-center justify-center rounded-full border-2 border-dashed border-stone-300 text-base font-semibold text-stone-400 dark:border-stone-600 dark:text-stone-500"
              aria-hidden="true"
            >
              ?
            </span>
          )}
        </button>
      </div>
    </div>
  )
}

export function BoardPage() {
  const { t } = useTranslation()
  const slug = useParams().team ?? ''
  const [filter, setFilter] = useBoardFilter()
  const [params] = useSearchParams()
  const stageParam = params.get('stage')
  const team = useTeam(slug)
  const board = useBoard(slug, filter)
  // A task's stage badge links here: land on the column holding that stage, once per arrival.
  // The highlight is a CSS animation (board-land), so no state is needed for it.
  const landedIndex =
    stageParam && board.data
      ? board.data.columns.findIndex((column) =>
          column.stages.some((stage) => stage.toLowerCase() === stageParam.toLowerCase()),
        )
      : -1
  const landedFor = useRef<string | null>(null)
  useEffect(() => {
    if (landedIndex < 0 || !stageParam || landedFor.current === stageParam) return
    landedFor.current = stageParam
    document.getElementById(`board-col-${landedIndex}`)?.scrollIntoView({ behavior: 'smooth', inline: 'start', block: 'nearest' })
  }, [stageParam, landedIndex])
  const promises = useTasks(slug, { type: 'promise' })
  const queryClient = useQueryClient()
  const [dragged, setDragged] = useState<CardData | null>(null)
  const [hover, setHover] = useState<Hover>(null)
  const order = useMutation({
    mutationFn: ({ number, before }: { number: number; before: number }) =>
      call(
        api.POST('/api/team/{team}/task/{number}/order', {
          params: { path: { team: slug, number } },
          body: { before },
        }),
      ),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: ['board', slug] }),
  })
  const canOrder = Boolean(team.data?.tracker)
  const avatars = new Map((team.data?.members ?? []).map((member) => [member.pseudonym ?? '', member.avatar]))
  // A promise is a goal when it holds promises (decision 0031); the list holds only promises,
  // so a parent found in it is a goal.
  const promiseList = promises.data ?? []
  const goals = new Set<number>()
  for (const promise of promiseList) {
    if (promise.parent && promiseList.some((other) => other.number === promise.parent)) {
      goals.add(promise.parent)
    }
  }
  const cards = board.data?.cards ?? []
  const withSubs = new Set(cards.filter((card) => card.subtask && card.parent).map((card) => card.parent!))

  if (team.isPending) return <Page><Loading /></Page>
  if (team.error || !team.data) {
    return (
      <Page title={t('board.title')}>
        <ErrorNote>{errorText(team.error, t)}</ErrorNote>
      </Page>
    )
  }
  return (
    <TeamPageFrame
      team={team.data}
      current="board"
      title={
        <span className="flex items-center gap-2">
          {t('board.title')}
          <Link
            to={`${boardPath(slug)}/settings`}
            className="inline-flex rounded-md p-1 text-stone-500 hover:bg-stone-200 hover:text-stone-800 dark:text-stone-400 dark:hover:bg-stone-800 dark:hover:text-stone-100"
            title={t('board.settings')}
            aria-label={t('board.settings')}
          >
            <Gear />
          </Link>
        </span>
      }
    >
      <div className="mb-4 flex flex-wrap gap-2">
        <div className="w-full sm:w-52">
          <Select value={filter.area ?? ''} onChange={(event) => setFilter({ ...filter, area: event.target.value || undefined })} aria-label={t('topic.area')}>
            <option value="">{t('team.allAreas')}</option>
            {team.data?.areas.map((area) => (
              <option key={area.slug} value={area.slug}>
                {area.name}
              </option>
            ))}
          </Select>
        </div>
        <div className="w-full sm:w-44">
          <Select value={filter.assignee ?? ''} onChange={(event) => setFilter({ ...filter, assignee: event.target.value || undefined })} aria-label={t('task.assignee')}>
            <option value="">{t('board.anyone')}</option>
            <option value="-">{t('task.unassigned')}</option>
            {team.data?.members
              .filter((member) => member.pseudonym)
              .map((member) => (
                <option key={member.pseudonym} value={member.pseudonym ?? ''}>
                  {member.pseudonym}
                </option>
              ))}
          </Select>
        </div>
        <div className="w-full sm:w-64">
          <Select
            value={filter.promise ? String(filter.promise) : ''}
            onChange={(event) => setFilter({ ...filter, promise: Number(event.target.value) || undefined })}
            aria-label={t('task.promise')}
          >
            <option value="">{t('board.anyPromise')}</option>
            {promises.data?.map((promise) => (
              <option key={promise.number} value={promise.number}>
                {promise.ref} {promise.title}
              </option>
            ))}
          </Select>
        </div>
      </div>
      {board.isPending && <Loading />}
      <ErrorNote>{board.error ? errorText(board.error, t) : order.error ? errorText(order.error, t) : null}</ErrorNote>
      {board.data && (
        // The columns use the screen's whole width, from its left edge, scrolling across; the
        // Team's line above stays where it is on every page.
        <div className="relative left-1/2 mb-3 w-screen -translate-x-1/2 overflow-x-auto border-y border-stone-200 bg-stone-100 py-4 dark:border-stone-800 dark:bg-stone-900/60">
          {/* Columns share the screen's width, from 12rem up to a readable 28rem each; what is
              left is shared at the sides, and only a screen too narrow for 12rem each scrolls. */}
          <div
            className="flex w-full justify-center gap-3 px-4 sm:px-6"
            style={{ minWidth: `calc(${board.data.columns.length} * 12rem + ${board.data.columns.length - 1} * 0.75rem + 3rem)` }}
          >
          {board.data.columns.map((column, index) => {
            const colCards = cards.filter((card) => card.column === index)
            /** A dragged card may be put above this one: a subtask only among its siblings,
             *  a task above another block, never within its own group (decision 0038). */
            const accepts = (target: CardData) => {
              if (!dragged || dragged.column !== target.column || dragged.number === target.number) return false
              if (dragged.subtask) return target.subtask === true && target.parent === dragged.parent
              return !(target.subtask && target.parent === dragged.number)
            }
            const drop = (anchor: number) => {
              // Order within a status only: a stage is moved by the assignee's Assistant.
              if (dragged) order.mutate({ number: dragged.number, before: anchor })
              setDragged(null)
            }
            const renderCard = (card: CardData, anchor: number) => (
              <BoardCard
                key={card.number}
                card={card}
                avatar={avatars.get(card.assignee ?? '')}
                groupRoot={groupRootOf(card, withSubs)}
                promiseGoal={card.promise != null && goals.has(card.promise.number)}
                hover={hover}
                draggable={canOrder}
                accepts={accepts(card)}
                anchor={anchor}
                onHover={setHover}
                onDragStart={() => setDragged(card)}
                onDragEnd={() => setDragged(null)}
                onDrop={drop}
                onAssignee={(assignee) => setFilter({ ...filter, assignee })}
              />
            )
            return (
              <section
                key={column.name}
                id={`board-col-${index}`}
                className={`relative flex max-w-md min-w-0 flex-1 basis-0 flex-col self-start scroll-mt-24 rounded-lg bg-stone-200/70 dark:bg-stone-800/70 ${
                  landedIndex === index ? 'board-land' : ''
                } ${
                  dragged && dragged.column !== index ? 'opacity-50 outline-2 outline-stone-400 outline-dashed dark:outline-stone-500' : ''
                }`}
              >
                {dragged && dragged.column !== index && (
                  <p className="px-3 pt-3 text-xs text-stone-700 dark:text-stone-200">{t('board.noStageMove')}</p>
                )}
                <h2 className="flex items-baseline justify-between gap-2 px-3 pt-3 pb-2 text-xs font-semibold tracking-wide text-stone-600 uppercase dark:text-stone-300">
                  <span className="truncate">{column.name}</span>
                  <span className="rounded-full bg-stone-300/80 px-2 py-0.5 text-stone-700 dark:bg-stone-700 dark:text-stone-200">{colCards.length}</span>
                </h2>
                {colCards.length === 0 ? (
                  <p className="px-3 pb-4 text-sm text-stone-500 dark:text-stone-400">
                    {column.rule === 'waiting' ? t('board.noneWaiting') : t('board.empty')}
                  </p>
                ) : (
                  <div className="flex flex-col gap-2 px-2 pb-2">
                    {layoutColumn(colCards).map((block) => {
                      if (block.kind === 'single') return renderCard(block.card, block.card.number)
                      const groupActive = hover?.kind === 'group' && hover.root === block.root
                      // A ghost group takes its place at its first subtask.
                      const anchor = block.parent ? block.parent.number : block.subs[0].number
                      return (
                        <div key={`g-${block.root}`} className="flex flex-col gap-2">
                          {block.parent ? (
                            renderCard(block.parent, anchor)
                          ) : (
                            <ParentGhost
                              team={slug}
                              root={block.root}
                              title={block.parentTitle}
                              active={groupActive}
                              dimmed={hover != null && !groupActive}
                              accepts={dragged != null && !dragged.subtask && dragged.column === index}
                              onHover={setHover}
                              onDrop={() => drop(anchor)}
                            />
                          )}
                          <div
                            className={`ml-3 flex flex-col gap-2 border-l-2 pl-2 ${
                              groupActive ? 'border-emerald-300 dark:border-emerald-700' : 'border-stone-200 dark:border-stone-700'
                            }`}
                          >
                            {/* A task drops at the block's place, a subtask among its siblings:
                                the group is atomic, its own rank does not name a place. */}
                            {block.subs.map((sub) => renderCard(sub, dragged?.subtask ? sub.number : anchor))}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}
              </section>
            )
          })}
          </div>
        </div>
      )}
      {canOrder && <p className="text-xs text-stone-500 dark:text-stone-400">{t('board.hint')}</p>}
    </TeamPageFrame>
  )
}

/** A board's own settings: its columns (decision 0032). */
export function BoardSettingsPage() {
  const { t } = useTranslation()
  const slug = useParams().team ?? ''
  const team = useTeam(slug)
  if (team.isPending) return <Page><Loading /></Page>
  if (team.error || !team.data) {
    return (
      <Page title={t('board.settings')}>
        <ErrorNote>{errorText(team.error, t)}</ErrorNote>
      </Page>
    )
  }
  const owner = team.data.role === 'owner'
  return (
    <TeamPageFrame team={team.data} current="board" sub title={t('board.settings')}>
      {!owner && (
        <div className="mb-5">
          <Notice>{t('team.settingsReadOnly')}</Notice>
        </div>
      )}
      <div className="max-w-2xl">
        <BoardSettings team={team.data} readOnly={!owner} />
      </div>
    </TeamPageFrame>
  )
}