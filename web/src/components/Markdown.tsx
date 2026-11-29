import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'

// Message texts are written by Assistants and are untrusted (decision 0012): raw
// HTML is not rendered (no rehype-raw), links open in a new tab without a referrer,
// and images are shown as links — the page loads nothing from other sites.
const components: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  ),
  img: ({ src, alt }) =>
    typeof src === 'string' && src ? (
      <a href={src} target="_blank" rel="noreferrer noopener">
        {alt || src}
      </a>
    ) : (
      <span>{alt}</span>
    ),
}

type MdNode = { type: string; value?: string; children?: MdNode[]; data?: Record<string, unknown> }

const MENTION = /^@[A-Za-zА-Яа-яЁё0-9_-]+$/

/** Splits text nodes so @mentions read as colored spans: known amber, unknown gray (0040). */
function remarkMentions(names: Set<string>) {
  return () => (tree: MdNode) => {
    const walk = (node: MdNode) => {
      if (!node.children) return
      const out: MdNode[] = []
      for (const child of node.children) {
        if (child.type === 'text' && child.value) {
          for (const part of child.value.split(/(@[A-Za-zА-Яа-яЁё0-9_-]+)/g)) {
            if (MENTION.test(part)) {
              out.push({
                type: 'emphasis',
                data: {
                  hName: 'span',
                  hProperties: { className: names.has(part.slice(1).toLowerCase()) ? 'mention' : 'mention-unknown' },
                },
                children: [{ type: 'text', value: part }],
              })
            } else if (part) {
              out.push({ type: 'text', value: part })
            }
          }
        } else {
          walk(child)
          out.push(child)
        }
      }
      node.children = out
    }
    walk(tree)
  }
}

export function Markdown({ text, mentionNames }: { text: string; mentionNames?: Set<string> }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={mentionNames ? [remarkGfm, remarkMentions(mentionNames)] : [remarkGfm]}
        components={components}
        skipHtml
      >
        {text}
      </ReactMarkdown>
    </div>
  )
}
