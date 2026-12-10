import { memoryAvailable, moduleAvailable } from './memoryAvailable.ts'
import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  type CSSProperties,
  type SetStateAction,
  type ChangeEvent,
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react'

import { AssistantMarkdown } from './AssistantMarkdown'
import { ConversationMemory, ConversationPicker } from './ConversationMemory'
import { conversationTarget, useMemoryCatalog } from './memoryConversations'
import { ReplyReader } from './ReplyReader'
import { failureMessage, RequestFailure, serverMessage } from './requestFailure'
import { OutLoud } from './OutLoud'
import { T3Conversation, T3Voice } from './T3Conversation'
import { browserScreenshotDataUrl, elideBinaryPayload, toolCallLines } from './runEventDisplay'
import { SymphonyDeliberationCard, SymphonyResultCard, SymphonyStatusCard } from './SymphonyCards'
import { MemoryGate } from './MemoryGate'
import { MemoryPanel } from './MemoryPanel'
import { MemoryRestore } from './MemoryRestore'
import { AgentPolicies } from './AgentPolicies'
import { AgentPrompts } from './AgentPrompts'
import { SpendWallSettings } from './SpendWallSettings'
import { ToolInventory, ToolsetSettings } from './ToolControls'
import { RewindControl } from './RewindControl'
import { markProposalSeen } from './deckSeen'
import { RackPluginUpload } from './RackPluginUpload'
import { MemoryGraph } from './MemoryGraph'
import { PalaceNebula } from './PalaceNebula'
import { WorkVisualization } from './WorkVisualization'
import { ProfilerModule } from './ProfilerModule'
import { InjectionConsole } from './InjectionConsole'
import { RecipeModule } from './RecipeModule'
import { JobsModule } from './JobsModule'
import { SecurityModule } from './SecurityModule'
import { SymphonyDeck, latestDeckStacks, type DeckStack } from './SymphonyDeck'
import { ModelDevice, ModelSwitch, useModelBrowser } from './ModelDevice'
import { threadModelMark } from './modelBrowser'
import { VitalsModule } from './VitalsModule'
import { SpendStrip } from './SpendStrip'
import { PalaceStateModule } from './PalaceStateModule'
import { CuratorProposal } from './CuratorProposal'
import { ContextBars } from './ContextBars'
import { CompactionRecord } from './CompactionRecord'
import {
  IMAGE_ACCEPT,
  ImageInputError,
  formatImageBytes,
  prepareImage,
  type PendingImage,
} from './imageInput'
import type {
  AssistantTranscriptMessage,
  ChatMessage,
  ImageAttachmentView,
  ImageMediaType,
  JsonValue,
  ThreadCatalogEntry,
  UserMessageState,
} from './protocol'
import {
  RackRuntime,
  RackApiProvider,
  RACK_MANIFESTS,
  clearRackSelection,
  createHostPluginApi,
  isRackModuleId,
  useRackHostSnapshot,
  useRackHostSelection,
  useRackPlugin,
  useRackSelection,
  useRackSnapshot,
  type RackMemoryPanelState,
  type RackModuleId,
  type RackModuleManifest,
} from './rack'
import {
  RackPluginIframe,
  RackRemoteProvider,
} from './rackBridge'
import { publishRackResize } from './rackEvents'
import {
  FACTORY_STAGE_LAYOUT,
  STAGE_COLUMNS,
  STAGE_FINE_GRID_SIZE,
  STAGE_MAX_ZOOM,
  STAGE_MIN_ZOOM,
  STAGE_MODULE_IDS,
  MULTI_INSTANCE_MODULE_IDS,
  STAGE_ROWS,
  STAGE_UNIT_HEIGHT,
  STAGE_UNIT_WIDTH,
  activeStageLayer,
  addStageModuleInstance,
  cloneFactoryStageLayout,
  cloneStageLayout,
  createStageLayer,
  fitStageCamera,
  focusStageModule,
  loadSavedStageSet,
  loadStageLayout,
  moduleIsOffscreen,
  moveStageModule,
  persistStageLayout,
  recoverStageModule,
  removeStageLayer,
  removeStageModule,
  resizeStageModule,
  restoreStageLayer,
  restoreStageModule,
  saveStageSet,
  selectStageLayer,
  setConversationMode,
  setStageAttunementSource,
  stageLayoutsEqual,
  updateStageCamera,
  reframeUntouchedWork,
  type StageCamera,
  type ConversationMode,
  type StageLayoutSet,
  type StageLayer,
  type StageModuleId,
  type StageModuleLayout,
} from './stageLayout'
import type { RackScope } from './rackLayout'
import {
  rackResizeDirections,
  type RackResizeDirection,
} from './rackModuleTemplate'
import { distinctThreadTitles, isLegacyFixtureTitle, visibleThreadTitle } from './threadTitles'
import { ProjectSelector } from './ProjectSelector'
import { locationInProject, projectGroups } from './projectPath'
import {
  THEMES,
  applyTheme,
  loadTheme,
  type ThemeId,
} from './themes'
import {
  loadColorways,
  pressImage,
  saveColorways,
  type PressedColorway,
  type SeamColorEntry,
} from './platePress.ts'
import seamColorsRaw from './themes/seam-colors.json?raw'
import {
  rackDrawerModule,
  rackModuleSelectionIsOpen,
} from './graphOverlaySelection'
import { ownerConnectionCopy, type PalaceStatus } from './surfaceHonesty'
import { ControlTooltip } from './ControlTooltip'
import { spatialAddresses, type SpatialSelectionContext } from './spatialSelection'
import {
  attunementBadge,
  loadStickyAttunementPicks,
  persistStickyAttunementPicks,
  resolveAttunements,
  type AttunementTarget,
  type StickyAttunementPick,
} from './attunement'
import { ActionIcon, Button, Confirm, ConfirmButton, Select, TextField, Toggle } from './kit'

const EMPTY_MESSAGES: ChatMessage[] = []
const SEAM_COLORS = (JSON.parse(seamColorsRaw) as { colors: SeamColorEntry[] }).colors
const EMPTY_MEMORY_PANEL: RackMemoryPanelState = {
  items: [],
  total: 0,
  status: 'idle',
  pending: null,
  lastResponse: null,
  completedEditRequestId: null,
}

const DISMISSIBLE_OVERLAY_CLASSES = {
  thread_end: 'rack-overlay-module--thread-end',
  model_device: 'rack-overlay-module--model-device',
} as const

type DismissibleOverlayModuleId = keyof typeof DISMISSIBLE_OVERLAY_CLASSES

interface TranscriptBackupState {
  enabled: boolean
  state: string
  record_count: number | null
  latest_received_at: string | null
  error: string | null
}

function shortId(value: string): string {
  return value.slice(0, 8).toUpperCase()
}

function secureRandom(): number {
  const value = new Uint32Array(1)
  globalThis.crypto.getRandomValues(value)
  return value[0] / 0x1_0000_0000
}

function resizeDirectionName(direction: RackResizeDirection): string {
  return ({
    n: 'top edge',
    e: 'right edge',
    s: 'bottom edge',
    w: 'left edge',
    ne: 'top-right corner',
    se: 'bottom-right corner',
    sw: 'bottom-left corner',
    nw: 'top-left corner',
  } as const)[direction]
}

function terminalCopy(reason: UserMessageState): string | null {
  switch (reason) {
    case 'cancelled':
      return 'Stopped · partial kept'
    case 'budget_exceeded':
      return 'Turn limit reached · partial kept'
    case 'error':
      return 'The answer could not finish. Try sending the prompt again; the partial answer is kept.'
    default:
      return null
  }
}

/** F198: a run paused without a memory gate waits at a spend wall or on a Deck boundary card. */
function pausedAt(messages: ChatMessage[]): string {
  const card = messages.flatMap((message) => message.role === 'assistant' ? message.events : [])
    .filter((event) => event.event_kind === 'boundary_card').at(-1)
  return card !== undefined && card.wall !== 'spend' ? 'On the Deck' : 'Spend paused'
}

function messageStatus(
  message: AssistantTranscriptMessage,
  state: UserMessageState | undefined,
  activeRunId: string | undefined,
  activeState: string | undefined,
): string | null {
  if (activeRunId === message.run_id) {
    if (activeState === 'cancelling') {
      return 'Stopping'
    }
    if (activeState === 'waiting_gate') {
      const card = message.events.filter((event) => event.event_kind === 'boundary_card').at(-1)
      return card === undefined
        ? 'Waiting for memory review'
        : card.wall === 'spend' ? 'Paused at spend wall' : 'Waiting on the Deck'
    }
    return 'Streaming'
  }
  if (state === 'error') {
    const providerRefusal = message.events.find((event) => event.event_kind === 'provider_refusal')
    if (providerRefusal?.classification === 'context_length') {
      return 'The model ran out of context. Shorten the prompt or choose a larger model.'
    }
    if (providerRefusal?.classification === 'provider_refusal') {
      return 'The model provider refused this turn. Revise the prompt or choose another model.'
    }
    const failure = message.events.find((event) => event.event_kind === 'run_error')
    if (typeof failure?.message === 'string') {
      return `${serverMessage(failure.message, 'The answer could not finish. Try sending the prompt again.')}${message.content.trim() ? ' Partial answer kept.' : ''}`
    }
  }
  if (state === 'budget_exceeded') {
    // F134 (M3EX-03): name the per-turn ceiling that stopped the run and the way on.
    const limit = turnLimit(message)
    if (limit !== null) {
      return `Stopped at this turn's ${limit} limit · partial kept · send "continue" to go on`
    }
  }
  return state === undefined ? (message.partial ? 'Partial' : null) : terminalCopy(state)
}

function turnLimit(message: AssistantTranscriptMessage | undefined): string | null {
  const event = message?.events.filter((item) => item.event_kind === 'turn_limit').at(-1)
  if (event?.reached === 'tokens' && typeof event.total_tokens_limit === 'number') {
    return `${event.total_tokens_limit.toLocaleString('en-US')}-token`
  }
  return typeof event?.request_limit === 'number' ? `${event.request_limit}-request` : null
}

function reframeWork(layout: StageLayoutSet, size: { width: number, height: number }): StageLayoutSet {
  try {
    return reframeUntouchedWork(layout, size.width, size.height, globalThis.localStorage)
  } catch {
    return layout
  }
}

function layerAvailable(layer: StageLayer) {
  return memoryAvailable || !['graph', 'injection'].includes(layer.layer_id) ||
    layer.modules.some(m => moduleAvailable(m.module_id))
}

function selectAvailableLayer(layout: StageLayoutSet): StageLayoutSet {
  if (layerAvailable(activeStageLayer(layout))) return layout
  const first = layout.layers.find(layerAvailable)
  return first ? selectStageLayer(layout, first.layer_id) : createStageLayer(layout)
}

function initialRackLayout(): StageLayoutSet {
  try {
    return selectAvailableLayer(loadStageLayout(globalThis.localStorage))
  } catch {
    return cloneFactoryStageLayout()
  }
}

function initialSavedRackSet(): StageLayoutSet | null {
  try {
    return loadSavedStageSet(globalThis.localStorage)
  } catch {
    return null
  }
}

// M3EX-27: Sheet or Stage is the owner's choice and survives a reload.
const SHEET_MODE_STORAGE_KEY = 'osimos.stage.sheet-mode.v1'

// FL-160: the spend strip opens to its graphs on demand (one summary line at a glance) and stays as left.
const SPEND_STRIP_STORAGE_KEY = 'osimos.spend-strip.open.v1'

function initialSpendStripOpen(): boolean {
  try {
    return globalThis.localStorage.getItem(SPEND_STRIP_STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

function initialSheetMode(): boolean {
  try {
    return globalThis.localStorage.getItem(SHEET_MODE_STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

function initialTheme(): ThemeId {
  try {
    return loadTheme(globalThis.localStorage)
  } catch {
    return 'neo-noir'
  }
}

function initialColorways(): PressedColorway[] {
  try {
    return loadColorways(globalThis.localStorage)
  } catch {
    return []
  }
}

function initialStickyAttunements(): Record<string, StickyAttunementPick> {
  try {
    return loadStickyAttunementPicks(globalThis.localStorage)
  } catch {
    return {}
  }
}

function App() {
  const privatePhone = document.documentElement.dataset.privatePhone === 'on'
  const [phone, setPhone] = useState(() => matchMedia('(max-width: 599px)').matches)
  useEffect(() => {
    const media = matchMedia('(max-width: 599px)')
    const resize = () => setPhone(media.matches)
    media.addEventListener('change', resize)
    return () => media.removeEventListener('change', resize)
  }, [])
  const requestedModule = new URLSearchParams(globalThis.location.search).get('rack_module')
  const isRemoteModule = !privatePhone && isRackModuleId(requestedModule)
  const [keyFile, setKeyFile] = useState<string | null | undefined>(undefined)
  useEffect(() => {
    if (isRemoteModule) return
    let live = true
    void fetch('/v1/identity').then(r => r.json()).then(identity => {
      if (live) setKeyFile(typeof identity.chat_key_file === 'string' ? identity.chat_key_file : null)
    }).catch(() => { if (live) setKeyFile(null) })
    return () => { live = false }
  }, [isRemoteModule])
  const isRegressionFixture = useVerifiedRegressionFixture(!isRemoteModule)
  if (isRemoteModule && !moduleAvailable(requestedModule)) return null
  if (isRemoteModule) {
    return (
      <>
        <RackRemoteApp moduleId={requestedModule} />
        <ControlTooltip />
      </>
    )
  }
  if (isRegressionFixture === null) {
    return (
      <main className="fixture-verification" role="status">
        Verifying the isolated regression fixture…
      </main>
    )
  }
  return (
    <>
      <RackRuntime>
        {privatePhone ? <PhoneConversation privatePhone /> : keyFile !== undefined && (phone && !keyFile ? <PhoneConversation /> : <RackWorkspace isRegressionFixture={isRegressionFixture} keyFile={keyFile} />)}
      </RackRuntime>
      <ControlTooltip />
    </>
  )
}

function PhoneConversation({ privatePhone = false }: { privatePhone?: boolean }) {
  const [t3Ready, setT3Ready] = useState(false)
  const [agentsOpen, setAgentsOpen] = useState(false)
  const [bound, setBound] = useState<string | null>(null)
  const [voice, setVoice] = useState(false)
  const [controlsOpen, setControlsOpen] = useState(() => new URLSearchParams(location.search).has('out_loud'))
  const showVoice = controlsOpen || voice
  const voiceChanged = useCallback((active: boolean) => {
    setVoice(active)
    if (active) setControlsOpen(false)
  }, [])
  const gateApi = useMemo(() => createHostPluginApi(RACK_MANIFESTS.gate, null), [])
  if (privatePhone) return <main className="phone-conversation">
    <T3Conversation privatePhone onBound={setBound} onReady={setT3Ready} focused={null}
      gate={memoryAvailable && <RackApiProvider api={gateApi}><GateModule /></RackApiProvider>} />
  </main>
  return <main className="phone-conversation">
    <T3Conversation onBound={setBound} onReady={setT3Ready}
      focused={<RackPluginIframe manifest={RACK_MANIFESTS.conversation} conversationMode="focused" theme={initialTheme()} />}
      gate={memoryAvailable && <RackPluginIframe manifest={RACK_MANIFESTS.gate} theme={initialTheme()} />} />
    <Button className="phone-agents-toggle" action="settings" iconOnly aria-label="Agent settings"
      aria-expanded={agentsOpen} onClick={() => setAgentsOpen(open => !open)} />
    {agentsOpen && <aside className="app-settings-panel app-settings-agents" aria-label="Agent settings">
      <header><strong>Settings · Agents</strong><Button action="close" iconOnly aria-label="Close agent settings" onClick={() => setAgentsOpen(false)} /></header>
      <AgentPrompts />
    </aside>}
    <Button className="phone-voice-toggle" action="listen" iconOnly type="button"
      aria-label="Out Loud controls" aria-controls="phone-voice" aria-expanded={showVoice} hidden={!t3Ready || voice}
      onClick={() => setControlsOpen(open => !open)} />
    <div id="phone-voice" className="phone-voice" hidden={!t3Ready || !showVoice}><RackPluginIframe manifest={RACK_MANIFESTS.conversation}
      conversationMode="t3" voiceTarget={bound} onVoiceActive={voiceChanged} theme={initialTheme()} /></div>
  </main>
}

function useVerifiedRegressionFixture(enabled: boolean): boolean | null {
  const requestedFixture = new URLSearchParams(globalThis.location.search).get('fixture')
  const markerRequested = requestedFixture !== null && /^[A-Z][A-Z0-9]* REGRESSION$/.test(requestedFixture)
  const [isVerified, setIsVerified] = useState<boolean | null>(
    enabled && markerRequested ? null : false,
  )

  useEffect(() => {
    if (!enabled || !markerRequested) {
      return
    }
    const controller = new AbortController()
    let active = true
    void globalThis.fetch('/__scenario__/identity', {
      cache: 'no-store',
      credentials: 'same-origin',
      signal: controller.signal,
    }).then(async (response) => {
      if (!response.ok) {
        if (active) {
          setIsVerified(false)
        }
        return
      }
      const identity: unknown = await response.json()
      const verified = (
        typeof identity === 'object' &&
        identity !== null &&
        'fixture' in identity &&
        identity.fixture === requestedFixture &&
        'deterministic' in identity &&
        identity.deterministic === true
      )
      if (active) {
        setIsVerified(verified)
      }
    }).catch(() => {
      // Only the isolated regression server owns this opt-in identity route.
      if (active) {
        setIsVerified(false)
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [enabled, markerRequested, requestedFixture])

  return isVerified
}

function RackWorkspace({ isRegressionFixture, keyFile }: { isRegressionFixture: boolean; keyFile: string | null }) {
  const {rows: memoryRows, selected: memoryId, setSelected: setMemoryId} = useMemoryCatalog()
  const memoryTarget = useMemo(() => {
    const row = memoryRows.find(r => r.thread_id === memoryId)
    return row ? conversationTarget(row) : null
  }, [memoryRows, memoryId])
  const snapshot = useRackHostSnapshot()
  const selection = useRackHostSelection()
  const [layout, setLayout] = useReducer(
    (current: StageLayoutSet, change: SetStateAction<StageLayoutSet>) =>
      selectAvailableLayer(typeof change === 'function' ? change(current) : change),
    undefined, initialRackLayout,
  )
  const [savedSet, setSavedSet] = useState<StageLayoutSet | null>(initialSavedRackSet)
  const [theme, setTheme] = useState<ThemeId>(initialTheme)
  const [colorways, setColorways] = useState<PressedColorway[]>(initialColorways)
  const [platePressStatus, setPlatePressStatus] = useState<string | null>(null)
  const [platePressBusy, setPlatePressBusy] = useState(false)
  const plateInputRef = useRef<HTMLInputElement>(null)
  const [settingsTab, setSettingsTab] = useState<'General' | 'Agents'>('General')
  const [appSettingsOpen, setAppSettingsOpen] = useState(false)
  const [transcriptBackup, setTranscriptBackup] = useState<TranscriptBackupState | null>(null)
  const [transcriptBackupBusy, setTranscriptBackupBusy] = useState(false)
  const [pointerActive, setPointerActive] = useState(false)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const [sheetMode, setSheetMode] = useState(initialSheetMode)
  const [spendStripOpen, setSpendStripOpen] = useState(initialSpendStripOpen)
  const [viewportSize, setViewportSize] = useState({ width: 0, height: 0 })
  const viewportRef = useRef<HTMLDivElement>(null)
  const initialAttunementPicks = useMemo(() => initialStickyAttunements(), [])
  const stickyAttunements = useRef<Record<string, StickyAttunementPick>>(
    initialAttunementPicks,
  )
  const journaledAttunementPicks = useRef(new Set<string>())
  const visibleLayers = layout.layers.filter(layerAvailable)
  const removedLayers = layout.removed_layers.filter(layerAvailable)
  const active = activeStageLayer(layout)
  const layer = memoryAvailable ? active : { ...active, modules: active.modules.filter(m => moduleAvailable(m.module_id)),
    removed_modules: active.removed_modules.filter(m => moduleAvailable(m.module_id)) }
  const frameAddresses = spatialAddresses(layer.layer_id, layer.modules.map((module) => ({
    ...module,
    module_id: module.instance_id,
  })))
  const attunements = useMemo(() => resolveAttunements(
    layout,
    snapshot.catalog.map((thread) => ({
      thread_id: thread.thread_id,
      title: visibleThreadTitle(thread.title),
    })),
    snapshot.selectedThreadId,
    // The resolver owns sticky tie identity between renders; layout changes invalidate its signature.
    // eslint-disable-next-line react-hooks/refs
    stickyAttunements.current,
    secureRandom,
  ), [layout, snapshot.catalog, snapshot.selectedThreadId])
  const selectedThread = snapshot.selectedThreadId === null
    ? null
    : snapshot.threads[snapshot.selectedThreadId]
  const openGate = memoryAvailable ? selectedThread?.openGate ?? null : null
  const drawerModule = rackDrawerModule(selection)
  const dismissibleOverlay = drawerModule !== null && drawerModule in DISMISSIBLE_OVERLAY_CLASSES
    ? drawerModule as DismissibleOverlayModuleId
    : null
  const offscreenModules = layer.modules.filter((module) => moduleIsOffscreen(
    module,
    layer.camera,
    viewportSize.width,
    viewportSize.height,
  ))
  const [requestedReview, setRequestedReview] = useState<string | null>(null)
  useEffect(() => {
    const show = (event: Event) => setRequestedReview((event as CustomEvent<string>).detail)
    window.addEventListener('osimos.memory.review', show)
    return () => window.removeEventListener('osimos.memory.review', show)
  }, [])
  const reviewModule = openGate && openGate.run_id === requestedReview ? undefined : layer.modules.find(module => module.conversation_mode === 't3' &&
    (sheetMode || !offscreenModules.includes(module)))?.instance_id
  const selectedColorway = colorways.find((colorway) => colorway.id === theme) ?? null
  const stageCanvasStyle = {
    width: STAGE_COLUMNS * STAGE_UNIT_WIDTH,
    height: STAGE_ROWS * STAGE_UNIT_HEIGHT,
    transform: `translate(${layer.camera.x}px, ${layer.camera.y}px) scale(${layer.camera.zoom})`,
    '--stage-fine-grid-size': `${STAGE_FINE_GRID_SIZE}px`,
    '--stage-major-grid-width': `${STAGE_UNIT_WIDTH}px`,
    '--stage-major-grid-height': `${STAGE_UNIT_HEIGHT}px`,
  } as CSSProperties

  useEffect(() => {
    stickyAttunements.current = attunements.sticky_picks
    try {
      persistStickyAttunementPicks(globalThis.localStorage, attunements.sticky_picks)
    } catch {
      // The visible binding remains stable for this page when storage is denied.
    }
    for (const pick of attunements.new_tie_picks) {
      const threadId = pick.target.thread_ids[0]
      if (threadId === undefined) continue
      const journalKey = `${pick.consumer_instance_id}:${pick.layout_signature}`
      if (journaledAttunementPicks.current.has(journalKey)) continue
      journaledAttunementPicks.current.add(journalKey)
      void globalThis.fetch('/v1/rack/attunement-picks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...pick, thread_id: threadId }),
      }).catch(() => undefined)
    }
  }, [attunements])

  useEffect(() => {
    if (!memoryAvailable || !appSettingsOpen || transcriptBackup !== null) return
    void globalThis.fetch('/v1/transcripts/settings', { cache: 'no-store' })
      .then(async (response) => {
        if (!response.ok) throw new Error('Transcript backup status is unavailable.')
        setTranscriptBackup(await response.json() as TranscriptBackupState)
      })
      .catch(() => setTranscriptBackup({
        enabled: false,
        state: 'unavailable',
        record_count: null,
        latest_received_at: null,
        error: 'Transcript backup status could not be loaded. Reload to try again.',
      }))
  }, [appSettingsOpen, transcriptBackup])

  async function changeTranscriptBackup(enabled: boolean) {
    setTranscriptBackupBusy(true)
    try {
      const response = await globalThis.fetch('/v1/transcripts/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
      })
      if (!response.ok) throw new Error('The setting could not be saved.')
      setTranscriptBackup(await response.json() as TranscriptBackupState)
    } catch {
      setTranscriptBackup((current) => current === null ? null : {
        ...current,
        error: 'The setting could not be saved. Run osimos doctor for details.',
      })
    } finally {
      setTranscriptBackupBusy(false)
    }
  }

  useEffect(() => {
    const viewport = viewportRef.current
    if (viewport === null || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => {
      const size = {
        width: Math.round(entry.contentRect.width),
        height: Math.round(entry.contentRect.height),
      }
      setViewportSize(size)
      setLayout((current) => reframeWork(current, size))
    })
    observer.observe(viewport)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const viewport = viewportRef.current
    if (viewport === null) return
    const handleWheel = (event: WheelEvent) => {
      event.preventDefault()
      setLayout((current) => {
        const currentLayer = activeStageLayer(current)
        if (event.ctrlKey || event.metaKey) {
          const rect = viewport.getBoundingClientRect()
          const focusX = event.clientX - rect.left
          const focusY = event.clientY - rect.top
          const zoom = Math.max(
            STAGE_MIN_ZOOM,
            Math.min(STAGE_MAX_ZOOM, currentLayer.camera.zoom * Math.exp(-event.deltaY * 0.004)),
          )
          const ratio = zoom / currentLayer.camera.zoom
          return updateStageCamera(current, {
            x: focusX - (focusX - currentLayer.camera.x) * ratio,
            y: focusY - (focusY - currentLayer.camera.y) * ratio,
            zoom,
          })
        }
        return updateStageCamera(current, {
          ...currentLayer.camera,
          x: currentLayer.camera.x - (event.shiftKey ? event.deltaY : event.deltaX),
          y: currentLayer.camera.y - (event.shiftKey ? 0 : event.deltaY),
        })
      })
    }
    viewport.addEventListener('wheel', handleWheel, { passive: false })
    return () => viewport.removeEventListener('wheel', handleWheel)
  }, [])

  useEffect(() => {
    if (
      selection?.kind !== 'module' ||
      !moduleAvailable(selection.id) ||
      !STAGE_MODULE_IDS.includes(selection.id as StageModuleId)
    ) return
    const timeout = globalThis.setTimeout(() => {
      setLayout((current) => {
        const targetLayer = current.layers.find((candidate) => (
          candidate.modules.some((module) => module.module_id === selection.id)
        ))
        if (targetLayer === undefined) return current
        const selected = selectStageLayer(current, targetLayer.layer_id)
        const module = activeStageLayer(selected).modules.find(
          (candidate) => candidate.module_id === selection.id,
        )
        return module === undefined
          ? selected
          : updateStageCamera(selected, focusStageModule(
              module,
              viewportSize.width,
              viewportSize.height,
              Math.max(activeStageLayer(selected).camera.zoom, 0.72),
            ))
      })
    }, 0)
    return () => globalThis.clearTimeout(timeout)
  }, [selection, viewportSize.height, viewportSize.width])

  useEffect(() => {
    try {
      persistStageLayout(globalThis.localStorage, layout)
    } catch {
      // The rack remains usable when a hardened browser denies local storage.
    }
  }, [layout])

  // M3EX-29: Escape closes the Settings panel and the Library.
  useEffect(() => {
    if (!appSettingsOpen && !libraryOpen) return
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setAppSettingsOpen(false)
      setLibraryOpen(false)
      setPlatePressStatus(null)
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [appSettingsOpen, libraryOpen])

  useEffect(() => {
    try {
      globalThis.localStorage.setItem(SHEET_MODE_STORAGE_KEY, String(sheetMode))
    } catch {
      // The rack remains usable when a hardened browser denies local storage.
    }
  }, [sheetMode])

  useEffect(() => {
    try {
      globalThis.localStorage.setItem(SPEND_STRIP_STORAGE_KEY, String(spendStripOpen))
    } catch {
      // The strip still opens and closes when a hardened browser denies local storage.
    }
  }, [spendStripOpen])

  useEffect(() => {
    try {
      applyTheme(theme, globalThis.localStorage, selectedColorway)
    } catch {
      applyTheme(theme, undefined, selectedColorway)
    }
  }, [selectedColorway, theme])

  useEffect(() => {
    const syncScope = (event: Event) => {
      const detail = (event as CustomEvent).detail as {
        module_id?: string
        instance_id?: string
        scope?: string
      }
      const instanceId = detail.instance_id ?? detail.module_id
      if (instanceId === undefined || !['GLOBAL', 'ATTUNED'].includes(detail.scope ?? '')) return
      setLayout((current) => detail.scope === 'ATTUNED'
        ? setStageAttunementSource(current, instanceId, null)
        : { ...current, scopes: { ...current.scopes, [instanceId]: detail.scope as RackScope } })
    }
    globalThis.addEventListener('osimos:rack-scope', syncScope)
    return () => globalThis.removeEventListener('osimos:rack-scope', syncScope)
  }, [])

  const saveCurrentSet = useCallback(() => {
    const copy = cloneStageLayout(layout)
    try {
      saveStageSet(globalThis.localStorage, copy)
    } catch {
      // The visible status remains truthful: no saved set is claimed.
      return
    }
    setSavedSet(copy)
  }, [layout])

  const restoreSavedSet = useCallback(() => {
    if (savedSet !== null) {
      setLayout(cloneStageLayout(savedSet))
    }
  }, [savedSet])

  const resetFactorySet = useCallback(() => {
    setLayout(reframeWork(cloneFactoryStageLayout(), viewportSize))
  }, [viewportSize])

  const changeModuleScope = useCallback((
    instanceId: string,
    moduleId: RackModuleId,
    scope: RackScope,
  ) => {
    const manifest = RACK_MANIFESTS[moduleId]
    if (!(manifest.actions as readonly string[]).includes('rack.scope.set')) return
    void createHostPluginApi(manifest, null, instanceId).events.dispatch({
      type: 'rack.scope.set',
      module_id: moduleId,
      instance_id: instanceId,
      scope,
    }).catch(() => undefined)
  }, [])

  const moveModule = useCallback((instanceId: string, x: number, y: number) => {
    setLayout((current) => moveStageModule(current, instanceId, x, y))
  }, [])

  const resizeModule = useCallback((
    instanceId: string,
    width: number,
    height: number,
    direction: RackResizeDirection,
  ) => {
    setLayout((current) => resizeStageModule(current, instanceId, width, height, direction))
  }, [])

  const changeConversationMode = useCallback((
    instanceId: string,
    mode: ConversationMode,
  ) => {
    setLayout((current) => setConversationMode(current, instanceId, mode))
  }, [])

  const layoutStatus = savedSet !== null && stageLayoutsEqual(layout, savedSet)
    ? 'Saved set'
    : stageLayoutsEqual(layout, FACTORY_STAGE_LAYOUT)
      ? 'Default layout'
      : 'Edited set'

  function changeCamera(camera: StageCamera) {
    setLayout((current) => updateStageCamera(current, camera))
  }

  function zoomAt(nextZoom: number, clientX?: number, clientY?: number) {
    const viewport = viewportRef.current
    if (viewport === null) return
    const rect = viewport.getBoundingClientRect()
    const focusX = clientX === undefined ? rect.width / 2 : clientX - rect.left
    const focusY = clientY === undefined ? rect.height / 2 : clientY - rect.top
    const zoom = Math.max(STAGE_MIN_ZOOM, Math.min(STAGE_MAX_ZOOM, nextZoom))
    const ratio = zoom / layer.camera.zoom
    changeCamera({
      x: focusX - (focusX - layer.camera.x) * ratio,
      y: focusY - (focusY - layer.camera.y) * ratio,
      zoom,
    })
  }

  function beginPan(event: ReactPointerEvent<HTMLDivElement>) {
    if (
      event.button !== 0 ||
      (event.target as HTMLElement).closest('[data-rack-module], button, select, input') !== null
    ) return
    event.preventDefault()
    const handle = event.currentTarget
    const pointerId = event.pointerId
    handle.setPointerCapture(pointerId)
    setPointerActive(true)
    const startX = event.clientX
    const startY = event.clientY
    const startCamera = layer.camera
    const move = (moveEvent: globalThis.PointerEvent) => {
      changeCamera({
        ...startCamera,
        x: startCamera.x + moveEvent.clientX - startX,
        y: startCamera.y + moveEvent.clientY - startY,
      })
    }
    const stop = () => {
      globalThis.removeEventListener('pointermove', move)
      globalThis.removeEventListener('pointerup', stop)
      globalThis.removeEventListener('pointercancel', stop)
      if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId)
      setPointerActive(false)
    }
    globalThis.addEventListener('pointermove', move)
    globalThis.addEventListener('pointerup', stop)
    globalThis.addEventListener('pointercancel', stop)
  }

  function focusModule(module: StageModuleLayout) {
    if (module.module_id === 'recipe' || module.module_id === 'conversation') {
      const viewport = viewportRef.current
      if (viewport !== null) {
        viewport.scrollLeft = 0
        viewport.scrollTop = 0
      }
    }
    setLayout((current) => recoverStageModule(
      current,
      module.instance_id,
      viewportSize.width,
      viewportSize.height,
    ))
  }

  async function pressPlate(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (file === undefined) return
    setPlatePressBusy(true)
    setPlatePressStatus('Pressing colorway…')
    const result = await pressImage(file, SEAM_COLORS)
    setPlatePressBusy(false)
    if (!result.ok) {
      setPlatePressStatus(result.message)
      return
    }
    const next = [
      ...colorways.filter((colorway) => colorway.id !== result.colorway.id),
      result.colorway,
    ].sort((left, right) => left.id.localeCompare(right.id))
    try {
      saveColorways(globalThis.localStorage, next)
    } catch {
      setPlatePressStatus('This colorway is valid, but the browser could not save it locally.')
      return
    }
    setColorways(next)
    setTheme(result.colorway.id)
    setPlatePressStatus(`${result.colorway.label} is ready.`)
  }

  function removeSelectedColorway() {
    if (selectedColorway === null) return
    const next = colorways.filter((colorway) => colorway.id !== selectedColorway.id)
    try {
      saveColorways(globalThis.localStorage, next)
    } catch {
      setPlatePressStatus('The browser could not remove this colorway from local storage.')
      return
    }
    setColorways(next)
    setTheme('neo-noir')
    setPlatePressStatus(`${selectedColorway.label} removed.`)
  }

  return (
    <div
      className="rack-shell rack-shell--stage"
      data-theme={theme}
      data-testid="rack-shell"
    >
      <div className="rack-ambient" aria-hidden="true" />
      <div className="rack-stage-header" data-rack-module="header">
        <RackPluginIframe
          manifest={RACK_MANIFESTS.header}
          theme={theme}
          isRegressionFixture={isRegressionFixture}
        />
        <Button action="settings" iconOnly variant="bare"
          className="app-settings-toggle"
          type="button"
          data-testid="app-settings-toggle"
          aria-label="App settings"
          data-tooltip-detail="Choose the app theme, manage conversation backup, or save and restore your Stage layout."
          aria-expanded={appSettingsOpen}
          onClick={() => { setPlatePressStatus(null); setAppSettingsOpen((open) => !open) }}
        />
      </div>
      {appSettingsOpen && (
        <aside className={`app-settings-panel${settingsTab === 'Agents' ? ' app-settings-agents' : ''}`} data-testid="app-settings-panel" aria-label="App settings" onClickCapture={() => setPlatePressStatus(null)} onChangeCapture={() => setPlatePressStatus(null)}>
          <header>
            <strong>Settings</strong>
            <Button action="close" iconOnly type="button" aria-label="Close app settings" data-tooltip-detail="Hide the settings panel." onClick={() => setAppSettingsOpen(false)} />
          </header>
          <div className="settings-tabs" aria-label="Settings pages">{(['General', 'Agents'] as const).map(tab =>
            <Button key={tab} aria-pressed={settingsTab === tab} onClick={() => setSettingsTab(tab)}>{tab}</Button>)}</div>
          {settingsTab === 'Agents' ? <AgentPrompts /> : <>
          <section>
            <h2>Appearance</h2>
            <label className="theme-control">
              <span>Theme</span>
              <Select
                value={theme}
                data-testid="theme-control"
                data-tooltip-detail="Apply a color theme across the Stage and every module."
                onChange={(event) => setTheme(event.currentTarget.value as ThemeId)}
              >
                {THEMES.map((choice) => (
                  <option key={choice.id} value={choice.id}>{choice.label}</option>
                ))}
                {colorways.map((choice) => (
                  <option key={choice.id} value={choice.id}>{choice.label}</option>
                ))}
              </Select>
            </label>
            <input
              ref={plateInputRef}
              className="visually-hidden"
              type="file"
              accept="image/png,image/jpeg,image/webp"
              data-testid="plate-press-input"
              onChange={(event) => void pressPlate(event)}
            />
            <div className="app-settings-actions">
              <Button
                className="plate-press-button"
                type="button"
                disabled={platePressBusy}
                data-testid="plate-press-button"
                data-tooltip-detail="Extract a colorway from a local image and apply its colors to the app."
                onClick={() => plateInputRef.current?.click()}
              >
                {platePressBusy ? 'Pressing…' : 'Press image'}
              </Button>
              {selectedColorway !== null ? (
                <ConfirmButton action="delete" variant="danger"
                  className="plate-remove-button"
                  type="button"
                  data-testid="plate-remove-button"
                  question={`Delete the colorway “${selectedColorway.label}”?`}
                  lost="Its colors are gone until you press the image again."
                  onConfirm={removeSelectedColorway}
                >
                  Delete colorway
                </ConfirmButton>
              ) : null}
            </div>
            <output className="plate-press-status" role="status" data-testid="plate-press-status">{platePressStatus}</output>
          </section>
          {memoryAvailable && <section>
            <h2>Conversation backup</h2>
            <label className="transcript-backup-control">
              <Toggle
                data-testid="transcript-backup-toggle"
                data-tooltip="Transcript backup"
                data-tooltip-detail="Copy conversation transcripts to your Palace as well as this machine."
                checked={transcriptBackup?.enabled ?? false}
                disabled={transcriptBackup === null || transcriptBackupBusy}
                onChange={(event) => void changeTranscriptBackup(event.currentTarget.checked)}
              />
              <span>Back up conversation transcripts to cloud?</span>
            </label>
            <p data-testid="transcript-backup-status">
              {transcriptBackup === null
                ? 'Checking Palace backup…'
                : transcriptBackup.error ? serverMessage(transcriptBackup.error, 'Transcript backup status could not be loaded. Reload to try again.') : (
                  transcriptBackup.enabled
                    ? `${transcriptBackup.state} · ${transcriptBackup.record_count ?? 0} records`
                    : 'Off · transcripts stay on this machine'
                )}
            </p>
          </section>}
          <ToolsetSettings />
          <section>
            <h2>Stage layout</h2>
            <p data-testid="layout-status">{layoutStatus}</p>
            <div className="app-settings-actions">
              <Button action="save" type="button" data-testid="layout-save" data-tooltip="Save layout" data-tooltip-detail="Keep the current stage layout as your saved set." onClick={saveCurrentSet}>Save</Button>
              <ConfirmButton action="restore"
                type="button"
                data-testid="layout-restore"
                data-tooltip="Restore layout"
                data-tooltip-detail={savedSet === null ? 'Save a layout before restoring it.' : 'Return the stage to your saved set. Asks first.'}
                disabled={savedSet === null}
                question="Restore the saved layout?"
                lost="The layout on screen now is replaced."
                onConfirm={restoreSavedSet}
              />
              <ConfirmButton type="button" data-testid="layout-reset" data-tooltip="Reset layout" data-tooltip-detail="Return the stage to the factory layout. Asks first."
                question="Reset the layout to factory?" lost="The layout on screen now is replaced; your saved set stays." onConfirm={resetFactorySet}>Reset</ConfirmButton>
            </div>
          </section>
          {memoryAvailable && <MemoryRestore />}
          <SpendWallSettings />
          </>}
        </aside>
      )}
      <div
        className="stage-toolbar"
        aria-label="Stage controls"
        inert={openGate !== null || dismissibleOverlay !== null || undefined}
      >
        <div className="stage-layers" role="tablist" aria-label="Stage layers">
          {visibleLayers.map((candidate) => (
            <div className="stage-layer-tab" key={candidate.layer_id}>
              <Button variant="bare"
                type="button"
                role="tab"
                aria-selected={candidate.layer_id === layer.layer_id}
                onClick={() => setLayout((current) => selectStageLayer(current, candidate.layer_id))}
              >
                {candidate.name}
              </Button>
              <Button action="remove" iconOnly variant="bare"
                type="button"
                aria-label={`Remove ${candidate.name} layer`}
                data-tooltip="Remove layer"
                data-tooltip-detail="Shelve this layer; the library can bring it back."
                onClick={() => setLayout((current) => removeStageLayer(current, candidate.layer_id))}
              />
            </div>
          ))}
        </div>
        <Button action="add" iconOnly aria-label="Create a layer" variant="bare"
          className="stage-layer-create"
          type="button"
          data-testid="stage-layer-create"
          data-tooltip="Create a layer"
          data-tooltip-detail="Open a new empty layer on this Stage."
          onClick={() => setLayout(createStageLayer)}
        />
        <div className="stage-camera-controls" role="group" aria-label="View layout">
          <Button variant="bare" type="button" data-tooltip-detail="Free placement: drag, resize and zoom the modules." aria-pressed={!sheetMode} onClick={() => setSheetMode(false)}>Stage</Button>
          <Button variant="bare" type="button" data-tooltip-detail="The same modules laid out full size in one scrolling sheet." aria-pressed={sheetMode} onClick={() => setSheetMode(true)}>Sheet</Button>
        </div>
        <div className="stage-camera-controls" aria-label="Stage camera" hidden={sheetMode}>
          <Button action="zoomOut" iconOnly variant="bare" type="button" aria-label="Zoom out" data-tooltip-detail="Show more of this layer without changing module sizes or positions." onClick={() => zoomAt(layer.camera.zoom - 0.1)} />
          <output data-testid="stage-zoom">{Math.round(layer.camera.zoom * 100)}%</output>
          <Button action="zoomIn" iconOnly variant="bare" type="button" aria-label="Zoom in" data-tooltip-detail="Enlarge this layer on screen without changing its layout." onClick={() => zoomAt(layer.camera.zoom + 0.1)} />
          <Button action="fit" iconOnly variant="bare"
            type="button"
            data-testid="stage-fit"
            data-tooltip-detail="Fit every module on this layer into the visible Stage."
            onClick={() => changeCamera(fitStageCamera(viewportSize.width, viewportSize.height, layer.modules))}
          >
            Whole stage
          </Button>
        </div>
        <Button variant="bare"
          className="stage-library-toggle"
          type="button"
          data-testid="stage-library-toggle"
          data-tooltip-detail="Add a module to this layer or bring back a module you removed."
          aria-expanded={libraryOpen}
          onClick={() => setLibraryOpen((open) => !open)}
        >
          Library
        </Button>
      </div>

      <div
        ref={viewportRef}
        className={`stage-viewport${sheetMode ? ' stage-viewport--sheet' : ''}`}
        data-testid="stage-viewport"
        data-pointer-active={pointerActive ? 'true' : undefined}
        inert={(openGate !== null && !reviewModule) || dismissibleOverlay !== null || undefined}
        onPointerDown={sheetMode ? undefined : beginPan}
      >
        <div
          className="stage-canvas"
          data-testid="stage-canvas"
          data-stage-columns={STAGE_COLUMNS}
          data-stage-rows={STAGE_ROWS}
          style={stageCanvasStyle}
        >
          {layer.modules.map((module) => {
            const isDrawerOpen = drawerModule === module.module_id
            const isInert = (openGate !== null && reviewModule !== module.instance_id) || dismissibleOverlay !== null
            const scope = layout.scopes[module.instance_id]
              ?? layout.scopes[module.module_id]
              ?? RACK_MANIFESTS[module.module_id].default_scope
            const memoryScreen = ['memory','memory_graph','palace_nebula','injection_console'].includes(module.module_id)
            const attunement = (memoryScreen && scope === 'ATTUNED' ? memoryTarget : null) ?? attunements.targets.get(module.instance_id) ?? null
            return (
            <RackModuleFrame
              key={module.instance_id}
              instanceId={module.instance_id}
              manifest={RACK_MANIFESTS[module.module_id]}
              keyFile={keyFile}
              conversationPicker={memoryScreen && <ConversationPicker rows={memoryRows} selected={scope === 'ATTUNED' ? memoryId : ''}
                choose={id => { setMemoryId(id); if (id && scope !== 'ATTUNED') changeModuleScope(module.instance_id, module.module_id, 'ATTUNED') }} />}
              sheetMode={sheetMode}
              x={module.x}
              y={module.y}
              width={module.width}
              height={module.height}
              drawerOpen={isDrawerOpen}
              inert={isInert}
              onMove={sheetMode ? undefined : moveModule}
              onResize={sheetMode ? undefined : resizeModule}
              onRemove={(instanceId) => setLayout((current) => removeStageModule(current, instanceId))}
              onPointerActivity={setPointerActive}
              scope={scope}
              attunement={attunement}
              namedStackSelected={scope !== 'GLOBAL' && Boolean(module.attunement_source_id)}
              attunementControl={(module.module_id === 'conversation' || !attunements.sources.some((source) => source.source_instance_id === module.instance_id)) && (
                <label className="rack-stack-control"><span>Named stack</span>
                  <Select
                    aria-label={`${RACK_MANIFESTS[module.module_id].name} named stack`}
                    value={scope === 'GLOBAL' ? '' : module.attunement_source_id ?? ''}
                    onChange={(event) => {
                      const sourceId = event.currentTarget.value || null
                      setLayout((current) => setStageAttunementSource(current, module.instance_id, sourceId))
                    }}
                  >
                    <option value="">By proximity</option>
                    {module.attunement_source_id && !attunements.sources.some((source) => source.source_instance_id === module.attunement_source_id) && (
                      <option value={module.attunement_source_id}>Unavailable stack</option>
                    )}
                    {attunements.sources.filter((source) => source.kind === 'stack' && source.source_instance_id !== module.instance_id).map((source) => (
                      <option key={source.source_instance_id} value={source.source_instance_id}>{source.name}</option>
                    ))}
                  </Select>
                </label>
              )}
              conversationMode={module.conversation_mode}
              showReview={memoryAvailable && module.instance_id === reviewModule}
              onConversationModeChange={changeConversationMode}
              spatialContext={{
                ...frameAddresses.get(module.instance_id)!,
                scope,
              }}
              onScopeChange={changeModuleScope}
              cameraZoom={layer.camera.zoom}
              isRegressionFixture={isRegressionFixture}
              theme={theme}
            />
            )
          })}
        </div>
        {!sheetMode && offscreenModules.length > 0 && (
          <nav className="stage-recall" aria-label="Off-screen modules">
            <span>Off-screen</span>
            {offscreenModules.map((module) => (
              <Button variant="bare" key={module.instance_id} type="button" onClick={() => focusModule(module)}>
                {RACK_MANIFESTS[module.module_id].name}
              </Button>
            ))}
          </nav>
        )}
      </div>

      {memoryAvailable && <div className="rack-stage-strip" data-rack-module="spend_strip" data-open={spendStripOpen || undefined}>
        <Button action={spendStripOpen ? 'collapse' : 'expand'} iconOnly variant="bare"
          className="rack-stage-strip__toggle"
          type="button"
          data-testid="spend-strip-toggle"
          aria-expanded={spendStripOpen}
          aria-label={spendStripOpen ? 'Collapse spend strip' : 'Expand spend strip'}
          data-tooltip-detail="Show or hide the spend graphs."
          onClick={() => setSpendStripOpen((open) => !open)}
        >
          {spendStripOpen ? 'Collapse' : 'Expand'}
        </Button>
        <RackPluginIframe
          manifest={RACK_MANIFESTS.spend_strip}
          theme={theme}
          isRegressionFixture={isRegressionFixture}
        />
      </div>}

      {libraryOpen && (
        <aside className="stage-library" data-testid="stage-library" aria-label="Stage library">
          <header>
            <strong>Stage library</strong>
            <Button action="close" iconOnly variant="bare" type="button" aria-label="Close stage library" onClick={() => setLibraryOpen(false)} />
          </header>
          <RackPluginUpload onInstalled={(id) => setLayout((current) => restoreStageModule(current, id))} />
          <ul>
            {STAGE_MODULE_IDS.filter(moduleAvailable).map((moduleId) => {
              const present = layer.modules.some((module) => module.module_id === moduleId)
              const multiInstance = MULTI_INSTANCE_MODULE_IDS.includes(moduleId)
              // M3W5B-31: say which layer holds a module; adding a copyable one never takes it from there.
              const elsewhere = present ? undefined : layout.layers.find((candidate) => (
                candidate.modules.some((module) => module.module_id === moduleId)))
              const moves = elsewhere !== undefined && !multiInstance
              return (
                <li key={moduleId}>
                  <span>
                    {RACK_MANIFESTS[moduleId].name}
                    {elsewhere !== undefined && <small className="stage-library__where"> · on {elsewhere.name}</small>}
                  </span>
                  <Button action="add" iconOnly aria-label={`Add ${RACK_MANIFESTS[moduleId].name}`} variant="bare"
                    type="button"
                    disabled={present && !multiInstance}
                    data-tooltip-detail={moves ? `Moves it here from ${elsewhere.name}.` : undefined}
                    onClick={() => setLayout((current) => multiInstance && (present || elsewhere !== undefined)
                      ? addStageModuleInstance(current, moduleId, snapshot.selectedThreadId)
                      : restoreStageModule(current, moduleId))}
                  >
                    {present ? multiInstance ? 'Add another' : 'On stage' : moves ? 'Move here' : 'Add'}
                  </Button>
                </li>
              )
            })}
          </ul>
          {layer.removed_modules.length > 0 && (
            <>
              <h2>Removed instruments</h2>
              <ul>
                {layer.removed_modules.map((removed) => (
                  <li key={removed.instance_id}>
                    <span>{RACK_MANIFESTS[removed.module_id].name}</span>
                    <Button action="restore" iconOnly aria-label="Restore module" variant="bare"
                      type="button"
                      onClick={() => setLayout((current) => restoreStageModule(
                        current,
                        removed.instance_id,
                      ))}
                    >
                      Restore
                    </Button>
                  </li>
                ))}
              </ul>
            </>
          )}
          {removedLayers.length > 0 && (
            <>
              <h2>Removed layers</h2>
              <ul>
                {removedLayers.map((removed) => (
                  <li key={removed.layer_id}>
                    <span>{removed.name}</span>
                    <Button action="restore" iconOnly aria-label="Restore layer" variant="bare"
                      type="button"
                      onClick={() => setLayout((current) => restoreStageLayer(current, removed.layer_id))}
                    >
                      Restore
                    </Button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </aside>
      )}

      {drawerModule !== null && (
        <Button variant="bare"
          className="drawer-scrim rack-drawer-scrim"
          type="button"
          tabIndex={-1}
          aria-label="Close open rack module"
          onClick={clearRackSelection}
        />
      )}

      {/* M3W5B-18: a gate frame inserted mid-run was never painted by the desktop pane, an
          invisible layer over "Working…" that took every click; the frame stays mounted and
          rendered, and opening a gate only makes it visible. */}
      {memoryAvailable && <div
        className="rack-overlay-module"
        data-rack-module="gate"
        data-open={(openGate !== null && !reviewModule) || undefined}
        aria-hidden={openGate === null || Boolean(reviewModule) || undefined}
      >
        <RackSettingsControl
          manifest={RACK_MANIFESTS.gate}
          scope={layout.scopes.gate ?? RACK_MANIFESTS.gate.default_scope}
        />
        <RackPluginIframe
          manifest={RACK_MANIFESTS.gate}
          theme={theme}
          isRegressionFixture={isRegressionFixture}
        />
      </div>}
      {dismissibleOverlay !== null && moduleAvailable(dismissibleOverlay) && openGate === null && (
        <DismissibleRackOverlay
          moduleId={dismissibleOverlay}
          scope={layout.scopes[dismissibleOverlay]
            ?? RACK_MANIFESTS[dismissibleOverlay].default_scope}
          onScopeChange={changeModuleScope}
          theme={theme}
          isRegressionFixture={isRegressionFixture}
        />
      )}
      {isRegressionFixture && (
        <RegressionFixtureMarker />
      )}
    </div>
  )
}

function DismissibleRackOverlay({
  moduleId,
  scope,
  onScopeChange,
  theme,
  isRegressionFixture,
}: {
  moduleId: DismissibleOverlayModuleId
  scope: RackScope
  onScopeChange: (instanceId: string, moduleId: RackModuleId, scope: RackScope) => void
  theme: ThemeId
  isRegressionFixture: boolean
}) {
  return (
    <div
      className={`rack-overlay-module rack-overlay-module--dismissible ${DISMISSIBLE_OVERLAY_CLASSES[moduleId]}`}
      data-rack-module={moduleId}
      data-stage-return="one-click"
    >
      <Button action="back" variant="bare"
        className="rack-stage-back"
        type="button"
        data-testid="back-to-stage"
        onClick={clearRackSelection}
      >
        Back to stage
      </Button>
      <RackSettingsControl
        manifest={RACK_MANIFESTS[moduleId]}
        scope={scope}
        onScopeChange={(value) => onScopeChange(moduleId, moduleId, value)}
      />
      <RackPluginIframe
        key={`${moduleId}:${scope}`}
        manifest={RACK_MANIFESTS[moduleId]}
        theme={theme}
        isRegressionFixture={isRegressionFixture}
      />
    </div>
  )
}

interface RackModuleFrameProps {
  keyFile?: string | null
  conversationPicker?: ReactNode
  sheetMode?: boolean
  instanceId: string
  manifest: RackModuleManifest
  x: number
  y: number
  width: number
  height: number
  drawerOpen?: boolean
  collapsed?: boolean
  inert?: boolean
  onMove?: (instanceId: string, x: number, y: number) => void
  onResize?: (
    instanceId: string,
    width: number,
    height: number,
    direction: RackResizeDirection,
  ) => void
  onRemove?: (instanceId: string) => void
  onPointerActivity?: (active: boolean) => void
  scope: RackScope
  attunement: AttunementTarget | null
  attunementControl?: ReactNode
  namedStackSelected?: boolean
  conversationMode?: ConversationMode
  showReview?: boolean
  onConversationModeChange?: (instanceId: string, mode: ConversationMode) => void
  spatialContext: SpatialSelectionContext
  onScopeChange?: (instanceId: string, moduleId: StageModuleId, scope: RackScope) => void
  onCollapseToggle?: () => void
  cameraZoom?: number
  isRegressionFixture?: boolean
  theme: ThemeId
}

function RackModuleFrame({
  keyFile, conversationPicker,
  sheetMode = false,
  instanceId,
  manifest,
  x,
  y,
  width,
  height,
  drawerOpen = false,
  collapsed = false,
  inert = false,
  onMove,
  onResize,
  onRemove,
  onPointerActivity,
  scope,
  attunement,
  attunementControl,
  namedStackSelected,
  conversationMode,
  showReview,
  onConversationModeChange,
  spatialContext,
  onScopeChange,
  onCollapseToggle,
  cameraZoom = 1,
  isRegressionFixture = false,
  theme,
}: RackModuleFrameProps) {
  const frameRef = useRef<HTMLDivElement>(null)
  const [resizeSequence, setResizeSequence] = useState(0)
  const [dragging, setDragging] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [boundThread, setBoundThread] = useState<string | null>(null)
  const [t3Ready, setT3Ready] = useState(false)
  const displayedMode = conversationMode === 't3' && !t3Ready && !keyFile ? 'focused' : conversationMode
  const conversationContext = { instanceId, spatialContext, attunement: scope === 'ATTUNED' ? attunement : null }
  const isDocked = manifest.slot === 'panel'
  const isStrip = manifest.slot === 'strip'
  const usesTemplate = isDocked || isStrip
  const moduleId = manifest.id as StageModuleId
  const resizeDirections = rackResizeDirections(manifest)
  const conversationFrame = <RackPluginIframe
    key={`${instanceId}:${scope}:${attunement?.source_instance_id ?? 'none'}`}
    {...conversationContext} manifest={manifest} conversationMode={displayedMode}
    sheetMode={sheetMode} theme={theme} isRegressionFixture={isRegressionFixture} />

  useEffect(() => {
    const frame = frameRef.current
    if (frame === null || typeof ResizeObserver === 'undefined') {
      return
    }
    const observer = new ResizeObserver(([entry]) => {
      const rect = entry.contentRect
      publishRackResize({
        module_id: manifest.id,
        width: Math.round(rect.width),
        height: Math.round(rect.height),
        grid_width: width,
        grid_height: height,
      })
      setResizeSequence((value) => value + 1)
    })
    observer.observe(frame)
    return () => observer.disconnect()
  }, [height, manifest.id, width])

  function dockByKeyboard(event: KeyboardEvent<HTMLDivElement>) {
    if (!usesTemplate || onMove === undefined || !event.altKey) {
      return
    }
    const deltaX = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0
    const deltaY = event.key === 'ArrowUp' ? -1 : event.key === 'ArrowDown' ? 1 : 0
    if (deltaX === 0 && deltaY === 0) return
    event.preventDefault()
    onMove(instanceId, x + deltaX, y + deltaY)
  }

  function beginMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (!usesTemplate || !manifest.movable || onMove === undefined || event.button !== 0) {
      return
    }
    event.preventDefault()
    const handle = event.currentTarget
    const pointerId = event.pointerId
    handle.setPointerCapture(pointerId)
    onPointerActivity?.(true)
    const startX = event.clientX
    const startY = event.clientY
    const startGridX = x
    const startGridY = y
    let moved = false
    setDragging(true)
    const move = (moveEvent: globalThis.PointerEvent) => {
      if (Math.hypot(moveEvent.clientX - startX, moveEvent.clientY - startY) >= 4) {
        moved = true
      }
      const deltaX = Math.round(
        (moveEvent.clientX - startX) / (STAGE_UNIT_WIDTH * cameraZoom),
      )
      const deltaY = Math.round(
        (moveEvent.clientY - startY) / (STAGE_UNIT_HEIGHT * cameraZoom),
      )
      onMove(instanceId, startGridX + deltaX, startGridY + deltaY)
    }
    const stop = () => {
      globalThis.removeEventListener('pointermove', move)
      globalThis.removeEventListener('pointerup', stop)
      globalThis.removeEventListener('pointercancel', cancel)
      if (handle.hasPointerCapture(pointerId)) {
        handle.releasePointerCapture(pointerId)
      }
      onPointerActivity?.(false)
      setDragging(false)
      if (!moved) return
    }
    const cancel = () => {
      globalThis.removeEventListener('pointermove', move)
      globalThis.removeEventListener('pointerup', stop)
      globalThis.removeEventListener('pointercancel', cancel)
      if (handle.hasPointerCapture(pointerId)) {
        handle.releasePointerCapture(pointerId)
      }
      onPointerActivity?.(false)
      setDragging(false)
    }
    globalThis.addEventListener('pointermove', move)
    globalThis.addEventListener('pointerup', stop)
    globalThis.addEventListener('pointercancel', cancel)
  }

  function beginResize(
    event: ReactPointerEvent<HTMLButtonElement>,
    direction: RackResizeDirection,
  ) {
    if (!usesTemplate || onResize === undefined) {
      return
    }
    event.preventDefault()
    const handle = event.currentTarget
    const pointerId = event.pointerId
    const viewport = frameRef.current?.closest('.stage-viewport')
    if (!(viewport instanceof HTMLElement)) {
      return
    }
    handle.setPointerCapture(pointerId)
    onPointerActivity?.(true)
    const startX = event.clientX
    const startY = event.clientY
    const startWidth = width
    const startHeight = height
    const unitX = STAGE_UNIT_WIDTH * cameraZoom
    const unitY = STAGE_UNIT_HEIGHT * cameraZoom
    const move = (moveEvent: globalThis.PointerEvent) => {
      const deltaX = Math.round((moveEvent.clientX - startX) / unitX)
      const deltaY = Math.round((moveEvent.clientY - startY) / unitY)
      const nextWidth = direction.includes('e')
        ? startWidth + deltaX
        : direction.includes('w')
          ? startWidth - deltaX
          : startWidth
      const nextHeight = direction.includes('s')
        ? startHeight + deltaY
        : direction.includes('n')
          ? startHeight - deltaY
          : startHeight
      onResize(instanceId, nextWidth, nextHeight, direction)
    }
    const stop = () => {
      globalThis.removeEventListener('pointermove', move)
      globalThis.removeEventListener('pointerup', stop)
      globalThis.removeEventListener('pointercancel', stop)
      if (handle.hasPointerCapture(pointerId)) {
        handle.releasePointerCapture(pointerId)
      }
      onPointerActivity?.(false)
    }
    globalThis.addEventListener('pointermove', move)
    globalThis.addEventListener('pointerup', stop)
    globalThis.addEventListener('pointercancel', stop)
  }

  const style: CSSProperties = {
    left: x * STAGE_UNIT_WIDTH,
    top: y * STAGE_UNIT_HEIGHT,
    width: width * STAGE_UNIT_WIDTH,
    height: height * STAGE_UNIT_HEIGHT,
  }
  const className = [
    'rack-module',
    `rack-module--${manifest.slot}`,
    drawerOpen ? 'rack-module--drawer-open' : '',
    manifest.law_bound ? 'rack-module--law-bound' : '',
  ].filter(Boolean).join(' ')

  return (
    <div
      ref={frameRef}
      className={className}
      style={style}
      data-rack-module={manifest.id}
      data-rack-instance={instanceId}
      data-testid={`rack-module-${instanceId}`}
      data-grid-x={x}
      data-grid-y={y}
      data-grid-width={width}
      data-grid-height={height}
      data-resize-sequence={resizeSequence}
      data-collapsed={isStrip ? collapsed : undefined}
      data-rack-template-module={usesTemplate ? 'true' : undefined}
      data-dragging={usesTemplate ? dragging : undefined}
      data-settings-open={settingsOpen || undefined}
      inert={inert || undefined}
    >
      {usesTemplate && (
        <div className="rack-module__chrome">
          <div
            className="rack-module__drag"
            role={sheetMode ? undefined : 'button'}
            tabIndex={sheetMode ? undefined : 0}
            aria-label={sheetMode ? undefined : `Move ${manifest.name}; Alt plus arrow keys also moves it`}
            data-tooltip={`Move ${manifest.name}`}
            data-tooltip-detail="Drag the title or hold Alt and use the arrow keys."
            onKeyDown={dockByKeyboard}
            onPointerDown={beginMove}
          >
            <ActionIcon action="move" />
            <strong>{manifest.name}</strong>
            {conversationMode === undefined && attunement?.source_instance_id !== 'memory_conversations' && <span
              className="rack-module__attunement"
              data-testid={`attunement-${instanceId}`}
            >
              {attunementBadge(scope, attunement)}
            </span>}
          </div>
          {conversationPicker}
          <RackSettingsControl
            key={conversationMode}
            manifest={manifest}
            scope={scope}
            onScopeChange={(value) => onScopeChange?.(instanceId, moduleId, value)}
            onOpenChange={setSettingsOpen}
            attunementControl={attunementControl}
            namedStackSelected={namedStackSelected}
            conversationMode={displayedMode}
            onMode={mode => onConversationModeChange?.(instanceId, mode)}
            threadLabel={attunementBadge(scope, attunement)}
            focusedSettings={displayedMode === 'focused' && <RackPluginIframe manifest={manifest} theme={theme}
              instanceId={instanceId} attunement={scope === 'ATTUNED' ? attunement : null} conversationMode="focused" settingsOnly />}
            voiceTarget={boundThread}
            conversationContext={conversationContext}
            theme={keyFile ? undefined : theme}
          />
          {onRemove !== undefined && (
            <Button action="remove" iconOnly variant="bare"
              className="rack-module__remove"
              type="button"
              aria-label={`Remove ${manifest.name}`}
              data-tooltip="Remove module"
              data-tooltip-detail="Take it off this layer; the Library brings it back."
              onClick={() => onRemove(instanceId)}
            />
          )}
          {onCollapseToggle !== undefined && (
            <Button action={collapsed ? "expand" : "collapse"} iconOnly variant="bare"
              className="rack-module__collapse"
              type="button"
              data-testid="vitals-collapse"
              aria-expanded={!collapsed}
              aria-label={`${collapsed ? 'Expand' : 'Collapse'} ${manifest.name}`}
              onClick={onCollapseToggle}
            >
              {collapsed ? 'Expand' : 'Collapse'}
            </Button>
          )}
        </div>
      )}
      {!sheetMode && resizeDirections.map((direction) => {
        return (
          <Button variant="bare"
            key={direction}
            className={`rack-module__resize-handle rack-module__resize-handle--${direction}`}
            type="button"
            data-testid={`rack-resize-${manifest.id}-${direction}`}
            aria-label={`${manifest.name} ${direction} resize handle`}
            data-tooltip={`Resize ${manifest.name} from the ${resizeDirectionName(direction)}`}
            data-tooltip-detail="Drag or use the arrow keys. The Stage grid sets the limit."
            onPointerDown={(event) => beginResize(event, direction)}
            onKeyDown={(event) => {
              if (onResize === undefined) {
                return
              }
              if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
                event.preventDefault()
                const delta = event.key === 'ArrowRight' ? 1 : -1
                onResize(
                  instanceId,
                  width + (direction.includes('w') ? -delta : delta),
                  height,
                  direction,
                )
              } else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
                event.preventDefault()
                const delta = event.key === 'ArrowDown' ? 1 : -1
                onResize(
                  instanceId,
                  width,
                  height + (direction.includes('n') ? -delta : delta),
                  direction,
                )
              }
            }}
          />
        )
      })}
      <div className="rack-module__content">
        {conversationMode && keyFile ? <p className="conversation-key-notice">To chat, add your model key as OPENROUTER_API_KEY in <code>{keyFile}</code>, then restart Harness.</p> : conversationMode === 't3' ? <T3Conversation {...conversationContext} onBound={setBoundThread}
          onReady={setT3Ready} focused={conversationFrame}
          gate={showReview && <RackPluginIframe manifest={RACK_MANIFESTS.gate} theme={theme} isRegressionFixture={isRegressionFixture} />} /> : conversationFrame}
      </div>
    </div>
  )
}

function RackSettingsControl({
  manifest,
  scope,
  onScopeChange,
  onOpenChange,
  attunementControl,
  namedStackSelected = false,
  conversationMode, onMode, threadLabel, focusedSettings, voiceTarget, conversationContext, theme,
}: {
  manifest: RackModuleManifest
  scope: RackScope
  onScopeChange?: (scope: RackScope) => void
  onOpenChange?: (open: boolean) => void
  attunementControl?: ReactNode
  namedStackSelected?: boolean
  conversationMode?: ConversationMode
  onMode?: (mode: ConversationMode) => void
  focusedSettings?: ReactNode
  threadLabel?: string
  voiceTarget?: string | null
  conversationContext?: Pick<RackModuleFrameProps, 'instanceId' | 'spatialContext' | 'attunement'>
  theme?: ThemeId
}) {
  const [open, setOpen] = useState(false)
  const [voiceActive, setVoiceActive] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const scopeAdjustable = (manifest.actions as readonly string[]).includes('rack.scope.set')
  const spatial = manifest.id === 'recipe'
  const fixedCopy = manifest.default_scope === 'GLOBAL'
    ? 'This module always shows all accessible data.'
    : 'This module follows the nearest thread or stack.'

  const visible = open || (conversationMode === 't3' && voiceActive)
  useEffect(() => { onOpenChange?.(visible) }, [onOpenChange, visible])

  function toggle() {
    setOpen(value => !value)
  }

  useEffect(() => {
    if (!open) return
    const close = (event: PointerEvent) => {
      if (event.target instanceof Node && !rootRef.current?.contains(event.target)) {
        setOpen(false)
      }
    }
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setOpen(false)
    }
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('keydown', escape)
    }
  }, [open])

  const scopeControls = scopeAdjustable && (<>
    <p>Choose what this module {spatial ? 'watches' : 'follows'}.</p>
    <div className="rack-module__scope" aria-label={`${manifest.name} view`}>
      {(['GLOBAL', 'ATTUNED'] as const).map((value) => (
        <Button
          key={value}
          type="button"
          aria-pressed={scope === value && !namedStackSelected}
          onClick={() => onScopeChange?.(value)}
        >
          {value === 'GLOBAL' ? 'Everything' : spatial ? 'Nearest frame' : 'Nearest source'}
        </Button>
      ))}
    </div>
    {attunementControl}
  </>)

  return (
    <div ref={rootRef} className="rack-module__settings" data-settings-open={visible || undefined}>
      <Button action="settings" iconOnly={!conversationMode} variant="bare"
        className="rack-module__settings-toggle"
        type="button"
        data-testid={`rack-settings-${manifest.id}`}
        aria-label={`${manifest.name} settings`}
        aria-expanded={open}
        data-tooltip={`${manifest.name} settings`}
        data-tooltip-detail="Open its view and module options."
        onClick={toggle}
      >{conversationMode && styleName(conversationMode)}</Button>
      {conversationMode ? (
        <div className="rack-module__settings-dialog chat-settings" role="dialog" aria-label="Conversation settings"
          hidden={!visible}>
          {open && <>
            <header><strong>Conversation settings</strong><Button action="close" iconOnly onClick={toggle} aria-label="Close Conversation settings" /></header>
            <div>Chat style</div><div className="conversation-mode" role="group" aria-label="Chat style">
              {(['t3', 'focused', 'stack'] as const).map(mode => <Button type="button" key={mode}
                aria-pressed={conversationMode === mode} onClick={() => { onMode?.(mode); toggle() }}>{styleName(mode)}</Button>)}
            </div>
          </>}
          {conversationMode === 't3' && theme && <RackPluginIframe manifest={manifest} theme={theme}
            {...conversationContext} conversationMode="t3" voiceTarget={voiceTarget} onVoiceActive={setVoiceActive} />}
          {open && scopeControls}
          {focusedSettings}
          {open && conversationMode !== 't3' && <div>Thread · {threadLabel}</div>}
        </div>
      ) : open && (
        <dialog open className="rack-module__settings-dialog" aria-label={`${manifest.name} settings`}>
          {scopeAdjustable ? (
            <>
              <header>
                <strong>{manifest.name}</strong>
                <Button action="close" iconOnly
                  type="button"
                  aria-label={`Close ${manifest.name} settings`}
                  onClick={toggle}
                />
              </header>
              {scopeControls}
            </>
          ) : (
            <p>{fixedCopy}</p>
          )}
        </dialog>
      )}
    </div>
  )
}

function styleName(mode: ConversationMode) {
  return {t3: 'T3', focused: 'Focused', stack: 'Deck'}[mode]
}

function RackRemoteApp({ moduleId }: { moduleId: RackModuleManifest['id'] }) {
  return (
    <RackRemoteProvider
      moduleId={moduleId}
      regressionFixtureMarker={<RegressionFixtureMarker remote />}
    >
      <RackRemoteSurface moduleId={moduleId} />
    </RackRemoteProvider>
  )
}

function RegressionFixtureMarker({ remote = false }: { remote?: boolean }) {
  const requested = new URLSearchParams(globalThis.location.search).get('fixture')
  const label = requested !== null && /^[A-Z][A-Z0-9]* REGRESSION$/.test(requested)
    ? requested
    : 'UNVERIFIED REGRESSION'
  return (
    <div
      className={`m2c-regression-fixture${remote ? ' m2c-regression-fixture--remote' : ''}`}
      aria-hidden="true"
    >
      <strong>{label} FIXTURE</strong>
      <span>DETERMINISTIC EVIDENCE · NOT THE OWNER APP</span>
    </div>
  )
}

function RackRemoteSurface({ moduleId }: { moduleId: RackModuleManifest['id'] }) {
  const selection = useRackSelection()
  const drawerOpen = rackModuleSelectionIsOpen(selection, moduleId)
  const conversationMode = new URLSearchParams(globalThis.location.search).get('conversation_mode') ?? 't3'
  return (
    <div
      className={`rack-remote rack-remote--${moduleId}`}
      data-rack-remote={moduleId}
      data-drawer-open={drawerOpen || undefined}
    >
      {moduleId === 'header' ? (
        <HeaderModule />
      ) : moduleId === 'spend_strip' ? (
        <SpendStrip />
      ) : moduleId === 'threads' ? (
        <ThreadsModule />
      ) : moduleId === 'conversation' ? (
        new URLSearchParams(location.search).has('settings_only') ? <FocusedSettingsSlot /> :
        conversationMode === 't3' ? <T3Voice /> : conversationMode === 'stack' ? <SymphonyDeck /> : <ChatModuleSlot />
      ) : moduleId === 'memory' ? (
        <MemoryModule />
      ) : moduleId === 'vitals' ? (
        <VitalsModule />
      ) : moduleId === 'palace_state' ? (
        <PalaceStateModule />
      ) : moduleId === 'context_bars' ? (
        <ContextBars />
      ) : moduleId === 'thread_end' ? (
        <ThreadEndModule />
      ) : moduleId === 'palace_queue' ? (
        <PalaceQueueModule />
      ) : moduleId === 'model_device' ? (
        <ModelDevice />
      ) : moduleId === 'memory_graph' ? (
        <MemoryGraph />
      ) : moduleId === 'palace_nebula' ? (
        <PalaceNebula />
      ) : moduleId === 'farm' || moduleId === 'roots' ? (
        <WorkVisualization initialView={moduleId} />
      ) : moduleId === 'injection_console' ? (
        <InjectionConsole />
      ) : moduleId === 'jobs' ? (
        <JobsModule />
      ) : moduleId === 'security' ? (
        <SecurityModule />
      ) : moduleId === 'profiler' ? (
        <ProfilerModule />
      ) : moduleId === 'recipe' ? (
        <RecipeModule />
      ) : (
        <GateModule />
      )}
    </div>
  )
}

function FocusedSettingsSlot() {
  const { selectedThreadId } = useRackSnapshot()
  return <FocusedSettings key={selectedThreadId} />
}

function ChatModuleSlot() {
  const snapshot = useRackSnapshot()
  return <>
    <ChatModule key={snapshot.selectedThreadId ?? 'empty'} />
    <SlashCommandHint />
    <DeckSeenMarker />
  </>
}

/** M3W5B-38: the answer this Focused conversation shows is seen, so it leaves the Deck. */
function DeckSeenMarker() {
  const snapshot = useRackSnapshot()
  const messages = snapshot.selectedThreadId === null ? [] : snapshot.threads[snapshot.selectedThreadId]?.messages ?? []
  let latest: string | null = null
  for (let index = messages.length - 1; index >= 0 && latest === null; index -= 1) {
    const message = messages[index]!
    if (message.role === 'assistant' && !message.partial && message.events.some((event) => (
      event.event_kind === 'proposed_response' && event.proposal_run_id === message.run_id
    ))) latest = message.run_id
  }
  useEffect(() => {
    if (latest !== null && document.visibilityState === 'visible') markProposalSeen(latest)
  }, [latest])
  return null
}

// M3EX-30: the commands the daemon understands, listed the moment "/" is typed.
const SLASH_COMMANDS = [
  ['/remember', 'Save a fact to your Palace.'],
  ['/compact', 'Shorten this conversation; the journal keeps it all.'],
  ['/model', 'Switch this thread to an OpenRouter model.'],
  ['/move', 'Move this thread to another folder in its workspace.'],
  ['/browser allow-web', "Let this thread's browser open any site."],
] as const

/** Read-only beside the composer (peers hold the composer itself): follows #prompt-input. */
function SlashCommandHint() {
  const [hint, setHint] = useState<{ typed: string; x: number; y: number } | null>(null)
  const read = useCallback(() => {
    const input = document.getElementById('prompt-input')
    if (!(input instanceof HTMLTextAreaElement) || !/^\/\S*$/u.test(input.value)) {
      setHint(null)
      return
    }
    const rect = input.getBoundingClientRect()
    setHint((current) => current?.typed === input.value && current.x === rect.left + rect.width / 2 &&
      current.y === rect.top - 8 ? current : { typed: input.value, x: rect.left + rect.width / 2, y: rect.top - 8 })
  }, [])
  // M3W5B-37: sending clears the composer without an input event, so a shown hint re-checks it.
  useEffect(() => {
    if (hint === null) return
    const timer = globalThis.setInterval(read, 400)
    return () => globalThis.clearInterval(timer)
  }, [hint, read])
  useEffect(() => {
    document.addEventListener('input', read)
    document.addEventListener('keyup', read)
    document.addEventListener('focusout', read)
    return () => {
      document.removeEventListener('input', read)
      document.removeEventListener('keyup', read)
      document.removeEventListener('focusout', read)
    }
  }, [read])
  const matches = hint === null ? [] : SLASH_COMMANDS.filter(([command]) => (memoryAvailable || command !== '/remember') && command.startsWith(hint.typed))
  if (hint === null || matches.length === 0) return null
  return <aside className="control-tooltip" data-placement="above" data-testid="slash-commands"
    aria-label="Commands" style={{ left: hint.x, top: hint.y }}>
    {matches.map(([command, meaning]) => <Fragment key={command}><strong>{command}</strong><span>{meaning}</span></Fragment>)}
  </aside>
}

function HeaderModule() {
  const snapshot = useRackSnapshot()
  const selection = useRackSelection()
  const { query, selection: selectionBus } = useRackPlugin()
  const [palaceStatus, setPalaceStatus] = useState<PalaceStatus>('checking')
  const [palaceName, setPalaceName] = useState('')
  const selectedThread = snapshot.selectedThreadId === null
    ? null
    : snapshot.threads[snapshot.selectedThreadId]
  const memoryTotal = selectedThread?.memoryPanel.total ?? 0
  const threadsOpen = rackModuleSelectionIsOpen(selection, 'threads')
  const memoriesOpen = rackModuleSelectionIsOpen(selection, 'memory')
  // F230: a local-copy notice means a Palace check just failed; ask again so the header agrees.
  const probePalace = useRef(() => {})
  const localCopyNotice = (selectedThread?.lastError?.detail as { code?: string } | null)?.code === 'memory_local_copy'
    ? selectedThread?.lastError
    : null
  useEffect(() => {
    if (localCopyNotice) probePalace.current()
  }, [localCopyNotice])

  useEffect(() => {
    if (!memoryAvailable || snapshot.connection !== 'connected') return
    let active = true
    void query.query({ resource: 'palace' }).then(({ data }) => {
      if (active && typeof data === 'string') setPalaceName(data)
    }).catch(() => {})
    const probe = () => {
      void query.query({ resource: 'vitals', as_of: 'now' })
        .then((result) => {
          if (active) setPalaceStatus(result.status === 'live' ? 'ready' : 'unavailable')
        })
        .catch(() => {
          if (active) setPalaceStatus('unavailable')
        })
    }
    queueMicrotask(() => {
      if (active) setPalaceStatus('checking')
    })
    probe()
    probePalace.current = probe
    const interval = globalThis.setInterval(probe, 60_000)
    return () => {
      active = false
      globalThis.clearInterval(interval)
    }
  }, [query, snapshot.connection])

  function toggleModule(moduleId: 'threads' | 'memory') {
    const alreadyOpen = rackModuleSelectionIsOpen(selection, moduleId)
    selectionBus.select(alreadyOpen ? null : { kind: 'module', id: moduleId })
  }

  return (
    <header className="topbar">
      <div className="brand" aria-label="Osimos">
        {/* SD-073: a snake eating its tail around the moon, readable at header and favicon size. */}
        <svg className="brand__mark" viewBox="0 0 64 64" role="img" aria-label="Ouroboros around the moon">
          <circle cx="32" cy="32" r="11" fill="currentColor" opacity="0.75" />
          <path d="M 21.2 33.9C21.6 33.9 23.1 33.6 23.8 33.6C24.5 33.6 25 34.1 25.4 33.9C25.8 33.6 26.3 32.7 26.3 32.1C26.3 31.5 25.4 30.6 25.6 30.2C25.8 29.8 26.7 29.6 27.4 29.6C28.1 29.6 29.1 30.6 29.6 30.4C30.1 30.2 30.4 29.2 30.4 28.6C30.3 28 29.2 27.4 29.3 26.8C29.4 26.2 30.1 25.5 30.8 25.2C31.5 24.9 32.8 25.2 33.2 24.9C33.6 24.6 33.5 23.7 33.4 23.2C33.2 22.7 32.3 22.2 32.3 21.9C32.3 21.6 33.3 21.2 33.5 21.1A11 11 0 0 0 21.2 33.9Z" fill="var(--ground)" opacity="0.45" />
          <path d="M 42.3 35.8C42.1 35.7 41.4 35.4 40.9 35.2C40.4 35 39.8 34.3 39.2 34.4C38.7 34.5 37.8 35.1 37.6 35.6C37.4 36.1 38.2 37 37.9 37.4C37.6 37.8 36.5 38.2 36 38.3C35.5 38.3 35 37.5 34.6 37.7C34.2 37.9 33.8 38.9 33.9 39.4C34 39.9 35.1 40.4 35.2 40.9C35.3 41.4 34.8 42.1 34.3 42.4C33.8 42.7 32.7 42.9 32.4 43A11 11 0 0 0 42.3 35.8ZM39.4 27.8C39.6 28.2 39.3 29 39 29.4C38.7 29.8 38 30 37.6 29.9C37.2 29.8 36.8 29.1 36.8 28.6C36.8 28.1 37.4 27.1 37.8 27C38.2 26.9 39.2 27.4 39.4 27.8Z" fill="var(--ground)" opacity="0.32" />
          <path d="M 35.9 6.2C32.2 5.7 28.4 6.1 24.9 7.2C21.4 8.3 18.1 10.2 15.5 12.7C12.8 15.1 10.6 18.2 9.2 21.5C7.8 24.8 7.2 28.4 7.3 31.9C7.4 35.4 8.2 38.9 9.8 42.1C11.3 45.2 13.5 48 16.2 50.1C18.9 52.3 22 53.9 25.3 54.7C28.6 55.6 32 55.7 35.3 55.1C38.6 54.5 41.7 53.2 44.4 51.4C47.1 49.5 49.4 47 51.1 44.3C52.7 41.5 53.8 38.3 54.1 35.2C54.4 32 54.1 28.7 53.1 25.8C52.1 22.8 50.4 20 48.3 17.8C46.2 15.5 43.6 13.7 40.8 12.6A1.3 1.3 0 0 1 39.7 15C42.1 16.2 44.2 17.9 45.8 19.9C47.5 22 48.7 24.4 49.3 26.9C49.9 29.4 50 32 49.5 34.5C49 37 48 39.3 46.6 41.4C45.1 43.4 43.3 45.1 41.2 46.3C39.1 47.5 36.7 48.2 34.3 48.5C32 48.7 29.6 48.4 27.4 47.6C25.2 46.9 23.2 45.6 21.5 44C19.9 42.4 18.6 40.5 17.8 38.4C17 36.4 16.6 34.1 16.7 31.9C16.9 29.8 17.5 27.6 18.5 25.7C19.5 23.9 20.9 22.2 22.5 20.9C24.2 19.7 26.1 18.8 28.1 18.3C30.1 17.9 32.1 17.9 34.1 18.3Z" fill="currentColor" />
          <path d="M 32.6 6C35.2 6.2 36.1 2.9 42.1 4.4C45.6 5.9 46.7 8 48.5 9.4C50.6 12.4 50.4 14.2 49.4 14.1C48.3 14.5 47.4 14.1 46.7 13.5L46.4 13.5Q46.6 14.5 45.2 14.9L45 13.4L37.7 12.8L42.4 18.6C42.8 19.3 41.5 20.9 40.7 20.4C38.4 19.5 35.5 18.4 34.1 18.1C33.1 17.8 33 18 32.3 18Z" fill="currentColor" />
          <circle cx="42.8" cy="9" r="3" fill="var(--ground)" />
          <path d="M 43.8 7Q44 8.2 43.4 9.3Q42.9 10.4 41.9 11Q41.7 9.8 42.2 8.8Q42.7 7.6 43.8 7Z" fill="currentColor" />
        </svg>
        <span className="brand__word">Osimos</span>
      </div>
      <span className="app-settings-reserve" aria-hidden="true" />

      <div className="mobile-navigation">
        <Button variant="bare"
          className="mobile-threads"
          type="button"
          data-testid="mobile-threads"
          aria-label={`Threads ${snapshot.catalog.length.toString().padStart(2, '0')}`}
          data-tooltip-detail="Open the list of conversations."
          aria-expanded={threadsOpen}
          onClick={() => toggleModule('threads')}
        >
          <span className="mobile-navigation__label">Threads</span>
          <span>{snapshot.catalog.length.toString().padStart(2, '0')}</span>
        </Button>
        {memoryAvailable && <Button variant="bare"
          className="mobile-memories"
          type="button"
          data-testid="mobile-memories"
          aria-label={`Memory ${memoryTotal}`}
          data-tooltip-detail="Open the memories this thread uses."
          aria-expanded={memoriesOpen}
          onClick={() => toggleModule('memory')}
        >
          <span className="mobile-navigation__label">Memory</span>
          <span>{memoryTotal}</span>
        </Button>}
      </div>

      <p
        className={`connection connection--${snapshot.connection} connection--palace-${palaceStatus}`}
        data-testid="connection"
        aria-live="polite"
      >
        <span className="connection__signal" aria-hidden="true" />
        {palaceName && <span data-testid="palace-name">{palaceName} · </span>}
        {!memoryAvailable && snapshot.connection === 'connected' ? 'Connected' : ownerConnectionCopy(snapshot.connection, palaceStatus)}
      </p>
    </header>
  )
}

function ThreadsModule() {
  const snapshot = useRackSnapshot()
  const { events, selection, query } = useRackPlugin()
  const [archiveBusyThreadId, setArchiveBusyThreadId] = useState<string | null>(null)
  const [archiveFailure, setArchiveFailure] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [workspaceDraft, setWorkspaceDraft] = useState('')
  const [createFailure, setCreateFailure] = useState<string | null>(null)
  const [bindingLegacy, setBindingLegacy] = useState(false)
  const [legacyWorkspaceDraft, setLegacyWorkspaceDraft] = useState('')
  const selectedEntry = snapshot.catalog.find(
    (entry) => entry.thread_id === snapshot.selectedThreadId,
  )
  const knownLocations = useMemo(
    () => Array.from(new Set(snapshot.catalog.flatMap((entry) => [
      entry.current_location,
      entry.workspace_root,
    ]).filter((value): value is string => value !== null))),
    [snapshot.catalog],
  )
  // TASTE-07 / M3W5B-34: a scheduled job's runs belong to the Jobs module, which opens them.
  const [jobThreadIds, setJobThreadIds] = useState<ReadonlySet<string>>(() => new Set())
  useEffect(() => {
    if (!memoryAvailable) return
    query.query({ resource: 'jobs', as_of: 'now' }).then((result) => {
      const runs = (result.data as { runs?: { thread_id?: unknown }[] } | null)?.runs ?? []
      setJobThreadIds(new Set(runs.flatMap((run) => typeof run.thread_id === 'string' ? [run.thread_id] : [])))
    }).catch(() => undefined)
  }, [query, snapshot.catalog.length])
  const sortedCatalog = useMemo(
    () => snapshot.catalog.filter((entry) => !entry.archived && (entry.damage || !jobThreadIds.has(entry.thread_id)))
      .sort((left, right) => right.updated_at.localeCompare(left.updated_at)),
    [snapshot.catalog, jobThreadIds],
  )
  const titles = useMemo(() => distinctThreadTitles(sortedCatalog), [sortedCatalog])
  const selectedModel = snapshot.selectedThreadId === null
    ? null
    : snapshot.threads[snapshot.selectedThreadId]?.resolvedModel ?? selectedEntry?.model ?? null
  const browser = useModelBrowser(snapshot.selectedThreadId, selectedModel)
  const fixtureThreadCount = snapshot.catalog.filter((entry) => isLegacyFixtureTitle(entry.title)).length
  const createThreadAtDraft = () => {
    const workspaceRoot = workspaceDraft.trim()
    if (workspaceRoot === '') return
    setCreateFailure(null)
    void events.dispatch({
      type: 'thread.create',
      workspace_root: workspaceRoot,
    }).then(() => setCreating(false)).catch((error: unknown) => {
      setCreateFailure(
        failureMessage(error, 'The folder could not be opened. Choose an existing project folder.'),
      )
    })
  }
  const bindDraftFolder = (threadId: string) => {
    const workspaceRoot = legacyWorkspaceDraft.trim()
    if (workspaceRoot === '') return
    void events.dispatch({
      type: 'thread.bind_workspace',
      thread_id: threadId,
      workspace_root: workspaceRoot,
    }).then(() => setBindingLegacy(false)).catch(() => undefined)
  }

  return (
    <aside className="thread-rail" aria-labelledby="thread-rail-title">
      <div className="thread-rail__header">
        <h2 id="thread-rail-title">Threads</h2>
        <Button action="close" iconOnly variant="bare"
          className="rail-close"
          type="button"
          data-testid="mobile-close-threads"
          aria-label="Close threads"
          data-tooltip-detail="Return to the conversation."
          onClick={() => selection.select(null)}
        />
      </div>

      <div className="thread-rail__actions">
        <Button action="add" variant="primary"
          className="new-thread"
          type="button"
          data-testid="new-thread"
          data-tooltip="New thread"
          data-tooltip-detail="Start a conversation in a folder you choose."
          onClick={() => {
            setCreateFailure(null)
            // M3W5B-34: a new thread starts where the selected one started, not where its agent wandered.
            setWorkspaceDraft(
              selectedEntry?.workspace_root ?? selectedEntry?.current_location ?? '',
            )
            setCreating((value) => !value)
          }}
        >
          New thread
        </Button>
        {selectedEntry?.workspace_root === null && selectedEntry.project_key !== null && (
            <Button
              className="new-thread"
              type="button"
              data-testid="bind-thread-folder"
              data-tooltip="Bind to a folder"
              data-tooltip-detail="Give this older thread a working folder."
              onClick={() => {
                setLegacyWorkspaceDraft('')
                setBindingLegacy((value) => !value)
              }}
            >
              Bind to folder
            </Button>
        )}
        {fixtureThreadCount > 0 && (
          <Button action="remove" variant="danger"
            className="fixture-catalog-cleanup"
            type="button"
            data-tooltip-detail="Remove threads left behind by verification fixtures."
            onClick={() => {
              void events.dispatch({ type: 'catalog.cleanup-fixtures' })
            }}
          >
            Remove {fixtureThreadCount} fixture {fixtureThreadCount === 1 ? 'thread' : 'threads'}
          </Button>
        )}
      </div>

      {creating && (
        <form
          className="thread-create"
          data-testid="thread-create"
          onSubmit={(event) => {
            event.preventDefault()
            createThreadAtDraft()
          }}
        >
          <label htmlFor="thread-workspace-root">Start this thread in</label>
          <div className="thread-create__row">
            <TextField
              id="thread-workspace-root"
              data-testid="thread-workspace-root"
              data-tooltip-detail="The folder this thread works in; type a path or pick one used before."
              type="text"
              list="known-thread-locations"
              value={workspaceDraft}
              placeholder="Choose or type a folder path"
              autoFocus
              onChange={(event) => setWorkspaceDraft(event.currentTarget.value)}
            />
            <Button action="add" variant="primary"
              type="submit"
              disabled={workspaceDraft.trim() === ''}
              onClick={(event) => {
                event.preventDefault()
                createThreadAtDraft()
              }}
            >
              Create
            </Button>
          </div>
          <datalist id="known-thread-locations">
            {knownLocations.map((location) => <option value={location} key={location} />)}
          </datalist>
          {createFailure !== null && <p role="alert">{createFailure}</p>}
        </form>
      )}

      {selectedEntry !== undefined && (
        (selectedEntry.workspace_root === null && selectedEntry.project_key !== null && bindingLegacy) ||
        snapshot.threads[selectedEntry.thread_id]?.workspaceMissing === true
      ) && (
            <form
              className="thread-create"
              data-testid="thread-bind-workspace"
              onSubmit={(event) => {
                event.preventDefault()
                bindDraftFolder(selectedEntry.thread_id)
              }}
            >
              <label htmlFor="legacy-thread-workspace-root">
                {snapshot.threads[selectedEntry.thread_id]?.workspaceMissing === true
                  ? "This thread's folder was moved or renamed. Where is it now?"
                  : 'Folder for this thread'}
              </label>
              <div className="thread-create__row">
                <TextField
                  id="legacy-thread-workspace-root"
                  data-testid="legacy-thread-workspace-root"
                  type="text"
                  list="known-thread-locations"
                  value={legacyWorkspaceDraft}
                  placeholder="Choose or type a folder path"
                  autoFocus
                  onChange={(event) => setLegacyWorkspaceDraft(event.currentTarget.value)}
                />
                <Button variant="primary" type="submit" disabled={legacyWorkspaceDraft.trim() === ''}
                  onClick={(event) => {
                    // F135 (M3EX-14): module frames forbid form submission, so the button binds.
                    event.preventDefault()
                    bindDraftFolder(selectedEntry.thread_id)
                  }}
                >Bind folder</Button>
              </div>
            </form>
          )}

      <nav className="thread-list" data-testid="thread-list" aria-label="Known threads">
        {/* FL-205: the project is named once, over its threads, never as a path. */}
        {projectGroups(sortedCatalog).map((group) => (
        <section className="thread-group" key={group.key} aria-label={group.name} data-testid="thread-group">
          <div className="thread-group__name">{group.name}</div>
        {group.entries.map((entry) => {
          const runtime = snapshot.threads[entry.thread_id]
          const isSelected = entry.thread_id === snapshot.selectedThreadId
          const title = titles.get(entry.thread_id) ?? visibleThreadTitle(entry.title)
          if (entry.damage) return (
            <div key={entry.thread_id} className="thread-item" data-thread-id={entry.thread_id}>
              <div className="thread-item__select" aria-disabled="true">
                <span className="thread-item__title">{title}</span>
                <span className="thread-item__recovery">{entry.damage}</span>
              </div>
            </div>
          )
          const liveState = runtime?.activeRun?.state
          const queueCount = runtime?.queuedPrompts.length ?? 0
          const outboundCount = runtime?.outboundPrompts.length ?? 0
          const detail = runtime?.awaitingSnapshot
            ? ''
            : liveState === 'cancelling'
              ? 'Stopping'
              : liveState === 'waiting_gate'
                ? runtime?.openGate ? 'Review memory' : pausedAt(runtime?.messages ?? [])
                : liveState !== undefined
                  ? 'Live'
                  : outboundCount > 0
                    ? 'Sending'
                    : queueCount > 0
                      ? `${queueCount} queued`
                      : runtime?.messages.length
                        ? `${runtime.messages.length} messages`
                        : 'Empty'
          const archiveDisabled = archiveBusyThreadId !== null || liveState !== undefined
          // FL-205: the path lives in the tip.
          const location = entry.current_location ?? entry.workspace_root
          return (
            <div
              key={entry.thread_id}
              className={`thread-item${isSelected ? ' thread-item--selected' : ''}`}
              data-thread-id={entry.thread_id}
            >
              <Button variant="bare"
                className="thread-item__select"
                type="button"
                data-tooltip={title}
                data-tooltip-detail={location === null ? 'Open this thread.' : `Open this thread · ${location}`}
                aria-current={isSelected ? 'page' : undefined}
                onClick={() => {
                  selection.select({ kind: 'thread', id: entry.thread_id })
                  void events
                    .dispatch({ type: 'thread.select', thread_id: entry.thread_id })
                    .catch(() => undefined)
                }}
              >
                <span className="thread-item__title">{title}</span>
                <span className="thread-item__meta">{detail}</span>
                <span className="thread-item__model" data-testid="thread-model">
                  {threadModelMark(browser, entry, isSelected ? { model: selectedModel } : null)}
                </span>
              </Button>
              <ConfirmButton action="archive" iconOnly={archiveBusyThreadId !== entry.thread_id}
                className="thread-item__archive"
                type="button"
                aria-label={`Archive ${title}`}
                data-tooltip={`Archive ${title}`}
                data-tooltip-detail={memoryAvailable ? "Extract its memories for review, then close the thread. Asks first." : "Close this thread. Asks first."}
                disabled={archiveDisabled}
                question={`Archive “${title}”?`}
                lost={memoryAvailable ? "The thread closes and leaves this list; its memories go to your review." : "The thread closes and leaves the list."}
                onConfirm={() => {
                  setArchiveBusyThreadId(entry.thread_id)
                  setArchiveFailure(null)
                  void events.dispatch({ type: 'thread.archive', thread_id: entry.thread_id })
                    .catch((error: unknown) => setArchiveFailure(failureMessage(error, 'That thread could not be archived. Try again from the thread.')))
                    .finally(() => setArchiveBusyThreadId(null))
                }}
              >
                {archiveBusyThreadId === entry.thread_id ? 'Archiving…' : undefined}
              </ConfirmButton>
            </div>
          )
        })}
        </section>
        ))}
      </nav>

      {archiveFailure !== null && <p className="thread-archive-error" role="alert">{archiveFailure}</p>}

    </aside>
  )
}

function ThreadWorkspaceContext({
  entry,
  disabled,
  onRename,
}: {
  entry: ThreadCatalogEntry
  disabled: boolean
  onRename: (label: string) => Promise<unknown>
}) {
  const [label, setLabel] = useState(entry.project_label ?? '')
  const [status, setStatus] = useState('')

  function saveLabel() {
    const next = label.trim()
    if (next === '' || next === entry.project_label) return
    setStatus('Saving…')
    void onRename(next)
      .then(() => setStatus('Saved'))
      .catch(() => setStatus('Couldn’t rename this project.'))
  }

  return (
    <form
      className="project-selector thread-workspace"
      aria-label="Thread workspace"
      onSubmit={(event) => {
        event.preventDefault()
        saveLabel()
      }}
    >
      <label htmlFor="current-project-label">
        <span>Project</span>
        <TextField
          id="current-project-label"
          data-testid="current-project"
          type="text"
          value={label}
          disabled={disabled}
          onChange={(event) => {
            setLabel(event.currentTarget.value)
            setStatus('')
          }}
          onBlur={saveLabel}
        />
      </label>
      <span
        className="thread-workspace__location"
        data-testid="thread-location"
        title={entry.current_location ?? undefined}
      >
        WHERE · {/* M3W6B-14: a long path keeps its end; FL-205: it starts at the project, not a scratch path. */}
        <span className="thread-workspace__path"><bdi dir="ltr">{locationInProject(entry) ?? 'Location unavailable'}</bdi></span>
      </span>
      <span className="project-selector__status" aria-live="polite">{status}</span>
    </form>
  )
}

function IncompleteSaveNotice({ incident, ready }: { incident: string; ready: boolean }) {
  const key = `osimos.seen-incomplete-save.${incident}`
  const [seen] = useState(() => {
    try { return localStorage.getItem(key) !== null } catch { return false }
  })
  const line = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!line.current) return
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry?.isIntersecting || entry.intersectionRatio < 0.5 || entry.intersectionRect.height === 0) return
      try { localStorage.setItem(key, '1') } catch { /* Still show it with storage disabled. */ }
      observer.disconnect()
    }, { threshold: 0.5 })
    observer.observe(line.current)
    return () => observer.disconnect()
  }, [key, ready])
  return seen || !ready ? null : (
    <div ref={line} className="error-line" role="status">
      <span className="error-line__message">The last save was incomplete. This conversation continues from the last saved message.</span>
    </div>
  )
}

function FocusedSettings() {
  const snapshot = useRackSnapshot()
  const rackSelection = useRackSelection()
  const { events, selection } = useRackPlugin()
  const selectedThreadId = snapshot.selectedThreadId
  const selectedThread = selectedThreadId === null ? null : snapshot.threads[selectedThreadId]
  const selectedMeta = snapshot.catalog.find((entry) => entry.thread_id === selectedThreadId)
  // FL-206: one read of the model list for the chip and the configuration disclosure.
  const browser = useModelBrowser(selectedThreadId, selectedThread?.resolvedModel ?? null)
  const [orchestrationChoice, setOrchestration] = useState<'Duet' | 'Symphony' | null>(null)
  const [error, setError] = useState('')
  const messages = selectedThread?.messages ?? []
  const activeRun = selectedThread?.activeRun ?? null
  const awaitingSnapshot = selectedThread?.awaitingSnapshot ?? true
  const projectSwitching = awaitingSnapshot && rackSelection?.kind === 'project'
  const composerDisabled = snapshot.connection !== 'connected' || awaitingSnapshot ||
    !!selectedThread?.openGate || !!selectedThread?.workspaceMissing
  const orchestration = orchestrationChoice ?? (
    messages.some((message) => message.role === 'assistant' && message.events.some((event) =>
      String(event.event_kind).startsWith('symphony_'))) ? 'Symphony' : 'Duet'
  )
  return <section className="focused-settings">
        <div className="chat-header__orchestration">
          <label>Orchestration
            <Select aria-label="Orchestration mode" value={orchestration} onChange={(event) => {
              const next = event.target.value as 'Duet' | 'Symphony'
              setOrchestration(next)
            }}>
              <option>Duet</option><option>Symphony</option>
            </Select>
          </label>
          {orchestration === 'Symphony' && (
            <Button type="button" disabled={composerDisabled /* WALL attention / C.6, H7: respect the current gate and snapshot. */} onClick={() => {
              void events.dispatch({ type: 'prompt.submit', prompt: 'Take this to a Symphony.' })
                .catch(() => setError('The deliberation could not be opened.'))
            }}>Compose Symphony</Button>
          )}
        </div>
        <details><summary>{orchestration} configuration</summary>
          <AgentPolicies level={orchestration} browser={browser} />
        </details>
        <div className="chat-header__context">
          {selectedMeta?.workspace_root !== null && selectedMeta !== undefined ? (
            <ThreadWorkspaceContext
              key={`${selectedMeta.thread_id}:${selectedMeta.project_label ?? ''}`}
              entry={selectedMeta}
              disabled={false}
              onRename={(projectLabel) => events.dispatch({
                type: 'thread.rename_project',
                thread_id: selectedMeta.thread_id,
                project_label: projectLabel,
              })}
            />
          ) : (
            <ProjectSelector
              selectedThreadId={selectedThreadId}
              currentProjectKey={snapshot.currentProjectKey}
              projectPaths={snapshot.projectPaths}
              awaitingSnapshot={awaitingSnapshot}
              switching={projectSwitching}
              onSelect={(projectKey) => events.dispatch({
                type: 'project.select',
                project_key: projectKey,
              })}
            />
          )}
          <ModelSwitch
            browser={browser}
            threadId={selectedThreadId}
            model={selectedThread?.resolvedModel ?? null}
            busy={activeRun !== null}
            onOpenDevice={() => selection.select({ kind: 'module', id: 'model_device' })}
          />
          <ToolInventory key={selectedThreadId} threadId={selectedThreadId} />
        </div>
    {error && <p role="status">{error}</p>}
  </section>
}

function ChatModule() {
  const snapshot = useRackSnapshot()
  const { events } = useRackPlugin()
  const selectedThreadId = snapshot.selectedThreadId
  const selectedThread = selectedThreadId === null ? null : snapshot.threads[selectedThreadId]
  const selectedMeta = snapshot.catalog.find((entry) => entry.thread_id === selectedThreadId)
  const [draft, setDraft] = useState(() =>
    selectedThreadId === null ? '' : snapshot.drafts[selectedThreadId] ?? '')
  const [pendingImage, setPendingImage] = useState<PendingImage | null>(null)
  const [imageStatus, setImageStatus] = useState('')
  const [steeredRunId, setSteeredRunId] = useState<string | null>(null)
  const [imageBusy, setImageBusy] = useState(false)
  const [promptBusy, setPromptBusy] = useState(false)
  const [hasUnread, setHasUnread] = useState(false)
  const [archiveBusy, setArchiveBusy] = useState(false)
  const [archiveError, setArchiveError] = useState<{ thread: string; message: string } | null>(null)
  const [archiveAsking, setArchiveAsking] = useState<string | null>(null) // the thread the question is about
  const transcriptRef = useRef<HTMLDivElement>(null)
  const composerRef = useRef<HTMLTextAreaElement>(null)
  const imageInputRef = useRef<HTMLInputElement>(null)
  const imageReadGeneration = useRef(0)
  const followOutputRef = useRef(true)
  const messages = useMemo(() => {
    if (selectedThread === null) {
      return EMPTY_MESSAGES
    }
    const represented = new Set(selectedThread.messages.map((message) => message.message_id))
    const optimistic: ChatMessage[] = selectedThread.outboundPrompts
      .filter((outbound) => !represented.has(outbound.prompt_id))
      .map((outbound) => ({
        message_id: outbound.prompt_id,
        run_id: null,
        role: 'user',
        content: outbound.prompt,
        state: 'submitting',
        image: outbound.image_view,
        image_preview_data_url: outbound.image_preview_data_url,
      }))
    return optimistic.length === 0
      ? selectedThread.messages
      : [...selectedThread.messages, ...optimistic]
  }, [selectedThread])
  const activeRun = selectedThread?.activeRun ?? null
  const lastAnswer =messages.filter((message) => message.role === 'assistant').at(-1)
  const requestLimit = lastAnswer?.role === 'assistant'
    ? lastAnswer.events.filter((event) => event.event_kind === 'turn_limit').map((event) => event.request_limit).find((value) => typeof value === 'number') ?? null
    : null
  const compactionPostId = [...messages].reverse().find((message) =>
    message.role === 'assistant' &&
    message.events.some((event) => event.event_kind === 'compaction_completed')
  )?.message_id
  const openGate = memoryAvailable ? selectedThread?.openGate ?? null : null
  const queuedPrompts = selectedThread?.queuedPrompts ?? []
  const awaitingSnapshot = selectedThread?.awaitingSnapshot ?? true
  // WALL attention: C.6 / H7 holds sends at the reviewed gate and snapshot boundary.
  const composerDisabled =
    snapshot.connection !== 'connected' || awaitingSnapshot || openGate !== null ||
    selectedThread?.workspaceMissing === true
  const canSend =
    // WALL money / C.6; INCIDENT F077: one nonempty send, and keep its draft until acknowledgement.
    !composerDisabled &&
    !imageBusy &&
    !promptBusy &&
    draft.trim().length > 0
  // F162: only the opening snapshot stands between this draft and a send.
  const opening = awaitingSnapshot && snapshot.connection === 'connected' && openGate === null &&
    selectedThread?.workspaceMissing !== true && !imageBusy && !promptBusy && draft.trim().length > 0
  const runStates = useMemo(() => {
    const states = new Map<string, UserMessageState>()
    for (const message of messages) {
      if (message.role === 'user' && message.run_id !== null) {
        states.set(message.run_id, message.state)
      }
    }
    return states
  }, [messages])
  // M3SF: each draft's newest run, so its card re-renders signed and shows the live state.
  const symphonyLaunches = useMemo(() => new Map(latestDeckStacks(
    messages.filter((message): message is AssistantTranscriptMessage => message.role === 'assistant'),
  ).reverse().map((stack) => [stack.launch.draft_id, stack])), [messages])


  useEffect(() => {
    followOutputRef.current = true
    globalThis.requestAnimationFrame(() => {
      const transcript = transcriptRef.current
      if (transcript !== null) {
        transcript.scrollTop = transcript.scrollHeight
      }
    })
  }, [selectedThreadId])

  // F165: a refused /remember hands its text back to an empty composer. Keyed on the prompt
  // this composer sent: a refusal can end before the frame ever sees its run as active.
  const sentRememberRef = useRef<string | null>(null)
  useEffect(() => {
    const sent = sentRememberRef.current
    if (sent === null || draft.trim() !== '' || selectedThreadId === null) {
      return
    }
    const prompt = [...messages].reverse().find((message) => message.role === 'user' && message.content === sent)
    const refused = prompt !== undefined && messages.some((message) => message.role === 'assistant' &&
      message.run_id === prompt.run_id && message.events.some((event) => event.event_kind === 'remember_refused'))
    if (refused) {
      sentRememberRef.current = null
      setDraft(sent)
      void events.dispatch({ type: 'draft.update', thread_id: selectedThreadId, draft: sent })
    }
  }, [draft, events, messages, selectedThreadId])

  function archiveThread() {
    // WALL Palace writes / ADR022: one archive extraction per owner action.
    if (selectedThreadId === null || archiveBusy) {
      return
    }
    setArchiveBusy(true)
    setArchiveError(null)
    void events.dispatch({ type: 'thread.archive' })
      .catch((error: unknown) => setArchiveError({ thread: selectedThreadId, message: failureMessage(error, 'That thread could not be archived. Try again from the thread.') }))
      .finally(() => setArchiveBusy(false))
  }

  useEffect(() => {
    const transcript = transcriptRef.current
    if (transcript === null || messages.length === 0) {
      return
    }
    if (followOutputRef.current) {
      globalThis.requestAnimationFrame(() => {
        transcript.scrollTop = transcript.scrollHeight
      })
    } else {
      setHasUnread(true)
    }
  }, [messages])

  useEffect(() => {
    const composer = composerRef.current
    if (composer === null) {
      return
    }
    composer.style.height = 'auto'
    composer.style.height = `${Math.min(composer.scrollHeight, 144)}px`
  }, [draft])

  function transmitPrompt() {
    if (!canSend) {
      if (!opening) return
      // F162: Enter in a thread still opening is said so; the host sends it once the thread opens.
      setImageStatus('Sends as soon as this thread finishes opening.')
    }
    submitDraft()
  }

  function submitDraft() {
    const prompt = draft.trim()
    const image = pendingImage
    sentRememberRef.current = /^\/remember(?:\s|$)/u.test(prompt) ? prompt : null
    setPromptBusy(true)
    const action = image === null
      ? { type: 'prompt.submit' as const, prompt }
      : {
          type: 'prompt.submit' as const,
          prompt,
          image: {
            input: image.input,
            view: image.view,
            image_preview_data_url: image.data_url,
          },
        }
    void events.dispatch(action)
      .then(() => {
        imageReadGeneration.current += 1
        setDraft('')
        setPendingImage(null)
        setImageStatus('')
        if (imageInputRef.current !== null) imageInputRef.current.value = ''
      })
      .catch((error: unknown) => {
        setImageStatus(failureMessage(error, 'The prompt was not sent. Check the connection and try again; your draft is kept.'))
      })
      .finally(() => setPromptBusy(false))
    followOutputRef.current = true
    setHasUnread(false)
  }

  // M3W6B-21: the rewound turn's control leaves with it, so the conversation says what happened
  // and hands the removed prompt back to the message box.
  function onRewound(notice: string, returnedPrompt: string | null) {
    setImageStatus(notice)
    if (returnedPrompt === null || selectedThreadId === null) return
    setDraft(returnedPrompt)
    void events.dispatch({ type: 'draft.update', thread_id: selectedThreadId, draft: returnedPrompt })
  }

  async function interjectPrompt() {
    if (!canSend || activeRun === null || pendingImage !== null) return
    setPromptBusy(true)
    try {
      await events.dispatch({ type: 'prompt.interject', run_id: activeRun.run_id, prompt: draft.trim() })
      setDraft('')
      if (selectedThreadId !== null) {
        await events.dispatch({ type: 'draft.update', thread_id: selectedThreadId, draft: '' })
      }
      setImageStatus('')
      setSteeredRunId(activeRun.run_id)
    } catch (error) {
      setImageStatus(failureMessage(error, 'Steering was not sent. Keep your draft and try again.'))
    } finally { setPromptBusy(false) }
  }

  async function attachImageFiles(files: readonly File[]) {
    if (files.length === 0) return
    // WALL attention / A-052: never silently discard a second selected attachment.
    if (files.length !== 1) {
      setImageStatus('Attach one image at a time.')
      return
    }
    if (pendingImage !== null) {
      setImageStatus('Remove the current image before attaching another.')
      return
    }
    const generation = ++imageReadGeneration.current
    setImageBusy(true)
    setImageStatus('Preparing image…')
    try {
      const prepared = await prepareImage(files[0]!)
      // WALL attention / A-052: a removed image cannot reappear after a late file read.
      if (imageReadGeneration.current !== generation) {
        return
      }
      setPendingImage(prepared)
      setImageStatus(`${prepared.local_filename} attached.`)
    } catch (error) {
      if (imageReadGeneration.current === generation) {
        setImageStatus(
          error instanceof ImageInputError
            ? error.message
            : 'The image could not be read. Choose it again.',
        )
      }
    } finally {
      if (imageReadGeneration.current === generation) setImageBusy(false)
    }
  }

  function onComposerPaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const files = Array.from(event.clipboardData.files)
    if (files.length === 0) return
    event.preventDefault()
    void attachImageFiles(files)
  }

  function removePendingImage() {
    imageReadGeneration.current += 1
    setImageBusy(false)
    setPendingImage(null)
    setImageStatus('Image removed.')
    if (imageInputRef.current !== null) imageInputRef.current.value = ''
  }

  function submitPrompt(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    transmitPrompt()
  }

  function onComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      transmitPrompt()
    }
  }

  function onTranscriptScroll() {
    const transcript = transcriptRef.current
    if (transcript === null) {
      return
    }
    const nearBottom =
      transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 96
    followOutputRef.current = nearBottom
    if (nearBottom) {
      setHasUnread(false)
    }
  }

  function scrollToLatest() {
    const transcript = transcriptRef.current
    if (transcript === null) {
      return
    }
    followOutputRef.current = true
    setHasUnread(false)
    transcript.scrollTo({ top: transcript.scrollHeight })
  }

  return (
    <main className="chat-panel" aria-labelledby="thread-title">
      <header className="chat-header">
        <h1 id="thread-title">
          {selectedMeta === undefined ? 'Opening thread' : distinctThreadTitles(snapshot.catalog.filter((entry) => !entry.archived)).get(selectedMeta.thread_id) ?? visibleThreadTitle(selectedMeta.title)}
        </h1>
        <div className="run-metrics" aria-label="Run status">
          {activeRun !== null && (
            <span className={`run-state run-state--${activeRun.state}`}>
              {activeRun.state === 'cancelling'
                ? 'Stopping'
                : activeRun.state === 'waiting_gate'
                  ? openGate ? 'Memory review' : pausedAt(selectedThread?.messages ?? [])
                  : 'Run active'}
            </span>
          )}
          {queuedPrompts.length > 0 && <span>{queuedPrompts.length} queued</span>}
          {selectedThread?.usage !== null && selectedThread?.usage !== undefined && (
            <span
              data-testid="usage"
              data-tooltip-detail={requestLimit === null ? undefined : `Each turn stops after ${requestLimit} model requests; send "continue" to keep going.`}
            >
              {selectedThread.usage.requests}{requestLimit === null ? '' : ` / ${requestLimit}`} req · {selectedThread.usage.input_tokens} in ·{' '}
              {selectedThread.usage.output_tokens} out
            </span>
          )}
          {selectedThreadId !== null && <span>{shortId(selectedThreadId)}</span>}
        </div>
      </header>

      {(snapshot.globalError !== null || selectedThread?.lastError !== null) ? (
        <div className="error-line" role="status" data-testid="error-line">
          <span className="error-line__message">
            {(() => {
              const error = selectedThread?.lastError ?? snapshot.globalError
              return error?.publicMessage ?? serverMessage(error?.message, 'The request could not finish. Check the connection and try again.')
            })()}
          </span>
        </div>
      ) : selectedMeta?.recovered_save ? (
        <IncompleteSaveNotice key={selectedMeta.recovered_save} incident={selectedMeta.recovered_save} ready={!awaitingSnapshot} />
      ) : null}

      <div
        className="transcript"
        ref={transcriptRef}
        data-testid="transcript"
        onScroll={onTranscriptScroll}
      >
        <div className="transcript__inner">
          {awaitingSnapshot ? (
            <div className="thread-empty thread-empty--loading" data-testid="thread-loading">
              <p>Loading its latest messages before accepting input.</p>
            </div>
          ) : messages.length === 0 ? (
            <div className="thread-empty" data-testid="thread-empty">
              <p>Send a prompt to start this thread.</p>
            </div>
          ) : (
            <>
              {messages.map((message) => (
                <Fragment key={message.message_id}>
                  <MessageRow
                    message={message}
                    threadId={selectedThreadId ?? ''}
                    queuePosition={
                      message.role === 'user'
                        ? queuedPrompts.findIndex(
                            (queued) => queued.prompt_id === message.message_id,
                          ) + 1
                        : 0
                    }
                    runState={message.run_id === null ? undefined : runStates.get(message.run_id)}
                    activeRunId={activeRun?.run_id}
                    activeState={activeRun?.state}
                    symphonyLaunches={symphonyLaunches}
                    rewindDisabled={activeRun !== null || queuedPrompts.length > 0}
                    onRewound={onRewound}
                  />
                  {memoryAvailable && message.message_id === compactionPostId && <ThreadEndModule inline />}
                </Fragment>
              ))}
            </>
          )}
        </div>
      </div>

      {hasUnread && (
        <Button variant="bare" action="latest" iconOnly className="new-response" type="button" data-testid="new-response" onClick={scrollToLatest}>
          New response
        </Button>
      )}

      <form className="composer" onSubmit={submitPrompt} aria-label="Prompt composer">
        {archiveError && archiveError.thread === selectedThreadId && <p role="alert">{archiveError.message}</p>}
        {/* SD-096 (d): the question takes the composer's full width; the action column is too narrow for it. */}
        {archiveAsking !== null && archiveAsking === selectedThreadId && <Confirm question="Archive this thread?" lost={memoryAvailable ? "The thread closes and leaves the list; its memories go to your review." : "The thread closes and leaves the list."}
          onYes={() => { setArchiveAsking(null); archiveThread() }} onNo={() => setArchiveAsking(null)} />}
        <div className="composer__body">
          {pendingImage !== null && (
            <div className="composer-attachment" role="group" aria-label="Attached image">
              <img
                className={pendingImage.input.media_type === 'image/gif' ? 'image-thumbnail--gif' : undefined}
                src={pendingImage.data_url}
                alt=""
              />
              {pendingImage.input.media_type === 'image/gif' && (
                <span className="image-tile image-tile--gif-reduced" aria-hidden="true">GIF</span>
              )}
              <span className="composer-attachment__meta">
                <strong>{pendingImage.local_filename}</strong>
                <small>
                  {imageFormatLabel(pendingImage.input.media_type)} ·{' '}
                  {formatImageBytes(pendingImage.view.byte_count)}
                </small>
              </span>
              <Button variant="bare" action="remove" iconOnly
                className="composer-attachment__remove"
                type="button"
                aria-label={`Remove ${pendingImage.local_filename}`}
                disabled={promptBusy /* WALL money / C.6: one accepted send at a time. */}
                onClick={removePendingImage}
              >
                Remove
              </Button>
            </div>
          )}
          <label className="visually-hidden" htmlFor="prompt-input">
            Message Osimos
          </label>
          <textarea
            id="prompt-input"
            ref={composerRef}
            data-testid="composer"
            value={draft}
            rows={1}
            placeholder={selectedThread?.workspaceMissing === true
              ? "This thread's folder moved; choose its new folder in Threads"
              : snapshot.connection === 'connected' ? 'Send to Osimos' : 'Waiting for Osimos'}
            disabled={promptBusy /* WALL money / C.6: preserve the accepted turn while sending. */}
            onChange={(event) => {
              const value = event.target.value
              setDraft(value)
              if (selectedThreadId !== null) {
                void events.dispatch({ type: 'draft.update', thread_id: selectedThreadId, draft: value })
              }
            }}
            onKeyDown={onComposerKeyDown}
            onPaste={onComposerPaste}
          />
          <div className="composer__utility">
            <OutLoud field={composerRef}
              onSend={transmitPrompt}
              journal={selectedThread}
              blocked={composerDisabled || promptBusy}
              onDraft={(value) => {
                setDraft(value)
                if (selectedThreadId !== null) {
                  void events.dispatch({ type: 'draft.update', thread_id: selectedThreadId, draft: value })
                }
              }} />
            <input
              id="prompt-image-input"
              ref={imageInputRef}
              className="visually-hidden"
              data-testid="image-input"
              type="file"
              accept={IMAGE_ACCEPT}
              tabIndex={-1}
              aria-hidden="true"
              disabled={imageBusy || promptBusy || pendingImage !== null /* WALL attention / A-052: one complete attachment. */}
              onChange={(event) => {
                const files = Array.from(event.currentTarget.files ?? [])
                event.currentTarget.value = ''
                void attachImageFiles(files)
              }}
            />
            <Button variant="bare" action="attach" iconOnly
              className="composer__attach"
              type="button"
              data-testid="attach-image"
              aria-describedby="composer-image-status"
              disabled={imageBusy || promptBusy || pendingImage !== null /* WALL attention / A-052: one complete attachment. */}
              onClick={() => imageInputRef.current?.click()}
            >
              {imageBusy ? 'Preparing…' : 'Attach image'}
            </Button>
            <p
              id="composer-image-status"
              className="composer__image-status"
              aria-live="polite"
              aria-atomic="true"
            >
              {/* M3W6B-23: the steering note belongs to its run and leaves when that run ends. */}
              {steeredRunId !== null && steeredRunId === activeRun?.run_id
                ? 'Steering accepted for the next model request in this run.'
                : imageStatus}
            </p>
          </div>
          <p className="composer__hint">
            {openGate !== null
              ? 'Review memory before the model starts'
              : activeRun === null
                ? 'Enter to send'
                : 'New prompts queue at the turn boundary'}
            <span>Shift+Enter for newline</span>
          </p>
        </div>
        <div className="composer__actions">
          {activeRun === null && messages.length > 0 && (
            <Button variant="bare" action="archive" iconOnly={!archiveBusy}
              className="archive-button"
              type="button"
              data-testid="archive-thread"
              aria-label="Archive this thread"
              data-tooltip="Archive this thread"
              data-tooltip-detail={memoryAvailable ? "Extract its memories for review, then close the thread. Asks first." : "Close this thread. Asks first."}
              aria-haspopup="dialog"
              aria-expanded={archiveAsking === selectedThreadId}
              disabled={archiveBusy || openGate !== null /* WALL Palace writes / ADR-022: finish the reviewed gate before extraction. */}
              onClick={() => setArchiveAsking(selectedThreadId)}
            >
              {archiveBusy ? 'Archiving…' : undefined}
            </Button>
          )}
          {activeRun !== null && (
            <Button type="button" disabled={!canSend || pendingImage !== null /* F104: interjections carry text into the active request. */}
              title="Steer the next model request without queuing another run"
              onClick={() => void interjectPrompt()}>Interject</Button>
          )}
          {activeRun !== null && (
            <Button variant="bare" action="stop"
              className="stop-button"
              type="button"
              data-testid="stop"
              onClick={() => {
                void events
                  .dispatch({ type: 'run.cancel', run_id: activeRun.run_id })
                  .catch(() => undefined)
              }}
            >
              {activeRun.state === 'cancelling' ? 'Stopping' : 'Stop'}
            </Button>
          )}
          <Button variant="bare" action="send"
            className="send-button"
            type="button"
            data-testid="send"
            disabled={!canSend /* WALL attention / C.6, H7: respect the current gate and snapshot. */}
            onClick={transmitPrompt}
          >
            {activeRun === null ? 'Send' : 'Queue'}
          </Button>
        </div>
      </form>
    </main>
  )
}

interface ThreadEndQueueCard {
  item_uid: string
  verdict: 'new' | 'merge' | 'supersede' | 'contradict' | 'retire' | 'keyword_repair' | 'split'
  birthplace: 'thread' | 'seed' | 'symphony' | 'curator'
  birthplace_thread_id: string | null
  batch_uid: string | null
  source_name: string | null
  birthplace_run_id?: string | null
  birthplace_origin_agent?: string | null
  judged_context?: {
    verdict: 'unanimous_pass'
    summary: string
    judge_ids: string[]
    evidence_refs: string[]
  } | null
  curator_run_uid?: string | null
  curator_finding_uid?: string | null
  proposal_payload?: Record<string, unknown> | null
  candidate: { label: string; body: string; keywords: string[] }
  neighbors: Array<{ memory_id: string; label: string }>
  target_ids: string[]
}

interface AgentFileOffer {
  batch_uid: string
  relative_path: string
  source_name: string
  markdown: string
  byte_count: number
}

function ThreadEndModule({ inline = false, conversation }: { inline?: boolean; conversation?: {id: string; finalPost: string} }) {
  const snapshot = useRackSnapshot()
  const { events } = useRackPlugin()
  const [scope, setScope] = useState<RackScope>(
    RACK_MANIFESTS.thread_end.default_scope,
  )
  const [cards, setCards] = useState<ThreadEndQueueCard[]>([])
  const [queueUnavailable, setQueueUnavailable] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const selectedThreadId = conversation?.id ?? snapshot.selectedThreadId
  const selectedThread = selectedThreadId === null ? null : snapshot.threads[selectedThreadId]
  const finalPost = conversation?.finalPost ?? finalAssistantPost(selectedThread?.messages ?? [])

  useEffect(() => events.subscribe((event) => {
    if (event.direction === 'inbound' && event.envelope.type === 'run.done') {
      setRefresh((value) => value + 1)
    }
  }), [events])

  useEffect(() => {
    if (inline || conversation) return
    void events.dispatch({ type: 'rack.scope.get', module_id: 'thread_end' }).then(setScope)
  }, [events, inline, conversation])

  useEffect(() => {
    const threadId = conversation?.id ?? (scope === 'ATTUNED' ? selectedThreadId ?? undefined : undefined)
    let live = true
    void events.dispatch({ type: 'queue.load', thread_id: threadId, birthplace: 'thread' }).then((value) => {
      if (live) {
        setCards(queueCardsFrom(value))
        setQueueUnavailable(false)
      }
    }).catch(() => { if (live) setQueueUnavailable(true) })
    return () => { live = false }
  }, [events, scope, selectedThreadId, refresh, conversation?.id])

  return (
    <div className="thread-end-module">
      {queueUnavailable ? <p role="alert">Could not read the review queue. <Button type="button" onClick={() => setRefresh(value => value + 1)}>Retry</Button></p> : cards.length === 0 ? (inline ? null : (
        <section className="thread-end-card thread-end-card--empty">
          <p title="Duplicate lessons are folded out; only durable candidates need review.">{conversation ? 'No memories waiting for review.' : 'Archive a thread to review the memories it suggests.'}</p>
        </section>
      )) : (
        <ThreadEndCard
          view={{ final_post: finalPost, cards }}
          showFinalPost={!inline}
          onDecide={(itemUid, decision, mode) => events.dispatch({
            type: 'queue.decide', item_uid: itemUid, decision,
            approval_mode: mode,
            actor_class: mode === 'passive' ? 'passive' : 'human',
          })}
          onChanged={(itemUid) => setCards((current) =>
            current.filter((card) => card.item_uid !== itemUid)
          )}
        />
      )}
    </div>
  )
}

interface ThreadEndView {
  final_post: string
  cards: ThreadEndQueueCard[]
}

function ThreadEndCard({
  view,
  showFinalPost = true,
  onDecide,
  onChanged,
}: {
  view: ThreadEndView
  showFinalPost?: boolean
  onDecide: (
    itemUid: string,
    decision: 'approve' | 'deny',
    mode: 'explicit' | 'passive',
  ) => Promise<JsonValue>
  onChanged: (itemUid: string) => void
}) {
  const [collapsed, setCollapsed] = useState(false)
  const [decisionError, setDecisionError] = useState<string | null>(null)
  const seen = useRef(new Set<string>())
  const scrolled = useRef(false)
  const [busy, setBusy] = useState(new Set<string>())

  function decide(
    itemUid: string,
    decision: 'approve' | 'deny',
    mode: 'explicit' | 'passive',
  ) {
    setBusy((current) => new Set(current).add(itemUid))
    setDecisionError(null)
    void onDecide(itemUid, decision, mode).then(() => onChanged(itemUid)).catch((error: unknown) => {
      setDecisionError(failureMessage(error, 'The review decision was not saved. Reload the queue and try again.'))
    }).finally(() => {
      setBusy((current) => {
        const next = new Set(current)
        next.delete(itemUid)
        return next
      })
    })
  }

  function resolveVisible() {
    if (collapsed) return
    for (const card of view.cards) {
      if (card.verdict !== 'contradict' && seen.current.has(card.item_uid)) {
        decide(card.item_uid, 'approve', 'passive')
      }
    }
  }

  return (
    <section className="thread-end-card" data-testid="thread-end-card" aria-label="Thread memory review"
      onWheelCapture={() => { scrolled.current = true }}
      onKeyDownCapture={(event) => {
        if (['ArrowDown', 'PageDown', 'End'].includes(event.key)) scrolled.current = true
      }}>
      {decisionError && <p role="alert">{decisionError}</p>}
      <header className="thread-end-card__header">
        <div>
          <h2>What should survive?</h2>
        </div>
      </header>
      {showFinalPost && <div className="thread-end-card__final">
        <span>Final post</span>
        <p>{view.final_post || 'No final assistant post was captured.'}</p>
      </div>}
      <Button action={collapsed ? "expand" : "collapse"}
        className="thread-end-card__collapse"
        type="button"
        aria-expanded={!collapsed}
        onClick={() => setCollapsed((value) => !value)}
      >
        {collapsed ? `Show ${view.cards.length} candidates` : 'Collapse candidates'}
      </Button>
      {!collapsed && (
        <div className="thread-end-list">
          {view.cards.map((card) => (
            <VisibleQueueRow
              key={card.item_uid}
              card={card}
              disabled={busy.has(card.item_uid)}
              onSeen={() => seen.current.add(card.item_uid)}
              onPassed={() => {
                if (scrolled.current && seen.current.has(card.item_uid) &&
                    card.verdict !== 'contradict' && !busy.has(card.item_uid)) {
                  decide(card.item_uid, 'approve', 'passive')
                }
              }}
              onApprove={() => decide(card.item_uid, 'approve', 'explicit')}
              onDeny={() => decide(card.item_uid, 'deny', 'explicit')}
            />
          ))}
        </div>
      )}
      <footer>
        <Button action="approve" type="button" data-tooltip-detail="Approve every candidate you have seen; the unseen stay pending." onClick={resolveVisible} disabled={collapsed}>
          Approve seen
        </Button>
        <span>Contradictions always need a tap.</span>
      </footer>
    </section>
  )
}

function VisibleQueueRow({
  card,
  disabled,
  onSeen,
  onPassed,
  onApprove,
  onDeny,
}: {
  card: ThreadEndQueueCard
  disabled: boolean
  onSeen: () => void
  onPassed: () => void
  onApprove: () => void
  onDeny: () => void
}) {
  const rowRef = useRef<HTMLElement>(null)
  useEffect(() => {
    const row = rowRef.current
    if (row === null || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting && entry.intersectionRatio === 1) onSeen()
      let visibleTop = entry.rootBounds?.top ?? 0
      for (let parent = row.parentElement; parent; parent = parent.parentElement) {
        if (['auto', 'scroll', 'hidden', 'clip'].includes(getComputedStyle(parent).overflowY)) {
          visibleTop = Math.max(visibleTop, parent.getBoundingClientRect().top)
        }
      }
      if (!entry.isIntersecting && entry.boundingClientRect.bottom <= visibleTop) {
        onPassed()
      }
    }, { threshold: [0, 1] })
    observer.observe(row)
    return () => observer.disconnect()
  }, [onSeen, onPassed])
  return (
    <article ref={rowRef} className="thread-end-row" data-verdict={card.verdict}>
      <div className="thread-end-row__meta">
        <span>{card.verdict}</span>
        <span>{card.candidate.keywords.join(' · ')}</span>
      </div>
      <h3>{card.candidate.label}</h3>
      <p>{card.candidate.body}</p>
      {card.neighbors.length > 0 && (
        <small>Neighbors: {card.neighbors.map((item) => item.label).join(', ')}</small>
      )}
      <div className="thread-end-row__actions">
        <Button action="deny" variant="danger" type="button" disabled={disabled} data-tooltip-detail="Leave it out of your Palace." onClick={onDeny} />
        <Button action="approve" variant="primary" type="button" disabled={disabled} data-tooltip-detail="Save it to your Palace as a memory." onClick={onApprove} />
      </div>
    </article>
  )
}

function finalAssistantPost(messages: ChatMessage[]): string {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index]
    if (message.role === 'assistant') return message.content
  }
  return ''
}

function queueCardsFrom(value: JsonValue): ThreadEndQueueCard[] {
  if (!isObject(value) || !Array.isArray(value.cards)) return []
  const cards: ThreadEndQueueCard[] = []
  for (const item of value.cards) {
    if (isQueueCard(item)) cards.push(item)
  }
  return cards
}

function agentFileOffersFrom(value: JsonValue): { files: AgentFileOffer[]; truncated: boolean } {
  if (!isObject(value) || !Array.isArray(value.files) || typeof value.truncated !== 'boolean') {
    return { files: [], truncated: false }
  }
  const files: AgentFileOffer[] = []
  for (const item of value.files) {
    if (
      isObject(item) &&
      typeof item.batch_uid === 'string' &&
      typeof item.relative_path === 'string' &&
      typeof item.source_name === 'string' &&
      typeof item.markdown === 'string' &&
      typeof item.byte_count === 'number' && Number.isInteger(item.byte_count)
    ) {
      files.push({
        batch_uid: item.batch_uid,
        relative_path: item.relative_path,
        source_name: item.source_name,
        markdown: item.markdown,
        byte_count: item.byte_count,
      })
    }
  }
  return { files, truncated: value.truncated }
}

function isQueueCard(value: unknown): value is ThreadEndQueueCard {
  return isObject(value) && typeof value.item_uid === 'string' &&
    ['new', 'merge', 'supersede', 'contradict', 'retire', 'keyword_repair', 'split'].includes(String(value.verdict)) &&
    (typeof value.birthplace_thread_id === 'string' || value.birthplace_thread_id === null) &&
    (value.birthplace === 'thread' || value.birthplace === 'seed' || value.birthplace === 'symphony' || value.birthplace === 'curator') &&
    (typeof value.batch_uid === 'string' || value.batch_uid === null) &&
    (typeof value.source_name === 'string' || value.source_name === null) &&
    (value.birthplace_run_id === undefined || typeof value.birthplace_run_id === 'string' || value.birthplace_run_id === null) &&
    (value.birthplace_origin_agent === undefined || typeof value.birthplace_origin_agent === 'string' || value.birthplace_origin_agent === null) &&
    (value.judged_context === undefined || value.judged_context === null || isObject(value.judged_context)) &&
    isObject(value.candidate) &&
    typeof value.candidate.label === 'string' && typeof value.candidate.body === 'string' &&
    Array.isArray(value.candidate.keywords) && value.candidate.keywords.every((item) => typeof item === 'string') &&
    Array.isArray(value.neighbors) && Array.isArray(value.target_ids) &&
    value.target_ids.every((item) => typeof item === 'string') &&
    (value.proposal_payload === undefined || value.proposal_payload === null || isObject(value.proposal_payload))
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function markdownFile(markdown: string): File {
  return new File([markdown], `pasted-${new Date().toISOString().replaceAll(':', '-')}.md`, {
    type: 'text/markdown',
  })
}

function PalaceQueueModule() {
  const { events } = useRackPlugin()
  const seedInputRef = useRef<HTMLInputElement>(null)
  const [cards, setCards] = useState<ThreadEndQueueCard[]>([])
  const [agentFiles, setAgentFiles] = useState<AgentFileOffer[]>([])
  const [agentFilesTruncated, setAgentFilesTruncated] = useState(false)
  const [queuedAgentFiles, setQueuedAgentFiles] = useState(new Set<string>())
  const [statusText, setStatusText] = useState('')
  const [busy, setBusy] = useState(false)
  const [dragging, setDragging] = useState(false)

  const load = useCallback(() => {
    return events.dispatch({ type: 'queue.load' }).then((value) => {
      setCards(queueCardsFrom(value).filter((card) =>
        card.birthplace === 'seed' || card.birthplace === 'symphony' || card.birthplace === 'curator'
      ))
    })
  }, [events])

  const loadAgentFiles = useCallback(() => {
    return events.dispatch({ type: 'seed.jump-start.load' }).then((value) => {
      const discovered = agentFileOffersFrom(value)
      setAgentFiles(discovered.files)
      setAgentFilesTruncated(discovered.truncated)
    })
  }, [events])

  useEffect(() => {
    void Promise.all([load(), loadAgentFiles()]).catch(() => {
      setStatusText('Memory Ingest could not load its pending work or agent-file offers.')
    })
  }, [load, loadAgentFiles])

  const curatorCards = useMemo(
    () => cards.filter((card) => card.birthplace === 'curator'),
    [cards],
  )

  const batches = useMemo(() => {
    const grouped = new Map<string, ThreadEndQueueCard[]>()
    for (const card of cards) {
      if (card.batch_uid === null) continue
      grouped.set(card.batch_uid, [...(grouped.get(card.batch_uid) ?? []), card])
    }
    return [...grouped.entries()]
  }, [cards])

  async function upload(files: readonly File[]) {
    if (files.length === 0 || busy) return
    setBusy(true)
    try {
      let pending = 0
      let duplicates = 0
      for (const file of files) {
        const lower = file.name.toLowerCase()
        if ((!lower.endsWith('.md') && !lower.endsWith('.markdown')) || file.size > 24 * 1024) {
          throw new RequestFailure('Choose a Markdown file no larger than 24 KiB.')
        }
        setStatusText(`Splitting ${file.name} without losing its claims…`)
        const result = await events.dispatch({
          type: 'seed.upload',
          batch_uid: globalThis.crypto.randomUUID(),
          source_name: file.name,
          markdown: await file.text(),
        })
        pending += queueCardsFrom(result).length
        if (isObject(result) && typeof result.duplicate_count === 'number') {
          duplicates += result.duplicate_count
        }
      }
      await load()
      setStatusText(pending > 0
        ? `Split complete. ${pending} ${pending === 1 ? 'memory' : 'memories'} to review.${duplicates > 0 ? ` ${duplicates} already known or previously rejected.` : ''}`
        : duplicates > 0
          ? `No memories to review: ${duplicates} ${duplicates === 1 ? 'fact was' : 'facts were'} already known or previously rejected. Nothing new was saved.`
          : 'No memories to review: the document yielded no durable facts. Nothing new was saved.')
    } catch (error) {
      setStatusText(failureMessage(error, 'The document could not be read. Keep the file and upload it again.'))
    } finally {
      setBusy(false)
    }
  }

  function queueAgentFile(file: AgentFileOffer) {
    if (busy) return
    setBusy(true)
    setStatusText(`Splitting ${file.relative_path} into reviewable memories…`)
    void events.dispatch({
      type: 'seed.upload',
      batch_uid: file.batch_uid,
      source_name: file.source_name,
      markdown: file.markdown,
    })
      .then(() => load())
      .then(() => {
        setQueuedAgentFiles((current) => new Set(current).add(file.batch_uid))
        setStatusText(`${file.relative_path} is ready for review. Nothing entered your Palace.`)
      })
      .catch((error) => {
        setStatusText(failureMessage(error, 'The agent file was not queued. Reload the list and try again.'))
      })
      .finally(() => setBusy(false))
  }

  function dropped(event: DragEvent<HTMLElement>) {
    event.preventDefault()
    setDragging(false)
    if (busy) return
    const files = Array.from(event.dataTransfer.files)
    if (files.length > 0) {
      void upload(files)
      return
    }
    const markdown = event.dataTransfer.getData('text/plain')
    if (markdown.trim()) void upload([markdownFile(markdown)])
  }

  function pasted(event: ClipboardEvent<HTMLElement>) {
    if (busy) return
    const files = Array.from(event.clipboardData.files)
    const markdown = event.clipboardData.getData('text/plain')
    if (files.length === 0 && !markdown.trim()) return
    event.preventDefault()
    void upload(files.length > 0 ? files : [markdownFile(markdown)])
  }

  function decideBatch(batchUid: string, decision: 'approve' | 'deny') {
    if (busy) return
    setBusy(true)
    setStatusText(decision === 'approve' ? 'Approving the batch…' : 'Rejecting the batch…')
    void events.dispatch({ type: 'queue.batch.decide', batch_uid: batchUid, decision })
      .then(async (result) => {
        await load()
        const alreadyDecided = (result as { already_decided?: number }).already_decided ?? 0
        setStatusText((decision === 'approve' ? 'Pending memories approved.' : 'Pending memories rejected.')
          + (alreadyDecided ? ` ${alreadyDecided} already decided; earlier decisions kept.` : ''))
      })
      .catch((error: unknown) => setStatusText(failureMessage(error, 'The document was not decided. Reload the queue and try again.')))
      .finally(() => setBusy(false))
  }

  // M3EX-21: a long document is reviewed memory by memory, not only all-or-nothing.
  function decideCandidate(itemUid: string, decision: 'approve' | 'deny') {
    if (busy) return
    setBusy(true)
    void events.dispatch({ type: 'queue.decide', item_uid: itemUid, decision, approval_mode: 'explicit', actor_class: 'human' })
      .then(load)
      .then(() => setStatusText(decision === 'approve' ? 'Memory admitted.' : 'Memory discarded.'))
      .catch((error: unknown) => setStatusText(failureMessage(error, 'The document was not decided. Reload the queue and try again.')))
      .finally(() => setBusy(false))
  }

  return (
    <div className="palace-queue-module" data-testid="memory-ingest">
      <section className="palace-queue-card" aria-label="Memory Ingest">
        <section className="curator-state" aria-labelledby="curator-proposals-title" data-testid="curator-proposals">
          <header>
            <div>
              <span>Curator proposals</span>
              <h3 id="curator-proposals-title">Corpus repairs need your consent</h3>
            </div>
            <strong>{curatorCards.length} waiting</strong>
          </header>
          {curatorCards.length === 0 ? (
            <small title="Curators never change memories without this queue.">Curator passes add proposed repairs here.</small>
          ) : (
            <div className="curator-proposals">
              {curatorCards.map((card) => (
                <CuratorProposal key={card.item_uid} card={card} onChanged={load} />
              ))}
            </div>
          )}
        </section>
        <section className="agent-file-jump-start" aria-labelledby="agent-file-jump-start-title">
          <header>
            <div>
              <h3 id="agent-file-jump-start-title">Start with your agent files</h3>
            </div>
            {agentFilesTruncated ? <span>Showing the first 64 files</span> : null}
          </header>
          {agentFiles.length === 0 ? (
            <p className="agent-file-jump-start__empty">Add an AGENTS.md or CLAUDE.md file to this project to review its facts.</p>
          ) : (
            <ul className="agent-file-offers">
              {agentFiles.map((file) => {
                const pending = cards.some((card) => card.batch_uid === file.batch_uid)
                const queued = pending || queuedAgentFiles.has(file.batch_uid)
                return (
                  <li key={`${file.relative_path}:${file.batch_uid}`} data-testid="agent-file-offer">
                    <div>
                      <strong>{file.relative_path}</strong>
                      <span>{file.byte_count.toLocaleString()} bytes</span>
                    </div>
                    <Button type="button" data-tooltip-detail="Split this file into memories for your review; nothing enters until you approve." disabled={busy || queued} onClick={() => queueAgentFile(file)}>
                      {queued ? 'Waiting for review' : 'Queue for review'}
                    </Button>
                  </li>
                )
              })}
            </ul>
          )}
        </section>
        <label
          className={`seed-drop${dragging ? ' seed-drop--active' : ''}`}
          tabIndex={0}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' && event.key !== ' ') return
            event.preventDefault()
            seedInputRef.current?.click()
          }}
          onDragEnter={(event) => { event.preventDefault(); setDragging(true) }}
          onDragOver={(event) => event.preventDefault()}
          onDragLeave={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false)
          }}
          onDrop={dropped}
          onPaste={pasted}
        >
          <span>{busy ? 'Working…' : 'Drop, paste, or choose Markdown'}</span>
          <input
            data-tooltip="Add Markdown"
            data-tooltip-detail="Documents become memories only after you approve them."
            ref={seedInputRef}
            data-testid="seed-upload"
            type="file"
            accept=".md,.markdown,text/markdown"
            multiple
            tabIndex={-1}
            aria-hidden="true"
            disabled={busy}
            onChange={(event) => void upload(Array.from(event.currentTarget.files ?? []))}
          />
        </label>
        <p className="seed-status" aria-live="polite">{statusText}</p>
        {batches.length === 0 ? (
          <div className="palace-queue-empty">
            <p>Upload a document to review its suggested memories.</p>
          </div>
        ) : (
          <div className="seed-batch-list">
            {batches.map(([batchUid, batchCards]) => (
              <article className="seed-batch" key={batchUid} data-batch-uid={batchUid}>
                <header>
                  <div>
                    <span>
                      {batchCards[0]?.birthplace === 'symphony' ? 'Judged Symphony winner' : 'Document'}
                      {' · '}{batchCards.length} memories
                    </span>
                    <h3>{batchCards[0]?.source_name ?? batchCards[0]?.judged_context?.summary ?? 'Untitled document'}</h3>
                    {batchCards[0]?.birthplace === 'symphony' ? (
                      <small>
                        Run {batchCards[0].birthplace_run_id} · {batchCards[0].judged_context?.judge_ids.length ?? 0} judges · explicit consent still required
                      </small>
                    ) : null}
                  </div>
                  <div className="seed-batch__actions">
                    <ConfirmButton action="deny" variant="danger" type="button" data-tooltip-detail="Discard every memory from this document. Asks first." disabled={busy}
                      question={`Deny all ${batchCards.length} memories from this document?`} lost="None of them enters your Palace." onConfirm={() => decideBatch(batchUid, 'deny')}>Deny batch</ConfirmButton>
                    <Button action="approve" variant="primary" type="button" data-tooltip-detail="Admit every memory from this document to your Palace." disabled={busy} onClick={() => decideBatch(batchUid, 'approve')}>Approve batch</Button>
                  </div>
                </header>
                <div className="seed-batch__memories">
                  {batchCards.map((card) => (
                    <div key={card.item_uid} className="seed-memory" data-verdict={card.verdict}>
                      <div className="seed-memory__actions">
                        <Button action="deny" iconOnly type="button" data-testid="seed-memory-reject" data-tooltip-detail="Discard just this memory." aria-label={`Deny ${card.candidate.label}`} disabled={busy} onClick={() => decideCandidate(card.item_uid, 'deny')} />
                        <Button action="approve" iconOnly type="button" data-testid="seed-memory-approve" data-tooltip-detail="Admit just this memory." aria-label={`Approve ${card.candidate.label}`} disabled={busy} onClick={() => decideCandidate(card.item_uid, 'approve')} />
                      </div>
                      <span>{card.verdict} · {card.candidate.keywords.join(' · ')}</span>
                      <strong>{card.candidate.label}</strong>
                      <p>{card.candidate.body}</p>
                    </div>
                  ))}
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

function MemoryModule() {
  const snapshot = useRackSnapshot()
  const selection = useRackSelection()
  const { events, selection: selectionBus } = useRackPlugin()
  const selectedThread = snapshot.selectedThreadId === null
    ? null
    : snapshot.threads[snapshot.selectedThreadId]
  const panel = selectedThread?.memoryPanel ?? EMPTY_MEMORY_PANEL
  const mobileOpen = selection?.kind === 'module' && selection.id === 'memory'
  if (snapshot.attunement?.source_instance_id === 'memory_conversations') {
    const id = snapshot.attunement.id
    return <ConversationMemory key={id} thread={id} review={post => <ThreadEndModule conversation={{id, finalPost:post}} />} />
  }

  return (
    <MemoryPanel
      panel={panel}
      connected={snapshot.connection === 'connected' && !(selectedThread?.awaitingSnapshot ?? true)}
      removeEnabled={selectedThread?.activeRun === null}
      mobileOpen={mobileOpen}
      inert={false}
      onClose={() => selectionBus.select(null)}
      onRefresh={() => events.dispatch({ type: 'memory.refresh' })}
      onAdd={(memoryId) => events.dispatch({ type: 'memory.add', memory_id: memoryId })}
      onRemove={(memoryId) => events.dispatch({ type: 'memory.remove', memory_id: memoryId })}
      onDelete={(memoryId, expectedRevision, reason) => events.dispatch({
        type: 'memory.delete', memory_id: memoryId, expected_revision: expectedRevision, reason,
      })}
      onEdit={(memoryId, expectedRevision, body) =>
        events.dispatch({
          type: 'memory.edit',
          memory_id: memoryId,
          expected_revision: expectedRevision,
          body,
        })
      }
      onPin={(memoryId, expectedRevision, pin) =>
        events.dispatch({
          type: 'memory.pin',
          memory_id: memoryId,
          expected_revision: expectedRevision,
          pin,
        })
      }
    />
  )
}

function GateModule() {
  const snapshot = useRackSnapshot()
  const { events } = useRackPlugin()
  const selectedThread = snapshot.selectedThreadId === null
    ? null
    : snapshot.threads[snapshot.selectedThreadId]
  const openGate = memoryAvailable ? selectedThread?.openGate ?? null : null
  const activeRun = selectedThread?.activeRun ?? null
  if (openGate === null) {
    return null
  }
  return (
    <MemoryGate
      key={`${openGate.run_id}:${openGate.injection_id}:${openGate.stage}:${
        openGate.wrong_removed[0]?.memory_id ?? 'review'
      }:${openGate.wrong_removed[0]?.revision ?? 0}`}
      gate={openGate}
      connected={snapshot.connection === 'connected'}
      cancelling={activeRun?.state === 'cancelling'}
      serverError={selectedThread?.lastError?.detail ?? null}
      onCommit={(decision) => {
        void events.dispatch({ type: 'gate.commit', thread_id: snapshot.selectedThreadId!, decision }).catch(() => undefined)
      }}
      onStop={() => {
        void events
          .dispatch({ type: 'run.cancel', thread_id: snapshot.selectedThreadId!, run_id: openGate.run_id })
          .catch(() => undefined)
      }}
    />
  )
}

interface MessageRowProps {
  message: ChatMessage
  threadId: string
  queuePosition: number
  runState: UserMessageState | undefined
  activeRunId: string | undefined
  activeState: string | undefined
  symphonyLaunches: ReadonlyMap<string, DeckStack>
  rewindDisabled: boolean
  onRewound: (notice: string, returnedPrompt: string | null) => void
}

export function MessageRow({
  message,
  threadId,
  queuePosition,
  runState,
  activeRunId,
  activeState,
  symphonyLaunches,
  rewindDisabled,
  onRewound,
}: MessageRowProps) {
  if (message.role === 'user') {
    const status = message.state === 'submitting'
      ? 'Sending'
      : message.state === 'queued'
        ? `Queued ${Math.max(queuePosition, 1)}`
        : null
    return (
      <article className={`message message--user message--${message.state}`} data-role="user">
        <header className="message__label">
          <span>You</span>
          {status !== null && <span>{status}</span>}
          {'checkpoint' in message && message.checkpoint !== undefined && <RewindControl
            threadId={threadId} promptId={message.message_id} prompt={message.content} disabled={rewindDisabled}
            onRewound={onRewound}
          />}
        </header>
        <div className="message__user-body">
          <p className="message__content">{message.content}</p>
          {message.image !== undefined && (
            <UserImage
              key={message.state}
              threadId={threadId}
              messageId={message.message_id}
              image={message.image}
              previewDataUrl={
                'image_preview_data_url' in message
                  ? message.image_preview_data_url
                  : undefined
              }
              available={message.state !== 'submitting'}
            />
          )}
        </div>
      </article>
    )
  }

  const status = messageStatus(message, runState, activeRunId, activeState)
  const spendBoundary = activeRunId === message.run_id && activeState === 'waiting_gate'
    ? message.events.filter((event) => event.event_kind === 'boundary_card' && event.wall === 'spend').at(-1)
    : undefined
  const tone = runState === 'error'
    ? 'danger'
    : runState === 'budget_exceeded'
      ? 'budget'
      : 'normal'
  const symphonyEvents = message.events.filter((event) =>
    event.event_kind === 'symphony_result' ||
    (
      event.event_kind === 'symphony_deliberation' &&
      typeof event.draft_id === 'string' &&
      symphonyLaunches.get(event.draft_id)?.state !== 'completed'
    )
  )
  const symphonyStack = latestDeckStacks([message]).at(0)
  const checkpointNotice = message.events.find((event) => event.event_kind === 'checkpoint_skipped')
  const diagnosticEvents = message.events.filter((event) =>
    typeof event.event_kind !== 'string' || (
      !event.event_kind.startsWith('symphony_') &&
      event.event_kind !== 'run_error' && event.event_kind !== 'provider_refusal' &&
      event.event_kind !== 'checkpoint_skipped'
    )
  )
  const toolCalls = toolCallLines(diagnosticEvents)
  const latestBrowserScreenshot = diagnosticEvents
    .map(browserScreenshotDataUrl)
    .filter((value): value is string => value !== null)
    .at(-1) ?? null
  return (
    <article className={`message message--assistant message--${tone}`} data-role="assistant">
      <header className="message__label">
        <span>Osimos</span>
        {status !== null && runState !== 'error' && <span className="message__status">{status}</span>}
      </header>
      <div className="message__content">
      {status !== null && runState === 'error' && <p role="alert">{status}</p>}
      {checkpointNotice && <p className="message__content--quiet">{String(checkpointNotice.message)}</p>}
      {message.events.filter((event) => event.event_kind === 'human_interjection').map((event, index) => (
        <p key={`steering-${index}`}><strong>You interjected:</strong> {String(event.instruction)}</p>
      ))}
      {memoryAvailable && message.events.some((event) => event.event_kind === 'compaction_completed') && (
        <CompactionRecord threadId={threadId} runId={message.run_id} />
      )}
      {message.events.filter((event) => event.event_kind === 'worker_return').map((event, index) => (
        <p key={`worker-return-${index}`} className="message__content message__content--quiet" data-testid="worker-return">
          Worker returned {String(event.returned_bytes)} bytes{event.capped ? ' · cut' : ''}{Number(event.send_backs) > 0 ? ` · sent back ×${String(event.send_backs)}` : ''} · full result kept in the journal
        </p>
      ))}
      {message.events.filter((event) => event.event_kind === 'context_cut' && event.kind === 'query').map((event, index) => (
        <p key={`context-cut-${index}`} className="message__content message__content--quiet" data-testid="context-cut">
          {String(event.source)} result not delivered for its size · {Number(event.size_tokens).toLocaleString()} tokens, share {Number((event.share as { tokens?: unknown } | undefined)?.tokens).toLocaleString()} · full result kept in the journal
        </p>
      ))}
      {spendBoundary?.decision === 'owner_action' && (
        <section aria-label="Spend boundary · paused">
          <p>{String(spendBoundary.reason)}</p>
          <p>{String(spendBoundary.action)}</p>
        </section>
      )}
      {message.content ? (
        <>
          <AssistantMarkdown content={message.content} />
          <ReplyReader id={`chat:${message.run_id}`} text={message.content}
            finished={!message.partial || message.run_id !== activeRunId} />
        </>
      ) : activeRunId === message.run_id && (
        <p className="message__content message__content--quiet">Working…</p>
      )}
      {message.events.filter((event) => event.event_kind === 'fact_check').map((event, index) => (
        <p key={`fact-check-${index}`} className="message__content message__content--quiet" data-testid="fact-check">
          {String(event.account)}
        </p>
      ))}
      </div>
      {message.thinking && (
        <details className="run-detail">
          <summary>Process signal</summary>
          <p>{message.thinking}</p>
        </details>
      )}
      {symphonyEvents.map((event, index) => event.event_kind === 'symphony_deliberation'
        ? <SymphonyDeliberationCard key={`deliberation-${index}`} event={event} launched={symphonyLaunches.get(String(event.draft_id))} />
        : <SymphonyResultCard key={`result-${index}`} event={event} />
      )}
      {symphonyStack !== undefined && symphonyStack.state !== 'completed' && (
        <SymphonyStatusCard stack={symphonyStack} />
      )}
      {latestBrowserScreenshot !== null && (
        <figure className="browser-screenshot">
          <img src={latestBrowserScreenshot} alt="Latest headless browser screenshot" />
          <figcaption>Latest browser screenshot</figcaption>
        </figure>
      )}
      {diagnosticEvents.length > 0 && (
        <details className="run-detail">
          <summary>Tools · {toolCalls.length} call{toolCalls.length === 1 ? '' : 's'}</summary>
          {toolCalls.length === 0 ? <p className="tool-calls__none">Ask Osimos to use a tool to record its calls here.</p> : (
            <ol className="tool-calls">
              {toolCalls.map((call) => (
                <li key={call.id}><strong>{call.tool}</strong> <span>{call.detail}</span> <small>{call.outcome}</small></li>
              ))}
            </ol>
          )}
          <details className="run-detail">
            <summary>Raw events · {diagnosticEvents.length}</summary>
            <pre>{JSON.stringify(diagnosticEvents, elideBinaryPayload, 2)}</pre>
          </details>
        </details>
      )}
    </article>
  )
}

function UserImage({
  threadId,
  messageId,
  image,
  previewDataUrl,
  available,
}: {
  threadId: string
  messageId: string
  image: ImageAttachmentView
  previewDataUrl?: string
  available: boolean
}) {
  const [failed, setFailed] = useState(false)
  const source = available
    ? journalImageSource(threadId, messageId)
    : previewDataUrl
  const useStaticTile = source === undefined || failed
  return (
    <figure className="message-image" data-sha256={image.sha256}>
      {useStaticTile ? (
        <span className="image-tile image-tile--message" aria-hidden="true">
          {imageFormatLabel(image.media_type)}
        </span>
      ) : (
        <img
          className={image.media_type === 'image/gif' ? 'image-thumbnail--gif' : undefined}
          src={source}
          alt=""
          loading="lazy"
          onError={() => setFailed(true)}
        />
      )}
      {!useStaticTile && image.media_type === 'image/gif' && (
        <span className="image-tile image-tile--message image-tile--gif-reduced" aria-hidden="true">
          GIF
        </span>
      )}
      <figcaption>
        Attached {imageFormatLabel(image.media_type)} image ·{' '}
        {formatImageBytes(image.byte_count)}
      </figcaption>
    </figure>
  )
}

function imageFormatLabel(mediaType: ImageMediaType): string {
  if (mediaType === 'image/jpeg') return 'JPEG'
  return mediaType.slice('image/'.length).toUpperCase()
}

function journalImageSource(threadId: string, messageId: string): string {
  return `/v1/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/image`
}

export default App
