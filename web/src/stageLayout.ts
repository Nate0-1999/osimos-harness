import type { RackScope } from './rackLayout'
import { installedRackPlugins, type CustomRackModuleId } from './rackPlugins.ts'

export const STAGE_LAYOUT_STORAGE_KEY = 'osimos.stage.layout.v5'
export const STAGE_SAVED_SET_STORAGE_KEY = 'osimos.stage.saved-set.v5'
const LEGACY_STAGE_V4_LAYOUT_STORAGE_KEY = 'osimos.stage.layout.v4'
const LEGACY_STAGE_V4_SAVED_SET_STORAGE_KEY = 'osimos.stage.saved-set.v4'
const LEGACY_STAGE_V3_LAYOUT_STORAGE_KEY = 'osimos.stage.layout.v3'
const LEGACY_STAGE_V3_SAVED_SET_STORAGE_KEY = 'osimos.stage.saved-set.v3'
const LEGACY_STAGE_LAYOUT_STORAGE_KEY = 'osimos.stage.layout.v2'
const LEGACY_STAGE_SAVED_SET_STORAGE_KEY = 'osimos.stage.saved-set.v2'
const LEGACY_RACK_LAYOUT_STORAGE_KEY = 'osimos.rack.layout.v1'
const LEGACY_STAGE_COLUMNS = 32
const LEGACY_STAGE_ROWS = 22
const STAGE_COORDINATE_SCALE = 2
export const STAGE_COLUMNS = 256
export const STAGE_ROWS = 176
export const STAGE_UNIT_WIDTH = 48
export const STAGE_UNIT_HEIGHT = 36
export const STAGE_FINE_GRID_SIZE = 12
export const STAGE_MIN_ZOOM = 0.06
export const STAGE_MAX_ZOOM = 1.6
const STAGE_RECOVERY_INSET = 12
const STAGE_RECOVERY_ZOOM = 1
const PHONE_REFLOW_MODULE_IDS: readonly StageModuleId[] = ['recipe', 'conversation']
const STAGE_ORIGIN_X = (STAGE_COLUMNS - LEGACY_STAGE_COLUMNS * STAGE_COORDINATE_SCALE) / 2
const STAGE_ORIGIN_Y = (STAGE_ROWS - LEGACY_STAGE_ROWS * STAGE_COORDINATE_SCALE) / 2

export type StageModuleId =
  | CustomRackModuleId
  | 'threads'
  | 'conversation'
  | 'memory'
  | 'vitals'
  | 'palace_state'
  | 'context_bars'
  | 'memory_graph'
  | 'palace_nebula'
  | 'farm'
  | 'roots'
  | 'injection_console'
  | 'palace_queue'
  | 'recipe'
  | 'jobs'
  | 'security'
  | 'profiler'

export type ConversationMode = 't3' | 'focused' | 'stack'

export const STAGE_MODULE_IDS: StageModuleId[] = [
  'threads', 'conversation', 'memory', 'vitals', 'context_bars', 'palace_state',
  'memory_graph', 'palace_nebula', 'farm', 'roots', 'injection_console', 'palace_queue',
  'recipe', 'jobs', 'security', 'profiler',
]
export const MULTI_INSTANCE_MODULE_IDS: readonly StageModuleId[] = [
  'conversation', 'vitals', 'context_bars', 'memory_graph',
]
const FACTORY_LAYER_IDS = ['work', 'graph', 'injection'] as const

export interface StageCamera {
  x: number
  y: number
  zoom: number
}

export interface StageModuleLayout {
  instance_id: string
  module_id: StageModuleId
  source_thread_id?: string | null
  attunement_source_id?: string | null
  conversation_mode?: ConversationMode
  x: number
  y: number
  width: number
  height: number
}

export interface StageLayer {
  layer_id: string
  name: string
  camera: StageCamera
  modules: StageModuleLayout[]
  removed_modules: StageModuleLayout[]
}

export interface StageLayoutSet {
  version: 5
  active_layer_id: string
  layers: StageLayer[]
  removed_layers: StageLayer[]
  scopes: Record<string, RackScope>
}

interface ParsedStageLayout extends Omit<StageLayoutSet, 'version'> {
  version: 2 | 3 | 4 | 5
}

const DEFAULT_SCOPES: Record<string, RackScope> = {
  header: 'GLOBAL', threads: 'ATTUNED', conversation: 'ATTUNED', memory: 'ATTUNED',
  vitals: 'GLOBAL', context_bars: 'ATTUNED', gate: 'ATTUNED', thread_end: 'ATTUNED',
  palace_state: 'GLOBAL',
  farm: 'GLOBAL', roots: 'GLOBAL',
  palace_queue: 'GLOBAL', model_device: 'ATTUNED', memory_graph: 'GLOBAL', palace_nebula: 'GLOBAL',
  injection_console: 'GLOBAL',
  recipe: 'ATTUNED',
  jobs: 'GLOBAL',
  security: 'ATTUNED',
  profiler: 'ATTUNED',
}

const DEFAULT_MODULES: Record<StageModuleId, StageModuleLayout> = {
  threads: expandLegacyModule({ instance_id: 'threads', module_id: 'threads', x: 1, y: 1, width: 4, height: 10 }),
  conversation: expandLegacyModule({
    instance_id: 'conversation', module_id: 'conversation', conversation_mode: 't3',
    x: 5, y: 1, width: 10, height: 10,
  }),
  memory: expandLegacyModule({ instance_id: 'memory', module_id: 'memory', x: 15, y: 1, width: 4, height: 10 }),
  vitals: expandLegacyModule({ instance_id: 'vitals', module_id: 'vitals', x: 1, y: 12, width: 12, height: 4 }),
  palace_state: expandLegacyModule({ instance_id: 'palace_state', module_id: 'palace_state', x: 19, y: 12, width: 5, height: 4 }),
  context_bars: expandLegacyModule({ instance_id: 'context_bars', module_id: 'context_bars', x: 13, y: 12, width: 6, height: 4 }),
  memory_graph: expandLegacyModule({ instance_id: 'memory_graph', module_id: 'memory_graph', x: 2, y: 2, width: 12, height: 10 }),
  palace_nebula: expandLegacyModule({ instance_id: 'palace_nebula', module_id: 'palace_nebula', x: 14, y: 2, width: 12, height: 10 }),
  farm: expandLegacyModule({ instance_id: 'farm', module_id: 'farm', x: 2, y: 2, width: 12, height: 10 }),
  roots: expandLegacyModule({ instance_id: 'roots', module_id: 'roots', x: 14, y: 2, width: 12, height: 10 }),
  injection_console: expandLegacyModule({
    instance_id: 'injection_console', module_id: 'injection_console', x: 2, y: 2, width: 12, height: 10,
  }),
  palace_queue: expandLegacyModule({
    instance_id: 'palace_queue', module_id: 'palace_queue', x: 20, y: 1, width: 5, height: 10,
  }),
  recipe: expandLegacyModule({ instance_id: 'recipe', module_id: 'recipe', x: 14, y: 2, width: 12, height: 10 }),
  jobs: expandLegacyModule({ instance_id: 'jobs', module_id: 'jobs', x: 2, y: 2, width: 16, height: 12 }),
  security: expandLegacyModule({ instance_id: 'security', module_id: 'security', x: 2, y: 2, width: 12, height: 10 }),
  profiler: expandLegacyModule({ instance_id: 'profiler', module_id: 'profiler', x: 2, y: 2, width: 16, height: 12 }),
}

export function registerStagePlugin(id: CustomRackModuleId) {
  if (!STAGE_MODULE_IDS.includes(id)) STAGE_MODULE_IDS.push(id)
  DEFAULT_SCOPES[id] = 'GLOBAL'
  DEFAULT_MODULES[id] = { ...DEFAULT_MODULES.recipe, instance_id: id, module_id: id }
}
for (const plugin of installedRackPlugins) registerStagePlugin(plugin.id)

export const FACTORY_STAGE_LAYOUT: StageLayoutSet = {
  version: 5,
  active_layer_id: 'work',
  scopes: DEFAULT_SCOPES,
  layers: [
    {
      layer_id: 'work',
      name: 'Work',
      // M3EX-27: the factory Work layer opens at full size; 64% was unreadable at 1440 wide.
      camera: expandLegacyCamera({ x: 36, y: 30, zoom: 1 }),
      modules: ['threads', 'conversation', 'memory', 'vitals', 'context_bars', 'palace_state', 'palace_queue']
        .map((moduleId) => ({ ...DEFAULT_MODULES[moduleId as StageModuleId] })),
      removed_modules: [{ ...DEFAULT_MODULES.jobs }, { ...DEFAULT_MODULES.security }, { ...DEFAULT_MODULES.profiler }],
    },
    {
      layer_id: 'graph',
      name: 'Graph',
      camera: expandLegacyCamera({ x: 50, y: 36, zoom: 0.86 }),
      modules: [{ ...DEFAULT_MODULES.memory_graph }],
      removed_modules: [{ ...DEFAULT_MODULES.palace_nebula }, { ...DEFAULT_MODULES.farm }, { ...DEFAULT_MODULES.roots }],
    },
    {
      layer_id: 'injection',
      name: 'Injection',
      camera: expandLegacyCamera({ x: 50, y: 36, zoom: 0.86 }),
      modules: [{ ...DEFAULT_MODULES.injection_console }],
      removed_modules: [],
    },
  ],
  removed_layers: [],
}

export function cloneFactoryStageLayout(): StageLayoutSet {
  return cloneStageLayout(FACTORY_STAGE_LAYOUT)
}

export function cloneStageLayout(layout: StageLayoutSet): StageLayoutSet {
  return {
    version: 5,
    active_layer_id: layout.active_layer_id,
    scopes: { ...layout.scopes },
    layers: layout.layers.map(cloneLayer),
    removed_layers: layout.removed_layers.map(cloneLayer),
  }
}

export function loadStageLayout(storage: Storage): StageLayoutSet {
  const current = parseStageLayout(storage.getItem(STAGE_LAYOUT_STORAGE_KEY))
  if (current !== null) return current
  const legacyV4 = parseStageLayoutVersion(
    storage.getItem(LEGACY_STAGE_V4_LAYOUT_STORAGE_KEY),
    4,
    STAGE_COLUMNS,
    STAGE_ROWS,
  )
  if (legacyV4 !== null) return upgradeStageLayout(legacyV4)
  const legacyV3 = parseStageLayoutVersion(
    storage.getItem(LEGACY_STAGE_V3_LAYOUT_STORAGE_KEY),
    3,
    STAGE_COLUMNS,
    STAGE_ROWS,
  )
  if (legacyV3 !== null) return upgradeStageLayout(legacyV3)
  const legacyStage = parseStageLayoutVersion(
    storage.getItem(LEGACY_STAGE_LAYOUT_STORAGE_KEY),
    2,
    LEGACY_STAGE_COLUMNS,
    LEGACY_STAGE_ROWS,
  )
  if (legacyStage !== null) return expandLegacyStageLayout(legacyStage)
  const legacy = parseLegacyRackLayout(storage.getItem(LEGACY_RACK_LAYOUT_STORAGE_KEY))
  return legacy ?? cloneFactoryStageLayout()
}

export function loadSavedStageSet(storage: Storage): StageLayoutSet | null {
  const current = parseStageLayout(storage.getItem(STAGE_SAVED_SET_STORAGE_KEY))
  if (current !== null) return current
  const legacyV4 = parseStageLayoutVersion(
    storage.getItem(LEGACY_STAGE_V4_SAVED_SET_STORAGE_KEY),
    4,
    STAGE_COLUMNS,
    STAGE_ROWS,
  )
  if (legacyV4 !== null) return upgradeStageLayout(legacyV4)
  const legacyV3 = parseStageLayoutVersion(
    storage.getItem(LEGACY_STAGE_V3_SAVED_SET_STORAGE_KEY),
    3,
    STAGE_COLUMNS,
    STAGE_ROWS,
  )
  if (legacyV3 !== null) return upgradeStageLayout(legacyV3)
  const legacy = parseStageLayoutVersion(
    storage.getItem(LEGACY_STAGE_SAVED_SET_STORAGE_KEY),
    2,
    LEGACY_STAGE_COLUMNS,
    LEGACY_STAGE_ROWS,
  )
  return legacy === null ? null : expandLegacyStageLayout(legacy)
}

export function persistStageLayout(storage: Storage, layout: StageLayoutSet): void {
  storage.setItem(STAGE_LAYOUT_STORAGE_KEY, JSON.stringify(layout))
}

export function saveStageSet(storage: Storage, layout: StageLayoutSet): void {
  storage.setItem(STAGE_SAVED_SET_STORAGE_KEY, JSON.stringify(layout))
}

export function activeStageLayer(layout: StageLayoutSet): StageLayer {
  return layout.layers.find((layer) => layer.layer_id === layout.active_layer_id)
    ?? layout.layers[0]
}

export function selectStageLayer(layout: StageLayoutSet, layerId: string): StageLayoutSet {
  return layout.layers.some((layer) => layer.layer_id === layerId)
    ? { ...cloneStageLayout(layout), active_layer_id: layerId }
    : layout
}

export function createStageLayer(layout: StageLayoutSet): StageLayoutSet {
  const occupiedIds = new Set([
    ...layout.layers.map((layer) => layer.layer_id),
    ...layout.removed_layers.map((layer) => layer.layer_id),
  ])
  let sequence = 1
  while (occupiedIds.has(`layer-${sequence}`)) sequence += 1
  const layerId = `layer-${sequence}`
  const currentCamera = activeStageLayer(layout).camera
  const layers = layout.layers.filter((layer) => !isEmptyReplacement(layer)).map(cloneLayer)
  return {
    ...cloneStageLayout(layout),
    active_layer_id: layerId,
    layers: [
      ...layers,
      {
        layer_id: layerId,
        name: `Layer ${sequence}`,
        camera: { ...currentCamera },
        modules: [],
        removed_modules: [],
      },
    ],
  }
}

export function updateStageCamera(
  layout: StageLayoutSet,
  camera: StageCamera,
): StageLayoutSet {
  return updateActiveLayer(layout, (layer) => ({
    ...layer,
    camera: normalizeCamera(camera),
  }))
}

export function moveStageModule(
  layout: StageLayoutSet,
  instanceId: string,
  x: number,
  y: number,
): StageLayoutSet {
  return updateActiveModule(layout, instanceId, (module) => ({
    ...module,
    x: clamp(Math.round(x), 0, STAGE_COLUMNS - module.width),
    y: clamp(Math.round(y), 0, STAGE_ROWS - module.height),
  }))
}

export function resizeStageModule(
  layout: StageLayoutSet,
  instanceId: string,
  width: number,
  height: number,
  direction: string,
): StageLayoutSet {
  return updateActiveModule(layout, instanceId, (module) => {
    const nextWidth = clamp(Math.round(width), 1, STAGE_COLUMNS)
    const nextHeight = clamp(Math.round(height), 1, STAGE_ROWS)
    const nextX = direction.includes('w')
      ? clamp(module.x + module.width - nextWidth, 0, STAGE_COLUMNS - nextWidth)
      : clamp(module.x, 0, STAGE_COLUMNS - nextWidth)
    const nextY = direction.includes('n')
      ? clamp(module.y + module.height - nextHeight, 0, STAGE_ROWS - nextHeight)
      : clamp(module.y, 0, STAGE_ROWS - nextHeight)
    return { ...module, x: nextX, y: nextY, width: nextWidth, height: nextHeight }
  })
}

export function removeStageModule(
  layout: StageLayoutSet,
  instanceId: string,
): StageLayoutSet {
  return updateActiveLayer(layout, (layer) => {
    const module = layer.modules.find((item) => item.instance_id === instanceId)
    if (module === undefined) return layer
    return {
      ...layer,
      modules: layer.modules.filter((item) => item.instance_id !== instanceId),
      removed_modules: [
        ...layer.removed_modules.filter((item) => item.instance_id !== instanceId),
        { ...module },
      ],
    }
  })
}

export function restoreStageModule(
  layout: StageLayoutSet,
  instanceId: string,
): StageLayoutSet {
  const existing = [...layout.layers, ...layout.removed_layers]
    .flatMap((layer) => [...layer.modules, ...layer.removed_modules])
    .find((module) => module.instance_id === instanceId)
  const withoutDuplicate = (layer: StageLayer) => layer.layer_id === layout.active_layer_id ? layer : {
    ...layer,
    modules: layer.modules.filter((module) => module.instance_id !== instanceId),
    removed_modules: layer.removed_modules.filter((module) => module.instance_id !== instanceId),
  }
  return updateActiveLayer({ ...layout, layers: layout.layers.map(withoutDuplicate),
    removed_layers: layout.removed_layers.map(withoutDuplicate) }, (layer) => {
    if (layer.modules.some((item) => item.instance_id === instanceId)) return layer
    const removed = existing
    const fallback = isStageModuleId(instanceId) ? DEFAULT_MODULES[instanceId] : undefined
    if (removed === undefined && fallback === undefined) return layer
    return {
      ...layer,
      modules: [...layer.modules, clearOfOthers({ ...(removed ?? fallback!) }, layer.modules)].sort(
        (left, right) => STAGE_MODULE_IDS.indexOf(left.module_id) - STAGE_MODULE_IDS.indexOf(right.module_id),
      ),
      removed_modules: layer.removed_modules.filter((item) => item.instance_id !== instanceId),
    }
  })
}

export function addStageModuleInstance(
  layout: StageLayoutSet,
  moduleId: StageModuleId,
  sourceThreadId: string | null = null,
): StageLayoutSet {
  if (!MULTI_INSTANCE_MODULE_IDS.includes(moduleId)) {
    return restoreStageModule(layout, moduleId)
  }
  const allModules = [...layout.layers, ...layout.removed_layers]
    .flatMap((layer) => [...layer.modules, ...layer.removed_modules])
  let sequence = 2
  while (allModules.some((module) => module.instance_id === `${moduleId}:${sequence}`)) {
    sequence += 1
  }
  const instanceId = `${moduleId}:${sequence}`
  const offset = (sequence - 1) * 2
  const fallback = DEFAULT_MODULES[moduleId]
  return updateActiveLayer(layout, (layer) => ({
    ...layer,
    modules: [...layer.modules, clearOfOthers({
      ...fallback,
      instance_id: instanceId,
      source_thread_id: moduleId === 'conversation' ? sourceThreadId : undefined,
      conversation_mode: moduleId === 'conversation' ? 't3' : undefined,
      x: clamp(fallback.x + offset, 0, STAGE_COLUMNS - fallback.width),
      y: clamp(fallback.y + offset, 0, STAGE_ROWS - fallback.height),
    }, layer.modules)],
  }))
}

/** M3EX-28: a module added from the Library lands beside the layer's modules, never on top. */
function clearOfOthers(module: StageModuleLayout, others: readonly StageModuleLayout[]): StageModuleLayout {
  const overlaps = (other: StageModuleLayout) => module.x < other.x + other.width &&
    other.x < module.x + module.width && module.y < other.y + other.height && other.y < module.y + module.height
  if (!others.some(overlaps)) return module
  const right = Math.max(...others.map((other) => other.x + other.width)) + 2
  if (right + module.width <= STAGE_COLUMNS) {
    return { ...module, x: right, y: Math.min(...others.map((other) => other.y)) }
  }
  const below = Math.max(...others.map((other) => other.y + other.height)) + 2
  return {
    ...module,
    x: Math.min(...others.map((other) => other.x)),
    y: clamp(below, 0, STAGE_ROWS - module.height),
  }
}

/** PLAN M3OM / P2: posture is durable per conversation-module instance. */
export function setConversationMode(
  layout: StageLayoutSet,
  instanceId: string,
  mode: ConversationMode,
): StageLayoutSet {
  return updateActiveModule(layout, instanceId, (module) => (
    module.module_id === 'conversation'
      ? { ...module, conversation_mode: mode }
      : module
  ))
}

/** M3FX / F084: an explicit stack binding persists independently of geometry. */
export function setStageAttunementSource(
  layout: StageLayoutSet, instanceId: string, sourceId: string | null,
): StageLayoutSet {
  return {
    ...layout,
    scopes: { ...layout.scopes, [instanceId]: 'ATTUNED' },
    layers: layout.layers.map((layer) => ({
      ...layer,
      modules: layer.modules.map((module) => module.instance_id === instanceId
        ? { ...module, attunement_source_id: sourceId } : module),
    })),
  }
}

export function removeStageLayer(layout: StageLayoutSet, layerId: string): StageLayoutSet {
  const layer = layout.layers.find((item) => item.layer_id === layerId)
  if (layer === undefined) return layout
  const remaining = layout.layers.filter((item) => item.layer_id !== layerId)
  const replacement = remaining.length > 0 ? remaining : [emptyLayer()]
  const activeLayerId = replacement.some((item) => item.layer_id === layout.active_layer_id)
    ? layout.active_layer_id
    : replacement[0].layer_id
  return {
    ...cloneStageLayout(layout),
    active_layer_id: activeLayerId,
    layers: replacement.map(cloneLayer),
    removed_layers: [
      ...layout.removed_layers.filter((item) => item.layer_id !== layerId),
      cloneLayer(layer),
    ],
  }
}

export function restoreStageLayer(layout: StageLayoutSet, layerId: string): StageLayoutSet {
  const layer = layout.removed_layers.find((item) => item.layer_id === layerId)
  if (layer === undefined) return layout
  const layers = layout.layers.filter((item) => !isEmptyReplacement(item))
  const restoredLayers = [...layers.map(cloneLayer), cloneLayer(layer)].sort((left, right) => {
    const leftIndex = FACTORY_LAYER_IDS.indexOf(left.layer_id as typeof FACTORY_LAYER_IDS[number])
    const rightIndex = FACTORY_LAYER_IDS.indexOf(right.layer_id as typeof FACTORY_LAYER_IDS[number])
    if (leftIndex < 0) return rightIndex < 0 ? 0 : 1
    if (rightIndex < 0) return -1
    return leftIndex - rightIndex
  })
  return {
    ...cloneStageLayout(layout),
    active_layer_id: layer.layer_id,
    layers: restoredLayers,
    removed_layers: layout.removed_layers
      .filter((item) => item.layer_id !== layerId)
      .map(cloneLayer),
  }
}

export function fitStageCamera(
  viewportWidth: number,
  viewportHeight: number,
  modules: readonly StageModuleLayout[] = [],
): StageCamera {
  // M3EX-28: "Whole stage" fits the layer's modules; only an empty layer fits the canvas.
  const left = modules.length ? Math.min(...modules.map((module) => module.x)) : 0
  const top = modules.length ? Math.min(...modules.map((module) => module.y)) : 0
  const right = modules.length ? Math.max(...modules.map((module) => module.x + module.width)) : STAGE_COLUMNS
  const bottom = modules.length ? Math.max(...modules.map((module) => module.y + module.height)) : STAGE_ROWS
  const width = (right - left) * STAGE_UNIT_WIDTH
  const height = (bottom - top) * STAGE_UNIT_HEIGHT
  const zoom = clamp(
    Math.min((viewportWidth - 48) / width, (viewportHeight - 48) / height),
    STAGE_MIN_ZOOM,
    1,
  )
  return {
    x: Math.round((viewportWidth - width * zoom) / 2 - left * STAGE_UNIT_WIDTH * zoom),
    y: Math.round((viewportHeight - height * zoom) / 2 - top * STAGE_UNIT_HEIGHT * zoom),
    zoom,
  }
}

/** M3W5B-33 / Codex 16: a fresh Work layer opens readable in this window: the widest of
 * Threads + Conversation + Memory, Threads + Conversation, or Conversation alone that fits
 * at 75% or more, centered; else the Conversation fills the width if that reads at 75%. */
export function openingStageCamera(
  viewportWidth: number,
  viewportHeight: number,
  modules: readonly StageModuleLayout[],
): StageCamera {
  const byId = (ids: readonly string[]) => modules.filter((module) => ids.includes(module.module_id))
  const sets = [['threads', 'conversation', 'memory'], ['threads', 'conversation'], ['conversation']]
    .map(byId)
    .filter((set) => set.some((module) => module.module_id === 'conversation'))
  if (sets.length === 0) return fitStageCamera(viewportWidth, viewportHeight, modules)
  const frame = (set: readonly StageModuleLayout[], fitHeight: boolean) => {
    const left = Math.min(...set.map((module) => module.x)) * STAGE_UNIT_WIDTH
    const right = Math.max(...set.map((module) => module.x + module.width)) * STAGE_UNIT_WIDTH
    const top = Math.min(...set.map((module) => module.y)) * STAGE_UNIT_HEIGHT
    const bottom = Math.max(...set.map((module) => module.y + module.height)) * STAGE_UNIT_HEIGHT
    const zoom = Math.min(1, (viewportWidth - 48) / (right - left),
      fitHeight ? (viewportHeight - 48) / (bottom - top) : 1)
    // The rows below either fit whole or start under the window, never half under the recall bar.
    const below = modules.filter((module) => module.y * STAGE_UNIT_HEIGHT >= bottom)
    const nextTop = Math.min(...below.map((module) => module.y)) * STAGE_UNIT_HEIGHT
    const nextBottom = Math.max(...below.map((module) => module.y + module.height)) * STAGE_UNIT_HEIGHT
    const screenTop = below.length === 0 || 24 + (nextBottom - top) * zoom <= viewportHeight
      ? 24
      : Math.max(24, viewportHeight + 4 - (nextTop - top) * zoom)
    return { x: Math.round((viewportWidth - (right - left) * zoom) / 2 - left * zoom), y: Math.round(screenTop - top * zoom), zoom }
  }
  const readable = sets.map((set) => frame(set, true)).find((camera) => camera.zoom >= 0.75) ??
    frame(sets[sets.length - 1]!, false)
  // A phone-width window has no readable Stage frame; it keeps the factory camera (the Sheet reads).
  return readable.zoom >= 0.75 ? readable : FACTORY_STAGE_LAYOUT.layers[0]!.camera
}

const OPENING_CAMERA_STORAGE_KEY = 'osimos.stage.opening-camera.v1'

/** M3W5B-33: the Work layer is framed for this window until the owner moves its camera. A
 * camera still equal to the factory one, or to the last automatic frame, is re-framed for the
 * current window (load, resize, Reset); the first pan or zoom makes the camera the owner's. */
export function reframeUntouchedWork(
  layout: StageLayoutSet,
  viewportWidth: number,
  viewportHeight: number,
  storage: Storage,
): StageLayoutSet {
  if (layout.active_layer_id !== 'work' || viewportWidth <= 0 || viewportHeight <= 0) return layout
  const layer = activeStageLayer(layout)
  const same = (left: StageCamera, right: StageCamera | null) => right !== null &&
    left.x === right.x && left.y === right.y && left.zoom === right.zoom
  const automatic = readAutomaticCamera(storage)
  if (!same(layer.camera, FACTORY_STAGE_LAYOUT.layers[0]!.camera) && !same(layer.camera, automatic)) return layout
  const camera = openingStageCamera(viewportWidth, viewportHeight, layer.modules)
  if (same(layer.camera, camera)) return layout
  try {
    storage.setItem(OPENING_CAMERA_STORAGE_KEY, JSON.stringify(camera))
  } catch {
    // Without storage the frame is still applied; a reload frames it again from the factory camera.
  }
  return updateStageCamera(layout, camera)
}

function readAutomaticCamera(storage: Storage): StageCamera | null {
  try {
    return JSON.parse(storage.getItem(OPENING_CAMERA_STORAGE_KEY) ?? 'null') as StageCamera | null
  } catch {
    return null
  }
}

export function focusStageModule(
  module: StageModuleLayout,
  viewportWidth: number,
  viewportHeight: number,
  zoom: number,
): StageCamera {
  const normalizedZoom = clamp(zoom, STAGE_MIN_ZOOM, STAGE_MAX_ZOOM)
  const centerX = (module.x + module.width / 2) * STAGE_UNIT_WIDTH
  const centerY = (module.y + module.height / 2) * STAGE_UNIT_HEIGHT
  return {
    x: Math.round(viewportWidth / 2 - centerX * normalizedZoom),
    y: Math.round(viewportHeight / 2 - centerY * normalizedZoom),
    zoom: normalizedZoom,
  }
}

export function recoverStageModule(
  layout: StageLayoutSet,
  instanceId: string,
  viewportWidth: number,
  viewportHeight: number,
): StageLayoutSet {
  const layer = activeStageLayer(layout)
  const module = layer.modules.find((candidate) => candidate.instance_id === instanceId)
  if (module === undefined) return layout

  const focusZoom = Math.max(layer.camera.zoom, 0.72)
  const focusedCamera = focusStageModule(
    module,
    viewportWidth,
    viewportHeight,
    focusZoom,
  )
  if (!PHONE_REFLOW_MODULE_IDS.includes(module.module_id)) {
    return updateStageCamera(layout, focusedCamera)
  }
  if (
    viewportWidth <= STAGE_RECOVERY_INSET * 2 ||
    viewportHeight <= STAGE_RECOVERY_INSET * 2 ||
    moduleFitsViewport(
      module,
      focusedCamera,
      viewportWidth,
      viewportHeight,
      STAGE_RECOVERY_INSET,
    )
  ) {
    return updateStageCamera(layout, focusedCamera)
  }

  const maxWidth = Math.max(1, Math.floor(
    (viewportWidth - STAGE_RECOVERY_INSET * 2) /
    (STAGE_UNIT_WIDTH * STAGE_RECOVERY_ZOOM),
  ))
  const maxHeight = Math.max(1, Math.floor(
    (viewportHeight - STAGE_RECOVERY_INSET * 2) /
    (STAGE_UNIT_HEIGHT * STAGE_RECOVERY_ZOOM),
  ))
  const recovered = {
    ...module,
    width: Math.min(module.width, maxWidth),
    height: Math.min(module.height, maxHeight),
  }
  return updateActiveLayer(layout, (currentLayer) => ({
    ...currentLayer,
    camera: focusStageModule(
      recovered,
      viewportWidth,
      viewportHeight,
      STAGE_RECOVERY_ZOOM,
    ),
    modules: currentLayer.modules.map((candidate) => (
      candidate.instance_id === instanceId ? recovered : candidate
    )),
  }))
}

export function moduleFitsViewport(
  module: StageModuleLayout,
  camera: StageCamera,
  viewportWidth: number,
  viewportHeight: number,
  inset = 0,
): boolean {
  const left = camera.x + module.x * STAGE_UNIT_WIDTH * camera.zoom
  const top = camera.y + module.y * STAGE_UNIT_HEIGHT * camera.zoom
  const right = left + module.width * STAGE_UNIT_WIDTH * camera.zoom
  const bottom = top + module.height * STAGE_UNIT_HEIGHT * camera.zoom
  return (
    left >= inset &&
    top >= inset &&
    right <= viewportWidth - inset &&
    bottom <= viewportHeight - inset
  )
}

export function moduleIsOffscreen(
  module: StageModuleLayout,
  camera: StageCamera,
  viewportWidth: number,
  viewportHeight: number,
): boolean {
  const left = camera.x + module.x * STAGE_UNIT_WIDTH * camera.zoom
  const top = camera.y + module.y * STAGE_UNIT_HEIGHT * camera.zoom
  const right = left + module.width * STAGE_UNIT_WIDTH * camera.zoom
  const bottom = top + module.height * STAGE_UNIT_HEIGHT * camera.zoom
  return right < 0 || bottom < 0 || left > viewportWidth || top > viewportHeight
}

export function stageLayoutsEqual(left: StageLayoutSet, right: StageLayoutSet): boolean {
  return JSON.stringify(left) === JSON.stringify(right)
}

function updateActiveLayer(
  layout: StageLayoutSet,
  update: (layer: StageLayer) => StageLayer,
): StageLayoutSet {
  return {
    ...cloneStageLayout(layout),
    layers: layout.layers.map((layer) => (
      layer.layer_id === layout.active_layer_id ? update(cloneLayer(layer)) : cloneLayer(layer)
    )),
  }
}

function updateActiveModule(
  layout: StageLayoutSet,
  instanceId: string,
  update: (module: StageModuleLayout) => StageModuleLayout,
): StageLayoutSet {
  return updateActiveLayer(layout, (layer) => ({
    ...layer,
    modules: layer.modules.map((module) => (
      module.instance_id === instanceId ? update({ ...module }) : { ...module }
    )),
  }))
}

function cloneLayer(layer: StageLayer): StageLayer {
  return {
    ...layer,
    camera: { ...layer.camera },
    modules: layer.modules.map((module) => ({ ...module })),
    removed_modules: layer.removed_modules.map((module) => ({ ...module })),
  }
}

function emptyLayer(): StageLayer {
  return {
    layer_id: 'empty',
    name: 'Empty layer',
    camera: expandLegacyCamera({ x: 36, y: 30, zoom: 0.64 }),
    modules: [],
    removed_modules: [],
  }
}

function isEmptyReplacement(layer: StageLayer): boolean {
  return layer.layer_id === 'empty' && layer.modules.length === 0
}

function normalizeCamera(camera: StageCamera): StageCamera {
  return {
    x: Number.isFinite(camera.x) ? Math.round(camera.x) : 0,
    y: Number.isFinite(camera.y) ? Math.round(camera.y) : 0,
    zoom: clamp(camera.zoom, STAGE_MIN_ZOOM, STAGE_MAX_ZOOM),
  }
}

function parseStageLayout(raw: string | null): StageLayoutSet | null {
  const parsed = parseStageLayoutVersion(raw, 5, STAGE_COLUMNS, STAGE_ROWS)
  return parsed === null ? null : addMemoryIngestToExistingLayout(parsed as StageLayoutSet)
}

function parseStageLayoutVersion(
  raw: string | null,
  version: 2 | 3 | 4 | 5,
  columns: number,
  rows: number,
): ParsedStageLayout | null {
  if (raw === null) return null
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (!isRecord(value) || value.version !== version || !Array.isArray(value.layers)) return null
  const context: ParseContext = {
    version,
    legacy_conversation_instances: new Map(),
    next_conversation_instance: 1,
  }
  const layers = value.layers.map((layer) => parseLayer(layer, columns, rows, context))
  const removedLayers = Array.isArray(value.removed_layers)
    ? value.removed_layers.map((layer) => parseLayer(layer, columns, rows, context))
    : []
  if (
    layers.length === 0 ||
    layers.some((layer) => layer === null) ||
    removedLayers.some((layer) => layer === null) ||
    typeof value.active_layer_id !== 'string' ||
    !layers.some((layer) => layer?.layer_id === value.active_layer_id)
  ) return null
  const allLayers = [...layers, ...removedLayers] as StageLayer[]
  if (new Set(allLayers.map((layer) => layer.layer_id)).size !== allLayers.length) return null
  const allInstances = allLayers.flatMap((layer) => [
    ...layer.modules,
    ...layer.removed_modules,
  ])
  if (new Set(allInstances.map((module) => module.instance_id)).size !== allInstances.length) {
    return null
  }
  return {
    version,
    active_layer_id: value.active_layer_id,
    layers: layers as StageLayer[],
    removed_layers: removedLayers as StageLayer[],
    scopes: parseScopes(value.scopes, context.legacy_conversation_instances),
  }
}

interface ParseContext {
  version: 2 | 3 | 4 | 5
  legacy_conversation_instances: Map<string, string>
  next_conversation_instance: number
}

function parseLayer(
  value: unknown,
  columns: number,
  rows: number,
  context: ParseContext,
): StageLayer | null {
  if (
    !isRecord(value) ||
    typeof value.layer_id !== 'string' || value.layer_id.trim() === '' ||
    typeof value.name !== 'string' || value.name.trim() === '' ||
    !isRecord(value.camera) ||
    typeof value.camera.x !== 'number' || typeof value.camera.y !== 'number' ||
    typeof value.camera.zoom !== 'number' ||
    !Array.isArray(value.modules) || !Array.isArray(value.removed_modules)
  ) return null
  const modules = value.modules.map((module) => parseModule(module, columns, rows, context))
  const removedModules = value.removed_modules.map((module) => parseModule(module, columns, rows, context))
  if (
    modules.some((module) => module === null) ||
    removedModules.some((module) => module === null)
  ) return null
  const allModules = [...modules, ...removedModules] as StageModuleLayout[]
  if (new Set(allModules.map((module) => module.instance_id)).size !== allModules.length) return null
  return {
    layer_id: value.layer_id,
    name: value.name,
    camera: normalizeCamera(value.camera as unknown as StageCamera),
    modules: modules as StageModuleLayout[],
    removed_modules: removedModules as StageModuleLayout[],
  }
}

function parseModule(
  value: unknown,
  columns: number,
  rows: number,
  context: ParseContext,
): StageModuleLayout | null {
  const rawModuleId = isRecord(value) ? value.module_id : null
  const legacyConversationMode = rawModuleId === 'chat'
    ? 'focused'
    : rawModuleId === 'deck'
      ? 'stack'
      : null
  if (
    !isRecord(value) ||
    (!isStageModuleId(rawModuleId) && legacyConversationMode === null) ||
    (context.version === 5 && legacyConversationMode !== null) ||
    !Number.isInteger(value.x) || !Number.isInteger(value.y) ||
    !Number.isInteger(value.width) || !Number.isInteger(value.height) ||
    (value.x as number) < 0 || (value.y as number) < 0 ||
    (value.width as number) < 1 || (value.height as number) < 1 ||
    (value.x as number) + (value.width as number) > columns ||
    (value.y as number) + (value.height as number) > rows
  ) return null
  const rawInstanceId = context.version >= 4 ? value.instance_id : rawModuleId
  if (typeof rawInstanceId !== 'string' || (
    !/^[a-z_]+(?::[1-9][0-9]*)?$/.test(rawInstanceId)
    && !installedRackPlugins.some((plugin) => plugin.id === rawInstanceId && plugin.id === rawModuleId)
  )) {
    return null
  }
  if (
    Object.hasOwn(value, 'source_thread_id') &&
    value.source_thread_id !== null &&
    typeof value.source_thread_id !== 'string'
  ) return null
  if (value.attunement_source_id != null && typeof value.attunement_source_id !== 'string') return null
  let instanceId = rawInstanceId
  let moduleId = rawModuleId as StageModuleId
  let conversationMode: ConversationMode | undefined
  if (legacyConversationMode !== null) {
    moduleId = 'conversation'
    conversationMode = legacyConversationMode
    const existing = context.legacy_conversation_instances.get(rawInstanceId)
    if (existing !== undefined) {
      instanceId = existing
    } else {
      const sequence = context.next_conversation_instance++
      instanceId = sequence === 1 ? 'conversation' : `conversation:${sequence}`
      context.legacy_conversation_instances.set(rawInstanceId, instanceId)
    }
  } else if (moduleId === 'conversation') {
    const mode = value.conversation_mode
    if (mode !== 't3' && mode !== 'focused' && mode !== 'stack') return null
    conversationMode = mode
  }
  return {
    instance_id: instanceId,
    module_id: moduleId,
    source_thread_id: value.source_thread_id as string | null | undefined,
    ...(value.attunement_source_id == null ? {} : { attunement_source_id: value.attunement_source_id as string }),
    conversation_mode: conversationMode,
    x: value.x as number,
    y: value.y as number,
    width: value.width as number,
    height: value.height as number,
  }
}

function upgradeStageLayout(layout: ParsedStageLayout): StageLayoutSet {
  return addMemoryIngestToExistingLayout({
    version: 5,
    active_layer_id: layout.active_layer_id,
    layers: layout.layers.map(cloneLayer),
    removed_layers: layout.removed_layers.map(cloneLayer),
    scopes: Object.fromEntries(Object.entries(layout.scopes).map(([key, scope]) => [
      key,
      scope === 'GLOBAL' ? 'GLOBAL' : 'ATTUNED',
    ])),
  })
}

function expandLegacyStageLayout(layout: ParsedStageLayout): StageLayoutSet {
  const expandLayer = (layer: StageLayer): StageLayer => ({
    ...layer,
    camera: expandLegacyCamera(layer.camera),
    modules: layer.modules.map(expandLegacyModule),
    removed_modules: layer.removed_modules.map(expandLegacyModule),
  })
  return addMemoryIngestToExistingLayout({
    version: 5,
    active_layer_id: layout.active_layer_id,
    layers: layout.layers.map(expandLayer),
    removed_layers: layout.removed_layers.map(expandLayer),
    scopes: { ...layout.scopes },
  })
}

function addMemoryIngestToExistingLayout(layout: StageLayoutSet): StageLayoutSet {
  layout = addFactoryRemovedModuleToExistingLayout(layout, 'jobs', 'work')
  layout = addFactoryRemovedModuleToExistingLayout(layout, 'security', 'work')
  layout = addFactoryRemovedModuleToExistingLayout(layout, 'profiler', 'work')
  layout = addFactoryRemovedModuleToExistingLayout(addFactoryRemovedModuleToExistingLayout(layout, 'farm', 'graph'), 'roots', 'graph')
  return addFactoryRemovedModuleToExistingLayout(
    addFactoryModuleToExistingLayout(
      addFactoryModuleToExistingLayout(layout, 'palace_queue', 'work'),
      'conversation',
      'work',
    ),
    'palace_nebula',
    'graph',
  )
}

function addFactoryRemovedModuleToExistingLayout(
  layout: StageLayoutSet,
  moduleId: StageModuleId,
  preferredLayerId: string,
): StageLayoutSet {
  const alreadyPlaced = [...layout.layers, ...layout.removed_layers].some((layer) =>
    [...layer.modules, ...layer.removed_modules].some((module) => module.module_id === moduleId)
  )
  if (alreadyPlaced) return layout
  const targetLayerId = layout.layers.some((layer) => layer.layer_id === preferredLayerId)
    ? preferredLayerId
    : layout.active_layer_id
  return {
    ...cloneStageLayout(layout),
    layers: layout.layers.map((layer) => layer.layer_id === targetLayerId
      ? { ...cloneLayer(layer), removed_modules: [...layer.removed_modules.map((module) => ({ ...module })), { ...DEFAULT_MODULES[moduleId] }] }
      : cloneLayer(layer)),
  }
}

function addFactoryModuleToExistingLayout(
  layout: StageLayoutSet,
  moduleId: StageModuleId,
  preferredLayerId: string,
): StageLayoutSet {
  const alreadyPlaced = [...layout.layers, ...layout.removed_layers].some((layer) =>
    [...layer.modules, ...layer.removed_modules].some(
      (module) => module.module_id === moduleId,
    )
  )
  if (alreadyPlaced) return layout
  const targetLayerId = layout.layers.some((layer) => layer.layer_id === preferredLayerId)
    ? preferredLayerId
    : layout.active_layer_id
  return {
    ...cloneStageLayout(layout),
    layers: layout.layers.map((layer) => layer.layer_id === targetLayerId
      ? {
          ...cloneLayer(layer),
          modules: [
            ...layer.modules.map((module) => ({ ...module })),
            { ...DEFAULT_MODULES[moduleId] },
          ],
        }
      : cloneLayer(layer)),
  }
}

function expandLegacyModule(module: StageModuleLayout): StageModuleLayout {
  return {
    ...module,
    x: STAGE_ORIGIN_X + module.x * STAGE_COORDINATE_SCALE,
    y: STAGE_ORIGIN_Y + module.y * STAGE_COORDINATE_SCALE,
    width: module.width * STAGE_COORDINATE_SCALE,
    height: module.height * STAGE_COORDINATE_SCALE,
  }
}

function expandLegacyCamera(camera: StageCamera): StageCamera {
  return normalizeCamera({
    x: camera.x - STAGE_ORIGIN_X * STAGE_UNIT_WIDTH * camera.zoom,
    y: camera.y - STAGE_ORIGIN_Y * STAGE_UNIT_HEIGHT * camera.zoom,
    zoom: camera.zoom,
  })
}

function parseLegacyRackLayout(raw: string | null): StageLayoutSet | null {
  if (raw === null) return null
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (!isRecord(value) || value.version !== 1 || !Array.isArray(value.modules)) return null
  const layout = cloneFactoryStageLayout()
  const work = layout.layers[0]
  const chat = work.modules.find(module => module.module_id === 'conversation')
  if (chat) chat.conversation_mode = 'focused'
  let x = STAGE_ORIGIN_X + STAGE_COORDINATE_SCALE
  for (const item of [...value.modules].sort(legacyOrder)) {
    if (!isRecord(item) || !isLegacyRackModuleId(item.module_id) || !Number.isInteger(item.width)) {
      return null
    }
    const moduleId = item.module_id === 'chat' ? 'conversation' : item.module_id
    const module = work.modules.find((candidate) => candidate.module_id === moduleId)
    if (module === undefined) return null
    module.x = x
    module.width = (item.width as number) * STAGE_COORDINATE_SCALE
    x += module.width
  }
  if (Array.isArray(value.strips)) {
    x = STAGE_ORIGIN_X + STAGE_COORDINATE_SCALE
    for (const item of [...value.strips].sort(legacyOrder)) {
      if (!isRecord(item) || !isStageModuleId(item.module_id) || !Number.isInteger(item.width)) {
        return null
      }
      const module = work.modules.find((candidate) => candidate.module_id === item.module_id)
      if (module === undefined) return null
      module.x = x
      module.width = (item.width as number) * STAGE_COORDINATE_SCALE
      x += module.width
    }
  }
  layout.scopes = parseScopes(value.scopes, new Map([['chat', 'conversation']]))
  return layout
}

function legacyOrder(left: unknown, right: unknown): number {
  if (!isRecord(left) || !isRecord(right)) return 0
  return Number(left.order ?? 0) - Number(right.order ?? 0)
}

function parseScopes(
  value: unknown,
  legacyConversationInstances: ReadonlyMap<string, string> = new Map(),
): Record<string, RackScope> {
  const scopes = { ...DEFAULT_SCOPES }
  if (!isRecord(value)) return scopes
  for (const key of Object.keys(value)) {
    const migratedKey = legacyConversationInstances.get(key) ?? key
    if (value[key] === 'GLOBAL') scopes[migratedKey] = 'GLOBAL'
    if (value[key] === 'ATTUNED' || value[key] === 'CURRENT') scopes[migratedKey] = 'ATTUNED'
  }
  return scopes
}

function isStageModuleId(value: unknown): value is StageModuleId {
  return installedRackPlugins.some((plugin) => plugin.id === value) || value === 'threads' || value === 'conversation' || value === 'memory' ||
    value === 'vitals' || value === 'palace_state' || value === 'context_bars' || value === 'memory_graph' || value === 'palace_nebula' || value === 'farm' || value === 'roots' ||
    value === 'injection_console' || value === 'palace_queue' || value === 'recipe' || value === 'jobs' || value === 'security' || value === 'profiler'
}

function isLegacyRackModuleId(value: unknown): value is 'threads' | 'chat' | 'memory' {
  return value === 'threads' || value === 'chat' || value === 'memory'
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.max(minimum, Math.min(maximum, value))
}
