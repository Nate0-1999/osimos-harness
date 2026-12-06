import { memoryAvailable } from './memoryAvailable.ts'
import { useEffect, useState } from 'react'
import type { AttunementTarget } from './attunement'

export type Conversation = { thread_id: string; host: string; session_id: string | null; project: string | null; first_prompt: string | null; last_activity: string | null }
export function timeLabel(date: string | null) {
  return date ? new Date(date).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : 'Date unavailable'
}

export function conversationLabel(row: Conversation) {
  const tool = ({ codex: 'Codex', 'claude-code': 'Claude Code', harness: 'Harness' } as Record<string, string>)[row.host] ?? row.host
  const folder = row.project?.split(/[\\/]/).filter(Boolean).at(-1)
  return [tool, folder, row.first_prompt?.trim() || timeLabel(row.last_activity)].filter(Boolean).join(' · ')
}

export function conversationTarget(row: Conversation): AttunementTarget {
  return { kind: 'thread', id: row.thread_id, thread_ids: [row.thread_id], name: conversationLabel(row), source_instance_id: 'memory_conversations' }
}

export function useMemoryCatalog() {
  const [rows, setRows] = useState<Conversation[]>([])
  const [selected, setSelected] = useState('')
  useEffect(() => {
    if (!memoryAvailable) return
    const controller = new AbortController()
    let pending = false
    const load = async () => {
      if (pending) return
      pending = true
      try {
        const response = await fetch('/v1/conversations', { signal: controller.signal })
        if (response.ok) {
          const result = await response.json()
          if (Array.isArray(result) && !controller.signal.aborted) {
            setRows(previous => JSON.stringify(previous) === JSON.stringify(result) ? previous : result)
          }
        }
      } catch { /* Follow Threads also works with an older or disconnected Palace. */ }
      finally { pending = false }
    }
    void load()
    const timer = window.setInterval(load, 15000)
    window.addEventListener('focus', load)
    return () => { controller.abort(); clearInterval(timer); window.removeEventListener('focus', load) }
  }, [])
  return { rows, selected, setSelected }
}

