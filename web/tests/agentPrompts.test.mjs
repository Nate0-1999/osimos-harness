import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

/** P2 / SD-178: the editor compares the actual saved prompt and shipped response rules. */
test('the agent prompt comparison keeps shared words on both sides and marks changes', async () => {
  globalThis.location = new URL('http://localhost/')
  globalThis.window = { location: globalThis.location, localStorage: { getItem: () => null, setItem() {} } }
  const server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null }, appType: 'custom' })
  try {
    await server.ssrLoadModule('/src/App.tsx')
    const { PromptComparison } = await server.ssrLoadModule('/src/AgentPrompts.tsx')
    const diff = [['removed', '<my words>'], ['added', 'Shipped words'], ['same', ' Return JSON.']]
    const html = renderToStaticMarkup(createElement(PromptComparison, { diff }))
    assert.match(html, /<del>&lt;my words&gt;<\/del> Return JSON\./u)
    assert.match(html, /<ins>Shipped words<\/ins> Return JSON\./u)
  } finally { await server.close() }
})
