import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { chromium } from 'playwright-core'
import { createServer } from 'vite'
import { cloneFactoryStageLayout, STAGE_LAYOUT_STORAGE_KEY } from '../src/stageLayout.ts'

let browser, server, origin
before(async () => {
  server = await createServer({ server: { host: '127.0.0.1', port: 0, hmr: false }, logLevel: 'error' })
  await server.listen()
  origin = 'http://127.0.0.1:' + server.httpServer.address().port
  browser = await chromium.launch({ channel: 'chrome', args: ['--disable-background-networking'] })
})
after(async () => { await browser?.close(); await server?.close() })

async function screen(t, active = 'work') {
  const page = await browser.newPage()
  t.after(() => page.close())
  page.setDefaultTimeout(6000)
  const layout = cloneFactoryStageLayout()
  layout.active_layer_id = active
  await page.addInitScript(([key, value]) => localStorage.setItem(key, value), [STAGE_LAYOUT_STORAGE_KEY, JSON.stringify(layout)])
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin) return route.abort()
    if (url.pathname.startsWith('/v1/')) {
      const json = url.pathname === '/v1/spend-walls' ? { run_usd: null, day_usd: '5' } :
        url.pathname.includes('agent-prompts') ? [] :
        url.pathname === '/v1/model-policies' ? { policies: { chat: 'elbow' }, policy_errors: {} } : {}
      return route.fulfill({ json })
    }
    if (url.pathname === '/' && !url.search) {
      const response = await route.fetch()
      return route.fulfill({ response, body: (await response.text()).replace('<html', '<html data-memory="off"') })
    }
    return route.continue()
  })
  await page.goto(origin)
  await page.getByTestId('stage-library-toggle').waitFor()
  return page
}

async function loadJudge(page, props, policy = 'max', errors = {}) {
  await page.evaluate(async args => {
    const { load } = await import('/tests/judgeRowFixture.mjs')
    load(...args)
  }, [props, policy, errors])
  return page.locator('fieldset').filter({ has: page.getByLabel('Judge token-cost policy') })
}

/** A-021 / SD-139: every visible Judge row names the model a signed Symphony will use. */
test('Judge offers Pinned and Max and names the Max model in each policy view', async t => {
  for (const props of [{}, { level: 'Symphony' }, { roleFilter: 'judge' }]) {
    const page = await screen(t)
    const row = await loadJudge(page, props)
    await row.getByText('Max · Fixture Expert', { exact: false }).waitFor()
    assert.deepEqual(await row.locator('option').allTextContents(), ['Pinned', 'Max'])
  }
})

/** A-021 / FL-154: the fallback notice belongs only to the current judge selection. */
test('reloading an eligible judge removes the previous fallback notice', async t => {
  const page = await screen(t)
  const props = { roleFilter: 'judge' }
  const notice = 'Your judge policy cannot be used for a Symphony. Using Max.'
  const row = await loadJudge(page, props, 'max', { judge: notice })
  await row.getByText(notice, { exact: true }).waitFor()
  await loadJudge(page, props, 'pinned:openrouter:fixture/expert')
  await row.getByText('Pinned · Fixture Expert', { exact: false }).waitFor()
  assert.equal(await row.getByText(notice).count(), 0)
})

/** SD-178 / P4.1 keeps standalone modules, layers and settings local to the installed product. */
test('standalone Stage and Settings hide Memory, Jobs and Spend', async t => {
  const page = await screen(t)
  assert.deepEqual(await page.getByRole('tab', { name: /^(Work|Graph|Injection)$/ }).allTextContents(), ['Work'])
  await page.getByTestId('stage-library-toggle').click()
  const library = await page.getByTestId('stage-library').innerText()
  assert.match(library, /Conversation/)
  assert.doesNotMatch(library, /Memory Palace|Memory Graph|Injection Console|Jobs|Spend/)
  await page.getByRole('button', { name: 'Close stage library' }).click()
  await page.getByTestId('app-settings-toggle').click()
  const settings = page.getByTestId('app-settings-panel')
  assert.doesNotMatch(await settings.innerText(), /Conversation backup|Memory restore/i)
  await settings.getByRole('button', { name: 'Agents', exact: true }).click()
  assert.match(await settings.innerText(), /Symphony judge/)
  assert.doesNotMatch(await settings.innerText(), /Curator|Extractor|Document seeding|recalled memory/i)
})

/** SD-178 / P4.1 keeps a restored Memory drawer from taking input away from the Stage. */
test('a hidden drawer selection leaves the toolbar usable', async t => {
  const page = await screen(t)
  await page.evaluate(async () => {
    const { rackSelectionSurface } = await import('/src/rack.tsx')
    rackSelectionSurface.select({ kind: 'module', id: 'thread_end' })
  })
  await page.getByTestId('stage-library-toggle').click()
  assert.equal(await page.getByTestId('stage-library').isVisible(), true)
  assert.equal(await page.getByRole('button', { name: 'Close open rack module' }).count(), 0)
})

/** SD-178 / P4.1 keeps an existing daily wall editable until the person saves it. */
test('an empty draft daily wall stays editable until saved', async t => {
  const page = await screen(t)
  await page.getByTestId('app-settings-toggle').click()
  const day = page.getByRole('spinbutton', { name: 'Daily spend wall USD' })
  await day.fill('')
  assert.equal(await day.isVisible(), true)
  await day.fill('7')
  await day.fill('')
  await page.getByRole('button', { name: 'Save spend walls' }).click()
  await day.waitFor({ state: 'hidden' })
})

/** SD-178 / P4.1 routes edits from a saved Memory layer to the visible standalone layer. */
test('a saved hidden active layer keeps library edits on Work', async t => {
  const page = await screen(t, 'graph')
  await page.getByTestId('stage-library-toggle').click()
  await page.getByRole('button', { name: 'Add Profiler', exact: true }).click()
  const layout = await page.evaluate(key => JSON.parse(localStorage.getItem(key)), STAGE_LAYOUT_STORAGE_KEY)
  assert.equal(layout.active_layer_id, 'work')
  assert.ok(layout.layers.find(l => l.layer_id === 'work').modules.some(m => m.module_id === 'profiler'))
  assert.ok(layout.layers.find(l => l.layer_id === 'graph').modules.some(m => m.module_id === 'memory_graph'))
})
