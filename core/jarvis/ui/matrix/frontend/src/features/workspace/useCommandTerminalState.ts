import { useMemo } from 'react'

import { buildBlueprintSubmissionCommand, buildRuleTriggerCommand } from './dispatchExecution'
import { selectActiveProjection, useCanvasStore, useExecutionStore, useTransportStore } from '../../store/matrixStore'
import type { BridgeRuleTarget } from '../../types/bridge'
import type { ExecutionProjection } from '../../types/bridge'

const EMPTY_NODE_OVERRIDES: Record<string, { x: number; y: number }> = {}
const EMPTY_SIZE_OVERRIDES: Record<string, { width: number; height: number }> = {}
const EMPTY_EDGE_OVERRIDES: Record<
  string,
  {
    id: string
    source: string
    target: string
    sourceHandle?: string
    targetHandle?: string
  }
> = {}

export type CommandTargetOption =
  | {
      id: 'canvas-blueprint'
      kind: 'canvas_blueprint'
      label: string
      description: string
    }
  | {
      id: `rule:${string}`
      kind: 'rule'
      label: string
      description: string
      ruleTarget: BridgeRuleTarget
    }

type CommandTerminalStatusTone = 'ready' | 'warning' | 'error'

function describeProjection(projectionLabel: string, status: string): string {
  return `${projectionLabel} | ${status || 'idle'}`
}

function describeProjectionFamily(projection: ExecutionProjection): string {
  return `${projection.title} | ${projection.status} | ${projection.family}`
}

export function useCommandTerminalState() {
  const prompt = useTransportStore((state) => state.commandTerminal.prompt)
  const selectedTargetId = useTransportStore((state) => state.commandTerminal.selectedTargetId)
  const dispatchState = useTransportStore((state) => state.commandTerminal.dispatchState)
  const lastError = useTransportStore((state) => state.commandTerminal.lastError)
  const pendingExecution = useTransportStore((state) => state.commandTerminal.pendingExecution)
  const uiSessionId = useTransportStore((state) => state.uiSessionId)
  const heartbeatKey = useTransportStore((state) => state.heartbeatKey)
  const availableRuleTargets = useTransportStore((state) => state.availableRuleTargets)
  const enqueueCommand = useTransportStore((state) => state.enqueueCommand)
  const setCommandPrompt = useTransportStore((state) => state.setCommandPrompt)
  const setCommandTargetId = useTransportStore((state) => state.setCommandTargetId)
  const beginTerminalDispatch = useTransportStore((state) => state.beginTerminalDispatch)
  const clearTerminalError = useTransportStore((state) => state.clearTerminalError)

  const activeProjection = useCanvasStore(selectActiveProjection)
  const projections = useCanvasStore((state) => state.projections)
  const orderedProjectionIds = useCanvasStore((state) => state.orderedProjectionIds)
  const selectedProjectionId = useCanvasStore((state) => state.selectedProjectionId)
  const nodePositionOverrides = useCanvasStore(
    (state) => state.nodePositionOverrides[selectedProjectionId] ?? EMPTY_NODE_OVERRIDES,
  )
  const nodeSizeOverrides = useCanvasStore(
    (state) => state.nodeSizeOverrides[selectedProjectionId] ?? EMPTY_SIZE_OVERRIDES,
  )
  const manualEdgeOverrides = useCanvasStore(
    (state) => state.manualEdgeOverrides[selectedProjectionId] ?? EMPTY_EDGE_OVERRIDES,
  )
  const selectProjection = useCanvasStore((state) => state.selectProjection)
  const clearSelectedNode = useCanvasStore((state) => state.clearSelectedNode)
  const execution = useExecutionStore((state) =>
    activeProjection?.executionId ? state.pipelineExecutions[activeProjection.executionId] : undefined,
  )

  const projectionOptions = useMemo(
    () => orderedProjectionIds.map((projectionId) => projections[projectionId]).filter(Boolean),
    [orderedProjectionIds, projections],
  )

  const resolvedSelectedProjectionId = useMemo(() => {
    if (selectedProjectionId && projections[selectedProjectionId]) {
      return selectedProjectionId
    }
    return projectionOptions[0]?.projectionId ?? ''
  }, [projectionOptions, projections, selectedProjectionId])

  const selectedProjection = useMemo(
    () => projectionOptions.find((projection) => projection.projectionId === resolvedSelectedProjectionId) ?? projectionOptions[0],
    [projectionOptions, resolvedSelectedProjectionId],
  )

  const options = useMemo<CommandTargetOption[]>(() => {
    const nextOptions: CommandTargetOption[] = []
    if (activeProjection?.family === 'pipeline' && execution) {
      nextOptions.push({
        id: 'canvas-blueprint',
        kind: 'canvas_blueprint',
        label: 'Selected Canvas Blueprint',
        description: describeProjection(activeProjection.title, activeProjection.status),
      })
    } else if (pendingExecution && selectedProjectionId === pendingExecution.projectionId) {
      nextOptions.push({
        id: 'canvas-blueprint',
        kind: 'canvas_blueprint',
        label: 'Selected Canvas Blueprint',
        description: 'Awaiting execution projection bootstrap...',
      })
    }

    nextOptions.push(
      ...availableRuleTargets.map((ruleTarget) => ({
        id: `rule:${ruleTarget.rule_id}` as const,
        kind: 'rule' as const,
        label: ruleTarget.title,
        description: ruleTarget.description,
        ruleTarget,
      })),
    )

    return nextOptions
  }, [activeProjection, availableRuleTargets, execution, pendingExecution, selectedProjectionId])

  const resolvedSelectedTargetId = useMemo(() => {
    if (!options.length) {
      return ''
    }

    if (options.some((option) => option.id === selectedTargetId)) {
      return selectedTargetId
    }

    if (
      selectedTargetId === 'canvas-blueprint' &&
      pendingExecution &&
      selectedProjectionId === pendingExecution.projectionId
    ) {
      return selectedTargetId
    }

    return options[0]?.id ?? ''
  }, [options, pendingExecution, selectedProjectionId, selectedTargetId])

  const selectedOption = options.find((option) => option.id === resolvedSelectedTargetId) ?? options[0]

  const blueprintValidation = useMemo(
    () =>
      selectedOption?.kind === 'canvas_blueprint'
        ? buildBlueprintSubmissionCommand({
            prompt,
            projection: activeProjection,
            execution,
            uiSessionId,
            heartbeatKey,
            positionOverrides: nodePositionOverrides,
            sizeOverrides: nodeSizeOverrides,
            manualEdgeOverrides,
          })
        : null,
    [
      activeProjection,
      execution,
      heartbeatKey,
      manualEdgeOverrides,
      nodePositionOverrides,
      nodeSizeOverrides,
      prompt,
      selectedOption?.kind,
      uiSessionId,
    ],
  )

  const disabledReason =
    dispatchState === 'deploying'
      ? 'Execution command is already deploying.'
      : !selectedOption
        ? 'Select a pipeline target to activate the command center.'
        : selectedOption.kind === 'canvas_blueprint' && !activeProjection && pendingExecution
          ? 'Awaiting execution projection bootstrap.'
          : selectedOption.kind === 'canvas_blueprint'
            ? blueprintValidation && !blueprintValidation.ok
              ? blueprintValidation.error
              : ''
            : ''

  const statusText =
    lastError || disabledReason || (selectedOption ? selectedOption.description : 'Awaiting target selection.')
  const statusTone: CommandTerminalStatusTone = lastError ? 'error' : disabledReason ? 'warning' : 'ready'

  return {
    prompt,
    dispatchState,
    options,
    projectionOptions,
    selectedOption,
    selectedProjection,
    resolvedSelectedTargetId,
    resolvedSelectedProjectionId,
    statusText,
    statusTone,
    isExecuteDisabled: dispatchState === 'deploying' || Boolean(disabledReason),
    setPrompt: (nextPrompt: string) => {
      setCommandPrompt(nextPrompt)
      clearTerminalError()
    },
    setTargetId: (nextTargetId: string) => {
      setCommandTargetId(nextTargetId)
      clearTerminalError()
    },
    setProjectionId: (nextProjectionId: string) => {
      selectProjection(nextProjectionId)
      clearSelectedNode()
      clearTerminalError()
    },
    selectedProjectionLabel: selectedProjection ? describeProjectionFamily(selectedProjection) : 'Awaiting execution view.',
    execute: () => {
      if (!selectedOption) {
        return
      }

      if (selectedOption.kind === 'rule') {
        const ruleResult = buildRuleTriggerCommand(prompt, selectedOption.ruleTarget)
        if (!ruleResult.ok) {
          return
        }
        beginTerminalDispatch(ruleResult.command.command_id, 'rule', null)
        enqueueCommand(ruleResult.command, ruleResult.meta)
        return
      }

      const blueprintResult = buildBlueprintSubmissionCommand({
        prompt,
        projection: activeProjection,
        execution,
        uiSessionId,
        heartbeatKey,
        positionOverrides: nodePositionOverrides,
        sizeOverrides: nodeSizeOverrides,
        manualEdgeOverrides,
      })
      if (!blueprintResult.ok) {
        return
      }

      beginTerminalDispatch(blueprintResult.command.command_id, 'canvas_blueprint', {
        executionId: blueprintResult.command.execution_id,
        projectionId: blueprintResult.focusProjectionId,
        entryNodeIds: blueprintResult.meta.entryNodeIds ?? [],
      })
      enqueueCommand(blueprintResult.command, blueprintResult.meta)
      clearSelectedNode()
      selectProjection(blueprintResult.focusProjectionId)
    },
  }
}
