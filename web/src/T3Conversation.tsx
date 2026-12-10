import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { BoundaryCards } from './SymphonyDeck'
import { OutLoud } from './OutLoud'
import { Button } from './kit'
import {
  createHostPluginApi, getRackSnapshot, RackApiProvider, RACK_MANIFESTS,
  useRackPlugin, useRackSnapshot,
} from './rack'
import type { AttunementTarget } from './attunement'
import type { SpatialSelectionContext } from './spatialSelection'
import type { Envelope } from './protocol'
import { useHarnessStore } from './store'
import { harnessClient } from './socket'
import { distinctThreadTitles } from './threadTitles'

const needsThread = 'Send a message in T3 or pick a thread in Threads first.'
type Prompt = { id: string; thread: string; review?: string }

export function T3Conversation({ onBound, onReady, focused, gate, instanceId, spatialContext = null, attunement = null, privatePhone = false }: {
  onBound: (id: string | null) => void
  onReady: (ready: boolean) => void
  focused: ReactNode
  gate: ReactNode
  instanceId?: string
  spatialContext?: SpatialSelectionContext | null
  attunement?: AttunementTarget | null
  privatePhone?: boolean
}) {
  const api = useMemo(() => createHostPluginApi(RACK_MANIFESTS.conversation, spatialContext, instanceId, attunement),
    [spatialContext, instanceId, attunement])
  const snapshot = useSyncExternalStore(api.events.subscribeState, api.events.getSnapshot)
  const globalSelected = useHarnessStore(state => state.selectedThreadId)
  const selected = snapshot.selectedThreadId
  const background = selected !== globalSelected ? selected : null
  const backgroundUpdated = background && snapshot.catalog.find(row => row.thread_id === background)?.updated_at
  const ready = selected !== null && (background !== null || snapshot.threads[selected]?.awaitingSnapshot === false)
  const target = ready ? selected : null
  // The socket opens after the catalog loads. Pair directly into its selected thread.
  const waitingForSelection = snapshot.connection !== 'connected' || !ready
  const [screen, setScreen] = useState<{url: string; load: number} | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const at = useRef<string | null>(null)
  const picked = useRef<string | null>(null)
  const cursor = useRef<string | null>(null)
  const paired = screen !== null
  const generation = useRef<string | null>(null)
  const receiptBeforePairing = useRef<string | undefined>(undefined)
  const openingDeadline = useRef<AbortSignal | null>(null)
  const nativeFrame = useRef<HTMLIFrameElement>(null)
  const routeReader = useRef<HTMLIFrameElement>(null)
  const pendingRoute = useRef<string | null>(null)

  useEffect(() => {
    pendingRoute.current = null
    if (!screen || privatePhone) return
    const url = new URL(screen.url)
    let previous: string | null = url.pathname.slice(1) || null
    const receive = (event: MessageEvent) => {
      if (event.origin !== url.origin || event.source !== routeReader.current?.contentWindow) return
      const route = event.data?.route
      if (route !== null && (typeof route !== 'string' || !/^[\da-f-]{36}\/[\da-f-]{36}$/i.test(route))) return
      if (route !== previous) {
        previous = route
        pendingRoute.current = route
      }
    }
    window.addEventListener('message', receive)
    return () => window.removeEventListener('message', receive)
  }, [screen, privatePhone])

  useEffect(() => {
    onReady(paired)
    return () => onReady(false)
  }, [onReady, paired])

  useEffect(() => {
    const pick = (event: Event) => {
      pendingRoute.current = null
      picked.current = (event as CustomEvent<string>).detail
      setRetry(n => n + 1)
    }
    window.addEventListener('osimos.thread.pick', pick)
    return () => window.removeEventListener('osimos.thread.pick', pick)
  }, [])

  useEffect(() => {
    if (!generation.current && waitingForSelection && retry === 0) {
      // Give the computer's selection first chance, then open T3 on its own.
      const timer = window.setTimeout(() => setRetry(n => n + 1), 2000)
      return () => clearTimeout(timer)
    }
    if (generation.current && (target === null || (at.current === target && picked.current !== target))) return
    let active = true
    let timer: number | undefined
    const query = new URLSearchParams()
    if (target) query.set('thread', target)
    const explicitPick = target !== null && target === picked.current
    if (explicitPick) query.set('picked', 'true')
    const receipt = privatePhone
      ? document.cookie.split('; ').find(cookie => cookie.startsWith('__Host-osimos-t3-pair='))
      : undefined
    if (generation.current && (!privatePhone || (receipt && receipt !== receiptBeforePairing.current))) {
      query.set('paired', 'true')
      query.set('generation', generation.current)
    }
    const signal = privatePhone && !generation.current
      ? (openingDeadline.current ??= AbortSignal.timeout(30_000)) : undefined
    fetch('/v1/t3/front/frame?' + query, { method: 'POST', signal }).then(async res => {
      const result = await res.json()
      if (!res.ok) throw new Error(result.detail || 'T3 could not start.')
      if (!active) return
      if (result.preparing) {
        setError('')
        timer = window.setTimeout(() => setRetry(n => n + 1), 1000)
        return
      }
      // A prompt already received when the person picked cannot undo that newer choice.
      if (explicitPick || generation.current !== result.generation) cursor.current = result.prompt?.id ?? null
      generation.current = result.generation
      if (privatePhone && result.url && new URL(result.url).hash) receiptBeforePairing.current = receipt
      at.current = target
      if (target) picked.current = null
      onBound(result.bound ? target : null)
      setError('')
      if (result.url) setScreen(current => ({url: result.url, load: (current?.load ?? 0) + 1}))
    }).catch((e: Error) => { if (active) { setError(signal?.aborted ? 'T3 took too long to open.' : e.message); onBound(null) } })
    return () => { active = false; clearTimeout(timer) }
  }, [target, retry, onBound, waitingForSelection, privatePhone])

  useEffect(() => {
    if (!paired) return
    let active = true
    let pending = false
    // The main socket stays on the global selection. Refresh a pinned journal on
    // entry, on catalog changes, and while its reply is running.
    let readJournal = Boolean(background)
    async function poll() {
      if (pending) return
      pending = true
      const previousCursor = cursor.current
      try {
        const reader = routeReader.current
        if (reader?.contentWindow && nativeFrame.current?.contentWindow) {
          const frame = Array.prototype.indexOf.call(window.frames, nativeFrame.current.contentWindow)
          if (frame >= 0) reader.contentWindow.postMessage({frame}, new URL(reader.src).origin)
        }
        const route = pendingRoute.current
        const [environment, native] = route?.split('/') ?? []
        const query = route ? '?' + new URLSearchParams({environment, native}) : ''
        const response = background && readJournal && !route
          ? await fetch('/v1/t3/front/state?thread=' + encodeURIComponent(background), { method: 'POST' })
          : await fetch('/v1/t3/front/frame' + query, { cache: 'no-store' })
        if (!response.ok) return
        const { running, prompt, selected: visited, snapshot: journal } = await response.json() as { running: boolean; prompt: Prompt | null; selected?: string; snapshot?: Envelope }
        if (!active) return
        if (background && journal?.thread_id === background) {
          useHarnessStore.getState().receiveBackgroundSnapshot(journal)
          readJournal = Boolean(useHarnessStore.getState().threads[background]?.activeRun)
        }
        if (!running) {
          at.current = null
          setError('T3 stopped.'); onBound(null)
          return
        }
        const current = getRackSnapshot()
        if (!background && picked.current && picked.current === current.selectedThreadId) return
        if (visited && route && route === pendingRoute.current && current.catalog.some(row => row.thread_id === visited && !row.archived && !row.damage)) {
          pendingRoute.current = null
          at.current = visited
          onBound(visited)
          if (current.selectedThreadId !== visited) harnessClient.selectThread(visited)
          if (prompt?.thread !== visited || !prompt.review) {
            cursor.current = prompt?.id ?? null
            return
          }
        }
        if (!prompt || prompt.id === cursor.current || previousCursor !== cursor.current) return
        // The ordinary catalog poll adds a thread created in T3 before we select it.
        if (!current.catalog.some(row => row.thread_id === prompt.thread && !row.archived)) return
        cursor.current = prompt.id
        if (current.selectedThreadId !== prompt.thread) harnessClient.selectThread(prompt.thread)
        else if (prompt.review || !current.threads[prompt.thread]?.activeRun) harnessClient.requestSnapshot(prompt.thread)
        if (prompt.review) window.dispatchEvent(new CustomEvent('osimos.memory.review', {detail: prompt.review}))
        if (at.current === prompt.thread) onBound(prompt.thread)
        else {
          // Another native window can also prompt. Reconcile this frame against
          // its module target before letting speech use the new binding.
          at.current = null
          onBound(null)
          setRetry(n => n + 1)
        }
      } finally { pending = false }
    }
    void poll().catch(() => undefined)
    const timer = window.setInterval(() => { void poll().catch(() => undefined) }, 600)
    return () => { active = false; clearInterval(timer) }
  }, [paired, background, backgroundUpdated, onBound])

  return <div className={screen ? 't3-conversation' : 't3-conversation t3-fallback'}>
    {screen && <iframe key={screen.load} ref={nativeFrame} title="T3" data-testid="t3-module-frame" src={screen.url}
      className="rack-plugin-frame t3-screen"
      sandbox="allow-scripts allow-same-origin allow-forms allow-modals allow-popups allow-downloads"
      allow="clipboard-read; clipboard-write; microphone" />}
    {screen && !privatePhone && <iframe key={'route-' + screen.load} ref={routeReader} hidden
      title="T3 thread selection" src={new URL('/_osimos/thread-route', screen.url).href} />}
    {!screen && !error && <p role="status">Getting T3 ready…</p>}
    {error && <p role="status">{error.split(/(?<=\.) /, 1)[0]} <Button type="button" onClick={() => {
      at.current = null; generation.current = null; openingDeadline.current = null
      setScreen(null); setError(''); setRetry(n => n + 1)
    }}>Retry</Button></p>}
    {!screen && focused}
    <div className="t3-decision"><RackApiProvider api={api}><BoundaryCards inConversation /></RackApiProvider></div>
    {gate && <div className="t3-memory" hidden={!globalSelected || !snapshot.threads[globalSelected]?.openGate}>{gate}</div>}
  </div>
}

// This page shares the isolated Conversation origin (and its speech preferences) with Focused and Deck.
export function T3Voice() {
  const snapshot = useRackSnapshot()
  const { events } = useRackPlugin()
  const id = snapshot.selectedThreadId
  const bound = new URLSearchParams(location.search).get('voice_thread')
  const entry = snapshot.catalog.find(row => row.thread_id === id && !row.archived)
  const thread = id ? snapshot.threads[id] : null
  const draft = useRef('')
  const messageId = useRef('')
  const [words, setWords] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = panel.current
    const parent = new URLSearchParams(location.search).get('rack_host')
    if (!element || !parent) return
    const notify = () => window.parent.postMessage({ type: 'osimos.voice.active', active: speaking,
      height: Math.ceil(element.getBoundingClientRect().height) }, parent)
    const observer = new ResizeObserver(notify)
    observer.observe(element)
    notify()
    return () => observer.disconnect()
  }, [speaking])
  const valid = !!entry && id === bound
  const title = (id && distinctThreadTitles(snapshot.catalog.filter(row => !row.archived)).get(id)) || 'No thread selected'
  const paused = !valid || !thread || thread.awaitingSnapshot || busy || !!thread.openGate || thread.activeRun?.state === 'waiting_gate' || snapshot.connection !== 'connected'
  const blocked = paused || !!thread?.activeRun
  function update(text: string) {
    if (draft.current !== text) messageId.current = crypto.randomUUID()
    draft.current = text; setWords(text)
  }
  async function send() {
    if (!id || blocked || !draft.current.trim()) return
    setBusy(true)
    try {
      await events.dispatch({type: 't3.voice', thread_id: id, text: draft.current, message_id: messageId.current})
      update(''); setError('')
    } catch { setError('The voice message was not confirmed. Check the named thread before sending again.') }
    finally { setBusy(false) }
  }
  return <div className="t3-voice" ref={panel}>
    <OutLoud voiceDraft={draft} journal={valid ? thread : null}
      blocked={paused} listenBlocked={blocked}
      onDraft={update} onSend={() => void send()} onActiveChange={setSpeaking}
      targetTitle={title} />
    {!speaking && <div>Thread · {title}</div>}
    {!valid && <small>{needsThread}</small>}
    {words && <div>{words} <Button disabled={blocked} onClick={() => void send()}>Send</Button></div>}
    {error && <small role="status">{error}</small>}
  </div>
}
