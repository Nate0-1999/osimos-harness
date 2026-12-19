import { memoryAvailable } from './memoryAvailable.ts'
import { useEffect, useState } from 'react'
import { AgentPolicies } from './AgentPolicies'
import { Button, ConfirmButton, Select, TextArea } from './kit'
import { failureMessage, responseFailure } from './requestFailure'

type Side = 'harness' | 'memory'
type Prompt = {
  id: string, agent: string, name: string, editable: boolean, default: string, text: string,
  template: string, base_hash: string, edited: boolean, newer_default: boolean,
  fixed_text: string, required: string[], diff: ['same' | 'added' | 'removed', string][],
}
const sides: Side[] = memoryAvailable ? ['harness', 'memory'] : ['harness']
const labels = { harness: 'Harness', memory: 'Memory' }
const roles: Record<string, string> = {
  Chat: 'chat', 'Sub-agent': 'subagent', 'Symphony judge': 'judge', Curator: 'curator', Extractor: 'extractor',
}

export function PromptComparison({ diff }: { diff: Prompt['diff'] }) {
  return <div className="prompt-diff" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 15rem), 1fr))' }}>
      <div><strong>− My active prompt</strong><pre>{diff.map(([op, value], i) =>
        op === 'removed' ? <del key={i}>{value}</del> : op === 'same' ? value : null)}</pre></div>
      <div><strong>+ Current default</strong><pre>{diff.map(([op, value], i) =>
        op === 'added' ? <ins key={i}>{value}</ins> : op === 'same' ? value : null)}</pre></div>
    </div>
}

function PromptEditor({ prompt, side, saved }: { prompt: Prompt, side: Side, saved: (p: Prompt) => void }) {
  const [mode, setMode] = useState<'view' | 'edit' | 'diff'>('view')
  const [draft, setDraft] = useState(prompt.text)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  async function save(text: string | null) {
    setMessage('')
    if (text !== null) {
      const missing = prompt.required.find(slot => !text.includes(slot))
      const rule = !text.trim() ? 'cannot be blank.' : [...text].length > 16384 ? 'must be at most 16,384 characters.' : missing ? `must contain ${missing}.` : null
      if (rule) { setMessage(`${prompt.name} ${rule}`); return }
    }
    setBusy(true)
    try {
      const response = await fetch(`/v1/agent-prompts/${side}/${encodeURIComponent(prompt.id)}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, base_hash: prompt.base_hash }),
      })
      if (!response.ok) throw await responseFailure(response)
      const result: Prompt = await response.json()
      saved(result)
      setDraft(result.text)
      setMode('view')
      setMessage(text === null ? 'Default restored.' : 'Saved for future runs.')
    } catch (error) {
      setMessage(failureMessage(error, `${prompt.name} could not be saved. Try again.`))
    } finally { setBusy(false) }
  }
  return <div className="prompt-editor">
    {prompt.edited && mode !== 'edit' && <div className="app-settings-actions">
      <Button aria-pressed={mode === 'view'} onClick={() => setMode('view')}>My prompt</Button>
      <Button aria-pressed={mode === 'diff'} onClick={() => setMode('diff')}>Compare with default</Button>
    </div>}
    {mode === 'edit' ? <label>{prompt.name}
      <TextArea autoFocus rows={8} value={draft} onChange={e => setDraft(e.target.value)} />
    </label> : mode === 'diff' ? <PromptComparison diff={prompt.diff} /> : <pre className="prompt-copy">{prompt.edited ? prompt.text : prompt.template}</pre>}
    {prompt.fixed_text && <details><summary>Fixed instructions and response format</summary><pre>{prompt.fixed_text}</pre></details>}
    {mode === 'edit' && <div className="app-settings-actions">
      <Button action="save" variant="primary" disabled={busy} onClick={() => void save(draft)}>Save prompt</Button>
      <Button disabled={busy} onClick={() => { setDraft(prompt.text); setMode('view'); setMessage('') }}>Cancel</Button>
    </div>}
    {mode !== 'edit' && prompt.editable && <div className="app-settings-actions">
      <Button action="edit" onClick={() => { setMode('edit'); setMessage('') }}>Edit prompt</Button>
      {prompt.edited && <ConfirmButton action="restore" disabled={busy}
        question={`Restore the default for ${prompt.name}?`} lost="Your saved wording will be removed."
        onConfirm={() => void save(null)}>Restore default</ConfirmButton>}
    </div>}
    {message && <p role="status">{message}</p>}
  </div>
}

export function AgentPrompts() {
  const [items, setItems] = useState<Record<Side, Prompt[]>>({ harness: [], memory: [] })
  const [errors, setErrors] = useState<Partial<Record<Side, string>>>({})
  const [selection, setSelection] = useState('harness/Chat')
  const [open, setOpen] = useState<string | null>(null)
  useEffect(() => {
    const abort = new AbortController()
    for (const side of sides) {
      fetch(`/v1/agent-prompts/${side}`, { signal: abort.signal })
        .then(async response => {
          if (!response.ok) throw await responseFailure(response)
          const prompts: Prompt[] = await response.json()
          if (!abort.signal.aborted) setItems(prev => ({ ...prev, [side]: prompts }))
        }).catch(() => {
          if (!abort.signal.aborted) setErrors(prev => ({ ...prev, [side]: `${labels[side]} prompts are unavailable. Reopen Settings to retry.` }))
        })
    }
    return () => abort.abort()
  }, [])
  const slash = selection.indexOf('/')
  const side = selection.slice(0, slash) as Side
  const agent = selection.slice(slash + 1)
  const agents = (s: Side) => [...new Set([...Object.keys(roles).filter(name => (['Curator', 'Extractor'].includes(name) ? 'memory' : 'harness') === s), ...items[s].map(p => p.agent)])]
  function select(value: string) { setOpen(null); setSelection(value) }
  function saved(result: Prompt) { setItems(prev => ({ ...prev, [side]: prev[side].map(p => p.id === result.id ? result : p) })) }
  return <div className="prompt-settings">
    <nav aria-label="Agents">{sides.map(s => <div key={s}><h2>{labels[s]}</h2>{agents(s).map(name =>
      <button type="button" key={name} aria-current={selection === s + '/' + name} onClick={() => select(s + '/' + name)}>{name}</button>)}</div>)}</nav>
    <div className="prompt-role">
      <Select className="prompt-picker" aria-label="Choose an agent" value={selection} onChange={e => select(e.target.value)}>
        {sides.map(s => <optgroup key={s} label={labels[s]}>{agents(s).map(name => <option key={name} value={s + '/' + name}>{name}</option>)}</optgroup>)}
      </Select>
      <small>{labels[side]}</small><h2>{agent}</h2>
      {roles[agent] && <AgentPolicies key={agent} roleFilter={roles[agent]} />}
      <h3>Prompts</h3>
      {memoryAvailable && agent === 'Chat' && <Button onClick={() => { select('memory/Memory injection'); setOpen('inject.intro') }}>View recalled memory instructions</Button>}
      {agent === 'Compaction' && <p>{items[side].find(p => p.id === 'compaction.summary')?.fixed_text}</p>}
      {sides.map(s => errors[s] && <p key={s} role="status">{errors[s]}</p>)}
      {!items[side].length && !errors[side] && <p role="status">Loading prompts…</p>}
      {items[side].filter(p => p.agent === agent || (agent === 'Document seeding' && p.id === 'remember.repair')
        || (agent === 'Symphony judge' && ['symphony.components', 'symphony.context'].includes(p.id))).map(p =>
        <div className="prompt-row" key={p.id}>
          <button type="button" className="prompt-toggle" aria-expanded={open === p.id} onClick={() => setOpen(open === p.id ? null : p.id)}>
            <span>{open === p.id ? '▾' : '▸'} &nbsp;{p.name}</span><small>{p.newer_default ? 'Newer default' : p.edited ? 'Edited' : p.editable ? 'Default' : 'Fixed'}</small>
          </button>
          {open === p.id && <PromptEditor prompt={p} side={side} saved={saved} />}
        </div>)}
    </div>
  </div>
}
