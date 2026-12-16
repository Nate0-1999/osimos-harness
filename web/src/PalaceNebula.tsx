import { Canvas, useFrame, useThree, type GLProps } from '@react-three/fiber'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import {
  BufferGeometry,
  BufferAttribute,
  AdditiveBlending,
  CatmullRomCurve3,
  Color,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  InstancedMesh,
  LineBasicMaterial,
  Matrix4,
  PerspectiveCamera,
  Mesh,
  PointsMaterial,
  REVISION,
  TubeGeometry,
  Vector3,
} from 'three'
import { color as tslColor, mx_fractal_noise_float, normalView, pass, positionLocal, positionViewDirection, uniform, uv, vec3 } from 'three/tsl'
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
        onSelect={(id) => selection.select({ kind: 'memory', id, as_of: selected?.as_of ?? null })}
      />}
      <div className="palace-nebula__readouts" aria-label="Attuned Palace readouts">
        <article><span>Constellation</span><strong>{bodies.length} bodies</strong><small>{filaments.length} real filaments</small></article>
        <article><span>Memory current</span><strong>{memoryEvents.length} events</strong><small>{latestEvent === undefined ? 'Save or edit a memory to record an event.' : `${latestEvent.event_class} · ${latestEvent.memory_label}`}</small></article>
        <article><span>Creature</span><strong>{families.length} families</strong><small>{splitCount} splits · {mergeCount} merges</small></article>
        <article aria-label="Curator progress"><span>Curator progress</span><strong>{ghosts.length} targets</strong><small>{curatorProgress ? `${curatorProgress.phase} · ${new Date(curatorProgress.ts).toLocaleTimeString()}` : 'A curator pass records its progress here.'}</small></article>
        {!selected?.as_of && <article><span>Optimization</span><strong>{load.kind === 'ready' ? load.scorer?.active_version ?? 'Unavailable' : 'Waiting'}</strong><small>{learning === undefined ? 'Learning surface unavailable' : `${learning.eligible_dispositions ?? 0} signals · ${(learning.retrain_runs ?? []).length} runs`}</small></article>}
      </div>
      <div className="palace-nebula__event-key" aria-label="Memory event hues">
        {(Object.keys(NEBULA_EVENT_COLORS) as (keyof typeof NEBULA_EVENT_COLORS)[]).map((eventClass) => (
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
  const camera = useMemo(() => new PerspectiveCamera(34, 1, 0.1, 1000), [])
  // Look across the disk so revision depth separates the crowded centre. Include
  // the near side's perspective magnification when fitting the whole graph.
  const view = useMemo(() => {
    const tilt = -0.98
    const slope = Math.tan(camera.fov * Math.PI / 360) * 0.87
    let upper = 0, lower = 0, halfWidth = 0
    function include([x, y, z]: readonly number[], radius: number) {
      const vertical = y * Math.cos(tilt) - z * Math.sin(tilt)
      const depth = y * Math.sin(tilt) + z * Math.cos(tilt)
      upper = Math.max(upper, vertical + radius + depth * slope)
      lower = Math.max(lower, -vertical + radius + depth * slope)
      halfWidth = Math.max(halfWidth, Math.abs(x) + radius + Math.max(0, depth * slope))
    }
    bodies.forEach(body => include(body.position, body.scale[1]))
    events.forEach(event => include(event.position, 0.035))
    return { tilt: tilt - Math.atan(0.12), offset: (lower - upper) * 0.5,
      distance: Math.max(4.5, (upper + lower) * 0.5) / slope, width: halfWidth / (1.5 * slope) }
  }, [bodies, events, camera])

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
    scene={{ background: new Color('#020510') }}
  >
    <ChromeEnvironment />
    <ambientLight color={new Color(0.1, 0.08, 0.2)} intensity={Math.PI * 0.8} />
    <directionalLight color="#dbe5ee" intensity={tier === 'full' ? 2.1 : 1.45} position={[5, 8, 7]} />
    <group rotation={[view.tilt, 0, 0]} position={[0, view.offset, -view.offset * 0.12]}>
      <NebulaEventTorrent events={events} tier={tier} />
      <NebulaFilaments filaments={filaments} ghosts={ghosts} tier={tier} />
      <CuratorStream route={curatorRoute} resting={ghosts.length === 0} tier={tier} />
      {families.filter((family) => family.stipple_count > 0).map((family) => <NebulaCreatureCluster key={family.id} family={family} tier={tier} />)}
      {bodies.map((body) => <NebulaMemoryBody key={body.id} body={body} arriving={!present.has(body.id)}
        share={mostInjected > 0 ? Math.log2(1 + body.injections) / Math.log2(1 + mostInjected) : 0}
        tier={tier} onSelect={onSelect} />)}
      <CuratorGhost targets={ghosts} route={curatorRoute} tier={tier} />
    </group>
    <CameraControls distance={view.distance} width={view.width} />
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
    post.outputNode = color.add(bloom(color, tier === 'full' ? 0.62 : 0.55, 0.32, 1))
    return post
  }, [gl, scene, camera, tier])
  useEffect(() => () => pipeline.dispose(), [pipeline])
  useFrame(() => { pipeline.render() }, 1)
  return null
}

// Diffraction from the bright rim of a pinned or current memory.
function FocusLight({ body }: { body: NebulaBody }) {
  const flare = useMemo(() => {
    const material = new SpriteNodeMaterial({ blending: AdditiveBlending, transparent: true, depthWrite: false })
    const p = uv().sub(0.5).abs().mul(2)
    const beam = p.x.mul(-150).exp().mul(0.45).add(p.y.mul(-210).exp())
    const radial = p.length().oneMinus().max(0)
    material.colorNode = tslColor('#cfe0ff').mul(beam.mul(radial.pow(3)).mul(6).add(radial.pow(9).mul(0.55)))
    return material
  }, [])
  useEffect(() => () => flare.dispose(), [flare])
  const size = Math.max(2, body.scale[0] * 10)
  return <sprite position={body.position} scale={[size, size, 1]} material={flare} />
}

function NebulaMemoryBody({ body, share, arriving, tier, onSelect }: {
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
  const glow = (0.1 + 0.9 * share) * (0.55 + 0.45 * body.recency_glow) * (focused ? 1.35 : 1)
  const rim = (0.6 + 1.8 * share) * (focused ? 1.6 : 1)
  const point = 1.6 * (1 - share) ** 10
  // FL-138: one material per body for its life; a new axis or count only moves its uniforms. A new material per
  // change recompiled every body's pipeline, so an axis switch dropped the scene to ~6 fps.
  const glass = useMemo(() => {
    // Glass: a dark family-tinted body whose reflections come from the studio environment, strongest at the rim.
    const next = new MeshPhysicalNodeMaterial({ metalness: 0.45, roughness: 0.2, clearcoat: 1, clearcoatRoughness: 0.08, envMapIntensity: 0.22 })
    const facing = normalView.dot(positionViewDirection).abs()
    const tint = uniform(new Color()), glowLevel = uniform(0), rimLevel = uniform(0), pointLevel = uniform(0)
    // Backlight through a marbled shell. Local coordinates keep the veins fixed as the camera turns.
    const light = normalView.dot(vec3(-0.6, 0.76, 0.25)).mul(0.5).add(0.5)
    const veins = tier === 'full'
      ? mx_fractal_noise_float(positionLocal.mul(3.5).add(tint), 4).abs().mul(-8).exp()
      : facing.oneMinus()
    const edge = facing.oneMinus()
    const hue = tint.mul(tint).mul(1.8)
    next.colorNode = hue.mul(0.015)
    next.emissiveNode = hue.mul(veins.mul(2.6).add(0.03).mul(light.pow(4)).mul(glowLevel))
      .add(hue.mul(edge.pow(4).mul(rimLevel).mul(2.8)))
      .add(tslColor('#cfe0ff').mul(edge.pow(7).mul(light.pow(3)).mul(rimLevel).mul(9)))
      .add(hue.mul(facing.pow(8)).mul(pointLevel).mul(5))
    return { material: next, tint, glowLevel, rimLevel, pointLevel }
  }, [tier])
  useLayoutEffect(() => { lightGlass(glass, [red, green, blue], glow, rim, point) }, [glass, red, green, blue, glow, rim, point])
  useEffect(() => () => glass.material.dispose(), [glass])
  const material = glass.material
  return <>
    {tier === 'full' && focused && <FocusLight body={body} />}
    <mesh ref={meshRef} name={body.label} position={body.position} scale={body.scale} material={material}
      onClick={(event) => { event.stopPropagation(); onSelect(body.id) }}>
      <sphereGeometry args={[1, tier === 'full' ? 40 : 20, tier === 'full' ? 28 : 14]} />
    </mesh>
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
  useLayoutEffect(() => {
    const mesh = meshRef.current
    if (mesh === null) return
    const matrix = new Matrix4()
    events.forEach((event, index) => {
      matrix.makeTranslation(...event.position)
      mesh.setMatrixAt(index, matrix)
      mesh.setColorAt(index, new Color(...event.color).convertSRGBToLinear().multiplyScalar(4))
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
    <sphereGeometry args={[tier === 'full' ? 0.035 : 0.028, 6, 4]} />
    <meshBasicMaterial transparent opacity={0.96} depthWrite={false} toneMapped={false} />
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
    for (const filament of links) {
      const from = new Vector3(...filament.from), to = new Vector3(...filament.to)
      const midpoint = from.clone().lerp(to, 0.5)
      // Bend the fibre across the orbit. Both ends still meet their memory exactly.
      const span = from.distanceTo(to)
      const tangent = new Vector3(-midpoint.y, midpoint.x, 0).normalize()
      midpoint.addScaledVector(tangent, span * 0.42)
      midpoint.z -= span * 0.14
      const curve = new CatmullRomCurve3([from, midpoint, to])
      const points = curve.getPoints(tier === 'full' ? 32 : 12)
      const working = targets.some((point) => new Vector3(...point).equals(from) || new Vector3(...point).equals(to))
      for (let index = 1; index < points.length; index++) {
        positions.push(...points[index - 1].toArray(), ...points[index].toArray())
        for (const step of [index - 1, index]) {
          const color = working ? new Color('#8d50f5').lerp(new Color('#ff5957'), step / (points.length - 1))
            : new Color(...filament.color)
          color.multiply(color).multiplyScalar(0.72 + 1.6 * Math.abs(2 * step / (points.length - 1) - 1) ** 3)
          colors.push(color.r, color.g, color.b)
        }
      }
    }
    next.setAttribute('position', new Float32BufferAttribute(positions, 3))
    next.setAttribute('color', new Float32BufferAttribute(colors, 3))
    return next
  }, [geometryKey, tier])
  const material = useMemo(() => new LineBasicMaterial({ transparent: true, opacity: 0.5, vertexColors: true, toneMapped: false, blending: AdditiveBlending, depthWrite: false }), [])
  useEffect(() => () => geometry.dispose(), [geometry])
  useEffect(() => () => material.dispose(), [material])
  return <lineSegments key={geometry.uuid} name="memory-relationships" geometry={geometry} material={material} />
}

function NebulaCreatureCluster({ family, tier }: { family: NebulaCreatureFamily; tier: NebulaHardwareTier }) {
  const [x, y, z] = family.center
  const { stipple_count: stippleCount, phase } = family
  const [red, green, blue] = family.color
  const memberCount = family.memory_ids.length
  const geometry = useMemo(() => {
    // Each family forms one folded veil of stipple around its centroid. The grain is
    // surface texture, separate from the individually coloured revision events.
    const count = tier === 'full' ? stippleCount * 32 : Math.ceil(stippleCount / 2)
    const positions = new Float32Array(count * 3), colors = new Float32Array(count * 3)
    const radius = 0.85 + Math.log2(1 + memberCount)
    const angle = Math.atan2(y, x)
    for (let index = 0; index < count; index += 1) {
      const t = 2 * (index + 0.5) / count - 1
      const theta = phase + index * 2.399963229728653
      const fold = Math.sin(theta * 3 + 8 * t + phase) + 0.4 * Math.cos(theta * 5 - 10 * t)
      const grain = (index * 0.754877666) % 1
      const width = (0.28 + fold * 0.11) * (1 + grain ** 8 * 1.6)
      const along = radius * t
      const across = radius * (Math.cos(theta) * width - t * t * 0.72 + 0.13 * Math.sin(5 * t + phase))
      positions.set([x + along * Math.cos(angle) - across * Math.sin(angle),
        y + along * Math.sin(angle) + across * Math.cos(angle),
        z + radius * Math.sin(theta) * width], index * 3)
      const flux = (0.1 + 2.4 * Math.cos(3 * theta + t * 5) ** 14 + grain ** 32) * (1 - t ** 4) * (tier === 'full' ? 0.19 : 1)
      colors.set([flux * (red ** 2 + 0.05), flux * (green ** 2 + 0.07), flux * (blue ** 2 + 0.14)], index * 3)
    }
    return new BufferGeometry().setAttribute('position', new BufferAttribute(positions, 3))
      .setAttribute('color', new BufferAttribute(colors, 3))
  }, [x, y, z, stippleCount, phase, memberCount, tier, red, green, blue])
  const material = useMemo(() => new PointsMaterial({ size: 1, sizeAttenuation: false, transparent: true, blending: AdditiveBlending, depthWrite: false, vertexColors: true }), [])
  useEffect(() => () => geometry.dispose(), [geometry])
  useEffect(() => () => material.dispose(), [material])
  return <>
    <points key={geometry.uuid} name={`memory-family-${family.id}`} geometry={geometry} material={material} />
    {tier === 'full' && <FamilyHaze family={family} />}
  </>
}

function FamilyHaze({ family }: { family: NebulaCreatureFamily }) {
  const [x, y, z] = family.center
  const [r, g, b] = family.color
  const diameter = 3.6 * Math.log2(1 + family.memory_ids.length)
  const material = useMemo(() => {
    const haze = new MeshBasicNodeMaterial({ transparent: true, blending: AdditiveBlending, depthWrite: false, side: DoubleSide })
    const p = positionLocal.mul(2)
    const density = p.length().oneMinus().max(0).pow(1.7)
    const curl = mx_fractal_noise_float(p.mul(3).add(family.phase), 3)
    const mist = mx_fractal_noise_float(vec3(p.x, p.y.add(p.x.mul(p.x)).add(curl.mul(0.23)), family.phase).mul(6), 5)
    const light = tslColor(new Color(r * r, g * g, b * b)).mix(tslColor('#366cff'), 0.48)
    haze.colorNode = light.mul(mist.add(0.48).max(0).pow(2)).mul(density).mul(0.25)
    return haze
  }, [r, g, b, family.phase])
  useEffect(() => () => material.dispose(), [material])
  return <mesh material={material} position={[x, y, z - 1]} rotation-z={Math.atan2(y, x)} scale={[diameter, diameter * 0.66, 1]}>
    <planeGeometry />
  </mesh>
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
