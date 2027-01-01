// Display the immutable result selected by build id. Canvas coordinates are in µm.
let selectedBuild=''
// A short message over the page that leaves on its own.
function pageNote(text){
  document.querySelector('.savedNote')?.remove()
  const note=el('p',text,'savedNote')
  note.setAttribute('role','status')
  // A dialog covers the page, so the message goes inside the one that is open.
  ;(document.querySelector('dialog[open]')||document.body).append(note)
  setTimeout(()=>note.remove(),6000)
}
function saveFile(data,name,type){
  const link=el('a')
  link.href=URL.createObjectURL(new Blob([data],{type}))
  link.download=name
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),10000)
  // A browser can save without a sign, so the page says that it did and under which name.
  pageNote(say('Saved to your downloads')+': '+name)
}
// Keep the expected digest beside the download. The verifier only reads
// the ZIP, so this check works offline and never executes the saved recipe.
function exportCommand(name,digest){
  if(!/^[a-zA-Z0-9_$][a-zA-Z0-9_$.+-]*\.zip$/.test(name)||!/^[a-f0-9]{64}$/.test(digest))return ''
  return 'python3 -m harness verify-export "$HOME/Downloads"/\''+name+'\' --sha256 '+digest
}
async function offerExportCheck(host,name,bytes,digest){
  if(!digest&&globalThis.crypto?.subtle){
    try{
      const sum=await crypto.subtle.digest('SHA-256',bytes)
      digest=Array.from(new Uint8Array(sum),v=>v.toString(16).padStart(2,'0')).join('')
    }catch{ /* The download still works in a browser without SHA-256. */ }
  }
  const command=exportCommand(name,digest)
  if(!command)return
  const box=el('details','','exportCheck')
  box.open=true
  box.append(el('summary','Verify the downloaded layout offline'),
    el('p','Run this in your Silicø source folder. Adjust the path if you saved the ZIP elsewhere.'),
    el('pre',command),el('small','Keep the SHA-256 with your notes. This checks the saved files and measurements without running the design again.'))
  host.replaceChildren(box)
}
function detail(title,body){
  const node=el('details')
  node.append(el('summary',title),el('pre',typeof body==='string'?body:JSON.stringify(body,null,2)))
  return node
}
// A running build: its steps, time and log, read every second until it ends.
function buildWork(b,title,alive){
  const meter=workMeter(title),stop=button('Stop',async()=>{
    if(!confirm('Stop this build? Its progress is lost.'))return
    stop.disabled=true
    await api('build-stop',{task:b.task,id:b.id})
    if(alive())render()
  })
  async function follow(){
    let data
    try{data=await api('build-progress',{task:b.task,id:b.id})}
    catch(error){if(alive())meter.show({log:error.message});return}
    if(!alive())return
    if(data.state!=='Running')return render()
    const files=data.events.map(([time,name])=>time+'  '+name).join('\n')
    meter.show({seconds:data.seconds,typical:data.typical,stages:data.stages,log:[files,data.log].filter(Boolean).join('\n\n')})
    setTimeout(()=>{if(alive())follow()},1000)
  }
  follow()
  return group('workCard',meter,row(stop,el('small','You can leave this page. The build goes on.')))
}
// The digital circuits with a layout, and the name that the test of each gives to its clock period.
const isGates=name=>['mul16','crc32','popcount32'].includes(name)
const periodOf=name=>name==='mul16'?'tmin_ns':'delay_ns'
// What a failed check of a digital layout means and what to try, in words.
function layoutAdvice(failed,metrics={},clock=null){
  const missed=new Set((failed||[]).map(missedLimit).filter(Boolean).map(m=>m.metric)),lines=[]
  let next=null
  if(missed.has('setup_ns')){
    // The time that is missing at the slowest condition, and a fifth on top: with a longer clock the tools use smaller gates.
    const need=clock&&Number.isFinite(metrics.setup_ns)?Math.ceil((clock-metrics.setup_ns)*1.2*2)/2:null
    if(need>clock)next=need
    lines.push('Some signals arrive after the clock at the slowest conditions.'+(next?' A clock of '+fmt(next)+' ns should leave enough time.':' Use a longer clock period.'))
  }
  if(missed.has('slew_errors')||missed.has('cap_errors')||missed.has('fanout_errors'))lines.push('Some gates are too weak for the wires they drive. A longer clock does not cure this. Build another version of the circuit, or let a model change it.')
  if(missed.has('hold_ns'))lines.push('Some signals arrive too early. Another clock period does not cure this. Build another version of the circuit.')
  if(['drc_errors','klayout_errors','route_errors','antenna_errors'].some(k=>missed.has(k)))lines.push('The shapes break a rule of the factory. The wiring may be too dense for the area.')
  if(missed.has('lvs_errors'))lines.push('The layout is not the same circuit as the source. Do not use it.')
  return {lines,next}
}
function layoutHelp(b,setting){
  if(!isGates(b.task))return null
  const {lines,next}=layoutAdvice(b.failed,b.metrics||{},b.metrics?.clock_ns??null)
  if(!lines.length)return null
  const box=group('layoutHelp',el('b','What this means'),...lines.map(text=>el('p',text)))
  if(next)box.append(button('Use '+fmt(next)+' ns',()=>{setting.value=next;setting.focus()}))
  return box
}
// A layout or an export starts from a checkpoint: a version that Studio tested once more and keeps with its sources.
async function keepVersion(start){
  const data={...selection(),agents:'local-check',models:{},prompt:'',iters:0,research:{},files:[],start}
  const [,token]=await api('review',{data})
  return api('run',{data,token})
}
// Whether a checkpoint holds this version already: the same test gives the same numbers again.
const keptVersion=(job,version,told)=>{
  const best=job.records.findLast(r=>['baseline','keep'].includes(r.status)),same=told.best&&version.report===told.best.report&&JSON.stringify(version.values)===JSON.stringify(told.best.values)
  const numbers=same?told.best.readings:{[version.metric]:version.value}
  const pairs=Object.entries(numbers).filter(([k,v])=>typeof v==='number'&&typeof best?.metrics?.[k]==='number')
  return pairs.length>0&&pairs.every(([k,v])=>Math.abs(best.metrics[k]-v)<=1e-9*Math.max(1,Math.abs(v)))
}
let exportNext=''
function mismatchSettings(build,id){
  const saved=id&&build?.job===id?build:null
  const count=saved?.samples??saved?.metrics?.mismatch?.count
  return {count:Number.isInteger(count)?count:8,threshold:Number.isFinite(saved?.min_pass)?saved.min_pass:0}
}
// Keep an explicitly selected result through a reload or language change, without
// putting local run identifiers into a shared URL. Only use IDs in the current list.
function rememberLayout(id){
  try{
    const nav=window.history
    nav?.replaceState({...nav.state,silicoBuild:id||null},'')
  }catch{}
}
function restoredLayout(builds){
  const id=window.history?.state?.silicoBuild
  return id?builds.find(b=>b.id===id):null
}
async function layoutPanel(c){
  const stamp=revision, ota=task==='ota', pic=isPhotonic(task), rf=isRF(task), wdm=task==='wdm4'
  const simulation=tab==='Simulation'
  const [allBuilds,{jobs,busy},told]=await Promise.all([api('build-list',{task}),api('runs',{task}),blockId?api('story').catch(()=>null):null])
  if(stamp!==revision)return
  const builds=simulation?allBuilds.filter(b=>b.fields):allBuilds
  if(!selectedBuild&&!selectedJob){
    const prior=restoredLayout(builds)
    if(prior){selectedBuild=prior.id;selectedJob=prior.job}
  }
  const picker=el('select'), setting=el('input')
  picker.ariaLabel='Passing checkpoint'
  for(const job of jobs){
    const best=job.records.findLast(r=>['baseline','keep'].includes(r.status))
    if(job.checkpoint==='Verified'&&best?.passed)picker.add(new Option(reportDate(job.id)+' · '+fmt(best.score),job.id))
  }
  // Versions that passed in the Assistant and are no checkpoint yet. The best one comes first.
  const loose=(told?.passing||[]).filter(v=>v.value!=null&&!jobs.some(job=>job.checkpoint==='Verified'&&keptVersion(job,v,told)))
  if(loose.length){
    const ready=[...picker.options],shelf=el('optgroup'),kept=el('optgroup')
    shelf.label=say('Tested in the Assistant'); kept.label=say('Checkpoints')
    loose.forEach((v,i)=>shelf.append(new Option((v===told.passing[0]?say('Best version')+' · ':'')+say(metricName(v.metric))+' '+amount(v.metric,v.value),'version-'+i)))
    const now=picker.value
    if(ready.length){kept.append(...ready);picker.replaceChildren(shelf,kept)}
    else picker.replaceChildren(shelf)
    // The best version is offered first, until it is a checkpoint of its own.
    picker.value=ready.length&&loose[0]!==told.passing[0]?now:'version-0'
  }
  // A build that failed for the last version says more than an offer to test that version once more.
  if(!selectedJob&&told?.built?.same)selectedJob=told.built.job
  if([...picker.options].some(o=>o.value===selectedJob))picker.value=selectedJob
  const version=picker.value?.startsWith('version-')?loose[Number(picker.value.slice(8))]:null
  const saving=jobs.find(j=>j.running&&j.id===selectedJob)
  setting.type='number'
  setting.min=ota?2:1
  setting.max=ota?100:1000
  setting.step=ota?1:'any'
  const job=jobs.find(j=>j.id===picker.value)
  const b=builds.find(x=>x.id===selectedBuild)||builds.find(x=>x.job===picker.value)||(version?null:builds[0])
  const mismatch=mismatchSettings(b,picker.value)
  const savedClock=job?.selection.clock
  const threshold=el('input')
  threshold.type='number'
  threshold.ariaLabel='Minimum sample pass rate (%)'
  threshold.min=0
  threshold.max=100
  threshold.step='any'
  threshold.value=ota?mismatch.threshold:0
  threshold.required=true
  setting.value=ota?mismatch.count:Math.min(savedClock??1000,clock??savedClock??20)
  if(savedClock)setting.max=savedClock
  setting.required=true
  setting.ariaLabel=ota?'Simulated chips, 2 to 100':'Clock period (ns)'
  const start=starter(simulation?'Simulate light':rf?'Recheck & export':'Build & verify',async()=>{
    const wrong=pic||rf?null:[setting,threshold].find(f=>!f.checkValidity())
    refused.textContent=wrong?say(wrong.ariaLabel)+': '+say('use a number from')+' '+wrong.min+' '+say('to')+' '+wrong.max+'.':''
    if(wrong)return wrong.focus()
    const id=picker.value,label=start.textContent
    start.disabled=true
    start.textContent='Starting…'
    try{
      const build=await api('build-start',{task,id,limits,fields:simulation,...(pic||rf?{}:ota?{samples:setting.valueAsNumber,min_pass:threshold.valueAsNumber}:{clock:setting.valueAsNumber})})
      if(stamp!==revision)return
      selectedJob=id
      selectedBuild=build
      rememberLayout(build)
      render()
    }finally{
      start.disabled=false
      start.textContent=label
    }
  },'primary')
  const keep=starter(rf?'Check and export':'Test once more and keep',async()=>{
    keep.disabled=true
    try{
      const id=await keepVersion({report:version.report,values:version.values})
      if(stamp!==revision)return
      // The curves and the files of an RF design need nothing else, so they follow on their own.
      if(rf)exportNext=id
      selectedJob=id
      selectedBuild=''
      rememberLayout('')
      render()
    }finally{keep.disabled=false}
  },'primary')
  start.disabled=keep.disabled=busy||!picker.value
  if(exportNext&&!busy){
    const ready=exportNext===picker.value
    exportNext=''
    if(ready&&!builds.some(x=>x.job===picker.value))setTimeout(()=>{if(stamp===revision)start.click()})
  }
  if(rf&&!blockId)c.append(row(...rfNames().map(n=>button(rfTitle(n),()=>showRF(n),task===n?'primary':''))))
  const caption=simulation?'Four optical channels · SAX circuit model and Meep component fields · Runs locally without a provider':rf?'SG13G2 · ngspice · '+rfVolts(task)+' · 50 Ω · '+state.rf[task].band.join("–")+' GHz · Schematic simulation':wdm?'SiEPIC EBeam · Three interferometers, nine fiber couplers and two reference paths':pic?'SiEPIC EBeam · GDSFactory layout, SAX spectrum and a 2D Meep check of one Y splitter':ota?'Matched OTA · Magic, Netgen, extracted AC, mismatch and 3-bit flash sweep':'Places and wires the gates, then checks timing, shapes, connections and function. LibreLane, Magic, KLayout and Netgen run on this computer.'
  // A field that refuses a number says so beside it and not only in a bubble of the browser.
  const refused=el('p','','caution')
  const setup=simulation?el('details'):c
  if(simulation){
    setup.append(el('summary','New simulation · checkpoint and limits'))
    c.append(setup)
  }
  setup.append(el('p',caption),row(el('b','Checkpoint'),picker,...(pic||rf?[]:[el('small',setting.ariaLabel),setting]),...(ota?[el("small","Min pass (%)"),threshold]:[]),version?keep:start),refused)
  if(ota){
    const hint=el('small')
    hint.setAttribute('role','status')
    threshold.oninput=()=>{
      hint.textContent=threshold.value!==''&&Number(threshold.value)===0
        ?'At 0%, mismatch is advisory. Even zero passing samples can meet this minimum. Raise it to require passing samples.'
        :'The build must reach the chosen sample pass rate. This simulation does not measure manufacturing yield.'
    }
    threshold.oninput()
    setup.append(hint)
  }
  if(!picker.value)setup.append(el('p','Run a local check or a guided experiment to create a passing checkpoint.'))
  else if(version){
    picker.onchange=()=>{selectedJob=picker.value;selectedBuild='';rememberLayout('');render()}
    setup.append(el('p',rf?'This version passed in the Assistant. Studio tests it once more, keeps it as a checkpoint, draws its curves and writes its files. No model is asked.':'This version passed in the Assistant. Studio tests it once more and keeps it as a checkpoint. Then you can build its layout. No model is asked.'))
  }else{
    const note=el('p')
    function describe(){
      const rules=[...job.selection.limits,...limits].map(r=>storyLimit({metric:r.metric,[r.bound]:r.value}))
      const optical=job.selection.optical||opticalDefaults
      const channels=wdm?'Fixed 5 nm spacing · TE polarization. ':pic?'Pass '+optical.pass_nm+' nm · Stop '+optical.stop_nm+' nm · Path ±'+optical.tolerance_nm+' nm. ':''
      note.textContent=channels+(rules.length?say('Limits of the test, and also')+': '+[...new Set(rules)].join(' · '):'Uses the limits of the test. No others were set.')
    }
    describe()
    picker.onchange=()=>{selectedJob=picker.value;selectedBuild='';rememberLayout('');render()}
    setup.append(note)
    // The test and the layout measure the clock under different conditions, and the numbers look unrelated without this.
    const typical=!pic&&!rf&&!ota&&job.records.findLast(r=>['baseline','keep'].includes(r.status))?.metrics?.[periodOf(task)]
    if(typical)setup.append(el('p','The test measured '+fmt(typical)+' ns at 25 °C and 1.80 V, without wires. The layout is checked with its wires down to 1.60 V at 100 °C, where the same gates are much slower. Start with a long clock and shorten it after it passes.'))
    const asked=!pic&&!rf&&!ota&&job.selection.limits.filter(r=>r.metric===periodOf(task)&&r.bound==='max').map(r=>r.value)
    if(asked?.length)setup.append(el('p','Your request asks for a clock of '+fmt(Math.min(...asked))+' ns. A layout that passes with a longer clock does not meet it yet.'))
  }
  // The field shows the clock of the build on this page, so a reload does not put back the first suggestion.
  const builtAt=b?.clock??b?.metrics?.clock_ns
  if(b&&!ota&&!pic&&!rf&&builtAt&&b.job===picker.value)setting.value=builtAt
  if(simulation)setup.open=!b?.passed||b.job!==picker.value
  if(busy&&b?.state!=='Running'){
    c.append(el('p',saving?'Testing this version once more. This page goes on by itself.':'Another local job is active. Waiting for it to finish.'))
    setTimeout(()=>{if(stamp===revision)render()},saving?1500:4000)
  }
  if(!b){
    if(simulation)c.append(el('p','Choose a passing checkpoint and select Simulate light. The local solver will rebuild the mask, sweep 401 wavelengths and compute the component fields.'))
    return
  }
  const history=el('select')
  history.ariaLabel=simulation?'Optical simulation history':rf?'RF history':'Physical build history'
  builds.forEach(x=>history.add(new Option(x.id+' · '+x.state,x.id)))
  history.value=b.id
  history.onchange=()=>{selectedBuild=history.value;selectedJob=builds.find(x=>x.id===selectedBuild).job;rememberLayout(selectedBuild);render()}
  const head=row(el('h2',simulation?'Optical simulation':rf?'RF results':'Layout'),history,el('small','Source '+b.job+' · '+b.commit.slice(0,8)))
  c.append(head)
  if(b.state==='Running'){
    c.append(buildWork(b,simulation?'Simulating light':rf?'Simulating the design':builtAt?say('Building the layout')+' · '+say('clock')+' '+fmt(builtAt)+' ns':'Building the layout',()=>stamp===revision))
    return
  }
  if(b.job!==picker.value)c.append(el('p',say('These results belong to another checkpoint, not to the one chosen above.')+' '+(rf?say('Press Recheck & export to get results for that one.'):say('Build the chosen one to get its results.')),'caution'))
  if(b.passed&&b.archive){
    const receipt=group('')
    receipt.setAttribute('aria-live','polite')
    head.append(button('Download verified ZIP',async()=>{
      try{
        const raw=atob(await api('build-export',{task,id:b.id}))
        const bytes=Uint8Array.from(raw,c=>c.charCodeAt(0))
        const name=b.task+(isGates(b.task)&&b.clock?'-'+String(b.clock).replace('.','p')+'ns':'')+'-'+b.id+'.zip'
        saveFile(bytes,name,'application/zip')
        if(b.silico&&(isGates(b.task)||b.task==='ota'))await offerExportCheck(receipt,name,bytes,b.archive)
      }catch(error){receipt.replaceChildren(el('p',error.message,'caution'))}
    },'primary'))
    c.append(receipt)
  }
  const wish=isGates(b.task)&&b.passed&&b.clock?Math.min(...(b.limits||[]).filter(r=>r.metric===periodOf(b.task)&&r.bound==='max').map(r=>r.value)):Infinity
  if(b.clock>wish*1.0001)c.append(el('p',say('This layout is clean at')+' '+fmt(b.clock)+' ns. '+say('Your request asks for')+' '+fmt(wish)+' ns, '+say('which is still open.'),'caution'))
  if(b.passed&&!simulation)c.append(el('p',rf?'Open before a chip: the layout, its wires and the checks of the foundry.':pic?'Open before a chip: the design rule check of the foundry and an optical comparison of layout and circuit. Silicø knows no price or contact for this process. Ask the foundry or a multi-project wafer service.':'Open before a chip: pads, the die and the checks of the foundry. The price depends on the shuttle.','stillOpen'))
  // A digital design has services that take it as it is. The table says who, what comes back and the price.
  if(b.passed&&!simulation&&!rf&&!pic&&state.tasks[b.task]?.domain==='digital')c.append(fabRoutes(state.tasks[b.task].pdk))
  if(!(b.passed&&b.archive)){
    c.append(...missLines(b.failed).map(text=>el('p',text,'caution')))
    const help=layoutHelp(b,setting)
    if(help)c.append(help)
    if(b.passed===false)c.append(row(button('Download the files, not verified',async()=>{
      const raw=atob(await api('build-failed',{task,id:b.id}))
      saveFile(Uint8Array.from(raw,c=>c.charCodeAt(0)),b.task+'-'+b.id+'-not-verified.zip','application/zip')
    }),el('small','What this build left, with its log and the reasons above. Use it to find the problem, not to make a chip.')))
  }
  if(simulation){
    if(!b.passed||!b.archive)return
    const loading=el('p','Loading optical fields…')
    c.append(loading)
    const data=await api('build-fields',{task,id:b.id})
    if(stamp!==revision)return
    loading.remove()
    c.append(opticalSimulation(data,b.metrics))
    return
  }
  if(wdm&&b.passed)head.append(button(b.fields?'View simulation':'Simulation',()=>{selectedJob=b.job;selectedBuild=b.id;visit('Simulation')}))
  if(b.viewer_error)c.append(el('p','Preview unavailable · '+b.viewer_error,'caution'))
  const m=b.metrics||{}
  if(ota&&b.geometry&&b.passed)head.append(button('3D layout',()=>{selectedBuild=b.id;openStack=true;visit('Circuit')}))
  if(b.rf)rfPanel(c,b)
  if(m.width_mm){
    const measures=group('tradeoff')
    const results=[['Block (µm)',fmt(m.width_mm*1000)+' × '+fmt(m.height_mm*1000)],['Area (mm²)',fmt(m.footprint_mm2)],
      wdm?['Devices / connections',m.instances+' / '+m.connections]:pic?['Path difference',fmt(m.imbalance_um)+' µm']:['DRC / LVS errors',fmt(m.drc_errors+(m.klayout_errors||0))+' / '+fmt(m.lvs_errors)]]
    if(wdm)results.push(['Min isolation',fmt(m.isolation_db)+' dB'],['Max on-chip loss',fmt(m.insertion_loss_db)+' dB'],['Max fiber-to-fiber loss',fmt(m.fiber_loss_db)+' dB'])
    else if(pic)results.push(['Worst contrast',fmt(m.contrast_db)+' dB'],['Worst pass loss',fmt(m.insertion_loss_db)+' dB'],['Y split · upper / lower',fmt(m.splitter.upper_pct)+' / '+fmt(m.splitter.lower_pct)+' %'])
    else if(ota)results.push(['Bandwidth per bias current · before → after the layout',fmt(m.pre_layout.fom)+' → '+fmt(m.fom)+' MHz·pF/mA'],['Simulated chips that pass',m.mismatch.passed+' / '+m.mismatch.count],['Flash ADC','8 codes'])
    else results.push(['Worst setup / hold (ns)',fmt(m.setup_ns)+' / '+fmt(m.hold_ns)],['Gate tests',m.gate_pass?'Pass':'Fail'])
    for(const [k,v] of results)measures.append(group('',el('small',k),el('b',v)))
    c.append(measures)
    if(isGates(b.task)&&b.passed&&b.clock){
      const spare=m.setup_ns,next=Math.ceil((b.clock-spare)*10.5)/10
      if(spare>.1*b.clock)c.append(el('p','The slowest path has '+fmt(spare)+' ns to spare at '+fmt(b.clock)+' ns. A clock of about '+fmt(next)+' ns is worth a try.'))
      c.append(el('small','The block is larger than the area of its gates, because the wires need room between them.'))
    }
  }
  // The distance between the dips is what makes one wavelength pass and the next one stop.
  if(pic&&!wdm&&m.imbalance_um>0){
    const gap=1.55**2/(4.3*m.imbalance_um)*1000
    c.append(el('p','One arm is '+fmt(m.imbalance_um)+' µm longer than the other, so the response repeats every '+gap.toFixed(1)+' nm near 1550 nm. That is the wavelength squared, divided by the group index (4.3 in this model) and by the extra length. A dip sits half of that, '+(gap/2).toFixed(1)+' nm, away from a peak.'))
  }
  const viewer=group('')
  c.append(viewer)
  if(b.passed&&b.archive&&(ota||isGates(b.task))&&state.litho&&state.litho!=='none')c.append(chipPictures({ask:more=>api('build-litho',{task,id:b.id,...more}),name:kind=>b.task+'-'+b.id+'-'+kind},()=>stamp===revision))
  if(m.adc){
    if(b.min_pass===0)c.append(el('p','Mismatch was advisory. The required pass rate was 0%.','caution'))
    else if(Number.isFinite(b.min_pass))c.append(row(el('b','Minimum sample pass rate (%)'),el('span',fmt(b.min_pass)+'%')))
    const rate=m.mismatch.passed/m.mismatch.count
    const n=m.mismatch.count,z=1.96,scale=1+z*z/n
    const center=(rate+z*z/(2*n))/scale,margin=z*Math.sqrt(rate*(1-rate)/n+z*z/(4*n*n))/scale
    c.append(el('p','Observed pass rate '+(rate*100).toFixed(1)+'% · 95% Wilson interval '+(100*Math.max(0,center-margin)).toFixed(1)+'–'+(100*Math.min(1,center+margin)).toFixed(1)+'% for independent samples from this model.'))
    const graph=group('trace plot-chart',el('b','3-bit ADC · DC transfer'),trace(m.adc.codes.map((code,i)=>({metrics:{code},status:i?'keep':'baseline'})),'code',820),
      el('small','Transitions (mV) · '+m.adc.transitions_mv.join(' / ')))
    c.append(el('p','Extracted capacitance only. Mismatch at TT, 27 °C is a sample screen. The ADC uses ideal references and a static digital encoder.'),graph)
    const comparison=el('table')
    for(const values of [['Worst case','Schematic','Extracted'],...['gain_db','ugb_mhz','pm_deg','power_uw','fom'].map(k=>[k,fmt(m.pre_layout[k]),fmt(m[k])])]){
      const tr=el('tr')
      for(const value of values)tr.append(el(values[0]==='Worst case'?'th':'td',value))
      comparison.append(tr)
    }
    c.append(comparison)
  }
  if(wdm&&m.spectrum)c.append(spectralPlot(m),el('p','SAX compact models · 108 test points across nine path settings and three wavelengths per channel. The mask check verifies connectivity and loop counts. Foundry DRC and optical LVS are still required.'))
  else if(pic&&m.spectrum)c.append(spectralPlot(m),el('p','The Meep check compares relative output flux at '+m.pass_nm+' nm on the splitter alone. The 2D approximation cannot establish absolute loss, foundry DRC or tapeout readiness.'))
  if(!ota&&!pic&&!rf)c.append(el('p','Top-level routing and cell extents. Gate simulation uses zero delay. Static timing uses extracted interconnect.'))
  if(b.log_tail)c.append(detail('Evaluator log',b.log_tail))
  c.append(detail('Measurements, limits and file hashes',b.rf?{...b,rf:{mu_min_mhz:b.rf.mu_min_mhz}}:b))
  if(b.geometry){
    const data=await api('build-view',{task,id:b.id})
    if(stamp!==revision)return
    const others=builds.filter(x=>x.geometry&&x.id!==b.id)
    const scope={task,project,block:blockId}
    head.append(button('Design sheet',()=>DesignSheets.layout(scope,b,data,others)))
    drawLayout(viewer,data,others)
  }
}
// A die shot, a cut through the layers and a 3D page of a finished layout. LithoView draws them, on this computer.
// ask(request) brings one picture, name(kind) names its file, and map(), when there is one, draws where the parts sit.
function chipPictures({ask,name,map},alive){
  const stage=group('chipStage'),part=group('chipPictures',el('h3','Look at the chip'))
  const bytes=r=>Uint8Array.from(atob(r.data),c=>c.charCodeAt(0))
  let shown
  const picture=(r,alt)=>{
    const img=el('img')
    if(shown)URL.revokeObjectURL(shown)
    img.src=shown=URL.createObjectURL(new Blob([bytes(r)],{type:r.type}))
    img.alt=alt
    return img
  }
  // Every view and every move of the cut takes a new turn. Only the last turn may change the page.
  let turn=0,drawing=null
  const current=mine=>alive()&&mine===turn
  // One drawing at a time. What was replaced while it waited is never sent, and brings nothing.
  const request=async(wish,mine)=>{
    while(drawing)await drawing
    if(!current(mine))return
    const sent=(async()=>ask(wish))()
    const settle=()=>{drawing=null}
    drawing=sent.then(settle,settle)
    return sent
  }
  const fail=(error,mine)=>{if(current(mine))stage.replaceChildren(el('p',error.message,'caution'))}
  const wait=()=>{stage.replaceChildren(el('p','Drawing…'));return ++turn}
  async function places(){
    const mine=wait()
    try{
      const drawn=await map()
      if(current(mine))stage.replaceChildren(drawn)
    }catch(error){fail(error,mine)}
  }
  async function shot(){
    const mine=wait()
    try{
      const r=await request({kind:'shot'},mine)
      if(!r||!current(mine))return
      stage.replaceChildren(picture(r,'Rendering of the finished layout as a die'),
        row(button('Save picture',()=>saveFile(bytes(r),name('die-shot.png'),'image/png')),
          el('small','Colours as a real die shows them under a lamp. The layers on top are: '+r.layers.join(', ')+'.')))
    }catch(error){fail(error,mine)}
  }
  async function cut(){
    const axis=el('select'),at=el('input'),view=group('chipCut'),told=el('small')
    axis.ariaLabel='Direction of the cut'
    axis.add(new Option('Cut from left to right','x'))
    axis.add(new Option('Cut from bottom to top','y'))
    at.type='range'
    at.min=0
    at.max=100
    at.value=50
    at.ariaLabel='Where the cut crosses the layout'
    let last=0
    const draw=async()=>{
      // Another view took the place of this one.
      if(last&&last!==turn)return
      const mine=last=++turn
      try{
        const r=await request({kind:'cut',axis:axis.value,at:at.value/100},mine)
        if(!r||!current(mine))return
        view.replaceChildren(picture(r,'Cross section of the layout along the chosen line'))
        told.textContent='From ('+fmt(r.from_um[0])+', '+fmt(r.from_um[1])+') to ('+fmt(r.to_um[0])+', '+fmt(r.to_um[1])+') µm · heights drawn '+fmt(Math.round(r.vertical_exaggeration*10)/10)+' times taller than widths'
      }catch(error){
        if(!current(mine))return
        view.replaceChildren(el('p',error.message,'caution'))
        told.textContent=''
      }
    }
    axis.onchange=at.onchange=draw
    stage.replaceChildren(row(axis,at),view,told)
    view.append(el('p','Drawing…'))
    draw()
  }
  async function solid(){
    const mine=wait()
    try{
      const r=await request({kind:'page'},mine)
      if(!r||!current(mine))return
      // The person asked for this file, so changing the view does not drop it. A second click waits for the first.
      const save=button('Save the page',async()=>{
        save.disabled=true
        try{saveFile(bytes(await ask({kind:'page',save:true})),name('3d.html'),'text/html')}
        catch(error){$('notice').textContent=error.message}
        finally{save.disabled=false}
      })
      const f=el('iframe')
      f.src=state.viewer+r.page
      f.title='LithoView'
      stage.replaceChildren(f,row(anchor('Open in a new tab ↗',state.viewer+r.page),
        save,
        el('small','One file that works without Silicø or a network. It holds the real layout, so share it only if the design may be shared.')))
    }catch(error){fail(error,mine)}
  }
  const note=el('small','The die shot, the cut and the 3D page are drawn by LithoView from the finished layout. These are renderings, not photographs: walls are vertical and some depths are typical values. The checks decide, not the picture.')
  const ready=()=>part.replaceChildren(el('h3','Look at the chip'),row(...(map?[button('Where things are',places)]:[]),button('Die shot',shot),button('Cut through the layers',cut),button('3D, layer by layer',solid)),stage,note)
  if(map){part.append(stage);places()}
  if(state.litho==='ready'){ready();return part}
  if(!state.litho||state.litho==='none')return part
  // The viewers package of an older install has no LithoView yet. Installing again adds it and keeps the rest.
  const told=group('')
  let timer
  const watch=async()=>{
    clearTimeout(timer)
    if(!alive())return
    let found
    try{found=await api('packages')}catch(error){timer=setTimeout(watch,3000);return}
    if(!alive())return
    const p=found.packages.find(p=>p.key==='viewers')
    if(p?.installed){state.litho='ready';return ready()}
    if(p?.job?.state==='running'){
      install.disabled=true
      told.replaceChildren(el('p','Installing…'))
      timer=setTimeout(watch,1500)
    }else{
      install.disabled=false
      told.replaceChildren(...(p?.job&&['failed','interrupted'].includes(p.job.state)?[el('p','The installation did not finish. Its messages are in Tools, under Packages.','caution')]:[]))
    }
  }
  const install=button('Install it now',async()=>{
    install.disabled=true
    try{await api('package-install',{name:'viewers'});watch()}
    catch(error){install.disabled=false;told.replaceChildren(el('p',error.message,'caution'))}
  },'primary')
  part.append(el('p','A die shot, a cut through the layers and a 3D page of this layout need LithoView. It comes with the package Drawing and 3D viewers, a download of about 20 MB.'),
    row(install,button('Open Tools',()=>visit('Tools'))),told)
  watch()
  return part
}
// Layers that older builds saved by number.
const LAYER_NAMES={'235/4':'Boundary','69/16':'M2 pins','70/16':'M3 pins','71/16':'M4 pins','72/16':'M5 pins','68/16':'M1 pins','67/16':'LI pins'}
const namedLayers=data=>({...data,layers:Object.fromEntries(Object.entries(data.layers).map(([k,v])=>[LAYER_NAMES[k]||k,v]))})
function drawLayout(host,data,others){
  data=namedLayers(data)
  const canvas=el('canvas'), readout=el('output','Click a device to inspect it. Drag to pan.'), layers=group('layers')
  canvas.ariaLabel='GDS layout in micrometres'
  const ctx=canvas.getContext('2d')
  const colors=['#68ece0','#ffaf68','#9791ff','#5aa9fa','#eb7fbb','#cee46a','#84cee8','#dba0ff']
  const visible=new Set(Object.keys(data.layers))
  for(const name of ['DevRec','Boundary'])visible.delete(name) // They cover everything under them.
  const [x0,y0,x1,y1]=data.bounds
  let cx=(x0+x1)/2,cy=(y0+y1)/2,zoom=1,scale,overlay,drag,selected,points=[],measureMode=false
  const compare=el('select')
  compare.ariaLabel='Overlay another layout'
  compare.add(new Option('No overlay',''))
  for(const other of others)compare.add(new Option('Compare '+other.id,other.id))
  compare.disabled=!others.length
  compare.onchange=async()=>{
    const id=compare.value
    const next=id?namedLayers(await api('build-view',{task,id})):null
    if(id===compare.value){overlay=next;draw()}
  }
  function draw(){
    const w=canvas.width,h=canvas.height
    ctx.resetTransform()
    ctx.clearRect(0,0,w,h)
    scale=.91*Math.min(w/(x1-x0),h/(y1-y0))*zoom
    ctx.setTransform(scale,0,0,-scale,w/2-cx*scale,h/2+cy*scale)
    function box([,a,b,c,d],color,width){
      ctx.strokeStyle=color
      ctx.lineWidth=width/scale
      ctx.strokeRect(a,b,c-a,d-b)
    }
    if(!data.ports||zoom>2)for(const part of data.components)box(part,'#a5aed666',1)
    for(const source of [data,overlay]){
      if(!source)continue
      Object.entries(source.layers).forEach(([name,polys],i)=>{
        if(!visible.has(name))return
        ctx.fillStyle=source===data?colors[i%colors.length]+'99':'#ff437a88'
        ctx.beginPath()
        for(const p of polys){
          ctx.moveTo(p[0],p[1])
          for(let j=2;j<p.length;j+=2)ctx.lineTo(p[j],p[j+1])
          ctx.closePath()
        }
        ctx.fill()
        // At fit scale a 500 nm guide can be a fraction of a pixel.
        if(data.ports&&name==='Waveguide'&&scale<4){
          ctx.lineWidth=1.6/scale
          ctx.strokeStyle=ctx.fillStyle
          ctx.stroke()
        }
      })
    }
    for(const mark of data.markers)box(mark,'#ff3159',5)
    if(selected)box(selected,'white',4)
    if(points.length){
      ctx.lineWidth=3/scale
      ctx.strokeStyle='#fff'
      ctx.beginPath()
      for(const [x,y] of points){
        ctx.lineTo(x,y)
        ctx.fillStyle='white'
        ctx.fillRect(x-4/scale,y-4/scale,8/scale,8/scale)
      }
      ctx.stroke()
    }
    ctx.resetTransform()
    if(data.ports&&zoom<=2&&visible.has('Waveguide')){
      ctx.font='bold 22px ui-monospace,monospace'
      for(const [name,p] of Object.entries(data.ports)){
        const right=p.rotation===180
        ctx.textAlign=right?'right':'left'
        ctx.fillStyle=channelColors[Number(name.at(-1))-1]||'#e3eaff'
        ctx.fillText(name.toUpperCase(),w/2+(p.x-cx)*scale+(right?4:-4),h/2-(p.y-cy)*scale-13)
      }
      ctx.textAlign='left'
    }
    const length=10**Math.floor(Math.log10(w/5/scale))
    ctx.fillStyle='#fff'
    ctx.font='23px ui-monospace,monospace'
    ctx.fillText(fmt(length)+' µm',24,h-31)
    ctx.fillRect(24,h-21,length*scale,3)
  }
  Object.keys(data.layers).forEach((name,i)=>{
    const label=el('label'),check=el('input')
    check.type='checkbox'
    check.checked=visible.has(name)
    check.style.accentColor=colors[i%colors.length]
    check.onchange=()=>{if(check.checked)visible.add(name);else visible.delete(name);draw()}
    label.append(check,name)
    layers.append(label)
  })
  function locate(event){
    const r=canvas.getBoundingClientRect()
    return [cx+((event.clientX-r.left)/r.width-.5)*canvas.width/scale,cy-((event.clientY-r.top)/r.height-.5)*canvas.height/scale]
  }
  canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag={at:locate(e),pos:[e.clientX,e.clientY]}}
  canvas.onpointermove=e=>{
    if(!drag)return
    const [x,y]=locate(e)
    cx+=drag.at[0]-x
    cy+=drag.at[1]-y
    draw()
  }
  canvas.onpointercancel=()=>{drag=null}
  canvas.onpointerup=e=>{
    if(!drag)return
    const moved=Math.hypot(e.clientX-drag.pos[0],e.clientY-drag.pos[1])>4
    drag=null
    if(moved)return
    const [x,y]=locate(e)
    if(measureMode){
      points=points.length===1?[points[0],[x,y]]:[[x,y]]
      readout.textContent=points.length===1?'Choose the second point':Math.hypot(points[0][0]-x,points[0][1]-y).toFixed(3)+' µm'
    }else{
      selected=[...data.markers,...data.components].find(([,a,b,c,d])=>a<=x&&x<=c&&b<=y&&y<=d)
      readout.textContent=(selected?.[0]||'Position')+' · '+x.toFixed(2)+', '+y.toFixed(2)+' µm'
    }
    draw()
  }
  const ruler=button('Measure',()=>{
    measureMode=!measureMode
    ruler.setAttribute('aria-pressed',String(measureMode))
    points=[]
    selected=null
    readout.textContent=measureMode?'Choose two points':'Click a device to inspect it'
    draw()
  })
  const toolbar=row(button('−',()=>{zoom=Math.max(.5,zoom/1.5);draw()}),button('+',()=>{zoom=Math.min(128,zoom*1.5);draw()}),
    button('Fit',()=>{cx=(x0+x1)/2;cy=(y0+y1)/2;zoom=1;draw()}),ruler,compare)
  toolbar.children[0].ariaLabel='Zoom out'
  toolbar.children[1].ariaLabel='Zoom in'
  for(const m of data.markers.slice(0,50))layers.append(button(m[0],()=>{
    selected=m;cx=(m[1]+m[3])/2;cy=(m[2]+m[4])/2;zoom=6;readout.textContent=m[0];draw()
  }))
  host.append(group('mask',group('viewport',toolbar,canvas,readout),group('layerbar',el('b','Layers'),layers,el('small',data.layers.Waveguide?'Recognition layers are guides only.':data.markers.length+' DRC markers · overlay in pink'))))
  const resize=new ResizeObserver(()=>{
    if(!canvas.isConnected){resize.disconnect();return}
    canvas.width=canvas.clientWidth*2
    canvas.height=canvas.clientHeight*2
    draw()
  })
  resize.observe(canvas)
}

// The curve is nominal. Pass/fail uses the worst sampled path offset.
function spectralPlot(m){
  if(m.channels)return channelPlot(m)
  const {nm,db}=m.spectrum
  const tag=(type,attrs,label='')=>{
    const node=document.createElementNS('http://www.w3.org/2000/svg',type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    node.textContent=label
    return node
  }
  const svg=tag('svg',{viewBox:'0 0 760 206',role:'img','aria-label':'Nominal optical transmission from 1500 to 1600 nm, clipped at −40 dB'})
  const x=n=>54+(n-1500)*6.7, y=d=>13-4*Math.max(-40,d)
  for(const d of [0,-10,-20,-30,-40]){
    svg.append(tag('line',{x1:54,x2:724,y1:y(d),y2:y(d),stroke:'#465379'}),
      tag('text',{x:45,y:y(d)+5,fill:'#c1d0ed','text-anchor':'end'},d))
  }
  for(const n of [1500,1525,1550,1575,1600]){
    svg.append(tag('text',{x:x(n),y:197,fill:'#c1d0ed','text-anchor':'middle'},n))
  }
  svg.append(tag('polyline',{points:nm.map((n,i)=>x(n)+','+y(db[i])).join(' '),fill:'none',stroke:'#76f4df','stroke-width':2.5}))
  for(const [n,color] of [[m.pass_nm,'#76f4df'],[m.stop_nm,'#ffb968']]){
    svg.append(tag('line',{x1:x(n),x2:x(n),y1:13,y2:173,stroke:color,'stroke-dasharray':'4 5'}),
      tag('circle',{cx:x(n),cy:y(db[nm.indexOf(n)]),r:5,fill:color}))
  }
  const marker=tag('circle',{r:5,fill:'#10183b',stroke:'white','stroke-width':2})
  svg.append(marker)
  const cursor=el('input'),read=el('output')
  cursor.type='range'
  cursor.ariaLabel='Inspect nominal wavelength'
  cursor.max=nm.length-1
  cursor.value=nm.indexOf(m.pass_nm)
  cursor.oninput=()=>{
    const i=cursor.valueAsNumber
    marker.setAttribute('cx',x(nm[i]))
    marker.setAttribute('cy',y(db[i]))
    read.textContent=fmt(nm[i])+' nm · '+fmt(db[i])+' dB'
  }
  cursor.oninput()
  return group('trace plot-chart spectrum',row(el('b','Nominal transmission · dB'),el('span','Pass '+m.pass_nm+' nm','mint'),el('span','Stop '+m.stop_nm+' nm','amber')),svg,
    row(cursor,read),el('p','Path tolerance ±'+m.tolerance_nm+' nm · Worst contrast '+fmt(m.contrast_db)+' dB · Worst loss '+fmt(m.insertion_loss_db)+' dB'))
}

const channelColors=['#65f0df','#ffb76a','#b5a1ff','#fc89c2']
function channelPlot(m){
  const {nm,outputs_db,fiber_db}=m.spectrum
  const tag=(type,attrs,label='')=>{
    const node=document.createElementNS('http://www.w3.org/2000/svg',type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    node.textContent=label
    return node
  }
  const svg=tag('svg',{viewBox:'0 0 760 228',role:'img','aria-label':'Nominal transmission in dB from 1540 to 1560 nm. Values below −50 dB are clipped.'})
  const mode=el('select'), cursor=el('input'), read=el('output')
  mode.ariaLabel='Transmission reference'
  mode.add(new Option('On chip','chip'))
  mode.add(new Option('Fiber to fiber','fiber'))
  cursor.type='range'
  cursor.ariaLabel='Inspect WDM wavelength'
  cursor.min=0
  cursor.max=nm.length-1
  cursor.value=nm.indexOf(m.channels[0].nm)
  const controls=row(),levels=group('tradeoff'),paths=tag('g',{}),marker=tag('g',{})
  const x=n=>50+33.5*(n-1540),y=d=>14-3.6*Math.max(d,-50)
  for(let d=0;d>=-50;d-=10){
    svg.append(tag('line',{x1:50,x2:720,y1:y(d),y2:y(d),stroke:'#39466c'}),
      tag('text',{x:40,y:y(d)+5,fill:'#c1d0ed','text-anchor':'end'},d))
  }
  for(const n of [1540,1545,1550,1555,1560]){
    svg.append(tag('text',{x:x(n),y:218,fill:'#c1d0ed','text-anchor':'middle'},n))
  }
  for(const [i,ch] of m.channels.entries()){
    const choose=button(ch.port.toUpperCase()+' · '+ch.nm+' nm',()=>{
      cursor.value=nm.indexOf(ch.nm)
      inspect()
    })
    choose.style.color=channelColors[i]
    controls.append(choose)
  }
  svg.append(paths,marker)
  function curves(){return mode.value==='fiber'?fiber_db:outputs_db}
  function inspect(){
    const j=Number(cursor.value),pos=x(nm[j])
    read.textContent=nm[j].toFixed(2)+' nm'
    marker.replaceChildren(tag('line',{x1:pos,x2:pos,y1:8,y2:194,stroke:'#fff','stroke-dasharray':'4 4'}))
    levels.replaceChildren()
    curves().forEach((curve,i)=>{
      marker.append(tag('circle',{cx:pos,cy:y(curve[j]),r:5,fill:channelColors[i],stroke:'#10183b'}))
      const label=el('b',curve[j].toFixed(2)+' dB')
      label.style.color=channelColors[i]
      levels.append(group('',el('small',m.channels[i].port.toUpperCase()),label))
      controls.children[i].setAttribute('aria-pressed',String(nm[j]===m.channels[i].nm))
    })
  }
  function draw(){
    paths.replaceChildren(...curves().map((curve,i)=>tag('polyline',{points:curve.map((d,j)=>x(nm[j])+','+y(d)).join(' '),fill:'none',stroke:channelColors[i],'stroke-width':2.5})))
    inspect()
  }
  cursor.oninput=inspect
  mode.onchange=draw
  draw()
  return group('trace plot-chart spectrum wdm',row(el('b','Nominal transmission · dB'),mode),controls,svg,row(cursor,read),levels)
}

// Power measurements use the transient bench. Only small-signal data and noise vary with frequency.
function rfPanel(c,b){
  const m=b.metrics,{curves,mhz,mu_min_mhz}=b.rf
  const names={nf_db:'NF (dB)',settle_pct:'Supply power drift (%)',pdc_mw:'DC (mW)',pout_dbm:'Output (dBm)',pae_pct:'PAE (%)',mu:'Min μ',h2_dbc:'H2 (dBc)',il_db:'Loss (dB)',iso_db:'Isolation (dB)',rl_db:'Return loss (dB)'}
  const label=k=>names[k]||k.slice(0,3).toUpperCase()+' (dB)'
  const fields={
    lna:['nf_db','s21_db','s11_db','s22_db','pdc_mw','mu'],
    pa:['pae_pct','pout_dbm','pdc_mw','h2_dbc','s11_db','mu'],
    spdt:['il_db','iso_db','rl_db']
  }[rfFamily(b.task)]
  if(m.settle_pct!=null&&b.task!=='pa')fields.push('settle_pct')
  const format=(values,k)=>values[k].toFixed(k==='mu'?8:k==='pdc_mw'?4:3)
  const cases=Object.keys(curves)
  const title=k=>rfFacts(b.task).bipolar?cornerName(k).replace(/^./,c=>c.toUpperCase()):k.slice(4).toUpperCase().replace(/_(-?\d+)/,' · $1 °C').replace('_',' · ')
  c.append(group('tradeoff',...fields.map(k=>group('',el('small',k==='mu'?label(k):'Worst '+label(k)),el('b',format(m,k))))))
  if(b.task!=='spdt')c.append(el('small','These are the numbers of the fixed test, with assumed coils. The ones with simulated coils are further down, in Coils on the chip.'))
  // The wide sweep first: it is the picture a paper would show. Then the scored band, corner by corner.
  const wide=group('rfWide',el('p','Sweeping '+rfFacts(b.task).sweep.join(' to ')+' GHz…','callout'))
  c.append(el('h3','Frequency response'),wide)
  const stamp=revision
  api('build-response',{task:b.task,id:b.id}).then(data=>{if(stamp===revision)wide.replaceChildren(rfResponse(b.task,data))})
    .catch(error=>{if(stamp===revision)wide.replaceChildren(el('p',error.message,'caution'))})
  c.append(el('h3','Chip to chip'),chipPanel(b.task,peek=>api('build-chips',{task:b.task,id:b.id,peek})))
  if(b.task!=='spdt')c.append(el('h3','Coils on the chip'),coilPanel(b.task,(wish='read')=>api('build-coils',{task:b.task,id:b.id,do:wish})))
  const corner=el('select'),bandPlot=group('')
  corner.ariaLabel='Process, temperature and switch state'
  for(const key of cases)corner.add(new Option(title(key),key))
  corner.value=cases[0]
  const shown=(b.task==='spdt'?['il_db','iso_db','rl_db']:['s21_db','s11_db','s22_db','s12_db','nf_db']).filter(k=>curves[cases[0]][k])
  const rules=Object.values(tightest(state.tasks?.[b.task]?.constraints||[]))
  const limits=rules.filter(r=>shown.includes(r.metric)).flatMap(r=>[...(r.min!=null?[{key:r.metric,min:r.min}]:[]),...(r.max!=null?[{key:r.metric,max:r.max}]:[])])
  function drawBand(){
    const first=cases.find(k=>k.endsWith(corner.value.match(/_(tx|rx)$/)?.[0]||''))||cases[0]
    bandPlot.replaceChildren(rfPlot({ghz:mhz.map(f=>f/1000),series:shown.map(k=>({key:k,label:names[k]?.replace(' (dB)',''),values:curves[corner.value][k]})),limits,
      other:corner.value===first?null:{name:title(first),curves:curves[first]},caption:'ngspice · '+title(corner.value)}))
  }
  corner.onchange=drawBand
  drawBand()
  c.append(el('h3','Inside the band, by corner'),row(corner,el('small','The scored test: '+mhz.length+' points from '+mhz[0]/1000+' to '+mhz.at(-1)/1000+' GHz at each corner.')),bandPlot)
  if(rfFamily(b.task)==='pa')c.append(el('p','Power, efficiency and harmonics at '+rfGHzOf(b.task)+' GHz with −10 dBm drive. The frequency sweep shows small-signal S-parameters.'))
  if(b.task==='spdt')c.append(el('p','Port 1 · TX, port 2 · antenna, port 3 · RX. Return loss covers the active port pair.'))
  if(b.task==='lna'&&m.nf_db>2)c.append(el('p','Noise exceeds the 2 dB design goal. The configured checks allow this result.','caution'))
  if(m.mu!==undefined)c.append(el('p','Minimum μ across '+grouped(rfFacts(b.task).stability[0])+' samples from '+rfFacts(b.task).stability[1]+' to '+rfFacts(b.task).stability[2]+' GHz. Values close to 1 leave little stability margin.'))
  const table=el('table'),header=el('tr')
  header.append(...['Corner',...fields.map(label),...(mu_min_mhz?['μ at MHz']:[])].map(s=>el('th',s)))
  table.append(header)
  for(const key of cases){
    const tr=el('tr')
    tr.append(...[title(key),...fields.map(k=>format(m.corners[key],k)),...(mu_min_mhz?[mu_min_mhz[key]]:[])].map(v=>el('td',v)))
    table.append(tr)
  }
  c.append(group('rfscroll',table))
  if(m.reference_spiral){
    const {model,worst}=m.reference_spiral
    c.append(el('h3','Reference load sensitivity'),el('p','Substituting the openEMS reference spiral ('+model.L_nH.toFixed(3)+' nH, '+model.R_ohm.toFixed(2)+' Ω) gives a minimum S21 of '+worst.s21_db.toFixed(2)+' dB and worst S22 of '+worst.s22_db.toFixed(2)+' dB. This separate geometry tests detuning. The circuit still needs its own layout and extraction.','caution'))
  }
  if(b.frontend){
    const {rx,tx}=b.frontend
    c.append(el('h3','Connected front end · exploratory'),el('p','Antenna → switch → LNA · '+rx.s21_db.toFixed(2)+' dB minimum gain · '+rx.nf_db.toFixed(2)+' dB worst NF'),
      el('p','PA → switch → antenna · '+tx.pout_dbm.toFixed(2)+' dBm minimum output · '+tx.pae_pct.toFixed(2)+'% minimum PAE'),
      el('small','Five corners · inactive amplifier supply grounded · 50 Ω termination · separate from block checks.'))
  }
  c.append(el('p','ZIP includes CSV sweeps and '+(b.task==='spdt'?'three-port':'two-port')+' Touchstone files. Layout, parasitics and foundry checks remain open.'))
}
