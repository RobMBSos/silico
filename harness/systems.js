// A draft belongs to its destination project. Only saved versions can run.
const assemblies=new Map(), reportViews=new Map()
// An assembly is shared across the blocks of one project.
const assemblyKey=()=>JSON.stringify(draftScope(project))
const systemRef=b=>({project:b.project,uid:b.uid})
const systemKind=b=>({brief:'Brief',study:'Manual test',build:'Verified build',A:'Option A',B:'Option B'})[b.kind]
const versionText=b=>systemKind(b)+(b.id?' · '+reportDate(b.id):'')+(['A','B'].includes(b.kind)?' · '+b.status:'')
const systemLabel=b=>b.name+(b.project===project?'':' ('+(titled(b.project)||'Examples')+')')
const systemNames={clock:'PLL → VCO tuning range',rf:'PA → switch → LNA · TX and RX'}
function setAssembly(version){
  const plan=version?.plan
  const draft={version,goal:plan?.goal||'',blocks:[...(plan?.blocks||[])],links:[...(plan?.links||[])],dirty:!version}
  assemblies.set(assemblyKey(),draft)
  return draft
}
async function assembly(){
  const stamp=revision,key=assemblyKey()
  if(assemblies.has(key))return assemblies.get(key)
  const ids=await api('system-list')
  if(stamp!==revision||key!==assemblyKey())return
  const version=ids.length?await api('system-read',{id:ids[0].id}):null
  if(stamp===revision&&key===assemblyKey())return assemblies.get(key)||setAssembly(version)
}
function includeVersion(draft,entry){
  const old=draft.blocks.findIndex(b=>b.project===entry.project&&(b.block?b.block===entry.block:b.bench===entry.bench))
  if(old>=0){
    if(draft.blocks[old].uid===entry.uid)return
    if(!confirm('Replace the current version of '+entry.name+' in this draft? Saved versions stay unchanged.'))return
    draft.blocks[old]=entry
  }else draft.blocks.push(entry)
  draft.dirty=true
}
async function useInSystem(id,kind){
  const stamp=revision
  const [library,draft]=await Promise.all([api('system-library'),assembly()])
  if(stamp!==revision)return
  const entry=library.find(b=>b.block===blockId&&b.id===id&&b.kind===kind)
  if(!entry)throw Error('Finish this design or choose a saved result first.')
  includeVersion(draft,entry)
  if(draft.blocks.includes(entry)||draft.blocks.some(b=>b.uid===entry.uid))await openBlock('','System')
}
function suggestedLinks(blocks){
  const links=[]
  for(const [a,b,signal] of [['pa','spdt','TX'],['spdt','lna','RX'],['pll','vco','Tune']]){
    const slot=k=>blocks.filter(x=>x.bench===k).length===1?blocks.findIndex(x=>x.bench===k):-1
    const from=slot(a),to=slot(b)
    if(from>=0&&to>=0)links.push({from,to,signal})
  }
  return links
}

function wiring(plan,inspect,remove){
  const board=group('wiring')
  if(!plan.links.length){
    board.append(el('span',!remove?'No links saved. Edit the system to connect blocks.':!plan.blocks.length?'Add a design from this project, another project or Examples.':plan.blocks.length<2?'Add another block to connect a signal.':'Choose a source, destination and signal below.'))
    return board
  }
  for(const edge of plan.links){
    const node=i=>{
      const b=plan.blocks[i],n=button('',()=>inspect(i),'wireNode')
      n.append(el('strong',systemLabel(b)),el('small',systemKind(b)))
      return n
    }
    const route=group('wireRoute',node(edge.from),el('span',edge.signal+(edge.widths?' · '+edge.widths.join(' → ')+' bits':''),'wireSignal'),node(edge.to))
    if(remove){
      const cut=button('×',()=>remove(edge),'wireCut')
      cut.ariaLabel='Remove connection '+edge.signal
      route.append(cut)
    }
    board.append(route)
  }
  return board
}
function inspectVersion(b,plan){
  const controls=row()
  if(b.block)controls.append(button('Open design',()=>{
    $('modal').close()
    if(['A','B'].includes(b.kind)){
      reportViews.set(JSON.stringify([b.project,b.block]),{id:b.id,index:'AB'.indexOf(b.kind),section:'Circuit'})
    }
    switchProject(b.project,b.block,b.kind==='brief'?'Brief':'Assistant')
  }))
  const values=group('versionReadings')
  for(const [k,v] of Object.entries(b.readings||{}))values.append(line(k,Number(v.toPrecision(6))))
  const links=(plan?.links||[]).filter(e=>plan.blocks[e.from]===b||plan.blocks[e.to]===b).map(e=>({
    from:plan.blocks[e.from].name,to:plan.blocks[e.to].name,signal:e.signal,widths:e.widths
  }))
  const role=b.rationale||b.description||benchDesc(b.bench)||pathRole(b.name)
  const facts={part:b.name,design:systemKind(b)+' · '+benchName(b.bench),status:b.status,role,connections:links,values:b.values,measurements:b.readings}
  controls.append(partQuestion(facts,'How should I verify the interfaces of this block?', [b.uid,links]))
  modal(systemLabel(b),el('p',versionText(b)),el('p',b.description||benchName(b.bench)),...(b.values?[detail('Inputs',b.values)]:[]),...(links.length?[detail('Connected signals',links)]:[]),values,controls)
}
async function chooseVersion(d,refresh){
  const source=el('select'),list=group('versionLibrary')
  source.ariaLabel='Source project'
  for(const name of [project,...state.projects.filter(n=>n!==project),...(rfNames().length?['']:[])])source.add(new Option(titled(name)||'Examples · RF builds',name))
  async function load(){
    const scope=source.value
    list.replaceChildren(el('p','Finding saved versions…'))
    const library=await api('system-library',{source:scope})
    if(source.value!==scope||!list.isConnected)return
    list.replaceChildren()
    const byBlock=new Map()
    for(const b of library){
      const key=b.block||b.bench
      if(!byBlock.has(key))byBlock.set(key,[])
      byBlock.get(key).push(b)
    }
    for(const versions of byBlock.values()){
      const pick=el('select')
      pick.ariaLabel=versions[0].name+' version'
      for(const b of versions)pick.add(new Option(versionText(b),b.uid))
      const existing=d.blocks.find(x=>versions.some(v=>v.uid===x.uid))
      pick.value=existing?.uid||(versions.find(b=>b.kind!=='brief')||versions[0]).uid
      const add=button(existing?'Use version':'Add',()=>{
        includeVersion(d,versions.find(b=>b.uid===pick.value))
        $('modal').close()
        refresh()
      })
      list.append(group('versionRow',el('b',versions[0].name),pick,add))
    }
    if(!library.length)list.append(el('p',scope?'Create a design in this project or choose another source.':'In Examples, recheck and export a passing RF design first.'))
  }
  source.onchange=load
  modal('Add a block',el('p','Choose a version to use in this draft. Adding a block from another project includes its summary when you save.'),source,list)
  await load()
}
function systemAssistant(version,apply){
  const provider=el('select')
  for(const name of ['codex','claude','antigravity'])provider.add(new Option(names[name],name))
  const key=draftKey(project,'provider','',false)
  provider.value=designProvider(project,'')
  provider.onchange=()=>designProviders.set(key,provider.value)
  const prepare=button('Review system request',async()=>{
    const stamp=revision
    const args={id:version.id,name:provider.value,config:configFor(provider.value),timeout:preferences.timeout}
    const prepared=await reviewAccounts({agents:args.name},()=>api('system-review',args))
    if(!prepared||stamp!==revision)return
    const {entries,review}=prepared
    const work=activityBox()
    work.update('Waiting for your approval','One model call. No tests will start.',false)
    const send=button('Ask for a plan',async()=>{
      send.disabled=true
      work.update('Reviewing interfaces…','Checking the selected blocks against your goal.')
      try{
        const reply=await api('system-advise',{...args,token:review.token,accounts:accountMap(entries)})
        if(!send.isConnected||!$('modal').open||stamp!==revision)return
        const plan={blocks:version.plan.blocks,links:reply.links}
        modal('Suggested integration plan',el('p',reply.assessment),...reply.gaps.map(gap=>el('p',gap,'caution')),
          el('h3','Next step'),el('p',reply.next),...(reply.links.length?[wiring(plan,i=>inspectVersion(plan.blocks[i],plan)),
          button('Add suggested links to draft',()=>{$('modal').close();apply(reply.links)},'primary')]:[]))
      }catch(err){
        if(send.isConnected){work.update('Plan unavailable',err.message,false);send.disabled=false}
      }
    },'primary')
    modal('Review system request',el('p',accountText(entries[0],args.config)+' · '+timeoutNames[args.timeout]),el('p','The provider receives the goal, selected block summaries, connections and available test summaries shown below. This uses your account quota.'),
      detail('Full request',review.prompt),group('approvalBar',work,send))
  },'primary')
  modal('Review the architecture',el('p','Ask about missing blocks, interface compatibility and what to test next. You will review the exact request before sending.'),provider,prepare)
}
function testScope(plan){
  const box=group('testScope')
  const widths=plan.width_checks||[]
  box.append(el('b',plan.checks.length?'Available local checks':widths.length?'Declared interface checks':'Planning only'))
  for(const entry of widths){
    box.append(el('p',entry.signal+' · '+entry.widths.join(' → ')+' bits · '+(entry.match?'Widths match':'Width mismatch. Change a port or add an adapter.'),entry.match?'ok':'caution'))
  }
  if(widths.length)box.append(el('p','Based on the widths you entered. RTL, timing and protocol behavior remain untested.'))
  for(const test of plan.checks)box.append(el('p',systemNames[test.kind]+(test.kind==='rf'?' · Fixed 5.8 GHz ngspice circuit, separate switch states.':' · Compares the sampled locked-loop step against the VCO sweep.')))
  if(plan.unverified.length)box.append(el('p',plan.unverified.map(e=>e.signal).join(', ')+' · Logical connections only. No simulator is configured for these links.'))
  if(plan.isolated.length)box.append(el('p','Unconnected blocks · '+plan.isolated.map(i=>plan.blocks[i].name).join(', ')))
  if(!plan.checks.length){
    const roles=plan.blocks.map(b=>b.bench)
    if(roles.some(isRF)){
      const available=['pa','spdt','lna'].every(isRF)
      const supported=roles.filter(isRF).every(k=>['pa','spdt','lna'].includes(k))
      box.append(el('p',available&&supported
        ?'The connected switch test needs a 5.8 GHz PA, SPDT and LNA linked by TX and RX. Use verified builds or passing template options.'
        :'These RF blocks can be checked separately. No connected RF simulation is available for this combination.'))
    }
    if(roles.some(k=>k==='pll'||k==='vco'))box.append(el('p','Connect a simulated PLL to a simulated VCO with a Tune link to check frequency coverage.'))
    if(!roles.some(isRF)&&!roles.some(k=>k==='pll'||k==='vco'))box.append(el('p','Ask the assistant to review the interfaces or add a block to fill a gap.'))
  }
  return box
}
async function systemPanel(c){
  const stamp=revision
  let d=await assembly()
  if(stamp!==revision)return
  const ids=await api('system-list')
  if(stamp!==revision)return
  const refresh=()=>{if(stamp===revision)return systemPanel(c)}
  const header=el('header'),history=el('select')
  history.ariaLabel='Saved system versions'
  history.add(new Option('Choose a saved version…',''))
  for(const {id,goal} of ids)history.add(new Option(goal+' · '+reportDate(id),id))
  history.hidden=!ids.length
  history.value=d.version?.id||''
  const discard=()=>!d.dirty||(!d.blocks.length&&!d.goal)||confirm('Discard this unsaved draft?')
  history.onchange=async()=>{
    if(!history.value||!discard()){history.value=d.version?.id||'';return}
    const version=await api('system-read',{id:history.value})
    if(stamp!==revision||history.value!==version.id)return
    setAssembly(version)
    refresh()
  }
  header.append(el('h2',tab==='System'?'Connect your blocks':'System verification'),row(history,button('New system',()=>{
    if(!discard())return
    setAssembly(null)
    visit('System')
  })))
  c.replaceChildren(header)
  const version=d.version
  const addLinks=links=>{
    for(const e of links)if(!d.links.some(l=>l.from===e.from&&l.to===e.to&&l.signal===e.signal&&JSON.stringify(l.widths)===JSON.stringify(e.widths)))d.links.push(e)
    d.dirty=true
    visit('System')
  }
  // A radar plan has a test of its own, over every block. It is the first thing to read here.
  if(state.plan){
    const view=await api('plan-read').catch(()=>null)
    if(stamp!==revision)return
    if(view){
      const open=button(view.test?'Open the plan':'Open the plan and run it',()=>visit('Plan'))
      c.append(group('panel planSummary',el('h3','The whole radar'),...(view.test?[planTest(view)]:[el('p','The full test with simulated people has not run yet.')]),row(open)),
        el('h3','Blocks connected by hand'))
    }
  }
  if(tab==='Verification'){
    if(d.dirty||!version){
      c.append(el('p','Verification tests blocks that work together. First connect two or more designs under System and save it. Then this page lists what can be tested on this computer.'),button('Open system',()=>visit('System'),'primary'))
      return
    }
    const check=async()=>{
      const v=await api('system-read',{id:version.id})
      if(stamp!==revision||assemblies.get(assemblyKey())!==d||!header.isConnected)return
      d.version=v
      const plan=v.plan
      const actions=row(button('Edit system',()=>visit('System')),button('Ask assistant',()=>systemAssistant(v,addLinks)),button('Download report',()=>saveFile(JSON.stringify(v,null,2),v.id+'.json','application/json'),'link'))
      c.replaceChildren(header,el('p',plan.goal),actions)
      if(v.stage==='Running'){
        const busy=activityBox()
        busy.update('Running local checks…','You can leave this page and return.')
        c.append(busy)
        setTimeout(check,1800)
      }else if(v.stage==='Saved'&&plan.checks.length){
        const run=button('Run local checks',async()=>{
          run.disabled=true
          try{await api('system-run',{id:v.id});await check()}finally{run.disabled=false}
        },'primary')
        actions.prepend(run)
      }else if(v.stage==='Incomplete'||v.stage==='Interrupted')c.append(el('p',v.error||'Interrupted. Save a new version to repeat the checks.','caution'))
      else if(v.stage==='Finished')c.append(el('h3','Local checks finished'))
      if(v.clock){
        const x=v.clock
        c.append(el('h3',x.covered?'PLL step fits the VCO sweep':'PLL step exceeds the VCO sweep'),
          line('PLL trajectory',x.requested_min_ghz.toFixed(5)+'–'+x.requested_max_ghz.toFixed(5)+' GHz'),
          line('VCO sweep',x.min_ghz.toFixed(5)+'–'+x.max_ghz.toFixed(5)+' GHz'),
          el('p',x.covered?'Estimated control moves from '+x.start_v.toFixed(4)+' V to '+x.end_v.toFixed(4)+' V. Interpolation only. Lock acquisition and noise remain untested.':'Check the reference and divider or retune the VCO. No extrapolation was used.'))
      }
      if(v.rf){
        const {rx,tx}=v.rf
        c.append(el('h3','Connected RF simulation'),line('RX minimum gain',rx.s21_db.toFixed(2)+' dB'),line('Worst noise figure',rx.nf_db.toFixed(2)+' dB'),
          line('TX minimum output',tx.pout_dbm.toFixed(2)+' dBm'),line('Minimum efficiency',tx.pae_pct.toFixed(2)+'%'),
          el('p','Five corners, 50 Ω terminations and ideal control. No package or switching transients. Exploratory results with no system pass criteria.'))
      }
      c.append(testScope(plan),wiring(plan,i=>inspectVersion(plan.blocks[i],plan)))
    }
    await check()
    return
  }
  const goal=el('textarea')
  goal.rows=2
  goal.maxLength=2000
  goal.placeholder='Describe the system goal and what you want to check.'
  goal.required=true
  goal.ariaLabel='System goal'
  goal.value=d.goal
  const save=button('Save version & check',async()=>{
    if(!goal.value.trim()){goal.focus();goal.reportValidity();return}
    save.disabled=true
    try{
      const payload={goal:d.goal,blocks:d.blocks.map(systemRef),links:d.links}
      goal.disabled=true
      const saved=await api('system-save',payload)
      if(stamp!==revision||!save.isConnected)return
      setAssembly(saved)
      visit('Verification')
    }finally{goal.disabled=save.disabled=false}
  },'primary')
  save.disabled=!d.blocks.length
  const advice=button('Ask assistant',()=>systemAssistant(version,addLinks))
  advice.disabled=d.dirty||!version
  const note=el('small',d.dirty?'Save to review connections and enable the assistant.':'Saved · Changes create a new version.')
  goal.oninput=()=>{d.goal=goal.value;d.dirty=advice.disabled=true;note.textContent='Unsaved changes'}
  const all=button('Add project designs',async()=>{
    const source=await api('system-library')
    if(stamp!==revision||!all.isConnected)return
    for(const block of state.blocks){
      if(d.blocks.some(b=>b.project===project&&b.block===block.id))continue
      const versions=source.filter(b=>b.block===block.id)
      const entry=versions.find(b=>b.status==='Verified build')||versions.find(b=>b.status==='Simulated'||b.status==='Passed')||versions.find(b=>b.status==='Concept')||versions[0]
      if(entry)includeVersion(d,entry)
    }
    refresh()
  })
  all.hidden=state.blocks.length<2||state.blocks.every(block=>d.blocks.some(b=>b.project===project&&b.block===block.id))
  c.append(goal,row(button('Add block',()=>chooseVersion(d,refresh)),all,button('Create design',()=>blockDialog(),'link')))
  if(!d.blocks.length)c.append(group('systemHint',el('b','A system connects designs that were tested on their own'),
    el('p',state.blocks.length<2?'This project has one design, so there is nothing to connect yet. Add the other blocks as designs, test each one and come back.':'Add the designs of this project, then say which output goes to which input. Test each design first, so that the system starts from measured versions.')))
  const list=group('systemList')
  for(const [i,b] of d.blocks.entries()){
    const pick=button(systemLabel(b),()=>inspectVersion(b,d),'link')
    list.append(group('versionRow',pick,el('small',versionText(b)),button('Remove',()=>{
      d.blocks.splice(i,1)
      d.links=d.links.filter(e=>e.from!==i&&e.to!==i).map(e=>({...e,from:e.from-(e.from>i),to:e.to-(e.to>i)}))
      d.dirty=true
      refresh()
    },'link')))
  }
  if(d.blocks.length)c.append(el('small','Check each version below. Use Add block to replace a selection.'))
  c.append(list,wiring(d,i=>inspectVersion(d.blocks[i],d),edge=>{
    d.links=d.links.filter(e=>e!==edge);d.dirty=true;refresh()
  }))
  if(d.blocks.length>1){
    const from=el('select'),to=el('select'),signal=inputFor('Signal or interface')
    from.ariaLabel='From block'
    to.ariaLabel='To block'
    d.blocks.forEach((b,i)=>{for(const menu of [from,to])menu.add(new Option(systemLabel(b),i))})
    to.selectedIndex=1
    const digital=el('details'),widths=['Output width (bits)','Input width (bits)'].map(title=>{
      const input=inputFor(title)
      input.type='number'
      input.min=1
      input.max=1048576
      return input
    })
    digital.append(el('summary','Compare digital bus widths'),row(...widths))
    const connect=button('Connect',()=>{
      if(from.value===to.value)throw Error('Choose a different destination.')
      if(!signal.value.trim())return signal.focus()
      const edge={from:Number(from.value),to:Number(to.value),signal:signal.value.trim()}
      if(widths.some(e=>e.value)){
        digital.open=true
        for(const field of widths){field.required=true;if(!field.reportValidity())return}
        edge.widths=widths.map(e=>e.valueAsNumber)
      }
      addLinks([edge])
    })
    const suggested=suggestedLinks(d.blocks).filter(e=>!d.links.some(l=>l.from===e.from&&l.to===e.to&&!l.widths&&l.signal.toLowerCase()===e.signal.toLowerCase()))
    c.append(group('routingInputs',from,el('span','→'),to,signal,connect),digital)
    if(suggested.length)c.append(button('Connect suggested signals · '+suggested.map(e=>e.signal).join(', '),()=>addLinks(suggested),'link'))
  }
  c.append(group('systemActions',save,advice,note))
  if(version&&!d.dirty)c.append(testScope(version.plan))
}
