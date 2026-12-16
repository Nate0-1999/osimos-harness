import { Canvas, useThree } from '@react-three/fiber'
import { AdditiveBlending, DoubleSide, PlaneGeometry } from 'three'
import { useEffect, useMemo } from 'react'
import type { TerrainPoint } from './LearningTelemetry'

// Shape-preserving cubic interpolation. Slopes vanish at extrema, so a ridge
// passes through the measurements without introducing a higher score.
function interpolate(at: (i: number) => number, t: number) {
  const i = Math.floor(t), f = t - i
  const a = at(i), b = at(i + 1), d = b - a
  const slope = (v: number) => v * d > 0 ? 2 * v * d / (v + d) : 0
  return a + f * f * (3 - 2 * f) * d
    + f * (1 - f) * ((1 - f) * slope(a - at(i - 1)) - f * slope(at(i + 2) - b))
}

function relief(points: TerrainPoint[], detail: number) {
  // The receipt sweeps evenly spaced X values, then depth within each X.
  const steps = Math.sqrt(points.length) - 1
  const clamp = (i: number) => Math.min(steps, Math.max(0, i))
  const divisions = steps * detail
  const sheet = new PlaneGeometry(1, 1, divisions, divisions)
  const positions = sheet.attributes.position
  const pins: number[] = [], stems: number[] = [], edge: number[] = []
  for (let x = 0; x <= divisions; x++) {
    const row = Array.from({ length: steps + 1 }, (_, y) =>
      interpolate(i => points[clamp(i) * (steps + 1) + y].agreement / 100, x / detail))
    for (let y = 0; y <= divisions; y++) {
      const h = interpolate(j => row[clamp(j)], y / detail)
      const u = x / divisions - .5, v = y / divisions - .5
      positions.setXYZ(y * (divisions + 1) + x, u, h, v)
      if (!x || !y || x === divisions || y === divisions) edge.push(u, h, v, u, 0, v)
      if (x % detail === 0 && y % detail === 0) {
        pins.push(u, h, v)
        stems.push(u, h, v, u, 0, v)
      }
    }
  }
  sheet.computeVertexNormals()
  return { sheet, pins: new Float32Array(pins), stems: new Float32Array(stems), edge: new Float32Array(edge) }
}

const palette = `
  // Linear stops match --score-spectrum on the measurement grid.
  float ramp(float a, float b, float h) { return clamp((h-a)/(b-a),0.,1.); }
  vec3 lightAt(float h) {
    vec3 c = mix(vec3(.20,.07,.56),vec3(.06,.38,1.),ramp(.10,.35,h));
    c = mix(c,vec3(.07,.91,1.),ramp(.35,.5,h));
    c = mix(c,vec3(.70,.38,1.),ramp(.5,.62,h));
    c = mix(c,vec3(1.,.20,.24),ramp(.62,.74,h));
    return mix(c,vec3(1.,.8,.4),ramp(.74,.94,h));
  }
`
const surfaceVertex = `
  varying vec3 p, n;
  void main(){
    p = position;
    n = normalize(normalMatrix * normal);
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
  }
`

const surfaceFragment = palette + `
  varying vec3 p, n;
  float line(float x, float width) {
    float d = abs(fract(x + .5) - .5);
    float fw = max(.0001, fwidth(x));
    return (1. - smoothstep(0.,width,d / fw)) * (1. - smoothstep(.45,1.2,fw));
  }
  void main(){
    float h = p.y;
    vec3 normal = normalize(n);
    float rim = pow(1. - abs(normal.z), 2.);
    float sun = max(0., dot(normal,normalize(vec3(-.6,.7,.35))));
    vec3 c = lightAt(h);
    float contours = line(h*50.,.8) + .7*line(h*10.,1.5);
    float warp = line(p.x*160.,.85);
    float weft = line(p.z*160.,.85);
    float gleam = pow(max(0.,dot(normal,normalize(vec3(-.35,.7,.6)))),24.);
    float grain = fract(52.982 * fract(dot(floor(800.*p.xz), vec2(.06711,.00584))));
    float silk = .035 + .16*sun + .38*rim + .3*gleam;
    float fibre = .46*contours + .13*warp + .1*weft + 2.4*warp*weft;
    vec3 rgb = c*(silk + fibre)*(.52+grain) + vec3(.16,.23,.36)*gleam;
    gl_FragColor = vec4(rgb * (gl_FrontFacing ? 1. : .18),1.);
  }
`

const pinVertex = `
  varying float h;
  varying float selected;
  uniform float size, sampleIndex;
  void main(){
    h = position.y;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
    selected = float(float(gl_VertexID) == sampleIndex);
    gl_PointSize = size * (1. + selected);
  }
`
const pinFragment = palette + `
  varying float h, selected;
  void main(){
    vec2 p = gl_PointCoord - .5;
    float r = length(p);
    float glow = pow(max(0.,1.-2.*r),4.);
    vec3 c = lightAt(h);
    float flare = exp(-abs(p.y)*230.) * glow;
    float halo = selected * (1. - smoothstep(.001,.009,abs(r-.095)));
    vec3 bloom = c*(.46*glow + exp(-240.*r*r) + flare + selected*glow);
    gl_FragColor = vec4(bloom + vec3(halo + 1.-smoothstep(.016,.035,r)),1.);
  }
`

const axes = new Float32Array([-.5,0,-.5, .5,0,-.5, -.5,0,-.5, -.5,0,.5])
const axisColors = new Float32Array([.02,.06,.14, .08,.86,1, .08,.02,.14, 1,.24,.46])
type FieldProps = { points: TerrainPoint[]; angle: number; active: number; inspect: (index?: number) => void }

function Field({ points, angle, compact, active, inspect }: FieldProps & { compact: boolean }) {
  const size = useThree(state => state.size)
  const dpr = useThree(state => state.viewport.dpr)
  const { sheet, pins, stems, edge } = useMemo(() => relief(points, compact ? 4 : 20), [points, compact])
  useEffect(() => () => sheet.dispose(), [sheet])
  const scale = Math.min(size.width / 1.5, size.height * 1.4)
  const count = Math.sqrt(points.length)
  return <group position-y={-scale * .17} rotation-x={.22}>
    <group rotation-y={angle * Math.PI / 180} scale={[scale, scale * .36, scale]}>
      <gridHelper args={[1, count - 1, '#263960', '#162749']} />
      <lineSegments>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[axes, 3]} />
          <bufferAttribute attach="attributes-color" args={[axisColors, 3]} />
        </bufferGeometry>
        <lineBasicMaterial vertexColors />
      </lineSegments>
      <lineSegments>
        <bufferGeometry><bufferAttribute attach="attributes-position" args={[edge, 3]} /></bufferGeometry>
        <shaderMaterial vertexShader={surfaceVertex} transparent depthWrite={false} blending={AdditiveBlending}
          fragmentShader={palette + `
            varying vec3 p;
            void main(){
              gl_FragColor = vec4(lightAt(p.y)*(.035 + .7*p.y),1.);
            }`} />
      </lineSegments>
      <lineSegments>
        <bufferGeometry><bufferAttribute attach="attributes-position" args={[stems, 3]} /></bufferGeometry>
        <lineBasicMaterial color="#67baff" transparent opacity={.25} />
      </lineSegments>
      <mesh geometry={sheet} onPointerOut={() => inspect()} onPointerMove={({ uv, stopPropagation }) => {
        stopPropagation()
        if (uv) inspect(Math.round(uv.x * (count - 1)) * count + Math.round((1 - uv.y) * (count - 1)))
      }}>
        <shaderMaterial vertexShader={surfaceVertex} fragmentShader={surfaceFragment}
          side={DoubleSide} transparent depthWrite={false} blending={AdditiveBlending} />
      </mesh>
      <points renderOrder={1}>
        <bufferGeometry><bufferAttribute attach="attributes-position" args={[pins, 3]} /></bufferGeometry>
        <shaderMaterial vertexShader={pinVertex} fragmentShader={pinFragment}
          uniforms={{ size: { value: dpr * Math.min(98, scale / 7) }, sampleIndex: { value: active } }}
          transparent depthWrite={false} blending={AdditiveBlending} />
      </points>
    </group>
  </group>
}

export function ScoreRelief(props: FieldProps) {
  const compact = navigator.hardwareConcurrency <= 4
  return <Canvas orthographic camera={{ position: [0, 0, 2000], far: 4000 }} frameloop="demand"
    dpr={compact ? 1 : [1, 1.5]}>
    <color attach="background" args={['#04050c']} />
    <Field {...props} compact={compact} />
  </Canvas>
}
