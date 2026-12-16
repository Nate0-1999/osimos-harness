import { Canvas, useFrame, useThree } from '@react-three/fiber'
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { CatmullRomCurve3, Color, Vector3 } from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import type { DetailTier, Point3 } from './visualization'

const RestDistance = createContext(1)
const rise = 0.12, pitch = Math.atan(rise)

// Fit the tilted plane once per layout or viewport change. Orbit and zoom then stay in the user's hands.
export function FramedPlane({ children, tilt, bounds }: {
  children: ReactNode; tilt: number; bounds: { position: Point3; radius: number }[]
}) {
  const distance = useContext(RestDistance)
  const { size, camera } = useThree()
  const vertical = camera.projectionMatrix.elements[5], horizontal = vertical * size.height / size.width
  const { scale, shift } = useMemo(() => {
    const axis = new Vector3(1, 0, 0)
    const points = bounds.map(({ position, radius }) => ({
      p: new Vector3(...position).applyAxisAngle(axis, tilt + pitch), margin: radius * 1.28 + .3,
    }))
    // Balance the near and far ends in perspective, allowing for the raised rims.
    const top = Math.max(0, ...points.map(({ p, margin }) => p.z + (p.y + margin) * vertical))
    const bottom = Math.max(0, ...points.map(({ p, margin }) => p.z + (margin - p.y) * vertical))
    const required = Math.max(1, (top + bottom) / 2, ...points.map(({ p, margin }) => p.z + (Math.abs(p.x) + margin) * horizontal))
    const scale = .9 * distance / required
    const shift = new Vector3(0, (bottom - top) * scale / (2 * vertical) - .6 * scale, 0).applyAxisAngle(axis, -pitch)
    return { scale, shift }
  }, [bounds, vertical, horizontal, tilt, distance])
  return <group rotation={[tilt, 0, 0]} position={shift} scale={scale}>{children}</group>
}

export function CameraControls({ distance, width = 0, children }: { distance: number; width?: number; children?: ReactNode }) {
  const { camera, gl, invalidate, size } = useThree()
  const fit = Math.max(distance, width * 1.5 / (size.width / size.height))
  useEffect(() => {
    camera.position.set(0, fit * rise, fit)
    const controls = new OrbitControls(camera, gl.domElement)
    controls.enableDamping = false
    controls.addEventListener('change', () => invalidate())
    gl.domElement.setAttribute('tabindex', '0')
    controls.listenToKeyEvents(gl.domElement)
    const zoom = (event: KeyboardEvent) => {
      if (!['+', '=', '-', '_'].includes(event.key)) return
      event.preventDefault()
      camera.position.sub(controls.target).multiplyScalar(event.key === '+' || event.key === '=' ? 0.85 : 1 / 0.85).add(controls.target)
      controls.update()
      invalidate()
    }
    gl.domElement.addEventListener('keydown', zoom)
    controls.update()
    return () => { gl.domElement.removeEventListener('keydown', zoom); controls.dispose() }
  }, [camera, gl, fit, invalidate])
  return <RestDistance.Provider value={fit / Math.cos(pitch)}>{children}</RestDistance.Provider>
}

export function VisualizationScene({ children, tier, distance = 24, width = 0, label }: {
  children: ReactNode; tier: DetailTier; distance?: number; width?: number; label: string
}) {
  const [triangles, setTriangles] = useState(0)
  return <><Canvas aria-label={label} frameloop="demand" dpr={tier === 'full' ? [1, 2] : 1}
    camera={{ position: [0, 5, distance], fov: 42, far: Math.max(2000, distance * 4) }}
    gl={{ antialias: tier === 'full' }} scene={{ background: new Color('#030509') }}>
    <ambientLight intensity={0.65} />
    <directionalLight position={[0, 8, 12]} color="#eff8fa" intensity={4} />
    <directionalLight position={[-8, -4, 6]} color="#436ac5" intensity={3} />
    <pointLight position={[8, 4, 8]} color="#e8b29f" intensity={45} />
    <CameraControls distance={distance} width={width}>{children}</CameraControls>
    <SceneStatistics report={setTriangles} />
  </Canvas><output className="work-viz__primitives" aria-label="Rendered triangles">{triangles.toLocaleString()} triangles · {tier}</output></>
}

export function SceneStatistics({ report }: { report: (triangles: number) => void }) {
  const { gl } = useThree()
  useFrame(() => { requestAnimationFrame(() => report(gl.info.render.triangles)) })
  return null
}

export function Tube({ points, radius, color, tier, dim = false, onClick }: {
  points: Point3[]; radius: number; color: string; tier: DetailTier; dim?: boolean; onClick?: () => void
}) {
  const curve = useMemo(() => new CatmullRomCurve3(points.map((point) => new Vector3(...point))), [points])
  return <mesh onClick={onClick ? (event) => { event.stopPropagation(); onClick() } : undefined}>
    <tubeGeometry args={[curve, tier === 'full' ? 64 : 16, radius, tier === 'full' ? 12 : 4, false]} />
    <meshStandardMaterial color={color} metalness={0.76} roughness={dim ? 0.85 : 0.16}
      emissive={color} emissiveIntensity={dim ? 0.05 : 0.28} transparent opacity={dim ? 0.4 : 0.96} />
  </mesh>
}
