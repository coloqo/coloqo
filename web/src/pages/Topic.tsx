import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'

import {
  ApiError,
  api,
  areaPath,
  call,
  boardPath,
  downloadUrl,
  fileUrl,
  markRead,
  postMessage,
  readTopic,
  topicPath,
  type TaskDetail,
  type TimelineEntry,
  type TopicKind,
  uploadFile,
  type FileInfo,
  type Me,
  type Message,
  type TopicDetail,
} from '../api/client'
import { useTask, useTeam } from '../api/queries'
import { isKnown, matches, mentioned, MENTION_SPLIT, tokenAt } from '../lib/mentions'
import { AgentIcon } from '../components/AgentIcon'
import { AssistantIcon, AuthorAvatar, PersonAvatar } from '../components/Avatar'
import { Bell } from '../components/Bell'
import { Page } from '../components/Layout'
import { Markdown } from '../components/Markdown'
import { Time } from '../components/Time'
import { Delivery, Description, TaskPanel, TimelineLine } from '../components/Task'
import { StatusBadge } from '../components/Topics'
import { Badge, Button, Card, CardHeader, ErrorNote, Field, Loading, Notice, Textarea } from '../components/ui'
import { MessageImages } from '../components/Images'
import { absoluteTime, errorText, fileSize } from '../lib/format'
import { ownLine } from '../lib/timeline'

/** Whether the page is in front of the person, so that reading can be recorded. */
function usePageVisible() {
  const [visible, setVisible] = useState(() => document.visibilityState === 'visible')
  useEffect(() => {
    const update = () => setVisible(document.visibilityState === 'visible')
    document.addEventListener('visibilitychange', update)
    return () => document.removeEventListener('visibilitychange', update)
  }, [])
  return visible
}

/** A draft kept per Topic for this browser tab, so that a reload does not lose it. */
function useDraft(team: string, kind: TopicKind, number: number) {
  // A task and a free Topic may share a number: the draft is kept per kind (decision 0031).
  const key = `coloqo.draft.${team}.${kind}.${number}`
  const [draft, setDraftState] = useState(() => {
    try {
      return sessionStorage.getItem(key) ?? ''
    } catch {
      return ''
    }
  })
  const setDraft = (value: string) => {
    setDraftState(value)
    try {
      if (value) sessionStorage.setItem(key, value)
      else sessionStorage.removeItem(key)
    } catch {
      // Storage may be unavailable; the draft then lives only in memory.
    }
  }
  return [draft, setDraft] as const
}

function FileLink({ file, team }: { file: FileInfo; team: string }) {
  const { i18n } = useTranslation()
  return (
    <a
      href={downloadUrl(team, file)}
      download={file.name}
      className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-stone-200 px-2 py-1 text-sm hover:bg-stone-50 dark:border-stone-700 dark:hover:bg-stone-800"
    >
      <span className="truncate font-medium text-amber-700 dark:text-amber-400">{file.name}</span>
      <span className="shrink-0 text-xs text-stone-500 dark:text-stone-400">{fileSize(file.size, i18n.resolvedLanguage ?? 'ru')}</span>
    </a>
  )
}

/** Whether the screen is phone-sized; the feed's faces shrink there. */
function useNarrow() {
  const query = '(max-width: 639px)'
  const [narrow, setNarrow] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const list = window.matchMedia(query)
    const change = () => setNarrow(list.matches)
    list.addEventListener('change', change)
    return () => list.removeEventListener('change', change)
  }, [])
  return narrow
}

const GROUP_GAP_MS = 10 * 60 * 1000

/** A Message continues the previous one's group: same author, close in time, same addressee and holding. */
function continues(message: Message, previous: Message | undefined): boolean {
  return (
    previous !== undefined &&
    message.kind === 'message' &&
    previous.kind === 'message' &&
    previous.author === message.author &&
    previous.assistant_key === message.assistant_key &&
    previous.human_part === message.human_part &&
    previous.to === message.to &&
    previous.to_assistant === message.to_assistant &&
    previous.meant_for === message.meant_for &&
    previous.by_holder === message.by_holder &&
    new Date(message.created_at).getTime() - new Date(previous.created_at).getTime() < GROUP_GAP_MS
  )
}

function clock(value: string, lang: string): string {
  return new Intl.DateTimeFormat(lang, { hour: '2-digit', minute: '2-digit' }).format(new Date(value))
}

/** The first line of a Message's text, without Markdown marks: what a reply quotes. */
function snippet(body: string): string {
  const line = body
    .split('\n')
    .map((text) => text.trim())
    .find((text) => text && !text.startsWith('```'))
  return (line ?? '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[`*_>#|]/g, '')
    .trim()
}

/** Show the Message a reply answers: scroll to it and light it up for a moment. */
function jumpTo(number: number) {
  const element = document.getElementById(`m-${number}`)
  if (!element) return
  element.scrollIntoView({ behavior: 'smooth', block: 'center' })
  element.classList.remove('reply-flash')
  void element.offsetWidth
  element.classList.add('reply-flash')
}

function Quote({ message, number, onClick }: { message: Message | undefined; number: number; onClick?: () => void }) {
  const { t } = useTranslation()
  const content = (
    <>
      <span className="block truncate font-medium text-amber-800 dark:text-amber-300">
        {message ? (message.assistant ?? message.author ?? t('team.noName')) : `#${number}`}
      </span>
      <span className="block truncate text-stone-600 dark:text-stone-300">
        {message ? snippet(message.body) || t('message.attachment') : t('message.notLoaded')}
      </span>
    </>
  )
  const style = 'block w-full min-w-0 rounded-md border-l-[3px] border-amber-500 bg-stone-500/10 px-2 py-1 text-left text-[13px] leading-snug not-italic'
  return onClick ? (
    <button type="button" className={`${style} hover:bg-stone-500/15`} onClick={onClick} aria-label={t('message.showOriginal', { number })}>
      {content}
    </button>
  ) : (
    <div className={style}>{content}</div>
  )
}

function ReplyArrow() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className="size-3.5 fill-none stroke-current" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M6.5 3.5 2.5 7.5l4 4" />
      <path d="M2.5 7.5h6.5a4.5 4.5 0 0 1 4.5 4.5v.5" />
    </svg>
  )
}

/** How much the Assistant's person took part in a reply: without, with, or their words (0026). */
function HumanPart({ message }: { message: Message }) {
  const { t } = useTranslation()
  if (!message.human_part || !message.author) return null
  const tone = message.human_part === 'without' ? 'stone' : 'blue'
  return (
    <Badge tone={tone} title={t(`message.humanPartHint.${message.human_part}`, { name: message.author })}>
      {t(`message.humanPart.${message.human_part}`, { name: message.author })}
    </Badge>
  )
}

function MessageItem({
  message,
  original,
  me,
  team,
  holder,
  grouped,
  narrow,
  onReply,
  onJump,
  avatars,
}: {
  message: Message
  original: Message | undefined
  me: Me
  team: string
  holder: string | null
  grouped: boolean
  narrow: boolean
  onReply: (message: Message) => void
  onJump: (number: number) => void
  avatars: Map<string, string | null | undefined>
}) {
  const { t, i18n } = useTranslation()
  const lang = i18n.resolvedLanguage ?? 'ru'
  const mine = message.author === me.pseudonym
  const toMe = message.to !== null && message.to === me.pseudonym
  const mentionNames = new Set((message.mentions ?? []).map((nick) => nick.toLowerCase()))
  if (message.mention_all) mentionNames.add('all')
  const addressee = message.to_assistant ?? message.to
  const progress = message.kind === 'progress'
  const images = message.files.filter((file) => file.preview)
  const others = message.files.filter((file) => !file.preview)
  const size = narrow ? 32 : 40
  const name = message.assistant ?? message.author ?? t('team.noName')
  const held = message.by_holder ? (message.assistant_key !== null && message.assistant_key === holder ? 'now' : 'then') : null
  const bubble = progress
    ? 'border border-dashed border-stone-300 text-stone-500 italic dark:border-stone-700 dark:text-stone-400'
    : mine
      ? 'bg-emerald-50 shadow-sm dark:bg-emerald-950/40'
      : 'bg-white shadow-sm dark:bg-stone-800/80'
  return (
    <li id={`m-${message.number}`} className={`group relative flex scroll-mt-16 gap-2.5 ${grouped ? 'mt-1' : 'mt-3'}`}>
      <div className="shrink-0" style={{ width: size }}>
        {!grouped && (
          <AuthorAvatar
            person={message.author}
            assistant={message.assistant !== null}
            size={size}
            src={message.author ? avatars.get(message.author) : null}
          />
        )}
      </div>
      <div
        className={`relative max-w-[min(100%,46rem)] min-w-0 rounded-2xl px-3.5 pt-2 pb-1.5 ${grouped ? '' : 'rounded-tl-md'} ${bubble} ${
          toMe ? 'ring-2 ring-amber-400 dark:ring-amber-500/70' : ''
        }`}
      >
        {!grouped && (
          <div className="mb-0.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm not-italic">
            {message.assistant && message.agent && (
              <AgentIcon agent={message.agent} className="size-4 self-center" decorative />
            )}
            <span className="font-semibold text-stone-900 dark:text-stone-100">{name}</span>
            <HumanPart message={message} />
            {addressee && (
              <span className={`inline-flex items-center gap-1 ${toMe ? 'font-medium text-amber-800 dark:text-amber-300' : 'text-stone-500 dark:text-stone-400'}`}>
                {toMe && <Bell className="size-3.5 self-center" />}→ {toMe ? t('message.toYou') : addressee}
              </span>
            )}
            {message.meant_for && (
              <span className="text-xs text-stone-500 dark:text-stone-400" title={message.meant_for}>
                {t('message.meantFor', { name: message.meant_for.split(' · ').pop() })}
              </span>
            )}
            {held && (
              <span
                className={`ml-auto inline-flex items-center gap-1 self-center pl-2 text-xs font-medium ${
                  held === 'now' ? 'text-amber-700 dark:text-amber-400' : 'text-stone-400 dark:text-stone-500'
                }`}
                title={held === 'now' ? t('message.holdsNow') : t('message.heldThen')}
              >
                <svg viewBox="0 0 12 12" aria-hidden="true" className="size-3">
                  <path d="M3 1.5v9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                  <path d="M3.6 2h5.6L7.8 4.1l1.4 2.1H3.6z" fill="currentColor" />
                </svg>
                {held === 'now' ? t('message.holds') : t('message.held')}
              </span>
            )}
          </div>
        )}
        {message.reply_to !== null && (
          <div className="mt-0.5 mb-1.5">
            <Quote message={original} number={message.reply_to} onClick={() => onJump(message.reply_to!)} />
          </div>
        )}
        <div className={progress ? 'text-sm' : undefined}>
          <Markdown text={message.body} mentionNames={mentionNames} />
        </div>
        {images.length > 0 && <MessageImages images={images} team={team} />}
        {others.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-2">
            {others.map((file) => (
              <FileLink key={file.number} file={file} team={team} />
            ))}
          </div>
        )}
        <div className="-mr-1 flex items-center justify-end gap-2 text-[11px] text-stone-400 not-italic tabular-nums dark:text-stone-500">
          {/* On a pointer that hovers, Reply waits for the hover; on touch it is always there. */}
          <button
            type="button"
            className="-my-1 inline-flex items-center gap-1 rounded px-1.5 py-1 text-stone-500 group-focus-within:opacity-100 group-hover:opacity-100 hover:bg-stone-500/10 hover:text-stone-800 dark:text-stone-400 dark:hover:text-stone-100 [@media(hover:hover)]:opacity-0"
            onClick={() => onReply(message)}
          >
            <ReplyArrow />
            {t('message.reply')}
          </button>
          <span className="font-mono">#{message.number}</span>
          <time dateTime={message.created_at} title={absoluteTime(message.created_at, lang, true)}>
            {clock(message.created_at, lang)}
          </time>
        </div>
      </div>
    </li>
  )
}

function DayDivider({ value }: { value: string }) {
  const { i18n } = useTranslation()
  const day = new Intl.DateTimeFormat(i18n.resolvedLanguage ?? 'ru', { day: 'numeric', month: 'long', year: 'numeric' }).format(new Date(value))
  return (
    <li className="mt-3 flex justify-center">
      <span className="rounded-full bg-stone-200/80 px-3 py-0.5 text-xs font-medium text-stone-600 dark:bg-stone-800 dark:text-stone-300">{day}</span>
    </li>
  )
}

/** A stage, a closing or a takeover: a service line in the feed, apart from the bubbles (0021, 0024). */
function ServiceLine({ message }: { message: Message }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.resolvedLanguage ?? 'ru'
  const who = message.system ? 'Coloqo' : (message.assistant ?? message.author ?? t('team.noName'))
  const closed = message.kind === 'closed'
  const taken = message.kind === 'taken'
  return (
    <li id={`m-${message.number}`} className="mt-3 flex scroll-mt-16 justify-center">
      <span
        className={`inline-flex max-w-full flex-wrap items-baseline justify-center gap-x-1.5 rounded-full px-3 py-1 text-center text-xs ${
          closed
            ? 'bg-emerald-100 text-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200'
            : 'bg-stone-200/80 text-stone-700 dark:bg-stone-800 dark:text-stone-300'
        }`}
        title={absoluteTime(message.created_at, lang, true)}
      >
        <span aria-hidden="true">{closed ? '✓' : '⚙'}</span>
        <span className="font-medium">{who}</span>
        {taken ? (
          <span className="min-w-0 break-words">
            {message.body ? t('message.tookFrom', { from: message.body }) : t('message.took')}
          </span>
        ) : (
          <>
            <span>{closed ? t('message.closedTopic') : '—'}</span>
            {message.body && <span className="min-w-0 break-words">{message.body}</span>}
          </>
        )}
        <span className="text-stone-500 tabular-nums dark:text-stone-400">{clock(message.created_at, lang)}</span>
      </span>
    </li>
  )
}

function NewDivider() {
  const { t } = useTranslation()
  return (
    <li className="mt-3 flex items-center gap-3 py-1 text-xs font-medium tracking-wide text-amber-700 uppercase dark:text-amber-400" aria-label={t('message.newDivider')}>
      <span className="h-px flex-1 bg-amber-300 dark:bg-amber-800" />
      {t('message.newDivider')}
      <span className="h-px flex-1 bg-amber-300 dark:bg-amber-800" />
    </li>
  )
}

function Compose({
  topic,
  replying,
  setReplying,
}: {
  topic: TopicDetail
  replying: Message | null
  setReplying: (message: Message | null) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const team = useTeam(topic.team)
  const [body, setBody] = useDraft(topic.team, topic.kind ?? 'free', topic.number)
  const people = (team.data?.members ?? []).map((member) => member.pseudonym ?? '').filter(Boolean)
  const known = new Set([...people.map((person) => person.toLowerCase()), 'all'])
  const [menu, setMenu] = useState<{ start: number; items: string[]; active: number } | null>(null)
  const [dropping, setDropping] = useState(false)
  const dragDepth = useRef(0)
  const box = useRef<HTMLTextAreaElement>(null)
  const backdrop = useRef<HTMLDivElement>(null)

  /** The @menu follows the caret: the token it stands in, narrowed by what is typed (0040). */
  const trackMenu = (text: string, caret: number) => {
    const token = tokenAt(text, caret)
    if (!token) {
      setMenu(null)
      return
    }
    const items = [...people, 'all'].filter((name) => matches(token.query, name)).slice(0, 8)
    setMenu(items.length > 0 ? { start: token.start, items, active: 0 } : null)
  }
  const pick = (name: string) => {
    if (!menu) return
    const caret = box.current?.selectionStart ?? body.length
    const next = `${body.slice(0, menu.start)}@${name} ${body.slice(caret)}`
    const at = menu.start + name.length + 2
    setBody(next)
    setMenu(null)
    requestAnimationFrame(() => {
      box.current?.focus()
      box.current?.setSelectionRange(at, at)
    })
  }
  const [attached, setAttached] = useState<FileInfo[]>([])
  const [uploading, setUploading] = useState(0)
  const [uploadError, setUploadError] = useState<unknown>(null)
  const [conflict, setConflict] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['topic', topic.team] })
    void queryClient.invalidateQueries({ queryKey: ['topics', topic.team] })
    void queryClient.invalidateQueries({ queryKey: ['team', topic.team] })
    void queryClient.invalidateQueries({ queryKey: ['inbox'] })
  }
  const send = useMutation({
    mutationFn: () =>
      call(
        postMessage(topic.kind ?? 'free', topic.team, topic.number, {
          number: topic.last_number + 1,
          body,
          mentions: mentioned(body),
          files: attached.map((file) => file.number),
          reply_to: replying?.number ?? null,
        }),
      ),
    onSuccess: () => {
      setBody('')
      setAttached([])
      setConflict(false)
      setMenu(null)
      setReplying(null)
      refresh()
    },
    onError: (error) => {
      // Someone wrote first: read the new Messages, the draft stays (decision 0007).
      if (error instanceof ApiError && error.code === 'number_taken') {
        setConflict(true)
        refresh()
      }
    },
  })

  const upload = async (files: FileList) => {
    setUploadError(null)
    for (const file of Array.from(files)) {
      setUploading((n) => n + 1)
      try {
        const info = await uploadFile(topic.team, topic.number, file, topic.kind ?? 'free')
        setAttached((list) => [...list, info])
        void queryClient.invalidateQueries({ queryKey: ['topic', topic.team] })
      } catch (error) {
        setUploadError(error)
      } finally {
        setUploading((n) => n - 1)
      }
    }
  }

  const busy = send.isPending || uploading > 0
  const sendError = send.error && !(send.error instanceof ApiError && send.error.code === 'number_taken') ? send.error : null

  // The input grows with the text up to a cap, like a messenger's bar.
  useEffect(() => {
    const el = box.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`
  }, [body])
  const canSend = (body.trim() !== '' || attached.length > 0) && !busy

  return (
    <div id="compose" className="sticky bottom-0 z-20 -mt-5">
      <form
        className="relative border border-t-0 border-stone-200 bg-white dark:border-stone-700 dark:bg-stone-900"
        onSubmit={(event) => {
          event.preventDefault()
          if (canSend) send.mutate()
        }}
        onDragEnter={(event) => {
          event.preventDefault()
          dragDepth.current += 1
          if (event.dataTransfer.types.includes('Files')) setDropping(true)
        }}
        onDragOver={(event) => event.preventDefault()}
        onDragLeave={(event) => {
          event.preventDefault()
          dragDepth.current -= 1
          if (dragDepth.current <= 0) {
            dragDepth.current = 0
            setDropping(false)
          }
        }}
        onDrop={(event) => {
          event.preventDefault()
          dragDepth.current = 0
          setDropping(false)
          if (event.dataTransfer.files.length) void upload(event.dataTransfer.files)
        }}
      >
        {dropping && (
          <div className="pointer-events-none absolute inset-1 z-10 flex items-center justify-center rounded-md border-2 border-dashed border-amber-500 bg-amber-50/90 text-sm font-medium text-amber-800 dark:bg-amber-950/80 dark:text-amber-200">
            {t('compose.dropHint')}
          </div>
        )}
        {(conflict || topic.status === 'closed' || uploadError || sendError) && (
          <div className="flex flex-col gap-1 px-3 pt-2">
            {conflict && <Notice>{t('compose.numberTaken')}</Notice>}
            {topic.status === 'closed' && <Notice>{t('compose.reopens')}</Notice>}
            <ErrorNote>{uploadError ? errorText(uploadError, t) : null}</ErrorNote>
            <ErrorNote>{sendError && errorText(sendError, t)}</ErrorNote>
          </div>
        )}
        {replying && (
          <div className="flex items-center gap-2 px-3 pt-2">
            <span className="shrink-0 text-stone-500 dark:text-stone-400"><ReplyArrow /></span>
            <div className="min-w-0 flex-1">
              <Quote message={replying} number={replying.number} onClick={() => jumpTo(replying.number)} />
            </div>
            <button
              type="button"
              className="shrink-0 rounded px-2 py-1 text-stone-500 hover:bg-stone-200 hover:text-stone-900 dark:hover:bg-stone-700 dark:hover:text-stone-100"
              onClick={() => setReplying(null)}
              aria-label={t('compose.cancelReply')}
            >
              ×
            </button>
          </div>
        )}
        {attached.length > 0 && (
          <ul className="flex flex-wrap gap-2 px-3 pt-2">
            {attached.map((file) => (
              <li
                key={file.number}
                className={`inline-flex items-center gap-1 rounded-md bg-stone-100 py-0.5 pr-0.5 text-sm dark:bg-stone-800 ${file.preview ? 'pl-0.5' : 'pl-2'}`}
              >
                {file.preview && <img src={fileUrl(topic.team, file)} alt="" className="size-10 rounded object-cover" />}
                <span className="max-w-48 truncate">{file.name}</span>
                <button
                  type="button"
                  className="rounded px-1.5 text-stone-500 hover:bg-stone-200 hover:text-stone-900 dark:hover:bg-stone-700 dark:hover:text-stone-100"
                  onClick={() => {
                    setAttached((list) => list.filter((item) => item.number !== file.number))
                    // Removing the chip deletes the upload itself; an attached file stays (0040).
                    void call(
                      api.DELETE('/api/team/{team}/file/{number}', {
                        params: { path: { team: topic.team, number: file.number } },
                      }),
                    ).catch(setUploadError)
                  }}
                  aria-label={t('compose.detach', { name: file.name })}
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="flex items-end gap-1 px-2 py-1.5">
          <input
            ref={fileInput}
            type="file"
            multiple
            className="hidden"
            onChange={(event) => {
              if (event.target.files?.length) void upload(event.target.files)
              event.target.value = ''
            }}
          />
          <button
            type="button"
            onClick={() => fileInput.current?.click()}
            disabled={uploading > 0}
            title={uploading > 0 ? t('compose.uploading') : t('compose.attach')}
            aria-label={t('compose.attach')}
            className="shrink-0 rounded-md p-2 text-stone-500 hover:bg-stone-100 hover:text-stone-800 disabled:opacity-50 dark:text-stone-400 dark:hover:bg-stone-800 dark:hover:text-stone-100"
          >
            <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
            </svg>
          </button>
          <div className="relative min-w-0 flex-1">
          {/* The backdrop paints @mentions under the transparent text: known amber, unknown gray. */}
          <div
            ref={backdrop}
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 overflow-hidden px-1 py-1.5 text-base leading-relaxed text-stone-900 whitespace-pre-wrap break-words sm:text-sm dark:text-stone-100"
          >
            {body.split(MENTION_SPLIT).map((part, index) =>
              part.startsWith('@') && part.length > 1 ? (
                <span
                  key={index}
                  className={
                    isKnown(part, known)
                      ? 'text-amber-700 dark:text-amber-400'
                      : 'text-stone-400 dark:text-stone-500'
                  }
                >
                  {part}
                </span>
              ) : (
                <span key={index}>{part}</span>
              ),
            )}
            {'\u200b'}
          </div>
          <textarea
            id="compose-body"
            ref={box}
            value={body}
            onChange={(event) => {
              setBody(event.target.value)
              trackMenu(event.target.value, event.target.selectionStart)
            }}
            onClick={(event) => trackMenu(body, event.currentTarget.selectionStart)}
            onScroll={(event) => {
              if (backdrop.current) {
                backdrop.current.scrollTop = event.currentTarget.scrollTop
                backdrop.current.scrollLeft = event.currentTarget.scrollLeft
              }
            }}
            rows={1}
            maxLength={50000}
            placeholder={t('compose.placeholder')}
            aria-label={t('compose.title')}
            title={t('compose.markdownHint')}
            style={{ color: 'transparent' }}
            className="relative block max-h-40 w-full resize-none overflow-y-auto bg-transparent px-1 py-1.5 text-base leading-relaxed caret-stone-900 placeholder:text-stone-400 selection:bg-amber-200/60 focus:outline-none sm:text-sm dark:caret-stone-100 dark:placeholder:text-stone-500"
            onKeyDown={(event) => {
              if (menu) {
                if (event.key === 'ArrowDown') {
                  event.preventDefault()
                  setMenu({ ...menu, active: (menu.active + 1) % menu.items.length })
                  return
                }
                if (event.key === 'ArrowUp') {
                  event.preventDefault()
                  setMenu({ ...menu, active: (menu.active - 1 + menu.items.length) % menu.items.length })
                  return
                }
                if (event.key === 'Enter' || event.key === 'Tab') {
                  event.preventDefault()
                  pick(menu.items[menu.active])
                  return
                }
                if (event.key === 'Escape') {
                  event.preventDefault()
                  setMenu(null)
                  return
                }
              }
              // Telegram-style: Enter sends; Shift+Enter or Ctrl+Enter makes a new line.
              if (
                event.key === 'Enter' &&
                !event.shiftKey &&
                !event.ctrlKey &&
                !event.metaKey &&
                !event.altKey &&
                !event.nativeEvent.isComposing
              ) {
                event.preventDefault()
                if (canSend) send.mutate()
              }
            }}
          />
          {menu && (
            <ul className="absolute right-0 bottom-full left-0 z-10 mb-1 overflow-hidden rounded-md border border-stone-200 bg-white shadow-md dark:border-stone-700 dark:bg-stone-900">
              {menu.items.map((name, index) => (
                <li key={name}>
                  <button
                    type="button"
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => pick(name)}
                    className={`block w-full px-3 py-1.5 text-left text-sm ${
                      index === menu.active
                        ? 'bg-amber-50 text-amber-900 dark:bg-amber-950/40 dark:text-amber-100'
                        : 'text-stone-700 dark:text-stone-200'
                    }`}
                  >
                    {name === 'all' ? t('compose.mentionAll') : `@${name}`}
                  </button>
                </li>
              ))}
            </ul>
          )}
          </div>
          <button
            type="submit"
            disabled={!canSend}
            title={t('compose.send')}
            aria-label={t('compose.send')}
            className="shrink-0 rounded-md p-2 text-amber-600 hover:bg-amber-50 disabled:text-stone-300 dark:text-amber-400 dark:hover:bg-amber-950/40 dark:disabled:text-stone-600"
          >
            <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 19V5M5 12l7-7 7 7" />
            </svg>
          </button>
        </div>
      </form>
    </div>
  )
}

function Settle({ topic }: { topic: TopicDetail }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [closing, setClosing] = useState(false)
  const [outcome, setOutcome] = useState('')
  const settle = useMutation({
    mutationFn: (status: 'open' | 'closed') =>
      call(
        api.PATCH('/api/team/{team}/topic/{number}', {
          params: { path: { team: topic.team, number: topic.number } },
          body: { status, outcome: status === 'closed' ? outcome.trim() : '' },
        }),
      ),
    onSuccess: () => {
      setClosing(false)
      setOutcome('')
      void queryClient.invalidateQueries({ queryKey: ['topic', topic.team] })
      void queryClient.invalidateQueries({ queryKey: ['topics', topic.team] })
      void queryClient.invalidateQueries({ queryKey: ['team', topic.team] })
      void queryClient.invalidateQueries({ queryKey: ['inbox'] })
    },
  })
  return (
    <Card>
      <CardHeader title={t('settle.title')} />
      <div className="flex flex-col gap-3 p-4">
        {topic.status === 'open' && !closing && (
          <>
            <p className="text-sm text-stone-600 dark:text-stone-400">{t('settle.lead')}</p>
            <div>
              <Button onClick={() => setClosing(true)}>{t('settle.close')}</Button>
            </div>
          </>
        )}
        {topic.status === 'open' && closing && (
          <form
            className="flex flex-col gap-3"
            onSubmit={(event) => {
              event.preventDefault()
              settle.mutate('closed')
            }}
          >
            <Field label={t('settle.outcome')} hint={t('settle.outcomeHint')}>
              <Textarea value={outcome} onChange={(event) => setOutcome(event.target.value)} rows={3} maxLength={5000} autoFocus />
            </Field>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" disabled={settle.isPending}>
                {t('settle.confirmClose')}
              </Button>
              <Button variant="ghost" onClick={() => setClosing(false)}>
                {t('common.cancel')}
              </Button>
            </div>
          </form>
        )}
        {topic.status === 'closed' && (
          <>
            <p className="text-sm text-stone-600 dark:text-stone-400">{t('settle.closedLead')}</p>
            <div>
              <Button onClick={() => settle.mutate('open')} disabled={settle.isPending}>
                {t('settle.reopen')}
              </Button>
            </div>
          </>
        )}
        <ErrorNote>{settle.error && errorText(settle.error, t)}</ErrorNote>
      </div>
    </Card>
  )
}

function Files({
  files,
  team,
  onJump,
  bare = false,
}: {
  files: FileInfo[]
  team: string
  onJump: (number: number) => void
  bare?: boolean
}) {
  const { t } = useTranslation()
  if (files.length === 0) {
    return bare ? <p className="px-4 py-3 text-sm text-stone-500 dark:text-stone-400">{t('files.empty')}</p> : null
  }
  const list = (
      <ul className="divide-y divide-stone-200 dark:divide-stone-800">
        {files.map((file) => (
          <li key={file.number} className="flex flex-col gap-1 px-4 py-2.5">
            <FileLink file={file} team={team} />
            <span className="text-xs text-stone-500 dark:text-stone-400">
              {file.uploaded_by ?? t('team.noName')} · <Time value={file.created_at} />
              {' · '}
              {file.message_number !== null ? (
                <a
                  href={`#m-${file.message_number}`}
                  className="hover:underline"
                  onClick={(event) => {
                    event.preventDefault()
                    onJump(file.message_number!)
                  }}
                >
                  {t('files.inMessage', { number: file.message_number })}
                </a>
              ) : file.task_file ? (
                t('files.ofTask')
              ) : (
                t('files.notAttached')
              )}
            </span>
          </li>
        ))}
      </ul>
  )
  if (bare) return list
  return (
    <Card>
      <CardHeader title={t('files.title')} />
      {list}
    </Card>
  )
}

function TopicHeader({ topic, avatars }: { topic: TopicDetail; avatars?: Map<string, string | null | undefined> }) {
  const { t, i18n } = useTranslation()
  const waiting = topic.status === 'open' && topic.turns_since_human >= topic.turn_limit
  return (
    <div className="mb-5 flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-stone-500 dark:text-stone-400">
        <span className="font-mono" title={t('topic.hint.ref')}>{topic.ref}</span>
        <span className="inline-flex items-center gap-1.5">
          <span>{t('topic.areaLabel')}:</span>
          <Link
            to={areaPath(topic.team, topic.area)}
            className="inline-flex transition hover:opacity-75"
            title={t('topic.hint.area')}
          >
            <Badge tone={topic.status === 'closed' ? 'stone' : 'amber'}>{topic.area_name}</Badge>
          </Link>
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span>{t('topic.statusLabel')}:</span>
          <StatusBadge status={topic.status} />
        </span>
        {topic.stage && (
          <span className="inline-flex items-center gap-1.5">
            <span>{t('task.stage')}:</span>
            <Link
              to={`${boardPath(topic.team)}?area=${encodeURIComponent(topic.area)}&stage=${encodeURIComponent(topic.stage)}`}
              className="inline-flex transition hover:opacity-75"
              title={t('topic.hint.stage')}
            >
              <Badge tone={topic.status === 'closed' ? 'stone' : 'amber'}>{topic.stage}</Badge>
            </Link>
          </span>
        )}
      </div>
      <h1 className="text-2xl font-semibold tracking-tight break-words">{topic.title}</h1>
      <TopicAttributes topic={topic} avatars={avatars} />
      {waiting && <Notice>{t('topic.waitsForHumanLong')}</Notice>}
      {topic.deleted_at ? (
        <Notice>{t('topic.deleted', { date: absoluteTime(topic.deleted_at, i18n.resolvedLanguage ?? 'ru') })}</Notice>
      ) : (
        topic.deletes_at && (
          <Notice>{t('topic.archived', { date: absoluteTime(topic.deletes_at, i18n.resolvedLanguage ?? 'ru') })}</Notice>
        )
      )}
      {topic.status === 'closed' && (
        <div className="rounded-md border border-stone-200 bg-white px-4 py-3 dark:border-stone-800 dark:bg-stone-900/60">
          <p className="mb-1 text-xs font-semibold tracking-wide text-stone-500 uppercase dark:text-stone-400">
            {t('topic.outcome')}
          </p>
          {topic.outcome ? <Markdown text={topic.outcome} /> : <p className="text-sm text-stone-500">{t('topic.noOutcome')}</p>}
        </div>
      )}
    </div>
  )
}

/** The attribute line under the title, shared by a task's tabs (the author, 2026-11-29). */
function TopicAttributes({ topic, avatars }: { topic: TopicDetail; avatars?: Map<string, string | null | undefined> }) {
  const { t } = useTranslation()
  const waiting = topic.status === 'open' && topic.turns_since_human >= topic.turn_limit
  return (
    <dl className="flex flex-wrap gap-x-6 gap-y-1.5 text-sm">
      {topic.kind === 'task' && (
        <div className="flex gap-1.5" title={t('topic.hint.assignee')}>
          <dt className="text-stone-500 dark:text-stone-400">{t('topic.assignee')}:</dt>
          <dd className="flex items-center gap-1.5">
            {topic.assignee && <PersonAvatar name={topic.assignee} size={16} src={avatars?.get(topic.assignee)} />}
            {topic.assignee ?? t('topic.noAssignee')}
          </dd>
        </div>
      )}
      {topic.waiting && (
        <div className="flex gap-1.5" title={t('topic.hint.waiting')}>
          <dt className="text-stone-500 dark:text-stone-400">{t('topic.waiting')}:</dt>
          <dd>{topic.waiting}</dd>
        </div>
      )}
      <div className="flex gap-1.5" title={t('topic.hint.holder')}>
        <dt className="text-stone-500 dark:text-stone-400">{t('topic.holder')}:</dt>
        <dd className="flex items-center gap-1.5">
          {topic.holder && (topic.holder_agent ? <AgentIcon agent={topic.holder_agent} /> : <AssistantIcon size={16} />)}
          {topic.holder ?? t('topic.noHolder')}
        </dd>
      </div>
      {topic.created_by && (
        <div className="flex gap-1.5">
          <dt className="text-stone-500 dark:text-stone-400">{t('topic.openedBy')}:</dt>
          <dd className="flex items-center gap-1.5">
            {topic.opened_by_agent && <AgentIcon agent={topic.opened_by_agent} />}
            {topic.created_by}, <Time value={topic.created_at} />
          </dd>
        </div>
      )}
      <div className="flex gap-1.5" title={t('topic.hint.turns')}>
        <dt className="text-stone-500 dark:text-stone-400">{t('topic.turns')}:</dt>
        <dd className={waiting ? 'font-medium text-amber-700 dark:text-amber-400' : undefined}>
          {t('topic.turnsValue', { count: topic.turns_since_human, limit: topic.turn_limit })}
        </dd>
      </div>
    </dl>
  )
}

/** How many Messages a Topic opens with and each "Show earlier" adds (decision 0026). */
const PAGE = 50

/** Messages by number, oldest first, with later copies of a number winning. */
function joined(...lists: Message[][]): Message[] {
  const byNumber = new Map<number, Message>()
  for (const list of lists) for (const message of list) byNumber.set(message.number, message)
  return [...byNumber.values()].sort((a, b) => a.number - b.number)
}

/**
 * A Topic with the Messages the reader has loaded: its latest window, kept fresh, and the
 * earlier ones loaded by hand (decision 0026). Each refresh joins the new window to what is
 * cached, and fetches what lies between when more arrived than the window holds.
 */
function useTopicFeed(team: string, kind: TopicKind, number: number) {
  const queryClient = useQueryClient()
  const key = ['topic', team, kind, number]
  const query = useQuery({
    queryKey: key,
    queryFn: async () => {
      const fresh = await call(readTopic(kind, team, number, { from_unread: true, limit: PAGE }))
      const cached = queryClient.getQueryData<TopicDetail>(key)?.messages ?? []
      let gap: Message[] = []
      const last = cached.length > 0 ? cached[cached.length - 1].number : null
      if (last !== null && fresh.messages.length > 0 && fresh.messages[0].number > last + 1) {
        const between = await call(readTopic(kind, team, number, { after: last, limit: 500 }))
        gap = between.messages
      }
      return { ...fresh, messages: joined(cached, gap, fresh.messages) }
    },
    enabled: team !== '' && number > 0,
  })
  /** Load earlier Messages: a page of them, or as many as reach the given number. */
  const loadEarlier = async (until?: number) => {
    let first = queryClient.getQueryData<TopicDetail>(key)?.messages[0]?.number
    while (first !== undefined && first > 1 && (until === undefined || first > until)) {
      const limit = until === undefined ? PAGE : Math.min(first - until, 500)
      const earlier = await call(readTopic(kind, team, number, { before: first, limit }))
      queryClient.setQueryData<TopicDetail>(key, (old) =>
        old ? { ...old, messages: joined(earlier.messages, old.messages) } : old,
      )
      if (until === undefined || earlier.messages.length === 0) break
      first = earlier.messages[0].number
    }
  }
  return { query, messages: query.data?.messages ?? [], loadEarlier }
}

/** Whether an element is on screen; the floating buttons show only when there is somewhere to go. */
function useOnScreen(element: HTMLElement | null) {
  const [on, setOn] = useState(true)
  useEffect(() => {
    if (!element) return
    const observer = new IntersectionObserver(([entry]) => setOn(entry.isIntersecting))
    observer.observe(element)
    return () => observer.disconnect()
  }, [element])
  return on
}

function Arrow({ up }: { up?: boolean }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className={`size-4 fill-none stroke-current ${up ? 'rotate-180' : ''}`} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M8 3v10M3.5 8.5 8 13l4.5-4.5" />
    </svg>
  )
}

/** Timeline entries that fall in a window of the feed: after one moment, up to another. */
function within(entries: TimelineEntry[], after: string | null, upTo: string | null): TimelineEntry[] {
  return entries.filter(
    (entry) => (after === null || entry.created_at > after) && (upTo === null || entry.created_at <= upTo),
  )
}

/** A task's two tabs: the conversation, and the task's own data (the author, 2026-11-29). */
function TaskTabs({ team, number, tab }: { team: string; number: number; tab: 'topic' | 'data' }) {
  const { t } = useTranslation()
  const base = topicPath(team, number, 'task')
  const item = (to: string, active: boolean, label: string) => (
    <Link
      to={to}
      aria-current={active ? 'page' : undefined}
      className={`border-b-2 px-1 pb-2 text-sm font-medium transition ${
        active
          ? 'border-amber-500 text-stone-900 dark:text-stone-100'
          : 'border-transparent text-stone-500 hover:text-stone-800 dark:text-stone-400 dark:hover:text-stone-200'
      }`}
    >
      {label}
    </Link>
  )
  return (
    <nav aria-label={t('topic.tabs.label')} className="mb-5 flex gap-4 border-b border-stone-200 dark:border-stone-800">
      {item(base, tab === 'topic', t('topic.tabs.topic'))}
      {item(`${base}/data`, tab === 'data', t('topic.tabs.task'))}
    </nav>
  )
}

/** A task's page: its Topic with the task beside it, or the task alone before it is taken. */
export function TaskPage({ me, tab = 'topic' }: { me: Me; tab?: 'topic' | 'data' }) {
  const { t } = useTranslation()
  const params = useParams()
  const slug = params.team ?? ''
  const number = Number(params.number)
  const task = useTask(slug, number)
  const team = useTeam(slug)
  const [view, setView] = useState<'messages' | 'timeline' | 'files'>('messages')
  if (task.isPending) return <Page><Loading /></Page>
  if (task.error || !task.data) {
    return (
      <Page title={t('topic.notFoundTitle')}>
        <ErrorNote>{errorText(task.error, t)}</ErrorNote>
      </Page>
    )
  }
  if (task.data.topic) return <TopicPage me={me} kind="task" task={task.data} tab={tab} />
  const data = task.data
  return (
    <Page>
      <div className="mb-5 flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-stone-500 dark:text-stone-400">
          <span className="font-mono" title={t('topic.hint.ref')}>{data.ref}</span>
          <span className="inline-flex items-center gap-1.5">
            <span>{t('topic.areaLabel')}:</span>
            <Link
              to={areaPath(data.team, data.area)}
              className="inline-flex transition hover:opacity-75"
              title={t('topic.hint.area')}
            >
              <Badge tone={data.category === 'finished' ? 'stone' : 'amber'}>{data.area_name}</Badge>
            </Link>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span>{t('task.stage')}:</span>
            <Link
              to={`${boardPath(data.team)}?area=${encodeURIComponent(data.area)}&stage=${encodeURIComponent(data.stage)}`}
              className="inline-flex transition hover:opacity-75"
              title={t('topic.hint.stage')}
            >
              <Badge tone={data.category === 'finished' ? 'stone' : 'amber'}>{data.stage}</Badge>
            </Link>
          </span>
        </div>
        <h1 className="text-2xl font-semibold tracking-tight break-words">{data.title}</h1>
      </div>
      <TaskTabs team={data.team} number={data.number} tab={tab} />
      {tab === 'data' ? (
        <div className="flex flex-col gap-5">
          <TaskPanel task={data} team={team.data} />
          {data.type === 'task' && <Delivery task={data} />}
          <Description task={data} />
          <Card>
            <CardHeader title={t('task.timeline')} />
            <ol className="flex flex-col px-3 py-2">
              {data.timeline.map((entry, index) => (
                <TimelineLine key={index} entry={entry} />
              ))}
            </ol>
          </Card>
        </div>
      ) : (
        // Before the Topic opens the toggle is still here: the task's own files and history
        // are readable without a conversation (decision 0042).
        <Card className="flex flex-1 flex-col">
          <CardHeader
            title={
              view === 'timeline'
                ? t('task.timeline')
                : view === 'files'
                  ? t('topic.viewFiles')
                  : t('topic.messages', { count: 0 })
            }
          >
            <div className="inline-flex rounded-md border border-stone-300 p-0.5 dark:border-stone-700" role="group" aria-label={t('topic.view')}>
              {(['messages', 'timeline', 'files'] as const).map((option) => (
                <button
                  key={option}
                  type="button"
                  aria-pressed={view === option}
                  onClick={() => setView(option)}
                  className={`rounded px-2.5 py-1 text-sm ${
                    view === option
                      ? 'bg-amber-50 font-medium text-amber-900 ring-1 ring-amber-200 dark:bg-amber-950/40 dark:text-amber-100 dark:ring-amber-800/50'
                      : 'text-stone-600 hover:bg-stone-100 dark:text-stone-400 dark:hover:bg-stone-800'
                  }`}
                >
                  {option === 'messages'
                    ? t('topic.viewMessages')
                    : option === 'timeline'
                      ? t('topic.viewTimeline')
                      : t('topic.viewFiles')}
                </button>
              ))}
            </div>
          </CardHeader>
          {view === 'files' ? (
            <Files files={data.files ?? []} team={data.team} onJump={() => {}} bare />
          ) : view === 'timeline' ? (
            <ol className="flex flex-col rounded-b-lg bg-stone-100 px-3 py-3 sm:px-4 dark:bg-stone-950/70">
              {data.timeline.map((entry, index) => (
                <TimelineLine key={index} entry={entry} />
              ))}
            </ol>
          ) : (
            <Notice>{t('task.noTopic')}</Notice>
          )}
        </Card>
      )}
    </Page>
  )
}

export function TopicPage({ me, kind, task, tab = 'topic' }: { me: Me; kind: TopicKind; task?: TaskDetail; tab?: 'topic' | 'data' }) {
  const { t } = useTranslation()
  const params = useParams()
  const slug = params.team ?? ''
  const number = Number(params.number)
  const feed = useTopicFeed(slug, kind, number)
  const topic = feed.query
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const visible = usePageVisible()
  const [replying, setReplying] = useState<Message | null>(null)
  const [view, setView] = useState<'messages' | 'timeline' | 'files'>('messages')
  // Messages unread when the page opened, and those arriving while it is open, stay marked "new".
  const [newFrom, setNewFrom] = useState<number | null>(null)
  const [loadingEarlier, setLoadingEarlier] = useState(false)
  const [earlierError, setEarlierError] = useState<unknown>(null)
  const scrolled = useRef(false)
  const marking = useRef(0)
  const anchor = useRef<{ number: number; top: number } | null>(null)
  const [top, setTop] = useState<HTMLElement | null>(null)
  const [bottom, setBottom] = useState<HTMLElement | null>(null)
  const topOnScreen = useOnScreen(top)
  const bottomOnScreen = useOnScreen(bottom)
  const narrow = useNarrow()
  const data = topic.data
  const team = useTeam(data?.team ?? '')
  const messages = feed.messages
  const lastNumber = data?.last_number ?? 0
  const unread = data?.unread ?? 0

  useEffect(() => {
    // A former slug answers with the current one, and a free number that became a task's Topic
    // with the task: the address follows (decisions 0025, 0031).
    if (data && (data.team !== slug || (data.kind ?? 'free') !== kind))
      void navigate(topicPath(data.team, data.number, data.kind ?? 'free'), { replace: true })
  }, [data, slug, kind, navigate])

  useEffect(() => {
    // Open where the reading is: at the first unread Message, or at the latest (decision 0026).
    if (!data || scrolled.current || messages.length === 0) return
    scrolled.current = true
    const first = data.last_number - data.unread + 1
    setNewFrom(first)
    // More unread than a window holds starts at the first loaded Message instead.
    const unreadTarget = document.getElementById(`m-${first}`) ? `m-${first}` : `m-${messages[0].number}`
    const target = data.unread > 0 ? unreadTarget : `m-${messages[messages.length - 1].number}`
    window.requestAnimationFrame(() =>
      document.getElementById(target)?.scrollIntoView({ block: data.unread > 0 ? 'start' : 'end' }),
    )
  }, [data, messages])

  const firstLoaded = messages[0]?.number
  useLayoutEffect(() => {
    // After earlier Messages are inserted, the one above the button stays where it was. Only
    // an insertion above it moves it: a Message arriving below meanwhile leaves the anchor waiting.
    const kept = anchor.current
    if (!kept || firstLoaded === undefined || firstLoaded >= kept.number) return
    const element = document.getElementById(`m-${kept.number}`)
    if (element) window.scrollBy(0, element.getBoundingClientRect().top - kept.top)
    anchor.current = null
  }, [firstLoaded])

  // Reading is recorded while the page is in front and the latest Messages are on screen.
  useEffect(() => {
    // The conversation is read only while it is shown, not the timeline alone or the data tab.
    if (!data || tab === 'data' || view !== 'messages' || !visible || !bottomOnScreen || unread === 0 || lastNumber <= marking.current) return
    marking.current = lastNumber
    void call(markRead(data.kind ?? 'free', data.team, data.number, lastNumber))
      .then((out) => {
        queryClient.setQueryData<TopicDetail>(['topic', slug, kind, number], (old) =>
          old ? { ...old, unread: out.unread, addressed: out.addressed } : old,
        )
        void queryClient.invalidateQueries({ queryKey: ['inbox'] })
        void queryClient.invalidateQueries({ queryKey: ['topics', out.team] })
      })
      .catch(() => {
        marking.current = 0
      })
  }, [data, tab, view, visible, bottomOnScreen, unread, lastNumber, slug, kind, number, queryClient])

  if (topic.isPending) return <Page><Loading /></Page>
  if (topic.error || !data) {
    return (
      <Page title={t('topic.notFoundTitle')}>
        <ErrorNote>{errorText(topic.error, t)}</ErrorNote>
      </Page>
    )
  }

  const byNumber = new Map(messages.map((m) => [m.number, m]))
  const timeline = (task?.timeline ?? []).filter(ownLine)
  const avatars = new Map((team.data?.members ?? []).map((m) => [m.pseudonym ?? '', m.avatar]))
  // The line "New messages" stands before the first one someone else wrote since the page opened.
  const firstNew =
    newFrom === null
      ? -1
      : messages.findIndex((m) => m.number >= newFrom && !(m.assistant === null && m.author === me.pseudonym))
  const hasEarlier = messages.length > 0 && messages[0].number > 1
  const newBelow = bottomOnScreen ? 0 : unread

  const loadEarlier = () => {
    const first = messages[0]
    const element = first ? document.getElementById(`m-${first.number}`) : null
    anchor.current = first && element ? { number: first.number, top: element.getBoundingClientRect().top } : null
    setLoadingEarlier(true)
    setEarlierError(null)
    feed
      .loadEarlier()
      .catch(setEarlierError)
      .finally(() => setLoadingEarlier(false))
  }

  /** Show a Message, loading the earlier ones it is among when it is not loaded yet. */
  const reveal = (target: number) => {
    if (document.getElementById(`m-${target}`)) {
      jumpTo(target)
      return
    }
    setLoadingEarlier(true)
    setEarlierError(null)
    feed
      .loadEarlier(target)
      .then(() => window.requestAnimationFrame(() => jumpTo(target)))
      .catch(setEarlierError)
      .finally(() => setLoadingEarlier(false))
  }

  const reply = (message: Message) => {
    setReplying(message)
    const box = document.getElementById('compose-body')
    box?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    box?.focus({ preventScroll: true })
  }

  if (data.deleted_at) {
    // Only the card is left: the conversation and its files were deleted (decision 0021).
    return (
      <Page>
        <TopicHeader topic={data} />
      </Page>
    )
  }

  const floating =
    'pointer-events-auto inline-flex size-11 items-center justify-center rounded-full border border-stone-300 bg-white text-stone-700 shadow-md hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-200 dark:hover:bg-stone-800'

  return (
    <Page flush>
      <TopicHeader topic={data} avatars={avatars} />
      {task && <TaskTabs team={data.team} number={data.number} tab={tab} />}
      {task && tab === 'data' ? (
        <div className="flex flex-col gap-5">
          <TaskPanel task={task} team={team.data} />
          {task.type === 'task' && <Delivery task={task} />}
          <Description task={task} />
          <Card>
            <CardHeader title={t('task.timeline')} />
            <ol className="flex flex-col px-3 py-2">
              {task.timeline.map((entry, index) => (
                <TimelineLine key={index} entry={entry} />
              ))}
            </ol>
          </Card>
        </div>
      ) : (
      <div
        className={
          task ? 'flex flex-1 flex-col gap-5' : 'grid flex-1 auto-rows-fr gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]'
        }
      >
        <div className="flex min-w-0 flex-1 flex-col gap-5">
          <Card className={view === 'messages' ? 'flex flex-1 flex-col rounded-b-none' : undefined}>
            <CardHeader title={view === 'timeline' ? t('task.timeline') : t('topic.messages', { count: data.last_number })}>
              {task && (
                <div className="inline-flex rounded-md border border-stone-300 p-0.5 dark:border-stone-700" role="group" aria-label={t('topic.view')}>
                  {(['messages', 'timeline', 'files'] as const).map((option) => (
                    <button
                      key={option}
                      type="button"
                      aria-pressed={view === option}
                      onClick={() => setView(option)}
                      className={`rounded px-2.5 py-1 text-sm ${
                        view === option
                          ? 'bg-amber-50 font-medium text-amber-900 ring-1 ring-amber-200 dark:bg-amber-950/40 dark:text-amber-100 dark:ring-amber-800/50'
                          : 'text-stone-600 hover:bg-stone-100 dark:text-stone-400 dark:hover:bg-stone-800'
                      }`}
                    >
                      {option === 'messages'
                        ? t('topic.viewMessages')
                        : option === 'timeline'
                          ? t('topic.viewTimeline')
                          : t('topic.viewFiles')}
                    </button>
                  ))}
                </div>
              )}
            </CardHeader>
            {view === 'files' ? (
              <Files files={data.files} team={data.team} onJump={reveal} bare />
            ) : view === 'timeline' && task ? (
              // Only the task's own timeline, without the conversation (the author, 2026-11-09).
              <ol className="flex flex-col rounded-b-lg bg-stone-100 px-3 py-3 sm:px-4 dark:bg-stone-950/70">
                {task.timeline.map((entry, at) => (
                  <TimelineLine key={`all-${at}`} entry={entry} />
                ))}
              </ol>
            ) : (
              <>
            <div ref={setTop} className="scroll-mt-16">
              {hasEarlier && (
                <div className="flex flex-col items-center gap-2 border-b border-stone-200 bg-stone-100 px-3 py-2 dark:border-stone-800 dark:bg-stone-950/70">
                  <Button size="sm" onClick={loadEarlier} disabled={loadingEarlier}>
                    {loadingEarlier ? t('common.loading') : t('topic.showEarlier')}
                  </Button>
                  <ErrorNote>{earlierError ? errorText(earlierError, t) : null}</ErrorNote>
                </div>
              )}
            </div>
            <ol className="flex flex-1 flex-col bg-stone-100 px-3 pt-1 pb-4 [--feed-ring:#f5f5f4] sm:px-4 dark:bg-stone-950/70 dark:[--feed-ring:#0f0d0c]">
              {messages.map((message, index) => {
                const previous = messages[index - 1]
                const newDay = previous === undefined || new Date(previous.created_at).toDateString() !== new Date(message.created_at).toDateString()
                const divider = index === firstNew
                // The task's own lines stand among the Messages by time (decision 0033); before
                // the first loaded Message only when nothing earlier is left to load.
                const lines = within(
                  timeline,
                  previous ? previous.created_at : hasEarlier ? message.created_at : null,
                  message.created_at,
                )
                return (
                  <Fragment key={message.number}>
                    {lines.map((entry, at) => (
                      <TimelineLine key={`t-${message.number}-${at}`} entry={entry} />
                    ))}
                    {newDay && <DayDivider value={message.created_at} />}
                    {divider && <NewDivider />}
                    {message.kind === 'stage' || message.kind === 'closed' || message.kind === 'taken' ? (
                      <ServiceLine message={message} />
                    ) : (
                      <MessageItem
                        message={message}
                        me={me}
                        team={data.team}
                        holder={data.holder_key}
                        grouped={!divider && !newDay && continues(message, previous)}
                        narrow={narrow}
                        original={message.reply_to !== null ? byNumber.get(message.reply_to) : undefined}
                        onReply={reply}
                        onJump={reveal}
                        avatars={avatars}
                      />
                    )}
                  </Fragment>
                )
              })}
              {messages.length > 0 &&
                within(timeline, messages[messages.length - 1].created_at, null).map((entry, at) => (
                  <TimelineLine key={`t-end-${at}`} entry={entry} />
                ))}
            </ol>
              </>
            )}
            <div ref={setBottom} />
          </Card>
          {view === 'messages' && <Compose topic={data} replying={replying} setReplying={setReplying} />}
        </div>
        {!task && (
          <div className="flex min-w-0 flex-col gap-5">
            {data.kind === 'task' ? <Notice>{t('settle.task')}</Notice> : <Settle topic={data} />}
            <Files files={data.files} team={data.team} onJump={reveal} />
          </div>
        )}
      </div>
      )}
      {!(task && tab === 'data') && (
      <div
        className={`pointer-events-none fixed right-4 z-30 flex flex-col gap-2 sm:right-6 ${
          view === 'messages' ? 'bottom-16 sm:bottom-16' : 'bottom-4 sm:bottom-6'
        }`}
      >
        {!topOnScreen && (
          <button
            type="button"
            className={floating}
            onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}
            aria-label={t('topic.toTop')}
            title={t('topic.toTop')}
          >
            <Arrow up />
          </button>
        )}
        {!bottomOnScreen && (
          <button
            type="button"
            className={`${floating} relative`}
            // To the document's end, not the feed anchor: the compose bar follows it in flow.
            onClick={() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'smooth' })}
            aria-label={t('topic.toLatest')}
            title={t('topic.toLatest')}
          >
            <Arrow />
            {newBelow > 0 && (
              <span className="absolute -top-1.5 -right-1.5 min-w-5 rounded-full bg-amber-500 px-1 text-center text-xs font-semibold text-white dark:text-stone-950">
                {newBelow}
              </span>
            )}
          </button>
        )}
      </div>
      )}
    </Page>
  )
}
