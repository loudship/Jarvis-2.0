import { useEffect, useRef, type RefObject } from 'react'

import { HudWindow } from '../overlay/HudWindow'
import { useCommandTerminalState } from './useCommandTerminalState'

type PromptWindowProps = {
  workspaceRef: RefObject<HTMLDivElement | null>
}

export function PromptWindow({ workspaceRef }: PromptWindowProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const { prompt, selectedOption, setPrompt } = useCommandTerminalState()

  useEffect(() => {
    const textarea = textareaRef.current
    if (!textarea) {
      return
    }
    textarea.style.height = '0px'
    textarea.style.height = `${Math.min(360, textarea.scrollHeight)}px`
  }, [prompt])

  return (
    <HudWindow
      panelId="prompt"
      workspaceRef={workspaceRef}
      eyebrow="Prompt Window"
      title="Floating Prompt Pad"
      subtitle={
        selectedOption
          ? `${selectedOption.label} armed. Execute stays anchored in the command station.`
          : 'Author the prompt here while execution controls stay anchored in the command station.'
      }
      bodyClassName="p-4"
    >
      <div className="flex min-h-full flex-col gap-4">
        <label className="flex min-h-[12rem] flex-1 flex-col rounded-[1.35rem] border border-cyan-300/12 bg-black/40 px-4 py-4">
          <span className="font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/70">Primary Prompt</span>
          <textarea
            ref={textareaRef}
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            placeholder="Type the instruction that should drive the next execution..."
            rows={1}
            className="mt-4 min-h-[8rem] flex-1 resize-none overflow-y-auto border-0 bg-transparent text-sm leading-7 text-cyan-50/88 outline-none placeholder:text-cyan-300/38"
          />
        </label>

        <section className="rounded-[1.2rem] border border-cyan-300/10 bg-black/34 p-4">
          <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Armed Target</div>
          <div className="mt-2 text-sm text-cyan-50/82">{selectedOption?.label ?? 'No executable target available'}</div>
          <div className="mt-2 text-[0.72rem] leading-5 text-cyan-100/62">
            {selectedOption?.description ?? 'Select a blueprint or rule target from the command station to arm execution.'}
          </div>
        </section>

        <section className="rounded-[1.2rem] border border-cyan-300/10 bg-black/34 p-4">
          <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Advanced Parameters</div>
          <div className="mt-3 min-h-[5.5rem] rounded-2xl border border-dashed border-cyan-300/12 bg-slate-950/48" />
        </section>
      </div>
    </HudWindow>
  )
}
