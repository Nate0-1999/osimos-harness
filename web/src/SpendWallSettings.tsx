import { memoryAvailable } from './memoryAvailable.ts'
import { useEffect, useState } from 'react'
import { Button, TextField } from './kit'
import { failureMessage, responseFailure } from './requestFailure'

export function SpendWallSettings() {
  const [run, setRun] = useState('')
  const [day, setDay] = useState('')
  const [savedDay, setSavedDay] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [status, setStatus] = useState('Reading spend walls…')
  useEffect(() => {
    fetch('/v1/spend-walls').then(async (response) => {
      if (!response.ok) throw await responseFailure(response)
      const value = await response.json()
      setRun(value.run_usd ?? '')
      setDay(value.day_usd ?? '')
      setSavedDay(value.day_usd ?? '')
      setLoaded(true)
      setStatus('')
    }).catch((error: unknown) => setStatus(failureMessage(error, 'Spend walls could not be loaded. Reload to try again.')))
  }, [])
  async function save() {
    setStatus('')
    try {
      const response = await fetch('/v1/spend-walls', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ run_usd: run || null, day_usd: day || null }),
      })
      if (!response.ok) throw await responseFailure(response)
      setSavedDay(day)
      setStatus('Spend walls saved.')
    } catch (error) { setStatus(failureMessage(error, 'Spend walls were not saved. Enter positive dollar limits and try again.')) }
  }
  return <section className="agent-policy-settings">
    <h2>Spend walls · USD</h2>
    <form className="spend-wall-form" onSubmit={(event) => { event.preventDefault(); void save() }}>
      <label>Per run<TextField aria-label="Per-run spend wall USD" data-tooltip-detail="Leave blank for no limit. Pause a run when its reported spend reaches this; a request already underway can finish past it." type="number" min="0.000001" step="any" value={run} disabled={!loaded} onChange={(event) => setRun(event.target.value)} /></label>
      {(memoryAvailable || savedDay !== '') && <label>Per UTC day<TextField aria-label="Daily spend wall USD" data-tooltip-detail="Leave blank for no limit. Pause ordinary runs at this spend; the day resets at midnight UTC." type="number" min="0.000001" step="any" value={day} disabled={!loaded} onChange={(event) => setDay(event.target.value)} /></label>}
      <Button action="save" variant="primary" data-tooltip-detail="Save both limits; paused runs recheck them." disabled={!loaded} type="submit">Save spend walls</Button>
    </form>
    <p role="status">{status}</p>
  </section>
}
