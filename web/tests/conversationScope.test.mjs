import assert from 'node:assert/strict'
import test from 'node:test'
import { createServer } from 'vite'

/** ADR-018 / A-035: two graph instances retain independent scopes while inspecting a Memory session. */
test('conversation selection routes both scope actions to the requesting instance', async () => {
  const data = new Map()
  const events = new EventTarget()
  globalThis.localStorage = {getItem:key=>data.get(key) ?? null,setItem:(key,value)=>data.set(key,value)}
  globalThis.window = globalThis
  globalThis.addEventListener = events.addEventListener.bind(events)
  globalThis.dispatchEvent = events.dispatchEvent.bind(events)
  const server = await createServer({configFile:false,server:{middlewareMode:true,ws:false,watch:null},
    optimizeDeps:{noDiscovery:true},logLevel:'silent'})
  try {
    const {createHostPluginApi,RACK_MANIFESTS} = await server.ssrLoadModule('/src/rack.tsx')
    const graph = RACK_MANIFESTS.memory_graph
    const target = {kind:'thread',id:'outside',thread_ids:['outside'],name:'Repo',source_instance_id:'memory_conversations'}
    const first = createHostPluginApi(graph,null,'graph-left',target).events
    const second = createHostPluginApi(graph,null,'graph-right',target).events
    const action = type => ({type,module_id:'memory_graph'})
    await first.dispatch({...action('rack.scope.set'),scope:'GLOBAL'})
    await second.dispatch({...action('rack.scope.set'),scope:'ATTUNED'})
    assert.equal(await first.dispatch(action('rack.scope.get')),'GLOBAL')
    assert.equal(await second.dispatch(action('rack.scope.get')),'ATTUNED')
  } finally { await server.close() }
})
