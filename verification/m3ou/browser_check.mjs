/** PLAN M3OU / B.6: browser regressions use explicit speech doubles; native_walk proves native audio separately. */
import { expectPhoneConversation, expectT3Screen, selectConversationStyle } from '../conversation_style.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {mkdir,writeFile} from 'node:fs/promises'
const require=createRequire(new URL('../../web/package.json',import.meta.url))
const {chromium}=require('playwright-core')
const arg=name=>process.argv[process.argv.indexOf(name)+1]
const base=arg('--base-url'), fixture=arg('--fixture'), output=arg('--evidence-dir')
if(process.argv.includes('--restore')) process.exit(0) // This speech regression has no daemon-restoration contract.
const browser=await chromium.launch({channel:'chrome',headless:true})
const context=await browser.newContext({viewport:{width:1440,height:1000}})
await context.addInitScript(()=>{
 window.speechTest={recognitions:[],utterances:[],cancelled:0}
 window.SpeechRecognition=class {
   constructor(){window.speechTest.recognitions.push(this);this.results=[];this.active=false}
   start(){this.active=true;this.onaudiostart?.()}
   stop(){this.active=false;this.onend?.()}
   abort(){this.active=false;this.onend?.()}
   dictate(text,final=true){this.results.push({isFinal:final,0:{transcript:text}});this.onresult?.({results:this.results})}
 }
 window.SpeechSynthesisUtterance=class{constructor(text){this.text=text}}
 Object.defineProperty(window,'speechSynthesis',{value:{
  speak(utterance){window.speechTest.utterances.push(utterance);queueMicrotask(()=>utterance.onstart?.())},
  cancel(){window.speechTest.cancelled++},
 }})
})
const page=await context.newPage()
const conversation=()=>page.frameLocator('[data-testid="rack-plugin-frame-conversation"]')
const contentFrame=()=>page.frames().find(frame=>{
 const query=new URL(frame.url()).searchParams
 return query.get('rack_module')==='conversation' && !query.has('settings_only')
})
const wait=async predicate=>{for(let n=0;n<150;n++){if(await predicate())return;await page.waitForTimeout(100)}throw Error('Timed out waiting for browser state')}
// Native acceptance covers pointer taps. Use accessible keyboard activation here
// so this deterministic API regression is independent of scaled-iframe coordinates.
const activate=async button=>{await wait(()=>button.isEnabled());await button.focus();await button.press('Enter')}
const dictate=async text=>contentFrame().evaluate(text=>window.speechTest.recognitions.at(-1).dictate(text),text)
try{
 await mkdir(output,{recursive:true})
 await page.goto(`${base}/?fixture=${encodeURIComponent(fixture)}`)
 await page.frameLocator('[data-testid="rack-plugin-frame-threads"]').locator('.thread-item--selected').waitFor()
 await expectT3Screen(page)
 await selectConversationStyle(page, 'Focused')
 await activate(page.getByRole('button',{name:'Sheet',exact:true}))
 await conversation().getByTestId('composer').waitFor()
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 await wait(()=>contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1)?.active))
 const prompt='Out Loud regression: answer the heartbeat check.'
 await dictate(prompt)
 await wait(async()=>await conversation().getByTestId('composer').inputValue()===prompt)
 assert.equal(await conversation().locator('.message--user').count(),0,'Dictation does not send before the trigger word')
 await page.screenshot({path:`${output}/dictation-draft.png`})
 await dictate('Send.')
 const gate=page.frameLocator('[data-testid="rack-plugin-frame-gate"]')
 await gate.getByTestId('memory-gate').waitFor({timeout:60000})
 // The gate and speech controls receive their snapshots in separate frames.
 await conversation().getByText('Waiting for the conversation…',{exact:true}).waitFor()
 assert.equal(await conversation().getByTestId('send').isEnabled(),false)
 assert.equal(await contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1).active),false)
 await activate(gate.getByTestId('memory-gate-continue'))
 await wait(()=>contentFrame().evaluate(()=>window.speechTest.utterances.length>0))
 const spoken=await contentFrame().evaluate(()=>window.speechTest.utterances.at(-1).text)
 assert.match(spoken,/M2H final post/)
 await page.screenshot({path:`${output}/response-read-aloud.png`})
 await contentFrame().evaluate(()=>window.speechTest.utterances.at(-1).onend())
 await wait(()=>contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1)?.active))
 await dictate('An editable spoken draft')
 await conversation().getByTestId('composer').fill('Edited with the keyboard')
 assert.equal(await contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1).active),false)
 await activate(conversation().getByRole('button',{name:'Read aloud',exact:true}))
 await activate(conversation().getByRole('button',{name:'Interrupt and listen',exact:true}))
 assert.equal(await contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1).active),true)
 assert.ok(await contentFrame().evaluate(()=>window.speechTest.cancelled>0))
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 assert.equal(await contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1).active),false)
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 await page.reload()
 await activate(page.getByRole('button',{name:'Sheet',exact:true}))
 await wait(async()=>await conversation().getByRole('button',{name:'Out Loud',exact:true}).getAttribute('aria-pressed')==='true')
 await wait(()=>contentFrame().evaluate(()=>window.speechTest.utterances.length>0))
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 await wait(()=>contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1)?.active))
 await contentFrame().evaluate(()=>{
  const recognition=window.speechTest.recognitions.at(-1)
  recognition.onerror({error:'not-allowed'});recognition.onend()
 })
 await conversation().getByText('Microphone access is blocked.',{exact:false}).waitFor()
 await page.screenshot({path:`${output}/microphone-denied.png`})
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 await page.setViewportSize({width:600,height:844})
 await activate(page.getByRole('button',{name:'Sheet',exact:true}))
 await page.locator('[data-rack-module="conversation"]').scrollIntoViewIfNeeded()
 await conversation().getByTestId('composer').scrollIntoViewIfNeeded()
 await page.mouse.move(0,0)
 await page.waitForTimeout(500)
 assert.equal(await page.locator('[data-rack-module="conversation"]').evaluate(el=>getComputedStyle(el).position),'relative')
 // Resizing mounts a phone voice frame before T3 binds it to the selected thread.
 // Finish that transition before reloading, then wait for the restored conversation.
 const openPhoneVoice=async()=>{
  await expectPhoneConversation(page)
  await activate(page.getByRole('button',{name:'Out Loud controls'}))
  const voice=page.frameLocator('#phone-voice iframe[src*="voice_thread="]')
  await voice.getByText(`Thread · ${prompt}`,{exact:true}).waitFor()
  await voice.getByText('Send a message in T3 or pick a thread in Threads first.',{exact:true}).waitFor({state:'hidden'})
 }
 await page.setViewportSize({width:390,height:844})
 await openPhoneVoice()
 await page.reload({ waitUntil: 'domcontentloaded' })
 await openPhoneVoice()
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 await conversation().getByText('Reading aloud…',{exact:true}).waitFor()
 await activate(conversation().getByRole('button',{name:'Interrupt and listen',exact:true}))
 await wait(()=>contentFrame().evaluate(()=>window.speechTest.recognitions.at(-1)?.active))
 await dictate('A phone voice draft')
 const phoneDraft = conversation().locator('.t3-voice > div').filter({hasText:'A phone voice draft'})
 await phoneDraft.waitFor()
 assert.equal(await phoneDraft.evaluate(el=>el.firstChild.textContent.trim()),'A phone voice draft')
 assert.equal(await phoneDraft.getByRole('button',{name:'Send',exact:true}).isEnabled(),true)
 await page.screenshot({path:`${output}/phone.png`})
 await activate(conversation().getByRole('button',{name:'Out Loud',exact:true}))
 const unsupported=await browser.newContext()
 await unsupported.addInitScript(()=>{delete window.SpeechRecognition;delete window.webkitSpeechRecognition})
 const fallback=await unsupported.newPage()
 await fallback.goto(`${base}/?fixture=${encodeURIComponent(fixture)}`)
 await selectConversationStyle(fallback, 'Focused')
 const fallbackConversation=fallback.frameLocator('[data-testid="rack-plugin-frame-conversation"]')
 await fallbackConversation.getByText('This browser does not support Out Loud. Typing is available.').waitFor()
 assert.equal(await fallbackConversation.getByRole('button',{name:'Out Loud',exact:true}).isDisabled(),true)
 assert.equal(await fallbackConversation.getByTestId('composer').isEnabled(),true)
 await fallback.screenshot({path:`${output}/unsupported-browser.png`})
 await unsupported.close()
 const result={speech_doubles:true,dictation_waits_for_send:true,send_uses_memory_gate:true,response_spoken:true,listening_after_response:true,typing_interrupts_dictation:true,control_interrupts_speech:true,preference_survives_reload:true,microphone_denied_explained:true,unsupported_keeps_typing:true}
 await writeFile(`${output}/regression.json`,JSON.stringify(result,null,2))
 console.log('Out Loud browser regression PASS',result)
}catch(error){
 await page.screenshot({path:`${output}/failure.png`})
 console.error(await contentFrame()?.evaluate(()=>({speech:window.speechTest,preferred:Object.keys(localStorage).filter(key=>key.startsWith('osimos.out-loud:')).map(key=>localStorage.getItem(key)==='true')})))
 throw error
}finally{await browser.close()}
