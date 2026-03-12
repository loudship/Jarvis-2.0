import {
  selectIsReconnecting,
  selectIsSafeBudgetBreached,
  selectIsSystemRamHigh,
  selectIsWatchdogEmergency,
  selectRamUsageRatio,
  selectVramUsageRatio,
  useOverlayStore,
  useTransportStore,
} from '../../store/matrixStore'
import { DockPill, EnvelopeCard, SignalCard, SignalsPanel, formatGb, formatPercent } from './TelemetryDockPanels'

export function TelemetryDock() {
  const hardware = useOverlayStore((state) => state.hardware)
  const dockExpanded = useOverlayStore((state) => state.dockExpanded)
  const activePanel = useOverlayStore((state) => state.activePanel)
  const setDockExpanded = useOverlayStore((state) => state.setDockExpanded)
  const setActivePanel = useOverlayStore((state) => state.setActivePanel)
  const isSafeBudgetBreached = useOverlayStore(selectIsSafeBudgetBreached)
  const isSystemRamHigh = useOverlayStore(selectIsSystemRamHigh)
  const isWatchdogEmergency = useOverlayStore(selectIsWatchdogEmergency)
  const isReconnecting = useTransportStore(selectIsReconnecting)
  const vramRatio = useOverlayStore(selectVramUsageRatio)
  const ramRatio = useOverlayStore(selectRamUsageRatio)

  return (
    <aside className="pointer-events-none absolute right-4 top-4 z-30 flex w-[22rem] flex-col items-end gap-2">
      <div className="pointer-events-auto flex flex-wrap justify-end gap-2">
        <DockPill
          label="VRAM"
          value={isWatchdogEmergency ? 'Reflex' : isSafeBudgetBreached ? 'Budget' : formatPercent(vramRatio)}
          accent={isWatchdogEmergency ? 'bg-rose-300' : isSafeBudgetBreached ? 'bg-violet-300' : 'bg-cyan-300'}
          onClick={() => {
            setActivePanel('hardware')
            setDockExpanded(true)
          }}
        />
        <DockPill
          label="RAM"
          value={isSystemRamHigh ? 'High' : formatPercent(ramRatio)}
          accent={isSystemRamHigh ? 'bg-amber-200' : 'bg-cyan-200'}
          onClick={() => {
            setActivePanel('hardware')
            setDockExpanded(true)
          }}
        />
        <DockPill
          label="Reflex"
          value={isWatchdogEmergency ? 'Emergency' : 'Stable'}
          accent={isWatchdogEmergency ? 'bg-rose-300' : 'bg-violet-300'}
          onClick={() => {
            setActivePanel('signals')
            setDockExpanded(true)
          }}
        />
      </div>

      <div
        className={[
          'pointer-events-none font-mono text-[0.58rem] uppercase tracking-[0.28em] text-violet-200/0 transform-gpu transition-opacity duration-200 ease-out',
          isReconnecting ? 'opacity-100 text-violet-200/72' : 'opacity-0',
        ].join(' ')}
      >
        Reconnecting...
      </div>

      {dockExpanded && (
        <div className="pointer-events-auto w-full rounded-[1.6rem] border border-cyan-300/14 bg-[linear-gradient(180deg,rgba(2,6,23,0.92),rgba(2,12,18,0.88))] p-4 backdrop-blur-2xl">
          <div className="mb-4 flex items-center justify-between gap-3">
            <div>
              <div className="font-mono text-[0.62rem] uppercase tracking-[0.34em] text-cyan-300/72">Telemetry Dock</div>
              <div className="mt-1 text-sm font-semibold text-cyan-50">9950X / RTX 5070 envelope</div>
            </div>
            <div className="flex items-center gap-2">
              {(['hardware', 'signals'] as const).map((panel) => (
                <button
                  key={panel}
                  type="button"
                  onClick={() => setActivePanel(panel)}
                  className={[
                    'rounded-full border px-3 py-1.5 font-mono text-[0.62rem] uppercase tracking-[0.24em] transition-colors duration-200 ease-out',
                    activePanel === panel ? 'border-cyan-300/30 bg-cyan-400/10 text-cyan-50' : 'border-cyan-300/12 bg-black/30 text-cyan-200/70',
                  ].join(' ')}
                >
                  {panel}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setDockExpanded(false)}
                className="rounded-full border border-cyan-300/12 bg-black/30 px-3 py-1.5 font-mono text-[0.62rem] uppercase tracking-[0.24em] text-cyan-200/70 transition-colors duration-200 ease-out hover:border-cyan-300/28 hover:bg-cyan-400/8"
              >
                Collapse
              </button>
            </div>
          </div>

          <div className="space-y-3">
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
            <SignalCard />
            {activePanel === 'signals' ? <SignalsPanel /> : null}
          </div>
        </div>
      )}
    </aside>
  )
}
