// Set by the daemon in both the Stage document and its isolated rack frames.
export const memoryAvailable = globalThis.document?.documentElement?.dataset?.memory !== 'off'

const palaceModules = new Set(['memory', 'gate', 'thread_end', 'palace_state', 'palace_queue',
  'memory_graph', 'palace_nebula', 'injection_console', 'vitals', 'spend_strip', 'jobs'])

export function moduleAvailable(id: string) {
  return memoryAvailable || !palaceModules.has(id)
}
