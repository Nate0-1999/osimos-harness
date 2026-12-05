/** SPEC D.2 148: the packaged Rack heartbeat reaches gate, answer, receipt, and journal. */

import { expectT3Screen, selectConversationStyle } from '../conversation_style.mjs'
import { createRequire } from 'node:module'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'

const requireFromWeb = createRequire(new URL('../../web/package.json', import.meta.url))
const { chromium } = requireFromWeb('playwright-core')
const args = process.argv.slice(2)
const baseUrl = argument('--base-url')
const fixture = argument('--fixture')
const evidenceDir = resolve(argument('--evidence-dir'))
const prompt = 'Open the memory gate, then answer the heartbeat check.'
const answer = 'M2H final post: the relay stays explicit, candidates remain reviewable, and contradictions never passively resolve.'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const context = await browser.newContext({ viewport: { width: 1280, height: 720 } })
const page = await context.newPage()
const priorCatalog = JSON.stringify({ state: {
  catalog: [{ thread_id: '11111111-1111-4111-8111-111111111111', title: 'Unrelated prior identity',
    created_at: '2026-01-01T00:00:00.000Z', updated_at: '2026-01-01T00:00:00.000Z' }],
  selectedThreadId: '11111111-1111-4111-8111-111111111111',
}, version: 0 })
await page.addInitScript((value) => {
  localStorage.setItem('harness.thread-catalog.v1', value)
}, priorCatalog)

try {
  await mkdir(evidenceDir, { recursive: true })
  const response = await page.goto(`${baseUrl}/?fixture=${encodeURIComponent(fixture)}`, {
    waitUntil: 'domcontentloaded',
  })
  if (response === null || !response.ok()) {
    throw new Error(`packaged heartbeat did not load: ${response?.status() ?? 'no response'}`)
  }

  await expectT3Screen(page)
  await selectConversationStyle(page, 'Focused')
  const threads = frame('threads')
  const conversation = frame('conversation')
  await threads.getByTestId('new-thread').waitFor({ state: 'visible' })
  await threads.locator('.thread-item--selected').waitFor({ state: 'visible' })
  await conversation.getByTestId('composer').waitFor({ state: 'visible' })
  await waitUntil(async () => conversation.getByTestId('composer').isEnabled())
  // SPEC D.2 / FL-178: a different daemon at the same browser origin cannot inherit this catalog.
  if (await threads.getByText('Unrelated prior identity', { exact: true }).count() !== 0) {
    throw new Error('Packaged startup loaded the unscoped catalog of another identity')
  }
  if (await page.evaluate(() => localStorage.getItem('harness.thread-catalog.v1')) !== priorCatalog) {
    throw new Error('Packaged startup changed the prior identity catalog')
  }

  if (args.includes('--restore')) {
    const trace = await fetchJson(`${baseUrl}/__scenario__/heartbeat`)
    if (!journalContains(trace, prompt, answer) || trace.prepare_calls !== 0) {
      throw new Error('A fresh daemon did not restore the preserved heartbeat journal')
    }
    if (trace.compaction_histories < 1) {
      throw new Error('Reinstall lost the compacted provider history')
    }
    await conversation.getByText(answer, { exact: true }).waitFor({ state: 'visible' })
    await conversation.getByText(
      'The answer could not finish. Try sending the prompt again. Partial answer kept.', { exact: true },
    ).waitFor({ state: 'visible' })
    await page.screenshot({ path: resolve(evidenceDir, '05-reinstall-restored.png') })
    const resultPath = resolve(evidenceDir, 'heartbeat.json')
    const result = JSON.parse(await readFile(resultPath, 'utf8'))
    result.reinstall_restores_journal_and_failure = true
    await writeFile(resultPath, `${JSON.stringify(result, null, 2)}\n`, 'utf8')
    console.log(`M3FP reinstall heartbeat PASS: ${JSON.stringify(result)}`)
    await context.close()
    await browser.close()
    process.exit(0)
  }

  await conversation.getByTestId('composer').fill(prompt)
  // F077: changing the iframe's Conversation mode must preserve its unsent draft.
  await selectConversationStyle(page, 'Deck')
  await selectConversationStyle(page, 'Focused')
  await waitUntil(async () => await conversation.getByTestId('composer').inputValue() === prompt)
  await conversation.getByTestId('composer').press('Enter')
  await frame('gate').getByTestId('memory-gate').waitFor({ state: 'visible' })
  // SPEC B.6 r14 / M3GD: reviewing memory holds the send, not the owner's draft.
  await conversation.getByText('Memory review', { exact: true }).waitFor()
  await conversation.getByTestId('composer').fill('Draft while reviewing memory')
  if (await conversation.getByTestId('send').isEnabled()) {
    throw new Error('Memory review must finish before sending another prompt')
  }
  await conversation.getByTestId('composer').fill('')
  await page.screenshot({ path: resolve(evidenceDir, '01-first-prompt-gate.png') })

  await frame('gate').getByTestId('memory-gate-continue').click()
  await conversation.getByText(answer, { exact: true }).waitFor({ state: 'visible' })
  if ((await conversation.locator('.message--assistant').innerText()).includes('Private heartbeat')) {
    throw new Error('Tagged model reasoning leaked into the answer')
  }
  await page.screenshot({ path: resolve(evidenceDir, '02-first-answer.png') })

  let trace
  await waitUntil(async () => {
    trace = await fetchJson(`${baseUrl}/__scenario__/heartbeat`)
    return trace.receipt_lines > 0 && journalContains(trace, prompt, answer)
  })
  if (
    trace.packaged_assets !== true ||
    trace.prepare_calls !== 1 ||
    trace.commit_calls !== 1 ||
    trace.receipt_lines < 1
  ) {
    throw new Error(`heartbeat boundaries are not exact: ${JSON.stringify(trace)}`)
  }

  const result = {
    fixture,
    packaged_assets: trace.packaged_assets,
    first_prompt_prepare_calls: trace.prepare_calls,
    first_prompt_commit_calls: trace.commit_calls,
    receipt_lines: trace.receipt_lines,
    journal_has_prompt_and_answer: true,
  }
  // ADR-015: the shell requires macOS sandbox-exec; read exercises a real tool on every host.
  const toolPrompt = 'Explain, read the heartbeat fixture, then explain the result.'
  const toolAnswer = 'I will read the fixture.\n\nThe file contains M3FZ-HEARTBEAT.\n\n'
  // F072 / PLAN M3CP: a completed send must clear and release the same composer.
  await waitUntil(async () =>
    await conversation.getByTestId('composer').isEnabled() &&
    await conversation.getByTestId('composer').inputValue() === '')
  await conversation.getByTestId('composer').fill(toolPrompt)
  await conversation.getByTestId('composer').press('Enter')
  await conversation.getByText('The file contains M3FZ-HEARTBEAT.', { exact: true })
    .waitFor({ state: 'visible' })
  await waitUntil(async () => {
    trace = await fetchJson(`${baseUrl}/__scenario__/heartbeat`)
    return trace.conversations.some(({ messages }) => {
      const user = messages.findLast((message) => message.content === toolPrompt)
      const assistant = messages.findLast((message) => message.run_id === user?.run_id &&
        message.role === 'assistant')
      return user?.state === 'end_turn' && assistant?.partial === false &&
        assistant.content === toolAnswer &&
        assistant.events.some((event) => event.event_kind === 'proposed_response' &&
          event.primary === 'Check it again.') &&
        assistant.events.some((event) => event.event_kind === 'function_tool_result' &&
          JSON.stringify(event).includes('M3FZ-HEARTBEAT'))
    })
  })
  await page.screenshot({ path: resolve(evidenceDir, '03-talk-tool-talk.png') })
  result.tool_turn_ends_clean_with_proposal_and_journal = true
  await waitUntil(async () =>
    await conversation.getByTestId('composer').isEnabled() &&
    await conversation.getByTestId('composer').inputValue() === '')
  result.consecutive_sends_without_reload = true
  await conversation.getByTestId('composer').fill('/compact')
  await conversation.getByTestId('composer').press('Enter')
  await conversation.getByText('Context compacted with memories-then-drop.', { exact: true })
    .waitFor({ state: 'visible' })
  await waitUntil(async () => {
    trace = await fetchJson(`${baseUrl}/__scenario__/heartbeat`)
    return trace.compactions >= 1 && trace.compaction_histories >= 1
  })
  await conversation.getByTestId('compaction-completed').first().waitFor({ state: 'visible' })
  await page.screenshot({ path: resolve(evidenceDir, '06-compaction.png') })
  result.compaction_and_durable_history = true
  await waitUntil(async () => conversation.getByTestId('composer').isEnabled())
  await conversation.getByTestId('composer').fill('Show the heartbeat failure reason.')
  await conversation.getByTestId('composer').press('Enter')
  const failure = 'The answer could not finish. Try sending the prompt again. Partial answer kept.'
  await conversation.getByText(failure, { exact: true }).waitFor({ state: 'visible' })
  await page.reload({ waitUntil: 'domcontentloaded' })
  await conversation.getByText(failure, { exact: true }).waitFor({ state: 'visible' })
  await page.screenshot({ path: resolve(evidenceDir, '04-failure-reason-after-reload.png') })
  result.failure_reason_survives_reload = true
  // A-033 / A-021: show the setting that blocked an archive in either entry point.
  const missingKey = "Memory's model key is not set. Set SPINE_OPENAI_API_KEY in Memory."
  await page.route('**/v1/threads/*/archive', route => route.fulfill({
    status: 503, json: { detail: missingKey },
  }))
  for (const [panel, button] of [
    [conversation, conversation.getByTestId('archive-thread')],
    [threads, threads.locator('.thread-item--selected .thread-item__archive')],
  ]) {
    await button.press('Enter')
    await panel.getByRole('dialog', { name: /^Archive/ }).getByRole('button', { name: 'Yes' }).press('Enter')
    await panel.getByRole('alert').filter({ hasText: missingKey }).waitFor()
  }
  result.archive_names_missing_key_in_threads_and_chat = true
  await page.route('**/v1/model-policies', route => route.fulfill({ json: {
    policies: {}, curator_error: 'unavailable',
    policy_errors: { curator: 'unavailable', extractor: 'unavailable' },
  } }))
  await page.getByTestId('app-settings-toggle').click()
  await page.getByRole('button', {name: 'Agents', exact: true}).click()
  const policyStatus = page.locator('.agent-policy-settings').getByRole('status')
  await policyStatus.getByText(/Extractor policy could not be loaded/).waitFor()
  const messages = await policyStatus.innerText()
  for (const role of ['Curator', 'Extractor']) {
    if (messages.split(role + ' policy could not be loaded. Reload to try again.').length !== 2) {
      throw new Error(messages)
    }
  }
  result.settings_names_each_unreadable_policy_once = true
  // ADR-018: a module must not transfer its capability to an external host.
  const refusedFrame = await context.newPage()
  const refusal = refusedFrame.waitForEvent('pageerror')
  await refusedFrame.goto(`${baseUrl}/?rack_module=conversation&rack_host=https://outside.invalid`)
  if ((await refusal).message !== 'rack frame did not receive a valid local host origin') {
    throw new Error('Expected the local host credential wall')
  }
  await refusedFrame.close()
  result.external_rack_host_refused = true
  await writeFile(
    resolve(evidenceDir, 'heartbeat.json'),
    `${JSON.stringify(result, null, 2)}\n`,
    'utf8',
  )
  console.log(`M3FP packaged heartbeat PASS: ${JSON.stringify(result)}`)
} finally {
  await context.close()
  await browser.close()
}

function frame(moduleId) {
  return page.frameLocator(`[data-testid="rack-plugin-frame-${moduleId}"]`)
}

function journalContains(trace, expectedPrompt, expectedAnswer) {
  return trace.conversations.some(({ messages }) => {
    const contents = messages.map((message) => message.content)
    return contents.includes(expectedPrompt) && contents.includes(expectedAnswer)
  })
}

async function waitUntil(predicate, timeoutMs = 15_000) {
  const deadline = Date.now() + timeoutMs
  let lastError
  while (Date.now() < deadline) {
    try {
      if (await predicate()) return
    } catch (error) {
      lastError = error
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 100))
  }
  throw lastError ?? new Error('heartbeat condition did not settle')
}

async function fetchJson(url) {
  const response = await fetch(url)
  const payload = await response.json()
  if (!response.ok) throw new Error(`${response.status} from ${url}: ${JSON.stringify(payload)}`)
  return payload
}

function argument(name) {
  const index = args.indexOf(name)
  const value = index < 0 ? undefined : args[index + 1]
  if (typeof value !== 'string' || value.length === 0) {
    throw new Error(`${name} is required`)
  }
  return value
}
