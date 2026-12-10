import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

// The web build resolves extensionless local TypeScript imports.
registerHooks({ resolve(specifier, context, next) {
  return next(context.parentURL?.includes('/web/src/') && specifier.startsWith('./') && !specifier.endsWith('.ts') ? specifier + '.ts' : specifier, context)
} })
const { useHarnessStore } = await import('../src/store.ts')
const { HarnessSocketClient } = await import('../src/socket.ts')

/** SD-191 / PLAN M8T3: Channel Stack follows a native rename while its thread stays selected. */
test('a catalog poll updates the already named selected thread', () => {
  const thread_id = '90000000-0000-4000-8000-000000000001'
  useHarnessStore.setState({ catalog: [{ thread_id, title: 'First prompt' }], selectedThreadId: thread_id })
  useHarnessStore.getState().markThread(thread_id, { title: 'Apricot field notes' })
  assert.equal(useHarnessStore.getState().catalog[0].title, 'Apricot field notes')
})

/** A-121: a restored selection cannot open damaged or hidden archived work. */
test('catalog refresh selects visible healthy work and both selection entries refuse damage', () => {
  const ids = [1, 2, 3].map(n => '90000000-0000-4000-8000-00000000000' + n)
  const catalog = ids.map((thread_id, i) => ({
    thread_id, title: String(i), created_at: '2026-11-30T00:00:00.000Z',
    updated_at: '2026-11-30T00:00:00.000Z', project_key: null,
  }))
  useHarnessStore.setState({ catalog, selectedThreadId: ids[0] })
  const rows = [{ ...catalog[0], damage: 'Restore from a verified backup.' },
    { ...catalog[1], archived: true }, catalog[2]]
  const state = () => useHarnessStore.getState()
  state().hydrateCatalog(rows)
  assert.equal(state().selectedThreadId, ids[2])
  state().selectThread(ids[0])
  assert.equal(state().selectedThreadId, ids[2])
  const socket = new HarnessSocketClient()
  socket.requestSnapshot = () => assert.fail('a damaged selection must not request a snapshot')
  socket.selectThread(ids[0])
  assert.equal(state().selectedThreadId, ids[2])
  state().hydrateCatalog(rows.map(entry => ({ ...entry, archived: true })))
  assert.equal(state().selectedThreadId, null)
})
