import { useFrame, useThree } from '@react-three/fiber'
import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import {
  AdditiveBlending, CatmullRomCurve3, CanvasTexture, Color, DoubleSide, Group, InstancedMesh, LatheGeometry,
  Matrix4, Quaternion, SphereGeometry, TubeGeometry, Vector2, Vector3,
} from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { ChromeEnvironment } from './ChromeEnvironment'
import { identitySeed, parentPath, type Chamber, type DetailTier, type Point3, type WorkAgent, type WorkProject } from './visualization'
import type { FarmChamber } from './farmLayout'
import { bloom, cell, conduit, membrane, shadow, shell, spill } from './farmMaterials'

const TILT = -.96
const BASIN_PROFILE = [[0, 0], [.6, 0], [.74, .02], [.82, .08], [.87, .22], [.91, .29], [.95, .32],
  [.99, .31], [1.02, .27], [1.04, .18], [1.02, .02], [.96, -.1], [.84, -.18], [.6, -.22], [0, -.22]]
  .map(([x, y]) => new Vector2(x, y))
const TOUCH_HALF_LIFE_S = 600
const recency = (asOf: number, touched: number) => Math.pow(.5, Math.max(0, asOf - touched) / 1000 / TOUCH_HALF_LIFE_S)

type Cell = { path: string; position: Point3; size: number }

export function Farm({ project, chambers: layout, agents, selectedId, selectedPath, tier, asOf, pick, pickPath, expand }: {
  project: WorkProject; agents: WorkAgent[]; selectedId: string | null; tier: DetailTier
  chambers: FarmChamber[]; expand: (path: string) => void
  selectedPath: string | null; asOf: string
  pick: (agent: WorkAgent) => void; pickPath: (path: string) => void
}) {
  const full = tier === 'full'
  const limbs = useAntLimbs(full)
  const aspect = useThree(({ size }) => size.width / size.height)
  // Leave space for the joins on wide canvases without stretching the chambers.
  const spread = Math.min(1.3, Math.max(1, aspect * .82))
  const chambers = useMemo(() => layout.map((c) => ({ ...c,
    position: [c.position[0] * spread, c.position[1], c.position[2]] as Point3 })), [layout, spread])
  const byPath = useMemo(() => new Map(chambers.map((chamber) => [chamber.path, chamber])), [chambers])
  const cells = useMemo(() => chambers.flatMap((chamber) => {
    const count = chamber.files.length, floor = chamber.radius * 0.62
    const room = Math.sqrt(Math.PI * floor * floor / Math.max(1, count)) * 0.72
    return chamber.files.map((file, i): Cell => {
      const angle = i * 2.399963, r = Math.sqrt((i + 0.5) / Math.max(1, count)) * floor
      // Cell size follows the file's bytes (log scale), never larger than its share of the floor.
      const size = Math.min(room, 0.1 + 0.06 * Math.log10(1 + file.bytes))
      return { path: `${project.root}/${file.path}`, size,
        position: [chamber.position[0] + Math.cos(angle) * r, chamber.position[1] + Math.sin(angle) * r, chamber.position[2] + 0.015 + size / 2] }
    })
  }), [chambers, project.root])
  const lastTouch = useMemo(() => {
    const touches = new Map<string, number>()
    for (const agent of agents) for (const file of agent.touched_files ?? []) {
      const time = Date.parse(file.ts)
      if (time > (touches.get(file.path) ?? 0)) touches.set(file.path, time)
    }
    return touches
  }, [agents])
  const inside = (agent: WorkAgent) => agent.location === project.root || agent.location.startsWith(`${project.root}/`)
  const resident = agents.filter(inside).sort((a, b) => a.id.localeCompare(b.id))
  return <>
    <ChromeEnvironment />
    <group rotation={[TILT, 0, 0]}>
      <Basins chambers={chambers} full={full} lastTouch={lastTouch} asOf={Date.parse(asOf)} selectedPath={selectedPath} root={project.root} pickPath={(path) => {
        pickPath(path)
        const chamber = byPath.get(path) as FarmChamber
        if (chamber.hiddenFiles || chamber.hiddenFolders) expand(path)
      }} />
      {chambers.filter((chamber) => chamber.hiddenFiles || chamber.hiddenFolders).map((chamber) =>
        <CollapsedCount key={chamber.path} chamber={chamber} expand={() => expand(chamber.path)} />)}
      <Links chambers={chambers} byPath={byPath} full={full} />
      <Cells cells={cells} lastTouch={lastTouch} asOf={Date.parse(asOf)} selectedPath={selectedPath} full={full}
        pickPath={(path) => pickPath(path.slice(project.root.length + 1))} />
      {resident.map((agent) => {
        let relative = agent.location === project.root ? '.' : agent.location.slice(project.root.length + 1)
        while (relative !== '.' && !byPath.has(relative)) relative = parentPath(relative)
        const peers = resident.filter((peer) => peer.location === agent.location)
        return byPath.has(relative) && <Ant key={agent.id} agent={agent} chamber={relative} byPath={byPath} limbs={limbs}
          slot={peers.indexOf(agent)} selected={selectedId === agent.id} full={full} pick={() => pick(agent)} />
      })}
    </group>
  </>
}

function CollapsedCount({ chamber, expand }: { chamber: FarmChamber; expand: () => void }) {
  const texture = useMemo(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 512; canvas.height = 96
    const context = canvas.getContext('2d')!
    context.fillStyle = '#101827'; context.fillRect(0, 0, 512, 96)
    context.fillStyle = '#ffffff'; context.font = '28px sans-serif'; context.textAlign = 'center'
    context.fillText(chamber.path.split('/').at(-1)!, 256, 34)
    context.fillText(`${chamber.hiddenFiles} files · ${chamber.hiddenFolders} folders`, 256, 74)
    return new CanvasTexture(canvas)
  }, [chamber.path, chamber.hiddenFiles, chamber.hiddenFolders])
  useEffect(() => () => texture.dispose(), [texture])
  return <sprite position={[chamber.position[0], chamber.position[1], chamber.position[2] + 1.3]} scale={[3.2, 0.6, 1]}
    onClick={(event) => { event.stopPropagation(); expand() }}>
    <spriteMaterial map={texture} depthTest={false} />
  </sprite>
}

function Basins({ chambers, full, lastTouch, asOf, selectedPath, root, pickPath }: {
  chambers: Chamber[]; full: boolean; selectedPath: string | null; root: string; pickPath: (path: string) => void
  lastTouch: Map<string, number>; asOf: number
}) {
  const walls = useRef<InstancedMesh>(null), halos = useRef<InstancedMesh>(null)
  const geometry = useMemo(() => {
    const wall = new LatheGeometry(BASIN_PROFILE, full ? 128 : 32).rotateX(Math.PI / 2)
    const p = wall.attributes.position
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i), y = p.getY(i), a = Math.atan2(y, x)
      const ripple = 1 + .055 * Math.sin(3 * a) + .035 * Math.cos(5 * a) + .012 * Math.sin(9 * a)
      p.setXYZ(i, x * ripple, y * ripple, p.getZ(i) * (1 + .12 * Math.sin(4 * a)))
    }
    wall.computeVertexNormals()
    return wall
  }, [full])
  useEffect(() => () => geometry.dispose(), [geometry])
  useLayoutEffect(() => {
    const matrix = new Matrix4(), rotation = new Quaternion(), color = new Color()
    chambers.forEach((chamber, index) => {
      const seed = identitySeed(chamber.path), r = chamber.radius
      rotation.setFromAxisAngle(new Vector3(0, 0, 1), seed * Math.PI * 2)
      matrix.compose(new Vector3(...chamber.position), rotation,
        new Vector3(r * (1 + (seed - 0.5) * 0.16), r * (1 - (seed - 0.5) * 0.16), 1.2))
      const selected = selectedPath === `${root}${chamber.path === '.' ? '' : `/${chamber.path}`}`
      // Spill the most recently touched cell's warm light onto its own bowl.
      const latest = Math.max(0, ...chamber.files.map((file) => lastTouch.get(`${root}/${file.path}`) ?? 0))
      color.setRGB(selected ? 1.3 : chamber.beneath === 0 ? .32 : 1, selected ? 1 : 0, latest ? recency(asOf, latest) : 0)
      for (const mesh of [walls, halos]) {
        mesh.current?.setMatrixAt(index, matrix)
        mesh.current?.setColorAt(index, color)
      }
    })
    for (const mesh of [walls, halos]) {
      if (!mesh.current) continue
      mesh.current.instanceMatrix.needsUpdate = true
      if (mesh.current.instanceColor) mesh.current.instanceColor.needsUpdate = true
      mesh.current.computeBoundingSphere()
    }
  }, [chambers, geometry, lastTouch, asOf, selectedPath, root])
  const click = (event: { stopPropagation: () => void; instanceId?: number }) => {
    if (event.instanceId === undefined) return
    event.stopPropagation()
    pickPath(chambers[event.instanceId].path)
  }
  return <>
    <instancedMesh key={chambers.length} ref={walls} args={[geometry, undefined, chambers.length]} onClick={click}>
      <shaderMaterial key={String(full)} {...membrane} defines={full ? { FINE: 1 } : {}} side={DoubleSide} />
    </instancedMesh>
    {full && <instancedMesh ref={halos} args={[undefined, undefined, chambers.length]} position={[0, 0, -.45]}>
      <planeGeometry args={[6, 6]} />
      <shaderMaterial {...spill} transparent blending={AdditiveBlending} depthWrite={false} />
    </instancedMesh>}
  </>
}

function Links({ chambers, byPath, full }: { chambers: Chamber[]; byPath: Map<string, Chamber>; full: boolean }) {
  const geometry = useMemo(() => {
    const tubes = chambers.flatMap((chamber) => {
      const parent = chamber.parent === null ? undefined : byPath.get(chamber.parent)
      if (!parent) return []
      const from = new Vector3(...parent.position), to = new Vector3(...chamber.position)
      const direction = to.clone().sub(from).setZ(0).normalize()
      const start = from.clone().addScaledVector(direction, parent.radius * .72).setZ(from.z - .14)
      const end = to.clone().addScaledVector(direction, -chamber.radius * .72).setZ(to.z - .14)
      const middle = start.clone().lerp(end, 0.5).setZ((start.z + end.z) / 2 + .17)
      // Link width follows the files beneath the child folder (log scale).
      const radius = 0.09 + 0.04 * Math.log2(1 + chamber.beneath)
      // Limbs flare where they meet a rim, like the plate's liquid joins.
      const length = full ? 32 : 12, sides = full ? 12 : 6, curve = new CatmullRomCurve3([start, middle, end])
      const tube = new TubeGeometry(curve, length, radius, sides, false), position = tube.attributes.position
      for (let ring = 0; ring <= length; ring++) {
        const t = ring / length, center = curve.getPointAt(t), flare = 1 + .85 * Math.pow(Math.abs(2 * t - 1), 3)
        for (let side = 0; side <= sides; side++) {
          const index = ring * (sides + 1) + side
          const point = new Vector3().fromBufferAttribute(position, index).sub(center)
          point.z *= .58
          point.multiplyScalar(flare * Math.min(1, 4 * t, 4 * (1 - t))).add(center)
          position.setXYZ(index, point.x, point.y, point.z)
        }
      }
      tube.computeVertexNormals()
      return [tube]
    })
    const merged = tubes.length ? mergeGeometries(tubes) : null
    tubes.forEach((tube) => tube.dispose())
    return merged
  }, [chambers, byPath, full])
  useEffect(() => () => geometry?.dispose(), [geometry])
  return geometry && <mesh geometry={geometry}>
    <shaderMaterial {...conduit} />
  </mesh>
}

function Cells({ cells, lastTouch, asOf, selectedPath, full, pickPath }: {
  cells: Cell[]; lastTouch: Map<string, number>; asOf: number; selectedPath: string | null; full: boolean
  pickPath: (path: string) => void
}) {
  const glass = useRef<InstancedMesh>(null), glow = useRef<InstancedMesh>(null)
  const seen = useRef(new Map<string, number>()), flashes = useRef(new Map<string, number>())
  const invalidate = useThree((state) => state.invalidate)
  const sphere = useMemo(() => new SphereGeometry(.5, full ? 16 : 8, full ? 10 : 5), [full])
  useEffect(() => () => sphere.dispose(), [sphere])
  const brightness = (index: number, now: number) => {
    const cell = cells[index], touched = lastTouch.get(cell.path)
    if (touched === undefined) return 0
    // A touched file glows, brighter the more recent the touch; a new touch flashes as it arrives.
    const flash = flashes.current.get(cell.path)
    return 0.6 + 1.4 * recency(asOf, touched) + (flash === undefined ? 0 : 2.6 * Math.max(0, 1 - (now - flash) / 1600))
  }
  const paint = (now: number) => {
    const color = new Color()
    cells.forEach((cell, index) => {
      const light = brightness(index, now)
      glow.current?.setColorAt(index, selectedPath === cell.path ? color.setRGB(3, 3, 3) : color.setRGB(1.34, .36, .048).multiplyScalar(light))
    })
    if (glow.current?.instanceColor) glow.current.instanceColor.needsUpdate = true
  }
  useLayoutEffect(() => {
    const matrix = new Matrix4(), now = performance.now()
    cells.forEach((cell, index) => {
      matrix.makeScale(cell.size, cell.size, cell.size).setPosition(...cell.position)
      glass.current?.setMatrixAt(index, matrix)
      glow.current?.setMatrixAt(index, matrix)
      const touched = lastTouch.get(cell.path)
      const previous = seen.current.get(cell.path)
      if (touched !== undefined && previous !== undefined && touched > previous) flashes.current.set(cell.path, now)
      if (touched !== undefined) seen.current.set(cell.path, touched)
      else if (!seen.current.has(cell.path)) seen.current.set(cell.path, 0)
    })
    for (const mesh of [glass, glow]) {
      if (!mesh.current) continue
      mesh.current.instanceMatrix.needsUpdate = true
      mesh.current.computeBoundingSphere()
    }
    paint(now)
    // The scene renders on demand: a repaint or a new flash asks for frames.
    invalidate()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cells, lastTouch, asOf, selectedPath, full])
  useFrame(({ invalidate }) => {
    if (!flashes.current.size) return
    const now = performance.now()
    for (const [path, start] of flashes.current) if (now - start > 1600) flashes.current.delete(path)
    paint(now)
    invalidate()
  })
  return <>
    <instancedMesh key={`glass:${cells.length}`} ref={glass} args={[sphere, undefined, cells.length]}
      onClick={(event) => { if (event.instanceId !== undefined) { event.stopPropagation(); pickPath(cells[event.instanceId].path) } }}>
      <shaderMaterial {...cell} />
    </instancedMesh>
    <instancedMesh key={`glow:${cells.length}`} ref={glow} args={[undefined, undefined, cells.length]} renderOrder={2}>
      <planeGeometry />
      <shaderMaterial {...bloom} transparent blending={AdditiveBlending} depthWrite={false} />
    </instancedMesh>
  </>
}

/** Route along the folder tree: up from one chamber to the common ancestor, then down to the other. */
function route(from: string, to: string, byPath: Map<string, Chamber>): Chamber[] {
  const chain = (path: string) => {
    const out: string[] = []
    for (let at: string | null = path; at !== null && byPath.has(at); at = byPath.get(at)!.parent) out.push(at)
    return out
  }
  const up = chain(from), down = chain(to)
  const common = up.find((path) => down.includes(path)) ?? '.'
  return [...up.slice(0, up.indexOf(common) + 1), ...down.slice(0, down.indexOf(common)).reverse()]
    .map((path) => byPath.get(path)!).filter(Boolean)
}

function useAntLimbs(full: boolean) {
  const limbs = useMemo(() => {
    const limb = (points: Point3[], radius: number) => {
      const curve = new CatmullRomCurve3(points.map((point) => new Vector3(...point)))
      const steps = full ? 16 : 5, sides = full ? 6 : 3
      const tube = new TubeGeometry(curve, steps, radius, sides)
      const p = tube.attributes.position
      for (let i = 0; i < p.count; i++) {
        const t = Math.floor(i / (sides + 1)) / steps
        const point = new Vector3().fromBufferAttribute(p, i).lerp(curve.getPointAt(t), t * t * .76)
        p.setXYZ(i, point.x, point.y, point.z)
      }
      return tube
    }
    const feet = [-1, 0, 1].map((i) => {
      const side = i ? 1 : -1
      return limb([[.035 + .04 * i, .02 * side, .065], [.04 + .092 * i, .1 * side, .105],
        [.025 + .14 * i, .14 * side, .01], [.012 + .185 * i, (.19 - .025 * Math.abs(i)) * side, -.045]], .011)
    })
    const tripod = mergeGeometries(feet)
    feet.forEach((tube) => tube.dispose())
    const antenna = limb([[.19, .025, .09], [.24, .06, .14], [.3, .13, .11]], .007)
    return { tripod, antenna }
  }, [full])
  useEffect(() => () => { limbs.tripod.dispose(); limbs.antenna.dispose() }, [limbs])
  return limbs
}

function Ant({ agent, chamber, byPath, slot, selected, full, limbs, pick }: {
  agent: WorkAgent; chamber: string; byPath: Map<string, Chamber>; slot: number; selected: boolean
  full: boolean; limbs: ReturnType<typeof useAntLimbs>; pick: () => void
}) {
  const group = useRef<Group>(null), legs = useRef<Group>(null)
  const walk = useRef<{ curve: CatmullRomCurve3; start: number; duration: number } | null>(null)
  const at = useRef<string | null>(null)
  const invalidate = useThree((state) => state.invalidate)
  const home = byPath.get(chamber)!
  const angle = identitySeed(agent.id) * Math.PI * 2 + slot * 2.4
  const rest = new Vector3(home.position[0] + Math.cos(angle) * home.radius * .7,
    home.position[1] + Math.sin(angle) * home.radius * .7, home.position[2] + .47)
  const [rx, ry, rz] = rest.toArray()
  useLayoutEffect(() => {
    const node = group.current
    if (!node) return
    const target = new Vector3(rx, ry, rz)
    // The ant walks the links only when its recorded location (WHERE) changes; otherwise it rests.
    if (at.current !== null && at.current !== chamber && byPath.has(at.current)) {
      const stops = route(at.current, chamber, byPath).map((stop) => new Vector3(stop.position[0], stop.position[1], stop.position[2] + 0.45))
      const curve = new CatmullRomCurve3([node.position.clone(), ...stops, target])
      walk.current = { curve, start: performance.now(), duration: Math.max(1600, (stops.length - 1) * 900) }
    } else if (walk.current === null) {
      node.position.copy(target)
      node.rotation.set(0, 0, angle + Math.PI / 2)
    }
    at.current = chamber
    invalidate()
  }, [chamber, rx, ry, rz, byPath, angle, invalidate])
  useFrame(({ invalidate }) => {
    const node = group.current, moving = walk.current
    if (!node || !moving) return
    const t = Math.min(1, (performance.now() - moving.start) / moving.duration)
    const eased = t * t * (3 - 2 * t)
    node.position.copy(moving.curve.getPoint(eased))
    const tangent = moving.curve.getTangent(eased)
    node.rotation.set(0, 0, Math.atan2(tangent.y, tangent.x))
    // Alternating tripods, with the feet planted at either end of a walk.
    const stride = Math.sin(t * moving.duration / 45) * Math.min(1, (1 - t) * 12, t * 12)
    legs.current?.children.forEach((tripod, i) => {
      tripod.position.x = (i ? stride : -stride) * .045
      tripod.position.z = Math.max(0, i ? stride : -stride) * .025
    })
    if (t >= 1) walk.current = null
    invalidate()
  })
  const segments = full ? 24 : 10
  return <group ref={group} scale={selected ? 4 : 3.05} onClick={(event) => { event.stopPropagation(); pick() }}>
    {full && <mesh position={[0, 0, -.025]} raycast={() => {}} renderOrder={3}>
      <planeGeometry args={[.68, .32]} />
      <shaderMaterial {...shadow} transparent depthWrite={false} />
    </mesh>}
    <mesh position={[.16, 0, .075]} scale={[1, .95, .85]}><sphereGeometry args={[.07, segments, segments / 2]} />
      <meshPhysicalMaterial color="#153297" metalness={.65} roughness={.19} clearcoat={1} /></mesh>
    <mesh position={[.035, 0, .065]} scale={[1.35, .88, .88]}><sphereGeometry args={[.06, segments, segments / 2]} />
      <meshPhysicalMaterial color="#2556db" metalness={.58} roughness={.16} clearcoat={1} /></mesh>
    <mesh position={[-.133, 0, .09]} scale={[1.32, 1, .95]}><sphereGeometry args={[.085, segments, segments / 2]} />
      <shaderMaterial key={String(selected)} {...shell} defines={selected ? { SELECTED: 1 } : {}} />
    </mesh>
    {full && [-1, 1].map((side) => <mesh key={side} position={[.187, side * .048, .104]}>
      <sphereGeometry args={[.019, 10, 6]} /><meshStandardMaterial color="#030509" metalness={.8} roughness={.15} />
    </mesh>)}
    <group ref={legs}>
      {[-1, 1].map((side) => <mesh key={side} scale={[1, side, 1]} geometry={limbs.tripod}>
        <meshStandardMaterial color="#f9bd75" metalness={.93} roughness={.19} emissive="#6f2a07" />
      </mesh>)}
    </group>
    {[-1, 1].map((side) => <mesh key={side} scale={[1, side, 1]} geometry={limbs.antenna}>
      <meshStandardMaterial color="#f9bd75" metalness={.65} roughness={.22} emissive="#a94812" />
    </mesh>)}
  </group>
}
