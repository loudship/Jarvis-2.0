import { useMemo } from 'react'

import {
  buildBlueprintSubmissionCommand,
  buildRuleTriggerCommand,
  buildUpdateBlueprintCommand,
} from './dispatchExecution'
import { selectActiveProjection, useCanvasStore, useTransportStore } from '../../store/matrixStore'
import type { BridgeRuleTarget } from '../../types/bridge'
import type { ExecutionProjection } from '../../types/bridge'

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
  const selectProjection = useCanvasStore((state) => state.selectProjection)
  const clearSelectedNode = useCanvasStore((state) => state.clearSelectedNode)
  const getSelectedDraftBlueprint = useCanvasStore((state) => state.getSelectedDraftBlueprint)
  const computeSelectedBlueprintDelta = useCanvasStore((state) => state.computeSelectedBlueprintDelta)
  const isSelectedBlueprintDirty = useCanvasStore((state) => state.isSelectedBlueprintDirty)
  const requestProjectionLayout = useCanvasStore((state) => state.requestProjectionLayout)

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

  const selectedDraftBlueprint = useMemo(() => getSelectedDraftBlueprint(), [getSelectedDraftBlueprint, selectedProjectionId])
  const selectedBlueprintDelta = useMemo(
    () => computeSelectedBlueprintDelta(),
    [computeSelectedBlueprintDelta, selectedProjectionId],
  )
  const isBlueprintDirty = useMemo(
    () => isSelectedBlueprintDirty(),
    [isSelectedBlueprintDirty, selectedProjectionId],
  )

  const options = useMemo<CommandTargetOption[]>(() => {
    const nextOptions: CommandTargetOption[] = []
    if (activeProjection?.family === 'pipeline' && selectedDraftBlueprint) {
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
  }, [activeProjection, availableRuleTargets, pendingExecution, selectedDraftBlueprint, selectedProjectionId])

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
            blueprint: selectedDraftBlueprint,
            sourceExecutionId: activeProjection?.executionId ?? '',
            uiSessionId,
            heartbeatKey,
          })
        : null,
    [activeProjection, heartbeatKey, prompt, selectedDraftBlueprint, selectedOption?.kind, uiSessionId],
  )

  const saveValidation = useMemo(
    () =>
      selectedBlueprintDelta
        ? buildUpdateBlueprintCommand({
            graphId: selectedBlueprintDelta.graphId,
            sourceExecutionId: selectedBlueprintDelta.sourceExecutionId,
            uiSessionId,
            deltaManifest: selectedBlueprintDelta.deltaManifest,
          })
        : null,
    [selectedBlueprintDelta, uiSessionId],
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
    lastError ||
    disabledReason ||
    (isBlueprintDirty ? 'Draft graph changes are staged locally and ready to sync.' : '') ||
    (selectedOption ? selectedOption.description : 'Awaiting target selection.')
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
    isSaveDisabled:
      dispatchState === 'deploying' || !selectedBlueprintDelta || !saveValidation?.ok || !isBlueprintDirty,
    isTidyDisabled: !selectedProjection || selectedProjection.family !== 'pipeline',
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
    saveLayout: () => {
      if (!saveValidation?.ok) {
        return
      }
      beginTerminalDispatch(saveValidation.command.command_id, 'canvas_blueprint', null)
      enqueueCommand(saveValidation.command, saveValidation.meta)
    },
    tidyLayout: () => {
      if (!selectedProjection || selectedProjection.family !== 'pipeline') {
        return
      }
      requestProjectionLayout(selectedProjection.projectionId)
    },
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
        blueprint: selectedDraftBlueprint,
        sourceExecutionId: activeProjection?.executionId ?? '',
        uiSessionId,
        heartbeatKey,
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
