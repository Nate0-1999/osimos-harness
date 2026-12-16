import { Canvas, useFrame, useThree, type GLProps } from '@react-three/fiber'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import {
  BufferGeometry,
  BufferAttribute,
  AdditiveBlending,
  Box3,
  CatmullRomCurve3,
  Color,
  Euler,
  Float32BufferAttribute,
  Group,
  InstancedMesh,
  LineBasicMaterial,
  Matrix4,
  PerspectiveCamera,
  Mesh,
  REVISION,
  TubeGeometry,
  Vector3,
} from 'three'
import { cameraWorldMatrix, color as tslColor, modelWorldMatrixInverse, mx_noise_float, normalView, pass, positionLocal, positionViewDirection, uniform, uv, vec3, vec4 } from 'three/tsl'
import { bloom } from 'three/addons/tsl/display/BloomNode.js'
import { MeshBasicNodeMaterial, MeshPhysicalNodeMaterial, PostProcessing, SpriteNodeMaterial, WebGPURenderer } from 'three/webgpu'
import { useRackPlugin, useRackSelection, useRackSnapshot } from './rack'
import { MemoryTrace, SelectedMemoryPanel } from './MemoryPanel'
import { Button, Select } from './kit'
import {
  buildNebulaBodies,
  buildNebulaCreatureFamilies,
  buildNebulaEvents,
  buildNebulaFilaments,
  NEBULA_AXES,
  NEBULA_BINDINGS,
  NEBULA_EVENT_COLORS,
  type NebulaAxis,
  type NebulaBody,
  type NebulaCreatureFamily,
  type NebulaFilament,
  type NebulaHardwareTier,
  type NebulaMemoryEvent,
  type PalaceNebulaSnapshot,
} from './nebulaBindings'
import './assets/palace-nebula.css'
import { useVisualization, VisualizationToolbar } from './WorkVisualization'
import { CameraControls, SceneStatistics } from './VisualizationScene'
import { ChromeEnvironment } from './ChromeEnvironment'

type ScorerSnapshot = {
  active_version?: string
  learning?: {
    eligible_dispositions?: number
    retrain_runs?: unknown[]
    annotations?: { ts?: string }[]
  }
}

type LoadState =
  | { kind: 'loading' }
  | { kind: 'error' }
  | {
      kind: 'ready'
      snapshot: PalaceNebulaSnapshot
      scorer: ScorerSnapshot | null
    }

type ThreeBackend = 'WebGL2' | 'WebGPU' | 'starting'
type FirstArgument<T> = T extends (argument: infer Argument) => unknown ? Argument : never
type RendererDefaults = FirstArgument<GLProps>

export function PalaceNebula() {
  const { query, events, selection } = useRackPlugin()
  const selected = useRackSelection()
  const rack = useRackSnapshot()
  const visualization = useVisualization()
  const [tier, setTier] = useState<NebulaHardwareTier>('full')
  const [axis, setAxis] = useState<NebulaAxis>('keyword')
  const [scope, setScope] = useState<'GLOBAL' | 'ATTUNED'>('GLOBAL')
  const [load, setLoad] = useState<LoadState>({ kind: 'loading' })
  // A first live reading slower than 3 s (or failed) lets the recording stand in, so a slow Palace still draws its last
  // recorded state; the swap to the live reading then lands long after the renderer has started.
  const [patient, setPatient] = useState(true)
  useEffect(() => { const timer = globalThis.setTimeout(() => setPatient(false), 3000); return () => globalThis.clearTimeout(timer) }, [])
  const [fps, setFps] = useState(0)
  const [triangles, setTriangles] = useState(0)
  const [backend, setBackend] = useState<ThreeBackend>('starting')
  const [hovered, setHovered] = useState<string | null>(null)
  const threadId = scope === 'ATTUNED' ? rack.selectedThreadId ?? undefined : undefined

  useEffect(() => {
    void events.dispatch({ type: 'rack.scope.get', module_id: 'palace_nebula' }).then(setScope)
  }, [events])

  useEffect(() => {
    let active = true
    let pending = false
    const refresh = () => {
      if (pending) return
      pending = true
      const graph = query.query({ resource: 'memory_graph', as_of: 'now', thread_id: threadId })
      const scorer = query.query({ resource: 'scorer_console', as_of: 'now', thread_id: threadId })
        .then((result) => result.data as unknown as ScorerSnapshot)
        .catch(() => null)
      void Promise.all([graph, scorer]).then(([graphResult, scorerSnapshot]) => {
        if (!active) return
        const snapshot = graphResult.data as unknown as PalaceNebulaSnapshot
        setLoad({
          kind: 'ready',
          snapshot,
          scorer: scorerSnapshot,
        })
      }).catch(() => {
        // A failed refresh keeps the last reading drawn (its time shows its age): the Palace answers a read with a
        // transient 503 now and then, which must not blank the live scene. Only a Palace never read is unavailable.
        if (active) setLoad((current) => current.kind === 'ready' ? current : { kind: 'error' })
      }).finally(() => { pending = false })
    }
    refresh()
    const timer = globalThis.setInterval(refresh, 5000)
    return () => { active = false; globalThis.clearInterval(timer) }
  }, [query, threadId])

  // F155: the present is the Palace's own live reading, so a new memory arrives within one poll however slowly the
  // recorder samples; a past moment is its recorded state, and the last state drawn stays while the next one loads.
  // One source each: a scene that mounts on the recording and swaps to the live reading while its WebGPU renderer is
  // still starting draws nothing.
  const sceneSnapshot = useMemo(() => {
    if (!selected?.as_of && load.kind === 'ready') return load.snapshot
    if (!selected?.as_of && load.kind === 'loading' && patient) return null
    const recorded = visualization.data
    if (!recorded?.palace) return null
    const palace = { ...recorded.palace, as_of: recorded.as_of }
    if (scope === 'ATTUNED') palace.nodes = palace.nodes.filter((node) => node.memory.origin_thread_id === threadId)
    return palace
  }, [visualization.data, selected?.as_of, scope, threadId, load, patient])
  const bodies = useMemo(() => sceneSnapshot ? buildNebulaBodies(sceneSnapshot, undefined, axis).map((body) => {
    const memory = sceneSnapshot.nodes.find((node) => node.memory.memory_id === body.id)?.memory
    const focused = selected?.kind === 'memory' ? selected.id === body.id
      : selected?.kind === 'agent' ? memory?.origin_thread_id === selected.thread_id
        : selected?.kind === 'thread' ? memory?.origin_thread_id === selected.id
          : selected?.kind === 'path' ? (memory?.origin_location ?? memory?.origin_path) === selected.id : body.in_current_context
    return { ...body, in_current_context: focused }
  }) : [], [sceneSnapshot, selected, axis])
  const memoryEvents = useMemo(() => sceneSnapshot ? buildNebulaEvents(sceneSnapshot, axis) : [], [sceneSnapshot, axis])
  const filaments = useMemo(() => sceneSnapshot ? buildNebulaFilaments(sceneSnapshot, bodies, axis) : [], [sceneSnapshot, bodies, axis])
  const families = useMemo(() => sceneSnapshot ? buildNebulaCreatureFamilies(sceneSnapshot, bodies, memoryEvents, axis) : [], [sceneSnapshot, bodies, memoryEvents, axis])
  const curatorProgress = visualization.data?.progress?.events.at(-1)
  const curatorTargets = new Set(curatorProgress?.memory_ids ?? [])
  const ghosts = bodies.filter((body) => curatorTargets.has(body.id))
  const curatorRoute = useMemo(() => {
    const progress = visualization.data?.progress?.events ?? []
    const run = progress.at(-1)?.run_uid
    const visits = progress.filter((event) => event.run_uid === run && event.phase === 'finding.started')
      .flatMap((event) => families.flatMap((family) => {
        const targets = bodies.filter((body) => family.memory_ids.includes(body.id) && event.memory_ids.includes(body.id))
        return targets.length ? [targets.reduce((sum, body) => sum.add(new Vector3(...body.position)), new Vector3())
          .divideScalar(targets.length).toArray()] : []
      }))
    return visits.filter((point, index) => point.some((value, axis) => value !== visits[index - 1]?.[axis]))
  }, [bodies, families, visualization.data])
  const kinds = useMemo(() => (
    [...new Set(bodies.map((body) => body.kind))].sort()
  ), [bodies])
  const latestEvent = memoryEvents.at(-1)
  const inspected = bodies.find(body => body.id === (hovered ?? (selected?.kind === 'memory' ? selected.id : null)))
  const splitCount = memoryEvents.filter((event) => event.event_class === 'split').length
  const mergeCount = memoryEvents.filter((event) => event.event_class === 'merge').length
  const learning = load.kind === 'ready' ? load.scorer?.learning : undefined
  const contextName = scope === 'GLOBAL' ? 'Whole Palace' : rack.attunement?.name ?? 'Unattuned'

  return <section className="palace-nebula" data-testid="palace-nebula" data-axis={axis} data-tier={tier} data-grammar="torrent-constellation">
    <header className="palace-nebula__header">
      <div className="palace-nebula__title">
        <small>Palace current · {contextName}</small>
        <h1>Living Memory</h1>
      </div>
      <div className="palace-nebula__controls">
        <label>Axis<Select aria-label="Nebula axis" data-tooltip-detail="What connects the memories: families, colours and links re-form at once." value={axis} onChange={(event) => setAxis(event.target.value as NebulaAxis)}>
          {(Object.keys(NEBULA_AXES) as NebulaAxis[]).map((key) => <option key={key} value={key}>{NEBULA_AXES[key]}</option>)}
        </Select></label>
        <label>Render<Select aria-label="Nebula hardware tier" value={tier} onChange={(event) => { setFps(0); setBackend('starting'); setTier(event.target.value as NebulaHardwareTier) }}>
          <option value="full">Full</option><option value="efficient">Efficient</option>
        </Select></label>
      </div>
    </header>
    <VisualizationToolbar data={visualization.data} loading={visualization.loading} moduleId="palace_nebula" tier={tier} setTier={setTier} />
    <div className="palace-nebula__viewport">
      {(bodies.length > 0 || memoryEvents.length > 0) && <ThreeNebula
        bodies={bodies}
        events={memoryEvents}
        families={families}
        filaments={filaments}
        ghosts={ghosts}
        curatorRoute={curatorRoute}
        tier={tier}
        reportBackend={setBackend}
        reportFps={setFps}
        reportTriangles={setTriangles}
        onHover={setHovered}
        onSelect={(id) => selection.select({ kind: 'memory', id, as_of: selected?.as_of ?? null })}
      />}
      <div className="palace-nebula__readouts" aria-label="Attuned Palace readouts">
        <article><span>Constellation</span><strong>{bodies.length} bodies</strong><small>{filaments.length} filaments</small></article>
        <article><span>Memory current</span><strong>{memoryEvents.length} events</strong><small>{latestEvent === undefined ? 'Save or edit a memory to record an event.' : `${latestEvent.event_class} · ${latestEvent.memory_label}`}</small></article>
        <article><span>Creature</span><strong>{families.length} {families.length === 1 ? 'family' : 'families'}</strong><small>{splitCount} splits · {mergeCount} merges</small></article>
        <article aria-label="Curator progress"><span>Curator progress</span><strong>{ghosts.length} targets</strong><small>{curatorProgress ? `${curatorProgress.phase} · ${new Date(curatorProgress.ts).toLocaleTimeString()}` : 'A curator pass records its progress here.'}</small></article>
        {!selected?.as_of && <article><span>Optimization</span><strong>{load.kind === 'ready' ? load.scorer?.active_version ?? 'Unavailable' : 'Waiting'}</strong><small>{learning === undefined ? 'Learning surface unavailable' : `${learning.eligible_dispositions ?? 0} signals · ${(learning.retrain_runs ?? []).length} runs`}</small></article>}
      </div>
      {inspected && <aside className="palace-nebula__focus">
        <strong>{inspected.label}</strong>
        <span>{inspected.kind} · {inspected.injections} injections{inspected.pinned && ' · pinned'}</span>
      </aside>}
      <div className="palace-nebula__event-key" aria-label="Memory event hues">
        {(Object.keys(NEBULA_EVENT_COLORS) as (keyof typeof NEBULA_EVENT_COLORS)[]).map((eventClass) => (
          (eventClass !== 'revision' || memoryEvents.some(event => event.event_class === 'revision')) &&
          <span key={eventClass} style={{ '--event-color': rgbCss(NEBULA_EVENT_COLORS[eventClass]) } as CSSProperties}>{eventClass}</span>
        ))}
      </div>
      <div className="palace-nebula__telemetry" aria-live="polite">
        <strong>{fps || '—'} fps</strong>
        <output aria-label="Rendered triangles">{triangles.toLocaleString()} triangles · {tier}</output>
        <span>Three r{REVISION} · R3F + TSL · {backend} · {tier}</span>
        <span>{sceneSnapshot?.as_of ?? 'Reading current reality'}</span>
      </div>
      {/* The live reading's notices belong to the present; a scrubbed moment draws its recording. */}
      {!selected?.as_of && load.kind === 'loading' && <p role="status" className="palace-nebula__notice">Reading Palace reality…</p>}
      {!selected?.as_of && load.kind === 'error' && <p role="alert" className="palace-nebula__notice">The Palace view could not be loaded. Reload to try again.</p>}
      {selected?.as_of && !sceneSnapshot && <p role="status" className="palace-nebula__notice">{visualization.loading ? 'Loading the recorded Palace state…' : 'No Palace reading was recorded at this moment.'}</p>}
      {sceneSnapshot && bodies.length === 0 && memoryEvents.length === 0 && <p role="status" className="palace-nebula__notice">Use /remember to add memories to this view.</p>}
    </div>
    <details><summary>Legend</summary><aside className="palace-nebula__legend" aria-label="Living Memory data bindings">
      <section><h2>Radial Palace</h2>{NEBULA_BINDINGS.radial.map((binding) => <p key={binding}>{binding}</p>)}</section>
      <section><h2>Memory current</h2>{NEBULA_BINDINGS.current.map((binding) => <p key={binding}>{binding}</p>)}</section>
      <section><h2>Creature + constellation</h2>{NEBULA_BINDINGS.shared.map((binding) => <p key={binding}>{binding}</p>)}</section>
      <section><h2>Kinds in view</h2><p>{kinds.length === 0 ? 'Add a memory to see its kind here.' : kinds.join(' · ')}</p></section>
    </aside></details>
    <details><summary>Memories in view</summary>
      {bodies.map((body) => <Button variant="bare" key={body.id} type="button" aria-pressed={body.in_current_context} onClick={() => selection.select({ kind: 'memory', id: body.id, as_of: selected?.as_of ?? null })}>{body.label}</Button>)}
    </details>
    {selected?.kind === 'memory' && !selected.as_of && <SelectedMemoryPanel memoryId={selected.id} />}
    {!selected?.as_of && <MemoryTrace />}
  </section>
}

function ThreeNebula({
  bodies,
  events,
  families,
  filaments,
  ghosts,
  curatorRoute,
  tier,
  reportBackend,
  reportFps,
  reportTriangles,
  onHover,
  onSelect,
}: {
  bodies: readonly NebulaBody[]
  events: readonly NebulaMemoryEvent[]
  families: readonly NebulaCreatureFamily[]
  filaments: readonly NebulaFilament[]
  ghosts: readonly NebulaBody[]
  curatorRoute: readonly [number, number, number][]
  tier: NebulaHardwareTier
  reportBackend: (backend: ThreeBackend) => void
  reportFps: (fps: number) => void
  reportTriangles: (triangles: number) => void
  onHover: (id: string | null) => void
  onSelect: (id: string) => void
}) {
  const mostInjected = Math.max(0, ...bodies.map((body) => body.injections))
  // Memories present when the Palace opens are already there; any later one arrives.
  const [present] = useState(() => new Set(bodies.map((body) => body.id)))
  // F223: R3F configures the canvas again on every render, and a render that lands before the first
  // WebGPU start has finished repeats the whole set-up from a stale reading: a second renderer on the
  // same canvas, and a second camera R3F never sizes (aspect 0), so the scene projected to nothing
  // while the counts kept running. One start per canvas, and one camera.
  const createRenderer = useMemo(() => {
    let started: Promise<WebGPURenderer> | undefined
    return (defaults: RendererDefaults) => (started ??= start(defaults))
  async function start(defaults: RendererDefaults) {
    if (!(defaults.canvas instanceof HTMLCanvasElement)) {
      throw new Error('Palace Nebula requires a browser canvas')
    }
    const parameters = { canvas: defaults.canvas, antialias: tier === 'full' }
    const renderer = new WebGPURenderer(parameters)
    await renderer.init()
    // Async initialization can finish after R3F has already measured this canvas.
    // Size this renderer too, rather than leaving its depth attachment at 300×150.
    renderer.setSize(defaults.canvas.clientWidth, defaults.canvas.clientHeight, false)
    return renderer
  }
  }, [tier])
  const camera = useMemo(() => new PerspectiveCamera(48, 1, 0.1, 1000), [])
  // Frame even a small, off-centre family around its own centre of rotation.
  const rotation = new Euler(-0.76, 0.08, -0.27)
  const bounds = new Box3()
  for (const body of bodies) {
    const centre = new Vector3(...body.position).applyEuler(rotation)
    bounds.union(new Box3().setFromCenterAndSize(centre, new Vector3(...body.scale).multiplyScalar(2.2)))
  }
  for (const event of events) bounds.expandByPoint(new Vector3(...event.position).applyEuler(rotation))
  const extent = bounds.getSize(new Vector3())
  const centre = bounds.getCenter(new Vector3())

  return <Canvas
    key={tier}
    aria-label={`Living Memory: ${bodies.length} active memories, ${events.length} memory events, ${filaments.length} relationships`}
    camera={camera}
    dpr={tier === 'full' ? [1, 2] : 1}
    gl={createRenderer}
    onCreated={({ gl }) => {
      const selected = (gl as unknown as { backend?: { isWebGPUBackend?: boolean } }).backend
      reportBackend(selected?.isWebGPUBackend === true ? 'WebGPU' : 'WebGL2')
    }}
    scene={{ background: new Color(0.001, 0.002, 0.006) }}
  >
    <ChromeEnvironment />
    <ambientLight color={new Color(0.1, 0.08, 0.2)} intensity={Math.PI * 0.8} />
    <directionalLight color="#dbe5ee" intensity={tier === 'full' ? 2.1 : 1.45} position={[5, 8, 7]} />
    <group position={centre.negate()} rotation={rotation}>
      {events.length > 0 && <NebulaEventTorrent events={events} tier={tier} />}
      {filaments.length > 0 && <NebulaFilaments filaments={filaments} ghosts={ghosts} tier={tier} />}
      <CuratorStream route={curatorRoute} resting={ghosts.length === 0} tier={tier} />
      {families.filter((family) => family.stipple_count > 0).map((family) => <NebulaCreatureCluster key={family.id} family={family} tier={tier} />)}
      {bodies.map((body) => <NebulaMemoryBody key={body.id} body={body} arriving={!present.has(body.id)}
        share={mostInjected > 0 ? Math.log2(1 + body.injections) / Math.log2(1 + mostInjected) : 0}
        tier={tier} onHover={onHover} onSelect={onSelect} />)}
      <CuratorGhost targets={ghosts} route={curatorRoute} tier={tier} />
    </group>
    <CameraControls distance={Math.max(1.6, extent.y * 1.37 + extent.z * 0.49)}
      width={extent.x * 1.12 + extent.z * 0.4} />
    <NebulaBloom tier={tier} />
    <FpsMeter reportFps={reportFps} />
    <SceneStatistics report={reportTriangles} />
  </Canvas>
}

function curatorArc(from: readonly number[], to: readonly number[], strand = 0) {
  const start = new Vector3(...from), end = new Vector3(...to)
  const direction = end.clone().sub(start)
  // Bow toward the palace centre, where the most-injected memories gather; each repeat traversal fans out.
  const middle = start.clone().lerp(end, 0.5)
  const normal = new Vector3(-direction.y, direction.x, 0).normalize()
  const bow = normal.multiplyScalar(Math.sign(normal.dot(middle.clone().negate())) || 1)
    .multiplyScalar(Math.min(3.5, start.distanceTo(end) * 0.35) * (1 + strand * 0.07)).setZ(strand * 0.06)
  return new CatmullRomCurve3([start, start.clone().lerp(end, 0.35).add(bow),
    start.clone().lerp(end, 0.7).add(bow.clone().multiplyScalar(0.75)), end])
}

/** The latest pass's recorded visits; between passes they rest as faint trails, so the families' own light shows (F155). */
function CuratorStream({ route, resting, tier }: { route: readonly [number, number, number][]; resting: boolean; tier: NebulaHardwareTier }) {
  const seen = new Map<string, number>()
  return <group name="recorded-curator-route">{route.slice(1).map((to, index) => {
    const pair = [route[index], to].map((point) => point.join(',')).sort().join('|')
    const strand = seen.get(pair) ?? 0
    seen.set(pair, strand + 1)
    return <CuratorStreamArc key={index} from={route[index]} to={to} strand={strand} resting={resting} tier={tier} />
  })}</group>
}

function CuratorStreamArc({ from, to, strand, resting, tier }: { from: readonly number[]; to: readonly number[]; strand: number; resting: boolean; tier: NebulaHardwareTier }) {
  const [fx, fy, fz] = from, [tx, ty, tz] = to
  const geometry = useMemo(() => {
    const curve = curatorArc([fx, fy, fz], [tx, ty, tz], strand)
    const segments = tier === 'full' ? 48 : 24, sides = tier === 'full' ? 8 : 4
    const tube = new TubeGeometry(curve, segments, 0.007, sides, false)
    const colors: number[] = []
    for (let ring = 0; ring <= segments; ring++) {
      // HDR violet-to-red: the stream is light, so the bloom pass carries it.
      const color = new Color('#7a4dff').lerp(new Color('#ff6a55'), ring / segments).multiplyScalar(4)
      for (let side = 0; side <= sides; side++) colors.push(color.r, color.g, color.b)
    }
    tube.setAttribute('color', new Float32BufferAttribute(colors, 3))
    const halo = new TubeGeometry(curve, segments, 0.09, sides, false)
    halo.setAttribute('color', tube.getAttribute('color').clone())
    return { tube, halo }
  }, [fx, fy, fz, tx, ty, tz, strand, tier])
  useEffect(() => () => { geometry.tube.dispose(); geometry.halo.dispose() }, [geometry])
  return <group>
    {/* A new geometry gets a new mesh: swapping geometry under a live WebGPU render object drops its colour buffer. */}
    <mesh key={geometry.tube.uuid} geometry={geometry.tube}><meshBasicMaterial vertexColors toneMapped={false} transparent opacity={resting ? 0.05 : 0.85} depthWrite={false} blending={AdditiveBlending} /></mesh>
    <mesh key={geometry.halo.uuid} geometry={geometry.halo}><meshBasicMaterial vertexColors toneMapped={false} transparent opacity={resting ? 0 : 0.1} depthWrite={false} blending={AdditiveBlending} /></mesh>
  </group>
}

function CuratorGhost({ targets, route, tier }: { targets: readonly NebulaBody[]; route: readonly [number, number, number][]; tier: NebulaHardwareTier }) {
  const group = useRef<Group>(null)
  const last = route.at(-1)
  const previous = route.at(-2) ?? last
  const progress = useRef(1)
  const curve = useMemo(() => {
    if (!last || !previous) return null
    return curatorArc(previous, last)
    // Only a new recorded family visit starts another traversal.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [last?.[0], last?.[1], last?.[2], previous?.[0], previous?.[1], previous?.[2]])
  useEffect(() => { progress.current = 0 }, [curve])
  useFrame((_, delta) => {
    if (!group.current || !curve || !targets.length) return
    progress.current = Math.min(1, progress.current + delta * 0.65)
    group.current.position.copy(curve.getPoint(progress.current))
  })
  return <group ref={group} visible={targets.length > 0 && curve !== null}>
    <mesh scale={[0.5, 0.68, 0.5]}><sphereGeometry args={[1, tier === 'full' ? 32 : 12, 16]} /><meshPhysicalMaterial color="#dbe5ee" emissive="#8d50f5" emissiveIntensity={0.6} metalness={0.1} roughness={0.06} clearcoat={1} transparent opacity={0.28} depthWrite={false} /></mesh>
    <mesh scale={0.16}><sphereGeometry args={[1, 12, 8]} /><meshBasicMaterial color="#eff8fa" toneMapped={false} /></mesh>
  </group>
}

/** Scene → bloom: HDR light (glow, rims, streams, points) spills into a soft halo; everything else stays crisp. */
function NebulaBloom({ tier }: { tier: NebulaHardwareTier }) {
  const { gl, scene, camera } = useThree()
  const pipeline = useMemo(() => {
    const post = new PostProcessing(gl as unknown as WebGPURenderer)
    const color = pass(scene, camera).getTextureNode('output')
    post.outputNode = color.add(bloom(color, tier === 'full' ? 0.78 : 0.7, 0.55, 0.82))
    return post
  }, [gl, scene, camera, tier])
  useEffect(() => () => pipeline.dispose(), [pipeline])
  useFrame(() => { pipeline.render() }, 1)
  return null
}

function NebulaMemoryBody({ body, share, arriving, tier, onHover, onSelect }: {
  onHover: (id: string | null) => void
  body: NebulaBody; share: number; arriving: boolean; tier: NebulaHardwareTier; onSelect: (id: string) => void
}) {
  const meshRef = useRef<Mesh>(null), ringRef = useRef<Mesh>(null)
  const arrival = useRef<number | null>(null)
  useLayoutEffect(() => { if (arriving) arrival.current = performance.now() }, [arriving])
  const ring = useMemo(() => {
    const next = new MeshBasicNodeMaterial({ transparent: true, opacity: 0, depthWrite: false, blending: AdditiveBlending })
    next.colorNode = tslColor('#cfe0ff').mul(3)
    return next
  }, [])
  useEffect(() => () => ring.dispose(), [ring])
  const [sx, sy, sz] = body.scale
  // A new memory grows in with an expanding ring of light over 1.8 s, then rests.
  useFrame(() => {
    const mesh = meshRef.current, halo = ringRef.current, start = arrival.current
    if (!mesh || !halo || start === null) return
    const t = Math.min(1, (performance.now() - start) / 1800), grow = 1 + 2.2 * Math.pow(1 - t, 3) * Math.sin(t * Math.PI * 1.5)
    const size = t < 0.25 ? t / 0.25 : grow
    mesh.scale.set(sx * size, sy * size, sz * size)
    halo.visible = t < 1
    // Even a point of light announces itself: the ring starts at least half a unit wide.
    halo.scale.setScalar(Math.max(sx, 0.5) * (1 + t * 2.4))
    ;(halo.material as MeshBasicNodeMaterial).opacity = 0.9 * (1 - t)
    if (t >= 1) { arrival.current = null; mesh.scale.set(sx, sy, sz) }
  })
  const [red, green, blue] = body.color
  const focused = body.pinned || body.in_current_context
  // Lit from within: inner glow and a bright rim, both scaled by injections; barely-injected memories shine as points of light.
  const glow = (0.1 + 0.9 * share) * (0.55 + 0.45 * body.recency_glow) * (focused ? 1.8 : 1)
  const rim = (0.6 + 1.8 * share) * (focused ? 1.8 : 1)
  const point = 1.6 * (1 - share) ** 10
  // FL-138: one material per body for its life; a new axis or count only moves its uniforms. A new material per
  // change recompiled every body's pipeline, so an axis switch dropped the scene to ~6 fps.
  const glass = useMemo(() => {
    // Glass: a dark family-tinted body whose reflections come from the studio environment, strongest at the rim.
    const next = new MeshPhysicalNodeMaterial({ roughness: 0.24, clearcoat: 0.35, clearcoatRoughness: 0.12, envMapIntensity: 0.12 })
    const facing = normalView.dot(positionViewDirection).abs()
    const tint = uniform(new Color()), glowLevel = uniform(0), rimLevel = uniform(0), pointLevel = uniform(0)
    const corona = new SpriteNodeMaterial({ transparent: true, depthWrite: false, blending: AdditiveBlending })
    const radius = uv().sub(0.5).length().mul(12)
    corona.colorNode = tint.mul(radius.mul(-1.38).exp()).mul(glowLevel).mul(1.6)
    const edge = facing.oneMinus()
    const key = normalView.dot(vec3(-0.65, 0.72, 0.23)).mul(0.5).add(0.5)
    const plasma = tier === 'full'
      ? mx_noise_float(positionLocal.mul(8).add(mx_noise_float(positionLocal.mul(3)).mul(4))).abs().mul(4)
      : key
    next.colorNode = tint.mul(0.018)
    next.emissiveNode = tint.mul(edge.pow(1.6).add(0.016)).mul(plasma.pow(2).add(0.12)).mul(glowLevel)
      .add(tslColor('#8bcaff').mul(edge.pow(4)).mul(rimLevel).mul(key.pow(4).mul(5).add(0.06)))
      .add(tslColor('#ff6a24').mul(edge.pow(2)).mul(rimLevel).mul(key.oneMinus().pow(5)).mul(3))
      .add(tint.mul(2.4).mul(facing.pow(3).mul(pointLevel)))
    return { material: next, corona, tint, glowLevel, rimLevel, pointLevel }
  }, [tier])
  useLayoutEffect(() => { lightGlass(glass, [red, green, blue], glow, rim, point) }, [glass, red, green, blue, glow, rim, point])
  useEffect(() => () => { glass.material.dispose(); glass.corona.dispose() }, [glass])
  const material = glass.material
  return <>
    <mesh ref={meshRef} name={body.label} position={body.position} scale={body.scale} material={material}
      onPointerOver={(event) => { event.stopPropagation(); onHover(body.id) }}
      onPointerOut={() => onHover(null)}
      onClick={(event) => { event.stopPropagation(); onSelect(body.id) }}>
      <sphereGeometry args={[1, tier === 'full' ? 40 : 20, tier === 'full' ? 28 : 14]} />
    </mesh>
    {tier === 'full' && <sprite position={body.position} scale={[sx * 12, sy * 12, 1]} material={glass.corona} />}
    <mesh ref={ringRef} position={body.position} visible={false} material={ring}>
      <torusGeometry args={[1, 0.02, 6, 64]} />
    </mesh>
  </>
}

type GlassUniforms = { tint: { value: Color }; glowLevel: { value: number }; rimLevel: { value: number }; pointLevel: { value: number } }
function lightGlass(glass: GlassUniforms, [red, green, blue]: readonly number[], glow: number, rim: number, point: number) {
  glass.tint.value.setRGB(red, green, blue)
  glass.glowLevel.value = glow
  glass.rimLevel.value = rim
  glass.pointLevel.value = point
}

function NebulaEventTorrent({ events, tier }: { events: readonly NebulaMemoryEvent[]; tier: NebulaHardwareTier }) {
  const meshRef = useRef<InstancedMesh>(null)
  // One camera-facing diffraction pattern per revision, in its event hue.
  const material = useMemo(() => {
    const next = new MeshBasicNodeMaterial({ transparent: true, depthWrite: false, blending: AdditiveBlending })
    next.positionNode = modelWorldMatrixInverse.mul(cameraWorldMatrix).mul(vec4(positionLocal, 0)).xyz
    const p = uv().sub(0.5).abs()
    const distance = p.length()
    const core = distance.mul(-65).exp()
    const rays = p.x.mul(-10).sub(p.y.mul(360)).exp().add(p.y.mul(-19).sub(p.x.mul(420)).exp())
    next.colorNode = vec3(core.mul(4).add(rays.mul(0.8)).add(distance.mul(-10).exp().mul(0.045)))
    return next
  }, [])
  useEffect(() => () => material.dispose(), [material])
  useLayoutEffect(() => {
    const mesh = meshRef.current
    if (mesh === null) return
    const matrix = new Matrix4()
    events.forEach((event, index) => {
      matrix.makeTranslation(...event.position)
      mesh.setMatrixAt(index, matrix)
      mesh.setColorAt(index, new Color(...event.color).convertSRGBToLinear().multiplyScalar(5))
    })
    mesh.instanceMatrix.needsUpdate = true
    if (mesh.instanceColor !== null) mesh.instanceColor.needsUpdate = true
  }, [events])
  return <instancedMesh
    ref={meshRef}
    name="memory-event-current"
    renderOrder={3}
    args={[undefined, undefined, events.length]}
  >
    <planeGeometry args={tier === 'full' ? [0.52, 0.52] : [0.36, 0.36]} />
    <primitive object={material} attach="material" />
  </instancedMesh>
}

function NebulaFilaments({ filaments, ghosts, tier }: {
  filaments: readonly NebulaFilament[]; ghosts: readonly NebulaBody[]; tier: NebulaHardwareTier
}) {
  const geometryKey = JSON.stringify([filaments, ghosts.map((body) => body.position)])
  const geometry = useMemo(() => {
    const [links, targets] = JSON.parse(geometryKey) as [NebulaFilament[], [number, number, number][]]
    const next = new BufferGeometry()
    const positions: number[] = [], colors: number[] = []
    const strands = tier === 'full' ? Math.max(1, Math.min(12, Math.floor(1200 / links.length))) : 1
    const samples = tier === 'full' ? Math.min(12000, Math.floor(320000 / links.length)) : 0
    const veil = pointGeometry(samples * links.length)
    let particle = 0
    for (const filament of links) {
      const from = new Vector3(...filament.from), to = new Vector3(...filament.to)
      const midpoint = from.clone().lerp(to, 0.5)
      // Bow the real relationship away from the palace centre, keeping both measured endpoints exact.
      const outward = new Vector3(midpoint.x, midpoint.y, 0)
      const length = from.distanceTo(to)
      const bend = new Vector3(to.y - from.y, from.x - to.x, 0).normalize()
      if (bend.dot(outward) < 0) bend.negate()
      const working = targets.some((point) => new Vector3(...point).equals(from) || new Vector3(...point).equals(to))
      // Each edge is a bundle of silk, tightly gathered at both memories.
      const hue = new Color(...filament.color).convertSRGBToLinear()
      const span = Math.min(2, length)
      // Sample a folded veil around this edge. The same endpoints and
      // low-discrepancy sequence give exactly the same grain on replay.
      for (let i = 1; i <= samples; i++) {
        const t = (i * 0.754877666) % 1
        const v = (i * 0.569840291) % 1
        const phase = 2 * Math.PI * (t + v) + length
        const swell = Math.sin(Math.PI * t) * span
        const spread = 0.42 * Math.sin(phase) + Math.sin(phase * 2.3 + t * 9) * 0.12
        const grain = Math.sin(i * 123.456)
        const offset = swell * (0.18 + spread + grain ** 7 * 0.13)
        veil.attributes.position.setXYZ(particle, from.x + (to.x - from.x) * t + bend.x * offset,
          from.y + (to.y - from.y) * t + bend.y * offset,
          from.z + (to.z - from.z) * t + swell * (0.45 * Math.cos(phase) - 0.18 + grain * 0.06))
        const energy = (0.08 + 1.35 * v ** 6) * (1.1 - Math.abs(grain)) * Math.min(1, length)
        const ember = Math.pow(Math.abs(2 * t - 1), 2)
        veil.attributes.color.setXYZ(particle, (hue.r + ember * 3.2) * energy, (hue.g + ember * 0.58) * energy, hue.b * (1 - ember) * energy)
        particle++
      }
      for (let strand = 0; strand < strands; strand++) {
        const phase = strand * 2.4
        const arch = span * (0.14 + 0.44 * Math.sin(phase))
        const control = midpoint.clone().addScaledVector(bend, arch)
        control.z -= Math.min(1, length) * (0.3 + 0.4 * Math.cos(phase))
        const points = new CatmullRomCurve3([from, control, to]).getPoints(tier === 'full' ? 48 : 12)
        for (let step = 0; step < points.length; step++) {
          const t = step / (points.length - 1)
          const color = working ? new Color('#8d50f5').lerp(new Color('#ff5957'), t) : hue.clone()
          color.multiplyScalar((strand ? 0.16 : 1.25) * (1.6 - Math.sin(t * Math.PI)))
          for (let copy = 0; copy < (t === 0 || t === 1 ? 1 : 2); copy++) {
            positions.push(...points[step].toArray())
            colors.push(color.r, color.g, color.b)
          }
        }
      }
    }
    next.setAttribute('position', new Float32BufferAttribute(positions, 3))
    next.setAttribute('color', new Float32BufferAttribute(colors, 3))
    return { next, veil }
  }, [geometryKey, tier])
  const material = useMemo(() => new LineBasicMaterial({ transparent: true, blending: AdditiveBlending, depthWrite: false, vertexColors: true, toneMapped: false }), [])
  useEffect(() => () => { geometry.next.dispose(); geometry.veil.dispose() }, [geometry])
  useEffect(() => () => material.dispose(), [material])
  return <group key={geometry.next.uuid}>
    <lineSegments name="memory-relationships" geometry={geometry.next} material={material} />
    {tier === 'full' && <points geometry={geometry.veil}>
      <pointsMaterial size={1} sizeAttenuation={false} transparent blending={AdditiveBlending} depthWrite={false} vertexColors />
    </points>}
  </group>
}

function NebulaCreatureCluster({ family, tier }: { family: NebulaCreatureFamily; tier: NebulaHardwareTier }) {
  const [x, y, z] = family.center
  const { stipple_count: stippleCount, phase } = family
  const [red, green, blue] = family.color
  const memberCount = family.memory_ids.length
  const geometry = useMemo(() => {
    const count = tier === 'full' ? Math.min(24000, stippleCount * 48) : stippleCount
    const cloud = pointGeometry(count)
    const radius = 0.53 + Math.sqrt(memberCount) * 0.25
    for (let index = 0; index < count; index += 1) {
      const latitude = 1 - ((index + 0.5) / count) * 2
      const ring = Math.sqrt(Math.max(0, 1 - latitude * latitude))
      const theta = phase + index * 2.399963229728653
      const wave = Math.sin(theta * 3 + 6 * latitude + Math.cos(theta * 5 - latitude * 4))
      const distance = radius * (1 + wave * 0.18 + 0.36 * Math.cos(index * 37.2))
      const light = (0.04 + 0.72 * Math.pow(Math.abs(wave), 12)) * (1 + Math.sin(index * 42.1))
      cloud.attributes.position.setXYZ(index,
        x + Math.cos(theta) * ring * distance * 1.32,
        y + latitude * distance * 0.62,
        z + Math.sin(theta) * ring * distance * 0.66,
      )
      cloud.attributes.color.setXYZ(index, red * light, green * light, blue * light)
    }
    return cloud
  }, [x, y, z, stippleCount, phase, memberCount, tier, red, green, blue])
  useEffect(() => () => geometry.dispose(), [geometry])
  return <points key={geometry.uuid} name={`memory-family-${family.id}`} geometry={geometry}>
    <pointsMaterial size={1} sizeAttenuation={false} transparent blending={AdditiveBlending} depthWrite={false} vertexColors />
  </points>
}

function pointGeometry(count: number) {
  const geometry = new BufferGeometry()
  geometry.setAttribute('position', new BufferAttribute(new Float32Array(count * 3), 3))
  geometry.setAttribute('color', new BufferAttribute(new Float32Array(count * 3), 3))
  return geometry
}

function FpsMeter({ reportFps }: { reportFps: (fps: number) => void }) {
  const frames = useRef(0)
  const sampleSeconds = useRef(0)
  useEffect(() => () => reportFps(0), [reportFps])
  useFrame((_state, delta) => {
    frames.current += 1
    sampleSeconds.current += delta
    if (sampleSeconds.current < 1) return
    reportFps(Math.round(frames.current / sampleSeconds.current))
    frames.current = 0
    sampleSeconds.current = 0
  })
  return null
}

function rgbCss(color: readonly [number, number, number]): string {
  return `rgb(${color.map((channel) => Math.round(channel * 255)).join(' ')})`
}
