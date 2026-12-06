import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

/** ADR-016: reconnect can deliver the fallback delta after the same notice arrived in a snapshot. */
test('the checkpoint fallback decodes as an event and MessageRow renders it once after replay', async () => {
  globalThis.location = new URL('http://localhost/')
  globalThis.window = { location: globalThis.location, localStorage: { getItem: () => null, setItem() {} } }
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: 'custom' })
  try {
    const { decodeServerEnvelope } = await server.ssrLoadModule('/src/protocol.ts')
    const { MessageRow } = await server.ssrLoadModule('/src/App.tsx')
    const { useHarnessStore } = await server.ssrLoadModule('/src/store.ts')
    const state = () => useHarnessStore.getState()
    const thread = state().createThread()
    const run_id = '00000000000000000000000001'
    const prompt_id = '00000000000000000000000002'
    const message = 'This turn has no rewind point because the workspace exceeds the checkpoint size limit.'
    const event = { event_kind: 'checkpoint_skipped', message }
    const delta = { kind: 'text', run_id, text: message + '\n\n', event }
    const decoded = decodeServerEnvelope({ type: 'run.delta', payload: delta })
    assert.deepEqual(decoded.payload, { kind: 'event', run_id, event })
    const receive = (type, payload) => state().receiveEnvelope({ type, payload, thread_id: thread, machine_id: 'test' })
    const answer = () => state().threads[thread].messages.find((item) => item.role === 'assistant')
    for (const reconnect of [false, true]) {
      if (reconnect) {
        assert.equal(receive('thread.snapshot', { messages: [answer()], active_run: null, open_gate: null, project_key: null }), true)
      }
      receive('run.started', { run_id, prompt_id })
      receive('run.delta', delta)
      assert.equal(answer().content, '')
      assert.deepEqual(answer().events.filter((item) => item.event_kind === 'checkpoint_skipped'),
        reconnect ? [event, event] : [event])
      const html = renderToStaticMarkup(createElement(MessageRow, {
        threadId: thread, symphonyLaunches: new Map(), message: answer(),
      }))
      assert.equal(html.split(message).length - 1, 1)
    }
  } finally {
    await server.close()
  }
})
