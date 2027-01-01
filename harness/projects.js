// A project's category controls navigation only. A design explicitly selects its own bench.
let blockId='',legacy=false,navRequest=0
const activeBlock=()=>state.blocks?.find(b=>b.id===blockId)
const activeProject=()=>state.catalog.items.find(p=>p.name===project)
// The name a person gave a project. Its folder keeps the first one.
const titled=name=>state?.catalog?.items.find(p=>p.name===name)?.title||name
const studyTitles={mixer:'Passive mixer',baseband:'Baseband amplifier',adc:'Dual-slope converter',vco:'LC VCO tuning sweep',mos:'NMOS DC sweep',pll:'PLL step response'}
const benchName=k=>isRF(k)?titleOf(k):studyTitles[k]||titles[k]||state?.tasks?.[k]?.title||'Design brief'
const firstView=key=>!key?'Overview':state.blocks?.find(b=>b.id===key)?.choice==='verilog'?'Verilog':'Assistant'
const openBlock=(key='',view=firstView(key))=>switchProject(project,key,view)
let guided=true
try{guided=window.localStorage.getItem('silico-mode')!=='free'}catch{}
const libraryFiles=()=>state.files.filter(n=>!state.starters?.includes(n))
const localStudy=b=>b&&Object.hasOwn(studyTitles,b.bench||b.suggested)?b.bench||b.suggested:''
function modeControls(){
  const show=project&&!legacy&&!state.study&&!inLab()
  $('workspaceMode').hidden=!show
  $('nextStep').hidden=true
  document.body.classList.toggle('guided',!!show&&guided)
  for(const id of ['guided','free']){
    const option=$(id)
    option.setAttribute('aria-pressed',String((id==='guided')===guided))
    option.onclick=()=>{
      guided=id==='guided'
      try{window.localStorage.setItem('silico-mode',id)}catch{}
      modeControls()
      guideProject(activeBlock())
    }
  }
}
function guideProject(b){
  const area=$('nextStep')
  const tabs=$('tabs')
  if($('workspaceMode').hidden)return
  area.replaceChildren()
  area.hidden=!guided
  const buttons=[...tabs.children]
  for(const [i,item] of buttons.entries()){
    item.dataset.index??=String(i)
    item.dataset.full??=item.textContent
    item.hidden=false
    item.textContent=item.dataset.full
  }
  if(!guided){
    tabs.replaceChildren(...buttons.sort((a,b)=>a.dataset.index-b.dataset.index))
    return
  }
  const local=localStudy(b)
  const count=libraryFiles().length
  const saved=count+' saved file'+(count===1?'':'s')
  const run=local?'Manual simulation':'Set up run'
  const path=!b?['Plan','Overview','System','Verification','Research','Context']:local?['Brief','Research','Context','Overview']:task?['Brief','Research','Context','Limits','Overview','Runs','Design','Layout','RF results','Simulation','Fabrication']:['Brief','Research','Context']
  if(b)path.unshift('Verilog','Assistant')
  const labels={Overview:b?run:'Designs',Brief:'Brief',Research:'Papers',Context:'Files',Limits:'Limits',Runs:'Results'}
  for(const item of buttons){
    const key=item.dataset.view
    // The source is for those who ask for it. The layout is a step of the same path.
    item.hidden=(!path.includes(key)||key==='Design')&&key!==tab
    if(labels[key])item.textContent=labels[key]
  }
  const position=item=>item.hidden?path.length+1:path.includes(item.dataset.view)?path.indexOf(item.dataset.view):path.length
  tabs.replaceChildren(...buttons.sort((a,b)=>position(a)-position(b)))
  const go=(label,k)=>button(label,()=>{visit(k);window.scrollTo(0,0)},'link')
  const hint=text=>area.append(el('span',text))
  if(['Assistant','Plan','System','Verification'].includes(tab)){area.hidden=true}
  else if(tab==='Research'||tab==='Context'){
    hint(saved+' in '+titled(project)+' · '+(b?files.length+' selected for model review.':'Shared by all designs here.'))
    if(tab==='Research')area.append(go('View files','Context'))
    if(!b)area.append(go('Back to designs','Overview'))
    else area.append(go('Continue to assistant','Assistant'))
  }else if(tab==='Overview'&&b){
    hint(local?'Run locally with the settings below. Papers are optional reading.':'Choose files and limits, then review what the model will receive.')
    area.append(go(saved,'Context'))
  }else if(!b){
    const first=state.blocks.find(x=>x.parent&&x.bench&&state.blocks.some(p=>p.id===x.parent&&p.expanded))
    hint(first?'The parts with a test can be simulated now. Each one is a design of its own.':state.blocks.length?'Open a design to continue or add a new one.':state.plan?'Start from the plan. Each block becomes a design with its limits.':'Describe your goal. The assistant will let you select papers and review the request before starting.')
    if(first)area.append(button('Open '+first.name,()=>openBlock(first.id),'link'))
    area.append(go(saved,'Context'))
  }else if(tab==='Brief'){
    hint(b.bench||local?'Your design is saved. Add background material or go straight to the experiment.':'Start with a compatible experiment or collect papers for this brief.')
    area.append(go(saved,'Context'))
  }else if(tab==='Limits'){
    hint('Set measurable requirements here. Notes alone do not enforce limits.')
    area.append(go('Continue to run setup','Overview'))
  }else if(tab==='Runs'){
    hint('Review the measurements. Free mode also shows the source.')
    area.append(go('Set up another run','Overview'))
  }else area.hidden=true
}
function projectTab(key,label){
  const item=button(label,()=>visit(key),tab===key?'active':'')
  item.dataset.view=key
  if(key===tab)item.setAttribute('aria-current','page')
  return item
}
function inputFor(label,value=''){
  const field=el('input')
  field.ariaLabel=label
  field.placeholder=label
  field.value=value
  field.maxLength=96
  return field
}
function askName(title,label,action,value,submit){
  const field=inputFor(label,value)
  const caption=el('label',label)
  field.id=caption.htmlFor='catalogName'
  const save=button(action,async()=>{
    if(!field.value.trim())return field.focus()
    save.disabled=true
    try{await submit(field.value.trim());if(save.isConnected)$('modal').close()}
    finally{save.disabled=false}
  },'primary')
  field.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)save.click()}
  modal(title,caption,field,save)
  field.focus()
  field.select()
}
// The Verilog page keeps edits and earlier files by project name. A page without it has nothing to keep.
const mayForget=name=>typeof hdlMayForget==='function'?hdlMayForget(name):true
const forgetProject=name=>{if(typeof hdlForget==='function')hdlForget(name)}
// A new, copied or restored project can take the name of a deleted one. It starts clean, or not at all.
async function freshProject(op,args){
  if(!await mayForget())return null
  const made=await api(op,args)
  forgetProject(typeof made==='string'?made:made?.project)
  return made
}
function newProject(welcome=false){
  if(!state.study)return visit('New project')
  const name=inputFor('Project name')
  const submit=button('Create project',async()=>{
    if(!name.value.trim())return name.focus()
    submit.disabled=true
    try{
      const result=await freshProject('create',{name:name.value.trim(),brief:''})
      if(!result)return
      $('modal').close()
      await switchProject(result)
    }finally{submit.disabled=false}
  },'primary')
  name.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)submit.click()}
  const form=group('briefEditor',name,
    row(el('small','Saved locally. Nothing is sent until you review the request.'),submit))
  if(welcome){
    const projects=el('select')
    projects.ariaLabel='Open a project'
    projects.add(new Option('Open a saved project…',''))
    for(const n of state.projects)projects.add(new Option(n,n))
    projects.onchange=()=>{if(projects.value){$('modal').close();switchProject(projects.value)}}
    form.append(row(...(state.projects.length?[projects]:[]),button('Examples',()=>$('modal').close()),button('Model setup',setup)))
  }
  modal(welcome?'What should we design?':'New project',form)
  name.focus()
}

// Keep unsent project details in this tab while switching views or configuring a model.
let startDraft={}
const radarRequest='Model a continuous-wave radar that separates a heartbeat from breathing in a simulated signal.'
// A whole system has no test of its own to open: its card starts a project with the request already written.
function startRadar(){
  startDraft={...startDraft,goal:radarRequest,name:'',planned:true}
  visit('New project')
}
function projectStart(c){
  const draft=startDraft
  const goal=el('textarea'),name=inputFor('Project name (optional)',draft.name||'')
  goal.ariaLabel='Design goal'
  goal.rows=4
  goal.maxLength=8000
  lengthNote(goal)
  goal.placeholder='Describe the circuit, your targets and what you want to compare…'
  goal.value=draft.goal||''
  const provider=el('select')
  provider.ariaLabel='Design model'
  provider.dataset.role='model'
  for(const key of ['codex','claude','antigravity'])provider.add(new Option(names[key],key))
  draft.provider||=$('agents').value?.split(',')[0]||'codex'
  provider.value=draft.provider
  const settings=button(setupLabel(provider.value),setup,'link assistSetup')
  settings.ariaLabel='Model setup'
  provider.onchange=()=>{
    draft.provider=provider.value
    settings.textContent=setupLabel(provider.value)
  }
  const routing=designRouting(goal,draft,route=>{
    const parts=(!!route?.parts||route?.verilog)&&route.state!=='concept'
    submit.classList.toggle('primary',!parts)
    if(parts&&submit.dataset.says==='Continue')says('Ask for ideas instead')
  },true,how=>create(how))
  async function create(how){
    const parts=how==='parts',verilog=how==='verilog'
    const brief=goal.value.trim()
    if(!name.value.trim()&&!brief){
      hint.textContent='Write what the circuit should do first, or pick an example below. A project name alone also works.'
      return goal.focus()
    }
    const design_provider=provider.value
    const said=brief?(await routing.resolve().catch(()=>null))?.name||brief:''
    const base=said.replace(/[^\p{L}\p{N}_. ()+-]/gu,' ').replace(/^[^\p{L}\p{N}_]+/u,'').replace(/\s+/g,' ').trim().replace(/^(.{1,60})(?:\s.*)?$/u,'$1').slice(0,60).replace(/(?:[\s,;:.(]+(?:a|an|the|for|with|and|or|of|in|to|at|from|un|una|el|la|de|con|y|para|en))+$/iu,'').replace(/[ ,;:.(-]+$/u,'')||'Design'
    let auto=base
    for(let i=2;state.projects.some(p=>p.toLowerCase()===auto.toLowerCase());i++)auto=base+' '+i
    submit.disabled=true
    try{
      // A whole system starts from a plan. Anything else starts as one design.
      if(brief&&!verilog&&draft.planned&&await api('plan-hint',{text:brief})){
        const made=await freshProject('create',{name:name.value.trim()||auto,brief:'',design_provider})
        if(!made)return
        startDraft={provider:design_provider}
        await switchProject(made)
        if(project!==made)return
        const stamp=revision
        await api('plan-make',{project:made,block:'',goal:brief})
        if(stamp!==revision)return
        return await switchProject(made,'','Plan')
      }
      const result=await freshProject('create',{name:name.value.trim()||auto,brief,design_provider,choice:verilog?'verilog':parts?'auto':draft.choice})
      if(!result)return
      startDraft={provider:design_provider}
      if(typeof result==='string')await switchProject(result)
      else if(parts){
        await api('add-parts',{project:result.project,block:'',key:result.block})
        await switchProject(result.project)
      }
      else if(verilog)await switchProject(result.project,result.block,'Verilog')
      else{
        await switchProject(result.project,result.block,'Assistant',false,'',
          {prompt:brief,name:design_provider,choice:draft.choice})
      }
    }finally{submit.disabled=false}
  }
  const submit=button('Continue',()=>create(false),'primary')
  // What the button says, in English. The page may show it in another language.
  const says=text=>{submit.dataset.says=submit.textContent=text}
  says('Continue')
  const hint=el('p','','startHint'),plan=group('startPlan'),planBox=el('input'),planLabel=el('label')
  planBox.type='checkbox'
  planBox.checked=draft.planned=true
  planBox.onchange=()=>{draft.planned=planBox.checked;goal.oninput()}
  planLabel.append(planBox,el('span','Plan the whole system first: specs, blocks with limits and a full test. Nothing is sent anywhere.'))
  plan.append(planLabel)
  plan.hidden=true
  let asked=0,timer=0
  async function system(){
    const mine=++asked,text=goal.value
    const whole=text.trim().length>8&&await api('plan-hint',{text})
    if(mine!==asked||!plan.isConnected)return
    plan.hidden=!whole
    routing.node.hidden=whole&&draft.planned
    if(whole&&draft.planned)hint.textContent='Silicø works the plan out on this computer. You can change every number after.'
    if(whole&&draft.planned)says('Plan the system')
    else if(submit.dataset.says==='Plan the system')says('Continue')
  }
  goal.oninput=name.oninput=()=>{
    clearTimeout(timer)
    timer=setTimeout(system,250)
    routing.refresh()
    draft.goal=goal.value
    draft.name=name.value
    const empty=!goal.value.trim()&&!!name.value.trim()
    says(empty?'Create empty project':'Continue')
    hint.textContent=empty?'You can add designs and files later.':'Next, attach files and review the request. Nothing is sent until you approve.'
  }
  goal.oninput()
  name.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)submit.click()}
  goal.onkeydown=e=>{
    if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)&&!e.isComposing){e.preventDefault();submit.click()}
  }
  const examples=group('row startExamples',el('small','Try a request'))
  for(const [label,brief] of [
    ['5.8 GHz VCO','Design a 5.8 GHz VCO. Compare two bias currents and explain the tuning range.'],
    ['Heartbeat radar',radarRequest],
    ['NMOS sweep','Plot NMOS drain current for two channel widths as the gate voltage rises.'],
    ['16-bit multiplier','Design a 16-bit multiplier. Compare area and timing for two implementations.']
  ])examples.append(button(label,()=>{
    if(goal.value.trim()&&!confirm('Replace your current goal?'))return
    goal.value=brief
    goal.oninput()
    goal.focus()
  }))
  const controls=group('row startControls',name,provider,settings,submit)
  const how=el('ol','','startHow')
  for(const text of ['Describe the goal','Review what will be sent','Test on this computer','Compare measured options'])how.append(el('li',text))
  const more=el('li')
  more.append(button('How it works',()=>openGuide('steps'),'link'))
  how.append(more)
  const start=group('projectStart',el('h1','What should we design?'),hint,group('startComposer',goal,routing.node,promptHelp(goal,draft),plan,controls),examples,
    // The way in for someone without an AI account. It must not wait at the end of the page.
    group('row startFree',el('small','No AI account?'),button('Run four trials here',()=>guide('mul16')),button('Read a recorded run',showRecorded),button('Simulate a buffer',()=>openTool(frameLab))))
  const shelf=(title,link,place,cards)=>group('startShelf',row(el('small',title),button(link,()=>visit(place),'link')),group('placeGrid',...cards))
  if(state.catalog.items.length)start.append(shelf('Your projects','All projects','Projects',recentProjects(4).map(projectCard)))
  const all=Object.keys(state.tasks)
  const picks=[...new Set([...['ota','mul16',rfNames().find(k=>rfFamily(k)==='lna'),'mzi'].filter(n=>state.tasks[n]),...all])].slice(0,4)
  if(picks.length)start.append(shelf('Examples with a fixed test','All '+all.length+' examples','Examples',picks.map(exampleCard)))
  start.append(how)
  c.replaceChildren(start)
  goal.focus()
}
async function refreshCatalog(){
  const stamp=revision
  const fresh=await api('state')
  if(stamp!==revision)return
  state=fresh
  if(tab==='Projects'||(project&&!legacy&&!blockId&&tab==='Overview'))render()
  else sidebar()
}
async function organize(scope,changes){
  await api('organize',{project:scope,block:'',...changes})
  await refreshCatalog()
}
function categoryDialog(previous='',scope=''){
  askName(previous?'Rename category':'New category','Category name',previous?'Rename':'Create',previous,async name=>{
    await api('category',{name,previous})
    if(scope)await organize(scope,{category:name})
    else await refreshCatalog()
  })
}
function moveProject(item){
  const list=el('select')
  list.ariaLabel='Project category'
  list.add(new Option('Automatic',''))
  for(const name of state.catalog.groups)list.add(new Option(name,name))
  list.value=item.auto?'':item.category
  const told=el('p','','caution')
  const doing=(label,work)=>button(label,async()=>{
    told.textContent=''
    try{await work()}catch(error){told.textContent=error.message}
  })
  modal(item.title,row(
    doing('Rename',()=>askName('Rename project','Project name','Rename',item.title,async name=>{
      await api('project-rename',{project:item.name,block:'',name})
      await refreshCatalog()
    })),
    doing('Duplicate',()=>askName('Duplicate project','Name of the copy','Duplicate',item.title+' '+say('copy'),async name=>{
      const made=await freshProject('project-copy',{project:item.name,block:'',name})
      if(made)await switchProject(made)
    })),
    doing('Delete',()=>{
      modal('Delete '+item.title+'?',el('p','Its designs, results and files leave the list. You can bring them back from Deleted projects, at the end of the Projects page.'),told,
        row(button('Delete project',async()=>{
          try{
            // Edits go to the disk first, so a restored project has them.
            if(!await mayForget(item.name))return
            await api('project-delete',{project:item.name,block:''})
          }catch(error){told.textContent=error.message;return}
          forgetProject(item.name)
          $('modal').close()
          if(project===item.name)await switchProject('')
          if(tab!=='Projects')visit('Projects')
          await refreshCatalog()
        },'primary'),button('Keep it',()=>$('modal').close())))
    })),told,el('h3','Category'),el('p','Changing category keeps every design, experiment and file in place.'),
    list,row(button('Move project',async()=>{
      await organize(item.name,{category:list.value||null})
      $('modal').close()
    },'primary'),button('New category',()=>categoryDialog('',item.name)),
    button(item.favorite?'Remove favorite':'Add to favorites',async()=>{
      await organize(item.name,{favorite:!item.favorite})
      $('modal').close()
    })))
}
function designDialog(b){
  const told=el('p','','caution'),parts=state.blocks.filter(x=>x.parent===b.id).length
  modal(b.name,el('p',parts?'Its parts go with it when you delete it. You can bring them back from the overview of the project.':'A deleted design can be brought back from the overview of the project.'),told,row(
    button('Rename',()=>askName('Rename design','Design name','Rename',b.name,async name=>{
      await api('rename-block',{key:b.id,block:'',name})
      await refreshCatalog()
    })),
    button('Delete design',async()=>{
      try{await api('remove-block',{key:b.id,block:''})}
      catch(error){told.textContent=error.message;return}
      $('modal').close()
      await refreshCatalog()
    })))
}
function blockList(host){
  const side=host.id==='tree'
  const draw=(parent,level)=>{
    for(const b of state.blocks.filter(x=>x.parent===parent)){
      const circuit=b.choice==='circuit'
      const open=button('',()=>circuit?benchOpen(b):openBlock(b.id),b.id===blockId?'active':'')
      open.append(el('span',b.name))
      const kind=circuit?'Circuit simulator':b.choice==='verilog'?'Digital circuit in Verilog':''
      if(!side)open.append(el('small',kind||benchName(b.bench||b.suggested)))
      open.title=b.name+' · '+(kind||benchName(b.bench))
      open.style.paddingLeft=(10+Math.min(level,5)*14)+'px'
      const child=button('+',()=>blockDialog(b),'projectMore')
      child.ariaLabel='Add a block to '+b.name
      child.title=child.ariaLabel
      const line=group('projectLine',open,child)
      if(!side){
        const more=button('•••',()=>designDialog(b),'projectMore')
        more.ariaLabel=say('Rename or delete')+' '+b.name
        more.title=more.ariaLabel
        line.append(more)
      }
      line.dataset.design=b.id
      if(level)line.classList.add('nested')
      host.append(line)
      draw(b.id,level+1)
    }
  }
  draw('',0)
}
// The sidebar shows one thing at a time: the places of Studio, one project, or the examples.
const places={'New project':'#new',Projects:'#projects',Examples:'#examples',Tools:'#tools'}
function atHome(){return Object.hasOwn(places,tab)}
function rememberProject(name){
  try{
    const seen=JSON.parse(window.localStorage.getItem('silico-recent'))
    window.localStorage.setItem('silico-recent',JSON.stringify([name,...(Array.isArray(seen)?seen:[]).filter(n=>n!==name)].slice(0,12)))
  }catch{}
}
// Favorites first, then the projects opened last in this browser.
function recentProjects(limit){
  let seen=[]
  try{seen=JSON.parse(window.localStorage.getItem('silico-recent'))}catch{}
  if(!Array.isArray(seen))seen=[]
  const rank=p=>seen.includes(p.name)?seen.indexOf(p.name):seen.length
  return [...state.catalog.items].sort((a,b)=>b.favorite-a.favorite||rank(a)-rank(b)).slice(0,limit)
}
function navButton(label,open,active,count){
  const item=button(label,open,active?'active':'')
  if(active)item.setAttribute('aria-current','page')
  if(count!==undefined)item.append(el('small',String(count)))
  return item
}
function categoriesDialog(){
  const rows=group('categoryEditor')
  for(const category of state.catalog.groups.slice(state.catalog.builtins)){
    rows.append(row(el('span',category),button('Rename',()=>categoryDialog(category),'link')))
  }
  modal('Categories',el('p','Use the menu of a project to move it. Choose Automatic to restore local sorting.'),
    rows,button('New category',()=>categoryDialog(),'primary'))
}
function sidebar(){
  const list=$('catalog'),tree=$('tree'),tools=$('tools')
  const level=atHome()||inLab()||state.study?'home':project&&!legacy?'project':'examples'
  $('navigation').dataset.level=level
  $('create').hidden=list.hidden=level!=='home'
  tree.hidden=level==='home'
  tools.hidden=!state.study
  list.replaceChildren()
  tree.replaceChildren()
  tools.replaceChildren()
  if(level==='home'){
    const items=state.catalog.items
    if(state.study)tools.append(button('Model setup',setup),el('p','Launch full Studio to simulate a design.'))
    else{
      list.append(navButton('Projects',()=>visit('Projects'),tab==='Projects',items.length),
        navButton('Examples',()=>visit('Examples'),tab==='Examples',Object.keys(state.tasks).length))
      if(inFlow())list.append(group('navNested',...flowList().map(n=>navButton(toolNames[n],()=>openTool(n),tab===n))))
      list.append(navButton('Tools',()=>visit('Tools'),tab==='Tools'))
      if(inLab()&&!inFlow()&&tab!=='Credits')list.append(group('navNested',...toolList().map(n=>navButton(toolNames[n],()=>openTool(n),tab===n||tab===frameLab&&n==='Verilog bench'))))
      list.append(navButton('Credits',()=>openTool('Credits'),tab==='Credits'))
    }
    const shown=state.study?items:recentProjects(6)
    if(shown.length)list.append(el('h3',state.study?'Projects':'Recent'))
    for(const p of shown)list.append(navButton(p.title||p.name,()=>resumeProject(p.name)))
    return
  }
  if(level==='project'){
    const pick=el('select')
    pick.ariaLabel='Switch project'
    for(const p of state.catalog.items)pick.add(new Option(p.title||p.name,p.name))
    pick.value=project
    pick.onchange=()=>resumeProject(pick.value)
    tree.append(button('← All projects',()=>visit('Projects'),'navBack'),pick,
      navButton('Overview',()=>openBlock(),!blockId&&tab==='Overview'),
      ...(state.plan?[navButton('Plan',()=>openBlock('','Plan'),tab==='Plan')]:[]),el('h3','Designs'))
    blockList(tree)
    tree.append(button('+ Add design',()=>blockDialog(),'addDesign'),el('hr'),
      navButton('System',()=>openBlock('','System'),tab==='System'),
      navButton('Verification',()=>openBlock('','Verification'),tab==='Verification'),
      navButton('Papers',()=>openBlock('','Research'),!blockId&&tab==='Research'),
      navButton('Files',()=>openBlock('','Context'),!blockId&&tab==='Context'))
    if(state.legacy)tree.append(button('Earlier runs & sources',()=>switchProject(project,'','Overview',true)))
  }else{
    tree.append(project?button('← '+project,()=>switchProject(project),'navBack'):button('← All examples',()=>visit('Examples'),'navBack'))
    for(const domain of new Set(Object.values(state.tasks).map(t=>t.domain))){
      tree.append(el('h3',domainName(domain)))
      for(const [name,item] of Object.entries(state.tasks)){
        if(item.domain!==domain)continue
        const entry=navButton('',()=>selectTask(name),name===task)
        const short=shortNames[rfFamily(name)]||item.short||item.title||'Custom task'
        entry.append(el('b',name.toUpperCase()),...(short.toLowerCase()===name?[]:[el('span',short)]))
        entry.title=titleOf(name)
        tree.append(entry)
      }
    }
  }
  tree.append(el('hr'),button('Tools',()=>visit('Tools')),button('Credits',()=>openTool('Credits')))
}
const domainName=d=>d==='rf'?'RF':d?d[0].toUpperCase()+d.slice(1):'Other'
function placeCard(title,lines,open,extra){
  const main=button('',open,'placeOpen')
  main.append(el('b',title),...lines.filter(Boolean).map(text=>el('span',text)))
  return group('placeCard',main,...(extra?[extra]:[]))
}
function placeChips(choices,chosen,pick){
  const bar=group('row placeChips')
  for(const [key,label,count] of choices){
    const item=navButton(label,()=>pick(key),false,count)
    item.className=key===chosen?'active':''
    item.setAttribute('aria-pressed',String(key===chosen))
    bar.append(item)
  }
  return bar
}
function projectCard(p){
  const more=button('•••',()=>moveProject(p),'projectMore')
  more.ariaLabel=say('Organize')+' '+(p.title||p.name)
  more.title=more.ariaLabel
  return placeCard((p.favorite?'★ ':'')+(p.title||p.name),[...(p.plan?['System plan']:[]),p.count===1?'1 design':p.count?p.count+' designs':p.plan?'':'No designs yet',p.category],()=>resumeProject(p.name),more)
}
function exampleCard(name){
  const t=state.tasks[name],o=t.objective
  const goal=o?(o.direction==='maximize'?'Maximize ':'Minimize ')+(metricLabels[o.metric]||t.metrics?.[o.metric]||o.metric):''
  return placeCard(name.toUpperCase(),[titleOf(name),[goal,t.pdk].filter(Boolean).join(' · ')],()=>switchProject('','','Overview',false,name))
}
let projectFilter='',exampleFilter=''
function projectsPage(c){
  const {items,groups}=state.catalog
  const search=inputFor('Search projects')
  search.type='search'
  const grid=group('placeGrid'),filters=group(''),shelf=group('goneShelf')
  function draw(){
    const used=groups.filter(g=>items.some(p=>p.category===g))
    if(projectFilter&&projectFilter!=='★'&&!used.includes(projectFilter))projectFilter=''
    filters.replaceChildren(placeChips([['','All',items.length],...(items.some(p=>p.favorite)?[['★','Favorites']]:[]),...used.map(g=>[g,g])],projectFilter,key=>{projectFilter=key;draw()}))
    const text=search.value.trim().toLowerCase()
    const shown=items.filter(p=>(!projectFilter||(projectFilter==='★'?p.favorite:p.category===projectFilter))&&((p.title||p.name)+' '+p.category).toLowerCase().includes(text))
    grid.replaceChildren(...shown.map(projectCard))
    if(!shown.length)grid.append(el('p',items.length?'No matching projects.':'No projects yet. Describe a design to start the first one.'))
  }
  search.oninput=draw
  draw()
  const head=row(el('h1','Projects'),button('+ New project',()=>visit('New project'),'primary'))
  head.classList.add('placeHead')
  c.replaceChildren(group('placePage',head,el('p','Your designs, papers and results, saved on this computer.','placeIntro'),
    row(search,button('Categories',categoriesDialog,'link')),filters,grid,shelf))
  const stamp=revision
  api('project-deleted',{project:'',block:''}).then(gone=>{
    if(stamp!==revision||!gone.length)return
    const box=el('details'),list=el('ul','','goneList')
    box.append(el('summary','Deleted projects · '+gone.length),el('p','They stay on this computer, outside the list.'),list)
    for(const p of gone){
      const line=el('li'),name=el('b',p.title),day=p.when.slice(0,4)+'-'+p.when.slice(4,6)+'-'+p.when.slice(6,8)
      name.dataset.keep=''
      line.append(name,el('small',(p.count===1?'1 design':p.count+' designs')+' · '+day),button('Restore',async()=>{
        if(await freshProject('project-restore',{project:'',block:'',id:p.id}))await refreshCatalog()
      }))
      list.append(line)
    }
    shelf.append(box)
  }).catch(()=>{})
}
function examplesPage(c){
  const names=Object.keys(state.tasks)
  const domains=[...new Set(names.map(n=>state.tasks[n].domain))]
  const grid=group('placeGrid'),filters=group('')
  function draw(){
    filters.replaceChildren(placeChips([['','All',names.length],...domains.map(d=>[d,domainName(d),names.filter(n=>state.tasks[n].domain===d).length])],exampleFilter,key=>{exampleFilter=key;draw()}))
    grid.replaceChildren(...names.filter(n=>!exampleFilter||state.tasks[n].domain===exampleFilter).map(exampleCard))
  }
  if(!domains.includes(exampleFilter))exampleFilter=''
  draw()
  c.replaceChildren(group('placePage',el('h1','Examples'),
    el('p','Circuits that come with a fixed test. Read one, measure it on this computer or ask a model to improve it.','placeIntro'),
    el('h2','Whole systems'),el('p','Start from one sentence. Silicø turns it into specs, blocks with limits and a full test, on this computer and without a model.','placeIntro'),
    group('placeGrid',placeCard('Heartbeat radar',['Reads breathing and heartbeat without contact. Six blocks, from the oscillator to the converter, and 100 simulated people.'],startRadar)),
    el('h2','Circuits'),filters,grid,
    el('h2','Reference flows'),el('p','Fixed designs worked through with other open tools. They show a flow from start to end and take no input.','placeIntro'),
    group('placeGrid',...flowList().map(n=>placeCard(toolNames[n],[toolNotes[n]],()=>openTool(n))))))
}
const toolNotes={
  'S-parameters':'Open a Touchstone file and read it: every curve on one chart, a Smith chart, markers and matched ranges. Add a second file to compare.',
  'Inductor calculator':'Size a spiral inductor: the inductance of a geometry, or the coils that give the inductance you want.',
  'Transistor explorer':'Sweep a transistor, size it by gm/Id and check the result with ngspice.',
  'Netlist schematic':'Simulate a circuit of your own on the transistors of an open kit, from a SPICE netlist or an xschem drawing, and draw its schematic.',
  'Verilog bench':'Test a digital circuit of your own: simulate its Verilog, turn it into gates of an open kit, see how fast the clock can be and lay it out.',
  'GDS explorer':'Open a GDSII or OASIS layout from your computer and turn it in 3D.',
  'RF simulation':'A spiral inductor from the IHP kit, solved with openEMS and Palace at 5.8 GHz.',
  'Physical design':'The 16-bit multiplier placed and routed on the IHP process.',
  'Design sheets':'Planar, FinFET, GAA and CFET concepts for a 6T SRAM cell, side by side.'
}
function toolsPage(c){
  c.replaceChildren(group('placePage',el('h1','Tools'),
    el('p','Each tool works on a file of your own, outside any project. Nothing you open here is uploaded.','placeIntro'),
    group('placeGrid',...toolList().map(n=>placeCard(toolNames[n],[toolNotes[n]],()=>openTool(n)))),packagesPart()))
}
function placeView(c){
  if(tab==='Projects')return projectsPage(c)
  if(tab==='Examples')return examplesPage(c)
  if(tab==='Tools')return toolsPage(c)
  return projectStart(c)
}
const briefDrafts=new Map()
function briefEditor(parent){
  const brief=el('textarea')
  brief.id='brief'
  brief.ariaLabel='Design brief'
  brief.maxLength=8000
  lengthNote(brief)
  brief.placeholder='Describe the circuit or question in your own words…'
  brief.rows=4
  const title=inputFor('Design name (optional)')
  // Keep the unsent brief with the same project through renames and restores.
  const draft=draftKey(project,'brief',parent?.id||'',false)
  const saved=briefDrafts.get(draft)
  if(saved){brief.value=saved.brief;title.value=saved.title}
  const model=saved||{}
  const routing=designRouting(brief,model,()=>briefDrafts.set(draft,model),true,how=>add(how))
  brief.oninput=title.oninput=()=>{
    Object.assign(model,{brief:brief.value,title:title.value})
    briefDrafts.set(draft,model)
    routing.refresh()
  }
  const create=button(parent?'Add block':'Add design',()=>add(),'primary')
  async function add(how=''){
    if(!brief.value.trim())return brief.focus()
    create.disabled=true
    const scope=project
    try{
      const key=await api('new-block',{name:title.value.trim(),brief:brief.value,choice:how==='verilog'?how:how?'auto':model.choice,parent:parent?.id||''})
      if(how==='parts')await api('add-parts',{block:'',key})
      assistantDrafts.set(draftKey(scope,'assistant',key,false),{prompt:brief.value,name:designProvider(scope,key),choice:model.choice})
      briefDrafts.delete(draft)
      if(project!==scope||!create.isConnected)return
      if($('modal').open)$('modal').close()
      await openBlock(how==='parts'?'':key,how==='parts'?'Overview':how==='verilog'?'Verilog':'Assistant')
    }finally{create.disabled=false}
  }
  const ideas=row(...['Design a 5.8 GHz VCO','Sweep an NMOS transistor','Study a 2.4 GHz PLL',rfNames().length?'Design a 10 GHz LNA':'Design a SKY130 OTA'].map(label=>button(label,()=>{
    if(!brief.value.trim()||confirm('Replace your current brief?'))brief.value=label
    brief.oninput()
    brief.focus()
  })))
  return group('briefEditor',title,brief,routing.node,promptHelp(brief,model),row(el('small','Saved locally. No model or simulation starts here.'),create),ideas)
}
// Each design says how far it got and what comes next, so the list answers it without opening every one.
async function designStages(list){
  const stamp=revision
  const found=await api('project-stages',{block:''}).catch(()=>null)
  if(!found||stamp!==revision||!list.isConnected)return
  for(const line of list.children){
    const b=state.blocks.find(x=>x.id===line.dataset.design),stages=found[line.dataset.design]
    if(!b||!stages||b.choice==='circuit')continue
    if(b.choice==='verilog'){
      line.firstChild.append(el('small',hdlStanding(stages.verilog),'designNote'))
      continue
    }
    const {items,note}=standingText(stages,isRF(b.bench||b.suggested||''))
    const dots=el('span','','designDots')
    for(const item of items.filter(i=>i.state!=='none')){
      const step=el('span','',item.state)
      step.append(el('i',item.state==='done'?'✓':'',item.state),el('b',item.label))
      dots.append(step)
    }
    line.firstChild.append(dots,el('small',note,'designNote'))
  }
}
function blockDialog(parent){
  modal(parent?'Add a block to '+parent.name:'Add a design',briefEditor(parent))
  $('body').querySelector('textarea').focus()
}
function projectHome(c){
  const item=activeProject()
  c.append(row(button(item.category+(item.auto?' · Auto':''),()=>moveProject(item)),button(item.favorite?'★ Favorite':'☆ Favorite',()=>organize(project,{favorite:!item.favorite}),'link')))
  if(state.blocks.length){
    const header=el('header')
    header.append(el('h2','Designs'),button('+ Add design',()=>blockDialog(),'primary'))
    const list=group('designList')
    blockList(list)
    c.append(header,list)
    designStages(list)
  }else if(state.plan)c.append(el('h2','This project has a plan'),el('p','The plan holds the specs, the blocks with their limits and the full test. Start a block from there and it keeps its limits.'),
    row(button('Open the plan',()=>visit('Plan'),'primary'),button('+ Add design',()=>blockDialog())))
  else c.append(el('h2','What would you like to design, simulate or investigate?'),briefEditor())
  if(state.removed?.length){
    const box=el('details'),list=el('ul','','goneList')
    box.append(el('summary','Deleted designs · '+state.removed.length),list)
    for(const b of state.removed){
      const line=el('li'),name=el('b',b.name)
      name.dataset.keep=''
      line.append(name,button('Restore',async()=>{
        await api('restore-block',{key:b.id,block:''})
        await refreshCatalog()
      }))
      list.append(line)
    }
    c.append(box)
  }
  if(state.legacy)c.append(button('Open earlier runs and sources',()=>switchProject(project,'','Overview',true)))
}
const benchDesc=k=>isRF(k)?'IHP SG13G2 · '+rfTitle(k)+' · '+rfVolts(k)+' · 50 Ω.':({
  mixer:'IHP SG13G2 · Four NMOS switches compare the echo with a 5.8 or 10 GHz carrier. The test simulates I. Q uses the same circuit with the carrier shifted by 90°.',
  baseband:'IHP SG13G2 · First stage of a baseband amplifier: a PMOS pair and two load resistors. The test reads its gain, and its noise at 1 Hz and at 100 kHz.',
  adc:'IHP SG13G2 · Dual-slope converter: an integrator, a comparator and a counter. The test converts seventeen levels on transistors and adds the noise.',
  vco:'IHP SG13G2 · Cross-coupled NMOS pair and MOS varactor. Sweep control voltage from 0 to 1.2 V in ngspice.',
  mos:'IHP SG13G2 LV NMOS · ngspice DC sweep at 27 °C. Adjust device dimensions and drain voltage.',
  pll:'Linear second-order, type-II loop. Estimate the response to a small reference change. No transistor circuit, acquisition, jitter or phase noise.',
  ota:'SKY130 · Gain, bandwidth and bias current.',
  mul16:'SKY130 · Fixed 16 × 16 multiplier interface.',
  wdm4:'SiEPIC EBeam · Four channels on a fixed die.',
  mzi:'SiEPIC EBeam · Two-arm interferometer.',
  ldo:'SKY130 · 1.8 V in, 1.2 V out, 0.1 to 10 mA, 470 nF output capacitor unless the request asks for another one.',
  comparator:'SKY130 · Clocked at 200 MHz, 1.8 V. Eight decisions down to 5 mV.',
  iref:'SKY130 · One small current that holds over supply, temperature and process.',
  miller:'SKY130 · Two stages, 1.8 V. The request sets the load.',
  ota5t:'SKY130 · PMOS input pair, 1.8 V. The request sets the load.',
  ringosc:'SKY130 · Frequency set by a bias current, 1.8 V.',
  crc32:'SKY130 · One byte per clock. A model improves the Verilog.',
  popcount32:'SKY130 · Counts the ones of 32 bits. A model improves the Verilog.',
}[k])
function briefView(c,b){
  if(b.name!==b.brief)c.append(el('p',b.brief,'briefText'))
  c.append(row(button('Add block',()=>blockDialog(b)),button('Rename',()=>askName('Rename design','Design name','Rename',b.name,async name=>{
    await api('rename-block',{key:b.id,name})
    await openBlock(b.id,'Overview')
  })),button('Find papers',()=>visit('Research'))))
  if(b.bench){
    c.append(el('h3',benchName(b.bench)),el('p',benchDesc(b.bench)),button(localStudy(b)?'Open simulation':'Set up run',()=>visit('Overview'),'primary'))
    return
  }
  const available=[...Object.keys(studyTitles),...Object.keys(state.tasks)]
  function offer(k){
    const start=button(localStudy(b)===k?'Open simulation':say('Use this circuit')+': '+say(benchName(k)),async()=>{
      if(localStudy(b)===k)return visit('Overview')
      start.disabled=true
      try{
        await api('bind',{key:b.id,bench:k})
        await openBlock(b.id,'Overview')
      }finally{start.disabled=false}
    },'primary')
    return group('benchOption',group('',el('b',benchName(k)),el('p',benchDesc(k))),start)
  }
  const suggested=available.includes(b.suggested)?b.suggested:''
  c.append(el('h3',suggested?'Suggested experiment':'Study this design'),
    el('p',suggested?localStudy(b)?'Check the settings before you run. The first successful simulation saves this experiment to the design.':'Check the operating conditions and enter your requirements under Limits.':'No matching simulator was identified. Keep this brief for research or choose a compatible experiment below.'))
  if(suggested)c.append(offer(suggested))
  const options=el('details')
  options.append(el('summary','Browse available experiments'),...available.filter(k=>k!==suggested).map(offer))
  c.append(options,el('p','To try another experiment later, add a separate design.'))
}

// A study with limits of its own. One saved before it named its kind is a mixer.
const studyKind=result=>result.bench||'mixer'
const studyMiss=r=>r.max!=null?r.value>r.max:r.value<r.min
function mixerOutcome(result){
  const misses=result.limits.filter(studyMiss),kind=studyKind(result)
  const limits=result.limits.map(r=>say(r.label)+(r.max!=null?' ≤ '+r.max:' ≥ '+r.min)+(r.unit?' '+r.unit:'')).join(' · ')
  return [misses.length?'Misses: '+misses.map(r=>say(r.label)).join(', '):kind==='mixer'?'Both mixer limits are met.':result.limits.length>1?'Every limit is met.':'The limit is met.',limits,
    kind==='mixer'?'Compare the output noise at 1 Hz and the current needed to drive each side.':kind==='adc'?'Compare the slow noise, the noise of one conversion and the counter step: the largest of them sets the useful bits.':'Compare the noise at 1 Hz and the power. The chest moves near 1 Hz.']
}
const studyNotes={
  baseband:['Breathing and heartbeat fall between 0.1 and 10 Hz. The curve is the noise of the stage, referred to its input.',
    'The source is 120 Ω a side at 0.15 V, like the output of the mixer test. A noise figure compares the noise of the stage with the noise of that source alone.',
    'The test counts both input transistors, the tail mirror, the two loads and the source. It leaves out the stage after this one, the removal of the fixed level and mismatch.'],
  adc:['Seventeen steady inputs are converted on transistors. The curve is the distance of each answer from a straight line.',
    'The noise comes from a noise analysis of the same circuit. Noise slower than 200 Hz counts in full. Faster noise is averaged over the eight conversions of each sample, 50 samples a second. The counter step is not averaged.',
    'The test leaves out the logic, the references, the supply and mismatch, which in this converter only moves the zero and the scale.'],
}
function plotStudy(host,result){
  const {labels,rows,readings}=result
  const chart=el('canvas'),sweep=el('input'),readout=el('p'),measure=el('select')
  chart.height=480
  measure.ariaLabel='Vertical axis'
  labels.slice(1).forEach((label,i)=>measure.add(new Option(label,String(i+1))))
  sweep.type='range'
  sweep.ariaLabel=labels[0]
  sweep.min=0
  sweep.max=rows.length-1
  sweep.value=result.nearest??Math.floor(rows.length/2)
  if(result.waves)measure.add(new Option('Output waveform (V)','wave'))
  const plotWidth=()=>Math.max(700,Math.min(1440,chart.clientWidth*2))
  function draw(){
    const wave=measure.value==='wave'
    const col=wave?1:Number(measure.value),pt=rows[Number(sweep.value)]
    const series=wave?result.waves[Number(sweep.value)]:rows
    const data=series.map(r=>r[col]).filter(Number.isFinite)
    const target=result.waves&&!wave&&col===1?result.values.target:null
    if(target!==null)data.push(target)
    const lo=Math.min(...data),hi=Math.max(...data)
    const width=chart.width=plotWidth()
    const span=width-255
    const x=t=>184+t/series.at(-1)[0]*span
    const y=v=>402-(v-lo)/(hi-lo||1)*345
    const g=chart.getContext('2d')
    const fmt=v=>v==null?'—':Math.abs(v)<.001&&v!==0?v.toExponential(2):Number(v.toPrecision(result.limits?4:result.waves?5:8)).toString()
    g.fillStyle='#10183b'
    g.fillRect(0,0,width,480)
    g.font='24px ui-monospace,Menlo,monospace'
    g.fillStyle='#c8d6fe'
    g.textAlign='right'
    for(let i=0;i<5;i++){
      const v=lo+i*(hi-lo)/4
      g.fillText(fmt(v),166,y(v)+7,156)
      g.fillStyle='#293969'
      g.fillRect(184,y(v),span,2)
      g.fillStyle='#c8d6fe'
    }
    g.textAlign='center'
    for(let i=0;i<=4;i++){
      const v=series.at(-1)[0]*i/4
      g.fillText(String(+v.toPrecision(4)),x(v),450,span/4-8)
    }
    if(target!==null){
      g.strokeStyle='#ffbc63'
      g.lineWidth=3
      g.setLineDash([12,8])
      g.beginPath()
      g.moveTo(184,y(target))
      g.lineTo(184+span,y(target))
      g.stroke()
      g.setLineDash([])
    }
    g.strokeStyle='#5ce8d9'
    g.lineWidth=4
    g.beginPath()
    for(const r of series)if(r[col]!=null)g.lineTo(x(r[0]),y(r[col]))
    g.stroke()
    if(wave){
      chart.ariaLabel='Differential output in volts versus elapsed time in nanoseconds'
      readout.textContent=fmt(pt[0])+' V control · '+pt[1].toFixed(4)+' GHz · Time (ns)'
      sweep.setAttribute('aria-valuetext',readout.textContent)
      return
    }
    g.fillStyle='#ffbc63'
    g.fillRect(x(pt[0]),45,2,364)
    if(pt[col]!=null){
      g.beginPath()
      g.arc(x(pt[0]),y(pt[col]),8,0,Math.PI*2)
      g.fill()
    }
    chart.ariaLabel=say(labels[col])+' / '+say(labels[0])
    readout.textContent=say(labels[0])+'  '+fmt(pt[0])+'    /    '+say(labels[col])+'  '+fmt(pt[col])
    sweep.setAttribute('aria-valuetext',readout.textContent)
  }
  measure.onchange=sweep.oninput=draw
  const csv=button('Download CSV',()=>saveFile([labels,...rows].map(r=>r.join(',')).join('\n'),result.id+'.csv','text/csv'))
  host.replaceChildren(group('studyStats',...Object.entries(readings).map(([k,v])=>reading(k,Number(v.toPrecision(result.limits?4:7))))),
    group('studyChart',row(measure,readout),chart,sweep),
    row(csv,button('Save experiment',()=>saveFile(JSON.stringify(result,null,2),result.id+'.json','application/json'))))
  if(result.waves){
    const target=result.values.target,inside=result.estimate!=null
    const verdict=group('runOutcome'+(inside?'':' issue'),
      el('b',target+' GHz is '+(inside?'inside':'outside')+' the simulated tuning range'),
      el('p',inside?'Estimated control voltage ≈ '+result.estimate.toFixed(3)+' V by interpolation. The dashed line marks your target.':(target<Math.min(...rows.map(r=>r[1]))?'Increase':'Decrease')+' tank capacitance and run again.'))
    host.prepend(verdict)
    host.append(el('p','Use the slider to inspect each control voltage. Select Output waveform to see one nanosecond of differential output.'))
    host.append(button('Download SPICE netlist',()=>saveFile(result.netlist,result.id+'.spice','text/plain')))
  }
  if(result.limits){
    const [title,limits]=mixerOutcome(result),notes=studyNotes[studyKind(result)]
    host.prepend(group('runOutcome'+(result.limits.some(studyMiss)?' issue':''),el('b',title),el('p',limits)))
    if(notes)host.append(...notes.map(text=>el('p',text)),row(button('Download SPICE netlist',()=>saveFile(result.netlist,result.id+'.spice','text/plain'))))
    else host.append(el('p','Breathing and heartbeat fall between 0.1 and 10 Hz. The curve bounds the noise at the differential output.'),
      el('p','Each side has a 50 Ω source and a 10 kΩ load at 0.15 V. Small pulses at 48 points in a carrier cycle give the voltage loss at a 1 Hz offset and show how much noise reaches the output.'),
      el('p','The test counts resistor and transistor channel noise. It assumes flicker adds in phase for each switch. The bound leaves out LO noise, gate resistance noise, carrier leakage, mismatch and wiring.'),
      row(button('Download RF pulse test',()=>saveFile(result.netlist,result.id+'.spice','text/plain'))))
  }
  if(result.noise)host.append(noisePanel(result.noise))
  if(result.netlist)host.append(detail('SPICE testbench',result.netlist))
  draw()
  const resize=new ResizeObserver(()=>{
    if(!chart.isConnected)resize.disconnect()
    else if(chart.width!==plotWidth())draw()
  })
  resize.observe(chart)
}

const studyDrafts=new Map()
async function studyPanel(c,b,bench){
  const stamp=revision, key=draftKey(project,bench)
  const isVco=bench==='vco'
  const remembered=studyDrafts.get(key)
  const targetMatch=(isVco||bench==='mixer')&&/([0-9]+(?:[.,][0-9]+)?)\s*(g|m)hz\b/i.exec(b.brief+' '+b.name)
  const target=targetMatch?Number(targetMatch[1].replace(',','.'))/(targetMatch[2].toLowerCase()==='m'?1000:1):5.8
  const tank=f=>f>7.5?225:Math.round(1e6/(4*Math.PI**2*f*f)-256)
  const starting=isVco?{target,cap:tank(target),tail:1}:bench==='mixer'?{lo:target}:{}

  const inputs={},form=group('studyParams'),history=el('select'),plot=group('studyResult')
  const savedOption=id=>new Option(id.replace(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})-.*$/,'$1-$2-$3 · $4:$5:$6'),id)
  const note=el('p')
  note.setAttribute('role','status')
  history.ariaLabel='Saved experiments'
  history.hidden=true
  if(b.brief!==b.name)c.append(el('p',b.brief,'briefText'))
  c.append(el('p',benchDesc(bench)))
  const addParts=b.bench==='pll'&&!b.expanded?button('Add five PLL blocks',async()=>{
    await api('expand-pll',{key:b.id})
    await openBlock(b.id,'Overview')
  }):null
  for(const [key,label,val,lo,hi] of state.study_params[bench]){
    const field=el('input')
    field.type='number'
    field.min=lo
    field.max=hi
    field.required=true
    field.step=key==='divider'||bench==='adc'&&key==='bits'?1:'any'
    field.value=remembered?.[key]??starting[key]??val
    field.oninput=()=>{
      if(isVco&&field===inputs.target&&field.validity.valid)inputs.cap.value=tank(field.valueAsNumber)
      remember()
    }
    const caption=el('label',label)
    caption.append(field)
    form.append(caption)
    inputs[key]=field
  }
  function remember(){
    studyDrafts.set(key,Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.value])))
    note.textContent='Inputs changed. Run again to update the result.'
    plot.hidden=true
    if(!history.hidden){
      if(!history.querySelector('option[value=""]'))history.add(new Option('Load saved result…',''),0)
      history.value=''
    }
  }
  function display(result){
    if(stamp!==revision)return
    studyDrafts.delete(key)
    plot.hidden=false
    if(bench==='mixer')inputs.lo.value=result.values.lo??5.8
    for(const [key,value] of Object.entries(result.values))inputs[key].value=value
    history.hidden=false
    history.value=result.id
    history.querySelector('option[value=""]')?.remove()
    note.textContent=result.model+' · Saved locally'
    plotStudy(plot,result)
    plot.prepend(row(button('Use in system',()=>useInSystem(result.id,'study')),button('Discuss this result',()=>discussStudy(result))))
  }
  async function loadResult(){
    const id=history.value
    if(!id)return
    const result=await api('study-read',{id})
    if(id===history.value)display(result)
  }
  history.onchange=loadResult
  let reset
  const run=starter(isVco?'Run VCO sweep':bench==='mixer'?'Test mixer':bench==='baseband'?'Test amplifier':bench==='adc'?'Test converter':bench==='mos'?'Run DC sweep':'Simulate step',async()=>{
    const values={}
    for(const [key,input] of Object.entries(inputs)){
      if(!input.reportValidity())return
      values[key]=input.valueAsNumber
    }
    note.textContent=isVco?'Simulating the tuning range and the phase noise locally…':'Running locally…'
    plot.hidden=true
    for(const input of Object.values(inputs))input.disabled=true
    if(reset)reset.disabled=true
    run.disabled=history.disabled=true
    try{
      const result=await api('study-run',{values,bench})
      if(stamp!==revision)return
      if(!b.bench){
        b.bench=bench
        sidebar()
        if(bench==='pll'){
          studyDrafts.delete(key)
          await openBlock(b.id,'Overview')
          return
        }
      }
      history.add(savedOption(result.id),0)
      display(result)
      standing()
    }catch(error){note.textContent=error.message}
    finally{if(reset)reset.disabled=false;run.disabled=history.disabled=false;for(const input of Object.values(inputs))input.disabled=false}
  },'primary')
  if(isVco){
    reset=button('Reset values',()=>{
      for(const [k,v] of Object.entries(starting))inputs[k].value=v
      remember()
    },'link')
    const assumptions=el('details')
    assumptions.append(el('summary','Circuit and assumptions'),el('p','0.9 V supply, 3 Ω per branch, 1 nH at 4.5 to 7.5 GHz or 0.65 nH at 9.925 to 10.075 GHz, ideal tank capacitors and tail source. A brief current pulse starts each transient. Frequency comes from rising zero crossings over the last 4 ns. Typical corner at 27 °C. When the target is inside the range, small pulses measure how noise shifts the phase, and the noise of the transistors, the coils and the varactor gives the phase noise 100 kHz from the carrier. The ideal tail adds none. Layout and unassisted startup are outside this test.'))
    c.append(form,el('p','Changing the target estimates a new tank capacitance. Adjust it to shift the tuning range.'),row(run,reset,history),note,plot,assumptions)
  }else if(bench==='mixer')c.append(form,el('p','Choose 5.8 or 10 GHz. The LO swing is peak to peak around the gate bias. Each output has its own load capacitor.'),row(run,history),note,plot)
  else if(bench==='baseband')c.append(form,el('p','The pair sets the noise: a larger gate area lowers the noise at 1 Hz. The load resistor sets the gain, as long as the tail current through it leaves the pair room.'),row(run,history),note,plot)
  else if(bench==='adc')c.append(form,el('p','Larger input transistors lower the slow noise. A larger comparator load lowers the noise of one conversion. Each counter bit halves the counter step and doubles the counter clock. The test takes up to a minute.'),row(run,history),note,plot)
  else c.append(form,el('p',bench==='mos'?'The gate sweep runs from 0 to 1.2 V in steps of 5 mV with source and body at ground. The slope of the drain current curve gives gm.':'Assumes a locked loop with a PI zero. Settling means the sampled error stays within 2% of the frequency step.'),
    row(run,history),note,plot)
  if(addParts)c.append(addParts,el('p','Create separate briefs for the detector, charge pump, filter, VCO and divider. They are not wired into this model.'))
  if(!b.bench){
    note.textContent='The first successful run saves this experiment to the design.'
    return
  }
  run.disabled=true
  try{
    const list=await api('study-list')
    if(stamp!==revision)return
    for(const id of list)history.add(savedOption(id))
    if(list.length&&remembered){
      history.add(new Option('Load saved result…',''),0)
      history.value=''
      history.hidden=false
      note.textContent='Showing your edited inputs. Run again or load a saved result.'
    }else if(list.length)await loadResult()
  }finally{run.disabled=false}
}

function workspacePanel(c,b){
  const local=localStudy(b)
  const choices=local?['Overview','Brief','Research','Context']:b?['Brief','Research','Context']:['Overview','Research','Context']
  if(b)choices.unshift('Assistant')
  if(b?.choice==='verilog'||b&&!b.bench&&!local&&b.group==='Digital')choices.unshift('Verilog')
  else choices.splice(1,0,...(state.plan?['Plan']:[]),'System','Verification')
  if(!choices.includes(tab))tab=choices[0]
  researchOnly=tab==='Research'
  $('compose').hidden=$('newRun').hidden=true
  $('crumb').textContent=b?titled(project)+' / '+say(b.group):'Private project'
  $('title').textContent=b?.name||titled(project)
  $('objective').textContent=b?.choice==='verilog'?'Digital circuit in Verilog':b?benchName(b.bench||local):tab==='Plan'?'From the request to blocks, a full test and what is still missing.':tab==='System'?'Choose versions, connect signals and save an assembly.':tab==='Verification'?'Check what was tested and what remains open.':'Designs and shared files on this computer'
  $('tabs').replaceChildren(...choices.map(k=>projectTab(k,k==='Context'?'Files':local&&k==='Overview'?'Experiment':k)))
  guideProject(b)
  standing()
  $('notice').textContent=''
  c.replaceChildren()
  if(tab==='Verilog')hdlPage(c,{project,block:b.id})
  else if(tab==='Plan')planPanel(c)
  else if(tab==='System'||tab==='Verification')systemPanel(c)
  else if(tab==='Assistant')assistantPanel(c,b)
  else if(tab==='Research')researchPanel(c)
  else if(tab==='Context')context(c)
  else if(tab==='Brief')briefView(c,b)
  else if(local)studyPanel(c,b,local)
  else projectHome(c)
}
