import {
  createContext,
  useContext,
  useEffect,
  useSyncExternalStore,
  type ReactNode,
} from 'react'

/* eslint-disable react-refresh/only-export-components -- this file intentionally exports the rack context hooks beside its provider */

import type {
  GateCommitPayload,
  JsonValue,
  SymphonyIntervention,
  SymphonyLaunch,
  ThreadCatalogEntry,
  Ulid,
} from './protocol'
import { queueDecisionPayload, seedBatchDecisionPayload } from './approvalQueue'
import {
  subscribeRackEnvelopes,
  subscribeRackResize,
  type RackEnvelopeEvent,
  type RackResizeEvent,
} from './rackEvents'
import {
  RACK_BOUNDS,
  STRIP_RACK_BOUNDS,
  VITALS_RACK_BOUNDS,
  loadRackLayout,
  persistRackLayout,
  type RackBounds,
  type RackScope,
} from './rackLayout'
import { assertRackModuleTemplate, stageGridBounds } from './rackModuleTemplate'
import { visualizationUrl } from './visualization'
import { runRackAction } from './rackAction'
import { RequestFailure, responseFailure } from './requestFailure'
import {
  spatialSelectionIsVisible,
  type SpatialAddress,
  type SpatialSelectionContext,
} from './spatialSelection'
import type { AttunementTarget } from './attunement'
import { installedRackPlugins, type CustomRackModuleId, type CustomRackPlugin } from './rackPlugins'
import { attunedThreadSelection } from './frontDoor'
import {
  authoritativeProjectPath,
  canonicalProjectPath,
  knownProjectPaths,
} from './projectPath'
import { harnessClient } from './socket'
import {
  THREAD_CATALOG_STORAGE_KEY,
  useHarnessStore,
  type ConnectionStatus,
  type HarnessError,
  type MemoryPanelState,
  type OutboundImage,
  type ThreadState,
} from './store'

export type RackModuleId = CustomRackModuleId | 'header' | 'spend_strip' | 'threads' | 'conversation' | 'memory' | 'vitals' | 'palace_state' | 'context_bars' | 'gate' | 'thread_end' | 'palace_queue' | 'model_device' | 'memory_graph' | 'palace_nebula' | 'farm' | 'roots' | 'injection_console' | 'recipe' | 'jobs' | 'security' | 'profiler'
export type RackModuleSlot = 'header' | 'panel' | 'strip' | 'overlay'
export type RackMemoryPanelState = MemoryPanelState

export function isRackModuleId(value: unknown): value is RackModuleId {
  return installedRackPlugins.some((plugin) => plugin.id === value) || value === 'header' ||
    value === 'spend_strip' ||
    value === 'threads' ||
    value === 'conversation' ||
    value === 'memory' ||
    value === 'vitals' ||
    value === 'palace_state' ||
    value === 'context_bars' ||
    value === 'gate' ||
    value === 'thread_end' ||
    value === 'palace_queue' ||
    value === 'model_device' ||
    value === 'memory_graph' ||
    value === 'palace_nebula' ||
    value === 'farm' || value === 'roots' ||
    value === 'injection_console' ||
    value === 'recipe' || value === 'jobs' || value === 'security' || value === 'profiler'
}

export interface RackSnapshot {
  receiptRevision?: number
  preferenceScope?: string
  drafts: Record<string, string>
  catalog: ThreadCatalogEntry[]
  selectedThreadId: string | null
  currentProjectKey: string | null
  projectPaths: string[]
  threads: Record<string, ThreadState>
  connection: ConnectionStatus
  globalError: HarnessError | null
  attunement: AttunementTarget | null
}

export type RackAction =
  | { type: 'memory.correct'; injection_id: string; memory_id: string; signal: 'mid_thread_added' | 'mid_thread_removed' }
  | { type: 'jobs.save'; job_id?: string; definition: JsonValue; expected_revision: number; enabled: boolean; grants_confirmed?: boolean }
  | { type: 'jobs.run'; job_id: string; request?: { key: string; text: string } }
  | { type: 'jobs.stop'; run_id: string }
  | { type: 'jobs.deliver'; workflow: string; target: string; action: 'push' | 'promote' }
  | { type: 'policies.load' }
  | { type: 'models.load'; thread_id: string | null; subscriptions?: boolean }
  | { type: 'models.local'; url: string | null; model: string | null; when_offline: boolean }
  | { type: 'models.pin'; model: string; pinned: boolean }
  | { type: 'models.ban'; target: string; banned: boolean }
  | { type: 'policies.save'; role: string; policy: string }
  | { type: 'prompt.interject'; run_id: string; prompt: string }
  | { type: 'boundary.decide'; thread_id?: string; run_id: string; decision: 'allowed_once' | 'allowed_thread' | 'denied' }
  | { type: 'symphony.context'; symphony_id: string }
  | { type: 'symphony.memory'; symphony_id: string; worker_id: string; memory_id: string; added: boolean }
  | { type: 'spend.invoice'; amount_usd: string; invoice_date: string; invoice_id: string }
  | { type: 'spend.reconcile' }
  | { type: 'draft.update'; thread_id: string; draft: string }
  | { type: 'thread.create'; workspace_root: string; project_label?: string }
  | { type: 'thread.select'; thread_id: string }
  | { type: 't3.voice'; thread_id: string; text: string; message_id: string }
  | { type: 'thread.rename_project'; thread_id: string; project_label: string }
  | { type: 'thread.bind_workspace'; thread_id: string; workspace_root: string }
  | { type: 'project.select'; project_key: string }
  | { type: 'catalog.cleanup-fixtures' }
  | {
      type: 'prompt.submit'
      prompt: string
      image?: OutboundImage
      symphony?: SymphonyLaunch
      proposed_response?: { proposal_run_id: string }
    }
  | { type: 'symphony.intervene'; intervention: SymphonyIntervention }
  | { type: 'run.cancel'; run_id?: Ulid; thread_id?: string }
  | { type: 'thread.archive'; thread_id?: string }
  | { type: 'thread.rewind'; thread_id: string; prompt_id: string; scope: 'conversation' | 'files' | 'both' }
  | { type: 'thread.compactions'; thread_id: string }
  | { type: 'queue.load'; thread_id?: string; birthplace?: 'thread' | 'seed' | 'symphony' | 'curator' }
  | { type: 'curation.load' }
  | { type: 'local_copy.load' }
  | { type: 'local_copy.dismiss'; uid: string }
  | { type: 'seed.jump-start.load' }
  | { type: 'seed.upload'; batch_uid: string; source_name: string; markdown: string }
  | { type: 'queue.batch.decide'; batch_uid: string; decision: 'approve' | 'deny' }
  | { type: 'rack.scope.get'; module_id: RackModuleId; instance_id?: string }
  | { type: 'rack.scope.set'; module_id: RackModuleId; instance_id?: string; scope: RackScope }
  | { type: 'parameter.write'; thread_id: string; parameter_id: string; value: string | number | null }
  | { type: 'scorer.simulate'; injection_id?: string; base_version: string; values: JsonValue; slice_parameter_id: string; terrain_parameters?: [string, string] }
  | { type: 'compaction.backtest'; memory_size: number; preview: boolean }
  | { type: 'scorer.force'; event_uid: string; base_version: string; values: JsonValue; simulation_digest: string }
  | { type: 'scorer.retrain' }
  | { type: 'scorer.retrain.status'; job_id: string }
  | { type: 'scorer.audition'; injection_id: string; proposal_version: string }
  | { type: 'scorer.activate'; event_uid: string; version: string }
  | {
      type: 'queue.decide'
      item_uid: string
      decision: 'approve' | 'deny'
      approval_mode: 'explicit' | 'passive'
      actor_class: 'human' | 'passive'
      amended_body?: string
    }
  | { type: 'queue.feedback'; item_uid: string; feedback: string; actor_class: 'human' }
  | { type: 'gate.commit'; decision: GateCommitPayload; thread_id?: string }
  | { type: 'memory.refresh' }
  | { type: 'memory.add'; memory_id: string }
  | { type: 'memory.remove'; memory_id: string }
  | { type: 'memory.delete'; memory_id: string; expected_revision: number; reason?: 'no_longer_needed' | 'should_never_have_been_saved' }
  | { type: 'memory.restore'; memory_id: string; expected_revision: number }
  | {
      type: 'memory.edit'
      memory_id: string
      expected_revision: number
      body: string
    }
  | {
      type: 'memory.pin'
      memory_id: string
      expected_revision: number
      pin: boolean
    }

export type RackActionType = RackAction['type']

export interface RackModuleManifest {
  id: RackModuleId
  name: string
  version: '1.0.0'
  class: 'visualizer' | 'control'
  slot: RackModuleSlot
  streams: readonly string[]
  actions: readonly RackActionType[]
  bounds: RackBounds
  movable: boolean
  law_bound: boolean
  default_scope: RackScope
  bindings?: readonly string[]
}

export interface RackQueryRequest {
  visualization_module?: RackModuleId
  selected_memory?: boolean
  resource: 'catalog' | 'selected_thread' | 'memory_panel' | 'vitals' | 'spend_table' | 'context_window' | 'parameters' | 'memory_graph' | 'scorer_console' | 'recipe_graph' | 'tools' | 'visualization' | 'jobs' | 'targets' | 'overwhelm' | 'palace' | 'profile' | 'conversation_turns' | 'conversation_graph' | 'palace_heads'
  as_of?: string | null
  thread_id?: string
  thread_ids?: string[]
  proof?: { position: number; marks: Record<string, string | number | null>[] }
  /** profile: the run to open; the thread's newest run when absent. */
  run_id?: string
  /** visualization: digests of the directory trees the module already holds; those arrive without their nodes. */
  known?: string[]
}

export interface RackQueryResult {
  status: 'live' | 'historical_unavailable'
  as_of: string | null
  data: JsonValue | null
}

type RackSelectionValue = (
  | { kind: 'agent'; id: string; thread_id: string }
  | { kind: 'path'; id: string }
  | { kind: 'thread'; id: string }
  | { kind: 'project'; id: string }
  | { kind: 'memory'; id: string }
  | { kind: 'module'; id: RackModuleId }
  | { kind: 'spend_lane'; id: string; as_of: string | null }
  | { kind: 'recipe_node'; id: string }
)

export type RackSelection = (RackSelectionValue & { spatial?: SpatialAddress; as_of?: string | null; time_order?: boolean }) | null

export interface RackEventSurface {
  getSnapshot: () => RackSnapshot
  subscribeState: (listener: () => void) => () => void
  subscribe: (listener: (event: RackEnvelopeEvent) => void) => () => void
  subscribeResize: (listener: (event: RackResizeEvent) => void) => () => void
  dispatch: <Action extends RackAction>(action: Action) => Promise<RackActionResult<Action>>
}

export interface RackQuerySurface {
  query: (request: RackQueryRequest) => Promise<RackQueryResult>
}

export interface RackSelectionSurface {
  getSnapshot: () => RackSelection
  subscribe: (listener: () => void) => () => void
  select: (selection: RackSelection) => void
}

export interface RackPluginApi {
  manifest: RackModuleManifest
  events: RackEventSurface
  query: RackQuerySurface
  selection: RackSelectionSurface
}

export type RackActionResult<Action extends RackAction> =
  Action['type'] extends 'jobs.save' | 'jobs.run' | 'jobs.stop' | 'jobs.deliver' | 'scorer.retrain.status' | 'compaction.backtest'
    ? JsonValue
    : Action['type'] extends 'thread.create' | 'project.select'
    ? string
    : Action['type'] extends 'catalog.cleanup-fixtures'
      ? number
    : Action['type'] extends 'thread.select' | 'thread.rename_project' | 'thread.bind_workspace' | 'draft.update'
      ? void
      : Action['type'] extends 'policies.load' | 'policies.save' | 'models.load' | 'models.pin' | 'models.ban' | 'prompt.interject' | 'boundary.decide' | 'symphony.context' | 'symphony.memory' | 'spend.invoice' | 'spend.reconcile' | 'thread.archive' | 'thread.rewind' | 'thread.compactions' | 'queue.load' | 'curation.load' | 'local_copy.load' | 'local_copy.dismiss' | 'queue.decide' | 'queue.feedback' | 'seed.jump-start.load' | 'seed.upload' | 'queue.batch.decide' | 'parameter.write' | 'scorer.simulate' | 'scorer.force' | 'scorer.retrain' | 'scorer.audition' | 'scorer.activate'
        ? JsonValue
        : Action['type'] extends 'rack.scope.get' | 'rack.scope.set'
          ? RackScope
      : Ulid

const commonPanelBounds: RackBounds = {
  min: { w: 1, h: 1 },
  preferred: { w: 1, h: 1 },
  max: { w: 12, h: 12 },
}

const instrumentStageBounds: RackBounds = {
  min: { w: 6, h: 5 },
  preferred: { w: 12, h: 10 },
  max: { w: 18, h: 16 },
}

export const RACK_MANIFESTS: Record<RackModuleId, RackModuleManifest> = {
  header: {
    id: 'header',
    name: 'Osimos Header',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'header',
    streams: ['connection', 'thread.snapshot'],
    actions: [],
    bounds: {
      min: { w: 12, h: 1 },
      preferred: { w: 12, h: 1 },
      max: { w: 12, h: 1 },
    },
    movable: false,
    law_bound: false,
    default_scope: 'GLOBAL',
  },
  // FL-160: the bottom strip, fixed under the Stage like the header above it.
  spend_strip: {
    id: 'spend_strip',
    name: 'Spend Strip',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'strip',
    streams: [],
    actions: [],
    bounds: {
      min: { w: 12, h: 1 },
      preferred: { w: 12, h: 1 },
      max: { w: 12, h: 1 },
    },
    movable: false,
    law_bound: false,
    default_scope: 'GLOBAL',
  },
  threads: {
    id: 'threads',
    name: 'Channel Stack',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'panel',
    streams: ['thread.snapshot', 'run.started', 'run.done', 'prompt.queued', 'parameter.change', 'model.change'],
    // FL-205: each row names its model and thinking level from the model list.
    actions: ['thread.create', 'thread.select', 'thread.archive',
      'thread.bind_workspace', 'catalog.cleanup-fixtures', 'models.load'],
    bounds: stageGridBounds(RACK_BOUNDS.threads.preferred),
    movable: true,
    law_bound: false,
    default_scope: 'ATTUNED',
  },
  conversation: {
    id: 'conversation',
    name: 'Conversation',
    version: '1.0.0',
    class: 'control',
    slot: 'panel',
    streams: ['thread.snapshot', 'run.*', 'error', 'parameter.change', 'model.change'],
    actions: [
      'project.select', 'prompt.submit', 'prompt.interject', 'boundary.decide', 'draft.update', 'run.cancel', 'thread.archive', 't3.voice',
      'rack.scope.get', 'rack.scope.set',
      'queue.load', 'queue.decide', 'thread.select', 'symphony.intervene', 'thread.rename_project',
      'thread.rewind', 'thread.compactions',
      'symphony.context', 'symphony.memory',
      'policies.load', 'policies.save', 'models.load',
      // SD-101: the header's list of pinned models switches this conversation's model.
      'parameter.write',
    ],
    bindings: ['model.slug'],
    bounds: stageGridBounds({ w: 20, h: 20 }),
    movable: true,
    law_bound: true,
    default_scope: 'ATTUNED',
  },
  memory: {
    id: 'memory',
    name: 'Memory Palace',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'panel',
    streams: ['thread.snapshot', 'memory.panel.update'],
    actions: ['memory.refresh', 'memory.add', 'memory.remove', 'memory.edit', 'memory.pin', 'memory.delete', 'thread.select', 'memory.correct', 'queue.load', 'queue.decide'],
    bounds: stageGridBounds(RACK_BOUNDS.memory.preferred),
    movable: true,
    law_bound: true,
    default_scope: 'ATTUNED',
  },
  vitals: {
    id: 'vitals',
    name: 'Spend',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'strip',
    streams: [],
    actions: ['spend.invoice', 'spend.reconcile', 'models.load', 'rack.scope.get', 'rack.scope.set'],
    bounds: stageGridBounds(VITALS_RACK_BOUNDS.preferred),
    movable: true,
    law_bound: false,
    default_scope: 'GLOBAL',
  },
  palace_state: {
    id: 'palace_state',
    name: 'Palace State',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'strip',
    streams: ['memory.panel.update'],
    actions: ['curation.load', 'local_copy.load', 'local_copy.dismiss'],
    bounds: stageGridBounds(STRIP_RACK_BOUNDS.context_bars.preferred),
    movable: true,
    law_bound: true,
    default_scope: 'GLOBAL',
  },
  context_bars: {
    id: 'context_bars', name: 'Context Bars', version: '1.0.0', class: 'visualizer',
    slot: 'strip', streams: ['run.done'], actions: ['rack.scope.get', 'rack.scope.set'],
    bounds: stageGridBounds(STRIP_RACK_BOUNDS.context_bars.preferred),
    movable: true, law_bound: false, default_scope: 'ATTUNED',
  },
  gate: {
    id: 'gate',
    name: 'Memory Gate',
    version: '1.0.0',
    class: 'control',
    slot: 'overlay',
    streams: ['gate.open', 'gate.dismiss', 'error'],
    actions: ['gate.commit', 'run.cancel', 'scorer.audition'],
    bounds: commonPanelBounds,
    movable: false,
    law_bound: true,
    default_scope: 'ATTUNED',
  },
  thread_end: {
    id: 'thread_end',
    name: 'Thread Memory Review',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'overlay',
    streams: ['thread.snapshot'],
    actions: ['queue.load', 'queue.decide', 'rack.scope.get', 'rack.scope.set'],
    bounds: commonPanelBounds,
    movable: false,
    law_bound: true,
    default_scope: 'ATTUNED',
  },
  palace_queue: {
    id: 'palace_queue',
    name: 'Memory Ingest',
    version: '1.0.0',
    class: 'visualizer',
    slot: 'panel',
    streams: [],
    actions: ['queue.load', 'queue.decide', 'queue.feedback', 'seed.jump-start.load', 'seed.upload', 'queue.batch.decide'],
    bounds: stageGridBounds({ w: 10, h: 20 }),
    movable: true,
    law_bound: true,
    default_scope: 'GLOBAL',
  },
  model_device: {
    id: 'model_device',
    name: 'Model Device',
    version: '1.0.0',
    class: 'control',
    slot: 'overlay',
    streams: ['parameter.change', 'parameter.refused', 'model.change'],
    actions: ['parameter.write', 'rack.scope.get', 'rack.scope.set', 'models.load', 'models.pin', 'models.ban', 'models.local',
      'policies.save'],
    bindings: [
      'model.slug', 'model.temperature', 'model.top_p', 'model.top_k',
      'model.max_tokens', 'model.effort',
    ],
    bounds: commonPanelBounds,
    movable: false,
    law_bound: false,
    default_scope: 'ATTUNED',
  },
  memory_graph: {
    id: 'memory_graph', name: 'Memory Graph', version: '1.0.0', class: 'visualizer',
    slot: 'panel', streams: ['memory.panel.update'],
    actions: ['rack.scope.get', 'rack.scope.set', 'memory.refresh', 'memory.add', 'memory.remove', 'memory.edit', 'memory.pin', 'memory.delete', 'memory.restore', 'thread.select'], bounds: stageGridBounds(instrumentStageBounds.preferred),
    movable: true, law_bound: true, default_scope: 'GLOBAL',
  },
  palace_nebula: {
    id: 'palace_nebula', name: 'Palace', version: '1.0.0', class: 'visualizer',
    slot: 'panel', streams: ['memory.panel.update'],
    actions: ['rack.scope.get', 'rack.scope.set', 'memory.refresh', 'memory.add', 'memory.remove', 'memory.edit', 'memory.pin', 'memory.delete', 'thread.select'],
    bindings: [
      'memory.created_at', 'memory.updated_at', 'memory.stats.injections',
      'memory.revision', 'memory.kind', 'memory.project_key',
      'memory.origin_thread_id', 'memory.thread_origin', 'memory.origin_path', 'memory.pin',
      'memory.revisions.ts', 'memory.revisions.reason',
      'memory_graph.edges.similarity', 'memory_graph.edges.lineage',
      'scorer.learning.retrain_runs', 'scorer.learning.annotations',
    ],
    bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true,
    law_bound: true, default_scope: 'GLOBAL',
  },
  farm: {
    id: 'farm', name: 'Farm', version: '1.0.0', class: 'visualizer', slot: 'panel',
    streams: ['thread.snapshot', 'run.*'], actions: ['rack.scope.get', 'rack.scope.set', 'thread.select'],
    bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true, law_bound: true,
    default_scope: 'GLOBAL', bindings: ['visualization.projects', 'visualization.agents.location'],
  },
  roots: {
    id: 'roots', name: 'Roots', version: '1.0.0', class: 'visualizer', slot: 'panel',
    streams: ['thread.snapshot', 'run.*'], actions: ['rack.scope.get', 'rack.scope.set', 'thread.select'],
    bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true, law_bound: true,
    default_scope: 'GLOBAL', bindings: ['visualization.agents.cost_usd', 'visualization.trails'],
  },
  injection_console: {
    id: 'injection_console', name: 'Injection Console', version: '1.0.0', class: 'control',
    slot: 'panel', streams: ['scorer.change'],
    actions: ['scorer.simulate', 'scorer.force', 'scorer.retrain', 'scorer.retrain.status', 'scorer.audition', 'scorer.activate', 'compaction.backtest', 'rack.scope.get', 'rack.scope.set'],
    bindings: [
      'scorer.tau', 'scorer.memory_context_share',
      'scorer.half_life_time_days', 'scorer.half_life_hist_days',
      'scorer.weight.sem', 'scorer.weight.kw', 'scorer.weight.time',
      'scorer.weight.proj', 'scorer.weight.freq', 'scorer.weight.hist',
    ], bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true, law_bound: true, default_scope: 'GLOBAL',
  },
  recipe: {
    id: 'recipe', name: 'Recipe', version: '1.0.0', class: 'visualizer',
    slot: 'panel', streams: [], actions: ['rack.scope.get', 'rack.scope.set'],
    bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true,
    law_bound: true, default_scope: 'ATTUNED',
  },
  jobs: {
    id: 'jobs', name: 'Jobs', version: '1.0.0', class: 'control', slot: 'panel',
    streams: [], actions: ['jobs.save', 'jobs.run', 'jobs.stop', 'jobs.deliver', 'thread.select', 'rack.scope.get'],
    bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true,
    law_bound: true, default_scope: 'GLOBAL',
  },
  security: {
    id: 'security', name: 'Security', version: '1.0.0', class: 'visualizer', slot: 'panel',
    streams: ['run.done'], actions: ['rack.scope.get', 'rack.scope.set'],
    bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true,
    law_bound: true, default_scope: 'ATTUNED',
  },
  // SD-098: who ran, for how long, on what, and what each had going in.
  profiler: {
    id: 'profiler', name: 'Profiler', version: '1.0.0', class: 'visualizer', slot: 'panel',
    streams: ['thread.snapshot', 'run.started', 'run.done'], actions: [],
    bounds: stageGridBounds(instrumentStageBounds.preferred), movable: true,
    law_bound: false, default_scope: 'ATTUNED',
  },
}

export function registerRackPlugin(plugin: CustomRackPlugin) {
  RACK_MANIFESTS[plugin.id] = {
    id: plugin.id, name: plugin.name, version: '1.0.0', class: plugin.actions.length ? 'control' : 'visualizer',
    slot: 'panel', streams: plugin.streams, actions: plugin.actions, bindings: plugin.bindings,
    bounds: stageGridBounds({ w: 24, h: 20 }), movable: true, law_bound: false, default_scope: 'GLOBAL',
  }
}
for (const plugin of installedRackPlugins) registerRackPlugin(plugin)

assertRackModuleTemplate(RACK_MANIFESTS)

let lastStoreState = useHarnessStore.getState()
let lastRackSnapshot = snapshotFromState(lastStoreState)

export function getRackSnapshot(): RackSnapshot {
  const state = useHarnessStore.getState()
  if (state !== lastStoreState) {
    lastStoreState = state
    lastRackSnapshot = snapshotFromState(state)
  }
  return lastRackSnapshot
}

export function subscribeRackState(listener: () => void): () => void {
  return useHarnessStore.subscribe(() => listener())
}

function snapshotFromState(state: ReturnType<typeof useHarnessStore.getState>): RackSnapshot {
  const selectedThreadId = state.selectedThreadId
  const catalogProjectKey = selectedThreadId === null
    ? null
    : state.catalog.find((entry) => entry.thread_id === selectedThreadId)?.project_key ?? null
  const currentProjectKey = authoritativeProjectPath(
    catalogProjectKey,
    selectedThreadId === null || (state.threads[selectedThreadId]?.awaitingSnapshot ?? true),
  )
  return {
    preferenceScope: useHarnessStore.persist.getOptions().name,
    drafts: state.drafts,
    catalog: state.catalog,
    selectedThreadId: state.selectedThreadId,
    currentProjectKey,
    projectPaths: knownProjectPaths(state.catalog),
    threads: state.threads,
    connection: state.connection,
    globalError: state.globalError,
    attunement: null,
  }
}

let observedCuratorRun: string | null | undefined

function dispatchRackAction<Action extends RackAction>(
  action: Action,
): RackActionResult<Action> | Promise<RackActionResult<Action>> {
  switch (action.type) {
      case 'memory.correct':
        return fetchJson('/v1/feedback', {method: 'POST', headers: {'Content-Type':'application/json'},
          body: JSON.stringify({ injection_id: action.injection_id, memory_id: action.memory_id, signal: action.signal })}) as Promise<RackActionResult<Action>>
      case 'jobs.save':
        return fetchJson(action.job_id ? `/v1/jobs/${encodeURIComponent(action.job_id)}` : '/v1/jobs', {
          method: action.job_id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ definition: action.definition, expected_revision: action.expected_revision, enabled: action.enabled, grants_confirmed: action.grants_confirmed }),
        }) as Promise<RackActionResult<Action>>
      case 'jobs.deliver':
        return fetchJson('/v1/targets', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ workflow: action.workflow, target: action.target, action: action.action }),
        }) as Promise<RackActionResult<Action>>
      case 'jobs.run':
        return fetchJson(`/v1/jobs/${encodeURIComponent(action.job_id)}/run`, {
          method: 'POST', ...(action.request && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(action.request) }),
        }) as Promise<RackActionResult<Action>>
      case 'jobs.stop':
        return fetchJson(`/v1/job-runs/${encodeURIComponent(action.run_id)}/stop`, { method: 'POST' }) as Promise<RackActionResult<Action>>
      case 'draft.update':
        useHarnessStore.getState().setDraft(action.thread_id, action.draft)
        return undefined as RackActionResult<Action>
      case 'thread.create': {
        const threadId = harnessClient.createThread({
          workspaceRoot: action.workspace_root,
          projectLabel: action.project_label,
        })
        window.dispatchEvent(new CustomEvent('osimos.thread.pick', {detail: threadId}))
        return threadId as RackActionResult<Action>
      }
      case 'thread.select':
        harnessClient.selectThread(action.thread_id)
        window.dispatchEvent(new CustomEvent('osimos.thread.pick', {detail: action.thread_id}))
        return undefined as RackActionResult<Action>
      case 'thread.rename_project':
        return harnessClient.renameProject(
          action.thread_id,
          action.project_label,
        ) as RackActionResult<Action>
      case 'thread.bind_workspace':
        return harnessClient.bindWorkspace(
          action.thread_id,
          action.workspace_root,
        ) as RackActionResult<Action>
      case 'project.select': {
        const projectKey = canonicalProjectPath(action.project_key)
        const threadId = harnessClient.selectProject(projectKey)
        rackSelectionSurface.select({ kind: 'project', id: projectKey })
        return threadId as RackActionResult<Action>
      }
      case 'catalog.cleanup-fixtures':
        return useHarnessStore.getState().removeFixtureThreads() as RackActionResult<Action>
      case 'prompt.submit':
        // F162: a prompt sent while its new thread is still opening waits here, in the host, so
        // it survives the conversation frame reloading (a switch to the Deck).
        return threadOpened(getRackSnapshot().selectedThreadId).then(() => harnessClient.submitPrompt(
          action.prompt,
          action.image,
          action.symphony,
          undefined,
          action.proposed_response,
        )) as Promise<RackActionResult<Action>>
      case 't3.voice':
        return fetchJson('/v1/t3/front/voice', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({thread: action.thread_id, message_id: action.message_id, text: action.text}),
        }) as Promise<RackActionResult<Action>>
      case 'prompt.interject': {
        const threadId = getRackSnapshot().selectedThreadId
        if (threadId === null) throw new Error('Select a thread first.')
        return fetchJson(`/v1/threads/${encodeURIComponent(threadId)}/interject`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ run_id: action.run_id, prompt: action.prompt }),
        }) as Promise<RackActionResult<Action>>
      }
      case 'boundary.decide': {
        // F198: the owner's answer to the boundary card its run waits on.
        const threadId = getRackSnapshot().selectedThreadId
        if (action.thread_id && threadId !== action.thread_id) throw new Error('Reopen the thread to answer its request.')
        if (threadId === null) throw new Error('Select a thread first.')
        return fetchJson(`/v1/threads/${encodeURIComponent(threadId)}/boundary`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ run_id: action.run_id, decision: action.decision }),
        }) as Promise<RackActionResult<Action>>
      }
      case 'policies.load':
        return fetchJson('/v1/model-policies') as Promise<RackActionResult<Action>>
      case 'models.load': {
        const query = new URLSearchParams()
        if (action.thread_id !== null) query.set('thread_id', action.thread_id)
        if (action.subscriptions) query.set('subscriptions', 'true')
        return fetchJson(query.size ? `/v1/models?${query}` : '/v1/models') as Promise<RackActionResult<Action>>
      }
      case 'models.pin':
        return fetchJson('/v1/model-pins', {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model: action.model, pinned: action.pinned }),
        }) as Promise<RackActionResult<Action>>
      case 'models.ban':
        return fetchJson('/v1/model-bans', {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target: action.target, banned: action.banned }),
        }) as Promise<RackActionResult<Action>>
      case 'models.local':
        return fetchJson('/v1/local-model', {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url: action.url, model: action.model, when_offline: action.when_offline }),
        }) as Promise<RackActionResult<Action>>
      case 'policies.save':
        return fetchJson(`/v1/model-policies/${encodeURIComponent(action.role)}`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ policy: action.policy }),
        }) as Promise<RackActionResult<Action>>
      case 'symphony.context':
        return fetchJson(`/v1/symphonies/${encodeURIComponent(action.symphony_id)}/context`) as Promise<RackActionResult<Action>>
      case 'symphony.memory':
        return fetchJson(`/v1/symphonies/${encodeURIComponent(action.symphony_id)}/context/${encodeURIComponent(action.worker_id)}`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ memory_id: action.memory_id, added: action.added }),
        }) as Promise<RackActionResult<Action>>
      case 'symphony.intervene':
        return harnessClient.submitPrompt(
          'Steer this symphony.',
          undefined,
          undefined,
          action.intervention,
        ) as RackActionResult<Action>
      case 'run.cancel':
        if (action.thread_id && getRackSnapshot().selectedThreadId !== action.thread_id) throw new Error('Reopen the thread to stop its run.')
        return harnessClient.cancelRun(action.run_id) as RackActionResult<Action>
      case 'thread.archive': {
        const threadId = action.thread_id ?? getRackSnapshot().selectedThreadId
        if (threadId === null) {
          throw new Error('No selected thread to archive')
        }
        if (threadId !== getRackSnapshot().selectedThreadId) {
          harnessClient.selectThread(threadId)
        }
        return fetchJson(`/v1/threads/${encodeURIComponent(threadId)}/archive`, {
          method: 'POST',
        }).then((result) => {
          useHarnessStore.getState().hydrateCatalog(getRackSnapshot().catalog.map((entry) => (
            entry.thread_id === threadId ? { ...entry, archived: true } : entry
          )))
          // M3W5B-34: an empty thread (no answer, nothing to review) archives without the review.
          const view = result as { cards?: unknown, final_post?: unknown } | null
          if ((Array.isArray(view?.cards) && view.cards.length > 0) ||
            (typeof view?.final_post === 'string' && view.final_post.trim() !== '')) {
            rackSelectionSurface.select({ kind: 'module', id: 'thread_end' })
          } else {
            leaveArchivedThread()
          }
          return result as RackActionResult<Action>
        })
      }
      case 'queue.decide':
        return fetchJson(
          `/v1/approval-queue/${encodeURIComponent(action.item_uid)}/decisions`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(queueDecisionPayload({
              decision: action.decision,
              approval_mode: action.approval_mode,
              actor_class: action.actor_class,
              ...(action.amended_body === undefined ? {} : { amended_body: action.amended_body }),
            })),
          },
        ).then((result) => {
          harnessClient.refreshMemoryPanelIfIdle()
          return result as RackActionResult<Action>
        })
      case 'queue.feedback':
        return fetchJson(`/v1/approval-queue/${encodeURIComponent(action.item_uid)}/feedback`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ feedback: action.feedback, actor_class: action.actor_class }),
        }) as Promise<RackActionResult<Action>>
      case 'queue.load': {
        const params = new URLSearchParams()
        if (action.thread_id !== undefined) params.set('thread_id', action.thread_id)
        if (action.birthplace !== undefined) params.set('birthplace', action.birthplace)
        const query = params.size === 0 ? '' : `?${params.toString()}`
        return fetchJson(`/v1/approval-queue${query}`) as Promise<RackActionResult<Action>>
      }
      case 'curation.load':
        return fetchJson('/v1/curation').then((result) => {
          const next = (result as { latest_run?: { run_uid: string } | null } | null)?.latest_run?.run_uid ?? null
          if (observedCuratorRun !== undefined && next !== observedCuratorRun) {
            harnessClient.refreshMemoryPanelIfIdle()
          }
          observedCuratorRun = next
          return result as RackActionResult<Action>
        })
      case 'local_copy.load':
        return fetchJson('/v1/local-copy') as Promise<RackActionResult<Action>>
      case 'local_copy.dismiss':
        return fetchJson(`/v1/local-copy/returned/${encodeURIComponent(action.uid)}/dismiss`, {
          method: 'POST',
        }) as Promise<RackActionResult<Action>>
      case 'seed.jump-start.load':
        return fetchJson('/v1/seeds/jump-start') as Promise<RackActionResult<Action>>
      case 'seed.upload':
        return fetchJson('/v1/seeds', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            batch_uid: action.batch_uid,
            source_name: action.source_name,
            markdown: action.markdown,
            thread_id: getRackSnapshot().selectedThreadId,
          }),
        }) as Promise<RackActionResult<Action>>
      case 'queue.batch.decide':
        return fetchJson(
          `/v1/approval-queue/batches/${encodeURIComponent(action.batch_uid)}/decisions`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(seedBatchDecisionPayload(action.decision)),
          },
        ) as Promise<RackActionResult<Action>>
      case 'rack.scope.get':
        return (loadRackLayout(globalThis.localStorage).scopes[action.instance_id ?? action.module_id]
          ?? loadRackLayout(globalThis.localStorage).scopes[action.module_id]
          ?? RACK_MANIFESTS[action.module_id].default_scope) as
          RackActionResult<Action>
      case 'rack.scope.set': {
        const layout = loadRackLayout(globalThis.localStorage)
        const instanceId = action.instance_id ?? action.module_id
        layout.scopes[instanceId] = action.scope
        persistRackLayout(globalThis.localStorage, layout)
        globalThis.dispatchEvent(new CustomEvent('osimos:rack-scope', {
          detail: { module_id: action.module_id, instance_id: instanceId, scope: action.scope },
        }))
        return action.scope as RackActionResult<Action>
      }
      case 'parameter.write':
        return fetchJson('/v1/rack/parameters', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            module_id: 'model_device',
            thread_id: action.thread_id,
            parameter_id: action.parameter_id,
            value: action.value,
          }),
        }) as Promise<RackActionResult<Action>>
      case 'thread.compactions':
        return fetchJson(
          `/v1/threads/${encodeURIComponent(action.thread_id)}/compactions`,
        ) as Promise<RackActionResult<Action>>
      case 'thread.rewind':
        return fetchJson(`/v1/threads/${encodeURIComponent(action.thread_id)}/rewind`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ prompt_id: action.prompt_id, scope: action.scope }),
        }) as Promise<RackActionResult<Action>>
      case 'spend.invoice':
        return fetchJson('/v1/spend/invoices', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ amount_usd: action.amount_usd, invoice_date: action.invoice_date, invoice_id: action.invoice_id }),
        }) as Promise<RackActionResult<Action>>
      case 'spend.reconcile':
        return fetchJson('/v1/spend/reconciliation', { method: 'POST' }) as Promise<RackActionResult<Action>>
      case 'scorer.simulate':
        return fetchJson('/v1/rack/scorers/simulate', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            injection_id: action.injection_id ?? null,
            base_version: action.base_version,
            values: action.values,
            slice_parameter_id: action.slice_parameter_id,
            terrain_parameters: action.terrain_parameters,
          }),
        }) as Promise<RackActionResult<Action>>
      case 'compaction.backtest':
        return fetchJson('/v1/rack/compaction-backtest', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ memory_size: action.memory_size, preview: action.preview }),
        }) as Promise<RackActionResult<Action>>
      case 'scorer.force':
        return fetchJson('/v1/rack/scorers', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            event_uid: action.event_uid, base_version: action.base_version,
            values: action.values, simulation_digest: action.simulation_digest, force: true,
          }),
        }) as Promise<RackActionResult<Action>>
      case 'scorer.retrain':
        return fetchJson('/v1/rack/scorers/retrain-jobs', {
          method: 'POST',
        }) as Promise<RackActionResult<Action>>
      case 'scorer.retrain.status':
        return fetchJson(`/v1/rack/scorers/retrain-jobs/${encodeURIComponent(action.job_id)}`) as Promise<RackActionResult<Action>>
      case 'scorer.audition': {
        return fetchJson('/v1/rack/scorers/audition', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            injection_id: action.injection_id,
            proposal_version: action.proposal_version,
          }),
        }).then((result) => {
          globalThis.dispatchEvent(new CustomEvent('osimos:scorer-audition', { detail: result }))
          return result as RackActionResult<Action>
        })
      }
      case 'scorer.activate':
        return fetchJson(`/v1/rack/scorers/${encodeURIComponent(action.version)}/activate`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ event_uid: action.event_uid }),
        }) as Promise<RackActionResult<Action>>
      case 'gate.commit':
        if (action.thread_id && getRackSnapshot().selectedThreadId !== action.thread_id) throw new Error('Reopen the thread to review its memories.')
        return harnessClient.commitGate(action.decision) as RackActionResult<Action>
      case 'memory.refresh':
        return harnessClient.refreshMemoryPanel() as RackActionResult<Action>
      case 'memory.remove':
        return harnessClient.removeMemoryFromContext(action.memory_id) as RackActionResult<Action>
      case 'memory.delete':
        return harnessClient.deleteMemory(action.memory_id, action.expected_revision, action.reason) as RackActionResult<Action>
      case 'memory.restore':
        return harnessClient.restoreMemory(action.memory_id, action.expected_revision) as RackActionResult<Action>
      case 'memory.add':
        return harnessClient.addMemoryToContext(action.memory_id) as RackActionResult<Action>
      case 'memory.edit':
        return harnessClient.editMemoryBody(
          action.memory_id,
          action.expected_revision,
          action.body,
        ) as RackActionResult<Action>
      case 'memory.pin':
        return harnessClient.setMemoryPin(
          action.memory_id,
          action.expected_revision,
          action.pin,
        ) as RackActionResult<Action>
  }
}

async function fetchJson(path: string, init?: RequestInit): Promise<JsonValue> {
  const response = await fetchRackResponse(path, {
    cache: 'no-store',
    credentials: 'same-origin',
    ...init,
  })
  if (!response.ok) {
    throw await responseFailure(response)
  }
  return await response.json() as JsonValue
}

async function fetchRackResponse(path: string | URL, init?: RequestInit): Promise<Response> {
  const source = String(path)
  let response = await globalThis.fetch(path, init)
  // F073: retry a throttled read once; never replay a write or a consent decision.
  if (response.status === 429 && (init?.method ?? 'GET') === 'GET') {
    useHarnessStore.getState().setTransportError('The Palace is busy, retrying.', source)
    const retryAfter = response.headers.get('Retry-After')
    const seconds = retryAfter === null ? 1 : Number(retryAfter)
    const delay = Number.isFinite(seconds) ? seconds * 1000
      : Math.max(0, Date.parse(retryAfter!) - Date.now())
    await new Promise((resolve) => globalThis.setTimeout(resolve, Number.isFinite(delay) ? delay : 1000))
    response = await globalThis.fetch(path, init)
  }
  if (response.ok) useHarnessStore.getState().clearTransportError(source)
  else if (response.status === 429) {
    useHarnessStore.getState().setTransportError('The Palace is busy. Try again.', source)
  }
  return response
}

export const rackQuerySurface: RackQuerySurface = {
  async query(request) {
    const asOf = request.as_of ?? null
    if (request.resource === 'palace_heads') {
      return parseRackQueryResult(await fetchJson('/v1/rack/query?resource=memory_graph'))
    }
    if (request.resource === 'conversation_turns' || request.resource === 'conversation_graph') {
      if (!request.thread_id) throw new Error('Choose a conversation.')
      const route = request.resource === 'conversation_turns' ? 'turns' : 'graph'
      return {status:'live', as_of:null, data:await fetchJson(`/v1/conversations/${encodeURIComponent(request.thread_id)}/${route}`)}
    }
    if (request.resource === 'palace') {
      return parseRackQueryResult(await fetchJson('/v1/rack/query?resource=palace'))
    }
    if (request.resource === 'profile') {
      if (request.proof && request.thread_id) {
        const data = await fetchJson(`/v1/profile/${encodeURIComponent(request.thread_id)}/proof`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request.proof),
        })
        return { status: 'live', as_of: null, data }
      }
      const url = new URL('/v1/profile', globalThis.location.origin)
      url.searchParams.set('thread_id', request.thread_id ?? '')
      if (request.run_id) url.searchParams.set('run_id', request.run_id)
      return { status: 'live', as_of: null, data: await fetchJson(url.toString(), { cache: 'no-store' }) }
    }
    if (request.resource === 'targets') {
      return { status: 'live', as_of: null, data: await fetchJson('/v1/targets', { cache: 'no-store' }) }
    }
    if (request.resource === 'jobs') {
      if (asOf !== null && asOf !== 'now') return { status: 'historical_unavailable', as_of: asOf, data: null }
      return { status: 'live', as_of: null, data: await fetchJson('/v1/jobs', { cache: 'no-store' }) }
    }
    if (request.resource === 'visualization') {
      const url = visualizationUrl(globalThis.location.origin, request)
      const response = await fetchRackResponse(url, { cache: 'no-store' })
      if (!response.ok) throw await responseFailure(response)
      return { status: 'live', as_of: asOf, data: await response.json() as JsonValue }
    }
    if (request.resource === 'vitals' || request.resource === 'spend_table' || request.resource === 'context_window' || request.resource === 'overwhelm' || request.resource === 'memory_graph' || request.resource === 'scorer_console' || request.resource === 'recipe_graph' || request.resource === 'tools') {
      if (asOf !== null && asOf !== 'now') {
        return { status: 'historical_unavailable', as_of: asOf, data: null }
      }
      const url = new URL('/v1/rack/query', globalThis.location.origin)
      url.searchParams.set('resource', request.resource)
      url.searchParams.set('as_of', 'now')
      if (request.thread_id !== undefined) url.searchParams.set('thread_id', request.thread_id)
      if (request.thread_ids !== undefined) url.searchParams.set('thread_ids', request.thread_ids.join(','))
      const response = await fetchRackResponse(url, {
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      })
      if (!response.ok) {
        throw await responseFailure(response)
      }
      return parseRackQueryResult(await response.json())
    }
    if (request.resource === 'parameters') {
      if (request.thread_id === undefined) {
        throw new Error('ATTUNED parameter query requires a thread')
      }
      const url = new URL('/v1/rack/query', globalThis.location.origin)
      url.searchParams.set('resource', 'parameters')
      url.searchParams.set('thread_id', request.thread_id)
      url.searchParams.set('as_of', asOf ?? 'now')
      const response = await globalThis.fetch(url, {
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      })
      if (!response.ok) throw await responseFailure(response)
      return parseRackQueryResult(await response.json())
    }
    if (asOf !== null && asOf !== 'now') {
      return { status: 'historical_unavailable', as_of: asOf, data: null }
    }
    const snapshot = getRackSnapshot()
    let data: JsonValue | null = null
    if (request.resource === 'catalog') {
      data = snapshot.catalog as unknown as JsonValue
    } else if (request.resource === 'selected_thread') {
      data = snapshot.selectedThreadId === null
        ? null
        : (snapshot.threads[snapshot.selectedThreadId] as unknown as JsonValue) ?? null
    } else if (request.resource === 'memory_panel') {
      const thread = snapshot.selectedThreadId === null
        ? null
        : snapshot.threads[snapshot.selectedThreadId]
      data = (thread?.memoryPanel as MemoryPanelState | undefined) as unknown as JsonValue ?? null
    }
    return { status: 'live', as_of: null, data }
  },
}

let currentSelection: RackSelection = null
const selectionListeners = new Set<() => void>()

export const rackSelectionSurface: RackSelectionSurface = {
  getSnapshot: () => currentSelection,
  subscribe(listener) {
    selectionListeners.add(listener)
    return () => selectionListeners.delete(listener)
  },
  select(selection) {
    if (rackSelectionsEqual(selection, currentSelection)) {
      return
    }
    currentSelection = selection
    for (const listener of selectionListeners) {
      listener()
    }
  },
}

export function rackSelectionsEqual(left: RackSelection, right: RackSelection): boolean {
  if (left === null || right === null) {
    return left === right
  }
  if (left.kind !== right.kind || left.id !== right.id || left.as_of !== right.as_of || left.time_order !== right.time_order) {
    return false
  }
  const sameValue = left.kind !== 'spend_lane' || (
    right.kind === 'spend_lane' && left.as_of === right.as_of
  )
  return sameValue &&
    left.spatial?.layer_id === right.spatial?.layer_id &&
    left.spatial?.frame_id === right.spatial?.frame_id
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseRackQueryResult(value: unknown): RackQueryResult {
  if (
    !isRecord(value) ||
    (value.status !== 'live' && value.status !== 'historical_unavailable') ||
    (value.as_of !== null && typeof value.as_of !== 'string') ||
    !Object.hasOwn(value, 'data') ||
    !isJsonValue(value.data)
  ) {
    throw new TypeError('Rack query returned an invalid response')
  }
  return {
    status: value.status,
    as_of: value.as_of,
    data: value.data,
  }
}

function isJsonValue(value: unknown): value is JsonValue {
  if (
    value === null ||
    typeof value === 'string' ||
    typeof value === 'boolean' ||
    (typeof value === 'number' && Number.isFinite(value))
  ) {
    return true
  }
  if (Array.isArray(value)) {
    return value.every(isJsonValue)
  }
  return isRecord(value) && Object.values(value).every(isJsonValue)
}

function streamMatches(declarations: readonly string[], eventType: string): boolean {
  return declarations.some((declaration) =>
    declaration.endsWith('.*')
      ? eventType.startsWith(declaration.slice(0, -1))
      : declaration === eventType,
  )
}

function spatialSelectionSurface(context: SpatialSelectionContext): RackSelectionSurface {
  return {
    getSnapshot() {
      const selection = rackSelectionSurface.getSnapshot()
      const origin = selection?.spatial ?? null
      return spatialSelectionIsVisible(origin, context) ? selection : null
    },
    subscribe: rackSelectionSurface.subscribe,
    select(selection) {
      rackSelectionSurface.select(selection === null ? null : {
        ...selection,
        spatial: { layer_id: context.layer_id, frame_id: context.frame_id },
      })
    },
  }
}

export function createHostPluginApi(
  manifest: RackModuleManifest,
  spatialContext: SpatialSelectionContext | null = null,
  instanceId: string = manifest.id,
  attunement: AttunementTarget | null = null,
): RackPluginApi {
  const attuned = spatialContext?.scope === 'ATTUNED'
  const ownsAttunementSource = attunement?.source_instance_id === instanceId
  const selection = spatialContext === null
    ? rackSelectionSurface
    : spatialSelectionSurface(spatialContext)
  let lastHost: RackSnapshot | undefined
  let projected: RackSnapshot
  const getSnapshot = () => {
    const snapshot = getRackSnapshot()
    if (lastHost !== snapshot) {
      const selectedInStack = manifest.id === 'conversation' && attunement?.kind === 'stack'
        && snapshot.selectedThreadId !== null && attunement.thread_ids.includes(snapshot.selectedThreadId)
      projected = contextualRackSnapshot(snapshot, attunement, attuned, ownsAttunementSource || selectedInStack)
      lastHost = snapshot
    }
    return projected
  }
  return {
    manifest,
    events: {
      getSnapshot,
      subscribeState: subscribeRackState,
      subscribe(listener) {
        return subscribeRackEnvelopes((event) => {
          if (streamMatches(manifest.streams, String(event.envelope.type))) {
            listener(event)
          }
        })
      },
      subscribeResize(listener) {
        return subscribeRackResize((event) => {
          if (event.module_id === manifest.id) {
            listener(event)
          }
        })
      },
      async dispatch<Action extends RackAction>(action: Action) {
        if (!(manifest.actions as readonly string[]).includes(action.type)) {
          throw new Error(`${manifest.id} is not permitted to dispatch ${action.type}`)
        }
        if (action.type === 't3.voice' && getSnapshot().selectedThreadId !== action.thread_id) {
          throw new Error('Pick the speech target again.')
        }
        // WALL registry / ADR026: a control binds descriptors, never a free-hand write.
        if (action.type === 'parameter.write' && !manifest.bindings?.includes(action.parameter_id)) {
          throw new Error(`${manifest.id} is not bound to ${action.parameter_id}`)
        }
        if (action.type === 'rack.scope.get' && spatialContext !== null) {
          return spatialContext.scope as RackActionResult<Action>
        }
        // Policy controls show their own result beside the action, including in Settings.
        if (action.type === 'policies.load' || action.type === 'policies.save') {
          return dispatchRackAction(action)
        }
        return runRackAction(
          () => dispatchRackAction(contextualRackAction(action, instanceId, attunement)),
          (message) => useHarnessStore.getState().setTransportError(message, `${instanceId}:${action.type}`),
          () => useHarnessStore.getState().clearTransportError(`${instanceId}:${action.type}`),
        )
      },
    },
    query: {
      query: (request) => rackQuerySurface.query(contextualRackQuery(request, attunement)),
    },
    selection,
  }
}

function contextualRackSnapshot(
  snapshot: RackSnapshot,
  attunement: AttunementTarget | null,
  attuned: boolean,
  ownsAttunementSource: boolean,
): RackSnapshot {
  if (attunement?.kind !== 'thread') {
    return attuned && !ownsAttunementSource
      ? { ...snapshot, selectedThreadId: null, currentProjectKey: null, attunement }
      : { ...snapshot, attunement }
  }
  const entry = snapshot.catalog.find((candidate) => candidate.thread_id === attunement.id)
  return {
    ...snapshot,
    selectedThreadId: attunement.id,
    currentProjectKey: entry?.project_key ?? null,
    attunement,
  }
}

function contextualRackQuery(
  request: RackQueryRequest,
  attunement: AttunementTarget | null,
): RackQueryRequest {
  if (attunement?.source_instance_id === 'memory_conversations' && request.resource === 'memory_graph') {
    return { ...request, resource:'conversation_graph', thread_id:attunement.id }
  }
  if (request.thread_id !== undefined || request.thread_ids !== undefined || attunement === null) return request
  return request.resource === 'spend_table'
    ? { ...request, thread_ids: [...attunement.thread_ids] }
    : attunement.kind === 'thread'
      ? { ...request, thread_id: attunement.id }
      : request
}

function contextualRackAction<Action extends RackAction>(
  action: Action,
  instanceId: string,
  attunement: AttunementTarget | null,
): Action {
  if (action.type === 'rack.scope.get' || action.type === 'rack.scope.set') {
    return { ...action, instance_id: instanceId } as Action
  }
  if (attunement?.source_instance_id === 'memory_conversations') return action
  const threadToSelect = attunedThreadSelection(
    action.type,
    attunement,
    useHarnessStore.getState().selectedThreadId,
  )
  if (threadToSelect !== null) {
    harnessClient.selectThread(threadToSelect)
  }
  return action
}

const RackPluginContext = createContext<RackPluginApi | null>(null)

export function RackApiProvider({
  api,
  children,
}: {
  api: RackPluginApi
  children: ReactNode
}) {
  return <RackPluginContext.Provider value={api}>{children}</RackPluginContext.Provider>
}

export function useOptionalRackPlugin(): RackPluginApi | null {
  return useContext(RackPluginContext)
}

export function useRackPlugin(): RackPluginApi {
  const api = useContext(RackPluginContext)
  if (api === null) {
    throw new Error('rack module rendered outside its plugin provider')
  }
  return api
}

export function useRackSnapshot(): RackSnapshot {
  const { events } = useRackPlugin()
  return useSyncExternalStore(
    events.subscribeState,
    events.getSnapshot,
    events.getSnapshot,
  )
}

export function useRackHostSnapshot(): RackSnapshot {
  return useSyncExternalStore(subscribeRackState, getRackSnapshot, getRackSnapshot)
}

export function useRackSelection(): RackSelection {
  const { selection } = useRackPlugin()
  return useSyncExternalStore(
    selection.subscribe,
    selection.getSnapshot,
    selection.getSnapshot,
  )
}

export function useRackHostSelection(): RackSelection {
  return useSyncExternalStore(
    rackSelectionSurface.subscribe,
    rackSelectionSurface.getSnapshot,
    rackSelectionSurface.getSnapshot,
  )
}

const heldPrompts = new Set<string>()

async function threadOpened(threadId: string | null): Promise<void> {
  if (threadId !== null && heldPrompts.has(threadId)) throw new RequestFailure('A prompt is already waiting in this thread. Keep your draft and wait for it to finish.')
  try {
    for (let waited = 0; ; waited += 250) {
      const state = useHarnessStore.getState()
      if (threadId === null || state.selectedThreadId !== threadId) throw new RequestFailure('The selected thread changed. Open the intended thread and send again.')
      const thread = state.threads[threadId]
      if (thread !== undefined && !thread.awaitingSnapshot) {
        if (thread.openGate !== null) throw new RequestFailure('A memory review is open. Finish it before sending this prompt.')
        return
      }
      if (waited >= 120_000) throw new RequestFailure('The thread did not finish opening. Reload it and send again.')
      heldPrompts.add(threadId)
      await new Promise((resolve) => globalThis.setTimeout(resolve, 250))
    }
  } finally {
    if (threadId !== null) heldPrompts.delete(threadId)
  }
}

export function clearRackSelection(): void {
  rackSelectionSurface.select(null)
  leaveArchivedThread()
}

// M3W6B-36: an archived thread leaves the Conversation module for the newest open one, or a fresh
// thread in its folder. Its review reads the selected thread, so it keeps it until Back to stage.
function leaveArchivedThread(): boolean {
  const { catalog, selectedThreadId } = useHarnessStore.getState()
  const current = catalog.find((entry) => entry.thread_id === selectedThreadId)
  if (current === undefined || !current.archived) return false
  const next = catalog.filter((entry) => !entry.archived)
    .sort((left, right) => right.updated_at.localeCompare(left.updated_at))[0]
  if (next !== undefined) harnessClient.selectThread(next.thread_id)
  else if (current.workspace_root) {
    harnessClient.createThread({ workspaceRoot: current.workspace_root, projectLabel: current.project_label })
  }
  return true
}

export function RackRuntime({ children }: { children: ReactNode }) {
  const selectedThreadId = useHarnessStore((state) => state.selectedThreadId)
  const currentProjectKey = useHarnessStore((state) => {
    const threadId = state.selectedThreadId
    const catalogProjectKey = threadId === null
      ? null
      : state.catalog.find((entry) => entry.thread_id === threadId)?.project_key ?? null
    return authoritativeProjectPath(
      catalogProjectKey,
      threadId === null || (state.threads[threadId]?.awaitingSnapshot ?? true),
    )
  })

  useEffect(() => {
    let active = true
    const catalogRequest = globalThis.fetch('/v1/transcripts/catalog', {
      cache: 'no-store',
      credentials: 'same-origin',
    })
    let defaultWorkspace: { path: string; label: string } | null = null
    void catalogRequest.then(async (response) => {
      if (response.ok) {
        const payload = await response.json() as {
          threads?: ThreadCatalogEntry[]
          identity?: { principal_id: string; home: string }
          default_workspace?: { path: string; label: string }
        }
        if (active && payload.identity?.principal_id && payload.identity.home) {
          const identityKey = JSON.stringify([payload.identity.principal_id, payload.identity.home])
          useHarnessStore.persist.setOptions({ name: `${THREAD_CATALOG_STORAGE_KEY}:${identityKey}` })
          await useHarnessStore.persist.rehydrate()
        }
        if (active && Array.isArray(payload.threads)) {
          useHarnessStore.getState().hydrateCatalog(payload.threads)
        }
        if (
          typeof payload.default_workspace?.path === 'string' &&
          typeof payload.default_workspace.label === 'string'
        ) {
          defaultWorkspace = payload.default_workspace
        }
      }
    }).catch(() => undefined).finally(() => {
      if (!active) return
      harnessClient.connect()
      const state = useHarnessStore.getState()
      const open = state.catalog.filter((entry) => !entry.archived)
      if (open.length === 0) {
        if (defaultWorkspace !== null) {
          harnessClient.createThread({
            workspaceRoot: defaultWorkspace.path,
            projectLabel: defaultWorkspace.label,
          })
        }
      } else if (state.selectedThreadId === null) {
        harnessClient.selectThread(open[0].thread_id)
      } else if (!leaveArchivedThread()) {
        harnessClient.requestSnapshot(state.selectedThreadId)
      }
    })
    // F179: the other threads' answers reach this page only through the catalog, so it is read
    // again every two seconds; the selected thread stays on its own events.
    const poll = globalThis.setInterval(() => {
      void globalThis.fetch('/v1/transcripts/catalog', { cache: 'no-store', credentials: 'same-origin' })
        .then((response) => response.ok ? response.json() as Promise<{ threads?: ThreadCatalogEntry[], running?: string[] }> : null)
        .then((payload) => {
          if (!active || !Array.isArray(payload?.threads) || !Array.isArray(payload.running)) return
          const store = useHarnessStore.getState()
          const before = store.selectedThreadId
          store.hydrateCatalog(payload.threads.filter((entry) => entry.thread_id !== before), payload.running)
          // FL-206: its model, thinking level and strategy are the run loop's truth, read with the rest.
          const live = payload.threads.find((entry) => entry.thread_id === before)
          if (before !== null && live !== undefined) store.markThread(before, live)
          const after = useHarnessStore.getState().selectedThreadId
          if (after !== null && after !== before) harnessClient.selectThread(after)
          const review = rackSelectionSurface.getSnapshot()
          if (review?.kind !== 'module' || review.id !== 'thread_end') leaveArchivedThread()
        })
        .catch(() => undefined)
    }, 2_000)
    return () => {
      active = false
      globalThis.clearInterval(poll)
      harnessClient.disconnect()
    }
  }, [])

  useEffect(() => {
    if (selectedThreadId !== null) {
      const selection = rackSelectionSurface.getSnapshot()
      if (
        !(selection?.kind === 'agent' && selection.thread_id === selectedThreadId) &&
        (selection?.kind !== 'project' || selection.id !== currentProjectKey)
      ) {
        rackSelectionSurface.select({ kind: 'thread', id: selectedThreadId,
          as_of: selection?.as_of, time_order: selection?.time_order })
      }
    }
  }, [currentProjectKey, selectedThreadId])

  return children
}
