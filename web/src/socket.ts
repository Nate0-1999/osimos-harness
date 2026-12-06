import { memoryAvailable } from './memoryAvailable.ts'
import { failureMessage } from './requestFailure'
import {
  createBrowserEnvelope,
  decodeServerEnvelope,
  DIRECT_MACHINE_ID,
  parseEnvelope,
  type BrowserMessageType,
  type BrowserPayloadMap,
  type Envelope,
  type GateCommitPayload,
  type MemoryPanelOperation,
  type MemoryPanelRequestPayload,
  type PromptImage,
  type ProposedResponseReference,
  type SymphonyIntervention,
  type SymphonyLaunch,
  type Ulid,
} from './protocol'
import { publishRackEnvelope } from './rackEvents'
import { canonicalProjectPath, newestProjectThread } from './projectPath'
import { snapshotBarrierRoute } from './snapshotBarrier'
import {
  useHarnessStore,
  type HarnessStoreState,
  type OutboundImage,
} from './store'
import type { ThreadWorkspaceBinding } from './store'

const INITIAL_RECONNECT_DELAY_MS = 250
const MAX_RECONNECT_DELAY_MS = 4_000

export const SNAPSHOT_RESYNC_CLOSE_CODE = 1013
export const SNAPSHOT_RESYNC_REASON = 'snapshot resync required'

export function webSocketUrl(
  location: Pick<Location, 'host' | 'protocol'> = globalThis.location,
): string {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${scheme}//${location.host}/ws`
}

function selectedRuntime(state: HarnessStoreState) {
  return state.selectedThreadId === null
    ? null
    : (state.threads[state.selectedThreadId] ?? null)
}

/** Own the one direct browser-to-daemon WebSocket and its snapshot barrier. */
export class HarnessSocketClient {
  private socket: WebSocket | null = null
  private reconnectTimer: ReturnType<typeof globalThis.setTimeout> | null = null
  private reconnectAttempt = 0
  private intentionallyClosed = true
  private generation = 0
  private snapshotBarrier: { threadId: string; requestId: Ulid } | null = null
  // INCIDENT F193: each prompt still waiting for the daemon, with the socket that carried it.
  private unacknowledged = new Map<Ulid, { generation: number; envelope: Envelope }>()

  connect(): void {
    this.intentionallyClosed = false
    // INCIDENT M3CP: retain the live channel and its pending prompt acknowledgements.
    if (
      this.socket !== null &&
      (this.socket.readyState === WebSocket.CONNECTING ||
        this.socket.readyState === WebSocket.OPEN)
    ) {
      return
    }
    if (this.reconnectTimer !== null) {
      globalThis.clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    this.openSocket(this.reconnectAttempt > 0)
  }

  disconnect(): void {
    this.intentionallyClosed = true
    this.generation += 1
    this.snapshotBarrier = null
    if (this.reconnectTimer !== null) {
      globalThis.clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    const socket = this.socket
    this.socket = null
    if (
      socket !== null &&
      (socket.readyState === WebSocket.CONNECTING ||
        socket.readyState === WebSocket.OPEN)
    ) {
      socket.close(1000, 'client closed')
    }
    useHarnessStore.getState().setConnection('disconnected')
  }

  createThread(binding?: string | null | ThreadWorkspaceBinding): string {
    const threadId = useHarnessStore.getState().createThread(binding)
    this.requestSnapshot(threadId)
    return threadId
  }

  selectThread(threadId: string): void {
    const state = useHarnessStore.getState()
    if (state.catalog.some((entry) => entry.thread_id === threadId && entry.damage)) return
    state.selectThread(threadId)
    this.requestSnapshot(threadId)
  }

  selectProject(projectPath: string): string {
    const projectKey = canonicalProjectPath(projectPath)
    const existing = newestProjectThread(useHarnessStore.getState().catalog, projectKey)
    if (existing === null) {
      return this.createThread(projectKey)
    }
    this.selectThread(existing.thread_id)
    return existing.thread_id
  }

  requestSnapshot(
    threadId?: string,
    overrides?: { projectLabel?: string; workspaceRoot?: string },
  ): Ulid | null {
    const state = useHarnessStore.getState()
    const selectedThreadId = threadId ?? state.selectedThreadId
    if (selectedThreadId === null) {
      return null
    }
    const entry = state.catalog.find((candidate) => candidate.thread_id === selectedThreadId)!

    state.markSnapshotPending(selectedThreadId)
    this.snapshotBarrier = null
    if (!this.isOpen()) {
      this.connect()
      return null
    }
    const envelope = this.send(
      'thread.snapshot',
      {
        request: true,
        project_key: overrides?.workspaceRoot === undefined ? entry.project_key : null,
        project_label: overrides?.projectLabel ?? entry.project_label,
        workspace_root: overrides?.workspaceRoot ?? entry.workspace_root,
      },
      selectedThreadId,
    )
    this.snapshotBarrier = {
      threadId: selectedThreadId,
      requestId: envelope.id,
    }
    return envelope.id
  }

  renameProject(threadId: string, projectLabel: string): Ulid | null {
    return this.requestSnapshot(threadId, { projectLabel: projectLabel.trim() })
  }

  bindWorkspace(threadId: string, workspaceRoot: string): Ulid | null {
    return this.requestSnapshot(threadId, { workspaceRoot: workspaceRoot.trim() })
  }

  submitPrompt(
    prompt: string,
    image?: OutboundImage,
    symphony?: SymphonyLaunch,
    symphonyIntervention?: SymphonyIntervention,
    proposedResponse?: ProposedResponseReference,
  ): Ulid {
    const state = useHarnessStore.getState()
    const threadId = state.selectedThreadId!
    // WALL attention: H7 / A-017 requires the authoritative gate before another paid turn.
    if (selectedRuntime(state)?.awaitingSnapshot) {
      throw new Error('wait for the authoritative thread snapshot before submitting')
    }
    const payload: {
      prompt: string
      image?: PromptImage
      symphony?: SymphonyLaunch
      symphony_intervention?: SymphonyIntervention
      proposed_response?: ProposedResponseReference
    } = { prompt }
    if (image !== undefined) payload.image = image.input
    if (symphony !== undefined) payload.symphony = symphony
    if (symphonyIntervention !== undefined) {
      payload.symphony_intervention = symphonyIntervention
    }
    if (proposedResponse !== undefined) payload.proposed_response = proposedResponse
    const envelope = this.send('prompt.submit', payload, threadId)
    useHarnessStore.getState().beginPrompt(threadId, envelope.id, prompt, image)
    this.unacknowledged.set(envelope.id, { generation: this.generation, envelope })
    return envelope.id
  }

  cancelRun(runId?: Ulid): Ulid {
    const state = useHarnessStore.getState()
    const threadId = state.selectedThreadId
    const activeRun = selectedRuntime(state)?.activeRun
    const selectedRunId = runId ?? activeRun?.run_id
    const envelope = this.send(
      'run.cancel',
      { run_id: selectedRunId! },
      threadId!,
    )
    useHarnessStore.getState().markCancelling(threadId!, selectedRunId!)
    return envelope.id
  }

  commitGate(decision: GateCommitPayload): Ulid {
    const state = useHarnessStore.getState()
    const threadId = state.selectedThreadId
    return this.send('gate.commit', decision, threadId!).id
  }

  refreshMemoryPanel(): Ulid {
    return this.sendMemoryPanelRequest('refresh', { action: 'refresh' })
  }

  removeMemoryFromContext(memoryId: string): Ulid {
    return this.sendMemoryPanelRequest('remove', {
      action: 'remove',
      memory_id: memoryId,
    })
  }

  addMemoryToContext(memoryId: string): Ulid {
    return this.sendMemoryPanelRequest('add', {
      action: 'add',
      memory_id: memoryId,
    })
  }

  editMemoryBody(
    memoryId: string,
    expectedRevision: number,
    body: string,
  ): Ulid {
    return this.sendMemoryPanelRequest('edit', {
      action: 'edit',
      memory_id: memoryId,
      expected_revision: expectedRevision,
      body,
    })
  }

  setMemoryPin(
    memoryId: string,
    expectedRevision: number,
    pin: boolean,
  ): Ulid {
    return this.sendMemoryPanelRequest('pin', {
      action: 'pin',
      memory_id: memoryId,
      expected_revision: expectedRevision,
      pin,
    })
  }

  deleteMemory(memoryId: string, expectedRevision: number, reason: 'no_longer_needed' | 'should_never_have_been_saved' = 'no_longer_needed'): Ulid {
    return this.sendMemoryPanelRequest('delete', {
      action: 'delete', memory_id: memoryId, expected_revision: expectedRevision, reason,
    })
  }

  restoreMemory(memoryId: string, expectedRevision: number): Ulid {
    return this.sendMemoryPanelRequest('restore', {
      action: 'restore', memory_id: memoryId, expected_revision: expectedRevision,
    })
  }

  private openSocket(reconnecting: boolean): void {
    const generation = ++this.generation
    useHarnessStore
      .getState()
      .setConnection(reconnecting ? 'reconnecting' : 'connecting')

    let socket: WebSocket
    try {
      socket = new WebSocket(webSocketUrl())
    } catch (error) {
      useHarnessStore
        .getState()
        .setTransportError(
          failureMessage(error, 'Osimos could not connect. Check the connection while it retries.'),
        )
      this.scheduleReconnect()
      return
    }
    this.socket = socket

    socket.addEventListener('open', () => {
      if (generation !== this.generation || socket !== this.socket) {
        socket.close(1000, 'superseded')
        return
      }
      this.reconnectAttempt = 0
      useHarnessStore.getState().setConnection('connected')
      const threadId = useHarnessStore.getState().selectedThreadId
      if (threadId !== null) {
        this.requestSnapshot(threadId)
      }
    })

    socket.addEventListener('message', (event) => {
      if (
        generation !== this.generation ||
        socket !== this.socket ||
        typeof event.data !== 'string'
      ) {
        return
      }
      const envelope = parseEnvelope(event.data)
      if (envelope === null) {
        useHarnessStore
          .getState()
          .setTransportError('Osimos received an invalid message. Reload to try again.')
        return
      }

      const decoded = decodeServerEnvelope(envelope)
      const store = useHarnessStore.getState()
      store.observeDaemon(envelope.machine_id)
      const barrierRoute = snapshotBarrierRoute(
        this.snapshotBarrier?.threadId ?? null,
        this.snapshotBarrier?.requestId ?? null,
        envelope.thread_id,
        decoded?.type ?? null,
        decoded?.type === 'thread.snapshot' ? decoded.payload.request_id : null,
      )
      if (barrierRoute.publish) {
        publishRackEnvelope({ direction: 'inbound', envelope })
      }
      const barrierDisposition = barrierRoute.disposition
      if (barrierDisposition !== 'outside') {
        if (barrierDisposition === 'error') {
          store.receiveEnvelope(envelope)
          return
        }
        if (barrierDisposition === 'drop') {
          return
        }
        if (store.receiveEnvelope(envelope)) {
          this.snapshotBarrier = null
          this.resendUnacknowledged(envelope.thread_id)
          this.refreshMemoryPanelIfIdle()
        }
        return
      }
      const acceptedSnapshot = store.receiveEnvelope(envelope)
      if (decoded?.type === 'thread.snapshot' && acceptedSnapshot) {
        this.refreshMemoryPanelIfIdle()
        return
      }
      if (
        decoded?.type !== 'run.done' ||
        envelope.thread_id !== useHarnessStore.getState().selectedThreadId
      ) {
        return
      }
      this.refreshMemoryPanelIfIdle()
    })

    socket.addEventListener('error', () => {
      if (generation === this.generation && socket === this.socket) {
        useHarnessStore
          .getState()
          .setTransportError('Osimos lost its connection. Wait while it reconnects.')
      }
    })

    socket.addEventListener('close', () => {
      if (generation !== this.generation || socket !== this.socket) {
        return
      }
      this.socket = null
      if (this.intentionallyClosed) {
        useHarnessStore.getState().setConnection('disconnected')
        return
      }
      useHarnessStore.getState().setConnection('reconnecting')
      this.scheduleReconnect()
    })
  }

  private scheduleReconnect(): void {
    if (this.intentionallyClosed || this.reconnectTimer !== null) {
      return
    }
    const delay = Math.min(
      INITIAL_RECONNECT_DELAY_MS * 2 ** this.reconnectAttempt,
      MAX_RECONNECT_DELAY_MS,
    )
    this.reconnectAttempt += 1
    this.reconnectTimer = globalThis.setTimeout(() => {
      this.reconnectTimer = null
      this.openSocket(true)
    }, delay)
  }

  /** INCIDENT F193: a prompt sent on a socket that dropped before the daemon read it was lost,
   * and stayed "Sending" for good. Once the reconnected thread's snapshot is in, each prompt it
   * does not hold is sent again under its own id; the daemon runs a prompt id once. */
  private resendUnacknowledged(threadId: string | undefined): void {
    const thread = threadId === undefined ? undefined : useHarnessStore.getState().threads[threadId]
    for (const [promptId, sent] of this.unacknowledged) {
      if (sent.envelope.thread_id !== threadId) continue
      if (thread === undefined || !thread.outboundPrompts.some((outbound) => outbound.prompt_id === promptId)) {
        this.unacknowledged.delete(promptId)
      } else if (sent.generation !== this.generation && this.isOpen() && this.socket !== null) {
        this.socket.send(JSON.stringify(sent.envelope))
        publishRackEnvelope({ direction: 'outbound', envelope: sent.envelope })
        sent.generation = this.generation
      }
    }
  }

  private isOpen(): boolean {
    return this.socket?.readyState === WebSocket.OPEN
  }

  private sendMemoryPanelRequest(
    operation: MemoryPanelOperation,
    payload: MemoryPanelRequestPayload,
  ): Ulid {
    const state = useHarnessStore.getState()
    const threadId = state.selectedThreadId!
    const envelope = this.send('memory.panel.update', payload, threadId)
    useHarnessStore
      .getState()
      .beginMemoryPanelRequest(threadId, envelope.id, operation)
    return envelope.id
  }

  refreshMemoryPanelIfIdle(): void {
    if (!memoryAvailable) return
    const runtime = selectedRuntime(useHarnessStore.getState())
    // WALL Palace writes / C.6: a refresh must not replace a pending decision's response.
    if (
      runtime === null ||
      runtime.awaitingSnapshot ||
      runtime.memoryPanel.pending !== null
    ) {
      return
    }
    try {
      this.refreshMemoryPanel()
    } catch (error) {
      useHarnessStore
        .getState()
        .setTransportError(
          failureMessage(error, 'Memories could not be refreshed. Press Refresh to try again.'),
        )
    }
  }

  private send<Type extends BrowserMessageType>(
    type: Type,
    payload: BrowserPayloadMap[Type],
    threadId: string,
  ): Envelope<Type, BrowserPayloadMap[Type]> {
    // WALL history: C.7 must not mark a prompt sent when a closed socket silently discards it.
    if (!this.isOpen() || this.socket === null) {
      throw new Error('Harness is not connected')
    }
    const state = useHarnessStore.getState()
    const envelope = createBrowserEnvelope(
      type,
      payload,
      threadId,
      state.daemonMachineId ?? DIRECT_MACHINE_ID,
    )
    this.socket.send(JSON.stringify(envelope))
    publishRackEnvelope({ direction: 'outbound', envelope })
    return envelope
  }
}

export const harnessClient = new HarnessSocketClient()
