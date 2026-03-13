import { useMemo } from 'react'

import type { JsonValue } from '../../types/bridge'

type HighlightToken = {
  text: string
  className?: string
}

const JSON_TOKEN_PATTERN =
  /("(?:\\u[\da-fA-F]{4}|\\[^u]|[^\\"])*")(\s*:)?|\btrue\b|\bfalse\b|\bnull\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[{}\[\],]/g

function highlightJson(json: string): HighlightToken[] {
  const tokens: HighlightToken[] = []
  let lastIndex = 0

  for (const match of json.matchAll(JSON_TOKEN_PATTERN)) {
    const text = match[0]
    const index = match.index ?? 0

    if (index > lastIndex) {
      tokens.push({ text: json.slice(lastIndex, index) })
    }

    if (text.startsWith('"') && match[2]) {
      tokens.push({ text, className: 'text-cyan-200/82' })
    } else if (text.startsWith('"')) {
      tokens.push({ text, className: 'text-emerald-200/82' })
    } else if (text === 'true' || text === 'false') {
      tokens.push({ text, className: 'text-violet-200/80' })
    } else if (text === 'null') {
      tokens.push({ text, className: 'text-slate-400/80' })
    } else if (/^-?\d/.test(text)) {
      tokens.push({ text, className: 'text-amber-200/82' })
    } else {
      tokens.push({ text, className: 'text-cyan-100/34' })
    }

    lastIndex = index + text.length
  }

  if (lastIndex < json.length) {
    tokens.push({ text: json.slice(lastIndex) })
  }

  return tokens
}

type JsonCodeBlockProps = {
  value: JsonValue | undefined
  className?: string
}

export function JsonCodeBlock({ value, className }: JsonCodeBlockProps) {
  const serialized = useMemo(() => JSON.stringify(value ?? {}, null, 2) ?? '{}', [value])
  const tokens = useMemo(() => highlightJson(serialized), [serialized])

  return (
    <pre
      className={[
        'overflow-hidden break-words whitespace-pre-wrap rounded-2xl border border-cyan-300/10 bg-slate-950/72 px-3 py-2 font-mono text-[0.72rem] leading-6 text-cyan-100/76',
        className ?? '',
      ].join(' ')}
    >
      {tokens.map((token, index) =>
        token.className ? (
          <span key={`${index}:${token.text}`} className={token.className}>
            {token.text}
          </span>
        ) : (
          <span key={`${index}:${token.text}`}>{token.text}</span>
        ),
      )}
    </pre>
  )
}
