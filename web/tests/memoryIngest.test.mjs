import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const source = (path) => readFile(new URL(`../src/${path}`, import.meta.url), 'utf8')

/** PLAN M2MI/P1.5 keeps discovery an explicit offer and reuses the ordinary consent queue. */
test('agent-file jump-start offers one explicit route into ordinary seed review', async () => {
  const [app, rack] = await Promise.all([source('App.tsx'), source('rack.tsx')])

  assert.match(rack, /case 'seed\.jump-start\.load':[\s\S]*fetchJson\('\/v1\/seeds\/jump-start'\)/u)
  assert.match(app, /Start with your agent files/u)
  assert.match(app, /Queue for review/u)
  assert.match(app, /type:\s*'seed\.upload',[\s\S]*batch_uid:\s*file\.batch_uid/u)
  assert.match(app, /Nothing entered your Palace\./u)
  assert.doesNotMatch(app, /data-testid="palace-queue-launch"/u)
})

/** P1.5 requires M2MI Memory Ingest to inherit ordinary Stage chrome and geometry. */
test('Memory Ingest is a movable panel rather than a header control or lifecycle overlay', async () => {
  const [app, rack, stage] = await Promise.all([
    source('App.tsx'),
    source('rack.tsx'),
    source('stageLayout.ts'),
  ])

  assert.match(rack, /palace_queue:[\s\S]*name:\s*'Memory Ingest'[\s\S]*slot:\s*'panel'[\s\S]*movable:\s*true/u)
  assert.match(stage, /'memory_graph', 'palace_nebula', 'farm', 'roots', 'injection_console', 'palace_queue'/u)
  assert.doesNotMatch(app, /palace_queue:\s*'rack-overlay-module--/u)
})

/** A-059 keeps judged Symphony winners inside the existing explicit-consent queue. */
test('judged Symphony batches reuse Palace Queue and retain explicit owner consent', async () => {
  const [app, rack] = await Promise.all([source('App.tsx'), source('rack.tsx')])

  assert.match(rack, /birthplace\?: 'thread' \| 'seed' \| 'symphony' \| 'curator'/u)
  assert.match(app, /card\.birthplace === 'seed' \|\| card\.birthplace === 'symphony' \|\| card\.birthplace === 'curator'/u)
  assert.match(app, /Judged Symphony winner/u)
  assert.match(app, /explicit consent still required/u)
  assert.match(app, /type: 'queue\.batch\.decide'/u)
})

/** ADR-021 keeps model judgment visible while all corpus changes require an owner tap. */
test('curator proposals expose Palace activity and use only explicit queue decisions', async () => {
  const [app, rack, palaceState, proposal] = await Promise.all([
    source('App.tsx'), source('rack.tsx'), source('PalaceStateModule.tsx'), source('CuratorProposal.tsx'),
  ])

  assert.match(rack, /case 'curation\.load':[\s\S]*fetchJson\('\/v1\/curation'\)/u)
  // A-079: Palace State also reads the local copy and dismisses its returned cards; no corpus write.
  assert.match(rack, /palace_state:[\s\S]*actions: \['curation\.load', 'local_copy\.load', 'local_copy\.dismiss'\]/u)
  assert.match(rack, /case 'local_copy\.dismiss':[\s\S]*\/v1\/local-copy\/returned\//u)
  assert.match(palaceState, /aria-label="Curator activity"/u)
  assert.match(palaceState, /writes, .*removals or a compaction/u)
  assert.match(app, /Curators never change memories without this queue/u)
  assert.match(proposal, /card\.proposal_payload\?\.rationale/u)
  assert.match(proposal, /approval_mode: 'explicit'/u)
  assert.match(proposal, /actor_class: 'human'/u)
  assert.match(proposal, /Deny repair/u)
  assert.match(proposal, /Approve repair/u)
})

/** M3EX-21 / ADR-019: a split document is reviewable memory by memory — each
 * candidate has its own approve and reject beside the batch buttons.
 */
test('each ingest candidate can be approved or rejected alone', async () => {
  const source = await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8')

  assert.match(source, /function decideCandidate\(itemUid: string, decision: 'approve' \| 'deny'\)[\s\S]*?type: 'queue\.decide', item_uid: itemUid, decision, approval_mode: 'explicit', actor_class: 'human'/u)
  assert.match(source, /data-testid="seed-memory-reject"[\s\S]*?decideCandidate\(card\.item_uid, 'deny'\)/u)
  assert.match(source, /data-testid="seed-memory-approve"[\s\S]*?decideCandidate\(card\.item_uid, 'approve'\)/u)
  assert.match(source, /queue\.batch\.decide/u)
})

/** ADR-024: global ingestion has no originating thread even while a chat is selected. */
test('Stage posts only the document and batch identity', async (t) => {
  const storage = new Map()
  const events = new EventTarget()
  globalThis.window = globalThis
  globalThis.localStorage = {getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value)}
  globalThis.addEventListener = events.addEventListener.bind(events)
  globalThis.dispatchEvent = events.dispatchEvent.bind(events)
  const { createServer } = await import('vite')
  const server = await createServer({configFile: false, server: {middlewareMode: true, ws: false, watch: null}, optimizeDeps: {noDiscovery: true}, logLevel: 'silent'})
  t.after(() => server.close())
  const { createHostPluginApi, RACK_MANIFESTS } = await server.ssrLoadModule('/src/rack.tsx')
  const { useHarnessStore } = await server.ssrLoadModule('/src/store.ts')
  useHarnessStore.setState({selectedThreadId: 'open-chat'})
  let posted
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/v1/seeds')
    posted = JSON.parse(options.body)
    return Response.json({cards: [], duplicate_count: 0})
  })
  const doc = {batch_uid: 'doc-batch', source_name: 'notes.md', markdown: '# Dock'}
  await createHostPluginApi(RACK_MANIFESTS.palace_queue).events.dispatch({type: 'seed.upload', ...doc})
  assert.deepEqual(posted, doc)
})
