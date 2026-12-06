/** A-035 / A-036 / SD-175: inspect and correct an outside turn through the shipped Rack bridge. */
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
const { chromium } = createRequire(new URL('../../web/package.json', import.meta.url))('playwright-core')
const arg = name => process.argv[process.argv.indexOf(name) + 1]
const browser = await chromium.launch({channel: 'chrome', headless: true})
try {
  const page = await browser.newPage({viewport:{width:1267,height:928}})
  page.setDefaultTimeout(7000)
  const thread = '00000000-0000-4000-8000-000000000001'
  const label = 'Codex · repo · First question'
  const answer = 'Recorded answer. '.repeat(25) + 'Final words.'
  const card = (band, index) => ({memory_id:String(index),label:band,body:'Stored fact',score:0.5,
    shown_as:band,outcome:null,delivered:null,contributions:{}})
  const cards = ['injected','pinned','budget_cut'].map(card)
  for (const outcome of ['removed:never','auto_exited','mid_thread_removed']) {
    cards.push({...card('injected', cards.length), outcome})
  }
  cards.push({...card('injected', 6), delivered:true, outcome:'mid_thread_removed'})
  const turns = [
    {turn_id:'none',prompt:'No prepare',answer:'',injections:[]},
    {turn_id:'empty',prompt:'Empty prepare',answer:'',injections:[{injection_id:'empty',cards:[]}]},
    {turn_id:'pending',prompt:'Pending turn',answer,injections:[{injection_id:'batch',cards}]},
  ]
  const feedback = []
  await page.route('**/v1/conversations', r => r.fulfill({json:[{
    thread_id:thread, host:'codex', session_id:'opaque-session', project:'/tmp/repo', first_prompt:'First question',
  }]}))
  await page.route('**/v1/conversations/*/turns', r => r.fulfill({json:turns}))
  await page.route('**/v1/approval-queue?*', r => r.fulfill({json:{cards:[]}}))
  await page.route('**/v1/rack/query?resource=memory_graph', r => r.fulfill({json:{status:'live',as_of:null,
    data:{nodes:[{memory:{memory_id:'other',label:'Later fact',body:'New evidence',status:'active'}}]}}}))
  await page.route('**/v1/feedback', r => {
    const correction = r.request().postDataJSON()
    feedback.push(correction)
    const member = cards.find(c => c.memory_id === correction.memory_id)
    if (member) member.outcome = correction.signal
    return r.fulfill({json:{ok:true}})
  })
  await page.addInitScript(() => {
    if (window !== window.top) return
    localStorage.setItem('osimos.stage.sheet-mode.v1','true')
    const mod = {module_id:'memory',instance_id:'memory',x:0,y:0,width:24,height:18}
    localStorage.setItem('osimos.stage.layout.v5',JSON.stringify({version:5,active_layer_id:'review',removed_layers:[],
      scopes:{memory:'ATTUNED'},layers:[{layer_id:'review',name:'Work',camera:{x:18,y:20,zoom:1},
        modules:[mod],removed_modules:['threads','conversation','palace_queue','palace_nebula'].map(id=>({...mod,module_id:id,instance_id:id}))}]}))
  })
  await page.goto(arg('--base-url'))
  const picker = page.getByRole('combobox',{name:'Conversation',exact:true})
  await picker.selectOption({label})
  assert.match(await picker.getAttribute('aria-description'), /opaque-session/)
  const frame = page.frameLocator('iframe[title="Memory Palace"]')
  const select = frame.getByRole('combobox',{name:'Turn'})
  await select.waitFor()
  await frame.locator('[data-memory-id="0"]').getByRole('button',{name:'Shouldn’t have been injected'}).waitFor()
  await frame.getByRole('button',{name:'Expand answer'}).click()
  await frame.getByText(/Final words\.$/).waitFor()
  await frame.getByRole('button',{name:'Collapse answer'}).click()
  await select.selectOption('none')
  await frame.getByText('No injection recorded.').waitFor()
  await select.selectOption('empty')
  await frame.getByText('No memories selected.').waitFor()
  await frame.getByRole('button',{name:'Find memory'}).click()
  await frame.getByRole('textbox',{name:'Find memory'}).fill('Later')
  await frame.getByRole('button',{name:'Should have been injected',exact:true}).click()
  await frame.getByText('Feedback saved.',{exact:true}).waitFor()
  await frame.getByRole('button',{name:'Review (0)'}).click()
  await frame.getByText('No memories waiting for review.').waitFor()
  await frame.getByRole('button',{name:'Review',exact:true}).click()
  await select.selectOption('pending')
  for (const id of [3,4,5]) {
    const article = frame.locator('[data-memory-id="'+id+'"]')
    assert.equal(await article.getAttribute('data-tone'),'near-miss')
    await article.getByText(/Not delivered/).waitFor()
    await article.getByRole('button',{name:'Should have been injected',exact:true}).waitFor()
  }
  assert.equal(await frame.locator('[data-memory-id="6"]').getAttribute('data-tone'),'context')
  for (const [i, name] of ['injected','pinned','budget_cut'].entries()) {
    const article = frame.locator('[data-memory-id="'+i+'"]')
    if (name !== 'budget_cut') assert.equal(await article.getAttribute('data-tone'),'context')
    await article.getByRole('button',{name:name==='budget_cut'?'Should have been injected':'Shouldn’t have been injected',exact:true}).press('Enter')
    await article.getByText(name === 'budget_cut' ? /mid thread added/ : /mid thread removed/).waitFor()
    if (name !== 'budget_cut') assert.equal(await article.getAttribute('data-tone'),'near-miss')
  }
  assert.deepEqual(feedback.map(f=>[f.injection_id,f.memory_id,f.signal]),[
    ['empty','other','mid_thread_added'],['batch','0','mid_thread_removed'],
    ['batch','1','mid_thread_removed'],['batch','2','mid_thread_added'],
  ])
  await picker.selectOption({label:'Follow Threads'})
  await frame.locator('.memory-panel__content').waitFor()
  assert.equal(await picker.inputValue(),'')
} finally { await browser.close() }
