export type NebulaHardwareTier = 'efficient' | 'full'
export type NebulaEventClass = 'add' | 'delete' | 'modify' | 'merge' | 'split' | 'revision'

export interface RevisionTrailItem {
  rev_uid: string
  parent_uid?: string | null
  revision?: number | null
  ts?: string
  reason?: string
}

export interface PalaceMemoryNode {
  memory: {
    memory_id: string
    label: string
    kind: string
    status: string
    pin: boolean
    revision: number
    project_key: string | null
    origin_thread_id?: string | null
    thread_origin?: string | null
    origin_path?: string | null
    origin_location?: string | null
    created_at?: string | null
    updated_at?: string | null
    stats: { injections?: number }
    keywords?: string[]
  }
  in_current_context: boolean
  revisions: RevisionTrailItem[]
}

export interface PalaceMemoryEdge {
  kind: 'similarity' | 'lineage' | 'edit_trail'
  from_memory_id: string
  to_memory_id: string
  similarity?: string | null
  edge_type?: string | null
  revision_count?: number | null
}

export interface PalaceNebulaSnapshot {
  as_of: string
  nodes: PalaceMemoryNode[]
  edges?: PalaceMemoryEdge[]
}

export interface NebulaBody {
  id: string
  label: string
  kind: string
  position: readonly [number, number, number]
  scale: readonly [number, number, number]
  color: readonly [number, number, number]
  recency_glow: number
  injections: number
  pinned: boolean
  in_current_context: boolean
}

export interface NebulaMemoryEvent {
  id: string
  memory_id: string
  memory_label: string
  event_class: NebulaEventClass
  reason: string
  ts: string
  position: readonly [number, number, number]
  color: readonly [number, number, number]
}

export interface NebulaFilament {
  id: string
  kind: 'lineage' | 'thread' | 'keyword' | 'similarity'
  from: readonly [number, number, number]
  to: readonly [number, number, number]
  color: readonly [number, number, number]
}

export interface NebulaCreatureFamily {
  id: string
  memory_ids: string[]
  center: readonly [number, number, number]
  stipple_count: number
  split_events: number
  merge_events: number
  phase: number
  color: readonly [number, number, number]
}

export const NEBULA_EVENT_COLORS: Record<NebulaEventClass, readonly [number, number, number]> = {
  add: [0.55, 0.31, 0.96],
  delete: [1, 0.35, 0.34],
  modify: [0.96, 0.68, 0.25],
  merge: [0.28, 0.91, 0.78],
  split: [0.98, 0.42, 0.68],
  revision: [0.8, 0.87, 1],
}

/** FL-138: the axis connecting the memories — which shared trait joins them into families; switching it re-binds
 * the families, their angles, colors and filaments at once (the M3GE axis switch, on the radial grant). */
export type NebulaAxis = 'keyword' | 'thread' | 'similarity'
export const NEBULA_AXES: Record<NebulaAxis, string> = {
  keyword: 'Shared keyword',
  thread: 'Shared thread',
  similarity: 'Similar meaning',
}

export const NEBULA_BINDINGS = {
  radial: [
    'Radius · 8 / (1 + injections); most-injected memories gather centrally',
    'Angle · family under the chosen axis, then creation order within that family',
    'Depth · memory.revision (linear scale)',
    'Color · family under the chosen axis (deterministic hue)',
    'Shape · memory.revision (vertical stretch)',
  ],
  shared: [
    'Size · injections (log scale), scaled together to separate close neighbours',
    'Inner glow and bright rim · injections (log), dimmed by age since memory.updated_at',
    'Brighter still · memory.pin or current-context membership; point of light · barely injected',
    'Filament · lineage; nearest links sharing the chosen axis (similar meaning: the Palace similarity edges)',
    'Family · memories joined by the chosen axis; curator streams join visited families',
  ],
  current: [
    'Particle · one memory revision event (never decorative)',
    'Hue · add / delete / modify / merge / split; pale blue for an unclassified revision',
    'Curve around its memory · event timestamp; density · event rate',
    'No revision event · no particle; replay · identical current',
    'Arrival · a memory that appears while you watch grows in with a ring of light',
    'Stream · a recorded curator visit between families, violet to red; the ghost travels the latest',
  ],
} as const

export function buildNebulaBodies(
  snapshot: PalaceNebulaSnapshot,
  asOfMs = timestamp(snapshot.as_of),
  axis: NebulaAxis = 'keyword',
): NebulaBody[] {
  const active = snapshot.nodes.filter((node) => node.memory.status === 'active')
  const injections = active.map(injectionCount)
  const revisions = active.map((node) => Math.max(0, node.memory.revision))
  const families = memoryFamilies(snapshot, axis).map((members) => active
    .filter((node) => members.includes(node.memory.memory_id))
    .sort((a, b) => timestamp(a.memory.created_at) - timestamp(b.memory.created_at)
      || a.memory.memory_id.localeCompare(b.memory.memory_id))).filter((members) => members.length)
  // Each family keeps its sector; its members fill the middle 70%, so neighbouring families stand apart.
  const angles = new Map(families.flatMap((members, family) => members.map((node, order) => [
    node.memory.memory_id,
    -Math.PI / 2 + (family + 0.15 + 0.7 * (order + 0.5) / members.length) / families.length * Math.PI * 2,
  ] as const)))
  const hues = new Map(families.flatMap((members) => members.map((node) => [
    node.memory.memory_id, familyColor(members[0].memory.memory_id),
  ] as const)))

  const bodies = active.map((node, index) => {
    const injection = injections[index]
    const revision = revisions[index]
    const updated = timestamp(node.memory.updated_at)
    const ageDays = updated === 0 || asOfMs === 0
      ? Number.POSITIVE_INFINITY
      : Math.max(0, asOfMs - updated) / 86_400_000
    const orbit = 8 / (1 + injection), angle = angles.get(node.memory.memory_id)!
    const position = [Math.cos(angle) * orbit, Math.sin(angle) * orbit,
      spread(normalize(revision, revisions), 4)] as const
    const radius = 0.12 + 0.34 * Math.log2(injection + 1)
    const stretch = 1 + Math.min(revision, 12) * 0.015
    return {
      id: node.memory.memory_id,
      label: node.memory.label,
      kind: node.memory.kind,
      position,
      scale: [radius, radius * stretch, radius] as const,
      color: hues.get(node.memory.memory_id)!,
      recency_glow: 0.18 + 0.82 / (1 + ageDays / 14),
      injections: injection,
      pinned: node.memory.pin,
      in_current_context: node.in_current_context,
    }
  })
  // The busiest orbits shrink as their inhabitants grow. Fit the same ruler to
  // the closest angular neighbours, retaining relative sizes and a picking floor.
  const ordered = [...bodies].sort((a, b) => angles.get(a.id)! - angles.get(b.id)!)
  let ruler = 1
  for (let i = 0; ordered.length > 1 && i < ordered.length; i++) {
    const a = ordered[i], b = ordered[(i + 1) % ordered.length]
    const gap = Math.hypot(...a.position.map((v, k) => v - b.position[k]))
    ruler = Math.min(ruler, Math.max(0.08, 0.81 * gap / (a.scale[1] + b.scale[1])))
  }
  // Keep even the smallest point visible when the outer orbit sets the zoom.
  const outer = 8 / (1 + Math.min(...injections))
  const lift = Math.max(0, outer * 0.009 - Math.min(...bodies.map(body => body.scale[0])) * ruler)
  return bodies.map(body => {
    const [x, y, z] = body.scale
    const factor = ruler + lift / x
    return { ...body, scale: [x * factor, y * factor, z * factor] }
  })
}

export function buildNebulaEvents(snapshot: PalaceNebulaSnapshot, axis: NebulaAxis = 'keyword'): NebulaMemoryEvent[] {
  const asOf = timestamp(snapshot.as_of)
  const anchors = new Map(buildNebulaBodies({ ...snapshot, nodes: snapshot.nodes.map((node) => ({
    ...node, memory: { ...node.memory, status: 'active' },
  })) }, asOf, axis).map((body) => [body.id, body]))
  for (const body of buildNebulaBodies(snapshot, asOf, axis)) anchors.set(body.id, body)
  const raw = snapshot.nodes.flatMap((node) => node.revisions.map((revision) => ({
    node,
    revision,
    timestamp: timestamp(revision.ts),
  }))).sort((left, right) => (
    left.timestamp - right.timestamp ||
    left.node.memory.memory_id.localeCompare(right.node.memory.memory_id) ||
    left.revision.rev_uid.localeCompare(right.revision.rev_uid)
  ))
  const times = raw.map((event) => event.timestamp).filter(Boolean)
  return raw.map(({ node, revision, timestamp: eventTime }) => {
    const progress = !eventTime || times.length <= 1 ? 0.5 : normalizeRange(eventTime, times)
    const body = anchors.get(node.memory.memory_id)!
    const angle = progress * Math.PI * 2, radius = body.scale[1] + Math.min(0.15, body.scale[1] * 0.52)
    const eventClass = classifyRevision(revision)
    return {
      id: `${node.memory.memory_id}:${revision.rev_uid}`,
      memory_id: node.memory.memory_id,
      memory_label: node.memory.label,
      event_class: eventClass,
      reason: revision.reason ?? '',
      ts: revision.ts ?? '',
      position: [
        body.position[0] + Math.cos(angle) * radius,
        body.position[1] + Math.sin(angle) * radius,
        body.position[2] - (node.memory.revision - (revision.revision ?? node.memory.revision)) * 0.12,
      ],
      color: NEBULA_EVENT_COLORS[eventClass],
    }
  })
}

export function buildNebulaFilaments(
  snapshot: PalaceNebulaSnapshot,
  bodies: readonly NebulaBody[],
  axis: NebulaAxis = 'keyword',
): NebulaFilament[] {
  const positions = new Map(bodies.map((body) => [body.id, body.position]))
  // A shared-trait filament carries its family's hue, lifted toward white so the thin line reads.
  const hues = new Map(bodies.map((body) => [body.id, body.color.map((channel) => channel * 0.65 + 0.35) as unknown as readonly [number, number, number]]))
  const filaments: NebulaFilament[] = (snapshot.edges ?? []).flatMap((edge, index) => {
    const drawn = edge.kind === 'lineage' || (edge.kind === 'similarity' && axis === 'similarity')
    if (!drawn || edge.from_memory_id === edge.to_memory_id) return []
    const from = positions.get(edge.from_memory_id)
    const to = positions.get(edge.to_memory_id)
    if (from === undefined || to === undefined) return []
    return [{
      id: `${edge.kind}:${edge.from_memory_id}:${edge.to_memory_id}:${index}`,
      kind: edge.kind === 'lineage' ? 'lineage' : 'similarity',
      from,
      to,
      color: edge.kind === 'lineage' ? [0.96, 0.86, 0.74] : hues.get(edge.from_memory_id)!,
    } satisfies NebulaFilament]
  })
  const seen = new Set<string>()
  for (const [key, nodes] of sharedMemoryGroups(snapshot, axis)) {
    const members = nodes.filter((node) => positions.has(node.memory.memory_id))
      .sort((a, b) => injectionCount(b) - injectionCount(a) || a.memory.memory_id.localeCompare(b.memory.memory_id))
    for (let index = 1; index < members.length; index++) {
      const id = members[index].memory.memory_id, from = positions.get(id)!
      const distance = (node: PalaceMemoryNode) => positions.get(node.memory.memory_id)!
        .reduce((sum, value, axis) => sum + (value - from[axis]) ** 2, 0)
      for (const neighbor of members.slice(0, index).sort((a, b) => distance(a) - distance(b)).slice(0, 3)) {
        const other = neighbor.memory.memory_id, pair = [id, other].sort().join(':')
        if (seen.has(pair)) continue
        seen.add(pair)
        const kind = key.startsWith('thread:') ? 'thread' : 'keyword'
        filaments.push({ id: `${kind}:${pair}`, kind, from, to: positions.get(other)!,
          color: hues.get(id)! })
      }
    }
  }
  return filaments
}

function sharedMemoryGroups(snapshot: PalaceNebulaSnapshot, axis: NebulaAxis): Map<string, PalaceMemoryNode[]> {
  const groups = new Map<string, PalaceMemoryNode[]>()
  for (const node of snapshot.nodes) {
    const thread = node.memory.origin_thread_id ?? node.memory.thread_origin
    const keys = axis !== 'keyword' ? [] : (node.memory.keywords ?? []).map((keyword) => keyword.trim().toLowerCase())
      .filter(Boolean).map((keyword) => `keyword:${keyword}`)
    if (thread && axis === 'thread') keys.unshift(`thread:${thread}`)
    for (const key of new Set(keys)) groups.set(key, [...(groups.get(key) ?? []), node])
  }
  return groups
}

function memoryFamilies(snapshot: PalaceNebulaSnapshot, axis: NebulaAxis): string[][] {
  const graphIds = new Set(snapshot.nodes.map((node) => node.memory.memory_id))
  const adjacency = new Map([...graphIds].map((id) => [id, new Set<string>()]))
  for (const edge of snapshot.edges ?? []) {
    // Lineage always joins a family (a merge keeps its absorbed relatives); similarity only on its own axis.
    const joins = edge.kind === 'lineage' || (edge.kind === 'similarity' && axis === 'similarity')
    if (!joins || !graphIds.has(edge.from_memory_id) || !graphIds.has(edge.to_memory_id)) continue
    adjacency.get(edge.from_memory_id)?.add(edge.to_memory_id)
    adjacency.get(edge.to_memory_id)?.add(edge.from_memory_id)
  }
  for (const members of sharedMemoryGroups(snapshot, axis).values()) {
    for (let index = 1; index < members.length; index++) {
      const a = members[index - 1].memory.memory_id, b = members[index].memory.memory_id
      adjacency.get(a)?.add(b); adjacency.get(b)?.add(a)
    }
  }
  const visited = new Set<string>()
  const families: string[][] = []
  for (const id of [...graphIds].sort()) {
    if (visited.has(id)) continue
    const pending = [id]
    const members: string[] = []
    while (pending.length > 0) {
      const current = pending.pop()!
      if (visited.has(current)) continue
      visited.add(current)
      members.push(current)
      pending.push(...[...(adjacency.get(current) ?? [])].sort().reverse())
    }
    members.sort()
    families.push(members)
  }
  return families
}

export function buildNebulaCreatureFamilies(
  snapshot: PalaceNebulaSnapshot,
  bodies: readonly NebulaBody[],
  events: readonly NebulaMemoryEvent[],
  axis: NebulaAxis = 'keyword',
): NebulaCreatureFamily[] {
  const positions = new Map<string, readonly [number, number, number]>()
  for (const event of events) positions.set(event.memory_id, event.position)
  for (const body of bodies) positions.set(body.id, body.position)
  const families: NebulaCreatureFamily[] = []
  for (const members of memoryFamilies(snapshot, axis)) {
    const anchors = members.flatMap((member) => {
      const position = positions.get(member)
      return position === undefined ? [] : [position]
    })
    if (anchors.length === 0) continue
    const center = anchors.reduce<[number, number, number]>((sum, position) => {
      return [sum[0] + position[0], sum[1] + position[1], sum[2] + position[2]]
    }, [0, 0, 0]).map((value) => value / anchors.length) as [number, number, number]
    const familyEvents = events.filter((event) => members.includes(event.memory_id))
    const familyId = members.join(':')
    families.push({
      id: familyId,
      memory_ids: members,
      center,
      stipple_count: members.length > 1 ? members.length * 48 : 0,
      split_events: familyEvents.filter((event) => event.event_class === 'split').length,
      merge_events: familyEvents.filter((event) => event.event_class === 'merge').length,
      phase: ((stableHash(familyId) % 10_001) / 10_000) * Math.PI * 2,
      color: bodies.find((body) => members.includes(body.id))?.color ?? [0.9, 0.94, 1],
    })
  }
  return families
}

function classifyRevision(revision: RevisionTrailItem): NebulaEventClass {
  // Some snapshots supply only a revision ID. Show it without guessing an action.
  if (!revision.reason) return 'revision'
  const reason = revision.reason.toLowerCase()
  if (reason.includes('split')) return 'split'
  if (reason.includes('merge')) return 'merge'
  if (/tombstone|retire|delete|denied|loser/u.test(reason)) return 'delete'
  if (revision.parent_uid === null || revision.revision === 1) return 'add'
  return 'modify'
}

function injectionCount(node: PalaceMemoryNode): number {
  const value = Number(node.memory.stats.injections ?? 0)
  return Number.isFinite(value) ? Math.max(0, value) : 0
}

function timestamp(value: string | null | undefined): number {
  const parsed = value === null || value === undefined ? Number.NaN : Date.parse(value)
  return Number.isFinite(parsed) ? parsed : 0
}

function normalize(value: number, values: readonly number[]): number {
  const minimum = Math.min(...values, 0)
  const maximum = Math.max(...values, 0)
  return maximum === minimum ? 0.5 : (value - minimum) / (maximum - minimum)
}

function normalizeRange(value: number, values: readonly number[]): number {
  const minimum = Math.min(...values)
  const maximum = Math.max(...values)
  return maximum === minimum ? 0.5 : (value - minimum) / (maximum - minimum)
}

function spread(value: number, extent: number): number {
  return (value - 0.5) * extent
}

/** A family's hue, from its first member's id: the plate's blue-violet range, wide enough that neighbours differ. */
function familyColor(id: string): readonly [number, number, number] {
  const hue = (190 + stableHash(id) % 130) / 360
  return hslToRgb(hue, 0.82, 0.36)
}

function stableHash(value: string): number {
  let hash = 2_166_136_261
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index)
    hash = Math.imul(hash, 16_777_619)
  }
  return hash >>> 0
}

function hslToRgb(h: number, s: number, l: number): readonly [number, number, number] {
  const channel = (offset: number) => {
    const k = (offset + h * 12) % 12
    return l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1))
  }
  return [channel(0), channel(8), channel(4)]
}
