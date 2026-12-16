import { Canvas, useThree } from '@react-three/fiber'
import { useMemo } from 'react'
import { AdditiveBlending, DoubleSide } from 'three'
import type { TerrainPoint } from './LearningTelemetry'

// Interpolate each interval with slope-limited Hermite curves. A measured
// extremum has zero slope, so the ridges never overshoot the replay.
function sample(values: number[], t: number) {
  const i = Math.floor(t), u = t - i
  const a = values[i], b = values[i + 1] ?? a
  const slope = (p: number, q: number) => p * q > 0 ? 2 * p * q / (p + q) : 0
  const left = slope(a - (values[i - 1] ?? a), b - a)
  const right = slope(b - a, (values[i + 2] ?? b) - b)
  return a + (b - a) * u * u * (3 - 2 * u) + u * (1 - u) * ((1 - u) * left - u * right)
}

function relief(points: TerrainPoint[], divisions: number) {
  const steps = Math.sqrt(points.length)
  const x = points.map(p => p.x ?? p.tau), z = points.map(p => p.y ?? p.share)
  const minX = Math.min(...x), minZ = Math.min(...z)
  const normalize = (v: number, min: number, max: number) => max === min ? 0 : (v - min) / (max - min) - 0.5
  const maxX = Math.max(...x), maxZ = Math.max(...z)
  const nodes = points.map((p, i) => [normalize(x[i], minX, maxX), p.agreement / 100, normalize(z[i], minZ, maxZ)])
  const positions: number[] = [], indices: number[] = [], walls: number[] = []
  // Scorer replays are X-major square grids. Isolated observations still get markers.
  if (Number.isInteger(steps) && steps > 1) {
    const n = (steps - 1) * divisions
    const rows = Array.from({ length: steps }, (_, i) => nodes.slice(i * steps, (i + 1) * steps).map(v => v[1]))
    for (let j = 0; j <= n; j++) {
      const column = rows.map(row => sample(row, j / divisions))
      for (let i = 0; i <= n; i++) {
        const k = j * (n + 1) + i
        positions.push(nodes[0][0] + i / n * (nodes.at(-1)![0] - nodes[0][0]), sample(column, i / divisions),
          nodes[0][2] + j / n * (nodes.at(-1)![2] - nodes[0][2]))
        if (i && j) indices.push(k, k - 1, k - n - 1, k - 1, k - n - 2, k - n - 1)
        if ((i === 0 || i === n) && j) wall(k, k - n - 1)
        if ((j === 0 || j === n) && i) wall(k, k - 1)
      }
    }
  }
  function wall(a: number, b: number) {
    const p = positions.slice(3 * a, 3 * a + 3), q = positions.slice(3 * b, 3 * b + 3)
    const f = [p[0], 0, p[2]], g = [q[0], 0, q[2]]
    walls.push(...p, ...q, ...g, ...p, ...g, ...f)
  }
  return { surface: new Float32Array(positions), index: new Uint16Array(indices),
    sides: new Float32Array(walls), nodes, stars: new Float32Array(nodes.flat()),
    columns: new Float32Array(nodes.flatMap(([x, h, z]) => [x, 0, z, x, h, z])) }
}

const vertex = `
varying vec3 field;
varying vec3 eye;
void main() {
  field = position;
  vec4 view = modelViewMatrix * vec4(position, 1.);
  eye = view.xyz;
  gl_Position = projectionMatrix * view;
}`

// Display-referred emission, from the cobalt shadows to a hot gold summit.
const palette = `
vec3 ramp(float h) {
  vec3 cold = mix(vec3(.07,.11,.42),vec3(.09,.82,1.),smoothstep(.0,.40,h));
  vec3 mid = mix(cold,vec3(.60,.36,1.),smoothstep(.40,.61,h));
  vec3 warm = mix(mid,vec3(1.,.36,.23),smoothstep(.58,.79,h));
  return mix(warm,vec3(1.,.94,.60),smoothstep(.78,.98,h));
}
`

const fragment = palette + `
varying vec3 field;
varying vec3 eye;
uniform float cells;
uniform float low;
uniform float span;
uniform bool wall;
float line(float t, float w) {
  float d = abs(fract(t+.5)-.5) / max(fwidth(t),.00001);
  if (fwidth(t)<.00001) return 0.;
  return 1.-smoothstep(.0,w,d);
}
void main() {
  float h = field.y;
  float score = (h-low)/span;
  vec3 hue = ramp(score);
  vec2 uv = (field.xz+.5)*cells;
  vec3 normal = normalize(cross(dFdx(eye), dFdy(eye)));
  float light = max(dot(normal, normalize(vec3(-.65,.72,.3))),0.);
  float rim = pow(1.-abs(normal.z), 2.);
  float iso = line(h*100., .86) * (1.-smoothstep(.3,.75,fwidth(h*100.)));
  float major = line(h*20., 1.3);
  float grid = max(line(uv.x,.95),line(uv.y,.95));
  float stipple = line(uv.x*10.,1.15)*line(uv.y*10.,1.15);
  if (wall) {
    float u = uv.x+uv.y;
    float threads = line(u*12.,.85);
    float fade = smoothstep(.0,.32,h);
    vec3 color = ramp(max(score,.14))*(.10 + .25*threads + .55*line(u,1.) + .13*major);
    gl_FragColor = vec4(color, .22 + .58*fade);
  } else {
    vec3 base = hue*(.055+.23*light+.16*score+.21*rim);
    vec3 etch = hue*(.32*iso+.48*major+.25*grid+.80*stipple);
    vec3 shine = vec3(.64,.88,1.)*(.20*rim+.15*pow(light,7.));
    gl_FragColor = vec4(base+etch+shine, 1.);
  }
}`

const starVertex = palette + `
uniform float low;
uniform float span;
uniform float diameter;
varying vec3 tint;
void main(){
  tint = ramp((position.y-low)/span);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
  gl_PointSize = diameter;
}`
const starFragment = `
varying vec3 tint;
uniform bool selected;
void main(){
  vec2 p = abs(gl_PointCoord-.5)*2.;
  float r = length(p);
  float d = selected ? 7. : 1.;
  float halo = exp(-r*4.)*(1.-smoothstep(.7,1.,r));
  float flare = exp(-p.y*95.)*exp(-p.x*3.) + exp(-p.x*130.)*exp(-p.y*6.);
  float core = 1.-smoothstep(.09,.17,r*d);
  float ring = selected ? 1.-smoothstep(.0,.012,abs(r-.17)) : 0.;
  gl_FragColor = vec4(tint*(halo+flare+ring)+vec3(core),0.);
}`

type Props = { points: TerrainPoint[]; angle: number; active: number; efficient: boolean; onPick: (index: number) => void }

function Landscape({ points, angle, active, efficient, onPick }: Props) {
  const { width, height } = useThree(s => s.size)
  const dpr = useThree(s => s.viewport.dpr)
  const mesh = useMemo(() => relief(points, efficient ? 3 : 14), [points, efficient])
  // Bound the projected height over a whole rotation, including the datum grid.
  const top = Math.max(...mesh.nodes.map(([x, y, z]) => .49 * y + .3 * Math.hypot(x, z)))
  const size = Math.min(width * (width > 896 ? .428 : .65), height * .91 / (top + .213))
  const marker = useMemo(() => new Float32Array(mesh.nodes[active]), [mesh, active])
  const scores = points.map(p => p.agreement / 100)
  const low = Math.min(...scores)
  const cells = Math.sqrt(points.length) - 1
  const range = { low: { value: low }, span: { value: Math.max(.01, Math.max(...scores) - low) } }
  const uniforms = { ...range, cells: { value: cells }, wall: { value: false } }
  return <group scale={size} position={[0, size * (.213 - top) / 2, 0]} rotation={[0, angle * Math.PI / 180, 0]}>
    {Number.isInteger(cells) && cells > 0 && <>
      <gridHelper args={[1, cells, '#264455', '#264455']} />
      <mesh position={[0, 0, -.5]}><boxGeometry args={[1, .002, .002]} /><meshBasicMaterial color="#74f2ff" /></mesh>
      <mesh position={[-.5, 0, 0]}><boxGeometry args={[.002, .002, 1]} /><meshBasicMaterial color="#ff91c5" /></mesh>
    </>}
    <group scale={[1, .49, 1]}>
      {!efficient && <lineSegments>
        <bufferGeometry><bufferAttribute attach="attributes-position" args={[mesh.columns, 3]} /></bufferGeometry>
        <lineBasicMaterial color="#74f2ff" transparent opacity={.22} depthWrite={false} />
      </lineSegments>}
      <mesh onClick={event => {
        const p = event.object.worldToLocal(event.point.clone())
        const i = Math.round((p.x + .5) * cells) * (cells + 1) + Math.round((p.z + .5) * cells)
        if (points[i]) onPick(i)
      }}>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[mesh.surface, 3]} />
          <bufferAttribute attach="index" args={[mesh.index, 1]} />
        </bufferGeometry>
        <shaderMaterial vertexShader={vertex} fragmentShader={fragment} uniforms={uniforms} side={DoubleSide} />
      </mesh>
      {!efficient && <mesh>
        <bufferGeometry><bufferAttribute attach="attributes-position" args={[mesh.sides, 3]} /></bufferGeometry>
        <shaderMaterial vertexShader={vertex} fragmentShader={fragment} uniforms={{ ...uniforms, wall: { value: true } }}
          side={DoubleSide} transparent depthWrite={false} />
      </mesh>}
      {[false, true].map(selected => <points key={String(selected)} renderOrder={2}>
        <bufferGeometry><bufferAttribute attach="attributes-position"
          args={[selected ? marker : mesh.stars, 3]} /></bufferGeometry>
        <shaderMaterial vertexShader={starVertex} fragmentShader={starFragment} transparent depthWrite={false}
          depthTest={false} premultipliedAlpha blending={AdditiveBlending} uniforms={{ ...range, diameter: { value: (selected ? 180 : 32) * dpr }, selected: { value: selected } }} />
      </points>)}
    </group>
  </group>
}

export function ScoreRelief(props: Props) {
  return <Canvas orthographic camera={{ position: [0, 300, 1000], far: 3000, near: 1 }}
    dpr={props.efficient ? 1 : [1, 2]} frameloop="demand">
    <Landscape {...props} />
  </Canvas>
}
