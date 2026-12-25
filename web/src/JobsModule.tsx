import { useCallback, useEffect, useRef, useState } from 'react'
import { useRackPlugin, type RackAction } from './rack'
import type { JsonValue } from './protocol'
import './assets/jobs.css'
import { Button, Confirm } from './kit'
import { failureMessage, serverMessage } from './requestFailure'
import { RequestForm } from './SwarmRequest'

// A-084: a job saved from a bundle folder carries its digest, tools and key names; allow is what it may cross unattended.
type Bundle = { digest: string; tools: { name: string; summary: string }[]; keys: string[] }
type Definition = { name: string; prompt: string; folder: string; model_policy: string; tools: string; memory_scope: string; budget_usd: string; exit_condition: string; cron: string | null; trigger: string | null; trigger_path: string | null; allow?: string[]; bundle?: Bundle | null; request_timeout_seconds?: number }
type Job = { job_id: string; definition: Definition; revision: number; enabled: boolean; next_run_at: string | null; check_error?: string; result_notices?: string[] }
type Run = { run_id: string; job_id: string; thread_id: string; started_at: string; finished_at: string | null; state: string; verdict: string | null; spend_usd: string; unpriced_lines: number; request?: { input: string; sender: string; revision: number; deadline: string } }
type Snapshot = { jobs: Job[]; runs: Run[]; scheduler_error: string | null; result_notices?: string[]; palace_unavailable?: boolean; pending_results?: { job_id: string; name: string; state: string; verdict: string }[] }
type Tier = { error?: string; workflows: Record<string, { digest: string | null; verdict: string; attempted_digest?: string; enabled: boolean; proven?: boolean }> }
// M4VW: every time in the module reads in UTC, the zone its cron schedules are written in.
const time = (value: string | null) => value ? `${new Date(value).toLocaleString('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })} UTC` : '—'
const spend = (runs: Run[]) => `$${runs.reduce((sum, run) => sum + Number(run.spend_usd), 0).toFixed(5)}${runs.some(run => run.unpriced_lines > 0) ? ' + unpriced' : ''}`

export function JobsModule() {
  const { query, events } = useRackPlugin()
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [tiers, setTiers] = useState<Record<string, Tier>>({})
  const [failure, setFailure] = useState<string | null>(null)
  const [loadFailure, setLoadFailure] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const [approval, setApproval] = useState<Definition | null>(null)
  const load = useCallback(async () => {
    try {
      const result = await query.query({ resource: 'jobs', as_of: 'now' })
      if (!result.data || typeof result.data !== 'object' || !('jobs' in result.data) || !('runs' in result.data)) throw new Error('Jobs are unavailable.')
      setSnapshot(result.data as unknown as Snapshot)
      setLoadFailure(null)
    } catch (error) { setLoadFailure(failureMessage(error, 'Jobs could not be loaded. Wait for the next refresh or reload.')) }
  }, [query])
  useEffect(() => {
    const initial = setTimeout(() => void load(), 0)
    const timer = setInterval(() => void load(), 2000)
    return () => { clearTimeout(initial); clearInterval(timer) }
  }, [load])
  const loadTiers = useCallback(async () => {
    try {
      const result = await query.query({ resource: 'targets', as_of: 'now' })
      setTiers(result.data as unknown as Record<string, Tier>)
    } catch { /* Local jobs remain usable when the deployment view is unavailable. */ }
  }, [query])
  useEffect(() => {
    const initial = setTimeout(() => void loadTiers(), 0)
    const timer = setInterval(() => void loadTiers(), 10000)
    return () => { clearTimeout(initial); clearInterval(timer) }
  }, [loadTiers])
  async function act(action: RackAction) {
    setBusy(true)
    try {
      await events.dispatch(action)
      setFailure(null); await load(); await loadTiers()
    }
    catch (error) { setFailure(failureMessage(error, 'The job was not changed. Check its settings and try again.')) }
    finally { setBusy(false) }
  }
  const selectedJob = snapshot?.jobs.find(job => job.job_id === selected)
  const runs = snapshot?.runs.filter(run => run.job_id === selected).sort((a, b) => b.started_at.localeCompare(a.started_at)) ?? []
  return <section className="jobs-instrument" aria-label="Jobs monitor">
    <header><h1>Jobs</h1>
      <Button action="import" type="button" data-tooltip-detail="Load a saved workflow from a JSON file." disabled={busy} onClick={() => file.current?.click()}>Import recipe</Button>
      <input hidden ref={file} type="file" accept=".json,application/json" onChange={async event => {
        const selectedFile = event.target.files?.[0]
        event.target.value = ''
        if (!selectedFile) return
        try {
          const recipe = JSON.parse(await selectedFile.text())
          if (recipe?.request_timeout_seconds) setApproval(recipe)
          else await act({ type: 'jobs.save', definition: recipe as JsonValue, expected_revision: 0, enabled: true })
        }
        catch (error) { setFailure(failureMessage(error, 'The recipe could not be read. Choose a valid recipe JSON file.')) }
      }} />
    </header>
    {approval && <Confirm question={`Approve ${approval.name} for local requests?`}
      lost={`Enhanced planning · text-only workers · ${approval.model_policy} · $${approval.budget_usd} · ${approval.request_timeout_seconds}s`}
      onNo={() => setApproval(null)} onYes={() => {
        void act({ type: 'jobs.save', definition: approval, expected_revision: 0, enabled: true, grants_confirmed: true })
        setApproval(null)
      }} />}
    {(failure || loadFailure || snapshot?.scheduler_error) && <p role="alert">{failure || loadFailure || serverMessage(snapshot?.scheduler_error, 'Scheduled jobs could not run. Check the Jobs log and reload.')}</p>}
    {snapshot?.pending_results?.map(result => <p role="status" key={result.job_id}>{result.name} · {result.state}. {result.verdict} Waiting for the Palace to confirm.</p>)}
    {snapshot?.result_notices?.map(notice => <p role="status" key={notice}>{notice}</p>)}
    {Object.keys(tiers).length > 1 && <div className="jobs-scroll"><table aria-label="Workflow tiers">
      <thead><tr><th>Workflow</th>{Object.keys(tiers).map(tier => <th key={tier}>{tier}</th>)}</tr></thead>
      <tbody>{Array.from(new Set(Object.values(tiers).flatMap(tier => Object.keys(tier.workflows)))).filter(name => !selectedJob || name === selectedJob.definition.name).map(name => <tr key={name}>
        <td>{name}</td>{Object.entries(tiers).map(([tier, state]) => {
          const release = state.workflows[name]
          const canPush = tier !== 'local' && !state.error && !!snapshot?.jobs.some(job => job.definition.name === name && job.definition.bundle)
          const canPromote = tier !== 'local' && tier !== 'stage' && !state.error && tiers.stage?.workflows[name]?.proven && tiers.stage.workflows[name].enabled
          return <td key={tier}><code title={release?.digest ?? undefined}>{release?.digest?.slice(7, 19) ?? '—'}</code><small>{state.error ? serverMessage(state.error, 'Delivery could not be read. Reload to try again.') : (release ? `${release.verdict} · ${release.enabled ? 'enabled' : 'paused'}` : 'Push a bundle to add a release.')}</small>
            {release?.attempted_digest && release.attempted_digest !== release.digest && <small>Last proof: {release.attempted_digest.slice(7, 19)}</small>}
            {(canPush || canPromote) && <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', marginTop: '0.25rem' }}>
              {canPush && <Button type="button" disabled={busy} aria-label={`Push to ${tier}`} data-tooltip-detail="Send this local bundle; enable only after its proof passes." onClick={() => void act({ type: 'jobs.deliver', workflow: name, target: tier, action: 'push' })}>Push</Button>}
              {canPromote && <Button type="button" disabled={busy} aria-label={`Promote to ${tier}`} data-tooltip-detail="Send the exact bundle proven on stage; prove it again here." onClick={() => void act({ type: 'jobs.deliver', workflow: name, target: tier, action: 'promote' })}>Promote</Button>}
            </div>}
          </td>
        })}
      </tr>)}</tbody>
    </table></div>}
    {!snapshot ? !loadFailure && <p role="status">Loading jobs…</p> : snapshot.palace_unavailable ? null : snapshot.jobs.length === 0 ? <p title="Save a recipe with osimos jobs save recipe.json; include its prompt, folder, model policy, tools, memory scope, budget and exit check.">Import a recipe to add a job.</p> : <div className="jobs-scroll"><table>
      <thead><tr><th>Workflow</th><th>Next run</th><th>Last run</th><th>State</th><th>Spend</th><th>Exit verdict</th><th>Run</th></tr></thead>
      {snapshot.jobs.map(job => {
        const history = snapshot.runs.filter(run => run.job_id === job.job_id).sort((a, b) => b.started_at.localeCompare(a.started_at))
        const last = history[0]
        const active = history.find(run => ['running', 'waiting', 'awaiting acknowledgement'].includes(run.state))
        return <tbody key={job.job_id}><tr data-selected={job.job_id === selected || undefined}>
          <td><Button type="button" data-tooltip-detail="Show this job's prompt, settings and run history." onClick={() => setSelected(job.job_id)}>{job.definition.name}</Button><small>{job.definition.cron ? `${job.definition.cron} UTC` : job.definition.trigger ? `On ${job.definition.trigger} change` : 'On demand'}{!job.enabled ? ' · paused' : ''}{job.definition.bundle ? ` · bundle ${job.definition.bundle.digest.slice(7, 19)}` : ''}</small></td>
          <td>{time(job.next_run_at)}</td><td>{time(last?.started_at ?? null)}</td>
          <td data-state={job.check_error ? 'failed' : last?.state}>{job.check_error ? 'Check failed' : last?.state ?? 'Ready'}</td><td>{spend(history)}</td><td>{job.check_error ?? last?.verdict ?? '—'}</td>
          <td><Button action="run" iconOnly variant="primary" type="button" data-tooltip-detail="Start this job once, outside its schedule." disabled={busy || !!active} onClick={() => job.definition.request_timeout_seconds ? setSelected(job.job_id) : void act({ type: 'jobs.run', job_id: job.job_id })}>Run now</Button></td>
        </tr>{job.result_notices?.map((notice, index) => <tr key={index}><td colSpan={7}>{notice}</td></tr>)}</tbody>
      })}
    </table></div>}
    {selectedJob && <aside>
      <header><h2>{selectedJob.definition.name}</h2><Button action={selectedJob.enabled ? "pause" : "run"} type="button" data-tooltip-detail="Pause or resume this job's schedule; Run now still works." disabled={busy} onClick={() => void act({ type: 'jobs.save', job_id: selectedJob.job_id, definition: selectedJob.definition, expected_revision: selectedJob.revision, enabled: !selectedJob.enabled })}>{selectedJob.enabled ? 'Pause schedule' : 'Resume schedule'}</Button></header>
      <p>{selectedJob.definition.prompt}</p>
      {selectedJob.definition.request_timeout_seconds && <RequestForm key={selectedJob.job_id} jobId={selectedJob.job_id} enabled={selectedJob.enabled} reload={load} />}
      <dl>{Object.entries({ Folder: selectedJob.definition.folder, Model: selectedJob.definition.model_policy, Tools: selectedJob.definition.tools, Memory: selectedJob.definition.memory_scope, 'Run budget': `$${selectedJob.definition.budget_usd}`, 'Exit check': selectedJob.definition.exit_condition, ...(selectedJob.definition.bundle ? { Bundle: selectedJob.definition.bundle.digest, 'Bundle tools': selectedJob.definition.bundle.tools.map(tool => `${tool.name} — ${tool.summary}`).join('; ') || '—', 'Vault keys': selectedJob.definition.bundle.keys.join(', ') || '—' } : {}), ...(selectedJob.definition.allow?.length ? { 'Crosses unattended': selectedJob.definition.allow.join(', ') } : {}) }).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      <ol className="jobs-timeline" aria-label="Run history">{runs.map(run => <li key={run.run_id} data-state={run.state}>
        {run.request && <details><summary>Request · revision {run.request.revision}</summary><p>{run.request.input}</p><small>Sender {run.request.sender} · Deadline {time(run.request.deadline)}</small></details>}
        <time>{time(run.started_at)}</time><strong>{run.state}</strong><span>{spend([run])}</span><p>{run.verdict ?? 'In progress'}</p>
        <Button action="thread" iconOnly type="button" data-tooltip-detail="Open the conversation this run wrote." onClick={() => void act({ type: 'thread.select', thread_id: run.thread_id })} />
        {['running', 'waiting'].includes(run.state) && <Button action="stop" iconOnly variant="danger" type="button" data-tooltip-detail="Stop this run now; its work so far is kept." disabled={busy} onClick={() => void act({ type: 'jobs.stop', run_id: run.run_id })}>Stop run</Button>}
      </li>)}</ol>
    </aside>}
  </section>
}
