import { selectIsWatchdogEmergency, useCanvasStore, useOverlayStore } from '../../store/matrixStore'
import type { LaneKey } from '../../types/bridge'

const LANE_HALO: Record<LaneKey, string> = {
  creative_development: 'from-cyan-400/18 via-cyan-300/8 to-transparent',
  writing_lore: 'from-cyan-300/12 via-violet-400/10 to-transparent',
  visual_idle: 'from-violet-400/16 via-cyan-300/6 to-transparent',
  hardware_reflex: 'from-rose-400/14 via-violet-400/10 to-transparent',
  system_manual: 'from-cyan-200/10 via-cyan-300/6 to-transparent',
}

export function CanvasBackdrop() {
  const activeProjection = useCanvasStore((state) =>
    state.selectedProjectionId ? state.projections[state.selectedProjectionId] : undefined,
  )
  const layoutStatus = useCanvasStore((state) => state.layoutStatus)
  const isWatchdogEmergency = useOverlayStore(selectIsWatchdogEmergency)

  return (
    <>
      <div className="pointer-events-none absolute inset-0 bg-black" />
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(34,211,238,0.12),transparent_24%),radial-gradient(circle_at_bottom_right,rgba(15,23,42,0.68),transparent_35%)]" />
      <div className="pointer-events-none absolute inset-0 bg-[linear-gradient(to_right,rgba(34,211,238,0.06)_1px,transparent_1px),linear-gradient(to_bottom,rgba(34,211,238,0.05)_1px,transparent_1px)] bg-[size:3rem_3rem]" />
      <div
        className={[
          'pointer-events-none absolute inset-x-[18%] top-[10%] h-[24rem] rounded-full blur-3xl',
          'bg-[linear-gradient(135deg,var(--tw-gradient-stops))]',
          activeProjection ? LANE_HALO[activeProjection.laneKey] : 'from-cyan-400/10 via-transparent to-transparent',
          isWatchdogEmergency ? 'opacity-80' : 'opacity-60',
        ].join(' ')}
      />
      <div className="pointer-events-none absolute inset-x-0 top-0 h-32 bg-[linear-gradient(180deg,rgba(2,6,23,0.75),transparent)]" />
      {layoutStatus !== 'ready' && (
        <div className="pointer-events-none absolute right-6 top-6 rounded-full border border-cyan-300/16 bg-slate-950/72 px-4 py-2 font-mono text-[0.65rem] uppercase tracking-[0.28em] text-cyan-200/72 backdrop-blur-xl">
          {layoutStatus === 'pending' ? 'Reflowing graph shell' : 'Layout fallback engaged'}
        </div>
      )}
    </>
  )
}
