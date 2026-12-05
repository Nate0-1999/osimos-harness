import { useEffect, useState, type ReactNode } from 'react'
import { Button, Select, TextField } from './kit'
import { MemoryCard } from './MemoryCard'
import { useRackPlugin } from './rack'
import { conversationLabel, timeLabel, type Conversation } from './memoryConversations'
type Card = { memory_id: string; label: string; body: string; score: number | null; shown_as: string; outcome: string | null; contributions: Record<string, string | null>; delivered: boolean | null }
type Batch = { injection_id: string; cards: Card[] }
type Turn = { turn_id: string; timestamp: string | null; prompt: string; answer: string; injections: Batch[] }
type Choice = { memory_id: string; label: string; body: string }

export function ConversationPicker({ rows, selected, choose }: {rows: Conversation[]; selected: string; choose: (id: string) => void}) {
  if (!rows.length) return null
  const current = rows.find(row => row.thread_id === selected)
  const describe = (row: Conversation) => [row.session_id ?? row.thread_id, row.project, timeLabel(row.last_activity)].filter(Boolean).join(' · ')
  return <Select className="memory-conversation-picker" aria-label="Conversation" value={selected}
    aria-description={current && describe(current)} data-tooltip="Choose a memory conversation"
    data-tooltip-detail={current && describe(current)} onChange={e => choose(e.target.value)}>
    <option value="">Follow Threads</option>
    {rows.map(row => <option key={row.thread_id} value={row.thread_id} title={describe(row)} aria-description={describe(row)}>{conversationLabel(row)}</option>)}
  </Select>
}

export function ConversationMemory({ thread, review }: {thread: string; review: (post: string) => ReactNode}) {
  const { query, events } = useRackPlugin()
  const [turns, setTurns] = useState<Turn[]>([])
  const [current, setCurrent] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [loaded, setLoaded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [reviewing, setReviewing] = useState(false)
  const [reviewCount, setReviewCount] = useState<number | null>(null)
  const [finding, setFinding] = useState('')
  const [heads, setHeads] = useState<Choice[]>([])
  const [search, setSearch] = useState('')
  const [expanded, setExpanded] = useState(false)
  const turn = turns.find(t => t.turn_id === current) ?? turns.at(-1)
  useEffect(() => {
    let live = true
    void events.dispatch({ type: 'queue.load', thread_id: thread, birthplace: 'thread' }).then(result => {
      if (live && result && typeof result === 'object' && 'cards' in result && Array.isArray(result.cards)) {
        setReviewCount(result.cards.length)
      }
    }).catch(() => { if (live) setReviewCount(null) })
    return () => { live = false }
  }, [events, thread, refresh, reviewing])
  useEffect(() => {
    let live = true
    let pending = false
    const load = async () => {
      if (pending) return
      pending = true
      try {
        const result = await query.query({ resource: 'conversation_turns', thread_id: thread })
        if (live) {
          setTurns(result.data as unknown as Turn[])
          setLoaded(true)
          setError('')
        }
      } catch {
        if (live) setError('Could not read this conversation. Refresh to try again.')
      } finally {
        pending = false
      }
    }
    void load()
    const timer = window.setInterval(load, 15000)
    return () => { live = false; clearInterval(timer) }
  }, [thread, refresh, query])
  async function correct(batch: string, id: string, add: boolean) {
    setBusy(true); setError(''); setNotice('')
    try {
      await events.dispatch({ type: 'memory.correct', injection_id: batch, memory_id: id, signal: add ? 'mid_thread_added' : 'mid_thread_removed' })
      setFinding(''); setNotice('Feedback saved.'); setRefresh(n => n + 1)
    } catch { setError('Feedback could not be saved. Refresh this turn and try again.') }
    finally { setBusy(false) }
  }
  async function find(batch: string) {
    setBusy(true)
    try {
      const result = await query.query({ resource: 'palace_heads' })
      const graph = result.data as unknown as { nodes: { memory: Choice & { status: string } }[] }
      setHeads(graph.nodes.map(n => n.memory).filter(m => m.status === 'active'))
      setFinding(batch); setSearch('')
    } catch { setError('Could not read Palace memories. Try again.') }
    finally { setBusy(false) }
  }
  return <section className="conversation-memory" aria-label="Conversation memory">
    <div className="memory-panel__toolbar">
      {turn && <Select aria-label="Turn" value={turn.turn_id} onChange={e => { setCurrent(e.target.value); setFinding(''); setExpanded(false); setNotice('') }}>
        {turns.map(t => <option key={t.turn_id} value={t.turn_id}>{timeLabel(t.timestamp)} · {t.prompt || 'Recorded turn'}</option>)}
      </Select>}
      <Button type="button" aria-pressed={reviewing} onClick={() => setReviewing(v => !v)}>Review{!reviewing && reviewCount !== null && ` (${reviewCount})`}</Button>
      <Button action="refresh" iconOnly type="button" data-tooltip="Refresh conversation" onClick={() => setRefresh(n => n + 1)} />
    </div>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {reviewing ? review(turns.filter(t => t.answer).at(-1)?.answer ?? '') : <>
      {!turn && <p>{loaded ? 'No turns recorded.' : 'Reading turns…'}</p>}
      {turn?.answer && <section aria-label="Stored answer"><h3>Answer</h3><p className="viewer-answer">{expanded ? turn.answer : turn.answer.slice(0, 320)}{!expanded && turn.answer.length > 320 && '…'}</p>
        {turn.answer.length > 320 && <Button type="button" onClick={() => setExpanded(v => !v)} aria-expanded={expanded}>{expanded ? 'Collapse answer' : 'Expand answer'}</Button>}</section>}
      {turn && !turn.injections.length && <p>No injection recorded.</p>}
      {turn?.injections.map(batch => <section key={batch.injection_id} aria-label="Recorded injection">
        {!batch.cards.some(card => card.delivered || ['injected', 'pinned'].includes(card.shown_as)) && <p>No memories selected.</p>}
        {batch.cards.map(card => {
          const selected = ['injected', 'pinned'].includes(card.shown_as)
          const used = card.delivered === true
          const add = card.outcome === null ? !selected : card.outcome.startsWith('removed:') ||
            ['mid_thread_removed', 'auto_exited', 'budget_cut'].includes(card.outcome)
          const action = add ? 'Should have been injected' : 'Shouldn’t have been injected'
          const inContext = used || (card.delivered === null && selected && !add)
          const decision = used ? 'Injected' : selected ? (inContext ? 'Selected' : 'Not delivered') : card.shown_as.replaceAll('_', ' ')
          const status = [decision, card.outcome?.replaceAll('_',' ')].filter(Boolean).join(' · ')
          return <MemoryCard key={card.memory_id} memoryId={card.memory_id} label={card.label} body={card.body} score={card.score}
            tone={inContext ? 'context' : 'near-miss'} status={status} contributions={card.score === null ? undefined : card.contributions}
            actions={<Button action={add ? 'add' : 'remove'} iconOnly type="button" disabled={busy} aria-label={action}
              data-tooltip={action} onClick={() => void correct(batch.injection_id, card.memory_id, add)} />} />
        })}
        <Button action="search" type="button" disabled={busy} onClick={() => void find(batch.injection_id)}>Find memory</Button>
        {finding === batch.injection_id && <div><TextField autoFocus aria-label="Find memory" placeholder="Search Palace memories" value={search} onChange={e => setSearch(e.target.value)} />
          <Button type="button" onClick={() => setFinding('')}>Cancel</Button>
          {heads.filter(h => !batch.cards.some(c => c.memory_id === h.memory_id) && (h.label+' '+h.body).toLowerCase().includes(search.toLowerCase())).map(h =>
            <MemoryCard key={h.memory_id} memoryId={h.memory_id} label={h.label} body={h.body} actions={<Button action="add" iconOnly disabled={busy} aria-label="Should have been injected" data-tooltip="Should have been injected" onClick={() => void correct(batch.injection_id,h.memory_id,true)} />} />)}
        </div>}
      </section>)}
    </>}
  </section>
}
