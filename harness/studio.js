const rfFamily=name=>state?.rf?.[name]?.family||name
// The fixed test of an RF circuit as the server describes it. Saved pages and tests may know less, so the usual one fills in.
const rfFacts=name=>({ghz:5.8,volts:1.2,points:61,sweep:[.5,12],stability:[1991,.1,20],...state?.rf?.[name]})
const rfVolts=name=>rfFacts(name).volts===2?'2.0 V':rfFacts(name).volts+' V'
const rfGHzOf=name=>state?.rf?.[name]?.ghz??5.8
const isRF=name=>state?.rf?Object.hasOwn(state.rf,name):Object.hasOwn(rfDrawings,name)
const rfNames=()=>Object.keys(state.rf||state.tasks).filter(isRF)
const rfTitle=name=>rfFamily(name).toUpperCase()+' · '+rfGHzOf(name)+' GHz'
const amplifier=name=>['lna','pa'].includes(rfFamily(name))
const $ = id => document.getElementById(id)
const isPhotonic=name=>['mzi','wdm4'].includes(name)
const titles = {wdm4:'Four-channel wavelength demultiplexer', mzi:'Mach–Zehnder interferometer', lna:'Low-noise amplifier', pa:'Power amplifier', spdt:'SPDT switch', ota:'Operational transconductance amplifier', mul16:'16 × 16 multiplier'}
const opticalDefaults={pass_nm:1550,stop_nm:1560,tolerance_nm:10}
let optical={...opticalDefaults}
let supply=null, clock=null
let priority='', temperatures=[], em=false
// The tested version that the next run starts from, instead of the original circuit.
let startFrom=null
let state, task='mul16', files=[], limits=[], tab='Overview', profile=''
function el(tag,text='',cls=''){
  const e=document.createElement(tag)
  e.textContent=text
  e.className=cls
  return e
}
function button(text,fn,cls=''){
  const b=el('button',text,cls)
  b.onclick=fn
  return b
}
function row(...children){
  const r=el('div','','row')
  r.append(...children)
  return r
}
// A text box drops what goes past its limit without a sign, so it says when it is nearly full.
function lengthNote(box){
  const note=el('small','','lengthNote')
  note.setAttribute?.('role','status')
  const show=()=>{
    const n=box.value.length,max=box.maxLength
    if(!(max>0)||n<max*0.9||!box.parentNode){note.remove?.();return}
    note.textContent=n>=max?'This box is full at '+grouped(max)+' characters. A longer text is cut at this point.':grouped(n)+' of '+grouped(max)+' characters used.'
    if(note.previousSibling!==box)box.after(note)
  }
  box.addEventListener?.('input',show)
  box.addEventListener?.('focus',show)
  return box
}
async function api(op,args={}){
  const request={op,project,block:blockId,...args}
  // Opening a project reads its current identity. An action from an already open
  // page must not follow the folder name into a replacement project.
  if(request.project&&!(op==='state'&&'project' in args)){
    const item=projectEntry(request.project)
    if(item&&'project_id' in item)request.project_id=item.project_id
  }
  if(op==='hdl-keep'&&request.to&&!('to_project_id' in request)){
    request.to_project_id=projectEntry(request.to)?.project_id
  }
  const res=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(request)})
  const value=await res.json()
  if(!res.ok) throw Error(value)
  return value
}
// One run at a time. While another one goes on, a button that starts a run looks closed and says why.
const starters=new Set()
let holding='',holdTimer=0
function showHold(){
  for(const b of starters){
    if(holding)b.setAttribute('aria-disabled','true')
    else b.removeAttribute?.('aria-disabled')
    const host=b.parentElement
    if(!host)continue
    const note=host.querySelector(':scope>.holdNote')
    if(!holding)note?.remove()
    else if(note)note.textContent=say(holding)
    else host.append(el('small',say(holding),'holdNote'))
  }
}
async function askHold(){
  clearTimeout(holdTimer)
  const reason=await api('busy').catch(()=>'')
  for(const b of starters)if(!b.isConnected)starters.delete(b)
  holding=typeof reason==='string'?reason:''
  showHold()
  clearTimeout(holdTimer)
  if(holding&&starters.size)holdTimer=setTimeout(askHold,2500)
}
function starts(b){
  const go=b.onclick
  b.onclick=(...args)=>{
    if(!holding)return go(...args)
    return askHold()
  }
  starters.add(b)
  if(starters.size===1||!holding){clearTimeout(holdTimer);holdTimer=setTimeout(askHold,0)}
  return b
}
const starter=(text,fn,cls)=>starts(button(text,fn,cls))
window.onunhandledrejection=e=>{
  const msg=e.reason.message
  if(!$('modal').open&&(tab==='Layout'||tab==='RF results'||tab==='Simulation'||tab==='Fabrication'||inLab()))modal('Check this request',el('p',msg,'caution'))
  else $($('modal').open?'error':'notice').textContent=msg
}
// A field with a maximum cuts what is pasted without a word, so the page says it.
document.addEventListener?.('paste',event=>{
  const field=event.target,most=field?.maxLength,text=event.clipboardData?.getData('text')||''
  if(!(most>0)||field.value.length-(field.selectionEnd-field.selectionStart)+text.length<=most)return
  pageNote(say('The end of your text was cut. This field takes up to')+' '+grouped(most)+' '+say('characters')+'.')
})
function modal(title,...items){
  $('heading').textContent=title
  $('body').replaceChildren(...items)
  $('error').textContent=''
  $('modal').showModal()
}
$('close').onclick=()=>$('modal').close()
$('skip').onclick=()=>$('content').focus()
const promptHints={
  ota:'Increase bandwidth by resizing the input pair. Keep the mirror matched and explain the power tradeoff.',
  lna:'Try to reduce noise while keeping gain above 15 dB. Explain the matching tradeoff.',
  pa:'Retune the output network for higher efficiency and check the worst power corner.',
  spdt:'Reduce insertion loss in both switch states without losing isolation.',
  mul16:'Try a different pipeline split. Check latency and compare area with the baseline.',
  mzi:'Adjust the arm lengths to improve contrast at the selected wavelengths.',
  wdm4:'Improve worst-channel isolation by tuning the three optical path differences.'
}
const configurations=new Map()
// Tasks added with `chip new-task` describe themselves in task.toml. They have no guided trials or layout flow.
const builtIn=name=>rfFamily(name) in titles
const titleOf=name=>isRF(name)&&rfFamily(name)!==name?titles[rfFamily(name)]+' · '+rfGHzOf(name)+' GHz':titles[name]||state.tasks[name]?.title||name
const hintFor=name=>rfFacts(name).bipolar?promptHints.lna.replace('15 dB','18 dB'):promptHints[rfFamily(name)]||state.tasks[name]?.hint||'Describe a design change.'
const knownTrials=name=>state?.known?.[name]||0
const sizable=name=>!!state?.tasks?.[name]?.sizing
// A project opens designs of any circuit, so a metric is looked up in every installed test.
const metricLabel=m=>m==='area_um2'&&[task,typeof activeBlock==='function'&&state?.blocks?activeBlock()?.bench:''].some(n=>state?.matched?.includes(n))?'area of the devices alone, W × L':metricLabels[m]||state?.tasks?.[task]?.metrics?.[m]||Object.values(state?.tasks||{}).find(t=>t.metrics?.[m])?.metrics[m]
const shortNames={ota:'Analog amplifier',mul16:'Multiplier',mzi:'Interferometer',wdm4:'Demultiplexer',lna:'Low-noise amp',pa:'Power amp',spdt:'RF switch'}
const projectEntry=name=>state?.catalog?.items?.find(item=>item.name===name)
function draftScope(name){
  const id=name&&projectEntry(name)?.project_id
  return id?['project',id]:name
}
const draftKey=(scope,block,id=blockId,old=legacy)=>JSON.stringify([draftScope(scope),id,old,block])
// Project creation saves only the provider name. Keep subsequent choices in
// this tab for this design, including switches between Assistant and Verilog.
const designProviders=new Map()
const runProviders=new Map()
function designProvider(scope=project,id=blockId){
  const choice=designProviders.get(draftKey(scope,'provider',id,false))||
    projectEntry(scope)?.design_provider||(scope?'codex':$('agents').value?.split(',')[0])
  return ['codex','claude','antigravity'].includes(choice)?choice:'codex'
}
// An explicit run selection can be local or alternate several providers.
// Follow the design choice only until the user sets a separate run model.
function runProvider(){
  return runProviders.get(draftKey(project,'run-provider'))||designProvider()
}
function rememberRunProvider(){
  if(project&&blockId&&!legacy)runProviders.set(draftKey(project,'run-provider'),$('agents').value)
}
function changeDesignProvider(key,value){
  designProviders.set(key,value)
  if(project&&blockId&&!legacy&&key===draftKey(project,'provider',blockId,false)){
    $('agents').value=runProvider()
  }
}
const effortNames={low:'Low',medium:'Medium',high:'High',xhigh:'Extra high',max:'Max'}
const timeoutNames={150:'2½ min',300:'5 min',600:'10 min',900:'15 min'}
// The next longer time for a model call, or nothing after the longest.
const longerTime=seconds=>Object.keys(timeoutNames).map(Number).sort((a,b)=>a-b).find(s=>s>seconds)
const modelStore='silico-models-v1'
let preferences={models:{},timeout:150}
try{
  const saved=JSON.parse(window.localStorage.getItem(modelStore))
  if(saved&&saved.models&&timeoutNames[saved.timeout])preferences=saved
}catch{}
const configFor=name=>preferences.models[name]||{}
const forRun=agents=>Object.fromEntries(agents.split(',').filter(n=>Object.keys(configFor(n)).length).map(n=>[n,configFor(n)]))
const settingText=(config={},fallback='Provider default')=>[config.model,effortNames[config.effort]].filter(Boolean).join(' · ')||fallback
const setupLabel=name=>['Model setup',settingText(configFor(name),'')].filter(Boolean).join(' · ')
function savePreferences(){
  try{window.localStorage.setItem(modelStore,JSON.stringify(preferences))}catch{}
  const assistant=$('content').querySelector('.assistSetup')
  if(assistant)assistant.textContent=setupLabel($('content').querySelector('[data-role=model]').value)
  dirty()
}
async function configureModel(box,name){
  const area=group('modelFields')
  const note=el('small','Loading models…')
  const reset=button('Reset',()=>{
    delete preferences.models[name]
    savePreferences()
    draw()
  },'link')
  const refresh=button('Refresh models',()=>load(true),'link')
  const controls=row(note,refresh,reset)
  note.setAttribute('role','status')
  box.insertBefore(area,box.querySelector('.providerActions'))
  area.after(controls)
  let catalog={'':[]},failure=''
  function draw(){
    const config=configFor(name),model=el('select'),effort=el('select')
    const field=(title,input)=>{
      const label=el('label',title)
      input.ariaLabel=names[name]+' '+title
      label.append(input)
      return label
    }
    const selected=config.model||''
    const levels=Object.hasOwn(catalog,selected)?catalog[selected]:[]
    const invalid=!Object.hasOwn(catalog,selected)||config.effort&&!levels.includes(config.effort)
    for(const id of Object.keys(catalog)){
      const title=id.replace(/-(low|medium|high|xhigh|max)$/,(s,k)=>' · '+effortNames[k])
      model.add(new Option(title||'Provider default',id))
    }
    if(!Object.hasOwn(catalog,selected))model.add(new Option(selected+' (unavailable)',selected))
    model.value=selected
    effort.add(new Option('Default',''))
    for(const level of levels)effort.add(new Option(effortNames[level],level))
    effort.value=config.effort||''
    model.onchange=()=>{
      const next={model:model.value}
      if(Object.hasOwn(catalog,model.value)&&catalog[model.value].includes(config.effort))next.effort=config.effort
      preferences.models[name]=next
      savePreferences()
      draw()
    }
    effort.onchange=()=>{
      preferences.models[name]={model:model.value,effort:effort.value}
      savePreferences()
      draw()
      area.querySelector('label:last-child select')?.focus()
    }
    area.replaceChildren(field('Model',model))
    if(levels.length)area.append(field('Reasoning',effort))
    note.textContent=failure||(invalid?'Saved choice unavailable. Reset or select a supported model.':name==='local'?'Served by the model server on this computer. Larger models propose better changes and answer slower.':name==='antigravity'?'The model variant sets reasoning effort.':name==='claude'?'These examples come from the installed Claude CLI. Your account may offer different models.':'Higher effort may take longer and use more quota.')
    note.className=invalid||failure?'caution':''
    reset.hidden=!config.model&&!config.effort
  }
  async function load(force){
    if(refresh.disabled)return
    refresh.disabled=true
    note.textContent='Loading models…'
    failure=''
    try{catalog=await api('model-catalog',{name,refresh:force})}
    catch(err){catalog={'':[]};failure=err.message}
    finally{refresh.disabled=false}
    draw()
  }
  await load(false)
}

function selection(){
  const budget_usd=Number($('spendCap').value),call_usd=Number($('callCost').value)
  const research={minutes:Number($('minutes').value),patience:Number($('patience').value),target:$('target').value?$('target').valueAsNumber:null,review:$('second').checked,...(sizable(task)&&Number($('tune').value)?{tune:Number($('tune').value)}:{}),...(budget_usd||call_usd?{budget_usd,call_usd}:{})}
  return {task,files,limits,priority,models:forRun($('agents').value),prompt:$('prompt').value,...(task==="mzi"?{optical:{...optical}}:{}),temperatures,supply,clock,em,research,agents:$('agents').value,iters:Number($('iters').value),...(startFrom?{start:startFrom}:{})}
}
function selectTask(next){
  researchOnly=false
  if(tab==='Limits'&&$('content').querySelector('[data-pending]')&&!confirm('Discard unapplied footprint changes?'))return false
  if(task===next){tab='Overview';render();return true}
  configurations.set(draftKey(project,task),selection())
  const previous=configurations.get(draftKey(project,next))
  choose(previous||{task:next,files:[],limits:[],agents:$('agents').value,iters:1})
  return true
}
function choose(data,name='',view='Overview'){
  optical={...opticalDefaults,...data.optical}
  supply=data.supply??null
  clock=data.clock??null
  em=data.task==='lna'&&!!data.em
  priority=data.priority||''
  temperatures=data.temperatures||[]
  selectedBuild=''
  for(const key of ['minutes','patience','target'])$(key).value=data.research?.[key]??(key==='target'?'':0)
  $('second').checked=!!data.research?.review
  $('tune').value=data.research?.tune??0
  $('spendCap').value=data.research?.budget_usd??0
  $('callCost').value=data.research?.call_usd??0
  task=data.task
  startFrom=data.start||null
  selectedJob=''
  $('prompt').value=data.prompt??''
  $('prompt').placeholder='Example · '+hintFor(task)
  files=[...data.files]
  limits=[...data.limits]
  $('agents').value=data.agents
  $('iters').value=data.iters
  profile=name
  tab=view
  render()
}
function counts(){
  const data=selection()
  $('allowance').textContent=allowance(data)
  $('second').disabled=!data.agents.includes(',')
  showReadiness()
  $('startFrom').hidden=!startFrom
  if(startFrom)$('startFrom').replaceChildren(el('span','Starts from the best version tested so far.'),button('Use the original circuit',()=>{startFrom=null;dirty()},'link'))
  $('count').textContent='Review before sharing · '+files.length+' selected file'+(files.length===1?'':'s')+' · '+limits.length+' extra limit'+(limits.length===1?'':'s')
  $('attach').textContent=files.length?'Files ('+files.length+')':'+ Files'
  $('setLimits').textContent=limits.length?'Limits ('+limits.length+')':'Limits'
}
function dirty(){
  profile=''
  $('profiles').value=''
  counts()
  rememberLimits()
}
// The limits and the objective of a design are kept on disk, so a reload or another browser shows the same ones.
function rememberLimits(){
  const b=activeBlock()
  if(!project||!b?.bench||b.bench!==task||legacy)return
  const now=JSON.stringify({limits,priority})
  if(now===(b.kept??=JSON.stringify(startingLimits(b,state))))return
  b.kept=now
  const args={project,block:blockId,...JSON.parse(now)}
  selectionWrite=selectionWrite.catch(()=>{}).then(()=>api('select-limits',args))
}
// Another tab may have changed the limits of this design since this one read them.
async function syncLimits(){
  const b=activeBlock()
  if(!project||!b?.bench||b.bench!==task||legacy||state.study)return
  await selectionWrite.catch(()=>{})
  const where=project+'/'+blockId,fresh=await api('state'),now=fresh.blocks.find(x=>x.id===b.id)
  if(!now||where!==project+'/'+blockId||b!==activeBlock())return
  const held=startingLimits(now,fresh),text=JSON.stringify(held),before=JSON.stringify(state.tasks[task])
  state.tasks[task]=fresh.tasks[task]
  const moved=text!==(b.kept??=JSON.stringify(startingLimits(b,state)))
  if(moved){
    Object.assign(b,{chosen:now.chosen,kept:text})
    limits=[...held.limits]
    priority=held.priority
    counts()
  }
  if(tab==='Limits'&&(moved||before!==JSON.stringify(state.tasks[task]))&&!$('content').querySelector('[data-pending]')&&!$('content').contains(document.activeElement))render()
}
window.addEventListener?.('focus',()=>syncLimits().catch(()=>{}))
function startingLimits(b,from){
  if(b?.bench&&b.chosen?.bench===b.bench)return {limits:b.chosen.limits,priority:b.chosen.priority}
  return {limits:b?.defaults?.limits||[],priority:from.wanted||''}
}
$('iters').oninput=dirty
$('agents').onchange=()=>{
  rememberRunProvider()
  if(!$('agents').value.includes(','))$('second').checked=false
  dirty()
  showReadiness()
}
$('budget').oninput=dirty
$('prompt').oninput=dirty
function visit(next){
  if(tab==='Limits'&&$('content').querySelector('[data-pending]')&&!confirm('Discard unapplied footprint changes?'))return
  tab=next
  render()
}
$('research').onclick=()=>visit('Research')
$('attach').onclick=()=>visit('Context')
$('setLimits').onclick=()=>visit('Limits')
$('newRun').onclick=()=>{
  visit('Overview')
  if(tab==='Overview')$('prompt').focus()
}
$('advanced').onclick=()=>{
  const section=$('settings')
  section.hidden=!section.hidden
  $('advanced').setAttribute('aria-expanded',!section.hidden)
}
$('profiles').onchange=e=>{
  const name=e.target.value
  if(name){
    const data=state.profiles[name]
    for(const agent of data.agents.split(','))preferences.models[agent]=data.models?.[agent]||{}
    choose(data,name)
    rememberRunProvider()
  }
  else choose({task,files:[],limits:[],agents:$('agents').value,iters:1})
}
$('save').onclick=async()=>{
  const name=prompt('Profile name',profile)
  if(!name || (Object.hasOwn(state.profiles,name)&&!confirm('Replace this profile?')))return
  profile=await api('save',{name,data:selection()})
  state=await api('state')
  render()
}
async function read(name){
  const english=await api('read',{task,name})
  // A task description has a translation for people. The model always receives the English text.
  const other=task&&name==='spec.md'&&language!=='en'?await api('read',{task,name,lang:language}):english
  if(other===english){
    const lookup=typeof abstractLookup==='function'?abstractLookup(name,english):null
    return modal(name,...(lookup?[lookup]:[]),el('pre',english))
  }
  const text=el('pre',other),note=el('small','Translation for reading. The model receives the English text.')
  const flip=button('Show the English text',()=>{
    const translated=text.textContent===other
    text.textContent=translated?english:other
    flip.textContent=translated?'Show the translation':'Show the English text'
    note.hidden=translated
  })
  modal(name,row(note,flip),text)
}
let selectionWrite=Promise.resolve()
function rememberFiles(){
  dirty()
  if(!project||!blockId)return
  const args={project,block:blockId,files:[...files]}
  activeBlock().selected_files=args.files
  selectionWrite=selectionWrite.catch(()=>{}).then(()=>api('select-files',args))
  return selectionWrite
}
async function addToLibrary(name,select){
  if(!state.files.includes(name))state.files.push(name)
  if(select&&!files.includes(name)){
    files.push(name)
    await rememberFiles()
  }
  render()
}
function reuseLibrary(attach=false){
  attach=attach===true&&!!blockId
  const source=el('select'),list=group('sourceList')
  source.ariaLabel='Source library'
  source.add(new Option('Examples',''))
  for(const name of state.projects)if(name!==project)source.add(new Option(name,name))
  async function load(){
    const scope=source.value
    list.replaceChildren(el('p','Loading saved files…'))
    const other=await api('state',{project:scope,block:''})
    if(source.value!==scope||!list.isConnected)return
    list.replaceChildren()
    for(const name of other.files.filter(n=>!other.starters.includes(n))){
      const saved=state.files.includes(name)
      const copy=button(saved?'Name in use':attach?'Copy & attach':'Copy',async()=>{
        copy.disabled=true
        try{
          const added=await api('copy-library',{source:scope,name})
          if(!copy.isConnected)return
          await addToLibrary(added,attach)
          copy.textContent=attach?'Attached':'Copied'
        }catch(e){copy.disabled=false;throw e}
      })
      copy.disabled=saved
      list.append(row(el('span',name),copy))
    }
    if(!list.children.length)list.append(el('p','No personal files in this library.'))
  }
  source.onchange=load
  modal('Reuse saved files',el('p','Copy a local file into '+titled(project)+(attach?' and select it for review. The original stays in its library.':'. The original stays in its library. Copies are not selected for sharing.')),source,list)
  return load()
}
function add(){
  const path=el('input'),note=el('textarea'),upload=el('input')
  path.placeholder='RF/Bias guidance.md'
  note.placeholder='Write instructions here, or choose files below.'
  note.rows=6
  upload.type='file'
  upload.multiple=true
  upload.onchange=()=>{path.placeholder='Folder, e.g. References'}
  modal('Add context',el('label','File name for a note, or folder for uploads'),path,note,fileButton(upload,'Choose files'),
    el('p','PDFs are converted to text. Use excerpts up to 80 KB each. Attach trusted material only.'),
    button(task||blockId?'Add & select':'Add to library',async()=>{
      if(note.value && upload.files.length)throw Error('Choose either a note or uploads.')
      const entries=upload.files.length ? [...upload.files].map(f=>[path.value?path.value+'/'+f.name:f.name,f]) : [[path.value,new Blob([note.value])]]
      for(const [name,file] of entries){
        if(file.size>11000000)throw Error('Choose a smaller file.')
        const data=await new Promise((resolve,reject)=>{
          const reader=new FileReader()
          reader.onload=()=>resolve(reader.result.split(',')[1])
          reader.onerror=reject
          reader.readAsDataURL(file)
        })
        const added=await api('add',{name,data})
        await addToLibrary(added,!!task||!!blockId)
      }
      $('modal').close()
    },'primary'))
}
function context(c){
  const head=el('header')
  head.append(el('h2','Files for the model'),row(button('Find papers',()=>visit('Research')),button('Add files or note',add)))
  if(project)head.append(button('Reuse saved files',reuseLibrary))
  if(task||blockId)c.append(head,el('p',blockId?'Checked files are remembered for this design. Review the selection before sending it to a model.':'Selected files guide each model iteration. Use Limits for requirements that the evaluator must check.'))
  if(task)c.append(el('h3','Always included'),row(...['program.md','spec.md','task.toml'].map(n=>button(n,()=>read(n)))))
  else if(!blockId){
    head.querySelector('h2').textContent='Project library'
    c.append(head,el('p','Available to all designs in this project. Select files inside a model experiment to include them in its review.'))
  }
  const domain=state.tasks[task]?.domain
  const rank=g=>g==='References'?-1:g.toLowerCase()===domain?0:g==='Method'?1:2
  const groups=new Set(state.files.map(n=>n.includes('/')?n.slice(0,n.lastIndexOf('/')):'Library'))
  for(const group of [...groups].sort((a,b)=>rank(a)-rank(b))){
    const panel=el('div','','panel')
    c.append(el('h3',group),panel)
    for(const n of state.files.filter(n=>(n.includes('/')?n.slice(0,n.lastIndexOf('/')):'Library')===group)){
      const line=el('div','','item'),box=el('input'),label=el('label',n.split('/').pop())
      box.type='checkbox'
      box.id=label.htmlFor='file-'+state.files.indexOf(n)
      box.checked=files.includes(n)
      box.onchange=()=>{
        files=box.checked?[...files,n]:files.filter(f=>f!==n)
        guideProject(activeBlock())
        return rememberFiles()
      }
      if(!task&&!blockId)box.hidden=true
      line.append(box,label,button('Read',()=>read(n),'link'))
      panel.append(line)
    }
  }
}
function objectiveFor(t,p){
  return p?{metric:p,direction:state.priorities[task][p]}:t.objective
}
function rules(c,t){
  const goal=el('select')
  goal.ariaLabel='Objective'
  goal.add(new Option(goalText(t.objective),''))
  for(const [metric,direction] of Object.entries(state.priorities[task]||{}))goal.add(new Option(goalText({metric,direction}),metric))
  goal.value=priority
  goal.onchange=()=>{
    priority=goal.value
    $('target').value=''
    dirty()
    updateGoal()
  }
  const specs=group('panel footprint',el('h3','Test conditions'),row(el('b',t.pdk),goal))
  function condition(name,current,min,max,assign,placeholder="Optional"){
    const e=el('input')
    e.type='number'
    e.min=min
    e.max=max
    e.step='any'
    e.value=current??''
    e.ariaLabel=name
    e.placeholder=placeholder
    e.oninput=()=>{assign(e.value?e.valueAsNumber:null);dirty()}
    specs.append(row(el('small',name),e))
  }
  // What the test holds fixed, and what the request asks instead.
  const fixed=el('ul','','conditionList')
  for(const r of t.conditions||[]){
    if(task==='mzi'&&r.key.endsWith('_nm'))continue // Its wavelengths are set below.
    const item=el('li','',r.same?'':'unlike')
    item.append(el('span',r.label),el('b',sayRange(r.tested)),...(r.same?r.range?[el('small',say('Your request can choose it, from')+' '+r.range.join(' '+say('to')+' ')+'.')]:[]:[el('small',say('Your request says')+' '+sayRange(r.asked)+'. '+say('This test does not use it.'),'caution')]))
    fixed.append(item)
  }
  if(fixed.children.length)specs.append(fixed)
  if(state.source?.includes(task)||['mul16','crc32','popcount32'].includes(task))specs.append(el('p','The clock period comes from the gates alone, at a typical chip. The wires of a layout make it longer.'))
  specs.append(button('Read the full test description',()=>read('spec.md'),'link'))
  if(task==='wdm4'){
    specs.append(el('p','Fixed 900 × 740 µm design. Four wavelengths from 1542.5 to 1557.5 nm, 5 nm apart. Each trial checks three wavelengths per channel and nine differential path settings.'))
  }else if(task==='mzi'){
    specs.append(el('p','Separate two channels at least 0.25 nm apart. The sweep checks the nominal path and both extremes of the length tolerance.'))
    for(const [key,name] of [['pass_nm','Pass wavelength (nm)'],['stop_nm','Stop wavelength (nm)'],['tolerance_nm','Path tolerance ± (nm)']]){
      const length=key==='tolerance_nm'
      condition(name,optical[key],length?0:1500,length?100:1600,v=>optical[key]=v??opticalDefaults[key],String(opticalDefaults[key]))
    }
  }else if(task==='ota'){
    const extra=el('input')
    extra.value=temperatures.join(', ')
    extra.placeholder='e.g. 0, 60, 85'
    extra.ariaLabel='Additional temperatures'
    extra.oninput=()=>{
      temperatures=extra.value.trim()?extra.value.split(',').map(x=>x.trim()?Number(x):null):[]
      dirty()
    }
    specs.append(el('p','1.8 V · 2 pF · TT, SS, FF, SF and FS at 27 °C plus TT at −40 and 125 °C.'),row(el('small','Extra TT temperatures (°C)'),extra))
    condition('Extra TT supply at 27 °C (V)',supply,1.6,1.79999,v=>supply=v)
  }else if(task==='mul16'){
    specs.append(el('p','Optional clock target adds routing, extracted timing and physical checks to every trial. Allow several minutes per trial. 20 ns equals 50 MHz.'))
    condition('Maximum clock period (ns)',clock,1,1000,v=>clock=v)
  }
  if(task==='lna'){
    const box=el('input'),label=el('label')
    box.type='checkbox'
    box.checked=em
    box.onchange=()=>{em=box.checked;dirty()}
    label.append(box,' Check XLd with the converged openEMS spiral')
    specs.append(label,el('p','1.2 V · TT, SS, FF at 27 °C plus TT at −40 and 85 °C. Optional load sensitivity uses a 5.8 GHz series approximation. Run the mesh study first.'))
  }
  specs.append(el('p','The evaluator enforces the limits below. Selected notes guide the model. Packaging, pads and fabrication approval remain unchecked.'))
  c.append(specs)
  c.append(el('h2','Required limits'),el('p','Extra checks apply alongside the original evaluator rules.'))
  if(amplifier(task))c.append(el('p','Use l_min_nh ≥ for the smallest declared inductor in nH.'))
  if(['mul16','ota','mzi','wdm4'].includes(task))footprintControls(c)
  else c.append(el('p',state.layouts?.includes(task)&&!isRF(task)?'This test does not limit the size of the layout. The layout page shows it after the first build.':'This task has no routed layout. Gate area and device widths cannot establish whether a design fits a die.'))
  const panel=el('div','','panel')
  for(const [i,r] of [...t.constraints,...limits.map(l=>({metric:l.metric,[l.bound]:l.value}))].entries()){
    const line=el('div','','item')
    line.append(el('code',r.metric),el('span',[r.min!=null?'≥ '+r.min:'',r.max!=null?'≤ '+r.max:''].join(' ')))
    if(metricLabel(r.metric))line.append(el('small',metricName(r.metric),'metricName'))
    if(r.plan)line.append(el('small','From the radar plan'))
    if(r.wish)line.append(el('small','From your request'))
    if(i>=t.constraints.length)line.append(button('Remove',()=>{limits.splice(i-t.constraints.length,1);dirty();render()},'link'))
    panel.append(line)
  }
  const metric=el('select'),bound=el('select'),value=el('input')
  metric.ariaLabel='Metric'
  bound.ariaLabel='Bound'
  value.ariaLabel='Limit'
  for(const m of new Set([t.objective.metric,...t.constraints.map(r=>r.metric),...(task==='mul16'?['area_um2']:[]),...(amplifier(task)?['l_min_nh']:[]),...Object.keys(t.metrics||{})]))metric.add(new Option(metricLabel(m)?say(metricName(m))+' · '+m:m,m))
  bound.add(new Option('≤','max'))
  bound.add(new Option('≥','min'))
  value.type='number'
  value.step='any'
  c.append(panel,row(metric,bound,value,button('Add limit',async()=>{
    if(c.querySelector('[data-pending]'))throw Error('Apply your footprint before adding another rule.')
    if(!value.value){$('notice').textContent='Type the limit as a number first.';return value.focus()}
    const next=[...limits,{metric:metric.value,bound:bound.value,value:value.valueAsNumber}]
    await api('review',{data:{...selection(),prompt:'',limits:next}})
    limits=next
    dirty()
    render()
  })))
}
const metricLabels={
  nf_db:'noise figure',pae_pct:'power-added efficiency',il_db:'insertion loss',iso_db:'isolation',
  iq_ua:'quiescent current',vout_err_mv:'output voltage error',load_reg_mv:'load regulation',line_reg_mv:'line regulation',dropout_mv:'dropout',psrr_db:'supply rejection',noise_uv:'noise',offset_mv:'input offset',step_mv:'change in the load step',
  energy_fj:'energy per decision',delay_ps:'decision delay',delay_ns:'clock period',freq_mhz:'lowest frequency',slew_vus:'slew rate',
  fom:'bandwidth per bias current',adp:'area–delay product',isolation_db:'channel isolation',
  contrast_db:'optical contrast',s21_db:'forward gain',power_uw:'power',pdc_mw:'DC power',
  insertion_loss_db:'insertion loss',fiber_loss_db:'fiber-to-fiber loss',footprint_mm2:'footprint',
  pout_dbm:'output power',gain_db:'gain',ugb_mhz:'unity-gain bandwidth',gate_area_um2:'gate area',
  area_um2:'area',tmin_ns:'clock period',latency_cycles:'latency',
  illegal_lines:'source lines the testbench rejects',tests_passed:'functional tests passed',pm_deg:'phase margin',
  mu:'stability factor',settle_pct:'supply power drift (%)',s11_db:'input match',s22_db:'output match',rl_db:'return loss',h2_dbc:'second harmonic',
  l_total_nh:'total inductance',l_min_nh:'smallest inductor',layout_connected:'layout connected',
  min_bend_radius_um:'tightest bend radius',total_width_um:'total transistor width',
  drc_errors:'design rule errors (Magic)',klayout_errors:'design rule errors (KLayout)',lvs_errors:'differences between layout and circuit',
  route_errors:'routing errors',antenna_errors:'antenna errors',slew_errors:'signals that switch too slowly',
  fanout_errors:'gates with too many loads',cap_errors:'gates with too heavy a load',flow_errors:'errors in the layout steps',
  setup_ns:'time to spare before the clock edge',hold_ns:'time to spare after the clock edge',gate_pass:'gate simulation',
  parasitic_caps:'extracted wire capacitances',sample_pass_pct:'mismatch trials passed',
  width_mm:'width',height_mm:'height',fom_worst:'worst-corner figure of merit'
}
const metricName=m=>{const s=metricLabel(m)||m;return s[0].toUpperCase()+s.slice(1)}
const goalText=o=>(o.direction==='maximize'?'Maximize ':'Minimize ')+(metricLabel(o.metric)||o.metric)
function updateGoal(){
  const o=objectiveFor(state.tasks[task],priority)
  $('crumb').textContent=[titled(project)||'Examples',task.toUpperCase(),state.tasks[task].pdk].join('  /  ')
  $('title').textContent=titleOf(task)
  $('objective').textContent=goalText(o)
}
$('switcher').onclick=()=>{
  const shown=$('navigation').classList.toggle('expanded')
  $('switcher').setAttribute('aria-expanded',shown)
}
let openStack=false
function render(){
  const t=state.tasks[task],c=$('content'),b=activeBlock()
  if(state.study){tab='Research';researchOnly=true}
  resetLab()
  modeControls()
  taskSteps()
  const starting=atHome()
  document.body.classList.toggle('designDesk',tab==='Assistant'&&!!b)
  document.body.classList.toggle('starting',starting)
  $('headingRow').hidden=$('tabs').hidden=starting
  $('navigation').classList.remove('expanded')
  $('switcher').setAttribute('aria-expanded','false')
  $('switcher').textContent=(inLab()?say(inFlow()?'Examples':'Tools'):titled(project)||say('Examples'))+'   /   '+(inLab()?say(toolNames[tab]||tab):task.toUpperCase())+'     ▾'
  document.body.classList.toggle('physical',tab==='Layout'||tab==='RF results'||tab==='Simulation'||tab==='Fabrication')
  $('local').disabled=$('size').disabled=$('known').disabled=$('review').disabled=$('save').disabled=false
  $('compose').hidden=tab!=='Overview'
  $('newRun').hidden=tab==='Overview'||tab==='Assistant'||inLab()||(tab==='Research'&&researchOnly)
  $('objective').hidden=inLab()
  document.body.classList.toggle('watching',tab==='Runs')
  $('guide').hidden=!!project||!builtIn(task)||!!knownTrials(task)
  $('known').hidden=!knownTrials(task)
  $('size').hidden=!!project||!sizable(task)
  $('tuneRow').hidden=$('tuneNote').hidden=!sizable(task)
  $('guide').title='Compare four predefined designs with the original'
  sidebar()
  if(starting){
    $('switcher').textContent='Projects and tools  ▾'
    $('workspaceMode').hidden=$('compose').hidden=$('nextStep').hidden=$('standing').hidden=true
    $('notice').textContent=''
    c.replaceChildren()
    recordLocation(places[tab])
    enterView(tab,c)
    return placeView(c)
  }
  if(project&&!legacy&&!state.study){
    $('switcher').textContent=titled(project)+(b?'   /   '+say(b.name):'')+'   ▾'
    if(!inLab()&&!t){
      workspacePanel(c,b)
      saveLocation()
      return
    }
  }
  $('profiles').replaceChildren(new Option('Custom selection',''),...Object.keys(state.profiles).map(n=>new Option(n,n)))
  $('profiles').value=profile
  if(t)updateGoal()
  if(b&&t){
    $('title').textContent=b.name
    $('crumb').textContent=titled(project)+' / '+say(benchName(task))+' / '+t.pdk
  }
  if(tab==='Research'&&researchOnly){
    $('title').textContent='Independent study'
    $('objective').textContent='Research only · No evaluator selected'
    $('crumb').textContent=titled(project)||'Examples'
  }
  const tabs=['Overview',...(b?['Assistant','Brief']:[]),...(task==='ota'?['Circuit']:[]),'Design','Research','Context','Limits','Runs',...(task==='wdm4'?['Simulation']:[]),...(isRF(task)?['RF results']:state.layouts?.includes(task)?['Layout']:[]),...(t?.fab?.some(kind=>!project||kind==='ring')?['Fabrication']:[])]
  $('tabs').replaceChildren(...tabs.map(n=>{
    const buttonName=({Context:'Files',Design:'Source'})[n]||n
    return projectTab(n,buttonName)
  }))
  guideProject(b)
  standing()
  counts()
  $('notice').textContent=''
  c.replaceChildren()
  enterView([project,blockId,task,tab,inLab()].join('|'),c)
  if(state.study){
    $('switcher').textContent=(titled(project)||say('Examples'))+'   /   '+say('Research')+'     ▾'
    $('tabs').replaceChildren()
  }
  saveLocation()
  askHold()
  if(inLab())return showLab(c)
  if(tab==='Brief'&&b)briefView(c,b)
  if(tab==='Assistant'&&b)assistantPanel(c,b)
  if(tab==='Overview')latestRun(c)
  if(tab==='Circuit'){otaPanel(c,openStack);openStack=false}
  if(tab==='Research')researchPanel(c)
  if(tab==='Context')context(c)
  if(tab==='Limits')rules(c,t)
  if(tab==='Design')designPanel(c)
  if(tab==='Runs')runs(c)
  if(tab==='Layout'||tab==='RF results'||tab==='Simulation')layoutPanel(c)
  if(tab==='Fabrication'&&t?.fab?.some(kind=>!project||kind==='ring'))fabPanel(c)
}
// Local runs call no model. A sizing search spends eight rounds of side-by-side candidates.
const localRun=(id,agents,iters)=>async()=>{
  await syncLimits()
  const data={...selection(),agents,models:{},prompt:'',iters,research:{},files:[]}
  const stamp=revision
  $(id).disabled=true
  try{
    const [,token]=await api('review',{data})
    if(stamp!==revision)return
    const job=await api('run',{data,token})
    if(stamp!==revision)return
    selectedJob=job
    tab='Runs'
    render()
  }finally{if(stamp===revision)$(id).disabled=false}
}
$('size').onclick=localRun('size','local-tune',8)
$('known').onclick=()=>localRun('known','local-known',knownTrials(task))()
$('local').onclick=localRun('local','local-check',0)
for(const id of ['size','known','local'])starts($(id))
$('review').onclick=async()=>{
  for(const e of document.querySelectorAll('aside input'))if(!e.checkValidity()){
    if($('settings').contains(e)){$('settings').hidden=false;$('budget').open=true}
    e.reportValidity()
    return
  }
  await syncLimits()
  const data=selection()
  const problem=spendingProblem(data)
  if(problem){
    $('settings').hidden=false
    $('budget').open=true
    $('allowance').textContent=problem
    $(data.research.budget_usd&&!data.research.call_usd?'callCost':'spendCap').focus()
    return
  }
  const stamp=revision
  const prepared=await reviewAccounts(data,()=>api('review',{data}))
  if(!prepared)return
  if(stamp!==revision||JSON.stringify(selection())!==JSON.stringify(data))return $('modal').close()
  const {entries,review:[text,token]}=prepared
  const run=starter(onlyLocal(data.agents)?'Start run':approveCalls(data),async()=>{
    run.disabled=true
    try{
      selectedJob=await api('run',{data,token,accounts:accountMap(entries)})
      $('modal').close()
      tab='Runs'
      render()
    }finally{run.disabled=false}
  },'primary')
  modal('Review '+task.toUpperCase(),reviewSummary(data,entries),detail('Full instructions and task files',text),run)
}
const names={'local-check':'Local check','local-search':'Local search','local-tune':'Sizing search','local-known':'Known structures',claude:'Claude Code',codex:'Codex',antigravity:'Gemini · Antigravity',local:'Local model'}
// A provider is usable when its CLI is signed in, or when the local model server answers with a model.
const usable=entry=>entry?.state==='signed in'||entry?.state==='ready'
const onlyLocal=agents=>(agents||'').split(',').every(a=>a==='local')
let project=''
const readiness=new Map()
function accountMap(entries){
  return Object.fromEntries(entries.map(e=>[e.name,e.identity??null]))
}
function accountText(e,config={}){
  return [names[e.name],e.account||'signed in',e.workspace&&'Workspace '+e.workspace,settingText(config,e.model||'Provider default model')].filter(Boolean).join(' · ')
}
function showReadiness(){
  const entries=$('agents').value.split(',').map(k=>readiness.get(k))
  const ready=entries.every(usable)
  $('setup').textContent=entries.some(e=>!e)?'Model setup':ready?(onlyLocal($('agents').value)?'Ready':'Signed in')+' · Model setup':entries.filter(e=>!usable(e)).map(e=>names[e.name]+' · '+e.state).join(' / ')+' →'
  $('setup').classList.toggle('needsSetup',!ready&&entries.every(Boolean))
}
async function checkAccounts(keys){
  const entries=await api('providers',{names:keys})
  for(const entry of entries)readiness.set(entry.name,entry)
  showReadiness()
  return entries
}
function providerNotice(){
  return el('p','Provider tools can apply their own settings, instructions and hooks. Review these before sharing a design.','caution')
}
function accountButton(selector){
  const check=button('',async()=>{
    const name=selector.value
    check.disabled=true
    try{
      await checkAccounts([name])
      check.sync()
    }catch{
      if(selector.value===name)check.textContent='Sign-in unknown'
    }finally{check.disabled=false}
  },'accountState')
  check.title='Check this account with the provider tool. It may contact the provider.'
  check.sync=()=>{
    const entry=readiness.get(selector.value)
    check.textContent=entry?.state||'Check sign-in'
    check.classList.toggle('ok',usable(entry))
  }
  check.sync()
  return check
}
function activityBox(){
  const title=el('strong'),note=el('small')
  const box=group('activityBox',title,note)
  box.setAttribute('role','status')
  box.setAttribute('aria-atomic','true')
  box.update=(label,description,busy=true)=>{
    box.className='activityBox'+(busy?' working':'')
    title.textContent=label
    note.textContent=description
  }
  return box
}
async function reviewAccounts(data,prepare){
  const checking=activityBox()
  const current=()=>checking.isConnected&&$('modal').open
  const providers=data.agents.split(',')
  const privacy='Your request stays here until you approve it.'
  checking.update('Checking sign-in for '+providers.map(k=>names[k]).join(', ')+'…',privacy)
  modal('Preparing review',checking)
  try{
    const entries=await checkAccounts(providers)
    if(!current())return
    if(!state.scanner||entries.some(e=>!usable(e))){
      await setup()
      return
    }
    const count=data.files?.length||0
    checking.update(count?'Checking your request and '+count+' selected file'+(count===1?'':'s')+'…':'Checking your request…',privacy)
    const review=prepare?await prepare():null
    if(current())return {entries,review}
  }catch(err){
    if(!current())return
    $('heading').textContent='Review paused'
    checking.update('Nothing was sent to the model.',err.message,false)
  }
}
function spendingProblem(data){
  const {budget_usd:cap,call_usd:price,review}=data.research||{}
  if(!!cap!==!!price)return 'Enter a positive spending cap with the cost per call, or clear both.'
  if(cap&&!onlyLocal(data.agents)&&Math.round(cap*1e6)<Math.round(price*1e6)*(review?2:1))
    return 'The remaining spending cap does not cover the next trial.'
  return ''
}
function callLimit(data,usage){
  const n=data.iters*(data.research?.review?2:1),price=data.research?.call_usd
  if(!price||onlyLocal(data.agents))return n
  const left=usage?.left_usd??data.research.budget_usd
  return Math.min(n,Math.floor(Math.round(left*1e6)/Math.round(price*1e6)))
}
function proposalLimit(data,usage){
  if(onlyLocal(data.agents))return data.iters
  const max=callLimit(data,usage)-(data.research?.review?1:0)
  return Math.max(0,Math.min(data.iters,max))
}
function approveCalls(data,usage){
  const n=callLimit(data,usage)
  return n===1?'Allow one hosted call':'Allow up to '+n+' hosted calls'
}
function allowance(data,usage){
  if(!Number.isInteger(data.iters)||data.iters<1||data.iters>500)return 'Choose 1–500 proposals.'
  const n=proposalLimit(data,usage),review=data.research?.review
  const reviews=review?(n===1?' + up to 1 review':' + up to '+n+' reviews'):''
  return spendingProblem(data)||n+' proposal'+(n===1?'':'s')+reviews+' · '+(data.research?.minutes?data.research.minutes+' min':'No time limit')+' · '+(onlyLocal(data.agents)?'Local model server':data.research?.budget_usd?'Cap about $'+data.research.budget_usd+' at $'+data.research.call_usd+' a call':'Call count only. No USD limit.')
}
function countedCalls(usage,compact=false){
  const box=group('reviewSummary',el('b','Hosted calls so far · '+usage.calls))
  if(usage.pending)box.append(el('p','Reserved calls included · '+usage.pending,'caution'))
  if(usage.left_usd!=null){
    box.append(el('p','Counted toward this run · '+money(usage.spent_usd)+' · Remaining · '+money(usage.left_usd)))
    if(!compact)box.append(el('small','Each trial counts the higher of its estimate and any charge you entered. A new run starts a separate count.'))
  }
  else box.append(el('p','Call count only. No USD limit.','caution'))
  return box
}
function reviewSummary(data,entries,previous,usage){
  const calls=callLimit(data,usage)
  const box=group('reviewSummary',el('b',allowance(data,usage)))
  for(const entry of entries)box.append(el('p',accountText(entry,data.models?.[entry.name])))
  if(data.prompt){
    // The request is the user's own text and is shown as written.
    const request=el('span',data.prompt)
    request.dataset.keep=''
    const line=el('p','Request · ')
    line.append(request)
    box.append(line)
  }
  if(state.tasks[data.task])box.append(el('p',say('Goal')+' · '+goalText(objectiveFor(state.tasks[data.task],data.priority))))
  if(data.limits?.length)box.append(el('p','Required · '+data.limits.map(l=>l.metric+(l.bound==='max'?' ≤ ':' ≥ ')+l.value).join(', ')))
  if(previous&&entries.some(e=>(e.identity??null)!==previous[e.name]))
    box.append(el('b','Provider account changed. Start a new reviewed run.','caution'))
  if(onlyLocal(data.agents)){
    box.append(el('p','Silicø sends the task to your local model server. Check that the server does not forward requests.'))
  }else{
    box.append(el('p',calls===1?'One tool call can make several requests. Set a spending limit with your provider.':'Up to '+calls+' tool calls. Each can make several requests. Set a spending limit with your provider.','caution'))
    if(entries.some(e=>!e.identity&&e.name!=='local'))box.append(el('p','Verify the active account in the provider tool. Studio cannot detect every account change.','caution'))
    box.append(el('p','Starting shares the design, evaluator, request, selected files and run history with the listed providers. History may include measurements and log excerpts.'+(data.research?.review?' The next provider reviews each improvement, including the candidate and changes.':'')),
      el('small','Review provider settings and hooks before sharing a design.'))
  }
  if(data.files.length)box.append(el('p','Selected files · '+data.files.join(', ')))
  return box
}
async function setup(){
  const view=el('div')
  const timeout=el('select')
  timeout.ariaLabel='Assistant time per model call'
  for(const [seconds,label] of Object.entries(timeoutNames))timeout.add(new Option(label,seconds))
  timeout.value=preferences.timeout
  timeout.onchange=()=>{preferences.timeout=Number(timeout.value);savePreferences()}
  modal('Model setup',el('p','Changes are saved in this browser. Check the model and effort before sharing a request.'),el('p','Studio reads the installed tools. After an update, choose Refresh models. This reads the list again without installing anything.'),row(el('span','Assistant time per model call'),timeout),view)
  view.append(el('p','Checking installed tools…'))
  const status=await checkAccounts(Object.keys(names).filter(k=>!k.startsWith('local-')))
  view.replaceChildren()
  if(!state.scanner)view.append(el('p','Model runs require Gitleaks. Install it and restart Studio.','caution'))
  const current=$('content').querySelector('[data-role=model]')?.value||$('agents').value.split(',')[0]
  for(const entry of status.sort((a,b)=>Number(b.name===current)-Number(a.name===current))){
    const box=el('details','','provider panel'),head=el('summary')
    box.open=entry.name===current
    const ready=usable(entry)
    head.append(el('strong',names[entry.name]),el('span',entry.state,ready?'ok':'caution'))
    const check=button('Test connection',async()=>{
      if(!confirm('Send a short test prompt in an empty folder? This uses provider quota.'))return
      check.disabled=true
      check.textContent='Testing…'
      try{
        const result=await api('probe',{name:entry.name,config:configFor(entry.name)})
        check.textContent=result.ok?'Passed':'Unexpected reply'
      }catch(err){
        check.textContent='Retry'
        throw err
      }finally{check.disabled=false}
    })
    box.append(head)
    if(ready){
      if(entry.account)box.append(el('small',entry.account))
      if(box.open)configureModel(box,entry.name)
      box.ontoggle=()=>{
        if(box.open&&!box.querySelector('.modelFields'))configureModel(box,entry.name)
      }
      const picker=$('content').querySelector('[data-role=model]')
      const available=!picker||[...picker.options].some(option=>option.value===entry.name)
      const use=button('Use this provider',()=>{
        if(picker){
          picker.value=entry.name
          picker.onchange()
        }else{
          $('agents').value=entry.name
          rememberRunProvider()
          $('second').checked=false
        }
        dirty()
        $('modal').close()
      })
      box.append(group('row providerActions',check,available?use:el('small','Local models are available in the run panel.')))
      if(entry.logout){
        // The sign-in belongs to the provider's own tool. Changing account means signing out there and in again.
        const change=group('row accountSwitch',el('small','Another account? Sign out and in again with the provider tool:'),el('code',entry.logout+' ; '+entry.login))
        if(state.terminal)change.append(button('Switch account',async()=>{
          if(!confirm('Open Terminal, sign out of '+names[entry.name]+' and sign in again? Choose the other account there, then refresh status.'))return
          await api('login',{name:entry.name,switch:true})
          box.append(el('p','Complete sign-in in Terminal and choose Refresh status below.'))
        },'link'))
        box.append(change)
      }
    }else if(entry.state==='check failed')box.append(el('p','Status check failed. Verify the tool in Terminal and refresh. The account may still be signed in.','caution'),el('code',entry.login))
    else box.append(el('p',entry.name==='local'?(entry.state==='no model'?'The local server answers but serves no model. Pull one, for example with ollama pull, then refresh.':'No model server answers on this computer. Install Ollama, start it with this command, pull a model, then refresh. Nothing leaves this computer.'):entry.state==='missing'?'Install the CLI first, then sign in from your terminal.':'Run this command in your terminal, complete sign-in, then refresh.'),row(el('code',entry.login),
      button('Copy',async e=>{await navigator.clipboard.writeText(entry.login); e.target.textContent='Copied'},'link')))
    if(!ready&&entry.state!=='missing'&&entry.name!=='local'&&state.terminal)box.append(button('Sign in with Terminal',async()=>{
      if(confirm('Open Terminal and run '+entry.login+'? Complete sign-in there, then refresh status.')){
        await api('login',{name:entry.name})
        box.append(el('p','Complete sign-in in Terminal and choose Refresh status below.'))
      }
    }))
    if(!ready)box.append(anchor(entry.state==='missing'?'Install ↗':'Setup guide ↗',entry.docs))
    view.append(box)
  }
  view.append(button('Refresh status',setup))
}
$('setup').onclick=setup
async function switchProject(next,key='',view='Overview',earlier=false,requested='',assistantDraft=null){
  if(tab==='Limits'&&$('content').querySelector('[data-pending]')&&!confirm('Discard unapplied footprint changes?'))return
  const request=++navRequest
  if(state)configurations.set(draftKey(project,task),selection())
  const fresh=await api('state',{project:next,block:key})
  if(request!==navRequest)return
  researchOnly=false
  if(!fresh.version||!fresh.catalog){
    modal('Restart Studio',el('p','This window is connected to an older Studio process. Finish any active work, then reopen Start Silico.command to use the current release.'))
    return
  }
  state=fresh
  document.body.classList.remove('opening')
  $('version').textContent='v'+state.version
  for(const name of state.branding||[]){
    const logo=el('img')
    logo.src='/'+name+'.png'
    logo.alt=name==='silico'?'Silicø':'Nucleø'
    if(name==='silico')logo.onload=()=>tabIcon(logo)
    $(name).replaceChildren(logo)
  }
  project=next
  if(next)rememberProject(next)
  selectedJob=''
  blockId=key
  legacy=earlier&&!!project
  $('location').textContent=fresh.location
  $('defaults').hidden=!blockId
  const b=activeBlock()
  // A just-created project only has an identity after the catalog arrives.
  // Hand the selected provider to the first render of its Assistant page.
  if(assistantDraft&&b)assistantDrafts.set(draftKey(project,'assistant'),assistantDraft)
  const requestedTask=requested||task
  const block=next&&!legacy?(b&&Object.hasOwn(fresh.tasks,b.bench)?b.bench:''):(Object.hasOwn(fresh.tasks,requestedTask)?requestedTask:'mul16')
  const data=configurations.get(draftKey(project,block))||{task:block,files:[],limits:[],agents:'codex',iters:1,prompt:b?.brief||'',...b?.defaults,...startingLimits(b,fresh),...(b?.selected_files?{files:b.selected_files.filter(n=>fresh.files.includes(n))}:{})}
  if(next&&b&&!legacy)data.agents=runProvider()
  const views=['Overview','Research','Context',...(next&&!legacy&&!b?[...(fresh.plan?['Plan']:[]),'System','Verification']:[]),...(b?['Assistant','Brief']:[]),...(b&&!block?['Verilog']:[]),...(block?['Design','Limits','Runs',...(isRF(block)?['RF results']:fresh.layouts?.includes(block)?['Layout']:[])]:[]),...(block==='ota'?['Circuit']:[]),...(block==='wdm4'?['Simulation']:[]),...(fresh.tasks[block]?.fab?.some(kind=>!next||kind==='ring')?['Fabrication']:[])]
  choose(data,'',views.includes(view)?view:'Overview')
  window.scrollTo(0,0)
}
$('defaults').onclick=()=>{
  const text=[...files,...limits.map(l=>l.metric+(l.bound==='max'?' ≤ ':' ≥ ')+l.value)]
  modal('Project defaults for '+task.toUpperCase(),
    el('p','New designs using this testbench will start with the following files and limits selected. You can change them before review. Existing designs stay unchanged.'),
    el('pre',text.join('\n')||'No optional files or limits. This clears the defaults.'),
    button('Save defaults',async()=>{
      await api('project-defaults',{files,limits})
      $('modal').close()
      $('notice').textContent='Saved for new '+task.toUpperCase()+' designs in '+titled(project)+'.'
    },'primary'))
}
$('create').onclick=()=>newProject()
$('credits').onclick=()=>openTool('Credits')
const recentViews=new Map()
async function resumeProject(name){
  const key=JSON.stringify(draftScope(name))
  const last=recentViews.get(key)
  if(last){
    const opening=switchProject(name,last.block,last.view)
    const request=navRequest
    try{return await opening}
    catch(error){
      // The design can be gone even when this tab still has the old catalog.
      if(error.message!=='Design not found in this project')throw error
      if(request!==navRequest)return
      recentViews.delete(key)
    }
  }
  // A project that started as a plan and has no designs yet opens on that plan.
  const item=state.catalog?.items.find(p=>p.name===name)
  return switchProject(name,'',item?.plan&&!item.count?'Plan':'Overview')
}
let restoringLocation=false
function recordLocation(hash){
  if(restoringLocation||window.location.hash===hash)return
  history.pushState(null,'',hash)
}
// The browser tab shows the mark that opens the header artwork, on the header's blue.
function tabIcon(logo){
  try{
    const w=logo.naturalWidth,h=logo.naturalHeight,probe=document.createElement('canvas')
    probe.width=w
    probe.height=h
    const pen=probe.getContext('2d')
    pen.drawImage(logo,0,0)
    const dots=pen.getImageData(0,0,w,h).data,inked=(x,y)=>dots[(y*w+x)*4+3]>40
    const column=x=>{for(let y=0;y<h;y++)if(inked(x,y))return true;return false}
    let left=0
    while(left<w&&!column(left))left++
    // The mark ends at the first clear gap before the name.
    let right=left
    for(let x=left,gap=0;x<w;x++){
      if(column(x)){right=x;gap=0}
      else if(++gap>h*.04)break
    }
    const row=y=>{for(let x=left;x<=right;x++)if(inked(x,y))return true;return false}
    let top=0,bottom=h-1
    while(top<h&&!row(top))top++
    while(bottom>top&&!row(bottom))bottom--
    const wide=right-left+1,tall=bottom-top+1,side=Math.max(wide,tall)
    // Artwork with no separate mark keeps the plain icon.
    if(left>=w||side<8||wide>tall*1.4)return
    const size=64,room=size-18,icon=document.createElement('canvas')
    icon.width=icon.height=size
    const ink=icon.getContext('2d')
    ink.fillStyle='#201bb0'
    ink.beginPath()
    if(ink.roundRect)ink.roundRect(0,0,size,size,13)
    else ink.rect(0,0,size,size)
    ink.fill()
    ink.drawImage(logo,left,top,wide,tall,(size-wide*room/side)/2,(size-tall*room/side)/2,wide*room/side,tall*room/side)
    icon.toBlob(blob=>{if(blob)$('icon').href=URL.createObjectURL(blob)},'image/png')
  }catch{}
}
function saveLocation(){
  if(labHash[tab])return recordLocation(labHash[tab])
  if(state.study||inLab())return
  if(tab==='Runs'&&!project&&task==='mul16'&&recorded?.id&&selectedJob===recorded.id)return recordLocation('#recorded')
  const params=new URLSearchParams({project,block:blockId,view:tab})
  if(project&&!legacy&&blockId)recentViews.set(JSON.stringify(draftScope(project)),{block:blockId,view:tab})
  if(legacy)params.set('legacy','1')
  if(!project||legacy)params.set('task',task)
  recordLocation('#work?'+params.toString())
}
// The files of a design arrive as one text, each one under a line with its path.
const sourceFiles=text=>text.split(/^# design\/(?=\S+$)/m).slice(1).map(part=>{
  const at=part.indexOf('\n')
  return [part.slice(0,at),part.slice(at+1)]
})
// The file button of the browser speaks the language of the browser. This one speaks the language of the page.
function fileButton(input,label){
  const name=el('small','No file chosen','fileName')
  input.hidden=true
  input.addEventListener('change',()=>{
    const names=[...input.files].map(f=>f.name).join(', ')
    if(names)name.textContent=names
  })
  return group('row filePick',button(label,()=>input.click()),name,input)
}
function designPanel(c){
  if(project){
    const upload=el('input')
    upload.type='file'
    const warning=el('p','','caution')
    upload.onchange=async()=>{
      const f=upload.files[0],stamp=revision
      upload.value=''
      warning.textContent=''
      if(!f)return
      if(f.size>250000)return void(warning.textContent='Choose a text design up to 250 KB.')
      if(!confirm('Replace the starting design for '+task.toUpperCase()+' in '+titled(project)+'? Existing runs keep their snapshots.'))return
      try{
        const body=await f.text()
        if(stamp!==revision)return
        await api('import-design',{task,body,from:f.name})
        if(stamp===revision)render()
      }catch(error){warning.textContent=error.message+' The previous source is unchanged.'}
    }
    c.append(el('p','Use a compatible netlist or RTL source with the same interface as this example. Imports stay in this project. The design lab uses the original examples.'),fileButton(upload,'Choose a file'),warning)
  }else c.append(el('p','Create a private project to import your own design.'))
  const stamp=revision,version=el('select'),shown=group('sourceVersion')
  version.ariaLabel='Version of the source'
  version.add(new Option('Starting design',''))
  async function show(){
    const id=version.value,text=await api('read',{task,name:'design/',...(id?{id}:{})})
    if(stamp!==revision||version.value!==id)return
    shown.replaceChildren(el('p',id?'The source that this run kept as its best version.':'The source that a new run starts from. Pick a run to read the version that it kept.'),
      row(...sourceFiles(text).map(([name,body])=>button('Download '+name,()=>saveFile(body,name,'text/plain'))),
        ...(drawsAsCircuit(task)?[drawButton(()=>({task,...(id?{id}:{})}),id?'Schematic of the design this run kept':'Schematic of the starting design')]:[])),
      el('pre',text))
  }
  version.onchange=show
  c.append(row(el('b','Version'),version),shown)
  api('runs',{task}).then(({jobs})=>{
    if(stamp!==revision)return
    for(const job of jobs)if(job.records.length&&!job.running&&!job.recorded)version.add(new Option(runLabel(job)+' · '+job.id.slice(-6),job.id))
    // The run chosen in Results opens here too.
    if([...version.options].some(o=>o.value&&o.value===selectedJob))version.value=selectedJob
    return show()
  })
}
async function resumeRun(id){
  const r=await api('resume-review',{id})
  const hosted=!onlyLocal(r.selection.agents)
  if(r.allowance.blocked){
    modal('Spending cap reached',countedCalls(r.allowance),el('p','The remaining spending cap does not cover the next trial.'))
    return
  }
  const prepared=await reviewAccounts(r.selection)
  if(!prepared)return
  const {entries}=prepared
  const changed=entries.some(e=>(e.identity??null)!==r.accounts[e.name])
  const start=starter(hosted?approveCalls(r.selection,r.allowance):'Resume from checkpoint',async()=>{
    start.disabled=true
    try{
      await api('resume',{id,token:r.token,accounts:accountMap(entries)})
      $('modal').close()
      render()
    }finally{start.disabled=false}
  },'primary')
  const shown=entries.map(e=>({...e,model:r.defaults[e.name]||e.model}))
  modal('Resume from checkpoint',el('p','The design will be checked again. This adds one batch. Time and no-improvement limits restart. The spending estimate carries over.'),
    ...(hosted?[countedCalls(r.allowance,true)]:[]),reviewSummary(r.selection,shown,r.accounts,r.allowance),
    detail('Saved context and decisions',r.text),...(changed?[]:[start]))
}
function welcome(){
  modal('Start with Silicø',el('p','Version '+state.version+' · Choose a first step. You can reopen this guide from the version button.'),
    group('welcomeChoices',
      button('How it works',()=>openGuide('steps')),
      el('p','The five steps, a glossary and what is shared with a model.'),
      button('New project',()=>{$('modal').close();newProject()},'primary'),
      el('p','Start with a name. Describe a design or question when you’re ready.'),
      button('Try the multiplier locally',()=>guide('mul16')),
      el('p','Compare four designs with no AI account or provider usage.'),
      button('Connect an AI account',setup),
      el('p','Use your own Codex, Claude Code or Gemini account through its local tool.'),
      button('Research a design',()=>{$('modal').close();visit('Research')}),
      el('p','Describe the circuit and technology, find papers or add your own documents.'),
      button('Browse examples',()=>{$('modal').close();visit('Examples')}),
      el('p','Explore the included circuits and testbenches.')))
}
$('version').onclick=()=>project||state.study?setup():welcome()
$('help').onclick=()=>openGuide()
function openExample(hash){
  if(project||state.study)return
  if(!hash||hash==='#welcome')newProject(true)
  if(hash==='#new')newProject()
  if(['#projects','#examples','#tools'].includes(hash))visit(Object.keys(places).find(name=>places[name]===hash))
  if(hash==='#demo')guide()
  if(hash==='#how'){newProject(true);openGuide('steps')}
  if(hash==='#research')visit('Research')
  const page=Object.keys(labHash).find(name=>labHash[name]===hash)
  if(page)visit(page)
  if(['#ota','#ota-3d'].includes(hash)&&state.tasks.ota){
    if(!selectTask('ota'))return
    openStack=hash==='#ota-3d'
    visit('Circuit')
  }
  const block=hash==='#rf'?rfNames().find(k=>rfFamily(k)==='lna'):hash.slice(1)
  if(isRF(block)&&state.tasks[block])showRF(block)
  if(['#wdm4','#light'].includes(hash)&&state.tasks.wdm4){
    if(!selectTask('wdm4'))return
    visit(hash==='#light'?'Simulation':'Layout')
  }
}
async function openLocation(){
  restoringLocation=true
  try{await restoreLocation()}
  catch(error){
    if(state)throw error
    $('opening').textContent='Studio could not load. Check the terminal, then reload this page.'
  }
  finally{restoringLocation=false}
}
async function restoreLocation(){
  if($('modal').open)$('modal').close()
  const hash=window.location?.hash||''
  if(hash.startsWith('#work?')){
    const p=new URLSearchParams(hash.slice(6))
    try{
      await switchProject(p.get('project')||'',p.get('block')||'',p.get('view'),p.get('legacy')==='1',p.get('task'))
    }catch(error){
      await switchProject('')
      $('notice').textContent=error.message
    }
    return
  }
  await switchProject('')
  if(!state)return
  if(hash==='#recorded'&&state.tasks.mul16)return showRecorded()
  openExample(hash)
}
openLocation()
window.onhashchange=openLocation
$('guide').onclick=()=>guide(isRF(task)||['ota','mzi','wdm4'].includes(task)?task:'mul16')

function showRF(block){
  selectedJob=''
  if(!selectTask(block))return
  tab='RF results'
  render()
}
