import { useMemo, type RefObject } from 'react'

import {
  selectIsSafeBudgetBreached,
  selectIsSystemRamHigh,
  selectIsWatchdogEmergency,
  selectRamUsageRatio,
  selectVramUsageRatio,
  useHudStore,
  useOverlayStore,
} from '../../store/matrixStore'
import type { SystemEvent } from '../../types/bridge'
import { HudWindow } from './HudWindow'

type TelemetryPanelId = 'hardware' | 'signals'

function joinClasses(...classNames: Array<string | false | null | undefined>): string {
  return classNames.filter(Boolean).join(' ')
}

function formatGb(valueMb: number): string {
  return `${(Math.max(0, valueMb) / 1024).toFixed(1)} GB`
}

function formatPercent(value: number): string {
  return `${Math.round(Math.max(0, value) * 100)}%`
}

function formatEventClock(timestamp: number | null | undefined): string {
  const numericTimestamp = Number(timestamp)
  if (!Number.isFinite(numericTimestamp) || numericTimestamp <= 0) {
    return '--:--:--'
  }

  const milliseconds = numericTimestamp > 1_000_000_000_000 ? numericTimestamp : numericTimestamp * 1000
  return new Date(milliseconds).toLocaleTimeString([], {
    hour12: false,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

function formatEventTitle(eventType: string): string {
  const titles: Record<string, string> = {
    'glm.wddm.sampled': 'Watchdog Sample',
    'VRAM_ARBITER_ALERT': 'VRAM Arbiter Alert',
    'orchestration.wddm.reflex': 'Watchdog Reflex',
  }

  return titles[eventType] ?? eventType.replaceAll(/[._]+/g, ' ')
}

function humanizeStateLabel(value: string): string {
  return value.replaceAll(/[._-]+/g, ' ').trim().toUpperCase()
}

function resolveEventBadge(event: SystemEvent): string {
  const payload = event.payload && typeof event.payload === 'object' && !Array.isArray(event.payload) ? event.payload : null
  const explicitLabel = [payload?.state, payload?.status, payload?.risk_name, payload?.reason]
    .find((value) => typeof value === 'string' && value.trim().length)

  if (typeof explicitLabel === 'string') {
    return humanizeStateLabel(explicitLabel)
  }

  if (event.event_type === 'glm.wddm.sampled') {
    return 'ONLINE'
  }
  if (event.event_type === 'VRAM_ARBITER_ALERT') {
    return 'ALERT'
  }
  if (event.event_type === 'orchestration.wddm.reflex') {
    return 'REFLEX'
  }

  return 'EVENT'
}

function eventBadgeTone(label: string): string {
  if (/(ALERT|DANGER|CRITICAL|EMERGENCY|OOM|FAILED)/.test(label)) {
    return 'border-rose-300/18 bg-rose-400/12 text-rose-50'
  }
  if (/(REFLEX|WATCHDOG|CONSTRAINED)/.test(label)) {
    return 'border-violet-300/18 bg-violet-400/12 text-violet-50'
  }
  if (/(ONLINE|STABLE|READY)/.test(label)) {
    return 'border-cyan-300/18 bg-cyan-400/12 text-cyan-50'
  }

  return 'border-cyan-300/12 bg-black/36 text-cyan-100/76'
}

function formatDetailValue(key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') {
    return ''
  }

  if (typeof value === 'number' && key.endsWith('_mb')) {
    return `${Math.round(value).toLocaleString()} MB`
  }

  return String(value)
}

function describeEvent(event: SystemEvent): { summary: string; details: string[] } {
  if (event.text_payload?.trim()) {
    return { summary: event.text_payload.trim(), details: [] }
  }

  const payload = event.payload && typeof event.payload === 'object' && !Array.isArray(event.payload) ? event.payload : null
  if (!payload) {
    return {
      summary: 'No structured payload was attached to this signal.',
      details: [],
    }
  }

  const priorityKeys = [
    'risk_name',
    'reason',
    'local_usage_mb',
    'shared_usage_mb',
    'usage_mb',
    'budget_mb',
    'non_jarvis_vram_mb',
    'threshold_mb',
  ]
  const details = priorityKeys
    .flatMap((key) => {
      const formattedValue = formatDetailValue(key, payload[key as keyof typeof payload])
      return formattedValue ? [`${key.replaceAll(/_/g, ' ')} ${formattedValue}`] : []
    })
    .slice(0, 4)

  const summary =
    event.event_type === 'glm.wddm.sampled'
      ? 'Shared and local VRAM pressure sample received from the watchdog path.'
      : event.event_type === 'VRAM_ARBITER_ALERT'
        ? 'The arbiter crossed a defined VRAM pressure threshold.'
        : event.event_type === 'orchestration.wddm.reflex'
          ? 'The orchestration reflex loop reported a new watchdog state.'
          : 'System signal received.'

  return { summary, details }
}

function DockPill({
  label,
  value,
  accent,
  onClick,
}: {
  label: string
  value: string
  accent: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex items-center gap-3 rounded-full border border-cyan-300/14 bg-slate-950/78 px-4 py-2 text-left backdrop-blur-xl transition hover:border-cyan-300/32 hover:bg-cyan-400/8"
    >
      <span className={`h-2.5 w-2.5 rounded-full ${accent}`} />
      <span className="font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/72">{label}</span>
      <span className="text-sm font-semibold text-cyan-50">{value}</span>
    </button>
  )
}

function EnvelopeCard({
  title,
  eyebrow,
  valueLabel,
  ratio,
  markerRatio,
  markers,
  tone,
  footer,
}: {
  title: string
  eyebrow: string
  valueLabel: string
  ratio: number
  markerRatio?: number
  markers?: string[]
  tone: string
  footer: string
}) {
  return (
    <section className="rounded-[1.4rem] border border-cyan-300/12 bg-black/55 p-4">
      <div className="font-mono text-[0.62rem] uppercase tracking-[0.32em] text-cyan-300/68">{eyebrow}</div>
      <div className="mt-1.5 flex items-end justify-between gap-3">
        <div className="text-sm font-semibold text-cyan-50">{title}</div>
        <div className="text-sm text-cyan-100/74">{valueLabel}</div>
      </div>
      <div className="relative mt-2.5 h-3 overflow-hidden rounded-full border border-cyan-300/10 bg-slate-950/88">
        {markerRatio !== undefined && (
          <div className="absolute inset-y-0 z-10 w-px bg-cyan-100/70" style={{ left: `${Math.max(0, Math.min(100, markerRatio * 100))}%` }} />
        )}
        <div className={`h-full rounded-full ${tone}`} style={{ width: `${Math.max(4, Math.min(100, ratio * 100))}%` }} />
      </div>
      {markers?.length ? (
        <div className="mt-2 flex flex-wrap gap-2">
          {markers.map((marker) => (
            <div key={marker} className="rounded-full border border-cyan-300/10 bg-slate-950/74 px-2.5 py-1 font-mono text-[0.58rem] uppercase tracking-[0.18em] text-cyan-100/62">
              {marker}
            </div>
          ))}
        </div>
      ) : null}
      <div className="mt-2 text-[0.7rem] uppercase tracking-[0.2em] text-cyan-300/62">{footer}</div>
    </section>
  )
}

function SignalCard({ emergency }: { emergency: boolean }) {
  const hardware = useOverlayStore((state) => state.hardware)
  const systemEvents = useOverlayStore((state) => state.systemEvents)
  const recentEvents = useMemo(() => systemEvents.slice(-4).reverse(), [systemEvents])

  return (
    <section
      className={[
        'rounded-[1.4rem] border p-4 transition',
        emergency ? 'border-rose-300/26 bg-rose-400/12' : 'border-cyan-300/12 bg-black/55',
      ].join(' ')}
    >
      <div className="font-mono text-[0.62rem] uppercase tracking-[0.32em] text-cyan-300/68">Watchdog Reflex</div>
      <div className="mt-2 flex items-center justify-between gap-3">
        <div className="text-sm font-semibold text-cyan-50">{emergency ? 'Emergency offload active' : 'Hardware envelope stable'}</div>
        <div className="text-sm text-cyan-100/76">
          {formatGb(hardware.nonJarvisVramMb)} / {formatGb(hardware.watchdogThresholdMb)}
        </div>
      </div>
      <div className="mt-3 text-sm leading-6 text-cyan-100/72">
        {emergency ? 'External VRAM pressure crossed the WDDM reflex threshold. BEST_EFFORT diffusion weights are expected to move to host memory.' : 'The 2 GB non-Jarvis VRAM reflex threshold is being monitored continuously.'}
      </div>
      <div className="mt-4 space-y-2">
        {recentEvents.length ? (
          recentEvents.map((event) => {
            const badge = resolveEventBadge(event)
            const { summary, details } = describeEvent(event)

            return (
              <div key={`${event.event_type}:${event.id}`} className="rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2 text-[0.72rem] leading-5 text-cyan-100/72">
                <div className="flex items-center justify-between gap-3">
                  <div className="font-mono uppercase tracking-[0.18em] text-cyan-300/62">{formatEventTitle(event.event_type)}</div>
                  <div className="flex items-center gap-2">
                    <span className={`rounded-full border px-2.5 py-1 font-mono text-[0.56rem] uppercase tracking-[0.18em] ${eventBadgeTone(badge)}`}>
                      {badge}
                    </span>
                    <span className="font-mono text-[0.58rem] uppercase tracking-[0.18em] text-cyan-100/42">
                      {formatEventClock(event.timestamp)}
                    </span>
                  </div>
                </div>
                <div className="mt-2 text-[0.74rem] leading-5 text-cyan-100/74">{summary}</div>
                {details.length ? (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {details.map((detail) => (
                      <div key={detail} className="rounded-full border border-cyan-300/10 bg-black/30 px-2.5 py-1 font-mono text-[0.56rem] uppercase tracking-[0.16em] text-cyan-100/60">
                        {detail}
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            )
          })
        ) : (
          <div className="rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2 text-[0.72rem] leading-5 text-cyan-100/68">
            No recent watchdog or system signals have been streamed.
          </div>
        )}
      </div>
    </section>
  )
}

function SignalsPanel() {
  const emotionalState = useOverlayStore((state) => state.emotionalState)
  const entries = Object.entries(emotionalState).slice(0, 6)

  return (
    <section className="rounded-[1.4rem] border border-cyan-300/12 bg-black/55 p-4">
      <div className="font-mono text-[0.62rem] uppercase tracking-[0.32em] text-cyan-300/68">Agent Signals</div>
      <div className="mt-4 space-y-2">
        {entries.length ? (
          entries.map(([label, value]) => (
            <div key={label} className="flex items-center justify-between gap-4 rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2">
              <div className="font-mono text-[0.65rem] uppercase tracking-[0.22em] text-cyan-300/62">{label}</div>
              <div className="text-sm text-cyan-100/76">{String(value)}</div>
            </div>
          ))
        ) : (
          <div className="rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2 text-sm text-cyan-100/68">
            No affective state transitions have been streamed yet.
          </div>
        )}
      </div>
    </section>
  )
}

export function TelemetryQuickPills({ className }: { className?: string }) {
  const isSafeBudgetBreached = useOverlayStore(selectIsSafeBudgetBreached)
  const isSystemRamHigh = useOverlayStore(selectIsSystemRamHigh)
  const isWatchdogEmergency = useOverlayStore(selectIsWatchdogEmergency)
  const vramRatio = useOverlayStore(selectVramUsageRatio)
  const ramRatio = useOverlayStore(selectRamUsageRatio)
  const setActivePanel = useOverlayStore((state) => state.setActivePanel)
  const bringToFront = useHudStore((state) => state.bringToFront)
  const setOpen = useHudStore((state) => state.setOpen)
  const setMinimized = useHudStore((state) => state.setMinimized)

  const openTelemetryPanel = (panel: TelemetryPanelId) => {
    setActivePanel(panel)
    setOpen('telemetry', true)
    setMinimized('telemetry', false)
    bringToFront('telemetry')
  }

  return (
    <div className={joinClasses('flex flex-wrap gap-2', className)}>
      <DockPill
        label="VRAM"
        value={isWatchdogEmergency ? 'Reflex' : isSafeBudgetBreached ? 'Budget' : formatPercent(vramRatio)}
        accent={isWatchdogEmergency ? 'bg-rose-300' : isSafeBudgetBreached ? 'bg-violet-300' : 'bg-cyan-300'}
        onClick={() => openTelemetryPanel('hardware')}
      />
      <DockPill
        label="RAM"
        value={isSystemRamHigh ? 'High' : formatPercent(ramRatio)}
        accent={isSystemRamHigh ? 'bg-amber-200' : 'bg-cyan-200'}
        onClick={() => openTelemetryPanel('hardware')}
      />
      <DockPill
        label="Reflex"
        value={isWatchdogEmergency ? 'Emergency' : 'Stable'}
        accent={isWatchdogEmergency ? 'bg-rose-300' : 'bg-violet-300'}
        onClick={() => openTelemetryPanel('signals')}
      />
    </div>
  )
}

type TelemetryDockProps = {
  workspaceRef: RefObject<HTMLDivElement | null>
}

export function TelemetryDock({ workspaceRef }: TelemetryDockProps) {
  const hardware = useOverlayStore((state) => state.hardware)
  const activePanel = useOverlayStore((state) => state.activePanel)
  const setActivePanel = useOverlayStore((state) => state.setActivePanel)
  const isSafeBudgetBreached = useOverlayStore(selectIsSafeBudgetBreached)
  const isSystemRamHigh = useOverlayStore(selectIsSystemRamHigh)
  const isWatchdogEmergency = useOverlayStore(selectIsWatchdogEmergency)
  const vramRatio = useOverlayStore(selectVramUsageRatio)
  const ramRatio = useOverlayStore(selectRamUsageRatio)
  const bringToFront = useHudStore((state) => state.bringToFront)
  const isCompactMode = useHudStore((state) => state.isCompactMode)
  const setOpen = useHudStore((state) => state.setOpen)
  const setMinimized = useHudStore((state) => state.setMinimized)

  const telemetryTabs = (['hardware', 'signals'] as const).map((panel) => (
    <button
      key={panel}
      type="button"
      data-no-drag="true"
      onClick={() => setActivePanel(panel)}
      className={[
        'rounded-full border px-3 py-1.5 font-mono text-[0.62rem] uppercase tracking-[0.24em] transition',
        activePanel === panel ? 'border-cyan-300/30 bg-cyan-400/10 text-cyan-50' : 'border-cyan-300/12 bg-black/30 text-cyan-200/70',
      ].join(' ')}
    >
      {panel}
    </button>
  ))

  return (
    <>
      {!isCompactMode ? (
        <aside className="pointer-events-none absolute right-4 top-[5.75rem] z-30 flex w-[22rem] flex-col items-end gap-3 lg:right-6 lg:top-24">
          <TelemetryQuickPills className="pointer-events-auto justify-end" />
        </aside>
      ) : null}

      <HudWindow
        panelId="telemetry"
        workspaceRef={workspaceRef}
        eyebrow="Telemetry Dock"
        title="9950X / RTX 5070 envelope"
        subtitle={activePanel === 'signals' ? 'Watchdog reflexes and agent signals' : 'Live VRAM and host memory envelope'}
        headerActions={telemetryTabs}
        bodyClassName="gap-3 p-4"
      >
        <EnvelopeCard
          title="RTX 5070 Local VRAM"
          eyebrow="12 GB Ceiling"
          valueLabel={`${formatGb(hardware.gpuVramUsedMb)} / ${formatGb(hardware.gpuVramTotalMb)}`}
          ratio={vramRatio}
          markerRatio={hardware.gpuSafeBudgetMb / Math.max(1, hardware.gpuVramTotalMb)}
          markers={['12.0 GB ceiling', '11.2 GB safe budget']}
          tone={isWatchdogEmergency ? 'bg-[linear-gradient(90deg,rgba(251,113,133,0.85),rgba(168,85,247,0.82))]' : 'bg-[linear-gradient(90deg,rgba(34,211,238,0.82),rgba(167,139,250,0.76))]'}
          footer={`Safe budget ${formatGb(hardware.gpuSafeBudgetMb)} | local ceiling ${formatGb(hardware.gpuVramTotalMb)} | shared spill ${formatGb(hardware.gpuSharedUsedMb)}`}
        />
        <EnvelopeCard
          title="Ryzen 9 9950X System RAM"
          eyebrow="64 GB Host Envelope"
          valueLabel={`${formatGb(hardware.systemRamUsedMb)} / ${formatGb(hardware.systemRamTotalMb)}`}
          ratio={ramRatio}
          markers={['64.0 GB system envelope']}
          tone="bg-[linear-gradient(90deg,rgba(34,211,238,0.76),rgba(125,211,252,0.72))]"
          footer={`CCD0 ${hardware.cpuCcd0Avg.toFixed(1)}% | CCD1 ${hardware.cpuCcd1Avg.toFixed(1)}% | ${isSystemRamHigh ? 'High RAM pressure' : 'Within RAM envelope'}`}
        />
        <SignalCard emergency={isWatchdogEmergency} />
        {activePanel === 'signals' && <SignalsPanel />}
      </HudWindow>
    </>
  )
}
