import {
  chartPolyline,
  learningAgreementCopy,
  learningCadenceCopy,
  learningFloorCopy,
  learningHygieneCopy,
  learningTimelineModel,
  learningWeightedTotalsCopy,
  type ScorerAccuracyPoint,
  type ScorerConsoleLearning,
} from './learning'
import {
  formatHumanPercent,
  formatHumanQuantity,
} from './humanNumbers'
import { ScoreRelief } from './ScoreRelief'
import { useId, useState } from 'react'
import { Button, TextField } from './kit'

export type TerrainPoint = { tau: number; share: number; x?: number; y?: number; agreement: number }
export type FitPoint = { phase: string; iteration: number; objective?: number; projects?: number; tau?: number; share?: number; observed_at: string }

function Trace({ samples, series }: { samples: { x: number; y: number }[]; series: 'live' | 'generation' }) {
  const id = useId()
  if (samples.length < 2) return null
  const path = chartPolyline(samples)
  return <g className={`learning-timeline__legend--${series}`} pointerEvents="none">
    <linearGradient id={id} gradientUnits="userSpaceOnUse" x1="0" y1="12" x2="0" y2="88">
      <stop stopColor="currentColor" stopOpacity=".4" />
      <stop offset="1" stopColor="currentColor" stopOpacity="0" />
    </linearGradient>
    <polygon fill={`url(#${id})`} opacity=".65" points={`${samples[0].x},88 ${path} ${samples.at(-1)!.x},88`} />
    <path d={samples.map(p => `M${p.x} ${p.y}V88`).join('')} stroke={`url(#${id})`} vectorEffect="non-scaling-stroke" />
    <polyline className={`learning-timeline__line learning-timeline__line--${series}`} points={path} />
  </g>
}

export function FitProgress({ points, pending }: { points: FitPoint[]; pending: boolean }) {
  const measured = points.filter((point) => point.objective !== undefined)
  const maximum = Math.max(...measured.map((point) => point.objective!), 0.000001)
  const iterations = Math.max(...measured.map((point) => point.iteration), 1)
  const latest = points.at(-1)
  if (!pending && points.length === 0) return null
  const samples = measured.map(point => ({
    x: 12 + 536 * point.iteration / iterations, y: 88 - 76 * point.objective! / maximum,
  }))
  return <section className="fit-progress" aria-label="Measured optimization progress">
    <div>
      <h3>{pending ? 'Fitting in progress' : 'Last fit'}</h3>
      <p>{latest ? `${latest.phase} · iteration ${latest.iteration} · observed ${latest.observed_at}` : 'Waiting for the worker’s first measurement.'}</p>
      <small title="A last observation alone does not prove the worker is still running.">Observed worker steps</small>
    </div>
    {measured.length > 0 && <figure className="learning-timeline">
      <svg viewBox="0 0 560 100" role="img" aria-label="Measured training loss by iteration">
        <Trace samples={samples} series="live" />
        {samples.map(({ x, y }, i) => <circle key={i} className="learning-timeline__point--live" cx={x} cy={y} r="1.7">
          <title>Iteration {measured[i].iteration} · loss {measured[i].objective}</title>
        </circle>)}
      </svg>
      <figcaption>Training loss {measured.at(-1)!.objective!.toPrecision(5)} · lower is better · sampled every 100 iterations</figcaption>
    </figure>}
  </section>
}
export type CreationSummary = {
  sources: { source: string; created: number; surviving: number; used: number; survival_rate: number | null }[]
  hygiene_excluded_events: number
  events: { event_key: string; source: string; outcome: string; reason: string; ts: string }[]
  compaction?: {
    last_backtest?: string | null
    active: { id: string; memory_size: number } | null
    generations: { id: string; parent: string | null; instructions: string; memory_size: number;
      date: string; adopted: boolean; verdict?: string;
      scores: { incumbent: { score: number }; candidate: { score: number } } | null }[]
  }
}

export type CompactionBacktestResult = {
  verdict: string; id: string | null; fit: { status: string; reason: string };
  joint_fit: { tau: number; memory_context_share: number; memory_size: number; candidate_memory_size: number;
    proposal_eligible: boolean; size_tuning_active: boolean; resized_memories: number } | null
}

export function CreationScoreboard({ data, onBacktest }: {
  data?: CreationSummary;
  onBacktest?: (size: number, preview: boolean) => Promise<CompactionBacktestResult>
}) {
  const [size, setSize] = useState(data?.compaction?.active?.memory_size ?? 128)
  const [verification, setVerification] = useState(false)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<CompactionBacktestResult | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  async function backtest() {
    if (!onBacktest) return
    setBusy(true)
    setFailure(null)
    try { setResult(await onBacktest(size, verification)) }
    catch { setFailure('The compaction back-test did not complete. Try again; current values remain active.') }
    finally { setBusy(false) }
  }
  return <section className="creation-board" aria-label="Memory creation outcomes">
    <div>
    <h2>Memory creation</h2>
    <details><summary>Scoring legend</summary>
      <p>Compaction instructions replay recent source spans. Used facts earn one, removed facts cost one, new facts stay neutral; fewer or smaller facts win an equal score.</p>
      <p>Retraining evaluates instructions and size with minimum match and memory share. The winning proposal uses the existing scorer activation.</p>
    </details>
    <p>Active memory size: {data?.compaction?.active?.memory_size ?? 128} tokens.</p>
    <div className="control-bank"><label>Memory size to back-test<TextField type="number" min={1} max={128} step={1} value={size}
      onChange={(event) => setSize(Number(event.target.value))} /></label>
    <Button disabled={!onBacktest || busy || !Number.isInteger(size) || size < 1 || size > 128}
      onClick={() => void backtest()}>{busy ? 'Back-testing…' : 'Back-test size'}</Button></div>
    <label><input type="checkbox" checked={verification} onChange={(event) => setVerification(event.target.checked)} />Include verification history in this preview</label>
    <p title="Back-tests save a receipt and leave active values unchanged. Size tuning needs 100 graded signals.">Choose a size to preview its effect.</p>
    {failure && <p role="status">{failure}</p>}
    {result && <div role="status">
      <p>Preview only · {result.id
        ? result.fit.status === 'proposed' ? 'The joint replay would propose improved values.' : 'The joint replay kept current values.'
        : result.fit.status === 'insufficient_data' ? result.fit.reason : 'The model replay did not complete. Current values remain active.'}</p>
      {result.joint_fit && <p>Tested size {result.joint_fit.candidate_memory_size} tokens · minimum match {result.joint_fit.tau.toPrecision(4)} · memory share {(100 * result.joint_fit.memory_context_share).toFixed(2)}% · {result.joint_fit.resized_memories} matched memories replayed. {result.joint_fit.proposal_eligible ? 'Creation candidate improved.' : 'Current creation policy kept.'}</p>}
    </div>}
    {data?.compaction?.last_backtest === 'failed' && <p role="status">The last instruction back-test did not complete. Current instructions remain active.</p>}
    <details><summary>Compaction instruction generations</summary>
      {!data?.compaction?.generations.length ? <p>Run a compaction back-test to record a generation.</p> :
        data.compaction.generations.map((generation) => <article key={generation.id}>
          <h3>{generation.id} · {generation.adopted ? 'adopted' : generation.verdict?.replaceAll('_', ' ')}</h3>
          <p>Parent {generation.parent ?? 'none'} · {generation.date} · {generation.memory_size} tokens</p>
          <p>{generation.scores ? `Current ${generation.scores.incumbent.score} · candidate ${generation.scores.candidate.score}` : 'Baseline; no back-test yet.'}</p>
          <details><summary>Instructions</summary><pre className="compaction-instructions">{generation.instructions}</pre></details>
        </article>)}
    </details>
    </div>
    {!data ? <p>Creation history needs the current Palace release.</p> : <div>
      <p>{data.hygiene_excluded_events} verification or fixture events excluded.</p>
      {data.sources.length === 0 ? <p>Save and use memories to record creation outcomes.</p> :
        <table className="creation-scores"><thead><tr><th>Source</th><th>Created</th><th>Surviving</th><th>Used</th><th>Survival</th></tr></thead>
          <tbody>{data.sources.map((row) => <tr key={row.source}>
            <th>{row.source}</th><td>{row.created}</td><td>{row.surviving}</td><td>{row.used}</td>
            <td>{row.survival_rate === null ? '—' : <div>
              <meter min="0" max="1" value={row.survival_rate} aria-label={`${row.source} survival`} />
              {(100 * row.survival_rate).toFixed(1)}%
            </div>}</td>
          </tr>)}</tbody>
        </table>}
      <details><summary>Replayable outcomes</summary><table><thead><tr><th>Time</th><th>Source</th><th>Outcome</th><th>Reason</th></tr></thead>
        <tbody>{data.events.map((event) => <tr key={event.event_key}><td>{event.ts}</td><td>{event.source}</td><td>{event.outcome}</td><td>{event.reason}</td></tr>)}</tbody>
      </table></details>
    </div>}
  </section>
}

export function ScoreTerrain({ points, labels = ['Minimum match', 'Memory share'] }: { points: TerrainPoint[]; labels?: string[] }) {
  const [angle, setAngle] = useState(325)
  const [hover, inspect] = useState<number>()
  const peak = points.reduce((best, p) => p.agreement > best.agreement ? p : best, points[0])
  const sample = points[hover ?? -1] ?? peak
  const steps = Math.sqrt(points.length)
  return <section className="terrain-panel" aria-label="Replay score terrain">
    <h3 title={`Held-out decision agreement across ${labels.join(' × ')}. Height is agreement; the surface interpolates measured grid points.`}>Score terrain</h3>
    {!peak ? <p>Review memory gates to supply decisions for replay.</p> : <>
      <div className="score-terrain">
        <div className="terrain-peak">
          <small>{sample === peak ? 'Highest agreement' : 'Agreement'}</small>
          <strong>{sample.agreement.toFixed(1)}%</strong>
          <dl>
            <dt>X · {labels[0]}</dt><dd>{(sample.x ?? sample.tau).toPrecision(4)}</dd>
            <dt>Depth · {labels[1]}</dt><dd>{(sample.y ?? sample.share).toPrecision(4)}</dd>
          </dl>
        </div>
        {Number.isInteger(steps) && steps > 1 && <div className="terrain-field" onPointerLeave={() => inspect(undefined)}>
          <ScoreRelief points={points} angle={angle} active={points.indexOf(sample)} inspect={inspect} />
        </div>}
        <div className="terrain-key">
          <small>{points.length} measurements</small>
          <div className="terrain-map" onPointerLeave={() => inspect(undefined)} style={{ gridTemplateRows: `repeat(${Math.ceil(steps)},1fr)` }}>
            {points.map((p, i) => <i key={i} className={p === sample ? 'is-selected' : ''} onPointerEnter={() => inspect(i)}
              style={{ backgroundPositionX: `${p.agreement}%` }}
              title={`${labels[0]} ${(p.x ?? p.tau).toPrecision(4)} · ${labels[1]} ${(p.y ?? p.share).toPrecision(4)} · ${p.agreement.toFixed(1)}%`} />)}
          </div>
          <small>Height · Agreement</small>
          <div className="terrain-scale" />
          <div>0% <b>100%</b></div>
        </div>
      </div>
      <label title="Rotate the terrain to compare measured scores.">Rotate terrain<input type="range" min="0" max="360" value={angle} onChange={(event) => setAngle(Number(event.target.value))} />{angle}°</label>
      <details><summary>Measured grid values</summary><table><thead><tr><th>{labels[0]}</th><th>{labels[1]}</th><th>Agreement</th></tr></thead><tbody>
        {points.map((point, index) => <tr key={index}><td>{(point.x ?? point.tau).toPrecision(4)}</td><td>{(point.y ?? point.share).toPrecision(4)}</td><td>{point.agreement.toFixed(1)}%</td></tr>)}
      </tbody></table></details>
    </>}
  </section>
}

export function LearningSummary({
  learning,
  compact = false,
  scope = 'palace',
}: {
  learning: ScorerConsoleLearning
  compact?: boolean
  scope?: 'principal' | 'palace'
}) {
  if (scope === 'principal') {
    return (
      <section className="learning-summary" aria-label="Your learning signals">
        <span>Your learning signals</span>
        <strong>{learning.eligible_dispositions} authentic · {learning.right} right · {learning.wrong} wrong</strong>
        <small>Palace training history is owner-only.</small>
      </section>
    )
  }
  if (compact) {
    return (
      <div
        className="learning-summary learning-summary--compact"
        aria-label={`Learning. ${learningFloorCopy(learning)}. ${learningAgreementCopy(learning)}.`}
        title={`${learningHygieneCopy(learning)}. ${learningWeightedTotalsCopy(learning)}.`}
      >
        <span>Authentic</span>
        <strong>{learning.eligible_dispositions} / {learning.minimum_dispositions}</strong>
        <span>Right</span>
        <strong>{learning.right}</strong>
        <span>Wrong</span>
        <strong>{learning.wrong}</strong>
        <span>Agreement</span>
        <strong>
          {learning.weighted_agreement_percent === null
            ? 'Not recorded'
            : formatHumanPercent(learning.weighted_agreement_percent)}
        </strong>
      </div>
    )
  }

  return (
    <section className="learning-summary" aria-label="Authentic learning status" title={`${learningCadenceCopy(learning)} ${learningHygieneCopy(learning)}`}>
      <div className="learning-summary__metric">
        <span>Authentic signals</span>
        <strong>{learning.eligible_dispositions} / {learning.minimum_dispositions}</strong>
        <small>{learning.floor_met ? 'Floor met' : `${learning.remaining_to_floor} to floor`}</small>
      </div>
      <div className="learning-summary__metric learning-summary__metric--right">
        <span>Right</span>
        <strong>{learning.right}</strong>
        <small>{formatHumanQuantity(learning.weighted_right)} weighted</small>
      </div>
      <div className="learning-summary__metric learning-summary__metric--wrong">
        <span>Wrong</span>
        <strong>{learning.wrong}</strong>
        <small>{formatHumanQuantity(learning.weighted_wrong)} weighted</small>
      </div>
      <div className="learning-summary__metric">
        <span>Weighted agreement</span>
        <strong>
          {learning.weighted_agreement_percent === null
            ? 'Not recorded'
            : formatHumanPercent(learning.weighted_agreement_percent)}
        </strong>
        <small>Active {learning.active_scorer_version}</small>
      </div>
    </section>
  )
}

export function LearningTimeline({
  learning,
  accuracy,
  mode = 'both',
}: {
  learning: ScorerConsoleLearning
  accuracy: readonly ScorerAccuracyPoint[]
  mode?: 'both' | 'generations'
}) {
  const showLive = mode === 'both'
  // F226: the console's history graph is drawn as wide as its panel (rack.css keeps this ratio).
  const width = showLive ? 560 : 300
  const model = learningTimelineModel(learning, accuracy, width)
  const hasPoints = model.generations.length > 0 || (showLive && model.live.length > 0)
  const accessiblePoints = [
    ...(showLive ? model.live.map((point) => (
      `Live ${formatHumanPercent(point.percent)} at ${point.timestamp}, scorer ${point.version}`
    )) : []),
    ...model.generations.map((point) => (
      `Generation ${point.version}, ${formatHumanPercent(point.percent)} at ${point.timestamp}`
    )),
  ]

  return (
    <figure
      className={`learning-timeline learning-timeline--${mode}`}
      aria-label={mode === 'both'
        ? 'Active agreement and held-out generation accuracy'
        : 'Held-out accuracy by scorer generation'}
    >
      {!hasPoints ? (
        <p className="learning-timeline__empty">Review memory gates to record learning scores.</p>
      ) : (
        <svg viewBox={`0 0 ${width} 100`} role="img" aria-label="Learning score timeline">
          {[100, 50, 0].map(value => <text key={value} x={width * .07} y={90 - value * .76}
            textAnchor="end" fill="var(--muted)" fontSize="6">{value}%</text>)}
          <line className="learning-timeline__grid" x1={width * 0.08} y1="12" x2={width * 0.92} y2="12" />
          <line className="learning-timeline__grid" x1={width * 0.08} y1="50" x2={width * 0.92} y2="50" />
          <line className="learning-timeline__grid" x1={width * 0.08} y1="88" x2={width * 0.92} y2="88" />
          {mode === 'both' && model.annotations.map((annotation) => (
            <line
              key={annotation.event_uid}
              className={`learning-timeline__annotation learning-timeline__annotation--${annotation.kind}`}
              x1={annotation.x}
              y1="7"
              x2={annotation.x}
              y2="92"
            >
              <title>{annotation.label} at {annotation.ts}</title>
            </line>
          ))}
          {showLive && <Trace samples={model.live} series="live" />}
          <Trace samples={model.generations} series="generation" />
          {showLive && model.live.map((point) => (
            <circle
              key={point.id}
              className="learning-timeline__point learning-timeline__point--live"
              cx={point.x}
              cy={point.y}
              r="1.4"
            >
              <title>{formatHumanPercent(point.percent)} live agreement · {point.timestamp}</title>
            </circle>
          ))}
          {model.generations.map((point) => (
            <circle
              key={point.id}
              className="learning-timeline__point learning-timeline__point--generation"
              cx={point.x}
              cy={point.y}
              r="2.6"
            >
              <title>{point.version} · {formatHumanPercent(point.percent)} held-out agreement</title>
            </circle>
          ))}
        </svg>
      )}
      <figcaption>
        {showLive && <span className="learning-timeline__legend learning-timeline__legend--live">Live agreement history</span>}
        <span className="learning-timeline__legend learning-timeline__legend--generation">Held-out generations</span>
        {model.unmeasuredGenerations > 0 && (
          <small>{model.unmeasuredGenerations} legacy {model.unmeasuredGenerations === 1 ? 'generation' : 'generations'} not recorded</small>
        )}
      </figcaption>
      <ol className="visually-hidden">
        {accessiblePoints.map((copy) => <li key={copy}>{copy}</li>)}
        {mode === 'both' && model.annotations.map((annotation) => (
          <li key={`annotation:${annotation.event_uid}`}>{annotation.label} at {annotation.ts}</li>
        ))}
      </ol>
      {mode === 'both' && model.annotations.length > 0 && (
        <div className="learning-timeline__annotations" aria-hidden="true">
          {model.annotations.map((annotation) => (
            <span key={annotation.event_uid}>{annotation.label}</span>
          ))}
        </div>
      )}
    </figure>
  )
}
