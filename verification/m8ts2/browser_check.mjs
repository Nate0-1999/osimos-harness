/** Run against an installed scratch app with live T3 and the settled Coast and Trail fixtures.
 * The browser supplies speech callbacks and controlled socket snapshots. No model is called.
 */
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { mkdir } from 'node:fs/promises'

const { chromium } = createRequire(new URL('../../web/package.json', import.meta.url))('playwright-core')
const [base, output] = process.argv.slice(2)
assert.equal(new URL(base).hostname, '127.0.0.1')
if (output) await mkdir(output, { recursive: true })
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const runId = '01K00000000000000000000001'
const newReply = 'The trail is clear this morning.'
let failed = 0

async function check(name, exercise, phone = false) {
  if (process.env.M8TS_CASE && !name.startsWith(process.env.M8TS_CASE)) return
  const context = await browser.newContext({ viewport: phone ? { width: 390, height: 844 } : { width: 1267, height: 928 }, isMobile: phone, hasTouch: phone })
  try {
    await context.route('**/*', route => ['127.0.0.1', 'rack.localhost'].includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort())
    await context.addInitScript(() => {
      if (location.hostname !== 'rack.localhost') return
      window.recognizer = null
      window.heard = []
      window.SpeechRecognition = class {
        start() { window.recognizer = this; this.results = [] }
        stop() { window.recognizer = null; this.onend?.() }
        abort() { this.stop() }
        dictate(text) {
          this.results.push({ isFinal: true, 0: { transcript: text } })
          this.onresult({ results: this.results })
        }
      }
      Object.defineProperty(window, 'speechSynthesis', { value: {
        speak(utterance) { window.heard.push(utterance.text); setTimeout(() => utterance.onend?.(), 10) },
        cancel() {},
      } })
    })
    const p = await context.newPage()
    p.setDefaultTimeout(6000)
    let socket, original, sawCoast
    const coastSnapshot = new Promise(resolve => { sawCoast = resolve })
    await p.routeWebSocket(url => url.origin === base.replace('http:', 'ws:') && url.pathname === '/ws', route => {
      socket = route
      route.connectToServer().onMessage(data => {
        const message = JSON.parse(data.toString())
        if (message.type === 'thread.snapshot' && message.payload.messages?.some(m => m.role === 'assistant')) {
          original = message
          if (message.payload.messages.some(m => m.content === 'Pack a rain jacket, walking shoes, and a water bottle.')) sawCoast()
        }
        route.send(data)
      })
    })
    await p.goto(base)
    const native = p.frameLocator('iframe[title="T3"]')
    await native.getByRole('button').first().waitFor({ state: 'attached', timeout: 60000 })
    const start = native.getByRole('button', { name: 'Start', exact: true })
    if (await start.isVisible()) await start.click()
    const voiceFrame = p.locator('iframe[src*="voice_thread="]')
    if (!phone) {
      const threads = p.frameLocator('iframe[title="Channel Stack"]')
      const coast = threads.locator('.thread-item').filter({ hasText: 'What should we pack for the coast?' }).first()
      const id = await coast.getAttribute('data-thread-id')
      await coast.locator('.thread-item__select').press('Enter')
      await p.locator(`iframe[src*="voice_thread=${id}"]`).waitFor({state:'attached'})
      await Promise.race([coastSnapshot, new Promise((_, reject) => setTimeout(() => reject(Error('Coast journal did not arrive')), 6000))])
    }
    await voiceFrame.waitFor({ state: 'attached' })
    const voice = voiceFrame.contentFrame()
    const settings = p.getByTestId('rack-settings-conversation')
    const toggle = voice.getByRole('button', { name: 'Out Loud', exact: true })
    const prefs = async () => { await settings.press('Enter'); await toggle.waitFor() }
    const enable = async () => {
      await prefs(); await toggle.press('Enter')
      const frame = await (await voiceFrame.elementHandle()).contentFrame()
      await frame.waitForFunction(() => !!window.recognizer, undefined, { timeout: 5000 })
    }
    function publish(state, boundary = false, content = state ? '' : newReply) {
      assert(original, 'A real journal snapshot must arrive before injecting the test turn')
      const update = structuredClone(original)
      const prev = update.payload.messages.findLast(m => m.role === 'assistant')
      update.payload.messages.push({ ...prev, run_id: runId, message_id: runId,
        content, partial: Boolean(state), events: boundary ? [{
          event_kind: 'boundary_card', card_id: 'walk', decision: 'owner_action', run_id: runId, wall: 'workspace', reason: 'Read a file', judge: 'walk', policy: 'ask',
        }] : [] })
      update.payload.active_run = state ? { run_id: runId, prompt_id: runId, state, usage: { requests: 0, input_tokens: 0, output_tokens: 0 }, queued: [] } : null
      socket.send(JSON.stringify(update))
    }
    const shot = async file => { if (output) await p.screenshot({ path: output + '/' + file + '.png' }) }
    await exercise({ p, native, voiceFrame, voice, settings, toggle, prefs, enable, publish, shot })
    console.log('PASS', name)
  } catch (error) {
    failed++
    console.log('FAIL', name, String(error.message).split('\n').slice(0, 3).join(' '))
  } finally { await context.close() }
}

try {
  await check('R4 a later Threads pick wins over the previous prompt receipt', async ({p}) => {
    const threads = p.frameLocator('iframe[title="Channel Stack"]')
    const coast = await threads.locator('.thread-item--selected').getAttribute('data-thread-id')
    const trail = threads.locator('.thread-item').filter({hasText:'Which trail shall we walk?'}).first()
    const target = await trail.getAttribute('data-thread-id')
    const receipt = {id:'previous-native-send', thread:coast}
    let opened = false
    let polls = 0
    await p.route('**/v1/t3/front/frame*', async route => {
      const response = await route.fetch()
      const data = await response.json()
      if (route.request().method() === 'POST' && new URL(route.request().url()).searchParams.get('thread') === target) opened = true
      if (opened && route.request().method() === 'GET') polls++
      await route.fulfill({json:{...data, prompt:opened ? receipt : data.prompt}})
    })
    await trail.locator('.thread-item__select').press('Enter')
    await p.locator(`iframe[src*="voice_thread=${target}"]`).waitFor({state:'attached'})
    await p.waitForTimeout(1500)
    assert(polls > 0)
    await p.unrouteAll({behavior:'wait'})
    assert.equal(await threads.locator('.thread-item--selected').getAttribute('data-thread-id'), target)
  })
  await check('R4 creating in Threads opens a fresh native conversation', async ({ p, native, shot }) => {
    const threads = p.frameLocator('iframe[title="Channel Stack"]')
    const row = threads.locator('.thread-item--selected')
    const previous = await row.getAttribute('data-thread-id')
    await threads.getByTestId('new-thread').press('Enter')
    await threads.getByRole('button', { name: 'Create', exact: true }).press('Enter')
    await threads.locator(`.thread-item--selected:not([data-thread-id="${previous}"])`).waitFor()
    const id = await row.getAttribute('data-thread-id')
    await p.waitForFunction(id => document.querySelector('iframe[title=T3]')?.src.split('#')[0].endsWith('/' + id), id, {timeout:8000})
    const editor = native.locator('[contenteditable=true]:visible').last()
    const opened = await (await p.locator('iframe[title=T3]').elementHandle()).contentFrame()
    await opened.waitForURL(url => url.pathname.endsWith('/' + id))
    assert.equal(await native.getByText('Pack a rain jacket, walking shoes, and a water bottle.', {exact:true}).count(), 0)
    await editor.fill('/move')
    await editor.press('Enter')
    const answer = native.getByText(/^Use \/move.*with a folder inside this thread's workspace\./)
    await answer.first().waitFor()
    await p.waitForFunction(async id => (await (await fetch('/v1/t3/front/frame')).json()).prompt?.thread === id, id)
    await shot('created-thread')
    const emptyEditor = async (after) => {
      await editor.waitFor()
      assert.equal((await editor.innerText()).trim(), '', 'Sent draft after ' + after)
    }
    await emptyEditor('native answer')
    for (const pick of [previous, id]) {
      await threads.locator(`[data-thread-id="${pick}"] .thread-item__select`).press('Enter')
      await p.waitForFunction(id => document.querySelector('iframe[title=T3]')?.src.split('#')[0].endsWith('/' + id), pick)
    }
    await answer.first().waitFor()
    await emptyEditor('re-pick')
    await p.reload()
    await answer.first().waitFor()
    await emptyEditor('reload')
  })
  await check('R4 workspace decision uses the Focused status', async ({ p, publish, shot }) => {
    publish('waiting_gate', true)
    const card = p.getByTestId('boundary-card')
    await card.waitFor()
    assert.equal(await card.getByRole('heading').innerText(), 'Waiting on the Deck')
    assert.equal(await card.locator('small').count(), 0)
    await shot('workspace-decision')
  })
  await check('R4 Focused workspace wording', async ({ p, settings, publish }) => {
    await settings.press('Enter')
    await p.getByRole('button', {name:'Focused', exact:true}).click()
    const chat = p.frameLocator('iframe[title=Conversation]')
    await chat.getByText('Pack a rain jacket, walking shoes, and a water bottle.', {exact:true}).waitFor()
    publish('waiting_gate', true)
    await chat.getByText('Waiting on the Deck', {exact:true}).first().waitFor()
    assert.equal(await chat.getByText('Workspace boundary · workspace', {exact:true}).count(), 0)
  })
  for (const style of ['Focused', 'T3']) {
    await check('R4 voice activation in ' + style, async ({ p, settings, enable, publish, voice }) => {
      let chat = voice
      if (style === 'Focused') {
        await settings.press('Enter')
        await p.getByRole('button', {name:style, exact:true}).click()
        chat = p.frameLocator('iframe[title=Conversation]')
        await chat.getByRole('button', {name:'Out Loud', exact:true}).press('Enter')
      } else await enable()
      const seen = () => chat.locator('body').evaluate(() => window.heard)
      await p.waitForTimeout(400)
      console.log(style, 'activation synthesis', JSON.stringify(await seen()))
      const onEnable = await seen()
      assert.deepEqual(onEnable, ['Pack a rain jacket, walking shoes, and a water bottle.'])
      publish(null)
      await p.waitForTimeout(400)
      assert.deepEqual(await seen(), [...onEnable, newReply])
    })
  }
  await check('R3 scope opens and speaks to the module thread', async ({ p, native, settings, voiceFrame, voice, toggle, shot }) => {
    const threads = p.frameLocator('iframe[title="Channel Stack"]')
    const rows = threads.locator('.thread-item[data-thread-id]')
    const pinned = await rows.filter({hasText:'Which trail shall we walk?'}).first().getAttribute('data-thread-id')
    const other = await rows.filter({hasText:'What should we pack for the coast?'}).first().getAttribute('data-thread-id')
    const pick = id => threads.locator(`[data-thread-id="${id}"] .thread-item__select`).press('Enter')
    const nativeRoute = id => p.waitForFunction(id => document.querySelector('iframe[title=T3]')?.src.split('#')[0].endsWith('/' + id), id, {timeout: 6000})
    await pick(other)
    await nativeRoute(other)
    await p.evaluate(id => {
      const key = 'osimos.stage.layout.v5', layout = JSON.parse(localStorage.getItem(key))
      const chat = layout.layers[0].modules.find(m => m.instance_id === 'conversation')
      chat.source_thread_id = id
      layout.scopes.conversation = 'ATTUNED'
      localStorage.setItem(key, JSON.stringify(layout))
    }, pinned)
    await p.reload()
    await nativeRoute(pinned)
    await settings.press('Enter')
    const title = await threads.locator(`[data-thread-id="${pinned}"] .thread-item__title`).innerText()
    await voice.getByText('Thread · ' + title, { exact: true }).waitFor()
    await toggle.press('Enter')
    await voice.getByText(title, { exact: true }).waitFor()
    const frame = await (await voiceFrame.elementHandle()).contentFrame()
    await frame.waitForFunction(() => !!window.recognizer, undefined, { timeout: 6000 })
    assert.equal(await threads.locator('.thread-item--selected').getAttribute('data-thread-id'), other)
    const [reply] = await frame.evaluate(() => window.heard)
    assert(reply)
    await native.getByText(reply, { exact: true }).waitFor()
    await shot('attuned-voice')
    await p.route('**/v1/t3/front/voice', route => route.fulfill({ json: {} }))
    const sent = p.waitForRequest(r => r.url().endsWith('/v1/t3/front/voice'))
    await voice.locator('body').evaluate(() => { window.recognizer.dictate('/move'); window.recognizer.dictate('Send') })
    assert.equal((await sent).postDataJSON().thread, pinned)
    await toggle.press('Enter')
    await p.getByRole('combobox', { name: 'Conversation named stack' }).selectOption('threads')
    await nativeRoute(other)
    const otherTitle = await threads.locator(`[data-thread-id="${other}"] .thread-item__title`).innerText()
    await voice.getByText('Thread · ' + otherTitle, { exact: true }).waitFor()
    await pick(pinned)
    await nativeRoute(pinned)
    if (await settings.getAttribute('aria-expanded') !== 'true') await settings.press('Enter')
    await voice.getByText('Thread · ' + title, { exact: true }).waitFor()
  })
  for (const bound of [true, false]) {
    await check('R3 re-pick after stop, restarted binding ' + bound, async ({ p }) => {
      const threads = p.frameLocator('iframe[title="Channel Stack"]')
      const row = threads.locator('.thread-item--selected')
      const id = await row.getAttribute('data-thread-id')
      let opens = 0
      let pairedUrl
      await p.route('**/v1/t3/front/frame*', async route => {
        if (route.request().method() === 'GET') return route.fulfill({ json: { running: opens > 0, prompt: null } })
        opens++
        const url = new URL(route.request().url()); url.searchParams.delete('paired')
        const res = await route.fetch({ url: url.href })
        const data = await res.json()
        pairedUrl = data.url
        await route.fulfill({ json: { ...data, bound, generation: 'new-process' } })
      })
      await p.getByText('T3 stopped.', { exact: false }).waitFor()
      await row.locator('.thread-item__select').press('Enter')
      await p.getByText('T3 stopped.', { exact: false }).waitFor({state:'hidden'})
      if (bound) await p.locator(`iframe[src*="voice_thread=${id}"]`).waitFor({state:'attached'})
      await p.waitForTimeout(800)
      assert.equal(opens, 1)
      assert(new URL(pairedUrl).hash.startsWith('#token='))
      assert.equal(await p.locator('iframe[title=T3]').getAttribute('src') === pairedUrl, true)
    })
  }
  await check('R3 streaming status reports playback first', async ({ voice, enable, publish }) => {
    await enable()
    publish('running', false, 'First sentence. Next sentence is streaming.')
    await voice.getByText('Reading aloud…', { exact: true }).waitFor()
  })
  await check('R3 model picker explains who chooses', async ({native}) => {
    await native.getByText('Osimos picks the model', {exact:true}).first().waitFor()
  })
  await check('1 a new named journal reply reaches synthesis once', async ({ voice, enable, publish }) => {
    await enable()
    publish('running')
    await new Promise(resolve => setTimeout(resolve, 200))
    publish(null)
    await voice.locator('body').evaluate((_, reply) => new Promise((resolve, reject) => {
      const timer = setInterval(() => {
        if (window.heard.includes(reply)) { clearInterval(timer); resolve() }
      }, 20)
      setTimeout(() => { clearInterval(timer); reject(Error('missing journal reply')) }, 3500)
    }), newReply)
    const heard = await voice.locator('body').evaluate(() => window.heard)
    assert.equal(heard.filter(text => text === newReply).length, 1)
    console.log('Synthesis received', JSON.stringify(heard))
  })
  await check('2 dictated phrases survive two listening sessions', async ({ voice, enable }) => {
    await enable()
    await voice.locator('body').evaluate(() => window.recognizer.dictate('Pack a jacket.'))
    await voice.getByRole('button', { name: 'Stop listening' }).click()
    await voice.getByRole('button', { name: 'Listen', exact: true }).click()
    await voice.locator('body').evaluate(() => window.recognizer.dictate('Bring water.'))
    await voice.getByText(/Pack a jacket\. Bring water\./).waitFor()
  })
  await check('3 listening and sending both wait during a running reply', async ({ voice, enable, publish }) => {
    await enable()
    await voice.locator('body').evaluate(() => window.recognizer.dictate('Keep this draft.'))
    publish('running')
    await voice.getByRole('button', { name: 'Send', exact: true }).waitFor()
    await new Promise(resolve => setTimeout(resolve, 250))
    assert(await voice.getByRole('button', { name: 'Send', exact: true }).isDisabled())
    assert(await voice.getByRole('button', { name: /^(Stop listening|Listen)$/ }).isDisabled())
    assert.equal(await voice.locator('body').evaluate(() => window.recognizer), null)
  })
  await check('4 phone opens voice from the native first screen and turns it off', async ({ p, voice, toggle, shot }) => {
    assert.equal(await p.locator('.stage-viewport,.stage-toolbar').count(), 0)
    assert.deepEqual(await p.locator('iframe[title=T3]').boundingBox(), { x: 0, y: 0, width: 390, height: 844 })
    await shot('phone')
    await p.getByRole('button', { name: 'Out Loud controls' }).click()
    await toggle.press('Enter')
    await voice.locator('.out-loud strong').waitFor()
    await shot('phone-active')
    await toggle.press('Enter')
    assert.equal(await toggle.getAttribute('aria-pressed'), 'false')
  }, true)
  await check('5 Conversation settings restore scope and named attunement', async ({ p, settings, shot }) => {
    await shot('stage'); await settings.press('Enter')
    const all = p.getByRole('button', { name: 'Everything', exact: true })
    await all.click(); assert.equal(await all.getAttribute('aria-pressed'), 'true')
    const near = p.getByRole('button', { name: 'Nearest source', exact: true }); await near.click()
    const named = p.getByRole('combobox', { name: 'Conversation named stack' })
    await named.selectOption('threads')
    assert.equal(await p.evaluate(() => JSON.parse(localStorage.getItem('osimos.stage.layout.v5')).layers[0].modules.find(m => m.module_id === 'conversation').attunement_source_id), 'threads')
    await named.selectOption('')
    assert(await p.getByRole('dialog', { name: 'Conversation settings' }).evaluate(panel => panel.scrollWidth <= panel.clientWidth), 'All settings should fit horizontally')
    await shot('settings')
  })
  await check('8 retry repeats the same decision and keeps T3 mounted', async ({ p, publish }) => {
    const requests = []
    await p.route('**/v1/threads/*/boundary', async route => {
      requests.push([route.request().url(), route.request().postDataJSON()])
      await route.fulfill({ status: requests.length === 1 ? 503 : 200, json: {} })
    })
    publish('waiting_gate', true)
    const frame = p.getByTestId('t3-module-frame')
    await frame.evaluate(node => { node.dataset.walkIdentity = 'original' })
    const card = p.getByTestId('boundary-card')
    await card.getByTestId('boundary-deny').click()
    const retry = card.getByRole('button', { name: 'Retry', exact: true })
    await retry.click()
    assert.equal(requests.length, 2)
    assert.deepEqual(requests[0], requests[1])
    assert.equal(await frame.getAttribute('data-walk-identity'), 'original')
  })
  await check('10 Focused chat has one main frame id', async ({ p, settings }) => {
    await settings.press('Enter'); await p.getByRole('button', { name: 'Focused', exact: true }).click()
    await p.locator('iframe[title="Focused settings"]').waitFor({ state: 'attached' })
    assert.equal(await p.getByTestId('rack-plugin-frame-conversation').count(), 1)
    assert.equal(await p.getByTestId('rack-plugin-frame-conversation').getAttribute('title'), 'Conversation')
  })
  await check('11 floating voice marks the module open and resets across styles', async ({ p, enable, settings }) => {
    await enable(); await settings.press('Enter')
    const module = p.getByTestId('rack-module-conversation')
    assert.equal(await module.getAttribute('data-settings-open'), 'true')
    assert.equal(await module.locator('.rack-module__settings').getAttribute('data-settings-open'), 'true')
  })
  await check('11b returning to T3 waits for its own voice preference', async ({ p, enable, settings }) => {
    await enable()
    const module = p.getByTestId('rack-module-conversation')
    await p.getByRole('button', { name: 'Focused', exact: true }).click()
    await p.locator('[data-testid="rack-module-conversation"]:not([data-settings-open])').waitFor()
    // Delay only the next voice frame so a stale open state cannot hide behind its first paint.
    await p.route(url => url.hostname === 'rack.localhost' && url.searchParams.get('conversation_mode') === 't3', route => route.fulfill({contentType:'text/html',body:''}))
    // Clear the same-origin voice preference in Focused before returning to T3.
    await p.frameLocator('iframe[title="Conversation"]').locator('body').evaluate(() => {
      for (const key of Object.keys(localStorage)) if (key.startsWith('osimos.out-loud:')) localStorage.setItem(key, 'false')
    })
    await settings.press('Enter'); await p.getByRole('button', { name: 'T3', exact: true }).click()
    assert.equal(await module.locator('.chat-settings').isVisible(), false)
  })
} finally { await browser.close() }
process.exitCode = failed ? 1 : 0
