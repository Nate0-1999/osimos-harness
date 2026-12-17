import { useEffect, useState } from 'react'
import { createHostPluginApi, RACK_MANIFESTS, useOptionalRackPlugin } from './rack'
import { Button, Select, TextArea } from './kit'
import { modelLabel, parseBrowser, policyName, shortName, type ModelBrowser } from './modelBrowser'
import { failureMessage, serverMessage } from './requestFailure'

const hostPolicies = createHostPluginApi(RACK_MANIFESTS.conversation)

const ROLES = { chat: 'Agent', subagent: 'Sub-agent', judge: 'Judge', curator: 'Curator', extractor: 'Extractor' } as const

/** A-021 / FL-154: the same token-cost policy type, independently bound to each role. */
export function AgentPolicies({ level, browser, roleFilter }: { roleFilter?: string, level?: 'Duet' | 'Symphony', browser?: ModelBrowser | null }) {
  const plugin = useOptionalRackPlugin()
  const events = plugin?.events ?? hostPolicies.events
  const [policies, setPolicies] = useState<Record<string, string>>({})
  const [judgeNotice, setJudgeNotice] = useState('')
  const [judgeBrowser, setJudgeBrowser] = useState<ModelBrowser | null>(null)
  const [status, setStatus] = useState('Loading policies…')
  const [statusRole, setStatusRole] = useState<string | null>(null)
  useEffect(() => {
    let active = true
    events.dispatch({ type: 'policies.load' }).then((value) => {
      if (!active) return
      setPolicies((value as { policies: Record<string, string> }).policies)
      const errors = value as { curator_error?: string; policy_errors?: Record<string, string> }
      const byRole = { ...errors.policy_errors }
      setJudgeNotice(byRole.judge ? serverMessage(byRole.judge, 'The saved judge model is unavailable.') : '')
      delete byRole.judge
      if (errors.curator_error) byRole.curator = errors.curator_error
      setStatus(Object.entries(byRole).map(([role, message]) => serverMessage(message,
        `${ROLES[role as keyof typeof ROLES] ?? 'Model'} policy could not be loaded. Reload to try again.`)).join(' '))
    }).catch((error: unknown) => {
      if (active) setStatus(failureMessage(error, 'Model policies could not be loaded. Reload to try again.'))
    })
    return () => { active = false }
  }, [events])
  const loadJudgeBrowser = !browser && level !== 'Duet' && (!roleFilter || roleFilter === 'judge')
  useEffect(() => {
    if (!loadJudgeBrowser) return
    let active = true
    events.dispatch({ type: 'models.load', thread_id: null }).then(value => {
      if (active) setJudgeBrowser(parseBrowser(value))
    }).catch(() => {})
    return () => { active = false }
  }, [events, loadJudgeBrowser])
  async function save(role: string) {
    setStatus('')
    setStatusRole(role)
    try {
      await events.dispatch({ type: 'policies.save', role, policy: policies[role]! })
      if (role === 'judge') setJudgeNotice('')
      setStatus(`${ROLES[role as keyof typeof ROLES]} policy saved.`)
    } catch (error) { setStatus(failureMessage(error, 'The model policy was not saved. Check its value and try again.')) }
  }
  return <section className="agent-policy-settings" onChangeCapture={() => setStatus('')}>
    {!roleFilter && <h2>{level ? `${level} configuration` : 'Agent model policies'}</h2>}
    {statusRole === null && <p role="status">{status}</p>}
    {Object.entries(ROLES).map(([role, label]) => {
      const memoryRole = role === 'curator' || role === 'extractor'
      if (roleFilter && role !== roleFilter) return null
      if (level === 'Duet' && role !== 'chat') return null
      if (level === 'Symphony' && (role === 'chat' || memoryRole)) return null
      const value = policies[role]
      if (value === undefined) return null
      const separator = value.indexOf(':')
      const kind = separator < 0 ? value : value.slice(0, separator)
      const argument = separator < 0 ? '' : value.slice(separator + 1)
      // FL-206: in a conversation the legend reads strategy · the model it picks now.
      const catalog = browser ?? judgeBrowser
      const now = catalog?.configurations.find((item) => item.policy === value)?.model ?? (kind === 'pinned' && argument ? argument : null)
      const pick = level === undefined && role !== 'judge' ? null : [policyName(value), now === null ? null
        : shortName(catalog?.models.find((item) => item.model === now)?.name ?? modelLabel(now))].filter(Boolean).join(' · ')
      const numeric = kind === 'floor' || kind === 'slope' || kind === 'budget'
      return <fieldset key={role} className={numeric ? 'app-settings-actions' : undefined} style={numeric ? { alignItems: 'end' } : undefined}>
        <legend>{label}{pick !== null && <span className="agent-policy__pick"> · {pick}</span>}</legend>
        <label className="theme-control">Token-cost policy
          <Select aria-label={`${label} token-cost policy`} data-tooltip-detail={memoryRole ? `How Memory chooses its ${role} model for future passes.` : 'How this role\'s model is chosen. Applies to new threads and future rounds; existing choices stay fixed.'} value={kind} onChange={(event) => {
            const next = event.target.value
            setPolicies({ ...policies, [role]: next === 'pinned' ? 'pinned:' : next === 'floor' || next === 'slope' || next === 'budget' ? `${next}:1` : next })
          }}>
            <option value="pinned">Pinned</option><option value="max">Max</option>
            {role !== 'judge' && <><option value="elbow">Elbow</option><option value="floor">Floor</option><option value="slope">Slope</option></>}
            {/* FL-152: priced at the agents' measured burn, which the Palace's curator does not have. */}
            {!memoryRole && role !== 'judge' && <option value="budget">Budget</option>}
          </Select>
        </label>
        {role === 'judge' && judgeNotice && <p>{judgeNotice}</p>}
        {separator >= 0 && <label>{kind === 'pinned' ? 'Model' : kind === 'floor' ? 'Intelligence floor' : kind === 'budget' ? 'Dollars per hour' : 'Price slope'}
          <TextArea rows={numeric ? 1 : 2} cols={numeric ? 12 : undefined} aria-label={`${label} policy value`} data-tooltip-detail="The model id, intelligence floor, dollars per hour or price slope this policy uses. Floor: the cheapest model at or above that score. Budget: the most intelligent model the agents' measured hourly token burn can buy for that much." value={argument} onChange={(event) => setPolicies({ ...policies, [role]: `${kind}:${event.target.value}` })} />
        </label>}
        <div className="app-settings-actions"><Button action="save" variant="primary" type="button" data-tooltip-detail={memoryRole ? `Save the ${role} policy in Memory for future passes.` : 'Save this role\'s policy for new threads.'} onClick={() => void save(role)}>Save {label.toLowerCase()} policy</Button></div>
        {statusRole === role && <p role="status">{status}</p>}
      </fieldset>
    })}
    {level === 'Symphony'
      ? <p title="Attempts, rounds, spend and time limits are fixed in each signed deliberation.">Set limits in the deliberation before signing.</p>
      : null}
  </section>
}
