import { useFrame, useThree } from '@react-three/fiber'
import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import {
  AdditiveBlending, BufferGeometry, CanvasTexture, CatmullRomCurve3, Color, DoubleSide, Float32BufferAttribute, Group, IcosahedronGeometry, InstancedMesh, LatheGeometry,
  Matrix4, PlaneGeometry, Quaternion, Sprite, SRGBColorSpace, TorusGeometry, TubeGeometry, Vector2, Vector3,
} from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { ChromeEnvironment } from './ChromeEnvironment'
import { FramedPlane } from './VisualizationScene'
import { identitySeed, parentPath, type Chamber, type DetailTier, type Point3, type WorkAgent, type WorkProject } from './visualization'
import type { FarmChamber } from './farmLayout'

// The plate's farm: liquid-glass basins with chrome rims on a tilted ground, linked by glass limbs.
const TILT = -0.94
const BASIN_PROFILE = [[0.55, 0], [0.78, 0.03], [0.91, 0.14], [0.98, 0.26], [1, 0.3],
  [1.03, 0.23], [1, 0.08], [0.9, -0.04], [0.71, -0.14], [0.43, -0.19], [0, -0.2]].map(([x, y]) => new Vector2(x, y))
const TOUCH_HALF_LIFE_S = 600

type Cell = { path: string; position: Point3; size: number }

export function Farm({ project, chambers: layout, agents, selectedId, selectedPath, tier, asOf, pick, pickPath, expand }: {
  project: WorkProject; agents: WorkAgent[]; selectedId: string | null; tier: DetailTier
  chambers: FarmChamber[]; expand: (path: string) => void
  selectedPath: string | null; asOf: string
  pick: (agent: WorkAgent) => void; pickPath: (path: string) => void
}) {
  const full = tier === 'full'
  // Open space along the long axis of a wide viewport without stretching the cells or ants.
  const aspect = useThree(({ size }) => size.width / size.height)
  const chambers = useMemo(() => layout.map((c) => {
    const [x, y, z] = c.position
    return { ...c, position: [x * Math.min(1.65, Math.max(1, aspect)), y * 1.14, z] as Point3 }
  }), [layout, aspect])
  const byPath = useMemo(() => new Map(chambers.map((chamber) => [chamber.path, chamber])), [chambers])
  const cells = useMemo(() => chambers.flatMap((chamber) => {
    const count = chamber.files.length, floor = chamber.radius * 0.62
    const room = Math.sqrt(Math.PI * floor * floor / Math.max(1, count)) * 0.72
    return chamber.files.map((file, i): Cell => {
      const angle = i * 2.399963, r = Math.sqrt((i + 0.5) / Math.max(1, count)) * floor
      // Cell size follows the file's bytes (log scale), never larger than its share of the floor.
      const size = Math.min(room, 0.1 + 0.06 * Math.log10(1 + file.bytes))
      return { path: `${project.root}/${file.path}`, size,
        position: [chamber.position[0] + Math.cos(angle) * r, chamber.position[1] + Math.sin(angle) * r, chamber.position[2] + 0.06 + size / 2] }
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
  const occupants = new Map<string, WorkAgent[]>()
  for (const agent of resident) {
    let path = agent.location === project.root ? '.' : agent.location.slice(project.root.length + 1)
    while (path !== '.' && !byPath.has(path)) path = parentPath(path)
    if (!occupants.has(path)) occupants.set(path, [])
    occupants.get(path)!.push(agent)
  }
  return <>
    <ChromeEnvironment />
    <FramedPlane tilt={TILT} bounds={chambers}>
      <Basins chambers={chambers} full={full} selectedPath={selectedPath} root={project.root} pickPath={(path) => {
        pickPath(path)
        const chamber = byPath.get(path) as FarmChamber
        if (chamber.hiddenFiles || chamber.hiddenFolders) expand(path)
      }} />
      {chambers.filter((chamber) => chamber.hiddenFiles || chamber.hiddenFolders).map((chamber) =>
        <CollapsedCount key={chamber.path} chamber={chamber} expand={() => expand(chamber.path)} />)}
      <Links chambers={chambers} byPath={byPath} full={full} />
      {full && <Stipple chambers={chambers} byPath={byPath} />}
      <Cells cells={cells} lastTouch={lastTouch} asOf={Date.parse(asOf)} selectedPath={selectedPath} full={full}
        pickPath={(path) => pickPath(path.slice(project.root.length + 1))} />
      {Array.from(occupants).flatMap(([path, peers]) => peers.map((agent, slot) =>
        byPath.has(path) && <Ant key={agent.id} agent={agent} chamber={path} byPath={byPath}
          slot={slot} selected={selectedId === agent.id} full={full} pick={() => pick(agent)} />))}
      {full && <Locations chambers={chambers} occupants={occupants} root={project.root} />}
    </FramedPlane>
  </>
}

// Place names in open space beside the occupied chambers. Keep counts, ants and cells clear as the camera moves.
function Locations({ chambers, occupants, root }: {
  chambers: FarmChamber[]; occupants: Map<string, WorkAgent[]>; root: string
}) {
  const group = useRef<Group>(null)
  useFrame(({ camera, size }) => {
    const labels = group.current!
    labels.updateWorldMatrix(true, false)
    const scale = labels.matrixWorld.getMaxScaleOnAxis() * camera.projectionMatrix.elements[5] * size.height / 2
    const bounds = chambers.map(({ position, radius }) => {
      const p = new Vector3(...position).applyMatrix4(labels.matrixWorld).applyMatrix4(camera.matrixWorldInverse)
      const pixels = scale / -p.z
      p.applyMatrix4(camera.projectionMatrix)
      return { x: p.x * size.width / 2, y: p.y * size.height / 2, r: radius * pixels, pixels }
    })
    const used: Vector2[] = [], links: Vector2[] = []
    const projected = new Map(chambers.map((c, i) => [c.path, bounds[i]]))
    chambers.forEach(({ parent }, i) => {
      const from = parent && projected.get(parent), to = bounds[i]
      if (!from) return
      for (const t of [.25, .5, .75]) links.push(new Vector2(from.x, from.y).lerp(new Vector2(to.x, to.y), t))
    })
    for (const label of labels.children) {
      const index = label.userData.index, { x, y, r, pixels } = bounds[index]
      label.visible = false
      if (r < 20 || Math.abs(x) > size.width / 2 || Math.abs(y) > size.height / 2) continue
      const side = x < 0 ? -1 : 1
      for (const [dx, dy] of [[0, 1], [side, 1], [-side, 1], [side, -1], [-side, -1]]) {
        const u = x + dx * (r + 54), v = y + dy * (dx ? r * .85 + 28 : r * 1.24 + 38)
        if (Math.abs(u) + 66 > size.width / 2 || Math.abs(v) + 38 > size.height / 2) continue
        if (bounds.some((b, i) => i !== index && Math.abs(u - b.x) < b.r + 55 && Math.abs(v - b.y) < b.r + 20)) continue
        if (links.some((b) => Math.abs(u - b.x) < 70 && Math.abs(v - b.y) < 42)) continue
        if (used.some((b) => Math.abs(u - b.x) < 128 && Math.abs(v - b.y) < 46)) continue
        used.push(new Vector2(u, v))
        label.visible = true
        label.scale.set(128 / pixels, 44 / pixels, 1)
        label.position.set((Math.round(u) - x) / pixels, (Math.round(v) - y) / pixels, 0).applyQuaternion(camera.quaternion)
          .applyQuaternion(labels.getWorldQuaternion(new Quaternion()).invert()).add(new Vector3(...chambers[index].position))
        break
      }
    }
  })
  return <group ref={group}>{chambers.map((chamber, index) => {
    const agents = occupants.get(chamber.path)
    if (!agents || chamber.hiddenFiles || chamber.hiddenFolders) return null
    return <Location key={chamber.path} index={index} name={agents.length === 1 ? agents[0].label : `${agents.length} agents`}
      path={chamber.path === '.' ? root : './' + chamber.path} />
  })}</group>
}

function Location({ index, name, path }: { index: number; name: string; path: string }) {
  const texture = useMemo(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 256; canvas.height = 88
    const ctx = canvas.getContext('2d')!
    ctx.textAlign = 'center'
    ctx.shadowColor = '#030509'; ctx.shadowBlur = 5
    ctx.fillStyle = '#eff8fa'; ctx.font = '600 28px system-ui'
    ctx.fillText(name.length > 15 ? name.slice(0, 14) + '…' : name, 128, 35, 240)
    ctx.fillStyle = '#89dbef'; ctx.font = '24px monospace'
    ctx.fillText(path.length > 15 ? '…' + path.slice(-14) : path, 128, 71, 240)
    const map = new CanvasTexture(canvas)
    map.colorSpace = SRGBColorSpace
    return map
  }, [name, path])
  useEffect(() => () => texture.dispose(), [texture])
  return <sprite userData={{ index }} renderOrder={3}>
    <spriteMaterial map={texture} transparent toneMapped={false} depthTest={false} depthWrite={false} />
  </sprite>
}

function CollapsedCount({ chamber, expand }: { chamber: FarmChamber; expand: () => void }) {
  const tag = useRef<Sprite>(null)
  useFrame(({ camera, size }) => {
    const label = tag.current!
    const depth = -label.getWorldPosition(new Vector3()).applyMatrix4(camera.matrixWorldInverse).z
    const width = 2 * Math.min(184, size.width * .6) * depth /
      (size.height * camera.projectionMatrix.elements[5] * label.parent!.matrixWorld.getMaxScaleOnAxis())
    label.scale.set(width, width * 96 / 512, 1)
  })
  const texture = useMemo(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 512; canvas.height = 96
    const context = canvas.getContext('2d')!
    context.fillStyle = '#101827'; context.fillRect(0, 0, 512, 96)
    context.fillStyle = '#ffffff'; context.font = '600 35px system-ui'; context.textAlign = 'center'
    context.fillText(chamber.path.split('/').at(-1)!, 256, 38, 492)
    context.fillStyle = '#89dbef'; context.font = '32px monospace'
    context.fillText(`${chamber.hiddenFiles} files · ${chamber.hiddenFolders} folders`, 256, 80, 492)
    const map = new CanvasTexture(canvas)
    map.colorSpace = SRGBColorSpace
    return map
  }, [chamber.path, chamber.hiddenFiles, chamber.hiddenFolders])
  useEffect(() => () => texture.dispose(), [texture])
  return <sprite ref={tag} position={[chamber.position[0], chamber.position[1], chamber.position[2] + 1.3]} center={[.5, 0]} renderOrder={4}
    onClick={(event) => { event.stopPropagation(); expand() }}>
    <spriteMaterial map={texture} depthTest={false} depthWrite={false} toneMapped={false} />
  </sprite>
}

// The same local coordinates shade the water, fluted shell and polished lip.
// Instance RGB carries selection, occupancy and the folder's stable seed.
const shellVaryings = `
  varying vec3 p, state, N, V;
  varying vec2 st;
`
const shellVertex = shellVaryings + `
  void main() {
    p = position;
    st = uv;
    state = instanceColor;
    mat4 mv = modelViewMatrix * instanceMatrix;
    vec4 eye = mv * vec4(position, 1.);
    N = transpose(inverse(mat3(mv))) * normal;
    V = -eye.xyz;
    gl_Position = projectionMatrix * eye;
  }
`
const poolFragment = shellVaryings + `
  void main() {
    float r = length(p.xy);
    float ring = exp(-6. * abs(r - .84));
    vec3 blue = mix(vec3(.02,.46,.66), vec3(.31,.28,.95), state.b);
    vec3 light = blue * (.42 + .67 * ring) + state.r * vec3(.3,.55,.6);
    gl_FragColor = vec4(light * state.g, exp(-1.08 * abs(r - .94)));
  }
`
const shellFragment = shellVaryings + `
  void main() {
    vec3 n = normalize(N), v = normalize(V), refl = reflect(-v, n);
    float edge = pow(1. - abs(dot(n,v)), 2.);
    float phase = st.x * 6.283185;
    float rib = .5 + .5 * cos(42. * phase + st.y * 17. + 4. * sin(5. * phase));
    float band = exp(-48. * abs(st.y - .4)) + exp(-90. * abs(st.y - .63));
    float window = pow(max(0., dot(refl, normalize(vec3(-.5,.8,.6)))), 16.);
    vec3 hue = mix(vec3(.34,.15,1.), vec3(.08,1.,.94), .5 + .5 * sin(phase * 3. + state.b * 12.));
    vec3 glass = vec3(.008,.021,.09) + hue * (.14 + .52 * edge + .58 * band + .27 * pow(rib, 5.));
    glass += vec3(.52,.7,1.) * (window + .32 * pow(rib, 15.) * edge + .45 * pow(abs(refl.x), 16.));
    glass = mix(vec3(.012,.03,.09), glass, smoothstep(.26, .84, length(p.xy)));
    gl_FragColor = vec4(glass * state.g + state.r * vec3(.45,.6,.75),1.);
  }
`
const lipFragment = shellVaryings + `
  void main() {
    vec3 r = reflect(-normalize(V), normalize(N));
    float shine = pow(.5 + .5 * r.y, 3.) + pow(abs(r.x), 12.);
    gl_FragColor = vec4((vec3(.1,.43,.94) + vec3(.97,1.,1.) * shine) * state.g + state.r, 1.);
  }
`

function Basins({ chambers, full, selectedPath, root, pickPath }: {
  chambers: Chamber[]; full: boolean; selectedPath: string | null; root: string; pickPath: (path: string) => void
}) {
  const walls = useRef<InstancedMesh>(null), rims = useRef<InstancedMesh>(null), floors = useRef<InstancedMesh>(null)
  const geometry = useMemo(() => {
    const wall = new LatheGeometry([new Vector2(0, 0), ...BASIN_PROFILE], full ? 96 : 22).rotateX(Math.PI / 2)
    const rim = new TorusGeometry(1, 0.035, full ? 8 : 5, full ? 96 : 28).translate(0, 0, 0.3)
    for (const surface of [wall, rim]) {
      const p = surface.attributes.position
      for (let i = 0; i < p.count; i++) {
        const x = p.getX(i), y = p.getY(i), a = Math.atan2(y, x)
        const wave = 0.055 * Math.sin(3 * a) + 0.024 * Math.cos(5 * a)
        p.setXYZ(i, x * (1 + wave), y * (1 + wave), p.getZ(i) + wave * 0.7 * Math.hypot(x, y))
      }
      surface.computeVertexNormals()
    }
    const floor = new PlaneGeometry(10, 10).translate(0, 0, -0.04)
    return { wall, rim, floor }
  }, [full])
  useEffect(() => () => Object.values(geometry).forEach((item) => item.dispose()), [geometry])
  useLayoutEffect(() => {
    const matrix = new Matrix4(), rotation = new Quaternion(), color = new Color()
    chambers.forEach((chamber, index) => {
      // Stable identity shapes each basin (ADR-018); its size is the files it holds.
      const seed = identitySeed(chamber.path), r = chamber.radius
      rotation.setFromAxisAngle(new Vector3(0, 0, 1), seed * Math.PI * 2)
      matrix.compose(new Vector3(...chamber.position), rotation,
        new Vector3(r * (1 + (seed - 0.5) * 0.22), r * (1 - (seed - 0.5) * 0.22), 1.6 + Math.min(r, 1.7) * 0.6))
      const empty = chamber.beneath === 0
      const selected = selectedPath === `${root}${chamber.path === '.' ? '' : `/${chamber.path}`}`
      for (const mesh of [walls, rims, floors]) {
        mesh.current?.setMatrixAt(index, matrix)
        mesh.current?.setColorAt(index, color.setRGB(selected ? 1 : 0, empty ? 0.3 : 1, seed))
      }
    })
    for (const mesh of [walls, rims, floors]) {
      if (!mesh.current) continue
      mesh.current.instanceMatrix.needsUpdate = true
      if (mesh.current.instanceColor) mesh.current.instanceColor.needsUpdate = true
      mesh.current.computeBoundingSphere()
    }
  }, [chambers, geometry, selectedPath, root])
  const click = (event: { stopPropagation: () => void; instanceId?: number }) => {
    if (event.instanceId === undefined) return
    event.stopPropagation()
    pickPath(chambers[event.instanceId].path)
  }
  return <>
    <instancedMesh key={`floor:${chambers.length}`} ref={floors} args={[geometry.floor, undefined, chambers.length]}>
      <shaderMaterial vertexShader={shellVertex} fragmentShader={poolFragment} transparent depthWrite={false} side={DoubleSide} forceSinglePass blending={AdditiveBlending} />
    </instancedMesh>
    <instancedMesh key={`wall:${chambers.length}`} ref={walls} args={[geometry.wall, undefined, chambers.length]} onClick={click}>
      <shaderMaterial vertexShader={shellVertex} fragmentShader={shellFragment} side={DoubleSide} />
    </instancedMesh>
    <instancedMesh key={`rim:${chambers.length}`} ref={rims} args={[geometry.rim, undefined, chambers.length]} onClick={click}>
      <shaderMaterial vertexShader={shellVertex} fragmentShader={lipFragment} />
    </instancedMesh>
  </>
}

// A dusting of light along each folder's lip and the fibres of its parent link.
// These samples texture the geometry, never scatter into the unrelated background.
function Stipple({ chambers, byPath }: { chambers: Chamber[]; byPath: Map<string, Chamber> }) {
  const geometry = useMemo(() => {
    const points: number[] = [], colors: number[] = [], strands: number[] = []
    for (const c of chambers) {
      let seed = identitySeed(c.path) * 4294967296
      const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296
      const center = new Vector3(...c.position), r = c.radius
      const bright = c.beneath ? 1 : 0.27
      const grain = (p: Vector3, fuzz: number) => {
        points.push(p.x + (random() - .5) * fuzz, p.y + (random() - .5) * fuzz, p.z + (random() - .5) * fuzz)
        const k = bright * (.08 + 2.7 * random() ** 8)
        colors.push(k * (.12 + .38 * random()), k * (.3 + .6 * random()), k)
      }
      const turn = identitySeed(c.path) * 2 * Math.PI
      const p = new Vector3()
      for (let layer = 0; layer < 10; layer++) {
        const phase = layer * .63
        for (let i = 0; i <= 180; i++) {
          const a = i / 180 * Math.PI * 2
          const radius = r * (1.18 + .14 * Math.sin(3 * a + phase) + .1 * Math.cos(5 * a) + .06 * Math.sin(phase))
          if (i) strands.push(p.x, p.y, p.z)
          p.set(center.x + radius * Math.cos(a + turn), center.y + radius * Math.sin(a + turn),
            center.z + .25 + .5 * Math.sin(3 * a + phase) + .15 * Math.sin(phase))
          if (i) strands.push(p.x, p.y, p.z)
          grain(p, .06 + random() ** 5 * 1.8)
        }
      }
      const parent = c.parent && byPath.get(c.parent)
      if (!parent) continue
      const { curve, radius } = limb(parent, c)
      const normal = new Vector3().subVectors(center, new Vector3(...parent.position)).cross(new Vector3(0, 0, 1)).normalize()
      for (let layer = 0; layer < 16; layer++) {
        for (let i = 0; i <= 96; i++) {
          const t = i / 96, a = layer * 2.4 + 4.5 * t
          const span = radius * (1.2 + .14 * layer + 1.4 * (2 * t - 1) ** 4)
          if (i) strands.push(p.x, p.y, p.z)
          curve.getPoint(t, p).addScaledVector(normal, Math.sin(a) * span)
          p.z += Math.cos(a) * span * .7
          if (i) strands.push(p.x, p.y, p.z)
          grain(p, .09 + random() ** 5 * 1.25)
        }
      }
    }
    return {
      lines: new BufferGeometry().setAttribute('position', new Float32BufferAttribute(strands, 3)),
      dots: new BufferGeometry().setAttribute('position', new Float32BufferAttribute(points, 3))
        .setAttribute('color', new Float32BufferAttribute(colors, 3)),
    }
  }, [chambers, byPath])
  useEffect(() => () => { geometry.lines.dispose(); geometry.dots.dispose() }, [geometry])
  return <>
    <lineSegments geometry={geometry.lines}>
      <lineBasicMaterial color="#509cff" transparent opacity={0.26} blending={AdditiveBlending} depthWrite={false} />
    </lineSegments>
    <points geometry={geometry.dots}>
      <shaderMaterial transparent vertexColors blending={AdditiveBlending} depthWrite={false} vertexShader={`
        varying vec3 tint;
        void main() {
          tint = color;
          vec4 view = modelViewMatrix * vec4(position,1.);
          gl_Position = projectionMatrix * view;
          gl_PointSize = clamp(110. / -view.z, 2., 9.) * (.8 + .42 * color.b);
        }`} fragmentShader={`
        varying vec3 tint;
        void main() {
          float d = length(gl_PointCoord - .5);
          gl_FragColor = vec4(tint, .58 * exp(-40. * d * d));
        }`} />
    </points>
  </>
}

function limb(parent: Chamber, child: Chamber) {
  const from = new Vector3(...parent.position), to = new Vector3(...child.position)
  const direction = to.clone().sub(from).normalize()
  const start = from.clone().addScaledVector(direction, parent.radius * 0.72).setZ(from.z - 0.12)
  const end = to.clone().addScaledVector(direction, -child.radius * 0.72).setZ(to.z - 0.12)
  const bend = direction.cross(new Vector3(0, 0, 1)).multiplyScalar((identitySeed(child.path) - .5) * start.distanceTo(end) * .38)
  const middle = start.clone().lerp(end, .5).add(bend)
  middle.z += .12
  return { curve: new CatmullRomCurve3([start, middle, end]), radius: .07 + .032 * Math.log2(1 + child.beneath) }
}

function Links({ chambers, byPath, full }: { chambers: Chamber[]; byPath: Map<string, Chamber>; full: boolean }) {
  const geometry = useMemo(() => {
    const tubes = chambers.flatMap((chamber) => {
      const parent = chamber.parent === null ? undefined : byPath.get(chamber.parent)
      if (!parent) return []
      const { curve, radius } = limb(parent, chamber)
      // Limbs flare where they meet a rim, like the plate's liquid joins.
      const length = full ? 32 : 12, sides = full ? 12 : 6
      const tube = new TubeGeometry(curve, length, radius, sides, false), position = tube.attributes.position
      for (let ring = 0; ring <= length; ring++) {
        const t = ring / length, center = curve.getPointAt(t)
        const join = Math.min(t, 1 - t) * curve.getLength()
        const flare = (1 + .85 * Math.exp(-3 * join)) * Math.min(1, join / .53)
        for (let side = 0; side <= sides; side++) {
          const index = ring * (sides + 1) + side
          const point = new Vector3().fromBufferAttribute(position, index).sub(center).multiplyScalar(flare).add(center)
          position.setXYZ(index, point.x, point.y, center.z + (point.z - center.z) * .68)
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
    <shaderMaterial vertexShader={`
      varying vec2 st;
      varying vec3 n;
      void main() {
        st = uv; n = normalMatrix * normal;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.);
      }`} fragmentShader={`
      varying vec2 st;
      varying vec3 n;
      void main() {
        float fibre = .5 + .5 * cos(50.2655 * st.y + 4. * sin(5. * st.x));
        float light = pow(fibre, 3.) + pow(1. - abs(normalize(n).z), 2.);
        vec3 silk = mix(vec3(.015,.06,.28),vec3(.15,.64,1.), light);
        gl_FragColor = vec4(silk + vec3(.32,.54,.7) * pow(fibre, 18.),1.);
      }`} />
  </mesh>
}

function Cells({ cells, lastTouch, asOf, selectedPath, full, pickPath }: {
  cells: Cell[]; lastTouch: Map<string, number>; asOf: number; selectedPath: string | null; full: boolean
  pickPath: (path: string) => void
}) {
  const glass = useRef<InstancedMesh>(null), glow = useRef<InstancedMesh>(null)
  const seen = useRef(new Map<string, number>()), flashes = useRef(new Map<number, number>())
  const invalidate = useThree((state) => state.invalidate)
  const gem = useMemo(() => new IcosahedronGeometry(0.53, full ? 1 : 0), [full])
  const halo = useMemo(() => new PlaneGeometry(), [])
  useEffect(() => () => gem.dispose(), [gem])
  useEffect(() => () => halo.dispose(), [halo])
  const brightness = (index: number, now: number) => {
    const cell = cells[index], touched = lastTouch.get(cell.path)
    if (touched === undefined) return 0
    // A touched file glows, brighter the more recent the touch; a new touch flashes as it arrives.
    const recency = Math.pow(0.5, Math.max(0, asOf - touched) / 1000 / TOUCH_HALF_LIFE_S)
    const flash = flashes.current.get(index)
    return 0.6 + 1.4 * recency + (flash === undefined ? 0 : 2.6 * Math.max(0, 1 - (now - flash) / 1600))
  }
  const paint = (now: number) => {
    const color = new Color()
    cells.forEach((cell, index) => {
      const light = brightness(index, now)
      const selected = selectedPath === cell.path
      glass.current?.setColorAt(index, color.set(selected ? '#ffffff' : light ? '#ff7228' : '#2861ba'))
      glow.current?.setColorAt(index, selected ? color.setRGB(.5, 1, 1) : color.setRGB(1, .26, .045).multiplyScalar(light))
    })
    if (glass.current?.instanceColor) glass.current.instanceColor.needsUpdate = true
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
      if (touched !== undefined && previous !== undefined && touched > previous) flashes.current.set(index, now)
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
  }, [cells, lastTouch, asOf, selectedPath, gem])
  useFrame(({ invalidate }) => {
    if (!flashes.current.size) return
    const now = performance.now()
    for (const [index, start] of flashes.current) if (now - start > 1600) flashes.current.delete(index)
    paint(now)
    invalidate()
  })
  return <>
    <instancedMesh key={`glass:${cells.length}`} ref={glass} args={[gem, undefined, cells.length]}
      onClick={(event) => { if (event.instanceId !== undefined) { event.stopPropagation(); pickPath(cells[event.instanceId].path) } }}>
      <meshPhysicalMaterial metalness={0.6} roughness={0.27} clearcoat={1} envMapIntensity={0.85} />
    </instancedMesh>
    <instancedMesh key={`glow:${cells.length}`} ref={glow} args={[halo, undefined, cells.length]} renderOrder={2}>
      <shaderMaterial transparent blending={AdditiveBlending} depthWrite={false} vertexShader={`
        varying vec2 st;
        varying vec3 light;
        void main() {
          st = uv - .5;
          light = instanceColor;
          mat4 mv = modelViewMatrix * instanceMatrix;
          vec4 center = mv[3];
          center.xyz += vec3(st * 9., .54) * length(mv[0].xyz);
          gl_Position = projectionMatrix * center;
        }`} fragmentShader={`
        varying vec2 st;
        varying vec3 light;
        void main() {
          float d = length(st);
          float glint = exp(-170. * abs(st.y) - 12. * abs(st.x));
          gl_FragColor = vec4(light, .29 * exp(-10. * d) + .75 * exp(-420. * d * d) + .38 * glint);
        }`} />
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

function Ant({ agent, chamber, byPath, slot, selected, full, pick }: {
  agent: WorkAgent; chamber: string; byPath: Map<string, Chamber>; slot: number; selected: boolean
  full: boolean; pick: () => void
}) {
  const group = useRef<Group>(null), legs = useRef<Group>(null)
  const walk = useRef<{ curve: CatmullRomCurve3; start: number; duration: number } | null>(null)
  const at = useRef<string | null>(null)
  const invalidate = useThree((state) => state.invalidate)
  const home = byPath.get(chamber)!
  const angle = identitySeed(agent.id) * Math.PI * 2 + slot * 2.4
  const rest = new Vector3(home.position[0] + Math.cos(angle) * home.radius * 0.82,
    home.position[1] + Math.sin(angle) * home.radius * 0.82, home.position[2] + 0.82)
  const [rx, ry, rz] = rest.toArray()
  useLayoutEffect(() => {
    const node = group.current
    if (!node) return
    const target = new Vector3(rx, ry, rz)
    // The ant walks the links only when its recorded location (WHERE) changes; otherwise it rests.
    if (at.current !== null && at.current !== chamber && byPath.has(at.current)) {
      const stops = route(at.current, chamber, byPath)
      const path = [node.position.clone()]
      for (let i = 1; i < stops.length; i++) {
        const from = stops[i - 1], to = stops[i], up = from.parent === to.path
        const edge = up ? limb(to, from) : limb(from, to)
        const samples = edge.curve.getPoints(6)
        for (const point of up ? samples.reverse() : samples) {
          point.z += .92
          path.push(point)
        }
        if (i < stops.length - 1) path.push(new Vector3(...to.position).add(new Vector3(0, 0, .76)))
      }
      const curve = new CatmullRomCurve3([...path, target])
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
    node.position.copy(moving.curve.getPointAt(eased))
    const tangent = moving.curve.getTangentAt(eased)
    node.rotation.set(0, 0, Math.atan2(tangent.y, tangent.x))
    if (legs.current) legs.current.rotation.x = Math.sin(t * moving.duration / 45) * 0.35
    if (t >= 1) { walk.current = null; if (legs.current) legs.current.rotation.x = 0 }
    invalidate()
  })
  const segments = full ? 18 : 8
  const limbs = useMemo(() => {
    const tubes = [-1, 1].flatMap((side) => [-1, 0, 1, 2].map((index) => {
      const joints = index === 2 ? [[.18, .024, .07], [.24, .055, .1], [.29, .125, .115]] :
        [[.04, .02, .05], [.04 + index * .068, .115, .1], [.04 + index * .155, .17, -.04], [.04 + index * .17, .205, -.055]]
      const curve = new CatmullRomCurve3(joints.map(([x, y, z]) => new Vector3(x, side * y, z)))
      return new TubeGeometry(curve, full ? 10 : 4, index === 2 ? .006 : .009, 4)
    }))
    const geometry = mergeGeometries(tubes)
    tubes.forEach((tube) => tube.dispose())
    return geometry
  }, [full])
  useEffect(() => () => limbs.dispose(), [limbs])
  return <group ref={group} scale={selected ? 4.2 : 3.1} onClick={(event) => { event.stopPropagation(); pick() }}>
    {/* The plate's ant: blue head and thorax, pearl-white abdomen, dark legs. */}
    <mesh position={[0.16, 0, 0.05]} scale={[1, 0.85, 0.85]}><sphereGeometry args={[0.07, segments, segments / 2]} />
      <meshPhysicalMaterial color="#051c48" metalness={0.75} roughness={0.14} clearcoat={1} envMapIntensity={1.6} /></mesh>
    {full && [-1, 1].map((side) => <mesh key={side} position={[.187, side * .047, .076]}>
      <sphereGeometry args={[.013, 8, 6]} /><meshBasicMaterial color="#89dbef" toneMapped={false} />
    </mesh>)}
    <mesh position={[0.04, 0, 0.05]} scale={[1.1, 0.8, 0.8]}><sphereGeometry args={[0.06, segments, segments / 2]} />
      <meshPhysicalMaterial color="#00c9fa" metalness={0.55} roughness={0.12} clearcoat={1} envMapIntensity={1.6} /></mesh>
    <mesh position={[-0.13, 0, 0.06]} scale={[1.35, 1, 0.95]}><sphereGeometry args={[0.085, segments, segments / 2]} />
      <meshPhysicalMaterial color="#e6f3ff" metalness={0.5} roughness={0.2} clearcoat={1} envMapIntensity={1.3}
        emissive="#9cc0ff" emissiveIntensity={selected ? 0.8 : 0} /></mesh>
    <group ref={legs}>
      <mesh geometry={limbs}>
        <meshStandardMaterial color="#101427" metalness={0.75} roughness={0.28} />
      </mesh>
    </group>
  </group>
}
