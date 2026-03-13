import { useEffect, useMemo, useRef, useState } from 'react'
import Fuse, { type FuseResult } from 'fuse.js'

import type { NodeTemplateManifest } from '../../types/bridge'

type FabricatorMenuProps = {
  anchor: { x: number; y: number }
  templates: NodeTemplateManifest[]
  onClose: () => void
  onSelect: (template: NodeTemplateManifest) => void
}

export function FabricatorMenu({ anchor, templates, onClose, onSelect }: FabricatorMenuProps) {
  const inputRef = useRef<HTMLInputElement | null>(null)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const fuse = useMemo(
    () =>
      new Fuse<NodeTemplateManifest>(templates, {
        keys: ['title', 'description', 'tags'],
        includeScore: true,
        threshold: 0.34,
        ignoreLocation: true,
      }),
    [templates],
  )
  const results = useMemo(
    () => (query.trim() ? fuse.search(query).map((result: FuseResult<NodeTemplateManifest>) => result.item) : templates),
    [fuse, query, templates],
  )

  useEffect(() => {
    inputRef.current?.focus()
  }, [])

  useEffect(() => {
    setActiveIndex(0)
  }, [query])

  return (
    <div
      className="absolute z-40 w-[22rem] max-w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 rounded-[1.6rem] border border-cyan-300/18 bg-black/86 p-3 shadow-[0_24px_90px_rgba(0,0,0,0.56)] backdrop-blur-xl"
      style={{ left: anchor.x, top: anchor.y }}
    >
      <div className="rounded-[1.15rem] border border-cyan-300/12 bg-slate-950/72 px-3 py-3">
        <div className="font-mono text-[0.58rem] uppercase tracking-[0.28em] text-cyan-300/64">Fabricator</div>
        <input
          ref={inputRef}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            event.stopPropagation()
            if (event.key === 'Escape') {
              onClose()
            }
            if (event.key === 'ArrowDown') {
              event.preventDefault()
              setActiveIndex((current) => Math.min(current + 1, Math.max(results.length - 1, 0)))
            }
            if (event.key === 'ArrowUp') {
              event.preventDefault()
              setActiveIndex((current) => Math.max(current - 1, 0))
            }
            if (event.key === 'Enter' && results[activeIndex]) {
              event.preventDefault()
              onSelect(results[activeIndex])
            }
          }}
          placeholder="Search node templates"
          className="mt-3 w-full rounded-2xl border border-cyan-300/14 bg-black/42 px-3 py-3 text-sm text-cyan-50 outline-none placeholder:text-cyan-100/34"
        />
      </div>

      <div className="mt-3 max-h-72 space-y-2 overflow-y-auto pr-1 hud-scrollbar">
        {results.length ? (
          results.map((template: NodeTemplateManifest, index: number) => (
            <button
              key={template.template_id}
              type="button"
              onMouseEnter={() => setActiveIndex(index)}
              onClick={() => onSelect(template)}
              className={[
                'w-full rounded-[1.2rem] border px-3 py-3 text-left transition',
                index === activeIndex
                  ? 'border-cyan-200/34 bg-cyan-300/10 shadow-[0_0_24px_rgba(34,211,238,0.14)]'
                  : 'border-cyan-300/10 bg-slate-950/64 hover:border-cyan-300/22 hover:bg-cyan-400/8',
              ].join(' ')}
            >
              <div className="flex items-center justify-between gap-3">
                <div className="text-sm font-semibold tracking-[0.02em] text-cyan-50">{template.title}</div>
                <div className="font-mono text-[0.56rem] uppercase tracking-[0.24em] text-cyan-300/56">
                  {template.template_id}
                </div>
              </div>
              {template.description ? (
                <div className="mt-2 text-[0.76rem] leading-5 text-cyan-100/62">{template.description}</div>
              ) : null}
              {template.tags?.length ? (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {template.tags.slice(0, 4).map((tag: string) => (
                    <span
                      key={`${template.template_id}:${tag}`}
                      className="rounded-full border border-cyan-300/10 bg-black/28 px-2 py-1 font-mono text-[0.52rem] uppercase tracking-[0.18em] text-cyan-200/72"
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              ) : null}
            </button>
          ))
        ) : (
          <div className="rounded-[1.2rem] border border-cyan-300/10 bg-slate-950/64 px-3 py-4 text-sm text-cyan-100/56">
            No node templates matched the current search.
          </div>
        )}
      </div>
    </div>
  )
}
