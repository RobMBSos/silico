// Plain-language help. Everything here is static text. Opening the guide never calls a model or a simulator.
const glossary=[
  ['ADP','Area–delay product. Cell area × clock period. A faster design can score better even if it uses more area. Check latency separately.'],
  ['Baseband','The slow signal left after the mixers, here the motion of the chest from 0.1 to 10 Hz. Its amplifiers and filters are the baseband.'],
  ['Baseline','The starting design, measured before any change. Every trial is compared with it.'],
  ['Cascode','Two transistors stacked, where the upper one shields the lower one. It gives more gain and keeps the output from disturbing the input.'],
  ['Checkpoint','The best design kept so far, tested again and saved. New trials, the layout and the export start from it, and only a better one replaces it.'],
  ['Corner','One combination of process speed, voltage and temperature. A design must work at every corner, not only the typical one.'],
  ['Corner frequency','Below it the slow 1/f noise of the transistors is larger than their constant noise. Lower is better for slow signals such as breathing.'],
  ['DRC','Design rule check. Confirms the drawn shapes obey the factory’s geometric rules, such as minimum width and spacing.'],
  ['Dual-slope converter','A converter that charges a capacitor from the input for a fixed time, then times how long a fixed reference takes to discharge it. The time is the answer, so no two parts have to match. It is slow and exact.'],
  ['Evaluator','The fixed simulation script that measures a design. Models cannot edit it, so every candidate gets the same test.'],
  ['Flicker noise','Noise that grows as the frequency falls, also called 1/f noise. It matters for slow signals.'],
  ['FOM','Figure of merit. One number that combines several measurements so designs can be ranked.'],
  ['GDS','GDSII, the file of layout polygons a factory uses to make masks. The physical output of the flow.'],
  ['I and Q mixers','Two mixers fed a quarter of a cycle apart. With both, the radar sees the motion wherever the person is. With one, it goes blind at some distances.'],
  ['Input and output match','How much of the signal bounces back at each port, in dB (S11 and S22). −10 dB means a tenth of the power returns. Lower is better.'],
  ['Insertion loss','Signal power lost passing through a component, in dB. Lower is better.'],
  ['Keep / discard','After each trial the harness keeps the change if it ranks better than the current best, and discards it otherwise.'],
  ['LC VCO','An oscillator whose frequency comes from a coil (L) and a capacitor (C), and that a voltage tunes. It makes the carrier of the radar.'],
  ['Limit','A pass or fail requirement on a measured number, such as gain ≥ 40 dB. Only limits are enforced. Notes are advice.'],
  ['LVS','Layout versus schematic. Confirms the drawn layout is electrically the same circuit as the netlist.'],
  ['Mismatch','Random differences between devices meant to be identical. Checked by repeating the simulation with varied devices.'],
  ['Netlist','A text list of components and how they connect. The usual source format for analog and RF circuits.'],
  ['Noise figure','How much noise an amplifier adds to the signal, in dB. Lower is better.'],
  ['Objective','The single number a run tries to improve once every limit passes, for example bandwidth per bias current.'],
  ['PAE','Power-added efficiency. The share of supply power a power amplifier turns into added signal power.'],
  ['Parasitic extraction','Estimating the unwanted resistance and capacitance of wires and devices from the layout, then simulating again.'],
  ['PDK','Process design kit. The factory’s device models, rules and cell libraries. SKY130 and IHP SG13G2 are open PDKs.'],
  ['Phase margin','How far a feedback amplifier is from oscillating, in degrees. 60° is a common target.'],
  ['Phase noise','How much the frequency of an oscillator trembles, in dBc/Hz: noise against the carrier at a stated distance from it. More negative is better.'],
  ['Place and route','Placing logic cells on the chip and wiring them together. Produces the routed layout.'],
  ['Provider','The AI account that proposes changes: Codex, Claude Code or Gemini, each through its own signed-in command-line tool.'],
  ['Recorded run','Measurements made earlier and bundled with Silicø, so a result can be read before anything is installed. Every other run is measured on your computer.'],
  ['RTL','Register-transfer level code, such as Verilog. The usual source format for digital circuits.'],
  ['S-parameters','How an RF circuit reflects and passes signals at each port over frequency. S21 is forward gain, S11 input match.'],
  ['Stability factor','Also μ or mu. At 1 or more the amplifier cannot oscillate with any passive load. A value just above 1 leaves no margin.'],
  ['Static timing (STA)','Checking every signal path meets the clock period without simulating inputs. Gives the minimum period.'],
  ['Synthesis','Turning RTL into a netlist of standard logic cells from the PDK.'],
  ['Testbench','The circuit and stimulus wrapped around a design to measure it.'],
  ['Trial','One tested change. Each trial edits the design, runs the evaluator and is kept or discarded.'],
  ['Unity-gain bandwidth','The frequency where an amplifier’s gain falls to 1. A common measure of speed.'],
  ['Useful bits','How many bits of a converter carry signal, and not noise or error. A 14-bit counter whose noise is as large as four of its steps gives 12 useful bits.']
]
// The words of a limit or a block that the glossary explains, by how their label begins.
const glossaryOf=[[/^(noise figure)/i,'Noise figure'],[/^phase noise/i,'Phase noise'],[/^(1\/f|corner|noise corner|flicker)/i,'Corner frequency'],[/^(input|output) match/i,'Input and output match'],[/^stability/i,'Stability factor'],
  [/^(forward )?gain/i,'S-parameters'],[/^(power[- ]added )?efficiency|^pae/i,'PAE'],[/^phase margin/i,'Phase margin'],[/insertion loss|^conversion loss/i,'Insertion loss'],[/^unity/i,'Unity-gain bandwidth'],
  [/^i and q/i,'I and Q mixers'],[/^baseband/i,'Baseband'],[/^useful bits/i,'Useful bits'],[/^converters$|^dual-slope/i,'Dual-slope converter'],[/oscillator|^lc vco/i,'LC VCO']]
// A label with a small question mark that opens its explanation below. A label without an entry stays plain.
function hinted(text,label=text){
  const node=el('span',text),term=glossaryOf.find(([words])=>words.test(label))?.[1],entry=glossary.find(([name])=>name===term)
  if(!entry)return node
  const host=el('span','','hinted'),more=el('span',entry[1],'hintText'),ask=button('?',event=>{
    event?.stopPropagation?.()
    const open=ask.getAttribute('aria-expanded')!=='true'
    ask.setAttribute('aria-expanded',String(open))
    open?host.append(more):more.remove()
  },'hint')
  ask.title=ask.ariaLabel='What is this?'
  ask.setAttribute('aria-expanded','false')
  host.append(node,ask)
  return host
}
const workflow=[
  ['Describe','Say what to build or change, in your own words. Studio matches the goal to a test it can actually run.','New project, or Overview on an example'],
  ['Set limits','Give the numbers a design must meet, such as gain, power or die size. Limits are enforced. Notes and prompts are advice.','Limits'],
  ['Test','Each trial changes one thing. The same fixed evaluator measures it in an offline container on this computer.','Guided trials · Check locally · Review & run'],
  ['Keep or discard','A passing design beats a failing one. Among passing designs the better objective wins. Rejected trials stay in the history.','Runs'],
  ['Build and export','Turn a passing checkpoint into layout, run the physical checks and download a verified ZIP.','Layout or RF results']
]
const tabHints={
  Overview:'Write what a model should try, or test without a model. Review the design files before sharing them.',
  Design:'The starting source that trials change. Create a private project to import your own.',
  Research:'Optional. Find papers or add your own documents as background.',
  Context:'Optional. Notes and excerpts a model reads. They guide it and enforce nothing.',
  Limits:'Numbers every candidate must meet. The evaluator enforces these.',
  Runs:'Each row is one tested change. Kept changes become the new best design.',
  Layout:'Turn a passing design into layout, check it and download a verified ZIP.',
  'RF results':'Recheck a passing design across frequency and corners, then export.',
  Simulation:'Follow light through the passing design. Uses local solvers and no model.',
  Circuit:'Inspect the schematic. Select a device to see its size and connections.',
  Fabrication:'Put the design in a whole die, export it for a shared shuttle or add guard rings.'
}
const statusWords={
  baseline:['Starting design','The design before any change'],
  keep:['Kept','Better than the previous best, so it became the new best design'],
  discard:['Discarded','Measured, but not better than the current best'],
  veto:['Not approved','The reviewing provider did not approve this change'],
  unreviewed:['Review incomplete','The change was set aside because its review did not finish.'],
  interrupted:['Interrupted','The trial ended early. Any calls already reserved still count.'],
  violation:['Rejected','The change touched files outside the design folder'],
  timeout:['Timed out','The proposal or its evaluation ran out of time'],
  noop:['No change','The provider returned the design unchanged'],
  unavailable:['Provider unavailable','The provider could not be reached. Check Model setup']
}
const statusWord=s=>statusWords[s]?.[0]||s
const statusHelp=s=>statusWords[s]?.[1]||''

function guideStart(){
  const leave=fn=>()=>{$('modal').close();fn()}
  const card=(title,text,action,cls='')=>{
    const b=button('',action,'guideCard '+cls)
    b.append(el('b',title),el('span',text))
    return b
  }
  const cards=group('guideCards',
    card('Run four trials here','No account needed. Four predefined multiplier designs are simulated on this computer.',()=>guide('mul16'),'first'),
    card('Read a recorded run','No account and nothing to install. The same four trials, measured earlier, with every number and decision.',showRecorded),
    card('Describe a circuit','Write a goal such as “10 GHz radar for heart and lungs”. Review everything before it is sent.',leave(()=>newProject())),
    card('Improve an included design','Pick the amplifier, multiplier, photonic or RF example. Set limits and let a model propose changes.',leave(()=>switchProject(''))),
    card('Read papers first','Search Crossref or add your own PDFs, then turn the study into a design request.',leave(()=>visit('Research'))),
    card('Connect an AI account','Use your own Codex, Claude Code or Gemini sign-in. Studio never asks for a password or key.',setup))
  return [el('p','Silicø tests chip design ideas against a fixed simulator and keeps only the changes that measure better. Pick where to begin.'),cards]
}
function guideSteps(){
  const list=el('ol','','guideSteps')
  for(const [title,text,where] of workflow){
    const item=el('li')
    item.append(el('b',title),el('span',text),el('small','Where · '+where))
    list.append(item)
  }
  return [el('p','Every design follows the same five steps, whether a model proposes the changes or you run the predefined trials.'),list,
    el('p','A circuit without a test here starts differently. Ask for ideas, or start from its parts: the parts with a test follow the five steps, and the rest stay as written ideas. The page of the whole circuit shows which of its numbers nobody has tested.'),
    el('p','Some examples go one step further. Their Fabrication tab puts the design in a whole die with pads, exports it for a shared shuttle or adds guard rings.'),
    el('p','These are block-level checks on open process kits. They do not replace foundry signoff for a chip you intend to manufacture.','guideNote')]
}
function guideWords(query=''){
  const search=el('input'),list=el('dl','','guideWords')
  search.type='search'
  search.value=query
  search.ariaLabel='Search glossary'
  const draw=()=>{
    const q=search.value.trim().toLowerCase()
    // In another language the search reads the words on the screen as well as the English ones.
    const shown=text=>typeof say==='function'?[text,say(text)]:[text]
    const hits=glossary.filter(entry=>!q||entry.flatMap(shown).some(text=>text.toLowerCase().includes(q)))
    list.replaceChildren(...hits.flatMap(([term,text])=>[el('dt',term),el('dd',text)]))
    if(!hits.length)list.append(el('dd','No match. Try a shorter word.'))
  }
  search.placeholder='Search '+glossary.length+' terms, e.g. LVS'
  search.oninput=draw
  draw()
  return [search,list]
}
function guidePrivacy(){
  const column=(title,cls,...lines)=>{
    const list=el('ul')
    for(const text of lines)list.append(el('li',text))
    return group('guideColumn '+cls,el('b',title),list)
  }
  return [group('guideSplit',
    column('Stays on this computer','local','Guided trials, Check locally and Manual simulation','Layout builds, physical checks and exports','Your projects, files, drafts and run history','Recorded provider charges'),
    column('Sent only after you approve a review','shared','The design source and the evaluator files','Your request and the files you checked','Measurements and log excerpts from earlier trials','With independent review, the candidate and its changes')),
    el('p','Simulations run without network access. Model setup and sign-in checks can contact providers. Paper searches send your query to Crossref. A model run uses your account. The optional spending cap is an estimate. Later rounds can send new requests without a separate review.','guideNote'),
    providerNotice()]
}
function openGuide(section='start',query=''){
  const views={start:['Start here',guideStart],steps:['The five steps',guideSteps],words:['Glossary',guideWords],privacy:['What is shared',guidePrivacy]}
  if(!views[section])section='start'
  const body=el('div','','guideBody')
  const tabs=group('guideTabs')
  tabs.setAttribute('role','tablist')
  tabs.setAttribute('aria-label','Guide')
  body.id='guidePanel'
  body.setAttribute('role','tabpanel')
  const show=key=>{
    for(const b of tabs.children){
      b.setAttribute('aria-selected',String(b.dataset.key===key))
      b.tabIndex=b.dataset.key===key?0:-1
    }
    body.setAttribute('aria-label',views[key][0])
    body.replaceChildren(...views[key][1](query))
    query=''
  }
  for(const [key,[title]] of Object.entries(views)){
    const b=button(title,()=>show(key))
    b.dataset.key=key
    b.setAttribute('role','tab')
    b.setAttribute('aria-controls','guidePanel')
    // Arrow keys move between tabs, as in any tab list. Tab goes on to the page below.
    b.onkeydown=event=>{
      const all=[...tabs.children],at=all.indexOf(b)
      const to={ArrowRight:at+1,ArrowLeft:at-1,Home:0,End:all.length-1}[event.key]
      if(to===undefined)return
      event.preventDefault()
      const next=all.at(to%all.length)
      next.onclick()
      next.focus()
    }
    tabs.append(b)
  }
  modal('How Silicø works',tabs,body)
  show(section)
}
const defineTerm=term=>openGuide('words',term)

// A numbered path for the example designs. Private projects keep their own guidance.
function taskSteps(visibleRun){
  const host=$('steps')
  const shown=$('workspaceMode').hidden&&!state.study&&!inLab()&&!atHome()&&!!state.tasks[task]&&!(tab==='Research'&&researchOnly)
  host.hidden=!shown
  if(!shown)return
  const last=isRF(task)?'RF results':'Layout'
  const path=[['Design','Source'],['Limits','Limits'],['Overview','Run'],['Runs','Results'],...(builtIn(task)?[[last,isRF(task)?'Export':'Layout']]:[]),...(state.tasks[task].fab?.length?[['Fabrication','Fabrication']]:[])]
  const current=tab==='Simulation'?last:tab
  const position=path.findIndex(([key])=>key===current)
  const list=el('ol')
  const items=path.map(([key,label],i)=>{
    const item=el('li'),go=button('',()=>visit(key))
    // Narrow screens show only the number on inactive steps.
    go.setAttribute('aria-label',label)
    go.title=label
    go.append(el('i',String(i+1)),el('span',label))
    if(i===position){item.className='current';go.setAttribute('aria-current','step')}
    item.append(go)
    list.append(item)
    return item
  })
  const next=path[position+1]
  const hint=group('stepHint',el('span',tabHints[tab]||''),...(!builtIn(task)&&['Overview','Runs'].includes(tab)?[el('span','There is no layout step for this circuit yet. It ends as a tested source you can download.')]:[]))
  const links=group('stepLinks')
  const onward=()=>links.prepend(button('Next · '+next[1]+' →',()=>{visit(next[0]);window.scrollTo(0,0)},'link'))
  // A die needs a layout that passed its checks.
  if(next?.[0]==='Fabrication'){
    const at=revision
    api('build-list',{task}).then(builds=>{if(at===revision&&builds.some(b=>b.passed))onward()}).catch(()=>{})
  }else if(next&&position>=0&&tab!=='Runs')onward()
  links.append(button('How it works',()=>openGuide('steps'),'link'))
  hint.append(links)
  host.replaceChildren(list,hint)
  const stamp=revision
  // The result picker can show a recording, an older job or a trial still running.
  // Never suggest building a different job just because it happened to pass.
  const jobsForSteps=tab==='Runs'?Promise.resolve({jobs:[visibleRun]}):api('runs',{task})
  jobsForSteps.then(({jobs})=>{
    if(stamp!==revision||!host.isConnected)return
    const job=jobs[0]
    if(!job||job.recorded)return
    const best=job.records.findLast(r=>['baseline','keep'].includes(r.status))
    items[2].classList.add('done')
    items[2].title='At least one run is saved'
    if(job.checkpoint==='Verified'&&best?.passed&&!job.running){
      items[3].classList.add('done')
      items[3].title='This run has a passing design'
      if(tab==='Runs'&&next&&!job.interrupted)onward()
    }
    if(items[4]&&builtIn(task))return api('build-list',{task}).then(builds=>{
      if(stamp!==revision||!host.isConnected||!builds.some(b=>b.passed&&(tab!=='Runs'||b.job===job.id)))return
      items[4].classList.add('done')
      items[4].title='A build passed its checks'
    })
  }).catch(()=>{})
}

// Where the open design stands, from what is saved: request, tested, meets the limits, layout, checked, die.
const stageNames={request:'Request',simulated:'Tested',limits:'Meets the limits',layout:'Layout',checked:'Layout checked',die:'Die'}
function standingText(stages,rf){
  const next=stages.find(s=>s.state==='next')
  const count=key=>stages.find(s=>s.key===key)?.count||0
  const limited=stages.find(s=>s.key==='limits')?.state!=='none'
  const items=stages.map(s=>({key:s.key,state:s.state,label:stageNames[s.key],
    detail:s.state==='none'?(s.key==='limits'?'this test has no limits':rf?'not available for RF designs yet':'not available for this design yet'):s.count?s.key==='simulated'||s.key==='limits'?s.count+(s.count===1?' test':' tests'):s.key==='request'?s.count+(s.count===1?' request':' requests'):String(s.count):'',
    // One search counts its own versions. This strip counts every test of the design, so the two can differ.
    hint:s.count&&s.key==='simulated'?'Every test of this design, over all its requests and runs. One search counts only its own versions.':s.count&&s.key==='request'?'Requests to the Assistant, studies and guided runs of this design.':''}))
  const unlike=stages.find(s=>s.key==='limits')?.unlike||[]
  const broke=stages.find(s=>s.key==='limits')?.broke
  const coils=stages.find(s=>s.key==='limits')?.coils,clock=stages.find(s=>s.key==='checked')?.clock
  const misses=coils&&!coils.passed&&count('limits')
  if(misses){
    // The limits were met with assumed coils only, so the step is not a plain tick.
    const item=items.find(i=>i.key==='limits')
    item.state='part'
    item.detail='with assumed coils only'
  }
  if(clock)Object.assign(items.find(i=>i.key==='checked'),{state:'part',detail:say('at')+' '+fmt(clock.built)+' ns'})
  const note=broke?'The last run does not meet the limits. An earlier version does, and it is kept in Results.'
    :unlike.length&&count('limits')?'This design meets its limits, but its test does not use the conditions you asked for. '+unlike.map(conditionNote).join('. ')+'.'
    :misses?say('This design meets its limits with assumed coils. With simulated coils it still misses')+': '+coils.missed.map(m=>say(metricName(m))).join(', ')+'.'
    :clock?say('The layout is clean at')+' '+fmt(clock.built)+' ns ('+fmt(Math.round(1e4/clock.built)/10)+' MHz). '+say('Your request asks for')+' '+fmt(clock.asked)+' ns ('+fmt(Math.round(1e4/clock.asked)/10)+' MHz), '+say('which is still open.')
    :!next?(rf?coils?(coils.saved?'This design meets its limits with simulated coils, and you saved its circuit and coils. The layout, its wires and the checks of the foundry are still open.':coils.tuned?'This design meets its limits with simulated coils, after tuning the sizes again. Save the circuit and the coils in RF results.':'This design meets its limits, also with simulated coils.'):'This design meets its limits. RF designs end here for now, as a checked netlist.':!limited?count('simulated')+(count('simulated')===1?' point was':' points were')+' tested. This test draws curves and has no limits, so you judge the result.':stages.some(s=>s.state==='none')?'This design meets its limits. There is no layout step for it yet.':'Every stage of this design is done.')
    :next.key==='request'?'Nothing has been asked or run for this design yet.'
    :next.key==='simulated'?'Requests were made, but no point has been tested yet.'
    :next.key==='limits'?count('simulated')+(count('simulated')===1?' point was tested and it does not meet':' points were tested and none meets')+' every limit.'
    :stages.some(s=>s.building)?'The layout is being built now.'
    :next.key==='layout'&&stages.some(s=>s.key==='layout'&&s.tried)?'A layout was started, but it did not finish. Its page says why.'
    :next.key==='layout'?'A tested point meets every limit. The layout has not been built.'
    :next.key==='checked'?'A layout was built, but none has passed its checks.'
    :'The layout is checked. The die has not been built.'
  const go={request:'Overview',simulated:'Runs',limits:'Runs',layout:'Layout',checked:'Layout',die:'Fabrication'}[next?.key]
  return {items,note,go}
}
function standing(){
  const host=$('standing')
  const b=typeof activeBlock==='function'?activeBlock():null
  // A design in a project is shown even before a test is attached: its requests are already saved.
  // The examples already carry the numbered step guide, so this strip is for designs in a project.
  // The Assistant opens on its own page of where the design stands, which says more than a strip can.
  const fits=()=>$('steps').hidden&&!state.study&&!inLab()&&!atHome()&&(b?true:!!state.tasks[task]&&(!project||legacy))&&!(tab==='Research'&&researchOnly)&&!(b&&tab==='Assistant')&&b?.choice!=='verilog'&&tab!=='Verilog'
  if(!fits()){
    host.hidden=true
    return
  }
  const stamp=revision,name=b?b.bench||b.suggested||'':task,where=project+'/'+blockId
  api('stages',b?{}:{task:name}).then(stages=>{
    // The answer can arrive after the person went to another page, which has no design to report on.
    if(stamp!==revision||where!==project+'/'+blockId||(!b&&name!==task)||!fits())return
    const {items,note,go}=standingText(stages,isRF(name))
    const list=el('ol')
    for(const item of items){
      const li=el('li','',item.state)
      li.append(el('i',item.state==='done'?'✓':item.state==='none'?'–':item.state==='part'?'!':''),el('span',item.label))
      if(item.detail)li.append(el('small',item.detail))
      if(item.state==='none')li.title=item.label+': '+item.detail
      else if(item.hint)li.title=item.hint
      list.append(li)
    }
    const line=group('standingNote',el('span',note))
    const open=k=>[...$('tabs').children].some(t=>t.dataset.view===k)
    // The Assistant is where a design in a project is asked for and searched, so it is the way on when the usual tab is missing.
    const target=b&&(go==='Overview'||!open(go)||!stages.find(s=>s.key==='request')?.count)&&go?'Assistant':go
    if(target&&target!==tab&&open(target))line.append(button('Go to '+(({Overview:'Run',Runs:'Results'})[target]||target)+' →',()=>visit(target),'link'))
    host.replaceChildren(list,line)
    host.hidden=false
  }).catch(()=>{host.hidden=true})
}
