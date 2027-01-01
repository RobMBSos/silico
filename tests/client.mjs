// Exercise script load order, trial rows and ADC traces without network or a DOM package.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'
import {createHash,webcrypto} from 'node:crypto'

class Element {
  constructor(tagName){
    this.tagName=tagName;this.style={setProperty(){}};this.children=[];this.options=this.children;this.dataset={}
    const has=name=>(this.className||'').split(' ').includes(name)
    const drop=name=>{this.className=(this.className||'').split(' ').filter(c=>c&&c!==name).join(' ')}
    this.classList={add:name=>{if(!has(name))this.className=((this.className||'')+' '+name).trim()},remove:drop,contains:has,
      toggle:(name,on=!has(name))=>{on?this.classList.add(name):drop(name);return on}}
  }
  showModal(){this.open=true}
  close(){this.open=false}
  setAttribute(name,value){this[name]=value}
  addEventListener(name,fn){this['on'+name]=fn}
  append(...items){this.children.push(...items)}
  prepend(...items){this.children.unshift(...items)}
  replaceChildren(...items){this.children=this.options=items}
  add(item){this.append(item)}
  all(){return [this,...this.children.flatMap(child=>child instanceof Element?child.all():[])]}
}
const nodes=new Map()
const listeners={}
const document={
  body:Object.assign(new Element('body'),{className:'opening'}),
  addEventListener:(name,fn)=>{listeners[name]=fn},
  createElement:tag=>new Element(tag),
  createElementNS:(_,tag)=>new Element(tag),
  getElementById(id){
    if(!nodes.has(id))nodes.set(id,new Element(id))
    return nodes.get(id)
  }
}
const root=new URL('../harness/',import.meta.url)
const html=readFileSync(new URL('studio.html',root),'utf8')
const page=vm.createContext({document,window:{},Option:Element,fetch:()=>new Promise(()=>{}),setTimeout,clearTimeout})
for(const [,file] of html.matchAll(/<script src="\/([^"]+)"/g)){
  vm.runInContext(readFileSync(new URL(file,root),'utf8'),page,{filename:file})
}
assert.equal(typeof document.getElementById('guide').onclick,'function')
assert.match(html,/<body class="opening">/)
assert.match(html,/id="opening" role="status"/)
assert.equal(document.body.classList.contains('opening'),true)
page.studioApi=vm.runInContext('api',page)
// A new project gets its identity only after its first state request. Exercise
// the actual buttons, project switch and Assistant controls across that change.
{
  const fields=new Map()
  const transfer=vm.createContext({document:{...document,createElement:t=>Object.assign(new Element(t),{focus(){},removeAttribute(k){delete this[k]}}),
    getElementById(id){if(!fields.has(id))fields.set(id,new Element(id));return fields.get(id)}},
    window:{scrollTo(){}},Option:Element,fetch:()=>new Promise(()=>{}),setTimeout(){},clearTimeout(){}})
  for(const [,file] of html.matchAll(/<script src="\/([^"]+)"/g)){
    vm.runInContext(readFileSync(new URL(file,root),'utf8'),transfer,{filename:file})
  }
  const opened=await vm.runInContext(`(async()=>{
    const before={catalog:{items:[]},projects:[],blocks:[],tasks:{},files:[],version:'1'}
    const brief='Compare two amplifiers',block={id:'a',brief}
    const after={...before,projects:['Amp'],catalog:{items:[{name:'Amp',project_id:'amp-1'}]},blocks:[block]}
    let removed=false
    state=before
    render=()=>{}
    selection=()=>({})
    workMeter=()=>el('div')
    designRouting=()=>({node:el('div'),refresh(){},resolve:async()=>null})
    api=async(op,args={})=>{
      if(op==='create'){
        after.catalog.items[0].design_provider=args.design_provider
        return {project:'Amp',block:block.id}
      }
      if(op==='state'){
        if(removed&&args.block)throw Error('Design not found in this project')
        return removed?{...after,blocks:[]}:after
      }
      if(op==='assistant-history')return {ids:[]}
      if(op==='plan-hint')return false
      throw Error('Unexpected request '+op)
    }
    $('agents').value='codex'
    startDraft={name:'Amp',goal:brief}
    const start=el('section'),desk=el('section')
    projectStart(start)
    const provider=start.all().find(n=>n.ariaLabel==='Design model')
    provider.value='antigravity'
    provider.onchange()
    await start.all().find(n=>n.textContent==='Continue').onclick()
    await assistantPanel(desk,activeBlock())
    const read=label=>desk.all().find(n=>n.ariaLabel===label).value
    const result=[tab,read('Design model'),read('Design request'),designProvider(project,'another')]
    const model=desk.all().find(n=>n.ariaLabel==='Design model')
    model.value='claude'
    model.onchange()
    result.push(designProvider(),designProvider(project,'another'))
    result.push($('agents').value)
    $('agents').value='local'
    rememberRunProvider()
    model.value='antigravity'
    model.onchange()
    result.push($('agents').value,runProvider())
    recentViews.set(JSON.stringify(draftScope(project)),{view:tab,block:blockId})
    removed=true
    await resumeProject(project)
    result.push(tab,blockId)
    return JSON.stringify(result)
  })()`,transfer)
  assert.deepEqual(JSON.parse(opened),['Assistant','antigravity','Compare two amplifiers','antigravity','claude','antigravity','claude','local','local','Overview',''])

  assert.equal(transfer.document.body.classList.contains('opening'),false)
  // An explicit refresh bypasses the catalog cache. An unavailable saved ID
  // stays visible, even if the tool fails to list its models on the next try.
  const choices=await vm.runInContext(`(async()=>{
    const calls=[],box=el('section')
    let controls,area
    box.querySelector=()=>null
    box.insertBefore=node=>{area=node;node.after=value=>{controls=value}}
    preferences.models.codex={model:'prior',effort:'high'}
    api=async(op,args)=>{
      if(op!=='model-catalog')throw Error('Unexpected request '+op)
      calls.push([args.name,args.refresh])
      if(calls.length===3)throw Error('Cannot list models.')
      return args.refresh?{'':[],newer:['high']}:{'':[],prior:['high']}
    }
    await configureModel(box,'codex')
    const update=controls.all().find(n=>n.textContent==='Refresh models')
    const selected=()=>area.all().find(n=>n.ariaLabel?.endsWith(' Model')).value
    const results=[selected()]
    await update.onclick()
    results.push(selected(),controls.children[0].textContent)
    await update.onclick()
    results.push(selected(),controls.children[0].textContent,update.disabled,preferences.models.codex)
    return JSON.stringify([results,calls])
  })()`,transfer)
  assert.deepEqual(JSON.parse(choices),[
    ['prior','prior','Saved choice unavailable. Reset or select a supported model.','prior','Cannot list models.',false,{model:'prior',effort:'high'}],
    [['codex',false],['codex',true],['codex',true]]])
}
const run=vm.runInContext(`
  task='ota'
  state={tasks:{ota:{objective:{metric:'fom',direction:'maximize'}}}}
  const sample=el('section')
  monitor(sample,{records:[{status:'baseline',agent:'-',score:2,passed:true,metrics:{}}],
    selection:{agents:'local-check'},running:false,checkpoint:'Verified'},false,'score')
  sample
`,page)
assert.ok(run.all().some(e=>e.className==='panel trials'&&e.children.length===1))
const panel=vm.runInContext(`
  const testPanel=el('section')
  const metrics={adc:{codes:[0,1,2,3,4,5,6,7],transitions_mv:[840]},mismatch:{passed:2,count:2},pre_layout:{}}
  api=async op=>op==='build-list'?[{id:'one',job:'source',commit:'abc',state:'Passed',passed:true,archive:'digest',min_pass:0,metrics}]:{jobs:[],busy:false}
  layoutPanel(testPanel).then(()=>testPanel)
`,page)
assert.ok((await panel).all().some(e=>e.tagName==='svg'&&e.children.length>8))
const sampleNodes=(await panel).all()
assert.ok(sampleNodes.some(e=>e.textContent?.includes('Mismatch was advisory')))
const minimum=sampleNodes.find(e=>e.ariaLabel==='Minimum sample pass rate (%)')
const sampleHint=sampleNodes.find(e=>e.textContent?.includes('At 0%, mismatch is advisory'))
minimum.value='75'
minimum.oninput()
assert.match(sampleHint.textContent,/must reach the chosen sample pass rate/)
minimum.value='0.00'
minimum.oninput()
assert.match(sampleHint.textContent,/Even zero passing samples/)
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify([
  mismatchSettings({job:'a',samples:31,min_pass:75},'a'),
  mismatchSettings({job:'a',samples:31,min_pass:75},'b'),
  mismatchSettings({job:'a',metrics:{mismatch:{count:11}}},'a')])`,page)),
  [{count:31,threshold:75},{count:8,threshold:0},{count:11,threshold:0}])
const selectedLayout=JSON.parse(vm.runInContext(`(()=>{
  const original=window.history
  try{
    const list=[{job:'two',id:'later'},{job:'one',id:'first'}]
    window.history={state:{other:1},replaceState(data,title,...url){this.state=data;this.url=url}}
    rememberLayout('first')
    const kept=restoredLayout(list),absent=restoredLayout(list.slice(0,1))
    rememberLayout('')
    return JSON.stringify([kept,absent,restoredLayout(list),window.history.state.other,window.history.url])
  }finally{window.history=original}
})()`,page))
assert.deepEqual(selectedLayout,[{job:'one',id:'first'},null,null,1,[]])

const sweep=vm.runInContext(`
  const outputs_db=[[-1,-23,-25,-26],[-23,-1,-24,-26],[-25,-24,-1,-23],[-28,-24,-22,-1]]
  const nm=[1542.5,1547.5,1552.5,1557.5]
  channelPlot({channels:nm.map((n,i)=>({port:'ch'+(i+1),nm:n})),
    spectrum:{nm,outputs_db,fiber_db:outputs_db.map(a=>a.map(v=>v-12))}})
`,page)
const findChannel=label=>sweep.all().find(n=>n.textContent===label)
findChannel('CH3 · 1552.5 nm').onclick()
assert.ok(findChannel('1552.50 nm'))
const reference=sweep.all().find(n=>n.ariaLabel==='Transmission reference')
reference.value='fiber'
reference.onchange()
assert.ok(findChannel('-13.00 dB'))
assert.equal(findChannel('CH3 · 1552.5 nm')['aria-pressed'],'true')

const radio=vm.runInContext(`
  const host=el('section')
  const tt={nf_db:2.2,s21_db:16,s11_db:-15,s22_db:-13,pdc_mw:1.9,mu:1.00000996}
  rfPanel(host,{task:'lna',metrics:{...tt,corners:{mos_tt_27:tt}},
    rf:{mhz:[5725,5762.5,5800,5837.5,5875],mu_min_mhz:{mos_tt_27:100},
      curves:{mos_tt_27:{nf_db:[2.2,2.1,2.0,2.1,2.2],s21_db:[16,17,18,17,16]}}}})
  host
`,page)
assert.ok(radio.all().some(n=>n.textContent==='1.00000996'))
assert.ok(radio.all().find(n=>n.ariaLabel==='Process, temperature and switch state'))
// The band chart reads every curve at the crosshair, and Enter leaves a marker there.
const rfChart=radio.all().find(n=>n.tagName==='svg'&&String(n['aria-label']).startsWith('Frequency response'))
const rfRead=radio.all().find(n=>n.tagName==='output')
const key=name=>rfChart.onkeydown({key:name,preventDefault(){}})
key('ArrowRight')
assert.equal(rfRead.textContent,'5.838 GHz · S21 17.00 dB · NF 2.10 dB')
key('Enter')
assert.ok(radio.all().some(n=>n.tagName==='td'&&n.textContent==='M1'))
assert.ok(radio.all().some(n=>n.tagName==='td'&&n.textContent==='5.838'))
// Bandwidths come from the curves: the 3 dB width of the gain and where a port stays under −10 dB.
const derived=JSON.parse(vm.runInContext(`(()=>{
  const ghz=[4,4.5,5,5.5,6,6.5,7]
  const facts=rfDerive(ghz,[{key:'s21_db',role:'gain',values:[4,10,14,16,14,10,4]},{key:'s11_db',role:'match',values:[-2,-6,-12,-20,-12,-6,-2]},
    {key:'s22_db',role:'match',values:[-2,-3,-4,-5,-4,-3,-2]}],[5.4,5.6])
  return JSON.stringify(facts.map(f=>[f.kind,f.key,f.from??f.ghz,f.to??f.db]))
})()`,page))
assert.deepEqual(derived,[['peak','s21_db',5.5,16],['width','s21_db',4.875,6.125],['match','s11_db',4.833333333333333,6.166666666666667],['unmatched','s22_db',5.5,-5]])
// Touchstone: two ports list S11 S21 S12 S22, in any unit and number format.
const stone=JSON.parse(vm.runInContext(`JSON.stringify(rfTouchstone('! demo\\n# MHz S DB R 50\\n5000 -10 0 12 90 -30 0 -8 0\\n6000 -12 0 11 80 -31 0 -9 0\\n','amp.s2p'))`,page))
assert.deepEqual({ghz:stone.ghz,curves:stone.curves,ports:stone.ports,z0:stone.z0},{ghz:[5,6],curves:{s11_db:[-10,-12],s21_db:[12,11],s12_db:[-30,-31],s22_db:[-8,-9]},ports:2,z0:50})
// The reflection at each port keeps its angle and the file's reference impedance is read.
assert.deepEqual(Object.keys(stone.gamma),['s11','s22'])
assert.ok(Math.abs(stone.gamma.s11[0][0]-10**-.5)<1e-9&&Math.abs(stone.gamma.s11[0][1])<1e-9)
const smith=JSON.parse(vm.runInContext(`JSON.stringify([
  rfTouchstone('# GHz S MA R 75\\n1 0.5 90\\n2 0.5 -90\\n','a.s1p'),
  rfImpedance([0,0],50,5.8),rfImpedance([0,.5],50,1),rfImpedance([0,-.5],50,1),rfImpedance([1,0],50,1),rfImpedance([1/3,0],50,1),
  rfSI(1.2e-9,'H'),rfSI(4.7e-13,'F'),rfSI(0,'H')])`,page))
assert.equal(smith[0].z0,75)
assert.ok(Math.abs(smith[0].gamma.s11[0][0])<1e-9&&Math.abs(smith[0].gamma.s11[0][1]-.5)<1e-9&&Math.abs(smith[0].gamma.s11[1][1]+.5)<1e-9)
// A matched port is 50 Ω with nothing in series.
assert.deepEqual([smith[1].r,smith[1].x,smith[1].vswr,smith[1].part],[50,0,1,''])
// Γ = j0.5 is 30 + j40 Ω: 40 Ω at 1 GHz is a 6.37 nH coil. Γ = −j0.5 is the 3.98 pF capacitor.
assert.deepEqual([Math.round(smith[2].r),Math.round(smith[2].x),smith[2].part],[30,40,'6.37 nH'])
assert.deepEqual([Math.round(smith[3].r),Math.round(smith[3].x),smith[3].part],[30,-40,'3.98 pF'])
assert.equal(smith[4].part,'')
assert.deepEqual([Math.round(smith[5].r),+smith[5].vswr.toFixed(3)],[100,2])
assert.deepEqual(smith.slice(6),['1.2 nH','470 fF',''])
// Two files on one chart: the second is read at the first one's frequencies, inside the range they share.
const pair=JSON.parse(vm.runInContext(`(()=>{
  const a=rfTouchstone('# GHz S DB R 50\\n1 -10 0\\n2 -12 0\\n3 -14 0\\n4 -16 0\\n','a.s1p'),b=rfTouchstone('# GHz S DB R 50\\n1.5 -10 0\\n3.5 -20 0\\n','b.s1p')
  const cut=rfWindow(a,Math.max(a.ghz[0],b.ghz[0]),Math.min(a.ghz.at(-1),b.ghz.at(-1))),twin=rfResample(cut.ghz,b)
  return JSON.stringify({ghz:cut.ghz,mine:cut.curves.s11_db,theirs:twin.curves.s11_db,points:twin.gamma.s11.length,
    gap:rfDifference(cut.ghz,cut.curves,twin.curves,['s11_db','s21_db']),band:rfDifference(cut.ghz,cut.curves,twin.curves,['s11_db'],[1.9,2.1])})})()`,page))
assert.deepEqual([pair.ghz,pair.mine,pair.theirs,pair.points],[[2,3],[-12,-14],[-12.5,-17.5],2])
assert.deepEqual(pair.gap,[{key:'s11_db',largest:3.5,ghz:3,mean:2}])
assert.deepEqual(pair.band,[{key:'s11_db',largest:.5,ghz:2,mean:.5}])
const real=JSON.parse(vm.runInContext(`JSON.stringify(rfTouchstone('# Hz S RI R 50\\n1e9 0.1 0\\n2e9 0 0.01\\n','open.s1p').curves.s11_db.map(v=>Math.round(v)))`,page))
assert.deepEqual(real,[-20,-40])
assert.throws(()=>vm.runInContext(`rfTouchstone('# Hz Y RI R 50\\n1e9 0.1 0\\n','x.s1p')`,page),/does not hold S-parameters/)
// Exercise the readouts independently of canvas rendering and animation timing.
Element.prototype.getContext=()=>({fillRect(){}})
const optics=vm.runInContext(`
  window.matchMedia=()=>({matches:true})
  cancelAnimationFrame=()=>{}
  lightRoutes=fieldPainter=()=>()=>{}
  const fields={nm,solver:'Meep',split:{resolution:30,upper_share:[.5,.51,.52,.53]},
    section:{resolution:30},modes:nm.map((_,i)=>({neff:2.4-i*.01,ng:4.05}))}
  opticalSimulation({routing:{},fields,optics:{}},{spectrum:{nm,outputs_db}})
`,page)
const opticalRead=label=>optics.all().find(n=>n.textContent===label)
assert.ok(opticalRead('Four carriers'))
assert.equal(opticalRead('All four')['aria-pressed'],'true')
opticalRead('1552.5 nm').onclick()
assert.ok(opticalRead('CH1 · 1552.5 nm'))
assert.ok(opticalRead('-25.00 dB'))
opticalRead('Y splitter').onclick()
assert.ok(opticalRead('52.00%'))
assert.equal(opticalRead('All four').hidden,true)
opticalRead('Mode profile').onclick()
assert.ok(opticalRead('2.3800'))
opticalRead('Full circuit').onclick()
assert.equal(opticalRead('All four').hidden,false)

const paused=vm.runInContext(`
  const pausedJob={selection:{agents:'codex',iters:3},records:[
    {status:'baseline',passed:true},{status:'unavailable',pause:'Usage limit'}]}
  runProgress(pausedJob)
`,page)
assert.equal(paused.done,0)
assert.equal(paused.label,'AI paused')
assert.equal(vm.runInContext("runProgress({...pausedJob,records:[...pausedJob.records,{status:'baseline'},{status:'keep'}]}).kept",page),1)
assert.equal(vm.runInContext("runProgress({selection:{agents:'local-demo'}})",page),null)
assert.match(vm.runInContext("allowance({iters:3,research:{review:true}})",page),/up to 3 reviews/)
assert.equal(vm.runInContext("runProgress({...pausedJob,running:true}).pause",page),'')
assert.match(vm.runInContext("outcome({...pausedJob,running:true}).children[0].textContent",page),/0 proposals completed · 0 kept/)
assert.equal(vm.runInContext("spendingProblem({research:{call_usd:0.40}})",page),'Enter a positive spending cap with the cost per call, or clear both.')
assert.equal(vm.runInContext("callLimit({agents:'codex',iters:5,research:{budget_usd:0.30,call_usd:0.10}})",page),3)
assert.equal(vm.runInContext("approveCalls({agents:'codex',iters:5,research:{budget_usd:1,call_usd:0.40}},{left_usd:0.60})",page),'Allow one hosted call')
assert.match(vm.runInContext("allowance({agents:'codex',iters:5,research:{budget_usd:1,call_usd:0.40}},{left_usd:0.60})",page),/^1 proposal ·/)
assert.equal(vm.runInContext("proposalLimit({agents:'codex,claude',iters:5,research:{review:true,budget_usd:1,call_usd:0.40}})",page),1)
assert.equal(vm.runInContext("money(0.000001)",page),'$0.000001')

// Option follow-ups stay within the local bench and never append suggested experiments.
const followup=vm.runInContext(`
  const idea={name:'Candidate',values:{}}
  const savedConcept={bench:'vco',options:[idea,idea],prompt:'Target 5.8 GHz',next:'Run an unsupported corner sweep'}
  optionRequest(savedConcept,1)
`,page)
assert.match(followup,/option B/)
assert.match(followup,/5.8 GHz/)
assert.match(followup,/numeric values/)
assert.doesNotMatch(followup,/corner sweep/)
const activity=vm.runInContext("activityBox()",page)
assert.equal(activity.role,'status')
activity.update('Checking','Preparing review')
assert.match(activity.className,/working/)
activity.update('Ready','Review before sending',false)
assert.doesNotMatch(activity.className,/working/)
assert.equal(activity.children[1].textContent,'Review before sending')

// Opening a draft or selecting a model does not launch a provider tool.
const checkedAccounts=await vm.runInContext(`(async()=>{
  const original=api,selector={value:'claude'},asked=[]
  const previous=$('agents').value
  $('agents').value='codex'
  try{
    api=async(op,{names})=>{asked.push([op,...names]);return [{name:names[0],state:'signed in'}]}
    const check=accountButton(selector)
    selector.value='codex'
    check.sync()
    const before=[asked.length,check.textContent]
    await check.onclick()
    return JSON.stringify([before,asked,check.textContent,check.disabled])
  }finally{api=original;readiness.delete('codex');$('agents').value=previous}
})()`,page)
assert.deepEqual(JSON.parse(checkedAccounts),[[0,'Check sign-in'],[['providers','codex']],'signed in',false])

const wiringIdeas=vm.runInContext("suggestedLinks(['vco','pll','lna','pa','spdt'].map(bench=>({bench})))",page)
assert.deepEqual(JSON.parse(JSON.stringify(wiringIdeas)),[
  {from:3,to:4,signal:'TX'},{from:4,to:2,signal:'RX'},{from:1,to:0,signal:'Tune'}
])
assert.equal(vm.runInContext("suggestedLinks([{bench:'vco'},{bench:'vco'},{bench:'pll'}]).length",page),0)
assert.match(vm.runInContext("designOutcome({bench:''},{values:{}})[0]",page),/Concept only/)
assert.match(vm.runInContext("designOutcome({bench:'pll'},{result:{model:'Loop',readings:{settling:2}}})[0]",page),/calculated/)
assert.match(vm.runInContext("designOutcome({bench:'mul16'},{values:{bits:8},test:{passed:false,failed:['Latency']}})[1]",page),/Latency/)

const parts=vm.runInContext('vcoParts({target:6,tail:1,cap:320},{estimate:0.625,nearest:0,rows:[[0.6,6.1,1.25]]})',page)
assert.match(parts.find(p=>p.name==='Tail current source').value,/1 mA/)
assert.match(parts.find(p=>p.name==='Tuning varactor').check,/0[.]6250 V.*interpolation/)
assert.match(parts.find(p=>p.name==='Differential outputs').check,/1[.]250 Vpp/)
assert.match(vm.runInContext('pathRole("GPU scheduler")',page),/dependencies/)

// The LNA sheet: every input the Assistant can change shows on the drawing and in a part.
const lnaInputs=[['gate','',3],['source','',0.2],['drain','',2],['input_w','',100],['cascode_w','',110],['bias_l','',20],['out_c','',12]]
const lna=JSON.parse(vm.runInContext(`(()=>{
  state={assistant_params:{lna:${JSON.stringify(lnaInputs)}},tasks:{}}
  const old=fullValues('lna',{gate:3.27,source:0.3,drain:2.2})
  const values={...old,input_w:240,bias_l:24}
  return JSON.stringify({old,empty:fullValues('lna',{}),parts:lnaParts(values).map(p=>[p.name,p.value]),
    labels:lnaDrawing(values).svg.all().filter(e=>e.tagName==='text').map(e=>e.textContent),
    sheet:DesignSheets.reportSheet({bench:'lna',id:'saved',stage:'Complete',options:[{name:'A',values:{gate:3.27,source:0.3,drain:2.2},blocks:['Input']}]})
      .all().filter(e=>e.tagName==='text').map(e=>e.textContent)})
})()`,page))
assert.deepEqual(lna.old,{gate:3.27,source:0.3,drain:2.2,input_w:100,cascode_w:110,bias_l:20,out_c:12})
assert.deepEqual(lna.empty,{})
assert.equal(lna.parts.length,9)
assert.deepEqual(Object.fromEntries(lna.parts)['Input transistor'],'XM1 · 240 / 0.13 µm · 48 fingers')
assert.match(Object.fromEntries(lna.parts)['Bias network'],/XRB · 24 µm · about 12.5 kΩ/)
assert.match(Object.fromEntries(lna.parts)['Output capacitor'],/12 µm MIM · about 216 fF/)
for(const text of ['3.27 nH','0.3 nH','2.2 nH','240 / 0.13 µm','110 / 0.13 µm','24 µm','12 µm','RFin','RFout'])assert.ok(lna.labels.includes(text),text)
assert.ok(lna.sheet.includes('20 µm')&&lna.sheet.includes('Circuit or proposed stages'))

// The PA and the switch: their own drawings and parts, with every Assistant input on the sheet.
const rf=JSON.parse(vm.runInContext(`(()=>{
  const texts=d=>d.svg.all().filter(e=>e.tagName==='text').map(e=>e.textContent)
  const pa={gate:3,drain:1.2,width:120,bias_l:22,in_c:20,out_c:12},sw={series:90,shunt:25,gate_r:12}
  state={assistant_params:{},tasks:{lna:{domain:'rf'},miller:{domain:'analog'},mul16:{domain:'digital'}},drawing:true}
  return JSON.stringify({pa:paParts(pa).map(p=>[p.name,p.value]),paText:texts(paDrawing(pa)),
    sw:spdtParts(sw).map(p=>[p.name,p.value]),swText:texts(spdtDrawing(sw)),
    kinds:Object.keys(rfDrawings).filter(k=>rfParts[k]&&drawn({bench:k})),
    draws:['lna','miller','mul16','none'].map(drawsAsCircuit),button:drawButton(()=>({}),'t').textContent})
})()`,page))
assert.deepEqual(rf.kinds,['lna','pa','spdt'])
assert.equal(Object.fromEntries(rf.pa)['Power transistor'],'XM1 · 120 / 0.13 µm · 24 fingers')
assert.equal(Object.fromEntries(rf.pa)['Input DC block'],'XCin · 2 × 20 µm MIM · about 1.2 pF')
assert.equal(Object.fromEntries(rf.pa)['Bias network'],'XRB · 22 µm · about 11.4 kΩ')
for(const text of ['3 nH','1.2 nH','120 / 0.13 µm','22 µm','2 × 20 µm','12 µm'])assert.ok(rf.paText.includes(text),text)
assert.ok(!rf.paText.includes('XLs')&&!rf.paText.includes('XM2'))
assert.equal(Object.fromEntries(rf.sw)['Gate resistors'],'XR1 to XR4 · 12 µm · about 33.6 kΩ')
assert.equal(rf.swText.filter(t=>t==='90 / 0.13 µm').length,2)
assert.equal(rf.swText.filter(t=>t==='25 / 0.13 µm').length,2)
for(const text of ['ANT','TX','RX','VTX','VRX','XR4','Gate resistors   12 µm'])assert.ok(rf.swText.includes(text),text)
assert.deepEqual(rf.draws,[true,true,false,false])
assert.equal(rf.button,'Draw schematic')

const ten=JSON.parse(vm.runInContext(`(()=>{
  const previous=state
  state={...state,rf:{pa10:{family:'pa',ghz:10},lna10:{family:'lna',ghz:10}}}
  const values={gate:3.72,drain:1.76,width:42.8,bias_l:8.5,in_c:15,out_c:9,cascode_w:65.4,interstage:3.03}
  const result=[rfTitle('lna10'),rfSheet('pa10').scope,rfNames(),drawn({bench:'pa10'}),
    rfDrawing('pa10',values).svg.all().filter(e=>e.tagName==='text').map(e=>e.textContent)]
  state=previous
  return JSON.stringify(result)
})()`,page))
assert.equal(ten[0],'LNA · 10 GHz')
assert.match(ten[1],/10 GHz/)
assert.doesNotMatch(ten[1],/5.8 GHz/)
assert.deepEqual(ten[2],['pa10','lna10'])
assert.equal(ten[3],true)
for(const label of ['XM2','XLx 3.03 nH','XL2','XC2'])assert.ok(ten[4].includes(label),label)
assert.doesNotMatch(ten[4].join(' '),/undefined|NaN/)

// The bipolar amplifier at 24 GHz: its own drawing and parts. Choosing a part shows its inputs, and emitters are whole numbers.
const bipolar=JSON.parse(vm.runInContext(`(()=>{
  const previous=state
  const values={base:.473,emitter:.018,load:.68,q1:9,q2:10,bias_l:8.3,load_r:7.5,out_c:5.3}
  state={...state,rf:{lna24:{family:'lna',ghz:24,volts:2,bipolar:true}},whole:{lna24:['q1','q2']},
    assistant_params:{lna24:Object.entries(values).map(([k,v])=>[k,k,v,0,10])}}
  const texts=rfDrawing('lna24',values).svg.all().filter(e=>e.tagName==='text').map(e=>e.textContent)
  const part=rfSheet('lna24').parts(values).find(p=>p.name==='Input transistor')
  const steps=partAdjust(part,values,state.assistant_params.lna24,()=>{},state.whole.lna24).all().filter(e=>e.tagName==='input').map(e=>[e.step,e.value])
  const result=[rfTitle('lna24'),rfSheet('lna24').scope,texts,steps,rfVolts('lna24'),rfVolts('lna')]
  state=previous
  return JSON.stringify(result)
})()`,page))
assert.equal(bipolar[0],'LNA · 24 GHz')
assert.doesNotMatch(bipolar[1],/5\.8|1\.2 V|NMOS/)
for(const label of ['XQ1','9 emitters','XQ2','10 emitters','XLb','0.473 nH','XRp','VDD   2.0 V'])assert.ok(bipolar[2].includes(label),label)
assert.doesNotMatch(bipolar[2].join(' '),/undefined|NaN/)
assert.deepEqual(bipolar[3],[['1',9]])
assert.deepEqual(bipolar.slice(4),['2.0 V','1.2 V'])

// A request can ask for more than the test. Only the tighter line is drawn.
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify([tightest([{metric:'s21_db',min:18},{metric:'nf_db',max:3},{metric:'s21_db',min:20}]),cornerName('hbt_wcs_85')])`,page)),
  [{s21_db:{metric:'s21_db',min:20},nf_db:{metric:'nf_db',max:3}},'slow parts at 1.9 V · 85\u00a0°C'])

// A layout that fails says what to do: a longer clock only cures signals that arrive late.
const advice=JSON.parse(vm.runInContext(`JSON.stringify([
  layoutAdvice(['setup_ns=-1.2 violates min 0'],{setup_ns:-1.2},10),
  layoutAdvice(['slew_errors=6 violates max 0'],{setup_ns:3},20),
  layoutAdvice([],{},20)])`,page))
assert.equal(advice[0].next,13.5)
assert.match(advice[0].lines[0],/13.5 ns/)
assert.equal(advice[1].next,null)
assert.match(advice[1].lines[0],/longer clock does not cure this/)
assert.deepEqual(advice[2],{lines:[],next:null})

// Every number of a trial stands beside its limit, and the stricter of two limits counts.
const measured=JSON.parse(vm.runInContext(`(()=>{
  const limits=limitsOf({constraints:[{metric:'tmin_ns',max:8}]},[{metric:'tmin_ns',bound:'max',value:4}])
  const table=measureTable({area_um2:900,tmin_ns:5},limits)
  return JSON.stringify([limits,table.all().filter(e=>e.tagName==='tr').slice(1).map(e=>e.className),
    table.all().filter(e=>e.tagName==='td').map(e=>e.textContent)])
})()`,page))
assert.deepEqual(measured[0],{tmin_ns:{max:4}})
assert.deepEqual(measured[1],['missed',''])
assert.equal(measured[2][3],'✗')

// The help writes its lines once, however often it opens, and reads its own numbers back.
const helped=JSON.parse(vm.runInContext(`(()=>{
  const lines={targets:'Targets: ',use:'Used in: ',most:'What matters most: '},known=Object.values(lines)
  const items=[{topic:'gain',word:'gain',bound:'at least',unit:'dB'},{topic:'pm',word:'phase margin',bound:'at least',unit:'°'}]
  const once=writeRequest('Design an op-amp.',lines,known,['gain at least 70 dB'],' a  sensor ','gain')
  const twice=writeRequest(once,lines,known,['gain at least 72.5 dB','phase margin at least 65 °'],'','')
  return JSON.stringify([once,twice,readRequest(once,lines,items),readRequest(twice,lines,items).values,
    ['12,5','-10','abc','1e3','','.5'].map(requestNumber)])
})()`,page))
assert.equal(helped[0],'Design an op-amp.\nTargets: gain at least 70 dB.\nUsed in: a sensor\nWhat matters most: gain')
assert.equal(helped[1],'Design an op-amp.\nTargets: gain at least 72.5 dB, phase margin at least 65 °.')
assert.deepEqual(helped[2],{values:{gain:'70'},use:'a sensor',most:'gain'})
assert.deepEqual(helped[3],{gain:'72.5',pm:'65'})
assert.deepEqual(helped[4],['12.5','-10','','','',''])

// Limits no tested point has met: say what was never changed, or that the inputs cannot fix it.
const stalled=JSON.parse(vm.runInContext(`(()=>{
  const limits=[{metric:'pdc_mw',bound:'max',limit:2,best:2.29,low:2.29,high:2.32,moved:false},
    {metric:'s21_db',bound:'min',limit:15,best:11.63,low:8.87,high:11.63,moved:true}]
  const words=box=>box.all().map(e=>e.textContent).filter(Boolean)
  const open=words(progressNote({points:6,limits,untried:['XRB length (µm)']},'lna'))
  const stuck=words(progressNote({points:10,limits,untried:[]},'lna'))
  const moving=words(progressNote({points:10,limits:[limits[1]],untried:[]},'lna'))
  return JSON.stringify({open,stuck,moving,none:progressNote(null,'lna')})
})()`,page))
assert.equal(stalled.none,null)
assert.equal(stalled.open[0],'No tested point meets every limit yet')
assert.ok(stalled.open.some(t=>/^Not changed yet: XRB length \(µm\)\./.test(t)))
assert.ok(stalled.open.includes('best 2.29 · range 2.29 to 2.32 · barely moves'))
assert.ok(stalled.open.some(t=>t.endsWith('limit ≥ 15')))
assert.equal(stalled.stuck[0],'These inputs cannot fix this design')
assert.ok(stalled.stuck.some(t=>/More requests of this kind will not help/.test(t)))
assert.ok(stalled.stuck.some(t=>/choose Use .* in the design brief/.test(t)))
assert.equal(stalled.moving[0],'No tested point meets every limit yet')
assert.ok(stalled.moving.some(t=>/Try a larger change or another circuit/.test(t)))

// Measurements against their limits: the evaluator's verdict, the limit text, and a mark for the other option.
const meters=JSON.parse(vm.runInContext(`(()=>{
  state={...state,tasks:{lna:{domain:'rf',constraints:[{metric:'s21_db',min:15},{metric:'pdc_mw',max:2}],metrics:{}}}}
  const report={id:'r1',bench:'lna',options:[
    {test:{readings:{s21_db:14.61712345,pdc_mw:1.99561234,nf_db:2.4712345},failed:['s21_db=14.617123 violates min 15']}},
    {test:{readings:{s21_db:12.1,pdc_mw:2.3,nf_db:2.6},failed:[]}}]}
  const list=measureList(report,0)
  const rows=list.all().filter(e=>(e.className||'').startsWith('measure ')||e.className==='measure')
  const text=e=>e.all().map(x=>x.textContent).filter(Boolean)
  const track=stepTrack(),states=()=>track.children.map(c=>c.dataset.state).join(',')
  track.show('Testing option 1 of 2',false)
  const model=track.children.map(c=>c.textContent).join('|')+' '+states()
  track.show('Comparing the measurements',false)
  const late=states()
  const local=stepTrack()
  local.show('Testing option 2 of 2',true)
  return JSON.stringify({rows:rows.map(r=>[r.className,text(r)]),key:text(list.children[0]),
    marks:rows.map(r=>r.all().filter(e=>e.tagName==='i').map(e=>e.className).join(' ')),
    model,late,local:local.children.map(c=>c.textContent+':'+c.dataset.state).join(','),
    flows:Object.fromEntries(Object.entries(signalPaths).map(([k,v])=>[k,v.map(p=>p[0])]))})
})()`,page))
assert.deepEqual(meters.rows[0].flat().filter(t=>t!=='Forward gain'),['measure fails','s21_db','14.62','limit ≥ 15 · Failed'])
assert.deepEqual(meters.rows[1].flat().slice(-3),['pdc_mw','1.996','limit ≤ 2 · Passed'])
assert.equal(meters.rows[1][0],'measure passes')
assert.deepEqual(meters.rows[2].flat().slice(-2),['nf_db','2.471'])
assert.equal(meters.rows[2][0],'measure')
assert.deepEqual(meters.key,['Option A','Option B','Limit'])
assert.equal(meters.marks[0],'allowed limit ghost dot')
assert.equal(meters.marks[2],'')
assert.equal(meters.model,'Design two options|Test A|Test B|Compare done,now,next,next')
assert.equal(meters.late,'done,done,done,now')
assert.equal(meters.local,'Test A:done,Test B:now')
assert.deepEqual(meters.flows,{lna:['Signal path'],hbt:['Signal path'],pa:['Signal path'],spdt:['Transmit','Receive']})

const sram=vm.runInContext('DesignSheets.sram()',page).all()
assert.equal(sram.filter(e=>e.tagName==='use').length,36)
for(const name of ['Planar','FinFET','GAA','CFET','BLB2','WL2']){
  assert.ok(sram.some(e=>e.textContent===name))
}
assert.ok(!vm.runInContext('DesignSheets.sram(false,false)',page).all().some(e=>e.textContent==='WL2'))
const cut=vm.runInContext('DesignSheets.intervals',page)
const fork=[0,0,6,0,6,6,4,6,4,2,2,2,2,6,0,6]
assert.deepEqual([...cut(fork,1)],[0,6])
assert.deepEqual([...cut(fork,2)],[0,2,4,6])
assert.deepEqual([...cut(fork,6)],[])
assert.deepEqual([...cut([0,0,4,4,8,0],2)],[2,6])
const geometry=vm.runInContext(`DesignSheets.geometrySheet('ota',[
  {id:'one',data:{bounds:[5,-2,15,2],layers:{M1:[[5,-2,15,-2,15,2,5,2]]}}},
  {id:'two',data:{bounds:[0,0,20,6],layers:{M2:[[0,0,20,0,20,6,0,6]]}}}
],0.5,0.5)`,page).all()
assert.equal(geometry.filter(e=>e.textContent==='20 µm across').length,4)
assert.ok(geometry.some(e=>e.textContent==='Cut at y = 0 µm'))
assert.ok(geometry.some(e=>e.textContent==='Cut at y = 3 µm'))
assert.ok(geometry.some(e=>e.width===146&&e.fill==='#267bc6'))
const generic=vm.runInContext(`DesignSheets.reportSheet({bench:'',id:'concept',stage:'Complete',
  options:[{name:'GPU',values:{},blocks:['Dispatch','<Memory>']}]})`,page).all()
assert.ok(generic.some(e=>e.textContent==='<Memory>'&&e.tagName==='text'))
assert.ok(generic.some(e=>e.textContent==='No measurements available'))
const diagram=vm.runInContext(`DesignSheets.reportSheet({bench:'vco',id:'example',stage:'Complete',
  options:[{name:'LC',values:{cap:500,tail:1,target:5.8},result:{
  labels:['Control (V)','Frequency (GHz)'],values:{target:5.8},nearest:0,
  waves:[],estimate:0.6,rows:[[0,5.7],[1.2,5.9]],model:'ngspice'}}]})`,page).all()
assert.ok(diagram.some(e=>e.textContent==='500 fF'))
assert.ok(diagram.some(e=>String(e.textContent).includes('Interpolated control ≈ 0.6000 V')))

// A stale route response must never replace newer text, including just before review.
Object.assign(page,{setTimeout,clearTimeout})
const routeCheck=vm.runInContext(`(async()=>{
  state={assistant_params:{vco:[],pll:[]},domains:{vco:'RF',pll:'Mixed-signal'}}
  const pending=[]
  api=(op,args)=>new Promise(resolve=>pending.push({op,args,resolve}))
  const prompt=el('textarea'),draft={},seen=[]
  prompt.value=""
  const preview=designRouting(prompt,draft,r=>{if(r)seen.push(r.bench)},true)
  preview.node.isConnected=true
  prompt.value='VCO'
  const first=preview.resolve()
  prompt.value='PLL'
  preview.refresh()
  const second=preview.resolve()
  const answer=bench=>({group:state.domains[bench],bench,candidates:[bench],state:'ready',reason:'ok',questions:[]})
  pending[1].resolve(answer('pll'))
  const latest=await second
  pending[0].resolve(answer('vco'))
  const stale=await first
  const picker=preview.node.all().find(n=>n.ariaLabel==='Experiment')
  picker.value='concept'
  picker.onchange()
  const manual=preview.resolve()
  pending[2].resolve({...answer('pll'),state:'concept',bench:''})
  await manual
  return [seen.join(','),latest.bench,stale.bench,pending[2].args.choice,pending[2].args.block,prompt.value]
})()`,page)
assert.deepEqual([...(await routeCheck)],['pll,','pll','pll','concept','','PLL'])

// The guide is static text. Every tab renders, the glossary filters and verdict words stay plain.
const guideTabs=vm.runInContext(`(()=>{
  openGuide('nonsense')
  const [tabs,body]=$('body').children
  const seen=[...tabs.children].map(b=>{
    b.onclick()
    const selected=tabs.children.filter(t=>t['aria-selected']==='true').map(t=>t.textContent).join()
    return [b.dataset.key,selected,body.children.length]
  })
  return {open:$('modal').open,heading:$('heading').textContent,seen}
})()`,page)
assert.equal(guideTabs.open,true)
assert.equal(guideTabs.heading,'How Silicø works')
assert.deepEqual(JSON.parse(JSON.stringify(guideTabs.seen)),
  [['start','Start here',2],['steps','The five steps',5],['words','Glossary',2],['privacy','What is shared',3]])
assert.ok(document.getElementById('body').all().some(e=>e.textContent?.includes('hooks')))
const terms=()=>document.getElementById('body').all().filter(e=>e.tagName==='dt').map(e=>e.textContent)
vm.runInContext("openGuide('steps')",page)
assert.equal(document.getElementById('body').all().filter(e=>e.tagName==='li').length,5)
vm.runInContext("openGuide('words')",page)
const everyTerm=terms()
assert.ok(everyTerm.length>20&&everyTerm.includes('LVS')&&everyTerm.includes('PDK'))
assert.deepEqual(everyTerm,[...everyTerm].sort((a,b)=>a.localeCompare(b)))
const glossarySearch=document.getElementById('body').all().find(e=>e.type==='search')
glossarySearch.value=' layout VERSUS '
glossarySearch.oninput()
assert.deepEqual(terms(),['LVS'])
glossarySearch.value='zzzz'
glossarySearch.oninput()
assert.deepEqual(terms(),[])
assert.ok(document.getElementById('body').all().some(e=>/No match/.test(e.textContent)))
vm.runInContext("defineTerm('netlist')",page)
assert.ok(terms().includes('Netlist')&&terms().length<everyTerm.length)
assert.equal(document.getElementById('body').all().find(e=>e.type==='search').value,'netlist')

const words=JSON.parse(vm.runInContext("JSON.stringify(['baseline','keep','discard','veto','violation','timeout','noop','unavailable','custom'].map(s=>[statusWord(s),statusHelp(s)]))",page))
assert.deepEqual(words.map(w=>w[0]),['Starting design','Kept','Discarded','Not approved','Rejected','Timed out','No change','Provider unavailable','custom'])
assert.ok(words.slice(0,-1).every(w=>w[1].length>10))
assert.equal(words.at(-1)[1],'')
assert.ok(vm.runInContext("['Overview','Design','Limits','Runs','Layout','RF results'].every(t=>tabHints[t])",page))

// The numbered path belongs to example designs. Projects, studies and reference tools keep their own guidance.
const stepStrip=vm.runInContext(`(async()=>{
  const strip=$('steps'),mode=$('workspaceMode')
  const labels=()=>strip.children[0].children.map(li=>li.all().find(e=>e.tagName==='span').textContent+(/current/.test(li.className)?'*':'')+(/done/.test(li.className)?'+':''))
  const settle=()=>new Promise(resolve=>setTimeout(resolve))
  const passing={records:[{status:'baseline',passed:true}],checkpoint:'Verified',running:false}
  state={tasks:{ota:{},lna:{}}}
  task='ota'
  tab='Limits'
  researchOnly=false
  mode.hidden=true
  strip.isConnected=true
  api=async()=>({jobs:[passing]})
  taskSteps()
  await settle()
  const out={example:labels(),shown:strip.hidden===false}
  out.links=strip.all().filter(e=>e.className==='link').map(e=>e.textContent)
  api=async()=>({jobs:[{...passing,running:true}]})
  task='lna'
  tab='RF results'
  taskSteps()
  await settle()
  out.rf=labels()
  out.lastLinks=strip.all().filter(e=>e.className==='link').map(e=>e.textContent)
  api=async()=>({jobs:[]})
  tab='Runs'
  taskSteps()
  await settle()
  out.fresh=labels()
  out.suggestsLayout=[]
  task='ota'
  for(const extra of [{recorded:true},{running:true},{interrupted:true},{checkpoint:'Invalid'},{records:[{status:'baseline',passed:false}]},{}]){
    taskSteps({...passing,...extra})
    await settle()
    out.suggestsLayout.push(strip.all().some(e=>e.textContent==='Next · Layout →'))
  }
  state.tasks.adder8={}
  task='adder8'
  taskSteps()
  await settle()
  out.custom=labels()
  out.customLinks=strip.all().filter(e=>e.className==='link').map(e=>e.textContent)
  const hiddenWhen=change=>{change();taskSteps();const hidden=strip.hidden;state={tasks:{ota:{},lna:{}}};task='ota';tab='Limits';mode.hidden=true;researchOnly=false;return hidden}
  out.hidden=[
    hiddenWhen(()=>{mode.hidden=false}),
    hiddenWhen(()=>{state.study=true}),
    hiddenWhen(()=>{tab='GDS explorer'}),
    hiddenWhen(()=>{tab='New project'}),
    hiddenWhen(()=>{task='missing'}),
    hiddenWhen(()=>{tab='Research';researchOnly=true}),
    hiddenWhen(()=>{})
  ]
  return out
})()`,page)
const strip=JSON.parse(JSON.stringify(await stepStrip))
assert.equal(strip.shown,true)
const rfScope=vm.runInContext(`(()=>{
  const saved=state.rf,scope=bench=>testScope({blocks:[{bench}],checks:[],unverified:[],isolated:[]}).all().map(e=>e.textContent).join(' ')
  try{
    state.rf={pa10:{family:'pa',ghz:10},lna10:{family:'lna',ghz:10}}
    const installed=scope('pa10')
    Object.assign(state.rf,{pa:{},lna:{},spdt:{}})
    return [installed,scope('pa10'),scope('pa')]
  }finally{state.rf=saved}
})()`,page)
assert.match(rfScope[0],/checked separately/)
assert.match(rfScope[1],/checked separately/)
assert.match(rfScope[2],/connected switch test needs/)
assert.deepEqual(strip.suggestsLayout,[false,false,false,false,false,true])
assert.ok(vm.runInContext("hdlStanding({mhz:50,verdict:'timing',layout:'open'}).startsWith('Timing is incomplete')",page))
assert.ok(vm.runInContext("hdlStanding({mhz:50,verdict:'pass',layout:'clean',historical:true}).includes('Test again')",page))
assert.equal(vm.runInContext("hdlVerdict({historical:true,verdict:'pass'})[1]",page),'caution')
assert.equal(vm.runInContext("hdlVerdict({verdict:'fails',job:{mhz:50},result:{simulation:{reason:'invalid_result'}}})[1]",page),'caution')
assert.match(vm.runInContext("hdlVerdict({verdict:'fails',job:{mhz:50},result:{simulation:{reason:'invalid_result',lines:['SILICO_RESULT PASS 4/5']}}})[0]",page),/unequal check counts/)
assert.doesNotMatch(vm.runInContext("hdlVerdict({verdict:'fails',job:{mhz:50},result:{simulation:{reason:'invalid_result',lines:['SILICO_RESULT PASS 04/4']}}})[0]",page),/unequal check counts/)
assert.doesNotThrow(()=>vm.runInContext("hdlNumbers({verdict:'incomplete',result:{synthesis:{cells:8}}})",page))
assert.match(vm.runInContext('hdlHelp.unchecked',page),/SILICO_RESULT PASS 40\/40/)
assert.equal(vm.runInContext("hdlTestEvidence({historical:true,testbench_checks:671})",page),null)
assert.equal(vm.runInContext("hdlTestEvidence({testbench_checks:0})",page),null)
assert.equal(vm.runInContext("hdlMissed({output_test:{trials:[{signal:'y[1]',outcome:'missed'},{signal:'y[0]',outcome:'rejected'}]}}).join(',')",page),'y[1]')
assert.equal(vm.runInContext("hdlMissed({output_test:{trials:'broken'}}).length",page),0)
assert.equal(vm.runInContext("hdlUnmasked({trials:[{signal:'ok',reset:'rst_n'},{signal:'p[5]'},{signal:'p[6]'}]}).join(',')",page),'p[5],p[6]')
assert.equal(vm.runInContext("hdlUnmasked(null).length",page),0)
assert.equal(vm.runInContext("hdlMissed({output_test:{trials:[{signal:'p[16]',outcome:'rejected',delayed:'missed'}]}}).join(',')",page),'p[16]')
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{reason:'output_test',output_test:{timeout:{finished:12,total:64}}}}})[0]",page),/ran out of time/)
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{reason:'output_test',output_test:{trials:[{signal:'q',outcome:'missed'}]}}}})[0]",page),/missed an inverted/)
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{reason:'mixed_start',startup:{0:'pass',1:'pass'}}}})[0]",page),/mixed startup/)
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{reason:'mixed_timeout'}}})[0]",page),/startup test timed out/)
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{reason:'output_test',output_test:{timeout:{phase:'reference'}}}}})[0]",page),/reference simulation timed out/)
assert.match(vm.runInContext("hdlHelp.output_wait",page),/SILICO_RESULT FAIL/)
assert.equal(vm.runInContext("hdlGateLabel('bench_width')",page),'Check testbench')
assert.equal(vm.runInContext("hdlGateLabel('output_test')",page),'Check testbench')
assert.equal(vm.runInContext("hdlGateLabel('mixed_timeout')",page),'Startup timed out')
assert.equal(vm.runInContext("hdlGateLabel(null)",page),'gates fail')
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{reason:'bench_width'}}})[0]",page),/helper drops bits/)
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{verdict:'endless'}}})[0]",page),/mapped gates timed out/)
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{startup:{0:'pass',1:'pass'}}}})[0]",page),/incomplete or the check counts differ/)
assert.match(vm.runInContext("hdlVerdict({verdict:'gates',job:{mhz:50},result:{gates:{startup:{0:'pass',1:'fail'}}}})[0]",page),/Changing the starting values/)
assert.equal(vm.runInContext("fabStill({outputs_still:['out_valid']})",page),'out_valid')
assert.equal(vm.runInContext("fabStill({outputs_still:[]})",page),'')
assert.match(vm.runInContext("hdlVerdict({verdict:'fails',job:{mhz:50},result:{simulation:{verdict:'fail',timed_out:true,reason:'testbench'}}})[0]",page),/failure before timing out/)
assert.equal(vm.runInContext('hdlMHz(4)',page),'250 MHz')
for(const period of [2.275,2355.5486,3748.6127,1495.5352,1e6,.0001,7.792,1000,20]){
  const speed=parseFloat(vm.runInContext('hdlMHz('+period+')',page))
  assert.ok(1000/speed>=period&&speed*period>999.99)
}
for(const mhz of [.707387,309.472,439.56,1000.25,1234.56789]){
  const clock=mhz+' MHz'
  assert.ok(vm.runInContext('hdlStanding({mhz:'+mhz+',clock:"clk",verdict:"pass",layout:"clean"})',page).includes(clock))
  const run={job:{mhz,clock:'clk'},verdict:'pass',open:[],result:{layout:{}}}
  assert.ok(vm.runInContext('hdlVerdict('+JSON.stringify(run)+')[0]',page).includes(clock))
  delete run.result.layout
  run.result.timing={slow:{setup:0.1,period:1000/mhz-.01}}
  assert.ok(vm.runInContext('hdlVerdict('+JSON.stringify(run)+')[0]',page).includes(clock))
}
assert.equal(vm.runInContext("fabSlack({setup_slack_ns:1.23,hold_slack_ns:null})",page),'1.23 / —')
assert.equal(vm.runInContext("fabSlack({hold_slack_ns:-.01})",page),'— / -0.01')
assert.equal(vm.runInContext("fabSlack({})",page),null)
assert.match(vm.runInContext("hdlVerdict({verdict:'fails',job:{mhz:50},result:{simulation:{verdict:'wiring'}}})[0]",page),/port widths/)
assert.equal(vm.runInContext("hdlVerdict({verdict:'open',open:['layout_record']})[1]",page),'caution')
assert.match(vm.runInContext("hdlVerdict({verdict:'incomplete',open:['test_record']})[0]",page),/no longer match/)
for(const [verdict,before,open,word,tone] of [
  ['limits','pass',['fanout_errors'],'electrical limits','caution'],
  ['open','pass',['hold_ns'],'missing or failed','caution'],
  ['pass','slow',[],'layout checks passed','ok'],
  ['pass','pass',['drc_errors'],'missing or failed','caution']
]){
  const found={job:{mhz:50,kit:'sky130A',clock:'clk'},verdict,before_layout:before,open,result:{layout:{}}}
  const [sentence,style]=vm.runInContext('hdlVerdict('+JSON.stringify(found)+')',page)
  assert.equal(style,tone)
  assert.ok(sentence.includes(word))
  assert.equal(vm.runInContext('hdlCanRetry('+JSON.stringify(found)+')',page),['limits','open'].includes(verdict))
}
assert.match(vm.runInContext("hdlStanding({mhz:50,verdict:'open',layout:'open'})",page),/^The layout at 50 MHz has open checks/)
for(const [field,phrase] of [['hold_ns','0.23 ns too early'],['setup_ns','0.23 ns late at 50 MHz']]){
  const run={job:{mhz:50,clock:'clk'},result:{layout:{[field]:-0.23}},verdict:'open',open:[field]}
  const [sentence,style]=vm.runInContext('hdlVerdict('+JSON.stringify(run)+')',page)
  assert.ok(sentence.includes(phrase))
  assert.equal(style,'caution')
}
assert.doesNotMatch(vm.runInContext("hdlStanding({clock:'',mhz:50,verdict:'pass',layout:'clean'})",page),/MHz/)
assert.match(vm.runInContext("hdlStanding({verdict:'changed'})",page),/changed.*Test this version/)
for(const layout of [null,'open','limits','clean']){
  page.clockless={clock:'',verdict:layout==='open'?'open':'pass',layout,mhz:50}
  assert.doesNotMatch(vm.runInContext('hdlStanding(clockless)',page),/MHz|Timing passes/)
}
assert.equal(vm.runInContext("hdlNextClock({job:{clock:'',mhz:50},open:[],result:{layout:{setup_ns:5}}})",page),null)
assert.match(vm.runInContext("hdlVerdict({job:{mhz:50},verdict:'stopped',result:{stopped:{step:'synthesis',text:'Warning: multiple conflicting drivers'}}})[0]",page),/several drivers/)
for(const [verdict,simulation,phrase] of [['reset','pass','reset'],['fails','inactive','instantiate'],
  ['fails','wiring','undeclared wire'],['unchecked','silent','complete set of checks']]){
  const found={verdict,job:{mhz:50},result:{simulation:{verdict:simulation}}}
  const [message,tone]=vm.runInContext('hdlVerdict('+JSON.stringify(found)+')',page)
  assert.equal(tone,'caution')
  assert.ok(message.includes(phrase))
}
const retryDetails=JSON.parse(vm.runInContext(`(()=>{
  const first={id:'first',mark:'version',job:{kit:'sky130A',clock:'clk'},verdict:'slow',open:['setup_ns','slew_errors'],
    result:{layout:{}},margins:{setup_ns:-2,hold_ns:0.31,slew_errors:3,power_w:0.001}}
  const next={...first,id:'next',previous_layout:'first',optimize_corners:true,open:[],
    result:{layout:{setup_ns:4,hold_ns:0.25,slew_errors:0,power_w:0.002}}}
  const comparison=p=>hdlCornerReview(next,[p]).all().map(e=>e.textContent).join(' ')
  return JSON.stringify({show:[first,{...first,open:['hold_ns']},{...first,historical:true},{...first,open:['drc_errors']},
    {...first,job:{kit:'ihp-sg13g2',clock:'clk'}},{...first,job:{kit:'sky130A'}},{...first,optimize_corners:true},next].map(hdlCanRetry),
    current:['test_record','layout_record','interrupted'].map(k=>hdlCornerReview({...next,open:[k]},[first])),
    yes:comparison(first),no:[{...first,id:'another'},{...first,mark:'other'},{...first,historical:true},
      {...first,record_changed:true},{...first,open:['layout_record']}].map(comparison)})
})()`,page))
assert.deepEqual(retryDetails.show,[true,true,false,false,false,false,false,false])
assert.deepEqual(retryDetails.current,[null,null,null])
assert.match(retryDetails.yes,/−2 ns → 4 ns.*0.31 ns → 0.25 ns.*3 → 0.*1 → 2/)
for(const skipped of retryDetails.no)assert.doesNotMatch(skipped,/Previous layout/)
const incompleteClock=JSON.parse(vm.runInContext(`(()=>{
  const found={job:{mhz:50},verdict:'timing',result:{synthesis:{cells:10,area_um2:27,flops:2},
    timing:{generated:1,slow:{period:10},typical:{period:7},path:{ends:[{},{}]}}}}
  const titles=[hdlVerdict(found)[0]]
  const labels=hdlNumbers(found).all().map(e=>e.textContent)
  found.result.timing={gated:1}
  titles.push(hdlVerdict(found)[0])
  found.result.timing={}
  found.result.synthesis.cells=0
  titles.push(hdlVerdict(found)[0])
  return JSON.stringify({titles,labels})
})()`,page))
assert.match(incompleteClock.titles[0],/another clock/)
assert.match(incompleteClock.titles[1],/clock path/)
assert.match(incompleteClock.titles[2],/no cells/)
assert.ok(!incompleteClock.labels.some(x=>x?.includes('Fastest clock')))
for(const verdict of ['timing','incomplete','gates','unchecked','stopped']){
  const run={verdict,result:{timing:{slow:{period:1},path:{ends:[{},{}],lines:[]}}}}
  page.incompleteTiming=run
  assert.equal(vm.runInContext("hdlPath(incompleteTiming)",page),null)
  assert.equal(vm.runInContext("hdlNumbers(incompleteTiming).all().some(e=>e.textContent?.includes('Fastest clock'))",page),false)
}
assert.equal(vm.runInContext("hdlTimed({verdict:'limits',before_layout:'slow'})",page),true)
// Live Icarus simulation never sends the text boxes, even when the editor holds a project.
const quickDemo=await vm.runInContext(`(async()=>{
  const saved=api,called=[]
  try{
    const widget=hdlQuickDemo(),ui=widget.node
    const btn=ui.all().find(e=>e.tagName==='button')
    const lines=()=>ui.all().map(e=>e.textContent).join(' ')
    widget.show(false)
    const hidden=btn.hidden
    widget.show(true)
    api=async(...args)=>{called.push(args);return {simulator:'Icarus',runs:[
      {design:'wrong.v',first_message:'FAIL at 1',observed:'FAIL: 60 checks'},
      {design:'right.v',first_message:'SILICO_RESULT PASS 671/671',observed:'SILICO_RESULT PASS 671/671'}
    ]}}
    await btn.onclick()
    const output=lines(),raw=ui.all().find(e=>e.tagName==='pre')
    api=async()=>{throw new Error('Try again after installing Icarus')}
    await btn.onclick()
    return JSON.stringify({called,hidden,output,kept:raw.translate===false,error:lines(),retry:!btn.disabled&&!btn.hidden})
  }finally{api=saved}
})()`,page)
const quick=JSON.parse(quickDemo)
assert.deepEqual(quick.called,[['rtl-demo']])
assert.ok(quick.hidden&&quick.kept&&quick.retry)
assert.match(quick.output,/correction passed/)
assert.match(quick.output,/wrong.v\nFAIL at 1\nFAIL: 60 checks\nright.v\nSILICO_RESULT PASS 671\/671/)
assert.match(quick.output,/250 frames arrived intact, 419 were dropped/)
assert.match(quick.error,/installing Icarus/)
assert.doesNotMatch(quick.error,/correction passed/)
page.savedFrame=JSON.parse(readFileSync(new URL('frame-sample.json',root),'utf8'))
const mapExercise=JSON.parse(await vm.runInContext(`(async()=>{
  const saved=api,called=[]
  try{
    api=async(...args)=>{called.push(args);return savedFrame}
    const widget=hdlRecordedFrame(),toggle=widget.all().find(e=>e.tagName==='button')
    const start=toggle['aria-expanded']
    await toggle.onclick()
    const opened=toggle['aria-expanded'],parts=widget.all().filter(e=>e.classList.contains('hdlPart'))
    parts[0].onclick()
    const memory=widget.all().map(e=>e.textContent).join(' ')
    const focused=parts.map(p=>p.ariaPressed)
    parts[1].onclick()
    const changed=parts.map(p=>p.ariaPressed)
    await toggle.onclick()
    const closed=toggle['aria-expanded']
    await toggle.onclick()
    const view=widget.all().find(e=>e.classList.contains('hdlRecordedView'))
    const notes=view.children.map(e=>typeof e==='string'?e:e.textContent).join('')
    return JSON.stringify({start,opened,closed,called,focused,changed,memory,notes,words:widget.all().map(e=>e.textContent).join(' ')})
  }finally{api=saved}
})()`,page))
assert.deepEqual(mapExercise.called,[['frame-sample']])
assert.deepEqual([mapExercise.start,mapExercise.opened,mapExercise.closed],['false','true','false'])
assert.deepEqual(mapExercise.focused.slice(0,2),['true','false'])
assert.deepEqual(mapExercise.changed.slice(0,2),['false','true'])
assert.match(mapExercise.memory,/16 slots.*144 bits/)
assert.match(mapExercise.words,/running checksum/)
assert.match(mapExercise.words,/Saved measurements.*SKY130.*mem.*crc.*Estimated power.*Setup slack.*Hold slack/)
assert.match(mapExercise.words,/assumes how often signals switch/)
assert.match(mapExercise.notes,/power estimate\.\s+Both timing margins/)
const powerRows=vm.runInContext(`(()=>{
  const layout=power_w=>({power_w,fanout_errors:0,cap_errors:0,setup_ns:99,hold_ns:1,gates:'pass'})
  const values=(a,b)=>hdlLayout({historical:true,open:[],job:{clock:'clk',mhz:50},
    result:{repair:'clock',layout:layout(b),first_layout:layout(a),second_layout:layout(b)}})
    .all().map(e=>e.textContent).join(' ')
  return [values(null,.002),values(.001,null),values(.001,.002),values(0,.002),values(.001,-1)]
})()`,page)
assert.doesNotMatch(powerRows[0],/Estimated power \(mW\)/)
assert.doesNotMatch(powerRows[1],/Estimated power \(mW\)|Power, estimated|assumes how often/)
assert.match(powerRows[2],/Estimated power \(mW\).*1 → 2.*assumes how often/)
assert.doesNotMatch(powerRows[2],/✓|Reaches 50 MHz|ns to spare|testbench passes on the final gates/)
assert.match(powerRows[3],/Estimated power \(mW\).*0 → 2/)
assert.match(powerRows[4],/invalid power estimate/)
assert.doesNotMatch(powerRows[4],/Estimated power \(mW\)|assumes how often/)
assert.doesNotMatch(mapExercise.words,/Save everything|Build the layout/)
assert.equal(vm.runInContext("hdlVerdict({verdict:'incomplete'})[1]",page),'caution')
assert.match(vm.runInContext("hdlStanding({verdict:'incomplete',layout:'open',mhz:50})",page),/missing/)
assert.doesNotMatch(vm.runInContext("hdlStanding({verdict:'gates',layout:'open',mhz:50})",page),/Works/)
page.crypto=webcrypto
const receipt=JSON.parse(await vm.runInContext(`(async()=>{
  const here=group(''),arch='frame_guard-50MHz.zip'
  await offerExportCheck(here,arch,new Uint8Array([97,98,99]))
  const a=here.all().find(e=>e.tagName==='pre').textContent
  await offerExportCheck(here,'mul16-20ns-first.zip',null,'0'.repeat(64))
  const b=here.all().find(e=>e.tagName==='pre').textContent
  const bad=['../old.zip',"bad'file.zip",'a;command.zip','a$(touch).zip','./file.zip'].map(n=>exportCommand(n,'a'.repeat(64)))
  return JSON.stringify([a,b,bad,exportCommand(arch,'bad sum'),here.children.length])
})()`,page))
assert.equal(receipt[0],`python3 -m harness verify-export "$HOME/Downloads"/'frame_guard-50MHz.zip' --sha256 ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`)
assert.ok(receipt[1].endsWith("'mul16-20ns-first.zip' --sha256 "+'0'.repeat(64)))
assert.deepEqual(receipt.slice(2),[Array(5).fill(''),'',1])
const guidedCaveats=JSON.parse(vm.runInContext(`(()=>{
  const job={checkpoint:'Verified',selection:{agents:'local-demo'}},base={status:'baseline',passed:true,score:7},best={status:'keep',passed:true,score:5}
  return JSON.stringify(['mul16','ota'].map(name=>runVerdict(job,[base,best],base,best,{metric:'adp',direction:'minimize'},name).lines.join(' ')))
})()`,page))
assert.match(guidedCaveats[0],/latency in cycles.*timing after layout/)
assert.match(guidedCaveats[1],/gain and power.*ranking after layout/)
assert.match(vm.runInContext(`(()=>{
  const a={status:'baseline',passed:true,score:7,metrics:{parasitic_caps:25,footprint_mm2:0.001}}
  const b={status:'keep',passed:true,score:8,metrics:{parasitic_caps:25,footprint_mm2:0.002}}
  return runVerdict({checkpoint:'Verified',selection:{agents:'local-demo'}},[a,b],a,b,
    {metric:'fom',direction:'maximize'},'ota').lines.join(' ')
})()`,page),/Footprint: 1000 → 2000 µm².*include wiring capacitance/)
assert.match(vm.runInContext(`(()=>{
  const before=state.layouts,base={status:'baseline',passed:true,score:7,metrics:{parasitic_caps:28}}
  state.layouts=['ota']
  try{return runVerdict({checkpoint:'Verified',selection:{agents:'local-demo'}},[base],base,base,
    {metric:'fom',direction:'maximize'},'ota').next}
  finally{state.layouts=before}
})()`,page),/recheck the selected layout and run mismatch samples/)
assert.deepEqual(strip.example,['Source','Limits*','Run+','Results+','Layout'])
assert.deepEqual(strip.links,['Next · Run →','How it works'])
assert.deepEqual(strip.rf,['Source','Limits','Run+','Results','Export*'])
assert.deepEqual(strip.lastLinks,['How it works'])
assert.deepEqual(strip.fresh,['Source','Limits','Run','Results*','Export'])
// A task from `chip new-task` has no layout flow, so its path ends at the results.
assert.deepEqual(strip.custom,['Source','Limits','Run','Results*'])
assert.deepEqual(strip.customLinks,['How it works'])
assert.deepEqual(strip.hidden,[true,true,true,true,true,true,false])
// A task describes itself in task.toml. Built-in names win, and nothing is invented for a bare task.
const described=JSON.parse(vm.runInContext(`(()=>{
  state={tasks:{ota:{},bare:{},amp:{title:'Single-stage amplifier',short:'Amplifier',hint:'Raise the gain.',metrics:{gain_db:'gain'},sizing:true}}}
  task='amp'
  const out={titles:['ota','amp','bare'].map(titleOf),hints:['amp','bare'].map(hintFor),labels:['gain_db','fom','unknown'].map(m=>metricLabel(m)||null)}
  out.builtIn=['ota','amp'].map(builtIn)
  out.sizable=['ota','amp','bare','missing'].map(sizable)
  out.mode=names['local-tune']
  $('agents').value='codex'
  $('tune').value='16'
  out.research=selection().research.tune
  task='bare'
  out.plain='tune' in selection().research
  $('tune').value='0'
  task='amp'
  out.off='tune' in selection().research
  return JSON.stringify(out)
})()`,page))
assert.deepEqual(described.titles,[vm.runInContext('titles.ota',page),'Single-stage amplifier','bare'])
assert.deepEqual(described.hints,['Raise the gain.','Describe a design change.'])
assert.deepEqual(described.labels,['gain',vm.runInContext('metricLabels.fom',page)||null,null])
// The figure of merit of the OTA is shown with its unit.
assert.equal(vm.runInContext("amount('fom',874)",page),'874 MHz·pF/mA')
assert.deepEqual(described.builtIn,[true,false])
// Sizing is offered only where the task ships a search space, and stays out of the run settings when off.
assert.deepEqual(described.sizable,[false,true,false,false])
assert.equal(described.mode,'Sizing search')
assert.equal(described.research,16)
assert.equal(described.plain,false)
assert.equal(described.off,false)
// The bundled recorded run reads like a saved run, says where it came from and offers no action on it.
const bundled=JSON.parse(readFileSync(new URL('sample-run.json',root),'utf8'))
// A redraw must not move keyboard focus or open the next trial in place of the log.
const runFocus=vm.runInContext(`(()=>{
  const section=key=>runPart({tagName:'DETAILS',dataset:{},open:false,firstElementChild:{
    focus(o){document.activeElement=this;this.scroll=o.preventScroll}
  }},key)
  let parts=[section('trial-0'),section('log')]
  const panel={querySelectorAll:()=>parts}
  parts[1].open=true
  document.activeElement=parts[1].firstElementChild
  const restore=saveRunView(panel)
  parts=[section('trial-0'),section('trial-1'),section('log')]
  restore()
  const ok=!parts[1].open&&parts[2].open&&document.activeElement===parts[2].firstElementChild&&document.activeElement.scroll
  const outside={}
  document.activeElement=outside
  saveRunView(panel)()
  delete document.activeElement
  return ok&&!outside.scroll
})()`,page)
assert.equal(runFocus,true)
const comparedLabels=JSON.parse(vm.runInContext(`(()=>{
  const before=[task,state]
  task='mul16'
  state={tasks:{mul16:{objective:{metric:'adp',direction:'minimize'}}}}
  const entry=(id,adp,extra={})=>({id,checkpoint:'Verified',records:[{status:'keep',passed:true,metrics:{adp}}],
    selection:{agents:'local-demo'},...extra})
  const result=(...jobs)=>runsCompared(jobs,()=>{}).all().filter(e=>e.tagName==='td'&&e.textContent).map(e=>e.textContent)
  const first=entry('one',55),second=entry('two',60)
  const summary=[
    result(first,second,entry('old',12,{checkpoint:'Context mismatch'}),entry('new',13,{running:true})),
    result(first,entry('other',44,{selection:{agents:'local-demo',limits:[{metric:'adp',bound:'max',value:45}]}})),
    result(first,entry('again',55)),
    result(first,entry('bad',undefined)),
    result(first,entry('priority',57,{selection:{agents:'local-demo',priority:'area_um2'}})),
    result(first,entry('stopped',49,{stopped:true})),
  ]
  ;[task,state]=before
  return JSON.stringify(summary)
})()`,page))
assert.deepEqual(comparedLabels[0].filter(x=>isNaN(Number(x))),['Best','Pass','Unverified','Running'])
for(const row of comparedLabels.slice(1))assert.ok(!row.includes('Best'))
assert.ok(comparedLabels[3].includes('No result'))
assert.ok(comparedLabels[5].includes('Stopped'))
assert.equal(vm.runInContext('runNews({stopped:true,records:[]})',page),'Stopped by user')
const recordedView=JSON.parse(await vm.runInContext(`(async()=>{
  state={version:'future',tasks:{mul16:{objective:{metric:'adp',direction:'minimize'}}}}
  task='ota'
  limits=[{metric:'power_uw',bound:'max',value:60}]
  tab='Overview'
  api=async op=>op==='sample'?${JSON.stringify(bundled)}:{jobs:[],history:[],busy:false}
  let drawn=0
  const draw=render
  render=()=>{drawn++}
  await showRecorded()
  render=draw
  const view=el('section')
  monitor(view,recorded,false,'score')
  const text=view.all().map(e=>e.textContent||'')
  return JSON.stringify({task,tab,selectedJob,drawn,
    note:text.some(t=>t.startsWith('These trials were measured earlier')),live:text.some(t=>t.startsWith('Live run')),text,left:limits.length,
    rows:view.all().find(e=>e.className==='panel trials').children.length,
    buttons:view.all().filter(e=>e.tagName==='button').map(e=>e.textContent)})
})()`,page))
assert.deepEqual([recordedView.task,recordedView.tab,recordedView.selectedJob,recordedView.drawn],['mul16','Runs','recorded-mul16',1])
assert.equal(recordedView.note,true)
assert.equal(recordedView.rows,5)
// A reload for a language switch returns to the recording even with no local history.
const recordedRoute=JSON.parse(await vm.runInContext(`(async()=>{
  const keep=[api,recordLocation,switchProject,render,selectedJob,recorded,window.location]
  try{
    const calls=[]
    recordLocation=hash=>calls.push(hash)
    saveLocation()
    window.location={hash:calls[0]}
    selectedJob='';recorded=null
    switchProject=async()=>{}
    api=async op=>{calls.push(op);return keep[5]}
    render=()=>{}
    await restoreLocation()
    return JSON.stringify([calls,selectedJob,tab])
  }finally{[api,recordLocation,switchProject,render,selectedJob,recorded,window.location]=keep}
})()`,page))
assert.deepEqual(recordedRoute,[['#recorded','sample'],'recorded-mul16','Runs'])
// It is never taken for a live run, it says when and with what it was measured, and it ends in a result and a next step.
assert.equal(recordedView.live,false)
assert.equal(recordedView.left,0)
assert.ok(recordedView.text.includes('Recorded example, not a live run'))
assert.ok(recordedView.text.includes('Measured on 2026-12-30 with Silicø 0.3.0rc1 and hpretl/iic-osic-tools:2026.11'))
assert.ok(recordedView.text.some(t=>t.startsWith('An older version of Silicø measured it')))
assert.ok(recordedView.text.includes('The recorded run ended with a design that passes every limit'))
assert.ok(recordedView.text.includes('Trials: 4 · Kept: 3 · Discarded: 1'))
assert.ok(recordedView.text.some(t=>t.includes('1 → 2')&&/latency/i.test(t)))
assert.ok(recordedView.text.some(t=>t.includes('→')&&/area/i.test(t)&&!t.includes('%')))
assert.ok(recordedView.buttons.includes('Check this computer'))
// Every trial says why it was kept or not, with the numbers that were compared.
assert.ok(recordedView.text.includes('Kept: 57.588 is better than 62.408, the best score before it.'))
assert.ok(recordedView.text.includes('Discarded: 63.448 does not improve on 57.588, the best score before it.'))
assert.ok(!recordedView.buttons.some(b=>/Download|Build layout|resume|charge/i.test(b)),recordedView.buttons.join())
assert.equal(bundled.records.filter(r=>r.status==='keep').length,3)
assert.ok(!/\/Users\/|\/private\/|\/tmp\//.test(JSON.stringify(bundled)))
// The journal decides. A reason with numbers is given only when they agree with it, and a run that saved nothing says so.
{
  const seen=JSON.parse(vm.runInContext(`(()=>{
    const low={metric:'adp',direction:'minimize'},high={metric:'fom',direction:'maximize'}
    const start=(score,passed=true)=>({status:'baseline',agent:'-',score,passed,metrics:{}}),next=(status,score,passed=true)=>({status,score,passed})
    const why=(a,b,goal=low)=>trialReason([a,b],1,goal)
    const job=extra=>({running:false,interrupted:false,checkpoint:'Verified',records:[start(2)],selection:{agents:'local-demo',iters:4},...extra})
    const drawn=extra=>{const c=el('section');task='mul16';state={tasks:{mul16:{objective:low}}};monitor(c,job(extra),false,'score');return c.all().map(e=>e.textContent||'')}
    const chart=trace([start(2),next('keep',1),next('discard',3)],'score').all()
    return JSON.stringify({
      higher:why(start(2),next('keep',3),high),rescued:why(start(2,false),next('keep',5)),broke:why(start(2),next('discard',1,false)),
      odd:why(start(2),next('keep',3)),both:why(start(2,false),next('keep',1,false)),noop:why(start(2),{status:'noop'}),
      problems:[job(),job({running:true,checkpoint:'Running'}),job({interrupted:true,checkpoint:'No checkpoint'}),job({interrupted:true,records:[]}),job({checkpoint:'No checkpoint'}),job({checkpoint:'Context mismatch'}),job({recorded:true,checkpoint:'Recorded'})].map(j=>runProblem(j)?.title||''),
      live:drawn({}),stopped:drawn({interrupted:true,checkpoint:'No checkpoint'}),empty:drawn({interrupted:true,records:[],log:'boom'}),
      kept:chart.filter(e=>e.tagName==='circle').length,not:chart.filter(e=>e.tagName==='path').length,base:chart.filter(e=>e['stroke-dasharray']).length})
  })()`,page))
  assert.match(seen.higher,/^Kept: 3.* is better than 2/)
  assert.match(seen.rescued,/^Kept: it meets every limit/)
  assert.match(seen.broke,/^Discarded: it misses a limit/)
  assert.ok(!/\d/.test(seen.odd+seen.both+seen.noop),seen.odd)
  assert.deepEqual(seen.problems,['','','The run stopped before it finished','The run stopped before it finished','This run saved no design','The saved design cannot be confirmed',''])
  assert.ok(seen.live.includes('Live run')&&!seen.live.some(t=>t.startsWith('Recorded example')))
  assert.ok(seen.stopped.includes('Next: check the setup, then start it again.'))
  assert.ok(!seen.empty.includes('Live run')&&seen.empty.includes('Nothing was measured. The local log below says why.'))
  assert.deepEqual([seen.kept,seen.not,seen.base],[2,1,1])
}
// The guided trials offer the recording whatever the setup check says, and a failed check does not wait for ever.
{
  const setupSeen=JSON.parse(await vm.runInContext(`(async()=>{
    const keep=[api,state,task,project,limits]
    state={tasks:{mul16:{objective:{metric:'adp',direction:'minimize'}}}};project=''
    const read=async answer=>{
      api=async op=>{if(op==='doctor')return answer();return ''}
      let failed=''
      await guide('mul16').catch(e=>{failed=e.message})
      const all=$('body').all(),b=t=>all.find(e=>e.tagName==='button'&&e.textContent===t)
      return {failed,verdict:all.find(e=>/setupVerdict/.test(e.className||'')).textContent,start:!b('Run four trials').disabled,recording:!!b('See a recorded run')}
    }
    const out=[await read(()=>[['Docker',true,'']]),await read(()=>[['Docker',false,'Start Docker.']]),await read(()=>{throw Error('no answer')})]
    ;[api,state,task,project,limits]=keep
    return JSON.stringify(out)
  })()`,page))
  assert.deepEqual(setupSeen,[
    {failed:'',verdict:'Ready to measure on this computer.',start:true,recording:true},
    {failed:'',verdict:'Not ready to measure yet. Fix what is marked below, then choose Check again.',start:false,recording:true},
    {failed:'no answer',verdict:'The setup check did not finish. Choose Check again.',start:false,recording:true}])
}
// The Fabrication tab offers each step the design can take, shows a saved result and starts a step with the form's values.
Element.prototype.reportValidity=()=>true
const fabView=JSON.parse(await vm.runInContext(`(async()=>{
  const settle=()=>new Promise(resolve=>setTimeout(resolve))
  const calls=[]
  const choices={
    die:{ready:true,slot:'0p5x0p5',clock_ns:40,slots:{'0p5x0p5':{die_um:[1936,2531],signal_pads:42},'1x1':{die_um:[3932,5122],signal_pads:52}}},
    shuttle:{ready:true,pdk:'sky130A',clock_ns:20,processes:{sky130A:'SKY130',gf180mcuD:'GF180MCU'},
      tiles:{sky130A:{'1x1':[161,111.52],'1x2':[161,225.76]},gf180mcuD:{'1x1':[346.64,160.72]}}},
    ring:{ready:true}}
  const pads=[{pad:'ui[0]',can:'in',use:'in',signal:'din[0]'},{pad:'uio[7]',can:'io',use:'unused',signal:''}]
  const tile={task:'mul16',process:'sky130A',tiles:'1x1',tile_um:[161,111.52],top:'tt_um_silico_mul16',mode:'bus',in_bytes:5,out_bytes:5,pads,
    wrapper_checks:4000,replay_vectors:200,replay_passed:true,checks:[{label:'Design rules, Magic',metric:'magic__drc_error__count',value:null,ok:false}],
    notes:[],clock_ns:20,cells:null,utilization:null,setup_slack_ns:null,hold_slack_ns:null,duration_s:11.1,passed:false,error:'exited with status 2',
    needs:1.05558,larger:['1x2','2x2'],project:'/runs/mul16/shuttle-1/project',log:'/runs/mul16/shuttle-1/log.txt'}
  const rings={task:'ota',process:'sky130A',duration_s:2,rings:[{around:'NMOS',net:'vss',box_um:[0,0,26.5,22.8],contacts:192,straps:4}],
    size_um_before:[39,30.5],size_um:[40.835,31.58],rules_before:{'LU.2':3},rules:{},capacitance_ff_before:67.567,capacitance_ff:73.227,lvs_match:true,
    passed:true,gds:'/runs/ota/ring-1/ota.gds',log:'/runs/ota/ring-1/log.txt'}
  const installs=[]
  const replies={
    die:{state:'idle',busy:false},
    shuttle:{state:'done',result:tile,outdated:false,options:{pdk:'sky130A',tiles:'1x1',top:null,clock_ns:null,only_plan:false},busy:false},
    ring:{state:'done',result:rings,outdated:false,options:{},busy:false,image:'/fab/ring/ota/0123456789ab.png',advice:'Its performance was not measured again.'}}
  api=async(op,args)=>{
    if(op==='packages')return {docker:true,packages:[{key:'ring',installed:false}]}
    if(op==='package-install'){installs.push(args.name);return {}}
    calls.push([op,args.kind,args.task,args.options])
    if(op==='runs')return {jobs:[]}
    return {...replies[args.kind],choices:choices[args.kind]}
  }
  state={tasks:{mul16:{fab:['die','shuttle']},ota:{fab:['ring']},lna:{}}}
  task='mul16'
  tab='Fabrication'
  project=''
  const digital=el('section')
  fabPanel(digital)
  await settle()
  const text=node=>node.all().map(e=>String(e.textContent||''))
  const press=(node,label)=>node.all().find(e=>e.tagName==='button'&&e.textContent===label).onclick()
  const stale=el('section')
  fabDone(stale,'shuttle',{...replies.shuttle,outdated:true,problem:'Layout missing or changed. Run the step again.'})
  const packed={package:"/local demo/it's here/handoff.zip",package_sha256:'a'.repeat(64),result:{passed:true,
    clock_reference:'clk_PAD',pdk_revision:'9'.repeat(40),platform:'linux/arm64',librelane_version:'3.1',cell_library:'sky130_fd_sc_hd'}}
  if(fabEvidence('die',{...packed,result:{...packed.result,clock_reference:undefined}})!==null)
    throw new Error('Older die offered as verified without external pad timing')
  const command=text(fabEvidence('shuttle',packed)).find(line=>line.startsWith('python3 '))
  const replay=image_id=>text(fabEvidence('die',{...packed,result:{...packed.result,image_id,package_review:{routed_clocks:4000}}}))
    .find(line=>line.startsWith('python3 -I -B -S scripts/replay_handoff.py'))
  const olderGuide=result=>{
    const out=el('section')
    fabDone(out,'shuttle',{...replies.shuttle,result},{},()=>{})
    return text(out).some(t=>t.includes('older bus instructions'))
  }
  const out={sections:digital.children.filter(e=>e.className==='fab').length,
    olderGuide:[tile,{...tile,bus_guide:1},{...tile,mode:'direct'}].map(olderGuide),
    replay:[replay('sha256:'+'5'.repeat(64)),replay('tools:latest'),replay('wrong')],
    toolDetails:['9'.repeat(40),'linux/arm64','3.1','sky130_fd_sc_hd'].every(v=>text(fabEvidence('die',packed)).includes(v)),
    handoff:[command,fabEvidence('die',{...packed,outdated:true}),fabEvidence('shuttle',{...packed,result:{passed:false}}),
      fabEvidence('ring',packed),fabEvidence('shuttle',{...packed,package_sha256:'changed'})],
    // Under the steps: who makes a chip from this design and at what price, its own process first.
    routes:digital.children.filter(e=>e.className==='fab fabRouteBox').map(e=>e.all().filter(x=>x.tagName==='a').map(a=>a.textContent+' '+a.href).join(' | ')),
    buttons:digital.all().filter(e=>e.tagName==='button').map(e=>e.textContent),
    slots:digital.all().find(e=>e.ariaLabel==='Slot').children.length,
    tiles:digital.all().find(e=>e.ariaLabel==='Tiles').children.length,
    full:text(digital).some(t=>t.startsWith('The design does not fit · it needs 106% of the room in 1x1 tiles')),
    stale:text(stale).includes('Layout missing or changed. Run the step again.')&&!text(stale).includes(tile.project),
    table:digital.all().some(e=>e.tagName==='table'&&e.children[0].children[0].textContent==='Check'),
    pads:text(digital).includes('Pad map · 1 of 2 signal pads used')}
  const process=digital.all().find(e=>e.ariaLabel==='Process')
  process.value='gf180mcuD'
  process.onchange()
  out.fewer=digital.all().find(e=>e.ariaLabel==='Tiles').children.length
  process.value='sky130A'
  process.onchange()
  const period=digital.all().find(e=>e.ariaLabel==='Clock period (ns)')
  period.valueAsNumber=35
  press(digital,'Plan pads')
  await settle()
  press(digital,'Build with 1x2')
  await settle()
  out.started=calls.filter(c=>c[0]==='fab-start')
  out.refreshed=calls.filter(c=>c[0]==='fab-status').length
  task='ota'
  const analog=el('section')
  fabPanel(analog)
  await settle()
  out.ring={buttons:analog.all().filter(e=>e.tagName==='button').map(e=>e.textContent),
    verdict:text(analog).includes('The ringed layout passes · 2 s'),
    picture:analog.all().some(e=>e.tagName==='img'&&e.src==='/fab/ring/ota/0123456789ab.png'),
    cleared:analog.all().some(e=>e.tagName==='summary'&&e.textContent==='The bare layout breaks · 3'),
    advice:text(analog).includes('Its performance was not measured again.')}
  replies.ring={state:'idle',busy:false}
  choices.ring={ready:false,setup:'chip packages install ring',package:'ring',why:'missing'}
  const missing=el('section')
  fabPanel(missing)
  await settle()
  out.setup=[text(missing).includes('chip packages install ring'),missing.all().filter(e=>e.tagName==='button').map(e=>e.textContent)]
  // The package installs from the page itself.
  missing.all().find(e=>e.tagName==='button'&&e.textContent==='Install it now').onclick()
  await settle()
  out.installs=installs
  choices.ring={ready:true}
  replies.ring={state:'idle',busy:true,active:{kind:'die',task:'mul16'}}
  const waiting=el('section'),timer=setTimeout
  // The section's next poll must not keep this test alive.
  setTimeout=(run,ms)=>{const t=timer(run,ms);if(ms>=1000)t.unref();return t}
  fabPanel(waiting)
  await settle()
  setTimeout=timer
  out.waiting=[text(waiting).includes('A fabrication step is running for MUL16. Wait for it to finish.'),waiting.all().find(e=>e.tagName==='button').disabled]
  // A waiting section asks again every few seconds. A new page view ends that.
  revision++
  const strip=$('steps')
  $('workspaceMode').hidden=true
  strip.isConnected=true
  researchOnly=false
  taskSteps()
  out.steps=strip.children[0].children.map(li=>li.all().find(e=>e.tagName==='span').textContent+(/current/.test(li.className)?'*':''))
  task='lna'
  tab='RF results'
  taskSteps()
  out.plain=strip.children[0].children.length
  return JSON.stringify(out)
})()`,page))
assert.equal(fabView.sections,2)
assert.equal(fabView.routes.length,1)
assert.match(fabView.routes[0],/Tiny Tapeout ↗ https:\/\/app\.tinytapeout\.com\/calculator \| .*chipIgnite.* \| wafer\.space ↗ https:\/\/wafer\.space\//)
assert.deepEqual(fabView.buttons,['Plan pads','Build die','Write project','Build tile','Build with 1x2'])
assert.deepEqual([fabView.slots,fabView.tiles,fabView.fewer],[2,2,1])
assert.ok(fabView.full&&fabView.stale&&fabView.pads)
// A tile that did not fit has no check counts, so no table of dashes is drawn.
assert.equal(fabView.table,false)
assert.ok(fabView.toolDetails)
assert.deepEqual(fabView.olderGuide,[true,false,false])
assert.deepEqual(fabView.replay,[fabView.handoff[0].replace('check_handoff','replay_handoff')+' --expect-image sha256:'+'5'.repeat(64),null,null])
assert.deepEqual(fabView.handoff,["python3 -I -B -S scripts/check_handoff.py '/local demo/it'\"'\"'s here/handoff.zip' --sha256 "+'a'.repeat(64),null,null,null,null])
assert.deepEqual(fabView.started,[
  ['fab-start','die','mul16',{slot:'0p5x0p5',clock_ns:35,plan:true}],
  ['fab-start','shuttle','mul16',{pdk:'sky130A',tiles:'1x2',top:null,clock_ns:null,plan:false}]])
// The two first reads, then each start refreshes the other section.
assert.equal(fabView.refreshed,4)
assert.deepEqual(fabView.ring,{buttons:['Add guard rings'],verdict:true,picture:true,cleared:true,advice:true})
assert.deepEqual(fabView.setup,[true,['Install it now','Open Tools','Check again']])
assert.deepEqual(fabView.installs,['ring'])
assert.deepEqual(fabView.waiting,[true,true])
assert.deepEqual(fabView.steps,['Source','Limits','Run','Results','Layout','Fabrication*'])
assert.equal(fabView.plain,5)
assert.ok(vm.runInContext('tabHints.Fabrication.length>10',page))
// A paper saved from the results is marked and offers the saved file in place of a second add.
const papers=JSON.parse(vm.runInContext(`
  project='';blockId='';researchOnly=false;task='ota'
  state={...state,study:false,scanner:true,files:['References/Known  paper.md'],
    tasks:{ota:{pdk:'sky130A',objective:{metric:'fom',direction:'maximize'}}}}
  researchDrafts.set(draftKey('','ota'),{query:'ota',searched:'ota',sources:[],picks:null,results:[
    {title:'Known: paper',authors:'A',venue:'V',year:2020,url:'https://doi.org/10.1/known'},
    {title:'New paper',authors:'B',venue:'V',year:2021,url:'https://doi.org/10.1/new'}]})
  const researchHost=el('section')
  researchPanel(researchHost)
  JSON.stringify(researchHost.all().filter(e=>(e.className||'').startsWith('paper panel')).map(card=>[card.className,
    card.all().filter(e=>e.tagName==='button').map(b=>b.textContent),card.children[0].textContent]))
`,page))
assert.deepEqual(papers,[
  ['paper panel added',['View saved reference'],'✓ Added to your references'],
  ['paper panel',['Review & add'],'New paper']])
// A second tab can replace a project without running this tab's delete
// handler. Both the text and the saved version belong to the old identity.
const reused=JSON.parse(await vm.runInContext(`(async()=>{
  const saved=[state,project,blockId,legacy,task,researchOnly,api,fetch]
  try{
    project='amp';blockId='';legacy=false;task='';researchOnly=true
    const show=(name,id)=>{
      project=name
      state={...state,blocks:[],catalog:{items:[{name,project_id:id}]}}
      const box=el('section')
      researchPanel(box)
      return ['Design brief','Public search terms'].map(label=>box.all().find(n=>n.ariaLabel===label))
    }
    const requests=[]
    api=studioApi
    fetch=async(url,args)=>{requests.push(JSON.parse(args.body));return {ok:true,json:async()=>[]}}
    const before=show('amp','old')
    for(const entry of before){entry.value='private '+entry.ariaLabel;entry.oninput()}
    const first=setAssembly({id:'original',plan:{goal:'saved'}})
    first.goal='unsaved'
    blockId='another'
    const same=(await assembly())===first
    blockId=''
    await api('system-list')
    await api('state',{project:'amp',block:''})
    const now=show('amp','new').map(n=>n.value)
    const after=await assembly()
    const restored=show('amp 2','old').map(n=>n.value)
    const again=await assembly()
    return JSON.stringify([same,now,after.goal,after.version,restored,again.goal,again.version.id,
      requests.map(r=>[r.op,r.project_id??''])])
  }finally{
    ;[state,project,blockId,legacy,task,researchOnly,api,fetch]=saved
  }
})()`,page))
assert.deepEqual(reused,[true,['',''],'',null,['private Design brief','private Public search terms'],
  'unsaved','original',[['system-list','old'],['state',''],['system-list','new']]])
// The sidebar shows one level at a time, and Projects and Examples are pages of cards.
const levels=JSON.parse(vm.runInContext(`(()=>{
  const kept=[state,project,legacy,blockId,task,tab]
  state={tasks:{ota:{domain:'analog',pdk:'sky130A',objective:{metric:'fom',direction:'maximize'}},
      lna:{domain:'rf',pdk:'ihp-sg13g2',objective:{metric:'nf_db',direction:'minimize'}}},
    catalog:{groups:['RF & Microwave','Uncategorized'],builtins:2,items:[
      {name:'Alpha',category:'Uncategorized',favorite:false,count:0},{name:'Beta',category:'RF & Microwave',favorite:true,count:2}]},
    blocks:[{id:'b1',name:'Amp',parent:'',bench:'lna'}],projects:['Alpha','Beta']}
  const read=id=>document.getElementById(id).children.filter(e=>['button','h3'].includes(e.tagName))
    .map(e=>[e.textContent,...e.children.map(c=>c.textContent)].filter(Boolean).join(' ')+(e.className==='active'?' *':''))
  const level=()=>document.getElementById('navigation').dataset.level
  const cards=host=>host.all().filter(e=>e.className==='placeOpen').map(b=>b.children.map(c=>c.textContent).join(' | '))
  const out={}
  project='';legacy=false;blockId='';task='ota'
  tab='Examples';sidebar();out.home=[level(),document.getElementById('create').hidden,read('catalog')]
  tab='Overview';sidebar();out.examples=[level(),document.getElementById('create').hidden,read('tree')]
  project='Beta';sidebar();out.project=[level(),read('tree')]
  const nested=()=>document.getElementById('catalog').children.filter(e=>e.className==='navNested').flatMap(e=>e.children.map(b=>b.textContent+(b.className==='active'?' *':'')))
  tab='GDS explorer';sidebar();out.tool=[level(),read('catalog').slice(0,3),nested()]
  tab='RF simulation';sidebar();out.flow=[inFlow(),nested()]
  const tools=el('section');toolsPage(tools);out.tools=cards(tools).map(c=>c.split(' | ')[0])
  const host=el('section')
  exampleFilter='rf';examplesPage(host);out.rf=cards(host)
  exampleFilter='';projectFilter='★';projectsPage(host);out.favorites=cards(host)
  projectFilter='';tab='New project';out.places=[atHome(),places[tab],recentProjects(1)[0].name]
  ;[state,project,legacy,blockId,task,tab]=kept
  return JSON.stringify(out)
})()`,page))
assert.deepEqual(levels.home,['home',false,['Projects 2','Examples 2 *','Tools','Credits','Recent','Beta','Alpha']])
assert.deepEqual(levels.examples,['examples',true,['← All examples','Analog','OTA Analog amplifier *','RF','LNA Low-noise amp','Tools','Credits']])
assert.deepEqual(levels.project,['project',['← All projects','Overview *','Designs','+ Add design','System','Verification','Papers','Files','Tools','Credits']])
// The fixed demonstrations sit with the examples.
assert.deepEqual(levels.tool,['home',['Projects 2','Examples 2','Tools'],['Circuit simulator','Digital circuits','Transistor explorer','S-parameter viewer','Spiral inductor calculator','Layout viewer *']])
assert.deepEqual(levels.flow,[true,['Spiral inductor *','Multiplier on IHP','SRAM cell concepts']])
assert.deepEqual(levels.tools,['Circuit simulator','Digital circuits','Transistor explorer','S-parameter viewer','Spiral inductor calculator','Layout viewer'])
assert.deepEqual(levels.rf,['Heartbeat radar | Reads breathing and heartbeat without contact. Six blocks, from the oscillator to the converter, and 100 simulated people.','LNA | Low-noise amplifier | Minimize noise figure · ihp-sg13g2','Spiral inductor | A spiral inductor from the IHP kit, solved with openEMS and Palace at 5.8 GHz.',
  'Multiplier on IHP | The 16-bit multiplier placed and routed on the IHP process.','SRAM cell concepts | Planar, FinFET, GAA and CFET concepts for a 6T SRAM cell, side by side.'])
assert.deepEqual(levels.favorites,['★ Beta | 2 designs | RF & Microwave'])
assert.deepEqual(levels.places,[true,'#new','Beta'])
// Carry the checked device and its bias through to both simulator examples.
const [common,pairDevice]=JSON.parse(vm.runInContext(`(()=>{
  const request={kit:'ihp-sg13g2',model:'sg13_hv_pmos',corner:'sf',temp:65,vds:1.5,vsb:0.2}
  const size={part:'sg13_hv_pmos w=20u l=0.5u ng=4',predicted:{vgs:-0.8,id:0.0001},simulated:{id:0.00011}}
  return JSON.stringify([false,true].map(p=>deviceCircuit(request,size,p)))
})()`,page))
assert.equal(common.corner,'sf')
assert.equal(common.temp,'65')
assert.match(common.text,/Vbody b 0 0.2/)
assert.match(common.text,/Vin in 0 dc -0.8 ac 1/)
assert.match(common.text,/X1 out in 0 b sg13_hv_pmos w=20u l=0.5u ng=4/)
assert.equal(pairDevice.text.split('sg13_hv_pmos').length,3)
assert.match(pairDevice.text,/Itail tail 0 -0.00022/)
assert.deepEqual(pairDevice.probes,['outn','outp'])
// The original byte-bus recipe would process the same CRC byte during every read.
page.originalFiles=Object.fromEntries(['crc32','popcount32','mul16'].map(name=>{
  const file=new URL('../tasks/digital/'+name+'/design/'+name+'.v',root)
  return [name,createHash('sha256').update(readFileSync(file)).digest('hex')]
}))
page.baselineCrc=page.originalFiles.crc32
const busTips=JSON.parse(vm.runInContext(`(()=>{
  const design={task:'crc32',mode:'bus',pads:[],in_bytes:2,out_bytes:4,sources:{'crc32.v':baselineCrc}}
  const show=props=>fabPads({...design,...props}).all().map(e=>e.textContent).filter(Boolean).join(' ')
  return JSON.stringify([show({}),show({sources:{'crc32.v':'altered'}}),show({mode:'direct'})])
})()`,page))
assert.match(busTips[0],/go applies all previously stored bytes/)
assert.match(busTips[0],/keep go high and set we low/)
assert.match(busTips[0],/B7 EF DC 83/)
assert.match(busTips[1],/repeat a transaction every clock/)
assert.doesNotMatch(busTips[1],/B7 EF DC 83/)
assert.doesNotMatch(busTips[2],/byte|Spare pads are held low/)
const offered=JSON.parse(vm.runInContext(`(()=>{
  const cases=[]
  for(const kind of ['shuttle','die'])for(const [task,sha] of Object.entries(originalFiles)){
    for(const process of ['sky130A','ihp-sg13g2','gf180mcuD']){
      const result={task,process,passed:true,clock_reference:'clk_PAD',sources:{[task+'.v']:sha},image_id:'sha256:'+'1'.repeat(64),package_review:{routed_clocks:4000}}
      const data={result,package:'/local/handoff.zip',package_sha256:'2'.repeat(64)}
      if(fabEvidence(kind,data).all().some(e=>e.textContent.includes('--example')))cases.push([kind,task,process])
      if(fabPinExample(kind,{...result,sources:{...result.sources,'changed.v':sha}}))throw Error('extra file')
    }
  }
  return JSON.stringify(cases)
})()`,page))
assert.deepEqual(offered,[
  ['shuttle','crc32','sky130A'],['shuttle','popcount32','ihp-sg13g2'],['shuttle','popcount32','gf180mcuD'],
  ['shuttle','mul16','sky130A'],['die','popcount32','gf180mcuD'],['die','mul16','gf180mcuD']
])
// A die that fails only on setup timing says so, and by how much.
const nearly=JSON.parse(vm.runInContext(`(()=>{
  const check=(metric,ok)=>({label:metric,metric,value:ok?0:3,ok})
  const die=(slack,other)=>({checks:[check('magic__drc_error__count',other),check('timing__setup_vio__count',slack>=0)],passed:slack>=0&&other,
    setup_slack_ns:slack,hold_slack_ns:.8,clock_ns:40,clock_reference:'clk_PAD',slot:'0p5x0p5',die_um:[1936,2531],process:'gf180mcuD',pads:[],duration_s:900,wrapper_checks:4000})
  const says=r=>{const out=el('section');fabResults.die(out,r);return out.all().filter(e=>e.textContent.startsWith('Only setup timing fails')).map(e=>e.textContent)}
  const text=r=>{const out=el('section');fabResults.die(out,r);return out.all().map(e=>e.textContent).join(' ')}
  const old=text({...die(2,true),clock_reference:undefined})
  const now=text(die(2,true))
  return JSON.stringify([says(die(-.5951,true)),says(die(-.5951,false)),says(die(2,true)),
    says({...die(-.5951,true),notes:[{value:1}]}),old.includes('Rebuild the die'),old.includes('physical checks passed'),
    old.includes('2.00 / 0.80'),now.includes('clock pad delay at clk_PAD'),now.includes('2.00 / 0.80')])
})()`,page))
assert.deepEqual(nearly,[['Only setup timing fails, by 0.60 ns at a 40 ns clock. Every other check passes.'],[],[],[],true,false,false,true,true])
// A layout whose package was not confirmed keeps its measurements and warnings, says why, and offers no file or approval.
const checkedLimits=JSON.parse(vm.runInContext(`(()=>{
  const seen={package_review:{largest_excess:{
    cap:{pin:'clkbuf_0_clk/Z',value:.222952,limit:.2,corners:['max_ss']},
    fanout:{pin:'clkbuf_0_clk/Z',value:16,limit:10,corners:['min_ff']}
  }}}
  const values=fabLimits(seen).all().map(e=>String(e.textContent||''))
  return JSON.stringify([fabLimits({notes:[]}),fabHasWarnings({notes:[{value:1}]}),fabHasWarnings(seen),
    ...['Electrical limits exceeded','Load capacitance','clkbuf_0_clk/Z','16 / 10','0.223 pF / 0.200 pF','min_ff','max_ss'].map(t=>values.includes(t))])
})()`,page))
assert.deepEqual(checkedLimits,[null,true,true,true,true,true,true,true,true,true])
const timingPads=JSON.parse(vm.runInContext(`(()=>{
  const r={package_review:{unconstrained_endpoints:['input_PAD[0]','clk_PAD'],missing_input_delays:['clk_PAD'],
    unannotated_drivers:12,unannotated_after_filtering:0}}
  const text=fabTimingCoverage(r).all().map(e=>String(e.textContent||''))
  return JSON.stringify([fabTimingCoverage({}),fabLimits(r),fabCaution(r),fabCaution({}),
    ...['Timing excludes some pads','Unannotated drivers','12','After filtering','0','input_PAD[0], clk_PAD'].map(x=>text.includes(x))])
})()`,page))
assert.deepEqual(timingPads,[null,null,true,false,true,true,true,true,true,true])
const unconfirmed=JSON.parse(vm.runInContext(`(()=>{
  const result={task:'mul16',passed:false,checks:[{label:'Setup violations',metric:'timing__setup_vio__count',value:0,ok:true}],precheck:[],
    notes:[{label:'Maximum fanout warnings',metric:'design__max_fanout_violation__count',value:7}],outputs_still:['count[5]'],outputs_moved:4,
    setup_slack_ns:1.5,hold_slack_ns:.1,clock_ns:40,clock_reference:'clk_PAD',slot:'0p5x0p5',die_um:[1936,2531],tiles:'1x1',tile_um:[161,111.52],top:'tt_um_demo',
    process:'sky130A',pads:[],duration_s:2400,wrapper_checks:4000,replay_vectors:200,replay_passed:true,cells:42,
    gds:'/runs/x.gds',project:'/runs/project',log:'/runs/log.txt'}
  // The server already leaves these out. The page must not show them even if one arrives.
  const extra={advice:'Submit it.',package:'/runs/handoff.zip',package_sha256:'a'.repeat(64),image:'/fab/die/mul16/0123456789ab.png'}
  const show=(kind,check)=>{
    const out=el('section')
    fabDone(out,kind,{state:'done',outdated:false,options:{},result,...extra,package_check:check},null,()=>{})
    const all=out.all(),says=all.map(e=>String(e.textContent||'')),has=t=>says.some(s=>s.includes(t))
    return {title:has('The package check failed, so this result is not approved'),reason:has(check.reason||'The package checker gave no usable answer.'),
      measured:has('wrapper and physical checks passed · 1 of 1 checks pass'),still:has('count[5]'),fanout:has('Maximum fanout warnings'),log:has('/runs/log.txt'),
      again:has('will probably be refused again'),unjudged:has('The package itself was not judged.'),
      ok:all.some(e=>/verdict ok/.test(e.className||'')),
      offered:['Submit it.','/runs/handoff.zip','/runs/x.gds','/runs/project','Verify this package offline'].filter(has),picture:all.some(e=>e.tagName==='img')}
  }
  return JSON.stringify(['die','shuttle'].flatMap(kind=>[show(kind,{status:'refused',reason:'The powered netlist is malformed.'}),
    show(kind,{status:'timeout',reason:'The package check did not finish within 3 minutes.'}),show(kind,{})]))
})()`,page))
for(const [i,seen] of unconfirmed.entries())assert.deepEqual(seen,{title:true,reason:true,measured:true,still:true,fanout:true,log:true,
  again:i%3===0,unjudged:i%3!==0,ok:false,offered:[],picture:false})
// Numbers read as Spanish writes them. Versions, names and formulas in code keep their point.
const numbers=JSON.parse(vm.runInContext(`(()=>{
  language='es'
  const out=['20.46 dB','−7.8673 dB','v0.2.0b12','Opus 5.5','de 0.1 a 10 Hz','Se probaron 12.345 celdas en la búsqueda','9.925 GHz','KLayout 0.30','0.2.0'].map(written)
  out.push(grouped(1234567))
  language='en'
  return JSON.stringify([...out,written('20.46 dB'),grouped(1234567)])
})()`,page))
assert.deepEqual(numbers,['20,46 dB','−7,8673 dB','v0.2.0b12','Opus 5.5','de 0,1 a 10 Hz','Se probaron 12.345 celdas en la búsqueda','9,925 GHz','KLayout 0.30','0.2.0','1\u202f234\u202f567','20.46 dB','1,234,567'])
// After a full test, the plan names the next step: a block with a test, or a frequency with more of them.
const steps=JSON.parse(vm.runInContext(`(()=>{
  const view=(source,here,more=[])=>({specs:[{key:'ghz',value:24}],blocks:[{key:'lna',name:'Low-noise amplifier',bench:'lna24',source},...more],bands:[{ghz:5.8,tests:['lna','pa']},{ghz:24,tests:here}]})
  return JSON.stringify([planNext(view(null,['lna'])),planNext(view({},['lna'])),planNext(view({},['lna','pa'],[{key:'pa',name:'Power amplifier',bench:'',source:null}])),planNext(view({},['lna','pa']))])
})()`,page))
assert.equal(steps[0].key,'lna')
assert.match(steps[1].text,/5\.8 GHz: 2 there, 1 here/)
assert.match(steps[2].text,/stay at their limits/)
// With every block measured, nothing is left at a limit.
assert.match(steps[3].text,/Every block of this plan is measured on transistors/)
// A test that a perfect receiver also fails points at the person, before any block.
const body=JSON.parse(vm.runInContext(`(()=>{
  const view=ideal=>({specs:[{key:'ghz',value:5.8},{key:'lung_mm',value:6},{key:'heart_mm',value:.3}],blocks:[{key:'lna',name:'Low-noise amplifier',bench:'lna',source:null}],bands:[{ghz:5.8,tests:['lna']}],test:{ideal:{people:100,pulse_right:ideal}}})
  return JSON.stringify([planNext(view(66)),planNext(view(93))])
})()`,page))
assert.match(body[0].text,/still misses 34 of 100 people.*20 times more than the heart/)
assert.equal(body[0].key,undefined)
assert.equal(body[1].key,'lna')
// Spanish: both engines read the same cases, and English shows the page untouched.
const cases=JSON.parse(readFileSync(new URL('i18n-cases.json',import.meta.url),'utf8'))
page.table=cases.phrases
vm.runInContext('loadPhrases(table)',page)
for(const [text,expected] of cases.cases){
  page.caseText=text
  assert.equal(vm.runInContext('phrase(caseText)',page),expected,text)
}
assert.equal(vm.runInContext("language+say('Runs')",page),'enRuns')
assert.equal(document.getElementById('language').textContent,'Español')
assert.equal(typeof document.getElementById('language').onclick,'function')
// The real phrase file covers what the page builds, and the glossary search reads Spanish words too.
page.table=JSON.parse(readFileSync(new URL('locale/es.json',root),'utf8'))
const spanish=JSON.parse(vm.runInContext(`
  loadPhrases(table)
  language='es'
  const found=guideWords('reglas')[1].children.filter(e=>e.tagName==='dt').map(e=>e.textContent)
  const out=[say('Switch account'),say('✓ Added to your references'),say('Runs · Kept'),say('ota_gain_db'),found.includes('DRC'),
    silicoUntranslated().includes('ota_gain_db'),phrase('Request · Maximize gain with a wider input pair and keep the phase margin above sixty degrees')]
  language='en'
  JSON.stringify(out)
`,page))
// Nothing on the way of someone without an account stays in English: the setup check, the recording and the stopped runs.
const journey=JSON.parse(await vm.runInContext(`(async()=>{
  const keep=[api,state,task,project,recorded]
  state={version:'9',tasks:{mul16:{objective:{metric:'adp',direction:'minimize'},constraints:[]}},layouts:['mul16']};project='';task='mul16'
  const left=new Set(),shown=text=>String(text||'').trim()
  language='es'
  const look=host=>{
    const walk=e=>{
      if(['pre','code','textarea'].includes(e.tagName))return
      for(const t of [e.textContent,e.title,e.ariaLabel,e['aria-label'],e.placeholder].map(shown))if(/[A-Za-z]{3,}/.test(t)&&phrase(t)===null)left.add(t)
      e.children.forEach(c=>c?.children&&walk(c))
    }
    walk(host)
  }
  const sample=${JSON.stringify(bundled)}
  api=async op=>op==='doctor'?[['Docker',false,'Start Docker and check access.']]:''
  await guide('mul16');look($('body'))
  openGuide('start');look($('body'))
  for(const label of ['Tool image ID','Package SHA-256','Cell library','Checked package','Project folder',
    'Unconstrained endpoints','Process kit revision','Ports without input delay','Layout file','Source SHA-256']){
    const path=fabPath(label,'a/b/1.23.log')
    look(path)
    if(path.children.at(-1).tagName!=='code'||path.children.at(-1).textContent!=='a/b/1.23.log')left.add(label)
  }
  for(const extra of [{},{recorded:false,checkpoint:'Verified'},{recorded:false,interrupted:true,checkpoint:'No checkpoint'},{recorded:false,checkpoint:'No checkpoint'},{recorded:false,checkpoint:'Context mismatch'},{recorded:false,running:true,log:''}]){
    const c=el('section'),job={...sample,id:'20261230-120000-abc',...extra}
    monitor(c,job,false,'score');look(c)
    for(const text of [runNews(job)])if(phrase(text)===null)left.add(text)
  }
  language='en'
  ;[api,state,task,project,recorded]=keep
  return JSON.stringify([...left])
})()`,page))
assert.deepEqual(journey.filter(text=>text!=='Docker'),[])
assert.deepEqual(spanish,['Cambiar de cuenta','✓ Añadido a tus referencias','Ejecuciones · Conservado','ota_gain_db',true,true,
  'Petición · Maximize gain with a wider input pair and keep the phase margin above sixty degrees'])

// A finished run says what it amounts to and what follows: the missed limit, how close any trial came, and the next step.
const verdicts=JSON.parse(vm.runInContext(`(()=>{
  task='lna'
  state={layouts:['mul16','ota','lna'],rf:{lna:{family:'lna'}},tasks:{lna:{objective:{metric:'nf_db',direction:'minimize'},metrics:{s21_db:'gain (dB)',pdc_mw:'DC power (mW)',nf_db:'noise figure (dB)'}}}}
  const objective={metric:'nf_db',direction:'minimize'}
  const job={running:false,checkpoint:'Verified',selection:{agents:'claude',iters:4}}
  const miss=(gain,power)=>[...(gain<15?['s21_db='+gain+' violates min 15']:[]),...(power>2?['pdc_mw='+power+' violates max 2.0']:[])]
  const trial=(status,gain,power)=>({status,agent:'claude',score:1.5,passed:!miss(gain,power).length,failed:miss(gain,power),metrics:{s21_db:gain,pdc_mw:power,nf_db:1.5}})
  // Invented values relative to the limit keep this verdict test independent of real circuit measurements.
  const targetGain=15,low=targetGain-5,short=targetGain-1.25
  const stuckRows=[{...trial('baseline',low,1.8),agent:'-'},trial('keep',short,1.9),trial('discard',targetGain-2,1.7),{status:'noop',agent:'claude',passed:false,failed:[],metrics:{}}]
  const stuck=runVerdict(job,stuckRows,stuckRows[0],stuckRows[1],objective,'lna')
  const tradeRows=[{...trial('baseline',low,1.8),agent:'-'},trial('keep',14.9,1.9),trial('discard',15.4,2.6)]
  const trade=runVerdict(job,tradeRows,tradeRows[0],tradeRows[1],objective,'lna')
  const passRows=[{...trial('baseline',15.2,1.9),agent:'-',score:2},{...trial('keep',15.6,1.8),score:1.6}]
  const pass=runVerdict(job,passRows,passRows[0],passRows[1],objective,'lna')
  const layout=runVerdict({...job,selection:{agents:'local-check'}},[passRows[0]],passRows[0],passRows[0],objective,'ota')
  const box=verdictBox(stuck,{...job,id:'one'},false)
  return JSON.stringify({stuck,trade,pass,layout,running:runVerdict({...job,running:true},stuckRows,stuckRows[0],stuckRows[1],objective,'lna'),
    buttons:box.all().filter(e=>e.tagName==='button').map(e=>e.textContent),busy:verdictBox(stuck,{...job,id:'one'},true).all().filter(e=>e.tagName==='button').length})
})()`,page))
assert.equal(verdicts.stuck.title,'No trial met every limit')
assert.deepEqual(verdicts.stuck.stuck,['Forward gain'])
assert.ok(verdicts.stuck.lines[0].startsWith('Forward gain: 13.75 dB · limit ≥ 15 dB · short by 1.25 dB'),verdicts.stuck.lines[0])
assert.ok(verdicts.stuck.lines.includes('Trials: 3 · Kept: 1 · Discarded: 1 · No change: 1'),verdicts.stuck.lines.join('|'))
assert.ok(verdicts.stuck.lines.some(l=>l.startsWith('No change: ')))
assert.ok(/no trial met Forward gain/.test(verdicts.stuck.next))
assert.deepEqual(verdicts.buttons,['Open Limits','Review & resume'])
assert.equal(verdicts.busy,0)
assert.equal(verdicts.trade.stage,'tradeoff')
assert.ok(verdicts.trade.lines[0].endsWith('trial 2 met it and missed others'),verdicts.trade.lines[0])
assert.ok(/never all at once/.test(verdicts.trade.next))
assert.equal(verdicts.pass.stage,'rf')
assert.ok(verdicts.pass.lines[0].startsWith('Noise figure: 2 → 1.6 dB · 20.0% better'),verdicts.pass.lines[0])
assert.ok(/no layout step yet/.test(verdicts.pass.next))
assert.equal(verdicts.layout.title,'The starting design passes every limit')
assert.equal(verdicts.layout.stage,'layout')
assert.equal(verdicts.running,null)

// Invented points exercise signs, rounding and the strongest input for each missed limit.
const lnaSearch={bench:'lna',search:{
  budget:48,tested:48,stopped:false,
  verdict:{state:'never',points:54,passed:0,limits:[
    {metric:'s21_db',bound:'min',limit:15,best:12.25,met:0},
    {metric:'s11_db',bound:'max',limit:-10,best:-15,met:40},
    {metric:'s22_db',bound:'max',limit:-10,best:-9.7534,met:0},
    {metric:'mu',bound:'min',limit:1,best:2,met:54}]},
  best:{failed:['s21_db=12.25 violates min 15','s22_db=-9.7534 violates max -10']},
  moves:[
    ['gate',2,.1,.1,.2],['source',.4,.02,-.1,.3],['drain',4,.2,.1,-.2],
    ['input_w',110,5.5,.1,-.1],['cascode_w',120,6,.1,.1],
    ['bias_l',20,1,-.25,-.2],['out_c',10,.5,.1,1.5]
  ].flatMap(([key,from,step,gain,match])=>[-1,1].map(sign=>({
    key,from,to:from+sign*step,delta:{s21_db:sign*gain,s22_db:sign*match,mu:.0001}
  })))
}}
const finding=JSON.parse(vm.runInContext(`(()=>{
  task='lna'
  state={tasks:{lna:{objective:{metric:'nf_db',direction:'minimize'}}},assistant_params:{lna:[['gate','XLg (nH)'],['source','XLs (nH)'],['drain','XLd (nH)'],['input_w','XM1 width (µm)'],['cascode_w','XM2 width (µm)'],['bias_l','XRB length (µm)'],['out_c','XCo side (µm)']]}}
  const report=${JSON.stringify(lnaSearch)}
  const found=searchFinding(report)
  const note=searchNote(report)
  const passing=searchFinding({bench:'lna',search:{tested:5,verdict:{state:'pass',points:9,passed:2,limits:[{metric:'s21_db',bound:'min',limit:15,best:16,met:2}]},moves:[]}})
  const conflict=searchFinding({bench:'lna',search:{tested:5,verdict:{state:'conflict',points:9,passed:0,limits:[{metric:'s21_db',bound:'min',limit:15,best:16,met:2},{metric:'pdc_mw',bound:'max',limit:2,best:1.5,met:4}]},moves:[]}})
  return JSON.stringify({found,passing,conflict,none:searchFinding({bench:'lna'}),rows:note.all().filter(e=>e.tagName==='tr').length,
    marks:note.all().filter(e=>e.tagName==='td'&&e.className).map(e=>e.className)})
})()`,page))
assert.equal(finding.found.title,'No tested point reached Forward gain, Output match')
assert.equal(finding.found.lines[0],'54 points tested on this setup · 48 new in this search')
assert.deepEqual(finding.found.limits.map(l=>l.name),['Forward gain','Output match'])
assert.equal(finding.found.limits[0].need,'≥ 15 dB')
assert.equal(finding.found.limits[0].text,'best 12.25 dB · short by 2.75 dB')
assert.equal(finding.found.limits[1].need,'≤ −10 dB')
assert.equal(finding.found.limits[1].text,'best −9.753 dB · short by 0.247 dB')
assert.ok(!finding.found.columns.some(c=>c.startsWith('Stability')),finding.found.columns.join())
assert.ok(finding.found.lines.some(l=>/^Strongest input for Forward gain: XRB length \(µm\) · \+0\.25 dB for a step of −1$/.test(l)),finding.found.lines.join('|'))
assert.ok(finding.found.lines.some(l=>/^Strongest input for Output match: XCo side \(µm\) · −1\.5 dB for a step of −0\.5$/.test(l)),finding.found.lines.join('|'))
assert.equal(finding.found.cells.length,7)
assert.equal(finding.rows,8)
assert.ok(finding.marks.includes('raise')&&finding.marks.includes('lower'))
assert.equal(finding.passing.title,'2 tested points meet every limit')
assert.deepEqual(finding.passing.limits,[])
assert.equal(finding.conflict.title,'Every limit was met, but never all at once')
assert.equal(finding.conflict.limits[1].text,'met by 4 of 9 points')
assert.equal(finding.none,null)

// All three RF follow-ups receive the selected limits, even when reading a cache.
const followUps=JSON.parse(await vm.runInContext(`(async()=>{
  const calls=[],old=[api,task,limits,priority,em,state]
  try{
    api=async(op,args)=>{calls.push([op,args.settings]);return null}
    task='lna';limits=[{metric:'nf_db',bound:'max',value:0.1}];priority='s21_db';em=false
    state={tasks:{lna:{}}}
    const report={id:'a',bench:task,stage:'Complete',options:[{source:'x',test:{passed:false}}]}
    devicePanel(report,0)
    referencePanel(report,0)
    optionChips(report,0)
    await Promise.resolve()
    return JSON.stringify(calls)
  }finally{[api,task,limits,priority,em,state]=old}
})()`,page))
assert.deepEqual(followUps.map(([op])=>op),['assistant-device','assistant-reference','assistant-chips'])
for(const [,settings] of followUps)assert.deepEqual(settings,{limits:[{metric:'nf_db',bound:'max',value:0.1}],priority:'s21_db',em:false})

// Synthetic sweep. Keep extra digits to test the precision of the labels.
const lnaDevice={device:"XM1",width:100,length:0.13,vds:0.6,supply:1.2,limit_ma:2.0256,drawn_ma:1.2345,
  model:"Synthetic device",
  own:[0.4567,1.2345,12.345,10,12.345,100,19.65],
  table:[{width:50,row:[0.5987,2.0256,18.234,9.001,40.512,110,26.38]},
         {width:75,row:[0.57,2.0256,20,10,27,120,25]},
         {width:100,row:[0.55,2.0256,22,11,20,140,24]},
         {width:150,row:[0.52,2.0256,24,12,13,170,22]},
         {width:200,row:[0.48,2.0256,26,13,10,200,20]}]}
const deviceText=JSON.parse(vm.runInContext(`JSON.stringify([deviceFacts(${JSON.stringify(lnaDevice)}),deviceFacts({...${JSON.stringify(lnaDevice)},own:null,table:[],limit_ma:null})])`,page))
assert.equal(deviceText[0].lines[0],'XM1 · width: 100 µm · length: 0.13 µm · drain: 0.6 V')
assert.equal(deviceText[0].lines[1],'At the 1.23 mA this option draws: gm 12.3 mS · gm/Id 10 1/V · 12.3 µA/µm · fT 19.6 GHz · gate: 0.457 V')
assert.ok(deviceText[0].lines[2].startsWith('fT is 3.4 times the 5.8 GHz band.'),deviceText[0].lines[2])
assert.equal(deviceText[0].caption,'Whole circuit at 1.2 V · 2.03 mA maximum. This is an upper bound for XM1.')
assert.deepEqual(deviceText[0].rows.map(r=>r[0]),['50','75','100','150','200'])
assert.deepEqual(deviceText[0].rows[0],['50','0.599','18.2','9','40.5','26.4'])
assert.equal(deviceText[1].lines.length,2)
assert.equal(deviceText[1].caption,'')

// A stuck option beside a synthetic reference, and the words on an option that misses limits.
const beside=JSON.parse(vm.runInContext(`(()=>{
  state={...state,tasks:{lna:{domain:'rf',objective:{metric:'nf_db'},constraints:[],metrics:{}}}}
  const failed=['s21_db=12.345678 violates min 15','s22_db=-7.654321 violates max -10']
  return JSON.stringify({words:referenceWords({goal:{metric:'nf_db',mine:3.1416,theirs:2.7183},
      limits:[{metric:'s21_db',bound:'min',limit:15,mine:12.346,theirs:18.765}],
      rows:[{part:'XLg',mine:'2.1 nH',theirs:'3.12 nH',reach:true,moved:false},{part:'XRG',mine:'0.5 µm / 8 µm',theirs:'',reach:false,moved:true}]}),
    lines:missLines([...failed,'The simulator stopped']),names:missNames(failed),other:missNames(['The simulator stopped']),
    lead:[leadReading('lna',{illegal_lines:0,s21_db:13.7,nf_db:2.5}),leadReading('lna',{illegal_lines:0,s21_db:13.7}),leadReading('',{illegal_lines:0})]})
})()`,page))
assert.deepEqual(beside.words.limits,[['Forward gain · limit ≥ 15 dB','12.346 dB','18.765 dB']])
assert.deepEqual(beside.words.goal,['Noise figure','3.1416 dB','2.7183 dB'])
assert.deepEqual(beside.words.out,['XRG'])
assert.deepEqual(beside.words.rows[1],['XRG','0.5 µm / 8 µm','none','Edit the source · connected differently'])
assert.deepEqual(beside.lines,['Forward gain: 12.346 dB · limit ≥ 15 dB','Output match: -7.6543 dB · limit ≤ -10 dB','The simulator stopped'])
assert.equal(beside.names,'Misses: Forward gain, Output match')
assert.equal(beside.other,'Checks failed')
assert.deepEqual(beside.lead,['nf_db','s21_db','illegal_lines'])

// The strip that says where a design stands: what is done, what comes next and where RF designs end.
const stand=JSON.parse(vm.runInContext(`JSON.stringify([
  standingText([{key:'request',state:'done',count:11},{key:'simulated',state:'done',count:59},{key:'limits',state:'next',count:0},{key:'layout',state:'none',count:0},{key:'checked',state:'none',count:0}],true),
  standingText([{key:'request',state:'done',count:1},{key:'simulated',state:'done',count:4},{key:'limits',state:'done',count:2},{key:'layout',state:'next',count:0},{key:'checked',state:'todo',count:0}],false),
  standingText([{key:'request',state:'done',count:1},{key:'simulated',state:'done',count:4},{key:'limits',state:'done',count:2},{key:'layout',state:'none',count:0},{key:'checked',state:'none',count:0}],true),
  standingText([{key:'limits',state:'done',count:2},{key:'layout',state:'next',count:0,building:true,tried:1},{key:'checked',state:'todo',count:0}],false),
  standingText([{key:'limits',state:'done',count:2},{key:'layout',state:'next',count:0,building:false,tried:1},{key:'checked',state:'todo',count:0}],false),
  standingText([{key:'request',state:'next',count:0},{key:'simulated',state:'todo',count:0},{key:'limits',state:'todo',count:0}],false),
  standingText([{key:'request',state:'done',count:8},{key:'simulated',state:'done',count:10},{key:'limits',state:'none',count:0},{key:'layout',state:'none',count:0},{key:'checked',state:'none',count:0}],false)])`,page))
assert.equal(stand[0].note,'59 points were tested and none meets every limit.')
assert.equal(stand[0].go,'Runs')
assert.deepEqual(stand[0].items.map(i=>i.detail),['11 requests','59 tests','','not available for RF designs yet','not available for RF designs yet'])
assert.equal(stand[1].note,'A tested point meets every limit. The layout has not been built.')
// One request is said in the singular, and the count of tests says what it covers.
assert.equal(stand[1].items[0].detail,'1 request')
assert.match(stand[1].items[1].hint,/over all its requests and runs/)
assert.equal(stand[1].go,'Layout')
assert.equal(stand[2].note,'This design meets its limits. RF designs end here for now, as a checked netlist.')
assert.equal(stand[3].note,'The layout is being built now.')
assert.equal(stand[4].note,'A layout was started, but it did not finish. Its page says why.')
assert.equal(stand[5].note,'Nothing has been asked or run for this design yet.')
assert.equal(stand[6].note,'10 points were tested. This test draws curves and has no limits, so you judge the result.')
assert.deepEqual(stand[6].items.map(i=>i.detail),['8 requests','10 tests','this test has no limits','not available for this design yet','not available for this design yet'])

// Spiral inductor: the modified Wheeler expression, the track it takes, and the coil that gives a wanted value.
const coils=JSON.parse(vm.runInContext(`JSON.stringify([
  spiral({shape:'square',turns:3,outer:200,width:10,spacing:2,sheet:10,ghz:5.8}),
  spiral({shape:'octagonal',turns:3,outer:200,width:10,spacing:2}),
  spiral({shape:'square',turns:9,outer:200,width:10,spacing:2}),
  spiralFor(2,{shape:'octagonal',turns:2,width:10,spacing:2,sheet:10,ghz:5.8}),
  spiralFor(500,{shape:'octagonal',turns:1,width:10,spacing:2})])`,page))
// 200 µm square, three 10 µm turns 2 µm apart: inner 132 µm, mean 166 µm, fill 68/332.
assert.equal(coils[0].inner,132)
assert.ok(Math.abs(coils[0].nh-2.34*4e-7*Math.PI*9*166e-6/(1+2.75*68/332)*1e9)<1e-9&&Math.abs(coils[0].nh-2.811)<.01)
assert.ok(Math.abs(coils[0].length-3*4*166)<1e-9&&Math.abs(coils[0].ohms-1.992)<1e-9)
assert.ok(Math.abs(coils[0].q-2*Math.PI*5.8*coils[0].nh/1.992)<1e-9)
// The same coil with eight sides has less inductance and no Q without a sheet resistance.
assert.ok(coils[1].nh<coils[0].nh&&coils[1].q===null)
// Nine turns do not fit in 200 µm.
assert.equal(coils[2],null)
assert.ok(Math.abs(coils[3].nh-2)<1e-6&&coils[3].outer>100&&coils[3].outer<400&&coils[3].inner>0)
assert.equal(coils[4],null)
// Synthetic two-port. This row exercises the extra columns and impedance conversion.
const wideRow=[...lnaDevice.own,0.4321,42,10.22,0.15,0.5,0.5]
const wideDevice={...lnaDevice,ghz:5.8,own:wideRow,curve:[wideRow],table:lnaDevice.table.map(r=>({width:r.width,row:[...r.row,0.3,40,10,0.2,0.7,0.5]}))}
const wideText=JSON.parse(vm.runInContext(`JSON.stringify(deviceFacts(${JSON.stringify(wideDevice)}))`,page))
assert.equal(wideText.lines[3],'At 5.8 GHz and that current: lowest noise figure: 0.432 dB · most gain: 10.2 dB')
// Γ = 0.5 + j0.5 in 50 Ω is 50 + j100 Ω.
assert.equal(wideText.lines[4],'Source impedance for the lowest noise: 50 + j100 Ω')
assert.equal(wideText.lines.length,6)
assert.deepEqual(wideText.rows[0],['50','0.599','18.2','9','40.5','26.4','0.3','10'])
// A sweep kept before noise and gain existed keeps its six columns and three lines.
assert.equal(deviceText[0].rows[0].length,6)
assert.equal(deviceText[0].lines.length,3)
// Marker flags closer than their width step down a row. A marker outside the view takes no room.
assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify([rfFlagRows([100,110,200,105]),rfFlagRows([100,null,110]),rfFlagRows([]),rfFlagRows([10,60,110])])',page)),[[0,2,0,1],[0,0,1],[],[0,0,0]])
// What a missed limit could reach with every other limit met, when the search recorded it.
const reach=JSON.parse(vm.runInContext(`JSON.stringify((()=>{
  const limits=extra=>[{metric:'s21_db',bound:'min',limit:15,best:13.83,met:0,...extra}]
  const text=extra=>searchFinding({bench:'lna',search:{tested:24,verdict:{state:'never',points:30,passed:0,limits:limits(extra)},moves:[]}}).limits[0].text
  return [text({}),text({best_with_every_other_limit_met:13.68}),text({best_with_every_other_limit_met:null})]
})())`,page))
assert.deepEqual(reach,['best 13.83 dB · short by 1.17 dB','best 13.83 dB · short by 1.17 dB · with every other limit met: 13.68 dB','best 13.83 dB · short by 1.17 dB · no point met the other limits at once'])
// A saved citation with a DOI and no abstract can be looked up. Anything else cannot.
const cite='A paper\nA. Author · Journal · 2020\nhttps://doi.org/10.1109/JSSC.2020.123%2F4\n\nCitation only. Full text has not been reviewed.\n'
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify([citationDoi('References/A paper.md',${JSON.stringify(cite)}),citationDoi('Notes/A paper.md',${JSON.stringify(cite)}),citationDoi('References/A paper.md',${JSON.stringify(cite.replace('Citation only. Full text has not been reviewed.','Crossref abstract\nText'))}),citationDoi('References/x.md',${JSON.stringify('No link\n\nCitation only. Full text has not been reviewed.')})])`,page)),['10.1109/JSSC.2020.123/4',null,null,null])
// A die says which design it was built from: the Source tab, or the design a run kept.
const builtFrom=JSON.parse(vm.runInContext(`(()=>{
  const result={checks:[{label:'DRC',metric:'magic__drc_error__count',value:0,ok:true}],passed:true,duration_s:960,clock_ns:40,setup_slack_ns:9,hold_slack_ns:.3,process:'gf180mcuD',die_um:[1936,2531],slot:'0p5x0p5',mode:'bus',in_bytes:4,out_bytes:4,wrapper_checks:4000,cells:1,pad_cells:1,core_utilization:.4}
  const facts=data=>{const out=document.createElement('div');fabResults.die(out,result,data);const cells=out.all().find(e=>e.className==='tradeoff').all().filter(e=>['small','b'].includes(String(e.tagName).toLowerCase()));return cells[0].textContent+' = '+cells[1].textContent}
  return JSON.stringify([facts({options:{}}),facts({options:{checkpoint:'20010101-000000-aaaaaa'}}),facts(undefined)])
})()`,page))
assert.deepEqual(builtFrom,['Design = Source tab','Design = Kept by run 20010101-000000-aaaaaa','Design = Source tab'])
// A progress bar goes by earlier runs, then by counted steps, and never claims to be finished.
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify([workShare(30,60),workShare(90,60),workShare(5,null,[{done:3,total:12}]),workShare(5,null,[]),clockText(65),clockText(3700)])`,page)),[.5,.97,.25,null,'1:05','1:01:40'])
// The chips of an RF design: how a corner, a driver and a spread read.
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify([cornerName('mos_ss_-40'),cornerName('mos_tt_125_rx'),cornerName('other'),
  chipDriver({transistors:1,resistors:.1,capacitors:.2}),chipDriver({transistors:1,resistors:1,capacitors:0}),chipDriver({}),
  chipSpread({metric:'s11_db',mean:-17.71,sd:1.93}),chipSpread({metric:'pdc_mw',mean:1.7812,sd:.1653})])`,page)),
  ['slow transistors · −40 °C','typical transistors · 125 °C · receive','other','Moved mostly by the transistors','Moved by the transistors and the resistors','','−17.7 ± 1.9 dB','1.78 ± 0.17 mW'])
const chips=JSON.parse(vm.runInContext(`JSON.stringify(chipFacts({chips:200,simulated:199,passed:177,interval:[.834,.923],metrics:[
  {metric:'s21_db',failed:0,mean:17,sd:.6},{metric:'mu',failed:0,mean:1,sd:1e-6},{metric:'pdc_mw',failed:23,mean:1.8,sd:.2}]}))`,page))
assert.deepEqual([chips.title,chips.range,chips.worst,chips.missing,chips.shown.length],['177 of 200 chips meet every limit','With this many simulated chips, the true share is likely 83–92%. Real silicon can differ.','pdc_mw',1,2])
// A system plan marks only what is true: tested blocks, a full test on the current numbers, and no layout.
const plan={blocks:[{name:'LNA',bench:'lna',source:{example:true}},{name:'VCO',bench:'vco',design:'a1'},{name:'PA',bench:'pa'},{name:'Mixer',bench:''}],test:{},stale:false}
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify(${JSON.stringify(plan.blocks)}.map(b=>planState(b).key))`,page)),['tested','open','ready','missing'])
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify([planRoad(${JSON.stringify(plan)}),planRoad(${JSON.stringify({...plan,stale:true})})].map(r=>r.map(s=>s.state)))`,page)),
  [['done','done','done','now','done','missing','missing'],['done','done','done','now','next','missing','missing']])
assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify([planVerdict({pulse_right:93,people:100},5),planSteps(0,4.6,4),planSteps(-.2,.2,4),
  planCause({ideal:{pulse_right:93,people:100},used:{pulse_right:60}}).slice(0,60),planCause({ideal:{pulse_right:100,people:100},used:{pulse_right:99}})])`,page)),
  [{tone:'ok',text:'Heart rate right within 5 beats per minute for 93 of 100 simulated people'},[0,2,4],[-.2,-.1,0,.1,.2],'A perfect receiver would get 93 right, so the blocks cost 33','A perfect receiver would also get every one right.'])

// A block needs explicit bias instructions. AVSS must never become an input.
const pinCheck=JSON.parse(vm.runInContext(`JSON.stringify((()=>{
  const pins=['AVSS','AVDD','vinp','vinn','vout','ibias'].map(pin=>({pin,role:benchRole(pin)}))
  let error=''
  try{benchStand('ota',pins,1.8)}catch(e){error=e.message}
  Object.assign(pins.at(-1),{role:'inject',value:'10u'})
  return [pins[0].role,error,benchStand('ota',pins,1.8)]
})())`,page))
assert.equal(pinCheck[0],'ground')
assert.match(pinCheck[1],/ibias/)
assert.match(pinCheck[2],/I4 0 ibias 10u/)
assert.match(pinCheck[2],/X1 0 AVDD vinp vinn vout ibias ota/)
assert.equal(pinCheck[2].match(/ac 1/g).length,1)

// Reject a late result even when the page revision has not changed.
page.matchMedia=()=>({matches:true})
const editedBench=JSON.parse(await vm.runInContext(`(async()=>{
  const previous=api
  let finish
  api=async op=>op==='bench-read'?{ready:true,blocks:{},nodes:['out'],sources:['v1'],left_out:[]}:new Promise(resolve=>{finish=resolve})
  Object.assign(benchDraft,{text:'V1 out 0 1',kind:'op',kit:'ideal',result:null})
  const root=el('section')
  benchTool(root)
  await Promise.resolve()
  const run=root.all().find(n=>n.textContent==='Simulate')
  root.all().find(n=>n.className==='benchResult').scrollIntoView=()=>{}
  const pending=run.onclick()
  const temp=root.all().find(n=>n.textContent==='Temperature (°C)').children[0]
  temp.value='99'
  temp.oninput()
  finish({error:'Old result',log:'old'})
  await pending
  const get=()=>[benchDraft.result,root.all().some(e=>e.textContent==='Download the SPICE file'),root.all().some(e=>e.textContent?.includes('Simulate again'))]
  const late=get()
  api=async()=>({error:'Failed',log:'new'})
  await run.onclick()
  const before=get()
  const text=root.all().find(n=>n.tagName==='textarea')
  text.value='V1 out 0 2'
  text.oninput()
  api=previous
  return JSON.stringify([late,before[1],get()])
})()`,page))
assert.deepEqual(editedBench,[[null,false,true],true,[null,false,true]])

const benchView=JSON.parse(vm.runInContext(`(()=>{
  const host=el('div'),row=(corner,id)=>({corner,nodes:{},devices:[{name:'m1',id,state:'off'}]})
  benchOutcome(host,{kind:'op',results:[row('tt',1e-6),row('sf',3e-6)],left_out:[]})
  const pick=host.all().find(e=>e.textContent==='Device corner').children[0]
  pick.value='sf';pick.onchange()
  const corner=host.all().filter(e=>e.tagName==='caption'||e.textContent==='3 µA').map(e=>e.textContent)
  const chart=benchChart,save=saveFile,units=[]
  let csv
  benchChart=o=>{units.push(o.unit);return el('div')}
  saveFile=t=>{csv=t}
  benchOutcome(host,{kind:'noise',source:'i1',results:[{corner:'tt',nodes:{},devices:[],curve:{x:[1],phase:{},series:{output:[1],input:[.001]}}}],left_out:[]})
  host.all().find(e=>e.textContent==='Download CSV').onclick()
  benchChart=chart;saveFile=save
  return JSON.stringify([corner,units,csv])
})()`,page))
// The chart of a long run has fewer points than the simulation. The table asks for all of them.
const longBench=JSON.parse(await vm.runInContext(`(async()=>{
  const host=el('div'),keep=[benchChart,saveFile,api],files=[],result=samples=>({kind:'tran',samples,results:[{corner:'tt',nodes:{},devices:[],curve:{x:[0,9],phase:{},series:{out:[0,1]},samples:4}}],left_out:[]})
  benchChart=()=>el('div');saveFile=(t,n)=>files.push([n,t.split('\\n').length])
  api=async(op,req)=>{if(req.key!=='all')throw Error('Gone.');return [{corner:'tt',curve:{x:[0,1,2,9],phase:{},series:{out:[0,1,0,1]}}}]}
  for(const key of ['all','old']){
    benchOutcome(host,result(key))
    await host.all().find(e=>e.textContent==='Download CSV').onclick()
  }
  // The samples are gone: nothing is downloaded until the button says what the file will have.
  const told=files.length===1&&host.all().some(e=>/^Only the points/.test(e.textContent))
  await host.all().find(e=>e.textContent==='Download the chart points').onclick()
  ;[benchChart,saveFile,api]=keep
  return JSON.stringify([files,told])
})()`,page))
assert.deepEqual(longBench,[[['curves.csv',5],['chart-points.csv',3]],true])
assert.deepEqual(benchView[0],['Operating point · SF','3 µA'])
assert.deepEqual(benchView[1],['V/√Hz','A/√Hz'])
assert.match(benchView[2],/frequency_hz,output_V_per_sqrt_Hz,input_A_per_sqrt_Hz/)

const story=JSON.parse(vm.runInContext(`(()=>{
  const base={bench:'vco',state:'short',target:5.8,points:1,runs:1,good:0,limits:[],inputs:[],
    covered:0,best:{option:0,values:{cap:400,tail:1},readings:{low_ghz:6,high_ghz:6.4,centre_ghz:6.2,margin_mhz:-200},why:''}}
  const done={...base,state:'reached',good:1,plan:{role:'vco',ghz:5.8,usable:true},limits:[{metric:'noise_dbc',label:'Phase noise',state:'met'}],
    best:{...base.best,readings:{low_ghz:5.7,high_ghz:6,centre_ghz:5.85,margin_mhz:100,noise_dbc:-93.4}}}
  const open={...done,retest:{cap:400,tail:1},limits:[{metric:'noise_dbc',label:'Phase noise',state:'untested'}]}
  const idea={...base,state:'concept',points:0,runs:0,best:null}
  const loud={...done,state:'short',good:0,covered:1,limits:[{metric:'noise_dbc',label:'Phase noise',state:'missed'}]}
  const broken={...base,state:'failed',points:0,best:null,broken:{report:'r',all:true,error:'Sweep timed out.'}}
  const found={...done,plan:null,best:{...done.best,option:null}}
  // A run that failed after good ones, a version tested by hand, and a plan at a carrier that this test does not cover.
  const late={...done,broken:{report:'r',all:true,error:'Sweep timed out.'}},half={...done,broken:{...late.broken,all:false}}
  const hand={...open,best:{...open.best,manual:true,option:null}},away={...done,target:null,bench:'lna',plan:{role:'lna',ghz:10,usable:false}}
  const steps=[late,half,hand,away].map(s=>{const t=storyText(s,[]);return [t.next.go,t.next.set||null,t.tested.at(-1),t.next.text]})
  const twice=storyText({...late,broken:{...late.broken,again:true}},[]).next
  if(twice.go!=='adjust'||!/failed twice/.test(twice.text))throw Error('failed twice: '+twice.text)
  if(steps[0][0]!=='retry'||!/last run did not finish/.test(steps[0][2])||steps[1][0]!=='plan'||!/One version of the last run/.test(steps[1][2]))throw Error('failed run: '+steps)
  if(steps[2][1].target!==5.8||'tail' in steps[2][1]||!/Run this version again/.test(steps[2][3]))throw Error('by hand: '+steps[2])
  if(steps[3][0]!=='plan'||!/10 GHz, where this test says nothing/.test(steps[3][3]))throw Error('away: '+steps[3])
  // Ideas for a circuit with a test can be tested with numbers of one's own. Others are divided into blocks.
  if(storyText(idea,[]).next.go!=='split')throw Error('idea without a test')
  // A digital idea goes to the Verilog page, where it can be tested.
  if(storyText({...idea,verilog:true},[]).next.go!=='verilog')throw Error('digital idea')
  return JSON.stringify([base,done,open,idea,loud,broken,found].map(s=>{const t=storyText(s,[['tail','Tail current (mA)',1,.6,1.8]]);return [t.title,t.sub,t.next?.go]}))
})()`,page))
assert.deepEqual(story,[
  ['It does not reach 5.8 GHz yet.','','adjust'],
  ['It reaches 5.8 GHz and meets every limit.','','plan'],
  ['It reaches 5.8 GHz.','Still not tested: Phase noise.','adjust'],
  ['Only ideas so far. Nothing was simulated.','','adjust'],
  ['It reaches 5.8 GHz and misses a limit.','Still missing: Phase noise.','adjust'],
  ['The test did not finish.','Sweep timed out.','retry'],
  ['It reaches 5.8 GHz and meets every limit.','','adjust'],
])

// A value that rounds onto its limit shows why it passes, and says how close it is.
const near=JSON.parse(vm.runInContext(`(()=>{
  const r=(value,rest)=>({metric:'pdc_mw',state:'met',value,...rest})
  return JSON.stringify([storyNear(1.9996201,null,2),storyNear(1.00000114,1),storyNear(2,null,2),storyNear(15.157,15),
    storyTight(r(1.9996,{max:2})),storyTight(r(1.8,{max:2})),storyTight(r(2,{max:2})),
    partsPanel({asked:[{label:'Power',asked:'≤ 100 µW'}],parts:[{id:'a',name:'Comparator',state:'reached'},{id:'b',name:'Switch',state:'none'}]},()=>{}).all().filter(e=>e.tagName==='b').map(e=>e.textContent)])
})()`,page))
assert.deepEqual(near,['1.9996','1.000001','2','15.16',true,false,false,['Not tested','Meets its limits','No test here yet']])

// Only a clean layout suggests a faster target. A timing pass cannot hide open electrical checks.
const laid=JSON.parse(vm.runInContext(`(()=>{
  const made={drc_errors:0,klayout_errors:0,lvs_errors:0,route_errors:0,antenna_errors:0,slew_errors:2,slew_typical:0,cap_errors:0,cap_typical:0,gates:'pass',setup_ns:7.5,hold_ns:.18,width_um:240,height_um:150}
  const run=(more,open=['slew_errors'])=>({id:'r',job:{top:'t',mhz:50},open,result:{layout:{...made,...more},timing:{slow:{period:16}}}})
  const set=[],todo={review(){},faster:v=>set.push(v)}
  const read=(r,t)=>{const all=hdlMeaning(r,t).all();return [all.filter(e=>e.tagName==='li').length,all.map(e=>e.textContent).join(' | ')]}
  const good=hdlMeaning(run({slew_errors:0},[]),todo).all().filter(e=>e.tagName==='button')
  good.at(-1).onclick()
  const map=hdlMap({width:20,height:10,row:2.72,groups:[{kind:'register',name:'mem',cells:2,share:.4,boxes:[1,0,7]},{kind:'logic',name:'',cells:1,share:.6,boxes:[0,0,1]}]})
  return JSON.stringify([[50,1995,2000].map(mhz=>hdlNextClock({...run({slew_errors:0},[]),job:{mhz}})),read(run({}),todo),good.map(b=>b.textContent),set,read(run({setup_ns:1,slew_errors:0},[]),{shuttle:true}),
    [run({}),run({slew_errors:21}),run({slew_typical:1}),run({cap_errors:1})].map(r=>hdlMild(r.result.layout)),
    map.all().filter(e=>e.tagName==='button').length,read(run({slew_errors:0},[]),todo),hdlNextClock(run({}))])
})()`,page))
assert.deepEqual(laid[0],[55,2000,null])
assert.match(laid[1][1],/Electrical checks are still open.*2 signals change more slowly.*Nothing was made.*Reduce the load/)
assert.doesNotMatch(laid[1][1],/Use .* MHz|Choose a model|Setup slack suggests/)
assert.deepEqual(laid[2],['Choose a model','Use 55 MHz'])
assert.deepEqual(laid[3],[55])
assert.match(laid[4][1],/Setup slack is 1 ns.*cannot go to wafer\.space/)
assert.deepEqual(laid[5],[true,false,false,false])
assert.equal(laid[6],2)
assert.match(laid[7][1],/Timing passes at 50 MHz\. Setup slack is 7\.5 ns.*This speed has not been tested/)
assert.doesNotMatch(laid[7][1],/80 MHz|Setup slack suggests/)
assert.equal(laid[8],null)

const mixerStory=JSON.parse(vm.runInContext(`(()=>{
  const limits=[{metric:'loss_db',label:'Conversion loss',max:8,value:3,unit:'dB',state:'met'},
    {metric:'corner_khz',label:'Flicker corner upper bound',max:100,value:1,unit:'kHz',state:'met'}]
  const best={values:{},readings:{output:53,drive:0.8},manual:true,option:null}
  const base={bench:'mixer',plan:{usable:true},state:'reached',points:2,runs:1,good:2,limits,best,inputs:[]}
  const good=storyText(base,[])
  limits[1]={...limits[1],state:'missed',value:105}
  const short=storyText({...base,state:'short',good:0},[])
  return JSON.stringify([good.next.go,good.tested.join(' '),good.found.join(' '),short.next.go,
    designOutcome(base,{result:{limits}})[0]])
})()`,page))
assert.equal(mixerStory[0],'plan')
assert.match(mixerStory[1],/90°/)
assert.match(mixerStory[2],/53 nV.*0.8 mA/)
assert.equal(mixerStory[3],'adjust')
assert.match(mixerStory[4],/Misses: Flicker corner upper bound/)
// The amplifier and the converter are studies with limits too: one of them asks for a least value.
const slowStory=JSON.parse(vm.runInContext(`(()=>{
  const amp=[['width','Input pair width (µm)',400,100,2000],['length','Input pair length (µm)',1,.5,4],['tail','Tail current (µA)',400,100,1000],['load','Load resistor (kΩ)',2,.5,5]]
  const conv=[['pair','Input pair width (µm)',400,40,400],['length','Input pair length (µm)',1,.5,2],['load','Comparator load (pF)',10,1,20],['bits','Counter bits',14,10,16]]
  const rows=[{metric:'bb_nf_db',label:'Noise figure at 100 kHz',max:20,value:11,unit:'dB',state:'met'},{metric:'bb_nf1_db',label:'Noise figure at 1 Hz',max:70,value:72,unit:'dB',state:'missed'},{metric:'bb_gain_db',label:'Voltage gain',min:12,value:14,unit:'dB',state:'met'}]
  const best={values:{width:400,length:1,tail:400,load:2},readings:{noise:1750,power:.54},manual:false,option:0}
  const base={bench:'baseband',state:'short',points:2,runs:1,good:0,limits:rows,best,inputs:[]}
  const noisy=storyText(base,amp)
  const weak=storyText({...base,limits:[rows[0],{...rows[1],state:'met',value:59},{...rows[2],state:'missed',value:9}]},amp)
  const done=storyText({...base,state:'reached',good:2,plan:{usable:true},limits:rows.map(r=>({...r,state:'met'}))},amp)
  const bits=[{metric:'bits',label:'Useful bits',min:12,value:11.7,unit:'',state:'missed'}]
  const small={bench:'adc',state:'short',points:2,runs:1,good:0,limits:bits,inputs:[],best:{values:{pair:200,length:1,load:4,bits:13},readings:{line:1,slow:28,power:.108},manual:false,option:0}}
  const large={...small,best:{...small.best,values:{pair:400,length:2,load:4,bits:13}}}
  const full={...small,best:{...small.best,values:{pair:400,length:2,load:20,bits:16}}}
  const study=limits=>({bench:'adc',limits})
  return JSON.stringify([[noisy.next.go,noisy.next.set,noisy.next.label],[weak.next.set,weak.next.label],[done.next.go,done.found.join(' '),done.tested.join(' '),done.unknown.join(' ')],
    [small,large,full].map(s=>{const t=storyText(s,conv);return [t.next.go,t.next.set||null,t.next.label]}),storyText(small,conv).found.join(' '),
    mixerOutcome(study([{label:'Useful bits',unit:'',min:12,value:11.7}])),mixerOutcome(study([{label:'Useful bits',unit:'',min:12,value:12.2}])),
    mixerOutcome({bench:'baseband',limits:rows.map(r=>({...r,value:r.min?14:11}))}),mixerOutcome({limits:[{label:'Conversion loss',unit:'dB',max:8,value:3}]})[0],
    ['Useful bits','Converters','Voltage gain'].map(t=>hinted(t).className==='hinted')])
})()`,page))
assert.deepEqual(slowStory[0],['adjust',{width:800,length:2},'Test the larger pair'])
assert.deepEqual(slowStory[1],[{load:1.6},'Test 1.6 kΩ'])
assert.equal(slowStory[2][0],'plan')
assert.match(slowStory[2][1],/1750 nV.*0.54 mW/)
assert.match(slowStory[2][2],/PMOS pair and two load resistors/)
assert.match(slowStory[2][3],/removal of the fixed level/)
assert.deepEqual(slowStory[3],[['adjust',{pair:400,length:2},'Test the larger pair'],['adjust',{load:20,bits:16},'Test these numbers'],['adjust',null,'Change a number and test']])
assert.match(slowStory[4],/1 µV RMS.*28 µV RMS.*0.108 mW/)
assert.deepEqual(slowStory[5].slice(0,2),['Misses: Useful bits','Useful bits ≥ 12'])
assert.equal(slowStory[6][0],'The limit is met.')
assert.deepEqual(slowStory[7].slice(0,2),['Every limit is met.','Noise figure at 100 kHz ≤ 20 dB · Noise figure at 1 Hz ≤ 70 dB · Voltage gain ≥ 12 dB'])
assert.equal(slowStory[8],'Both mixer limits are met.')
assert.deepEqual(slowStory[9],[true,true,false])

// Too few simulated chips pass: the next step is a search with room, then the chips of what it found.
const chipSteps=JSON.parse(vm.runInContext(`(()=>{
  const chips={passed:80,count:100,missed:[['vout_err_mv',20]],room:true}
  const best={values:{w1:4},readings:{},report:'r1',option:1,chips}
  const base={bench:'ldo',state:'reached',points:3,runs:2,good:2,limits:[],best,inputs:[],roomed:0}
  const params=[['w1','Input pair width (µm)',4,2,16]]
  const roomy={report:'r2',option:1,values:{w1:8},chips:null}
  const steps=[base,{...base,best:{...best,chips:{...chips,room:undefined}}},{...base,roomed:1,roomy},{...base,roomed:1,roomy:{...roomy,chips:{passed:82,count:100}}},{...base,roomed:1},
    {...base,best:{...best,chips:{passed:97,count:100,missed:[['vout_err_mv',3]]}},cheaper:{passed:80,count:100,values:{w1:4}}}]
  return JSON.stringify(steps.map(s=>{const t=storyText(s,params);return [t.next.go,t.next.label,t.next.room||t.next.at||null,t.found.join(' ')]}))
})()`,page))
assert.deepEqual(chipSteps.map(s=>s.slice(0,3)),[
  ['search','Search with room for the spread',true],
  ['chips','See the chips',null],
  ['chips','Simulate its chips',{report:'r2',option:1}],
  ['adjust','Change a number and test',null],
  ['adjust','Change a number and test',null],
  ['source','See the circuit',null],
])
assert.match(chipSteps[5][3],/ranks first reached 80 of 100: Input pair width 4 µm/)
// A search that found nothing is old news once a model has changed the circuit: the page carries on from the change.
const stuck=JSON.parse(vm.runInContext(`(()=>{
  const base={bench:'pa',state:'stuck',points:50,runs:2,good:0,searched:50,limits:[{metric:'pout_dbm',label:'Output power',min:0,value:-1.4,state:'missed'}],best:{values:{w:1},readings:{},report:'r1',option:1},inputs:[],request:'A power amplifier',plan:{block:'pa',name:'Power amplifier',role:'Raises the carrier.',ghz:5.8,usable:true,limits:[]}}
  return JSON.stringify([base,{...base,remade:{job:'j1',tried:3,kept:true,leads:true}},{...base,remade:{job:'j1',tried:3,kept:true,leads:false}}].map(s=>{const t=storyText(s,[]);return [t.title,t.next.go,t.next.label]}))
})()`,page))
assert.deepEqual(stuck[0],['A wide search did not find a version that works.','circuit','Let a model change the circuit'])
assert.deepEqual(stuck[1],['The circuit that a model changed comes closest and still misses a limit.','circuit','Let a model change it again'])
assert.deepEqual(stuck[2],stuck[0])
// A changed circuit that passes can be the only version tested that way: the page has no best numbers and still says where it stands.
const solo=JSON.parse(vm.runInContext(`(()=>{
  const base={bench:'pa',state:'reached',points:0,apart:50,runs:2,good:0,limits:[{metric:'pout_dbm',label:'Output power',min:0,value:.09,state:'met'}],best:null,inputs:[],request:'A power amplifier',remade:{job:'j1',tried:3,kept:true,leads:true,passed:true}}
  return JSON.stringify([base,{...base,plan:{block:'pa',name:'Power amplifier',role:'Raises the carrier.',ghz:5.8,usable:true,limits:[]}}].map(s=>{const t=storyText(s,[]);return [t.next.go,t.next.label,t.found.join(' ')]}))
})()`,page))
assert.equal(solo[0][0],'results')
assert.deepEqual(solo[1].slice(0,2),['plan','Go to the radar plan'])
assert.match(solo[1][2],/Best version: the circuit that the model changed/)

// A number typed while the save before it is on its way is saved after it, and nothing runs in between.
Element.prototype.removeAttribute=function(name){delete this[name]}
Element.prototype.checkValidity=()=>true
Element.prototype.querySelector=()=>null
Element.prototype.querySelectorAll=function(){return this.all().filter(e=>e.tagName==='button')}
page.planHost=new Element('section')
const planSaves=JSON.parse(await vm.runInContext(`(async()=>{
  const keep=[api,state],sent=[],wait=async()=>{for(let i=0;i<20;i++)await null}
  const view={goal:'Heart radar',ignored:[],specs:[{key:'ghz',label:'Frequency',unit:'GHz',value:5.8,start:5.8,low:1,high:60,why:''}],
    bands:[{ghz:5.8,echo_dbm:-50,heart_deg:2,margin_db:20,tested:true}],links:[],stale:false,digest:'d',who:'adult',persons:[{key:'adult',breath:[11,21],pulse:[54,102]},{key:'infant',breath:[30,60],pulse:[100,160]}],
    blocks:['vco','pa','lna','mixer','baseband','adc'].map(key=>({key,name:key,role:'',rows:[],bench:'',design:'',source:null}))}
  const at=ghz=>({...view,specs:[{...view.specs[0],value:ghz}],bands:[{...view.bands[0],ghz}]})
  state={blocks:[],assistant_params:{},tasks:{}}
  api=(op,req)=>op==='plan-read'?Promise.resolve(view):new Promise((resolve,reject)=>sent.push({resolve,reject,ghz:req.specs?.ghz,project:req.project}))
  const find=test=>planHost.all().find(test),field=()=>find(e=>e.id==='plan-ghz'),run=()=>find(e=>e.textContent==='Test with 100 simulated people')
  const type=v=>{const f=field();f.value=String(v);f.oninput();f.onchange();f.onblur()}
  await planPanel(planHost)
  type(5.86)
  type(5.8)
  const held=run().disabled
  sent[0].resolve(at(5.86));await wait()
  const still=run().disabled
  sent[1].resolve(at(5.8));await wait()
  const after=[field().value,!!run().disabled]
  // A refused number is told once and keeps the buttons off until a good one is saved.
  type(99)
  sent[2].reject(Error('Too high.'));await wait()
  const refused=[run().disabled,planHost.all().some(e=>e.textContent==='Too high.'),sent.length]
  type(5.8)
  const back=[!!run().disabled,sent.length]
  // Left while a save is on its way: the last number is still saved, in its own project, and the plan opens with it.
  const old=project
  project='Heart'
  await planPanel(planHost)
  const fresh=()=>planHost.all().findLast(e=>e.id==='plan-ghz')
  const write=v=>{const f=fresh();f.value=String(v);f.oninput();f.onchange()}
  write(5.86);write(5.87)
  revision++
  project='Other'
  sent[3].resolve(at(5.86));await wait()
  project='Heart'
  let saved=5.86
  api=(op,req)=>Promise.resolve(at(saved))
  const opening=planPanel(planHost)
  await wait()
  saved=5.87
  sent[4].resolve(at(5.87));await opening
  const left=[sent[4].ghz,sent[4].project,fresh().value]
  // A number changed while the full test runs is kept, whichever answer comes first.
  workMeter=()=>Object.assign(el('div'),{show(){}})
  let server=5.85
  const waiting=[]
  api=(op,req)=>op==='plan-read'?Promise.resolve(at(server)):new Promise(resolve=>waiting.push({op,req,resolve}))
  revision++
  await planPanel(planHost)
  const tests=()=>planHost.all().findLast(e=>e.textContent==='Test with 100 simulated people')
  tests().onclick()
  write(5.86)
  waiting[0].resolve(at(5.85));await wait()
  const during=fresh().value
  server=5.86
  waiting[1].resolve(at(5.86));await wait()
  const race=[waiting.map(w=>w.op),waiting[1].req.specs.ghz,Number(during),fresh().value]
  project=old
  ;[api,state]=keep
  return JSON.stringify({race,sent:sent.slice(0,3).map(s=>s.ghz),held,still,after,refused,back,left})
})()`,page))
assert.deepEqual(planSaves,{race:[['plan-run','plan-save'],5.86,5.86,5.86],sent:[5.86,5.8,99],held:true,still:true,after:[5.8,false],refused:[true,true,3],back:[false,3],left:[5.87,'Heart',5.87]})

// The worst case is shown with the condition it comes from, and a miss in one condition is marked.
{
  const table=vm.runInContext(`(()=>{
    task='ota'
    state={tasks:{ota:{metrics:{}}}}
    const box=cornerTable({pm_deg:53,iq_ua:30.4,spread_pct:9},{tt_27:{pm_deg:55,iq_ua:29.8},fs_27:{pm_deg:53,iq_ua:30.2},'tt_-40':{pm_deg:58.5,iq_ua:30.4}},{pm_deg:{min:54}})
    return {box,none:cornerTable({a:1},{tt_27:{a:1}}),empty:cornerTable({a:1},undefined)}
  })()`,page)
  assert.equal(table.none,null)
  assert.equal(table.empty,null)
  const cells=table.box.all().filter(n=>n.tagName==='td')
  assert.equal(table.box.all().find(n=>n.tagName==='th').textContent,'Condition')
  assert.equal(table.box.all().filter(n=>n.tagName==='th').length,3)
  assert.equal(cells.filter(n=>/worst/.test(n.className)).map(n=>n.textContent).join(),'53,30.4')
  assert.equal(cells.filter(n=>/miss/.test(n.className)).map(n=>n.textContent).join(),'53')
  assert.ok(cells.some(n=>n.textContent==='typical transistors · −40 °C'))
}
// A button that starts a run is held while another run goes on, and opens again when it ends.
{
  const held=await vm.runInContext(`(async()=>{
    const real=api
    let reason='Another run is still going: POPCOUNT32 (Examples).',clicks=0
    api=async op=>op==='busy'?reason:real(op)
    const host=el('div')
    const b=starter('Run',()=>{clicks++})
    host.append(b)
    b.parentElement=host
    b.isConnected=true
    host.querySelector=()=>host.children.find(n=>n.className==='holdNote')
    b.removeAttribute=name=>{delete b[name]}
    await askHold()
    const first={aria:b['aria-disabled'],note:host.children.at(-1).textContent}
    b.onclick()
    const blocked=clicks
    reason=''
    host.children.at(-1).remove=()=>host.children.pop()
    await askHold()
    b.onclick()
    clearTimeout(holdTimer)
    starters.clear()
    api=real
    return {first,blocked,clicks,aria:b['aria-disabled'],left:host.children.length}
  })()`,page)
  assert.equal(held.first.aria,'true')
  assert.equal(held.first.note,'Another run is still going: POPCOUNT32 (Examples).')
  assert.equal(held.blocked,0)
  assert.equal(held.clicks,1)
  assert.equal(held.aria,undefined)
  assert.equal(held.left,1)
}
// A request that ran out of time is offered the next longer limit, and an idea never offers a build step as the next request.
{
  const late=JSON.parse(vm.runInContext(`(()=>{
    const idea={bench:'',state:'concept',points:0,runs:0,good:0,limits:[],inputs:[],best:null,request:'A RISC-V chip',suggestion:'Synthesize and place and route both designs.'}
    const texts=s=>storyPanel(s,[],()=>{},()=>{},false,()=>{}).all().map(n=>n.textContent).filter(Boolean)
    const tested={...idea,bench:'vco',state:'short',target:5.8,points:1,runs:1,best:{option:0,values:{cap:400,tail:1},readings:{low_ghz:6,high_ghz:6.4,centre_ghz:6.2,margin_mhz:-200},why:''}}
    return JSON.stringify({
      times:[150,300,600,900].map(longerTime),
      late:[lateReport({late:true}),lateReport({error:'The model timed out. Try a shorter request.'}),lateReport({error:'Other'}),lateReport(null)],
      shuttle:['a chip for https://wafer.space/price','GF180 counter','gf-180mcu','an SPI slave on SKY130',''].map(hdlShuttle),
      idea:texts(idea),tested:texts(tested)})
  })()`,page))
  assert.deepEqual(late.times,[300,600,900,null])
  assert.deepEqual(late.late,[true,true,false,false])
  assert.deepEqual(late.shuttle,[true,true,true,false,false])
  assert.ok(late.idea.includes('What the model would do next'))
  assert.ok(!late.idea.includes('Write it as my next request'))
  assert.ok(late.tested.includes('Write it as my next request'))
}

// Render the whole result panel. A correct warning at the top does not help
// if the paragraphs below it diagnose a reset from an edited record.
{
  const render=async(verdict,open,result,runs=[],extra={})=>{
    const draft={design:'module dut; endmodule',bench:'module tb; endmodule',goal:'',clock:'',top:'dut',tb:'tb',kit:'sky130A',mhz:50}
    const found={modules:['dut'],top:'dut',clocks:[],inputs:[],benches:['tb'],uses:true}
    page.savedRun={draft,found,mark:'a',runs,run:{state:'Done',id:'one',job:draft,mark:'a',verdict,open,result,...extra}}
    const c=vm.runInContext(`(()=>{
      state={projects:[],tasks:{}}
      api=async op=>op==='doctor'?{eda:[],icarus:true}:savedRun
      const c=el('section')
      c.isConnected=true
      hdlPage(c,{})
      return c
    })()`,page)
    await new Promise(resolve=>setImmediate(resolve))
    const panel=c.all().find(e=>e.classList.contains('benchResult'))
    const history=c.all().find(e=>e.classList.contains('hdlHistory'))
    assert.equal(!!history,runs.length>1)
    if(history)return history
    assert.ok(panel?.all().some(e=>e.classList.contains('verdict')),panel?.all().map(e=>e.textContent).join(' '))
    return panel.all().map(e=>e.textContent).join(' ')
  }
  const test={simulation:{verdict:'pass'},gates:{start:'known',verdict:'pass',unknown:['startup diagnostics']}}
  assert.match(await render('reset',[],test),/all registers starting at 0/)
  assert.doesNotMatch(await render('incomplete',['test_record'],test),/all registers starting at 0|startup diagnostics|Check the reset/)
  const changed=await render('open',['layout_record','gates'],{layout:{gates_start:'known'}})
  assert.match(changed,/missing or have changed/)
  const resetAdvice=/all registers starting at 0|every register started at 0|Check the reset/
  assert.doesNotMatch(changed,resetAdvice)
  assert.doesNotMatch(await render('open',['gates'],{layout:{gates_start:'known'}}),resetAdvice)
  assert.match(await render('reset',['gates'],{layout:{gates_start:'known'}}),/every register started at 0/)
  const failed=await render('open',['gates'],{layout:{gates:'fail',gate_result:{verdict:'fail'}}})
  assert.match(failed,/routed gates did not confirm/)
  assert.doesNotMatch(failed,/The testbench passed|It still works/)
  const stopped={stopped:{step:'layout',text:'Layout interrupted'}}
  assert.doesNotMatch(await render('incomplete',['test_record'],stopped),/Lay it out again|Build the layout/)
  assert.match(await render('stopped',[],stopped),/Lay it out again/)
  assert.doesNotMatch(await render('stopped',[],stopped),/Ask a model to correct it/)
  const retry=await render('open',['layout_record'],{layout:{setup_ns:99,power_w:1e-6}},[],
    {job:{clock:'clk',mhz:50},before_layout:'pass',optimize_corners:true})
  assert.match(retry,/measurements are unavailable/)
  assert.doesNotMatch(retry,/Every check|99 ns|Reaches 50|Power, estimated|Previous layout|Save everything/)
  const corrupt=await render('incomplete',['test_record'],{simulation:{lines:['SILICO_RESULT PASS 1/1']},synthesis:{cells:999}})
  assert.doesNotMatch(corrupt,/SILICO_RESULT PASS|999|Save everything|Ask a model/)
  const slow={timing:{slow:{period:25}}}
  const clk={clock:'clk',mhz:50,top:'dut'}
  assert.doesNotMatch(await render('slow',[],slow,[],{job:clk,mark:'previous'}),/Or build the layout|Use .+ MHz|Ask for a slower/)
  assert.match(await render('slow',[],slow,[],{job:clk}),/Or build the layout/)
  const noClock=await render('pass',[],{...slow,layout:{gates:'pass',setup_ns:4}})
  assert.match(noClock,/no clock input/)
  assert.doesNotMatch(noClock,/MHz|Try a faster clock|Fastest clock/)
  assert.doesNotMatch(await render('incomplete',[],{gates:{verdict:'reset',lines:['startup diagnostics']}}),/startup diagnostics/)
  // The compact history repeats the column labels in the correct order.
  // Keep the result and the requested clock separate from a measured speed.
  const run={began:1700000000000,mhz:50,verdict:'timing',mark:'a',id:'one',testbench_checks:1}
  const history=await render('timing',[],test,[run,{...run,mark:'b',id:'two',mhz:51,layout:'limits'}])
  const [header,body]=history.children
  assert.equal(header.tagName,'thead')
  assert.equal(body.children.length,2)
  for(const [index,line] of body.children.entries()){
    assert.equal(line.children[0].scope,'row')
    assert.equal(line.children[1].textContent,'The timing could not be measured')
    assert.equal(line.children[2].textContent,(50+index)+' MHz')
    assert.equal(line.children[3].textContent,'—')
    const labels=line.all().filter(e=>e.classList.contains('hdlKey'))
    assert.deepEqual(labels.map(e=>e.textContent),['Result','Target clock','Pre-layout estimate','Cell area','Layout'])
    assert.ok(labels.every(e=>e['aria-hidden']==='true'))
    assert.ok(line.all().some(e=>e.textContent==='RTL and pre-layout gate checks · 1'))
  }
  assert.deepEqual(body.children[1].children[6].children.map(b=>b.textContent),['Bring back','Save this layout'])
  const damaged=await render('fails',[],test,[{id:'20261230-100001-fedcba',verdict:'incomplete',mark:null,unavailable:true,record_changed:true},run])
  const unavailable=damaged.children[1].children[0]
  assert.deepEqual(unavailable.children.slice(0,6).map(c=>c.textContent),['20261230-100001-fedcba','incomplete','—','—','—','—'])
  assert.equal(unavailable.children[6].children.length,0)
  const gap={...run,verdict:'fails',testbench_checks:null,count_difference:{reported:671,planned:672}}
  const records=await render('fails',[],test,[gap,{...run,historical:true}])
  const [disagree,past]=records.children[1].children
  assert.equal(disagree.children[1].textContent,'Check count differs')
  assert.ok(disagree.all().some(e=>e.textContent==='Reported 671 · planned 672'))
  assert.equal(past.children[1].textContent,'Earlier test flow')
  assert.ok(!past.all().some(e=>e.textContent==='RTL and pre-layout gate checks · 1'))
  const gates={...run,verdict:'open',layout:'open',routed_gate_open:true}
  const checks=await render('open',['gates'],test,[gates,{...run,verdict:'pass',clock:'',period_ns:10}])
  const [unconfirmed,comb]=checks.children[1].children
  assert.equal(unconfirmed.children[1].textContent,'Check the routed gates.')
  assert.equal(comb.children[2].textContent,'No clock input')
  assert.equal(comb.children[3].textContent,'—')
}

// Edits and model answers outlive an invalid number, a failed save and a page that was left.
{
  Object.defineProperty(Element.prototype,'valueAsNumber',{configurable:true,
    get(){return this.value===''||this.value==null?NaN:Number(this.value)}})
  const settle=async()=>{for(let i=0;i<12;i++)await new Promise(resolve=>setImmediate(resolve))}
  const base={design:'module dut; endmodule',bench:'module tb; endmodule',goal:'',top:'',clock:'',tb:'',kit:'sky130A',mhz:50}
  const answer={id:'p1',name:'codex',design:'module better; endmodule',bench:'module tb2; endmodule',notes:''}
  const copy=value=>JSON.parse(JSON.stringify(value))
  // One disk per scope. A gate holds a save, and a refusal makes it fail.
  const disks={},calls=[]
  let refuse='',refuseRun='',gate=null,refuseDecide=false
  const disk=args=>disks[[args.project,args.block,args.exercise].join('/')]??={draft:copy(base),proposal:null}
  page.hdlServer=async(op,args={})=>{
    if(op==='doctor')return {eda:[],icarus:true}
    const store=disk(args)
    args=copy(args)
    calls.push([op,args])
    const found={modules:['dut'],top:'dut',clocks:[],inputs:[],benches:['tb'],uses:true}
    if(op==='hdl-save'){
      if(gate)await gate
      if(refuse)throw Error(refuse)
      store.draft=args.draft
      return true
    }
    if(op==='hdl-look')return {found,mark:'m'}
    if(op==='hdl-run')throw Error(refuseRun)
    if(op==='hdl-decide'){
      if(refuseDecide)throw Error('decide failed')
      if(store.proposal?.id===args.proposal)store.proposal=null
    }
    return copy({draft:store.draft,found,mark:'m',runs:[],run:null,proposal:store.proposal})
  }
  const open=async(scope={project:'',block:''},wait=true)=>{
    page.hdlScope=scope
    const c=vm.runInContext(`(()=>{
      state={projects:['one'],catalog:{items:[]},tasks:{}}
      api=hdlServer
      pageNote=()=>{}
      revision++
      const c=el('section')
      c.isConnected=true
      hdlPage(c,hdlScope)
      return c
    })()`,page)
    if(wait)await settle()
    const find=test=>c.all().find(test)
    const field=label=>find(e=>e.tagName==='label'&&e.textContent===label).children.at(-1)
    const press=label=>find(e=>e.tagName==='button'&&e.textContent===label).onclick()
    return {c,find,press,field,design:find(e=>e.ariaLabel==='Circuit in Verilog'),bench:find(e=>e.ariaLabel==='Testbench'),
      goal:find(e=>e.ariaLabel==='What the circuit should do'),text:()=>c.all().map(e=>e.textContent).join(' '),
      type(box,value){box.value=value;box.oninput({target:box})}}
  }
  const leave=p=>{p.c.isConnected=false;vm.runInContext('revision++',page)}
  const pause=()=>new Promise(resolve=>setTimeout(resolve,560))
  const tool=()=>disk({project:'',block:'',exercise:false})
  const unsaved=()=>vm.runInContext('hdlUnsaved.size',page)
  const saves=()=>calls.filter(([op])=>op==='hdl-save').length

  // An invalid count keeps the edit, says so and never reaches the disk as another number.
  let p=await open()
  p.type(p.field('Planned checks'),'0')
  p.type(p.design,'module edited; endmodule')
  await pause()
  assert.match(p.text(),/Not saved/)
  assert.match(p.text(),/positive whole number of planned checks/)
  assert.equal(saves(),0)
  leave(p)
  p=await open()
  assert.equal(p.design.value,'module edited; endmodule')
  assert.equal(p.field('Planned checks').value,'0')
  assert.match(p.text(),/Not saved/)
  // The exercise and a project have their own drafts.
  leave(p)
  const other=await open({project:'',block:'',exercise:true})
  assert.equal(other.design.value,base.design)
  assert.doesNotMatch(other.text(),/Not saved/)
  leave(other)
  const block=await open({project:'one',block:'b'})
  assert.equal(block.design.value,base.design)
  leave(block)
  p=await open()
  p.type(p.field('Planned checks'),'40')
  await pause()
  assert.doesNotMatch(p.text(),/Not saved/)
  assert.equal(tool().draft.design,'module edited; endmodule')
  assert.equal(tool().draft.expected_checks,40)
  assert.equal(unsaved(),0)

  // Text that the browser cannot read as a number does not come back as an empty, valid count.
  p.field('Planned checks').validity={badInput:true}
  p.type(p.field('Planned checks'),'')
  p.type(p.design,'module odd; endmodule')
  leave(p)
  p=await open()
  assert.match(p.text(),/Not saved/)
  assert.equal(tool().draft.expected_checks,40)
  p.type(p.field('Planned checks'),'')
  await pause()
  assert.equal(tool().draft.design,'module odd; endmodule')
  assert.ok(!('expected_checks' in tool().draft))

  // A blank clock leaves both the page and the answer as they were.
  tool().proposal=copy(answer)
  leave(p)
  p=await open()
  p.type(p.field('Clock (MHz)'),'')
  p.press('Use these files')
  await settle()
  assert.equal(p.design.value,'module odd; endmodule')
  assert.ok(p.find(e=>e.classList.contains('hdlOffer')).all().some(e=>e.textContent==='Not saved'))
  assert.ok(!calls.some(([op])=>op==='hdl-decide'))
  leave(p)
  p=await open()
  assert.equal(p.field('Clock (MHz)').value,'')
  assert.ok(p.find(e=>e.classList.contains('hdlOffer')))
  p.type(p.field('Clock (MHz)'),'25')
  // A save that the disk refuses keeps the answer too, and a second try keeps the earlier files.
  refuse='disk full'
  p.press('Use these files')
  await settle()
  assert.equal(tool().proposal.id,'p1')
  assert.match(p.text(),/Not saved.*disk full/)
  p.press('Use these files')
  await settle()
  leave(p)
  p=await open()
  assert.equal(p.design.value,answer.design)
  assert.ok(p.find(e=>e.classList.contains('hdlOffer')))
  assert.match(p.text(),/disk full/)
  refuse=''
  calls.length=0
  // A newer answer arrived meanwhile. Only the one on the page is taken, after its files are saved.
  tool().proposal={...answer,id:'p2'}
  p.press('Use these files')
  await settle()
  const order=calls.map(([op])=>op)
  assert.ok(order.indexOf('hdl-save')>=0&&order.indexOf('hdl-save')<order.indexOf('hdl-decide'))
  assert.equal(calls.find(([op])=>op==='hdl-decide')[1].proposal,'p1')
  assert.equal(tool().draft.design,answer.design)
  assert.equal(tool().draft.mhz,25)
  assert.equal(tool().proposal.id,'p2')
  assert.ok(p.find(e=>e.classList.contains('hdlOffer')))
  assert.equal(unsaved(),0)
  p.press('Back to my earlier files')
  await settle()
  assert.equal(tool().draft.design,'module odd; endmodule')
  // The decision itself can fail. The files are saved and the answer stays.
  refuseDecide=true
  p.press('Use these files')
  await settle()
  assert.equal(tool().draft.design,answer.design)
  assert.ok(p.find(e=>e.classList.contains('hdlOffer')))
  refuseDecide=false
  p.press('Discard')
  await settle()
  assert.equal(tool().proposal,null)
  assert.ok(!p.find(e=>e.classList.contains('hdlOffer')))

  // A copied project has its own pending answers, even with an identical ID.
  leave(p)
  const duplicate={project:'copy',block:'01',exercise:false}
  disk(duplicate).proposal=copy(answer)
  p=await open(duplicate)
  const clockLabel=p.find(e=>e.tagName==='label'&&e.textContent==='Clock (MHz)')
  assert.ok(p.find(e=>e.classList.contains('hdlOffer')))
  p.type(p.field('Clock (MHz)'),'10')
  await pause()
  assert.equal(disk(duplicate).draft.mhz,10)
  assert.equal(p.find(e=>e.tagName==='label'&&e.textContent==='Clock (MHz)'),clockLabel)
  leave(p)
  p=await open()

  // A slow save from a page that was left cannot land on a later edit or show an older text.
  let unlock
  gate=new Promise(resolve=>{unlock=resolve})
  calls.length=0
  p.type(p.design,'module first; endmodule')
  await pause()
  p.type(p.design,'module second; endmodule')
  leave(p)
  const next=await open(undefined,false)
  assert.equal(next.design.disabled,true)
  gate=null
  unlock()
  await settle()
  assert.equal(next.design.disabled,false)
  assert.equal(next.design.value,'module second; endmodule')
  next.type(next.design,'module third; endmodule')
  await pause()
  assert.equal(tool().draft.design,'module third; endmodule')
  // The timer of the page that was left finds that the new page owns the edit.
  assert.deepEqual(calls.filter(([op])=>op==='hdl-save').map(([,args])=>args.draft.design.split(/[ ;]/)[1]),['first','second','third'])
  assert.equal(unsaved(),0)

  // The last edit of a page is still saved after leaving it.
  next.type(next.goal,'a counter')
  leave(next)
  await pause()
  assert.equal(tool().draft.goal,'a counter')
  assert.equal(unsaved(),0)

  // A goal typed just before a refused test is saved, and the refusal stays in view.
  p=await open()
  p.type(p.goal,'a faster counter')
  refuseRun='Docker is not running'
  p.press('Test it')
  await settle()
  assert.equal(tool().draft.goal,'a faster counter')
  assert.match(p.text(),/Docker is not running/)

  // A copy into a project waits for the edits. It is not made from an older draft.
  calls.length=0
  p.type(p.field('Clock (MHz)'),'')
  p.press('Save to a project')
  await settle()
  assert.ok(!calls.some(([op])=>op==='hdl-keep'))
  assert.match(p.text(),/Enter a clock between/)
  leave(p)
  assert.equal(unsaved(),1)
  vm.runInContext('hdlUnsaved.clear()',page)

  // A copy out of the tools page and a chosen design must refer to the draft the user saw.
  {
    const server=page.hdlServer
    let copyBase=''
    const attempts=[]
    page.hdlServer=async(op,args)=>{
      if(op==='hdl-keep'){
        copyBase=args.base_version
        attempts.push(args.copy_id)
        if(attempts.length===1)throw Error('Lost reply')
        return {name:'Buffer'}
      }
      const result=await server(op,args)
      return op==='hdl-read'?{...result,draft_version:'seen'}:result
    }
    const draftPage=await open({project:'',block:'',exercise:true})
    await draftPage.press('Save to a project')
    await draftPage.press('Save to a project')
    await draftPage.press('Save to a project')
    assert.match(attempts[0],/^[A-Za-z0-9-]{12,64}$/)
    assert.equal(attempts[0],attempts[1])
    assert.notEqual(attempts[1],attempts[2])
    assert.equal(copyBase,'seen')
    leave(draftPage)
    page.hdlServer=server
    const chosen=await vm.runInContext(`(async()=>{
      const prior={api,project,blockId,state}
      try{
        project='Chip'
        blockId='22'
        state={blocks:[{id:blockId,brief:'Shift register'}]}
        let save
        api=async(op,args)=>{
          if(op==='hdl-read')return {draft_version:'seen',draft:{design:'',bench:''}}
          if(op==='hdl-save'){save=args;throw Error('conflict')}
          throw Error(op)
        }
        try{await writeInVerilog({options:[{name:'Option',reason:'Goal'}]},0)}
        catch(error){if(error.message!=='conflict')throw error}
        return [save.project,save.block,save.base_version]
      }finally{({api,project,blockId,state}=prior)}
    })()`,page)
    assert.deepEqual([...chosen],['Chip','22','seen'])
  }

  // The three module menus stay the same nodes through a save, with the focus and the choice of the reader.
  {
    const scope={project:'menus',block:'01',exercise:false},server=page.hdlServer
    let modules=['a','b'],proposal={...answer,id:'q1'}
    page.hdlServer=async(op,args)=>{
      const data=await server(op,args)
      if(op==='doctor'||!data?.found)return data
      // The server lists the module in use first, so its order follows the choice.
      const draft=args.draft||data.draft,top=draft.top||modules[0]
      data.found={modules,top,clocks:draft.clock?['clk',draft.clock]:['clk','ck2'],inputs:['clk','ck2','rst'],benches:['tb','tb2'],uses:true}
      return data
    }
    disk(scope).proposal=proposal
    const p=await open(scope),labels=['Main module','Clock signal','Testbench module']
    const menus=()=>labels.map(label=>p.field(label)),box=()=>p.find(e=>e.classList.contains('hdlChoices'))
    const first=menus(),options=first.map(m=>m.children),held=box().children
    assert.deepEqual(options.map(list=>list.map(o=>o.tagName)),[['a','b'],['clk','ck2','rst'],['tb','tb2']].map(l=>['Find it in the file',...l]))
    assert.ok(held.every(field=>!field.hidden))
    // The reader has the circuit of the answer open.
    const offer=p.find(e=>e.classList.contains('hdlOffer')),files=offer.all().find(e=>e.tagName==='details')
    files.open=true
    const choose=async(menu,value)=>{menu.value=value;menu.onchange();await pause()}
    await choose(first[0],'b')
    await choose(first[1],'rst')
    p.type(p.goal,'a counter')
    await pause()
    p.type(p.design,'module other; endmodule')
    await pause()
    assert.deepEqual(menus(),first)
    assert.equal(box().children,held)
    first.forEach((menu,i)=>assert.equal(menu.children,options[i],labels[i]))
    assert.deepEqual(first.map(m=>m.value),['b','rst',''])
    assert.deepEqual([disk(scope).draft.top,disk(scope).draft.clock],['b','rst'])
    assert.equal(p.find(e=>e.classList.contains('hdlOffer')),offer)
    assert.equal(files.open,true)
    // New modules change the names inside the menu that is already there, and a missing choice stays in view.
    modules=['a','c']
    p.type(p.design,'module c; endmodule')
    await pause()
    assert.deepEqual(menus(),first)
    assert.equal(first[0].value,'b')
    assert.deepEqual(first[0].children.slice(1).map(o=>o.tagName).sort(),['a','b','c'])
    assert.match(p.text(),/selected top module is missing/)
    // With one module left there is nothing to choose, but the menu does not vanish under the keyboard.
    modules=['c']
    document.activeElement=first[0]
    await choose(first[0],'')
    assert.equal(held[0].hidden,false)
    document.activeElement=null
    p.type(p.design,'module c; endmodule // one')
    await pause()
    assert.equal(held[0].hidden,true)
    // A different answer does replace the card.
    disk(scope).proposal={...answer,id:'q2',notes:'second'}
    p.press('Discard')
    await settle()
    assert.notEqual(p.find(e=>e.classList.contains('hdlOffer')),offer)
    assert.match(p.text(),/second/)
    page.hdlServer=server
    leave(p)
  }

  // A project that takes the name of a deleted one starts clean, and nothing late from the old one reaches it.
  {
    const scope={project:'amp',block:'01',exercise:false},same={project:'neighbour',block:'01',exercise:false}
    const at='amp/01/false',count=name=>vm.runInContext(name+'.size',page)
    const asks=[]
    let agree=false,known=['amp','neighbour'],made='amp',failDelete=''
    page.confirm=text=>{asks.push(text);return agree}
    page.projectServer=async(op,args={})=>{
      if(op==='state')return {projects:known}
      if(op==='project-delete'){if(failDelete)throw Error(failDelete);calls.push([op,args]);delete disks[at];return true}
      if(op==='create'||op==='project-copy'||op==='project-restore'){calls.push([op,args]);return made}
      return page.hdlServer(op,args)
    }
    const forget=name=>vm.runInContext(`forgetProject(${JSON.stringify(name)})`,page)
    const fresh=(op='project-copy')=>vm.runInContext(`api=projectServer;freshProject(${JSON.stringify(op)},{name:'amp'})`,page)
    const back=q=>q.find(e=>e.textContent==='Back to my earlier files')
    vm.runInContext('hdlUndo.clear();hdlAnswered.clear()',page)
    refuse=''
    refuseDecide=false

    // Take an answer in both projects, so that each one has an undo and an answered proposal.
    for(const one of [same,scope]){
      disk(one).proposal=copy(answer)
      const q=await open(one)
      q.press('Use these files')
      await settle()
      assert.equal(back(q).hidden,false)
      assert.ok(!q.find(e=>e.classList.contains('hdlOffer')))
      leave(q)
    }
    assert.equal(count('hdlUndo'),2)
    assert.equal(count('hdlAnswered'),2)

    // Delete it from its dialog. The last edit reaches the disk before the folder leaves the list.
    let q=await open(scope)
    q.type(q.goal,'typed just before')
    calls.length=0
    const remove=async()=>{
      const area=vm.runInContext(`(()=>{
        api=projectServer
        project='elsewhere'
        tab='Projects'
        refreshCatalog=async()=>{}
        state.catalog.groups=[]
        moveProject({name:'amp',title:'amp',category:'',auto:true})
        return $('body')
      })()`,page)
      const push=label=>area.all().find(e=>e.tagName==='button'&&e.textContent===label).onclick()
      push('Delete')
      await push('Delete project')
      await settle()
      return area
    }
    // A refused deletion forgets nothing.
    failDelete='Something is still running'
    const area=await remove()
    assert.ok(area.all().some(e=>e.textContent===failDelete))
    assert.equal(disk(scope).draft.goal,'typed just before')
    assert.equal(count('hdlUndo'),2)
    // An edit that cannot be saved needs a yes.
    failDelete=''
    q.type(q.field('Clock (MHz)'),'')
    calls.length=0
    await remove()
    assert.deepEqual(asks,['Discard this unsaved draft?'])
    assert.ok(!calls.some(([op])=>op==='project-delete'))
    assert.equal(unsaved(),1)
    agree=true
    await remove()
    assert.equal(calls.filter(([op])=>op==='project-delete').length,1)
    assert.equal(unsaved(),0)
    // The other project keeps its undo and its answer.
    assert.equal(count('hdlUndo'),1)
    assert.equal(count('hdlAnswered'),1)

    // The copy has the same design and the same proposal ID. The old page can still have a timer and buttons.
    asks.length=0
    disk(scope).proposal=copy(answer)
    assert.equal(await fresh(),'amp')
    calls.length=0
    q.type(q.design,'module stale; endmodule')
    await q.press('Test it')
    await pause()
    assert.ok(!calls.some(([,args])=>args.project==='amp'))
    assert.equal(unsaved(),0)
    leave(q)
    q=await open(scope)
    assert.equal(q.design.value,base.design)
    assert.equal(q.goal.value,'')
    assert.equal(back(q).hidden,true)
    assert.ok(q.find(e=>e.classList.contains('hdlOffer')))
    assert.doesNotMatch(q.text(),/Not saved/)

    // A slow save and a decision that end after the change leave no trace in the new project.
    let let_go
    gate=new Promise(resolve=>{let_go=resolve})
    q.press('Use these files')
    await settle()
    delete disks[at]
    disk(scope).proposal=copy(answer)
    forget('amp')
    calls.length=0
    gate=null
    let_go()
    await settle()
    assert.ok(!calls.some(([op])=>op==='hdl-decide'))
    assert.equal(disk(scope).proposal.id,'p1')
    leave(q)
    delete disks[at]
    disk(scope).proposal=copy(answer)
    q=await open(scope)
    assert.equal(back(q).hidden,true)
    assert.ok(q.find(e=>e.classList.contains('hdlOffer')))
    assert.equal(count('hdlUndo'),1)
    assert.equal(count('hdlAnswered'),1)

    // Another window deleted the project. Its unsaved edit is not dropped without a question, and a no creates nothing.
    refuse='No such project'
    q.type(q.goal,'only here')
    await pause()
    known=['neighbour']
    agree=false
    calls.length=0
    assert.equal(await fresh('create'),null)
    assert.equal(asks.length,1)
    assert.ok(!calls.some(([op])=>op==='create'))
    assert.equal(unsaved(),1)
    // While the project is on disk its edit is at no risk, so nothing is asked.
    known=['amp','neighbour']
    made='amp 2'
    assert.equal(await fresh('create'),'amp 2')
    assert.equal(asks.length,1)
    assert.equal(unsaved(),1)
    known=['neighbour']
    made={project:'amp',block:'01'}
    agree=true
    assert.equal((await fresh('create')).project,'amp')
    assert.equal(unsaved(),0)
    refuse=''
    leave(q)
    q=await open(same)
    assert.equal(back(q).hidden,false)
    assert.ok(!q.find(e=>e.classList.contains('hdlOffer')))
    leave(q)
  }
  // Replies that arrive late, earlier versions, and two windows on one draft.
  {
    const scope={project:'late',block:'01',exercise:false},where='late/01/false',server=page.hdlServer
    Element.prototype.scrollIntoView=()=>{}
    page.matchMedia??=()=>({matches:true})
    const markOf=draft=>'m:'+draft.design+'|'+draft.bench
    const stop={},files={},sent=[]
    let version=0,runs=[],run=null,busyRun=false,oldAsk=null
    const other=draft=>{Object.assign(disk(scope),{draft:copy(draft),version:'v'+(++version)})}
    const made=(draft,id='r1')=>({id,mark:markOf(draft),state:'Done',verdict:'pass',open:[],job:{top:'dut',clock:'clk',mhz:50,kit:'sky130A'},result:{}})
    const line=(id,draft)=>({id,mark:markOf(draft),verdict:'pass',mhz:50,clock:'clk',period_ns:4,began:0,layout:null})
    const found=()=>({modules:['dut'],top:'dut',clocks:['clk'],inputs:['clk'],benches:['tb'],uses:true})
    const reply=()=>{const store=disk(scope);return copy({draft:store.draft,found:found(),mark:markOf(store.draft),run,runs,proposal:store.proposal,draft_version:store.version})}
    const refused='Another window changed this draft.'
    page.hdlServer=async(op,args={})=>{
      if(op==='doctor')return {eda:[['Docker',true,'']],icarus:true}
      const store=disk(scope)
      store.version??='v'+(++version)
      args=copy(args)
      sent.push([op,args])
      if(op==='hdl-look')return {found:found(),mark:markOf(args.draft)}
      if(op==='hdl-files')return copy(files[args.run])
      if(op==='hdl-review')return {prompt:'',token:'t',files:true}
      if(op==='hdl-ask'){await stop.ask;return copy(oldAsk)}
      if(op==='hdl-read'){
        if(stop.readLost){stop.readLost=false;throw Error('Read failed')}
        const data=reply()
        if(busyRun&&stop.poll)await stop.poll
        return data
      }
      if(['hdl-save','hdl-run','hdl-layout'].includes(op)){
        if(stop.save)await stop.save
        if('base_version' in args&&args.base_version!==store.version)throw Error(refused)
        other(args.draft)
        if(stop.lost===op){stop.lost='';throw Error('Reply lost after saving')}
        if(op==='hdl-save')return {draft_version:store.version}
        run=made(args.draft)
        if(busyRun)run={...run,state:'Running',seconds:0,share:0,stages:[]}
      }
      return reply()
    }
    const real=vm.runInContext('({reviewAccounts,accountMap,accountText,modal,providerNotice,activityBox,workMeter})',page)
    page.workMeter=()=>{const m=vm.runInContext("el('div')",page);m.show=()=>{};m.isConnected=true;return m}
    Object.assign(page,{accounts_:{review:{prompt:'',token:'t',files:true},entries:[{}]}})
    vm.runInContext(`reviewAccounts=async()=>accounts_;accountMap=()=>({});accountText=()=>''
      providerNotice=()=>el('p');activityBox=()=>{const b=el('div');b.update=()=>{};return b}
      modal=(title,...nodes)=>{shownModal=nodes};var shownModal`,page)
    const layout=q=>q.all_('Build the layout')
    const start=async()=>{
      const q=await open(scope)
      q.all_=label=>q.c.all().filter(e=>e.tagName==='button'&&e.textContent===label)
      return q
    }
    const text=name=>'module '+name+'; endmodule',draft=name=>({...base,design:text(name)})
    const last=op=>sent.filter(([o])=>o===op).at(-1)[1]
    const button=(q,label)=>q.all_(label)[0]

    // The answer of a model was built on a draft that passed. The page holds a newer one, already saved.
    other(draft('one'))
    run=made(draft('one'))
    let q=await start()
    assert.equal(layout(q).length,1)
    assert.equal(layout(q)[0].disabled,false)
    oldAsk={...reply(),proposal:{...answer,id:'late1'}}
    stop.ask=new Promise(resolve=>{stop.askNow=resolve})
    q.type(q.goal,'a goal')
    await pause()
    await q.find(e=>e.textContent==='Ask a model to check it').onclick()
    await settle()
    const approve=vm.runInContext('shownModal',page).flatMap(n=>n.all?[n,...n.all()]:[]).find(e=>e.textContent==='Send')
    const asked=approve.onclick()
    q.type(q.design,text('two'))
    await pause()
    assert.equal(disk(scope).draft.design,text('two'))
    assert.equal(layout(q).length,0)
    stop.askNow()
    await asked
    await settle()
    assert.ok(q.find(e=>e.classList.contains('hdlOffer')))
    assert.equal(layout(q).length,0)
    assert.match(q.text(),/changed after this run/)
    // The same files again: the look for them brings the result back.
    q.type(q.design,text('one'))
    await pause()
    assert.equal(layout(q).length,1)
    assert.doesNotMatch(q.text(),/changed after this run/)

    // A read that began before an edit ends after its save.
    busyRun=true
    stop.poll=new Promise(resolve=>{stop.pollNow=resolve})
    await q.press('Test it')
    await settle()
    // The run has ended when the first poll reads it, and that reply is held.
    run=made(draft('one'))
    await new Promise(resolve=>setTimeout(resolve,950))
    assert.equal(sent.at(-1)[0],'hdl-read')
    busyRun=false
    q.type(q.design,text('three'))
    await pause()
    await new Promise(resolve=>setTimeout(resolve,950))
    assert.match(q.text(),/changed after this run/)
    stop.pollNow()
    await settle()
    assert.match(q.text(),/changed after this run/)
    assert.equal(layout(q).length,0)
    assert.equal(q.design.value,text('three'))
    leave(q)

    // Two versions brought back in a row, with edits between them. Every text can be reached again.
    disk(scope).proposal=null
    vm.runInContext('hdlUndo.clear();hdlAnswered.clear()',page)
    files.a=draft('a')
    files.b=draft('b')
    runs=[line('a',files.a),line('b',files.b)]
    run=made(files.b,'b')
    other(draft('untested'))
    q=await start()
    const bring=async n=>{q.all_('Bring back')[n].onclick();await settle()}
    const go=async label=>{q.press(label);await settle()}
    const backward='Back to my earlier files',forward='Forward to my later files'
    assert.equal(button(q,backward).hidden,true)
    assert.equal(button(q,forward).hidden,true)
    await bring(0)
    assert.equal(q.design.value,text('a'))
    q.type(q.design,text('edited'))
    await bring(1)
    assert.equal(q.design.value,text('b'))
    await go(backward)
    assert.equal(q.design.value,text('edited'))
    q.type(q.design,text('edited_again'))
    await go(backward)
    assert.equal(q.design.value,text('untested'))
    assert.equal(button(q,backward).hidden,true)
    await go(forward)
    assert.equal(q.design.value,text('edited_again'))
    // New files after going back do not erase the later ones.
    await go(backward)
    disk(scope).proposal=copy(answer)
    leave(q)
    q=await start()
    assert.equal(button(q,forward).hidden,false)
    q.press('Use these files')
    await settle()
    assert.equal(q.design.value,answer.design)
    const seen=[]
    while(!button(q,backward).hidden){await go(backward);seen.push(q.design.value)}
    assert.deepEqual(seen,['untested','b','edited_again'].map(text))
    while(!button(q,forward).hidden)await go(forward)
    assert.equal(q.design.value,answer.design)

    // The stack has an end. The oldest version goes only with a yes.
    const questions=[]
    let yes=false
    page.confirm=t=>{questions.push(t);return yes}
    const kept=()=>vm.runInContext('[...hdlUndo.values()].map(k=>k.back.length+k.forward.length).join()',page)
    vm.runInContext('hdlUndo.clear()',page)
    for(let i=0;i<20;i++){q.type(q.design,text('n'+i));await bring(0)}
    assert.equal(kept(),'20')
    assert.equal(questions.length,0)
    q.type(q.design,text('last'))
    await bring(0)
    assert.equal(questions.length,1)
    assert.equal(q.design.value,text('last'))
    assert.equal(kept(),'20')
    yes=true
    await bring(0)
    assert.equal(q.design.value,text('a'))
    assert.equal(kept(),'20')
    await go(backward)
    assert.equal(q.design.value,text('last'))
    await pause()

    // Each write names the version it started from. The version is read when its turn comes.
    leave(q)
    vm.runInContext('hdlUndo.clear()',page)
    runs=[]
    other(draft('shared'))
    run=made(draft('shared'))
    q=await start()
    const first=disk(scope).version
    stop.save=new Promise(resolve=>{stop.saveNow=resolve})
    q.type(q.design,text('queued'))
    await pause()
    q.type(q.design,text('shared'))
    await pause()
    stop.saveNow()
    stop.save=null
    await settle()
    const [one,two]=sent.filter(([op])=>op==='hdl-save').slice(-2).map(([,args])=>args.base_version)
    assert.equal(one,first)
    assert.notEqual(two,first)
    assert.doesNotMatch(q.text(),/Not saved/)
    let known=disk(scope).version
    await layout(q)[0].onclick()
    await settle()
    assert.equal(last('hdl-layout').base_version,known)
    known=disk(scope).version
    await q.press('Test it')
    await settle()
    assert.equal(last('hdl-run').base_version,known)
    known=disk(scope).version
    assert.equal(layout(q).length,1)

    // A reply lost after a write and a test refused after a write both
    // leave the next edit based on the exact contents now on disk.
    for(const action of ['hdl-save','hdl-run']){
      stop.lost=action
      q.type(q.goal,'first '+action)
      if(action==='hdl-run')await q.press('Test it')
      await pause()
      assert.equal(stop.lost,'')
      q.type(q.goal,'next '+action)
      await pause()
      assert.equal(disk(scope).draft.goal,'next '+action)
      assert.equal(unsaved(),0)
      assert.doesNotMatch(q.text(),/Another window changed/)
    }
    stop.lost='hdl-save'
    stop.readLost=true
    q.type(q.goal,'a save and a read both lost')
    await pause()
    assert.equal(unsaved(),1)
    leave(q)
    stop.readLost=true
    q=await start()
    assert.equal(q.goal.disabled,true)
    assert.equal(unsaved(),1)
    await button(q,'Retry').onclick()
    await settle()
    assert.equal(q.goal.disabled,false)
    assert.equal(q.goal.value,'a save and a read both lost')
    q.type(q.goal,'typing after reconnecting')
    await pause()
    assert.equal(unsaved(),0)
    assert.equal(disk(scope).draft.goal,'typing after reconnecting')
    known=disk(scope).version

    // Another window saved. A goal typed here is refused, stays, and closes the layout.
    other({...draft('shared'),goal:'theirs'})
    q.type(q.goal,'mine')
    await pause()
    assert.equal(last('hdl-save').base_version,known)
    assert.match(q.text(),/Not saved.*Another window changed this draft/)
    assert.equal(layout(q).length,0)
    assert.equal(button(q,'Test it').disabled,true)
    assert.equal(q.goal.value,'mine')
    // A copy of all of it can be kept outside Studio.
    const realSave=page.saveFile,savedFiles=[]
    page.saveFile=(...args)=>savedFiles.push(args)
    q.type(q.field('Planned checks'),'0')
    await pause()
    button(q,'Save a local copy').onclick()
    page.saveFile=realSave
    assert.equal(savedFiles[0][1],'silico-verilog-draft.txt')
    for(const part of ['mine',text('shared'),base.bench,'Clock (MHz): 50','Planned checks: 0'])assert.ok(savedFiles[0][0].includes(part),part)
    q.type(q.field('Planned checks'),'')
    await pause()
    // Neither a new page nor another try takes the newer version as its own.
    leave(q)
    q=await start()
    assert.equal(q.goal.value,'mine')
    assert.equal(last('hdl-save').base_version,known)
    assert.match(q.text(),/Another window changed this draft/)
    await button(q,'Save again').onclick()
    await settle()
    assert.equal(last('hdl-save').base_version,known)
    assert.equal(disk(scope).draft.goal,'theirs')
    assert.equal(unsaved(),1)
    leave(q)

    // A test that meets a newer draft keeps the edit too, and writes nothing.
    vm.runInContext('hdlUnsaved.clear()',page)
    q=await start()
    assert.equal(q.goal.value,'theirs')
    known=disk(scope).version
    other(draft('elsewhere'))
    await q.press('Test it')
    await settle()
    assert.equal(last('hdl-run').base_version,known)
    assert.equal(last('hdl-save').base_version,known)
    assert.equal(disk(scope).draft.design,text('elsewhere'))
    assert.equal(q.design.value,text('shared'))
    assert.equal(layout(q).length,0)
    assert.match(q.text(),/Not saved/)
    leave(q)

    // Nothing of it outlives the project.
    assert.ok(vm.runInContext("[...hdlBases.keys()].some(k=>hdlOwner(k)==='late')",page))
    vm.runInContext("hdlForget('late')",page)
    assert.ok(!vm.runInContext("[...hdlBases.keys(),...hdlUnsaved.keys()].some(k=>hdlOwner(k)==='late')",page))
    // A server without versions gets none.
    assert.ok(calls.filter(([op])=>op==='hdl-save').every(([,args])=>!('base_version' in args)))
    page.realHelpers=real
    vm.runInContext('({reviewAccounts,accountMap,accountText,modal,providerNotice,activityBox,workMeter}=realHelpers)',page)
    page.hdlServer=server
    delete Element.prototype.scrollIntoView
    delete disks[where]
  }
  delete Element.prototype.valueAsNumber

  // A page without the Verilog script can still create a project.
  {
    const text=readFileSync(new URL('projects.js',root),'utf8'),from=text.indexOf('const mayForget'),to=text.indexOf('function newProject(')
    assert.ok(from>=0&&to>from)
    const bare=vm.createContext({api:async()=>'one'})
    assert.equal(await vm.runInContext(text.slice(from,to)+"\nfreshProject('create',{name:'one'})",bare),'one')
  }

  // The browser asks before it closes a page with unsaved edits, and only then.
  const heard={},alone=vm.createContext({window:{addEventListener:(name,fn)=>{heard[name]=fn}}})
  vm.runInContext(readFileSync(new URL('verilog.js',root),'utf8'),alone)
  let asked=0
  const closing={preventDefault(){asked++}}
  heard.beforeunload(closing)
  assert.equal(asked,0)
  vm.runInContext("hdlUnsaved.set('page',{})",alone)
  heard.beforeunload(closing)
  assert.equal(asked,1)
}
