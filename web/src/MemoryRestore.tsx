import { useRef, useState } from 'react'
import { Button, Select } from './kit'
import { failureMessage, responseFailure } from './requestFailure'

type MemoryChange = { memory_id: string; label: string; current_revision: number; candidate_revision: number | null }
type Backup = { backup_id: string; created_at: string; reason: 'manual' | 'pre_migration' }
type RestorePreview = {
  backup_id: string
  manifest: {
    memories_returned: MemoryChange[]
    memories_lost: MemoryChange[]
    edits_reverted: MemoryChange[]
    pins_undone: MemoryChange[]
    event_counts: { table: string; current: number; candidate: number }[]
  }
}
const EVENT_NAMES: Record<string, string> = {
  memory_revision: 'Memory edits',
  injection_event: 'Memory selections',
  spend_event: 'Spend records',
  approval_decision: 'Review decisions',
  scorer_activation: 'Scoring changes',
  spend_reconciliation: 'Bill checks',
}

/** D.2 092: preview the real restore manifest before the existing stopped-app ritual. */
export function MemoryRestore() {
  const dialog = useRef<HTMLDialogElement>(null)
  const [backups, setBackups] = useState<Backup[] | null>(null)
  const [backup, setBackup] = useState('')
  const [preview, setPreview] = useState<RestorePreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [copyStatus, setCopyStatus] = useState('')
  // FL-168: the pop-up lists this home's backups, newest first; nobody types an ID.
  async function open() {
    dialog.current?.showModal()
    setBackups(null)
    setPreview(null)
    setError('')
    setCopyStatus('')
    try {
      const response = await fetch('/v1/restore/backups')
      if (!response.ok) throw await responseFailure(response)
      const body = await response.json()
      setBackups(body.backups)
      setBackup(body.backups[0]?.backup_id ?? '')
    } catch (failure) {
      setError(failureMessage(failure, 'Backups could not be loaded. Close this preview and try again.'))
    }
  }
  async function inspect() {
    setBusy(true)
    setPreview(null)
    setError('')
    setCopyStatus('')
    try {
      const response = await fetch(`/v1/restore/${encodeURIComponent(backup.trim())}/preview`, { method: 'POST' })
      if (!response.ok) throw await responseFailure(response)
      const body = await response.json()
      setPreview(body)
    } catch (failure) {
      setError(failureMessage(failure, 'The backup could not be previewed. Select it and try again.'))
    } finally {
      setBusy(false)
    }
  }
  return <section>
    <h2>Memory restore</h2>
    <div className="app-settings-actions"><Button action="restore" type="button" data-tooltip-detail="Preview a local Palace backup before restoring anything." onClick={() => void open()}>Restore memories</Button></div>
    <dialog ref={dialog} className="memory-restore-dialog" aria-labelledby="memory-restore-title">
      <h2 id="memory-restore-title">Roll back these memories?</h2>
      {backups?.length === 0 && <p>Run <code>osimos backup</code> to add a backup.</p>}
      {backups !== null && backups.length > 0 && <label>Backup <Select data-tooltip-detail="The backup to roll back to, newest first." value={backup} disabled={busy} onChange={(event) => {
        setBackup(event.target.value); setPreview(null); setError(''); setCopyStatus('')
      }}>{backups.map((item) => <option key={item.backup_id} value={item.backup_id}>
        {new Date(item.created_at).toLocaleString()} · {item.reason === 'manual' ? 'manual' : 'before an update'}
      </option>)}</Select></label>}
      {backups !== null && backups.length > 0 && <Button action="preview" type="button" data-tooltip-detail="Show what this backup would change. Nothing is restored yet." disabled={busy || !backup.trim()} onClick={() => void inspect()}>{busy ? 'Inspecting…' : 'Preview memories'}</Button>}
      {error && <p role="alert">{error}</p>}
      {preview && <>
        {([
          ['Memories that come back', preview.manifest.memories_returned],
          ['Memories lost', preview.manifest.memories_lost],
          ['Edits reverted', preview.manifest.edits_reverted],
          ['Pins undone', preview.manifest.pins_undone],
        ] as const).map(([heading, memories]) => <section key={heading}>
          <h3>{heading} · {memories.length}</h3>
          {memories.length === 0 ? <p>Choose a backup with changes to fill this list.</p> : <ul>{memories.map((memory) => <li key={memory.memory_id}>
            <strong>{memory.label}</strong>
          </li>)}</ul>}
        </section>)}
        <table aria-label="Records" style={{ borderSpacing: '0.75rem 0.25rem', textAlign: 'end' }}>
          <thead><tr><th scope="col" style={{ textAlign: 'start' }}>Records</th><th scope="col">Now</th><th scope="col">After restore</th></tr></thead>
          <tbody>{preview.manifest.event_counts.map((count) => <tr key={count.table}>
            <th scope="row" style={{ textAlign: 'start' }}>{EVENT_NAMES[count.table] ?? 'Other records'}</th>
            <td>{count.current}</td><td>{count.candidate}</td>
          </tr>)}</tbody>
        </table>
        <p>Stop Osimos, then run the copied restore command.</p>
        <Button type="button" data-tooltip-detail="Copy the command for this backup; it rechecks the list and asks before restoring." onClick={() => {
          setCopyStatus('')
          void navigator.clipboard.writeText(`osimos restore ${preview.backup_id}`)
            .then(() => setCopyStatus('Restore command copied.'))
            .catch(() => setCopyStatus('The command could not be copied. Allow clipboard access and try again.'))
        }}>Copy restore command</Button>
        {copyStatus && <p role="status">{copyStatus}</p>}
        <p>Restoring uses a command so Osimos stays stopped while the Palace is replaced.</p>
      </>}
      <Button action="close" type="button" data-tooltip-detail="Close without restoring anything." onClick={() => dialog.current?.close()} />
    </dialog>
  </section>
}
