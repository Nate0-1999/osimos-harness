import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'

import {
  RACK_MANIFESTS,
  RackApiProvider,
  createHostPluginApi,
  rackSelectionsEqual,
  type RackAction,
  type RackActionResult,
  type RackModuleId,
  type RackModuleManifest,
  type RackPluginApi,
  type RackQueryRequest,
  type RackQueryResult,
  type RackSelection,
  type RackSnapshot,
} from './rack'
import type { ThemeId } from './themes'
import {
  applyColorwayTokens,
  loadColorways,
  type PressedColorway,
} from './platePress.ts'
import {
  rackSnapshotForIframe,
  rackValueForIframe,
} from './rackSnapshotProjection'
import type { RackEnvelopeEvent, RackResizeEvent } from './rackEvents'
import type { SpatialSelectionContext } from './spatialSelection'
import type { AttunementTarget } from './attunement'
import type { ConversationMode } from './stageLayout'
import { installedRackPlugins, rackPluginDocument } from './rackPlugins'
import { failureMessage, RequestFailure } from './requestFailure'

const BRIDGE_VERSION = 1
const SNAPSHOT_INTERVAL_MS = 100
const READY_MESSAGE = 'osimos.rack.ready'
const CONNECT_MESSAGE = 'osimos.rack.connect'
const PREVIOUS_CONNECT = 'nocturne.rack.connect'

type HostMessage =
  | { type: 'snapshot'; snapshot: RackSnapshot }
  | { type: 'envelope'; event: RackEnvelopeEvent }
  | { type: 'resize'; event: RackResizeEvent }
  | { type: 'selection'; selection: RackSelection }
  | { type: 'response'; request_id: string; result: unknown }
  | { type: 'error'; request_id: string; error: string; public_message: string | null }

type RemoteMessage =
  | { type: 'dispatch'; request_id: string; action: RackAction }
  | { type: 'query'; request_id: string; request: RackQueryRequest }
  | { type: 'selection'; selection: RackSelection }

type RemoteRequestPayload =
  | { type: 'dispatch'; action: RackAction }
  | { type: 'query'; request: RackQueryRequest }

interface ConnectMessage {
  type: typeof CONNECT_MESSAGE | typeof PREVIOUS_CONNECT
  version: typeof BRIDGE_VERSION
  manifest: RackModuleManifest
  snapshot: RackSnapshot
  selection: RackSelection
  regression_fixture: 'M2C REGRESSION' | null
  theme: ThemeId
  colorway: PressedColorway | null
}

export function RackPluginIframe({
  manifest,
  instanceId = manifest.id,
  spatialContext = null,
  attunement = null,
  conversationMode,
  voiceTarget,
  settingsOnly = false,
  onVoiceActive,
  sheetMode = false,
  theme,
  isRegressionFixture = false,
}: {
  manifest: RackModuleManifest
  instanceId?: string
  spatialContext?: SpatialSelectionContext | null
  attunement?: AttunementTarget | null
  conversationMode?: ConversationMode
  voiceTarget?: string | null
  settingsOnly?: boolean
  onVoiceActive?: (active: boolean) => void
  sheetMode?: boolean
  theme: ThemeId
  isRegressionFixture?: boolean
}) {
  const frameRef = useRef<HTMLIFrameElement>(null)
  const channelRef = useRef<MessageChannel | null>(null)
  const connectName = useRef<ConnectMessage['type']>(CONNECT_MESSAGE)
  const spatialLayerId = spatialContext?.layer_id ?? null
  const spatialFrameId = spatialContext?.frame_id ?? null
  const spatialScope = spatialContext?.scope ?? null
  const api = useMemo(
    () => createHostPluginApi(
      manifest,
      spatialLayerId === null || spatialFrameId === null || spatialScope === null
        ? null
        : { layer_id: spatialLayerId, frame_id: spatialFrameId, scope: spatialScope },
      instanceId,
      attunement,
    ),
    [attunement, instanceId, manifest, spatialFrameId, spatialLayerId, spatialScope],
  )
  const customPlugin = installedRackPlugins.find((plugin) => plugin.id === manifest.id)
  const frameOrigin = customPlugin ? 'null' : rackFrameOrigin()
  const colorway = useMemo(() => {
    if (!theme.startsWith('pressed-')) return null
    try {
      return loadColorways(globalThis.localStorage).find((candidate) => candidate.id === theme) ?? null
    } catch {
      return null
    }
  }, [theme])

  useEffect(() => () => {
    channelRef.current?.port1.close()
    channelRef.current = null
  }, [])

  useEffect(() => {
    let port: MessagePort | null = null
    let unsubscribe: (() => void)[] = []

    const closeBridge = () => {
      for (const stop of unsubscribe) {
        stop()
      }
      unsubscribe = []
    }

    const connect = () => {
      const target = frameRef.current?.contentWindow
      if (target === null || target === undefined) {
        return
      }
      closeBridge()
      // INCIDENT M3CP: replacing a live channel stranded the prompt acknowledgement.
      const connecting = channelRef.current === null
      const channel = channelRef.current ?? new MessageChannel()
      channelRef.current = channel
      port = channel.port1
      port.onmessage = (event: MessageEvent<RemoteMessage>) => {
        const message = event.data
        if (message.type === 'dispatch') {
          void api.events
            .dispatch(message.action)
            .then((result) => send({
              type: 'response',
              request_id: message.request_id,
              result,
            }))
            .catch((error: unknown) => sendError(message.request_id, error))
          return
        }
        if (message.type === 'query') {
          void api.query
            .query(message.request)
            .then((result) => send({
              type: 'response',
              request_id: message.request_id,
              result,
            }))
            .catch((error: unknown) => sendError(message.request_id, error))
          return
        }
        if (message.type === 'selection') {
          api.selection.select(message.selection)
        }
      }
      port.start()

      // M3HW: every store change (each streamed token, each keystroke) posted the whole rack to
      // every frame; a frame now gets the latest snapshot at once when idle, else within 100 ms.
      let lastSnapshotAt = -Infinity
      let snapshotTimer: ReturnType<typeof setTimeout> | undefined
      const watchesSpend = manifest.id === 'vitals' || manifest.id === 'spend_strip'
      const withReceiptRevision = (state: RackSnapshot) => watchesSpend ? { ...state, receiptRevision } : state
      const pushSnapshot = () => {
        snapshotTimer = undefined
        lastSnapshotAt = performance.now()
        send({
          type: 'snapshot',
          snapshot: withReceiptRevision(rackSnapshotForIframe(api.events.getSnapshot())),
        })
      }
      unsubscribe = [
        api.events.subscribeState(() => {
          if (snapshotTimer !== undefined) return
          const wait = SNAPSHOT_INTERVAL_MS - (performance.now() - lastSnapshotAt)
          if (wait <= 0) pushSnapshot()
          else snapshotTimer = setTimeout(pushSnapshot, wait)
        }),
        () => clearTimeout(snapshotTimer),
        api.events.subscribe((event) => send({ type: 'envelope', event })),
        api.events.subscribeResize((event) => send({ type: 'resize', event })),
        api.selection.subscribe(() => {
          send({ type: 'selection', selection: api.selection.getSnapshot() })
        }),
      ]

      const message: ConnectMessage = {
        type: connectName.current,
        version: BRIDGE_VERSION,
        manifest,
        snapshot: withReceiptRevision(rackSnapshotForIframe(api.events.getSnapshot())),
        selection: api.selection.getSnapshot(),
        regression_fixture: isRegressionFixture ? 'M2C REGRESSION' : null,
        theme,
        colorway,
      }
      if (connecting) {
        target.postMessage(message, frameOrigin === 'null' ? '*' : frameOrigin, [channel.port2])
      } else {
        send({ type: 'snapshot', snapshot: message.snapshot })
        send({ type: 'selection', selection: message.selection })
      }
      if (watchesSpend && !isRegressionFixture) unsubscribe.push(subscribeReceipts(pushSnapshot))
    }

    const send = (message: HostMessage) => {
      // A snapshot is projected once by rackSnapshotForIframe; walking it again cost the rack.
      port?.postMessage(message.type === 'snapshot' ? message : rackValueForIframe(message))
    }

    const sendError = (requestId: string, error: unknown) => {
      send({
        type: 'error',
        request_id: requestId,
        error: failureMessage(error, 'The request could not finish. Try again.'),
        public_message: error instanceof RequestFailure ? error.publicMessage : null,
      })
    }

    const onWindowMessage = (event: MessageEvent) => {
      const target = frameRef.current?.contentWindow
      // WALL credentials / ADR018: transfer capability only to this isolated frame.
      if (
        event.source !== target ||
        event.origin !== frameOrigin
      ) {
        return
      }
      if (
        (event.data?.type === READY_MESSAGE || event.data?.type === 'nocturne.rack.ready') &&
        event.data.module_id === manifest.id
      ) {
        connectName.current = event.data.type === READY_MESSAGE ? CONNECT_MESSAGE : PREVIOUS_CONNECT
        channelRef.current?.port1.close()
        channelRef.current = null
        connect()
      }
      if (onVoiceActive && manifest.id === 'conversation' && event.data?.type === 'osimos.voice.active') {
        const height = event.data.height
        if (frameRef.current && Number.isFinite(height) && height > 0) {
          frameRef.current.style.height = Math.min(height + 2, 320) + 'px'
        }
        onVoiceActive?.(event.data.active === true)
      }
    }

    globalThis.addEventListener('message', onWindowMessage)
    connect()
    return () => {
      globalThis.removeEventListener('message', onWindowMessage)
      closeBridge()
    }
  }, [api, colorway, frameOrigin, isRegressionFixture, manifest, theme, onVoiceActive])

  return (
    <iframe
      ref={frameRef}
      className="rack-plugin-frame"
      data-testid={settingsOnly ? 'rack-plugin-frame-conversation-settings' : `rack-plugin-frame-${manifest.id}`}
      title={settingsOnly ? "Focused settings" : manifest.name}
      allow={!customPlugin && manifest.id === 'conversation' ? 'microphone; autoplay' : undefined}
      sandbox={customPlugin ? 'allow-scripts' : 'allow-scripts allow-same-origin'}
      src={customPlugin ? undefined : rackFrameUrl(manifest.id, theme, conversationMode, sheetMode, voiceTarget, settingsOnly)}
      srcDoc={customPlugin ? rackPluginDocument(customPlugin) : undefined}
    />
  )
}

function rackFrameUrl(
  moduleId: RackModuleId,
  theme: ThemeId,
  conversationMode?: ConversationMode,
  sheetMode = false,
  voiceTarget?: string | null,
  settingsOnly = false,
): string {
  const url = new URL(globalThis.location.href)
  const fixture = url.searchParams.get('fixture')
  url.hostname = 'rack.localhost'
  url.pathname = '/'
  url.search = ''
  url.searchParams.set('rack_module', moduleId)
  url.searchParams.set('module_version', RACK_MANIFESTS[moduleId].version)
  url.searchParams.set('rack_host', globalThis.location.origin)
  url.searchParams.set('theme', theme)
  // F164: the Farm module also shows Roots, which must take the sheet's ground there too.
  if ((moduleId === 'roots' || moduleId === 'farm') && sheetMode) url.searchParams.set('sheet', 'true')
  if (moduleId === 'conversation') {
    url.searchParams.set('conversation_mode', conversationMode ?? 't3')
    if (settingsOnly) url.searchParams.set('settings_only', 'true')
    if (conversationMode === 't3' && voiceTarget) url.searchParams.set('voice_thread', voiceTarget)
  }
  if (fixture === 'M2C REGRESSION' || fixture === 'M2G REGRESSION') {
    url.searchParams.set('fixture', fixture)
  }
  url.hash = ''
  return url.toString()
}

// Both Spend frames share one local stream. The last frame to leave closes it.
const receiptListeners = new Set<() => void>()
let receiptStream: EventSource | null = null
let receiptRevision = 0

function subscribeReceipts(listener: () => void) {
  receiptListeners.add(listener)
  if (receiptStream === null) {
    receiptStream = new EventSource('/v1/spend/changes')
    receiptStream.onmessage = (event) => {
      receiptRevision = Number(event.data)
      for (const notify of receiptListeners) notify()
    }
  }
  return () => {
    receiptListeners.delete(listener)
    if (!receiptListeners.size) {
      receiptStream?.close()
      receiptStream = null
    }
  }
}

function rackFrameOrigin(): string {
  const url = new URL(globalThis.location.href)
  url.hostname = 'rack.localhost'
  return url.origin
}

export function RackRemoteProvider({
  moduleId,
  children,
  regressionFixtureMarker,
}: {
  moduleId: RackModuleId
  children: ReactNode
  regressionFixtureMarker?: ReactNode
}) {
  const [api, setApi] = useState<RackPluginApi | null>(null)
  const [isRegressionFixture, setIsRegressionFixture] = useState(false)
  const hostOrigin = remoteHostOrigin()

  useEffect(() => {
    let activePort: MessagePort | null = null

    const onConnect = (event: MessageEvent<ConnectMessage>) => {
      const message = event.data
      const transferredPort = event.ports[0]
      // WALL credentials / ADR018: accept capability only from this frame's local host.
      if (
        event.source !== globalThis.parent ||
        event.origin !== hostOrigin ||
        message.type !== CONNECT_MESSAGE ||
        message.manifest?.id !== moduleId ||
        transferredPort === undefined
      ) {
        return
      }
      activePort?.close()
      activePort = transferredPort
      document.documentElement.dataset.theme = message.theme
      applyColorwayTokens(document.documentElement, message.colorway)
      setApi(createRemoteApi(message, transferredPort))
      setIsRegressionFixture(message.regression_fixture === 'M2C REGRESSION')
    }

    globalThis.addEventListener('message', onConnect)
    globalThis.parent.postMessage(
      { type: READY_MESSAGE, version: BRIDGE_VERSION, module_id: moduleId },
      hostOrigin,
    )
    return () => {
      globalThis.removeEventListener('message', onConnect)
      activePort?.close()
    }
  }, [hostOrigin, moduleId])

  if (api === null) {
    return (
      <div className="rack-remote-loading" role="status">
        Linking {moduleId} module…
      </div>
    )
  }
  return (
    <RackApiProvider api={api}>
      {children}
      {isRegressionFixture ? regressionFixtureMarker : null}
    </RackApiProvider>
  )
}

function remoteHostOrigin(): string {
  const origin = new URL(globalThis.location.href).searchParams.get('rack_host')
  // WALL credentials / ADR018: never connect a local module to an external host.
  if (
    origin === null ||
    !/^http:\/\/(?:localhost|127\.0\.0\.1):\d+$/.test(origin)
  ) {
    throw new Error('rack frame did not receive a valid local host origin')
  }
  return origin
}

function createRemoteApi(
  connection: ConnectMessage,
  port: MessagePort,
): RackPluginApi {
  let snapshot = connection.snapshot
  let selection = connection.selection
  let nextRequest = 0
  // A page that has just reloaded listens on the channel of the page before it. Its request ids carry
  // a mark of their own, so a late answer to that earlier page finds nobody waiting for it here.
  const page = Array.from(crypto.getRandomValues(new Uint32Array(2)), (part) => part.toString(36)).join('')
  const stateListeners = new Set<() => void>()
  const envelopeListeners = new Set<(event: RackEnvelopeEvent) => void>()
  const resizeListeners = new Set<(event: RackResizeEvent) => void>()
  const selectionListeners = new Set<() => void>()
  const pending = new Map<
    string,
    { resolve: (value: unknown) => void; reject: (error: Error) => void }
  >()

  const request = <Result,>(
    message: RemoteRequestPayload,
  ): Promise<Result> => {
    const requestId = `${connection.manifest.id}:${page}:${++nextRequest}`
    return new Promise<Result>((resolve, reject) => {
      pending.set(requestId, {
        resolve: (value) => resolve(value as Result),
        reject,
      })
      port.postMessage({ ...message, request_id: requestId })
    })
  }

  port.onmessage = (event: MessageEvent<HostMessage>) => {
    const message = event.data
    if (message.type === 'snapshot') {
      snapshot = message.snapshot
      notify(stateListeners)
    } else if (message.type === 'envelope') {
      for (const listener of envelopeListeners) {
        listener(message.event)
      }
    } else if (message.type === 'resize') {
      for (const listener of resizeListeners) {
        listener(message.event)
      }
    } else if (message.type === 'selection') {
      selection = message.selection
      notify(selectionListeners)
    } else if (message.type === 'response' || message.type === 'error') {
      const waiting = pending.get(message.request_id)
      // INCIDENT M3CP: late replies cannot settle an unrelated current request.
      if (waiting === undefined) {
        return
      }
      pending.delete(message.request_id)
      if (message.type === 'error') {
        waiting.reject(new RequestFailure(message.public_message))
      } else {
        waiting.resolve(message.result)
      }
    }
  }
  port.start()

  return {
    manifest: connection.manifest,
    events: {
      getSnapshot: () => snapshot,
      subscribeState(listener) {
        stateListeners.add(listener)
        return () => stateListeners.delete(listener)
      },
      subscribe(listener) {
        envelopeListeners.add(listener)
        return () => envelopeListeners.delete(listener)
      },
      subscribeResize(listener) {
        resizeListeners.add(listener)
        return () => resizeListeners.delete(listener)
      },
      dispatch<Action extends RackAction>(action: Action) {
        return request<RackActionResult<Action>>({ type: 'dispatch', action })
      },
    },
    query: {
      query(queryRequest) {
        return request<RackQueryResult>({ type: 'query', request: queryRequest })
      },
    },
    selection: {
      getSnapshot: () => selection,
      subscribe(listener) {
        selectionListeners.add(listener)
        return () => selectionListeners.delete(listener)
      },
      select(nextSelection) {
        if (rackSelectionsEqual(nextSelection, selection)) {
          return
        }
        selection = nextSelection
        notify(selectionListeners)
        port.postMessage({ type: 'selection', selection: nextSelection } satisfies RemoteMessage)
      },
    },
  }
}

function notify(listeners: Set<() => void>): void {
  for (const listener of listeners) {
    listener()
  }
}
