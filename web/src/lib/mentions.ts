/** @mentions: the token at the caret, the nicks a body carries, and translit search (0040). */

const TRANSLIT: Record<string, string> = {
  а: 'a',
  б: 'b',
  в: 'v',
  г: 'g',
  д: 'd',
  е: 'e',
  ё: 'e',
  ж: 'zh',
  з: 'z',
  и: 'i',
  й: 'y',
  к: 'k',
  л: 'l',
  м: 'm',
  н: 'n',
  о: 'o',
  п: 'p',
  р: 'r',
  с: 's',
  т: 't',
  у: 'u',
  ф: 'f',
  х: 'kh',
  ц: 'ts',
  ч: 'ch',
  ш: 'sh',
  щ: 'shch',
  ъ: '',
  ы: 'y',
  ь: '',
  э: 'e',
  ю: 'yu',
  я: 'ya',
}

/** The lowercase Latin form of a text: Cyrillic transliterated, so Pavel and Павел compare equal. */
export function canon(text: string): string {
  return text
    .toLowerCase()
    .split('')
    .map((char) => TRANSLIT[char] ?? char)
    .join('')
}

/** A query matches a name by substring, ignoring case, position and alphabet. */
export function matches(query: string, name: string): boolean {
  return name.toLowerCase().includes(query.toLowerCase()) || canon(name).includes(canon(query))
}

const NICK = '[A-Za-zА-Яа-яЁё0-9_-]'
export const MENTION_SPLIT = new RegExp(`(@${NICK}+)`, 'g')
const MENTION_TOKEN = new RegExp(`(^|\\s)@(${NICK}*)$`)

/** The nicks a body mentions, as written, without the @; 'all' among them. */
export function mentioned(body: string): string[] {
  return [...body.matchAll(new RegExp(`@(${NICK}+)`, 'g'))].map((m) => m[1])
}

/** The @token the caret stands in, with its start in the text; null elsewhere. */
export function tokenAt(text: string, caret: number): { start: number; query: string } | null {
  const m = MENTION_TOKEN.exec(text.slice(0, caret))
  return m ? { start: caret - m[2].length - 1, query: m[2] } : null
}

/** Whether a token is a mention of a known name (a member, or 'all'). */
export function isKnown(token: string, known: Set<string>): boolean {
  return known.has(token.slice(1).toLowerCase())
}
