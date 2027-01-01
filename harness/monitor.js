// The run journal is authoritative. Never infer acceptance from the score alone.
let selectedJob=''
const fmt=n=>Number.isFinite(n)?Number(n.toPrecision(5)).toString():'—'
const money=n=>Number.isFinite(n)?'$'+n.toFixed(6).replace(/(\.\d\d\d*?)0+$/,'$1'):'Unknown'

// A guided run measured earlier and bundled with Silicø. Shown on request when this computer cannot measure yet.
let recorded=null
async function showRecorded(){
  if(!await leaveProject())return
  recorded=await api('sample')
  openTrials('mul16',recorded.id)
}
// The guided trials belong to the examples. A project keeps its own draft and is left first.
async function leaveProject(){
  if(project)await switchProject('')
  return !project
}
// Show one run of an example with nothing left over from the circuit that was open before.
function openTrials(example,id){
  selectedJob=id
  $('modal').close()
  configurations.set(draftKey(project,task),selection())
  task=example
  $('prompt').value=configurations.get(draftKey(project,task))?.prompt||''
  $('prompt').placeholder='Example · '+hintFor(task)
  optical={...opticalDefaults}
  temperatures=[]
  em=false
  supply=clock=null
  priority=''
  startFrom=null
  selectedBuild=''
  $('target').value=''
  files=[]
  limits=[]
  profile=''
  tab='Runs'
  render()
}
async function guide(example='mul16'){
  const ota=example==='ota', pic=example==='mzi', wdm=example==='wdm4'
  const physical=el('input')
  physical.type='checkbox'
  physical.checked=ota
  const label=el('label')
  if(example==='lna')label.append(physical,' Compare the openEMS reference spiral · requires a converged mesh study')
  if(ota)label.append(physical,' Score extracted layouts · ≤ 60 µW · ≥ 12 MHz')
  const health=el('div','','panel'),verdict=el('p','','setupVerdict')
  verdict.setAttribute('role','status')
  const launch=starter('Run four trials',async()=>{
    launch.disabled=true
    try{
      if(!await leaveProject())return
      openTrials(example,await api('demo',{task:example,physical:ota&&physical.checked,em:example==='lna'&&physical.checked}))
    }finally{launch.disabled=false}
  },'primary')
  launch.disabled=true
  const examples=[['mul16','Multiplier'],['ota','Analog OTA'],['mzi','Photonics MZI'],['wdm4','WDM4 chip'],...rfNames().map(n=>[n,'RF · '+rfTitle(n)])]
  const choices=examples.filter(([n])=>state.tasks[n]).map(([n,title])=>{
    const choice=button(title,()=>guide(n),example===n?'primary':'')
    choice.setAttribute('aria-pressed',String(example===n))
    return choice
  })
  const live=group('trialSource',el('h3','Measure it on this computer'),label,verdict,health,
    el('p','The guided example uses predefined changes and local measurements. No provider account, uploaded files or provider charges.'),row(launch,button('Check again',check)))
  // Reading a saved result needs nothing installed, so it is offered from the start and not only after a failed check.
  const saved=state.tasks.mul16?group('trialSource',el('h3','Or read a recorded run'),
    el('p','Four multiplier trials measured earlier and bundled with Silicø. Nothing runs on this computer, and the page says that it is a recording.'),row(button('See a recorded run',showRecorded))):null
  modal('Guided trials',row(...choices),el('p',isRF(example)?'Compare four variants against the original. Sweep '+rfFacts(example).points+' frequencies across five process and temperature corners'+(example==='spdt'?' in both switch states.':'.'):
    wdm?'Tune three interferometers to direct four wavelengths to separate fibers. Check both reference paths and inspect the complete die.':pic?'Change the length of one arm to pass 1550 nm and suppress 1560 nm. Compare four layouts with SAX and inspect the waveguides.':ota?'Size the differential pair and current mirror. Check each option across seven process and temperature points.':'Can a second pipeline stage beat the original design? Test four ways to split a 16-bit multiplication on SKY130. Each candidate must pass the same testbench and latency limit.'),
    live,...(saved?[saved]:[]))
  let checkId=0
  async function check(){
    const id=++checkId
    launch.disabled=true
    health.hidden=true
    verdict.className='setupVerdict'
    verdict.textContent='Checking your setup…'
    let status
    try{status=await api('doctor',{task:example,physical:ota&&physical.checked})}
    catch(error){
      if(id!==checkId)return
      verdict.className='setupVerdict caution'
      verdict.textContent='The setup check did not finish. Choose Check again.'
      throw error
    }
    if(id!==checkId)return
    health.hidden=false
    health.replaceChildren(...status.map(([name,ok,hint])=>{
      // The unpacked sources have no installed chip command.
      const fix=!ok&&hint.startsWith('chip packages ')?el('code',hint.replace(/^chip /,'python3 -m harness ')):
        el('span',ok?'Ready':hint,ok?'ok':'caution')
      return group('item',el('b',name),fix)
    }))
    const missing=status.filter(([,ok])=>!ok).length
    launch.disabled=missing>0
    verdict.className='setupVerdict '+(missing?'caution':'ok')
    verdict.textContent=missing?'Not ready to measure yet. Fix what is marked below, then choose Check again.':'Ready to measure on this computer.'
  }
  physical.onchange=check
  await check()
}

function trace(records,metric,offset=null,live=true){
  const values=records.map(r=>metric==='score'?r.score:r.metrics?.[metric])
  const nums=values.filter(Number.isFinite)
  if(!nums.length)return el('p',live?'Waiting for measurements…':'This run gave no measurements.')
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg')
  svg.setAttribute('viewBox','0 0 720 194')
  svg.setAttribute('role','img')
  svg.setAttribute('aria-label',offset===null?(metric==='score'?'Score':metricLabel(metric)?metricName(metric):metric)+' by trial, with the trials that were not kept':'ADC output code by input voltage in mV')
  function draw(tag,attrs,t=''){
    const a=document.createElementNS(ns,tag)
    for(const [k,v] of Object.entries(attrs))a.setAttribute(k,v)
    a.textContent=t
    svg.append(a)
    return a
  }
  const max=Math.max(...nums),min=Math.min(...nums),range=max-min||Math.abs(max)*.1||1
  const x=i=>84+590*i/Math.max(1,records.length-1)
  const y=v=>max===min?85:150-(v-min)/range*130
  for(const v of new Set([max,(max+min)/2,min])){
    draw('line',{x1:80,x2:701,y1:y(v),y2:y(v),stroke:'#36426b'})
    draw('text',{x:0,y:y(v)+5,fill:'#c6ceec'},fmt(v))
  }
  // Where the starting design stands, across the whole chart: every trial is read against it.
  if(offset===null&&records.length>1&&records[0].status==='baseline'&&Number.isFinite(values[0]))
    draw('line',{x1:80,x2:701,y1:y(values[0]),y2:y(values[0]),stroke:'#a9b6e6','stroke-width':1.5,'stroke-dasharray':'3 5'})
  let best=null
  records.forEach((r,i)=>{
    const v=values[i],keep=['baseline','keep'].includes(r.status)
    if(i===0||i===records.length-1||i%Math.ceil((records.length-1)/(offset===null?10:5))===0)
      draw('text',{x:x(i),y:184,fill:'#c6ceec','text-anchor':'middle'},offset!==null?(offset+i)+' mV':i?'#'+i:'Start')
    if(i&&Number.isFinite(best))draw('line',{x1:x(i-1),y1:y(best),x2:x(i),y2:y(best),stroke:'#6bf5e2','stroke-width':3})
    if(keep){
      if(Number.isFinite(best)&&Number.isFinite(v))
        draw('line',{x1:x(i),y1:y(best),x2:x(i),y2:y(v),stroke:'#6bf5e2','stroke-width':3})
      best=v
    }
    if(!Number.isFinite(v))return
    if(offset!==null)return
    // The shape tells kept from not kept without the color.
    const at=[x(i),y(v)],mark={stroke:'#10183b','stroke-width':1.5}
    const dot=keep?draw('circle',{cx:at[0],cy:at[1],r:5.5,fill:'#6bf5e2',...mark}):draw('path',{d:`M${at[0]} ${at[1]-7.5}l7.5 7.5l-7.5 7.5l-7.5 -7.5z`,fill:'#ffb968',...mark})
    const t=document.createElementNS(ns,'title')
    t.textContent='#'+i+' · '+statusWord(r.status)+' · '+v
    dot.append(t)
  })
  return svg
}
async function downloadBest(id){
  const raw=atob(await api('best',{id}))
  const url=URL.createObjectURL(new Blob([Uint8Array.from(raw,c=>c.charCodeAt(0))],{type:'application/zip'}))
  const link=el('a')
  link.href=url
  link.download=task+'-'+id+'.zip'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(url),10000)
}

function runProgress(job){
  if(job.selection.agents.startsWith('local-'))return null
  const rows=job.records.slice(job.records.findLastIndex(r=>r.status==='baseline')+1)
  const last=rows.at(-1), done=rows.filter(r=>['keep','discard','veto','noop'].includes(r.status)).length
  const pause=job.running?'':last?.pause||(last?.status==='unavailable'?'Provider unavailable. Check Model setup.':'')
  const label=job.running?'AI running':job.interrupted||job.stopped?'AI stopped':pause?'AI paused':done?'AI results':'No completed AI proposals'
  return {label,done,pause,kept:rows.filter(r=>r.status==='keep').length,attempts:rows.length}
}
function outcome(job){
  const progress=runProgress(job)
  if(!progress)return el('div')
  const {label,done,pause,kept,attempts}=progress
  const completed=done===1?'1 proposal completed':done+' proposals completed'
  const msg=label+' · '+completed+' · '+kept+' kept'
  const box=group('runOutcome'+(pause||job.interrupted||(!done&&!job.running)?' issue':''),el('b',msg))
  if(pause)box.append(el('p',pause+(job.checkpoint==='Verified'?' Last verified design saved.':'')),button('Model setup',setup))
  if(job.interrupted&&!pause)box.append(el('p','Check the local run log before restarting.'))
  if(attempts>done&&!pause)box.append(el('p',(attempts-done)+' attempts did not complete. See trial details.'))
  return box
}

// Where the numbers of a run come from. A recording and a measurement made here never look the same.
function runSource(job){
  if(job.recorded){
    const [,day,image]=/Measured on (\S+) with (\S+?)\.?$/.exec(job.path||'')||[],version=/^Silicø (\S+)$/m.exec(job.report||'')?.[1]
    return group('runSource recorded',el('b','Recorded example, not a live run'),
      el('p','These trials were measured earlier and are bundled with Silicø. Nothing ran on this computer, so your own numbers can differ.'),
      ...(day?[el('small',version?'Measured on '+day+' with Silicø '+version+' and '+image:'Measured on '+day+' with '+image)]:[]),
      // The recording keeps the test of its day. A newer version can ask more of the same circuit.
      ...(version&&state.version&&version!==state.version?[el('p','An older version of Silicø measured it, and its test may have checked less than the test of this version.','caution')]:[]))
  }
  if(!job.records.length&&!job.running)return null
  return group('runSource',el('b',job.running?'Live run, measuring now':'Live run'),el('small','Measured on this computer with simulation tools. No chip was made.'))
}
// A run that left nothing to build or download says why and what to do. Text only, like the verdict.
function runProblem(job){
  if(job.running||job.recorded)return null
  const local=job.selection.agents.startsWith('local-')
  if(job.interrupted&&local)return {title:'The run stopped before it finished',
    text:job.records.length?'The trials below were measured before it stopped. The local log says why.':'Nothing was measured. The local log below says why.',next:'Next: check the setup, then start it again.'}
  if(job.interrupted)return null
  if(job.checkpoint==='No checkpoint')return {title:'This run saved no design',
    text:'It ended before a design was saved as a checkpoint, so there is nothing to build or download from it.',next:'Next: read the local log, then start a new run.'}
  if(job.checkpoint==='Context mismatch')return {title:'The saved design cannot be confirmed',
    text:'The files, the test or the tools are not the ones this run recorded, or the tools cannot be reached now. Its numbers stay here to read, but it cannot be built, downloaded or resumed.',next:'Next: check that Docker is running and refresh this page. If this stays, start a new run.'}
  return null
}
// Why a trial was kept or not, with the two numbers that were compared. The journal decides. This only explains it.
function trialReason(rows,i,objective){
  const r=rows[i]
  if(r.status==='baseline')return 'The baseline. The first trial is compared with it, and later ones with the best design so far.'
  const before=rows.slice(0,i).findLast(b=>b.status==='keep'||b.status==='baseline')
  const both=before&&Number.isFinite(r.score)&&Number.isFinite(before.score)
  const better=both&&(objective.direction==='maximize'?r.score>before.score:r.score<before.score)
  const scores=both?[amount(objective.metric,r.score),amount(objective.metric,before.score)]:[]
  if(before&&r.status==='keep'){
    if(r.passed===true&&before.passed===false)return 'Kept: it meets every limit, and the best design before it did not.'
    if(r.passed===true&&before.passed===true&&better)return 'Kept: '+scores[0]+' is better than '+scores[1]+', the best score before it.'
  }
  if(before&&r.status==='discard'){
    if(r.passed===false&&before.passed===true)return 'Discarded: it misses a limit that the best design so far meets.'
    if(r.passed===true&&before.passed===true&&both&&!better)return 'Discarded: '+scores[0]+' does not improve on '+scores[1]+', the best score before it.'
  }
  return statusHelp(r.status)
}

// The unit a metric is measured in, read from the end of its name.
const metricUnit=k=>k==='fom'?'MHz·pF/mA':({db:'dB',dbm:'dBm',dbc:'dBc',mw:'mW',uw:'µW',nh:'nH',mm:'mm',mm2:'mm²',um:'µm',um2:'µm²',ns:'ns',ps:'ps',fj:'fJ',ua:'µA',mv:'mV',uv:'µV',v:'V',vus:'V/µs',cycles:'cycles',mhz:'MHz',deg:'°',pct:'%'})[String(k).split('_').at(-1)]||''
const amount=(k,v)=>fmt(v)+(metricUnit(k)?' '+metricUnit(k):'')
// One limit a design missed, read from the text the evaluator recorded.
function missedLimit(text){
  const m=/^(\w+)=([.eE+0-9-]+) violates (min|max) (.+)$/.exec(text)
  return m?{metric:m[1],value:Number(m[2]),bound:m[3],limit:Number(m[4])}:null
}
// An incomplete test joins all it found in one text.
const failures=failed=>(failed||[]).flatMap(text=>text.split(/, (?=\w+=|\w+ missing|objective \w+ missing)/)).filter(text=>!/^objective \w+ missing$/.test(text))
// The same limits in words, one per line. A text the evaluator wrote in another form stays as it is.
const missLines=failed=>failures(failed).map(text=>{
  const m=missedLimit(text),lost=/^(\w+) missing$/.exec(text)
  if(lost)return say(metricName(lost[1]))+': '+say('not measured')
  return m?(metricLabel(m.metric)?metricName(m.metric):m.metric)+': '+amount(m.metric,m.value)+' · limit '+(m.bound==='min'?'≥ ':'≤ ')+amount(m.metric,m.limit):text
})
// The first limit a trial missed, for the line that is read without opening it.
const missedShort=failed=>{
  const missed=failures(failed).map(missedLimit).filter(Boolean)
  return missed.length?say('Misses')+': '+say(metricName(missed[0].metric)).toLowerCase()+(missed.length>1?' +'+(missed.length-1):''):'Fail'
}
// Why a design gave no usable numbers: the line that does not compile, the netlist lines that the test rejects or the
// inputs with a wrong answer.
function runFault(record){
  const why=record.why,wrong=why?.cases||[]
  if(why?.kind==='source')return {title:'The source does not compile.',lines:[why.file+' · '+say('line')+' '+why.line+': '+why.text]}
  if(why?.kind==='line')return {title:'The test does not allow part of this netlist.',lines:wrong}
  if(why?.kind==='answer')return {title:'The design gives wrong answers.',lines:[...wrong,...(why.checks?[say('Wrong answers')+': '+why.errors+' '+say('of')+' '+why.checks]:[])]}
  if(record.metrics&&Object.keys(record.metrics).length)return null
  return record.passed===false&&record.failed?.length?{title:'The test did not finish.',lines:wrong.length?wrong:failures(record.failed)}:null
}
// The rules of the test and those set by hand or read from the request. The stricter one counts.
function limitsOf(test,extra=[]){
  const found={}
  const add=(metric,bound,value)=>{
    const own=found[metric]??={}
    own[bound]=own[bound]==null?value:bound==='max'?Math.min(own[bound],value):Math.max(own[bound],value)
  }
  for(const r of test?.constraints||[])for(const bound of ['min','max'])if(r[bound]!=null)add(r.metric,bound,r[bound])
  for(const r of extra||[])add(r.metric,r.bound,r.value)
  return found
}
// Every number of one trial with its unit, and its limit beside it. What has a limit comes first.
function measureTable(metrics,limits){
  const table=el('table','','measureTable'),head=el('tr')
  for(const text of ['Measured','Value','Limit',''])head.append(el('th',text))
  table.append(head)
  const keys=Object.keys(metrics).filter(k=>Number.isFinite(metrics[k]))
  for(const k of [...keys.filter(k=>limits[k]),...keys.filter(k=>!limits[k])]){
    const rule=limits[k],met=!rule||((rule.min==null||metrics[k]>=rule.min)&&(rule.max==null||metrics[k]<=rule.max))
    const tr=el('tr','',rule?met?'met':'missed':'')
    tr.append(el('td',metricLabel(k)?metricName(k):k),el('td',amount(k,metrics[k])),
      el('td',rule?[rule.min!=null&&'≥ '+amount(k,rule.min),rule.max!=null&&'≤ '+amount(k,rule.max)].filter(Boolean).join(' · '):''),el('td',rule?met?'✓':'✗':''))
    table.append(tr)
  }
  return table
}
// The worst case hides where it happens. One row per condition of the test, with the number that counts in bold.
function cornerTable(readings,corners,limits={}){
  const names=Object.keys(corners||{})
  if(names.length<2)return null
  const keys=Object.keys(readings||{}).filter(k=>names.some(n=>Number.isFinite(corners[n]?.[k])))
  const shown=[...keys.filter(k=>limits[k]),...keys.filter(k=>!limits[k])].slice(0,8)
  if(!shown.length)return null
  const table=el('table','','measureTable cornerTable'),head=el('tr')
  head.append(el('th','Condition'),...shown.map(k=>el('th',(metricLabel(k)?say(metricName(k)):k)+(metricUnit(k)?' ('+metricUnit(k)+')':''))))
  table.append(head)
  // The reading is the worst of the column, when it is one of its values at all.
  const worst=Object.fromEntries(shown.map(k=>{
    const near=names.filter(n=>Number.isFinite(corners[n][k])).map(n=>[Math.abs(corners[n][k]-readings[k]),n]).sort((a,b)=>a[0]-b[0])[0]
    return [k,near&&near[0]<=1e-3*Math.max(1,Math.abs(readings[k]))?near[1]:'']
  }))
  for(const n of names){
    const tr=el('tr')
    tr.append(el('td',cornerName(n)),...shown.map(k=>{
      const v=corners[n][k],rule=limits[k]
      const cell=el('td',Number.isFinite(v)?fmt(v):'—')
      if(worst[k]===n)cell.classList.add('worst')
      if(rule&&Number.isFinite(v)&&!((rule.min==null||v>=rule.min)&&(rule.max==null||v<=rule.max)))cell.classList.add('miss')
      return cell
    }))
    table.append(tr)
  }
  return group('cornerBox',group('storyScroll',table),el('small','The number in bold is the one that counts: the worst of the conditions. A number in orange misses its limit.'))
}
// What a finished run amounts to and the one step that follows. Text only, so it can be tested without a page.
function runVerdict(job,rows,base,best,objective,name=task){
  if(job.running||(job.checkpoint!=='Verified'&&!job.recorded)||!best)return null
  const label=k=>metricLabel(k)?metricName(k):k
  const tried=rows.filter(r=>r.status!=='baseline')
  const lines=[],local=job.selection.agents.startsWith('local-')
  if(job.stopped)lines.push('You stopped this run. Only the completed measurements are shown.')
  // The same words as in the list of trials, so a count can be found there.
  const tally=['keep','discard','noop','timeout','veto','unreviewed','interrupted','violation','unavailable'].map(s=>[tried.filter(r=>r.status===s).length,statusWord(s)]).filter(([n])=>n)
  // Name first and number after, so the line reads the same for one and for many.
  const count=tried.length?'Trials: '+tried.length+' · '+tally.map(([n,w])=>w+': '+n).join(' · '):''
  if(best.passed){
    const kept=tried.some(r=>r.status==='keep')
    const extracted=name==='ota'&&Number.isFinite(best.metrics?.parasitic_caps)
    const sign=objective.direction==='maximize'?1:-1
    const gain=base?.passed&&base.score?sign*(best.score-base.score)/Math.abs(base.score)*100:null
    if(kept&&gain!==null)lines.push(label(objective.metric)+': '+fmt(base.score)+' → '+amount(objective.metric,best.score)+' · '+Math.abs(gain).toFixed(1)+'% '+(gain>=0?'better':'worse'))
    if(kept&&job.selection.agents==='local-demo'){
      const measures=name==='mul16'?['area_um2','tmin_ns','latency_cycles']:name==='ota'?['gain_db','ugb_mhz','pm_deg','power_uw']:[]
      for(const key of measures){
        const from=base?.metrics?.[key],to=best.metrics?.[key]
        if(Number.isFinite(from)&&Number.isFinite(to)&&from!==to)
          lines.push(label(key)+': '+fmt(from)+' → '+amount(key,to))
      }
      if(name==='mul16')lines.push('These estimates exclude routing. Compare latency in cycles and check timing after layout before choosing a clock.')
      if(extracted){
        const from=base?.metrics?.footprint_mm2,to=best.metrics.footprint_mm2
        if(Number.isFinite(from)&&Number.isFinite(to))lines.push('Footprint: '+fmt(from*1e6)+' → '+fmt(to*1e6)+' µm²')
        lines.push('These scores include wiring capacitance from each layout. Check footprint, gain and power before choosing a design.')
      }else if(name==='ota')lines.push('Check gain and power alongside the score. Wiring capacitance can change the ranking after layout.')
    }
    if(count)lines.push(count)
    const layout=state.layouts?.includes(name)&&!isRF(name)
    // A recording holds no design files, so the way on is to measure the same trials here.
    if(job.recorded)return {tone:'ok',stage:'recorded',title:'The recorded run ended with a design that passes every limit',lines,
      next:'Next: measure the same four trials on this computer. A recording cannot be built or downloaded.'}
    return {tone:'ok',stage:layout?'layout':isRF(name)?'rf':'download',extracted,
      title:!tried.length?'The starting design passes every limit':kept?'The run ended with a design that passes every limit':'The starting design passes and no trial improved on it',
      lines,
      next:layout&&extracted?'Next: recheck the selected layout and run mismatch samples.'
        :layout?'Next: build the layout and check it physically.'
        :isRF(name)?'Next: look at the frequency response. RF designs have no layout step yet, so this one ends as a checked netlist you can download.'
        :tried.length||!local?'Next: download the design.':!project&&sizable(name)?'Next: press Size locally to improve it here, or describe a change for a model.':'Next: set up a run to improve it.'}
  }
  const fault=runFault(best)
  if(fault)return {tone:'issue',stage:'source',...fault,next:'Next: correct the source and check it again. The whole message is in the local log below.'}
  const misses=failures(best.failed).map(missedLimit).filter(Boolean)
  const stuck=[]
  for(const m of misses){
    const need=(m.bound==='min'?'≥ ':'≤ ')+amount(m.metric,m.limit)
    const seen=rows.map((r,i)=>[r.metrics?.[m.metric],i]).filter(([v])=>Number.isFinite(v))
    const [top,at]=seen.reduce((a,b)=>(m.bound==='min'?b[0]>a[0]:b[0]<a[0])?b:a,seen[0]||[m.value,0])
    const met=m.bound==='min'?top>=m.limit:top<=m.limit
    let text=label(m.metric)+': '+amount(m.metric,m.value)+' · limit '+need+' · short by '+amount(m.metric,Math.abs(m.limit-m.value))
    if(met)text+=' · '+(at?'trial '+at:'the starting design')+' met it and missed others'
    else{
      stuck.push(label(m.metric))
      if(seen.length>1&&top!==m.value)text+=' · closest was '+amount(m.metric,top)+' in '+(at?'trial '+at:'the starting design')
    }
    lines.push(text)
  }
  lines.push(...missLines(failures(best.failed).filter(f=>!missedLimit(f))))
  if(count)lines.push(count)
  const idle=tried.filter(r=>['noop','timeout','unavailable'].includes(r.status))
  for(const s of new Set(idle.map(r=>r.status)))lines.push(statusWord(s)+': '+statusHelp(s))
  const evaluated=rows.filter(r=>r.metrics&&Object.keys(r.metrics).length).length
  const next=!tried.length?'Next: set up a run so a model can try to meet these limits, or change them under Limits.'
    :stuck.length?'Next: no trial met '+stuck.join(', ')+'. Check that this circuit can reach it before spending more model calls. A limit that you added can be changed under Limits.'
    :misses.length?'Next: every limit was met by some trial, but never all at once. Resume with a request that names this trade-off.'
    :'Next: read the trial details below, then resume.'
  return {tone:'issue',stage:stuck.length?'stuck':'tradeoff',stuck,evaluated,
    title:!tried.length?'The starting design misses '+misses.length+(misses.length===1?' limit':' limits'):'No trial met every limit',lines,next}
}
function verdictBox(v,job,busy){
  const box=group('runOutcome runVerdict'+(v.tone==='issue'?' issue':''),el('b',v.title),...v.lines.map(text=>el('p',text)),el('p',v.next,'runNext'))
  const actions=row()
  if(busy)return box
  if(v.stage==='recorded')actions.append(button('Check this computer',()=>guide(task),'primary'))
  if(v.stage==='layout')actions.append(button(v.extracted?'Check mismatch':'Build layout',()=>{selectedJob=job.id; selectedBuild=''; tab='Layout'; render()},'primary'))
  if(v.stage==='rf')actions.append(button('RF results',()=>{selectedJob=job.id; selectedBuild=''; tab='RF results'; render()},'primary'))
  if(v.stage==='source')actions.append(button('See the source',()=>visit('Design')))
  else if(v.tone==='issue')actions.append(button('Open Limits',()=>visit('Limits')))
  if(v.tone==='issue'&&job.resumable!==false&&!job.selection.agents.startsWith('local-')&&job.selection.agents!=='local-demo')actions.append(button('Review & resume',()=>resumeRun(job.id)))
  if(actions.children.length)box.append(actions)
  return box
}

function monitor(c,job,busy,metric){
  const rows=job.records, demo=job.selection.agents==='local-demo'
  const base=rows[0],best=rows.findLast(r=>r.status==='keep'||r.status==='baseline')
  const objective=objectiveFor(state.tasks[task],job.selection.priority)
  const sign=objective.direction==='maximize'?1:-1
  const gain=base?.passed&&best?.passed&&base.score!==0?sign*(best.score-base.score)/Math.abs(base.score)*100:null
  const status=job.recorded?'Recorded':job.stopping?'Stopping…':job.running?'Running':job.stopped?'Stopped by user':job.interrupted?'Stopped':job.checkpoint==='Verified'?(best?.passed?'Design passed':'Design limits missed'):job.checkpoint
  const head=el('header','','run-head')
  head.append(el('h2',demo?(isRF(task)?rfTitle(task):task==='wdm4'?'Channel isolation experiment':task==='mzi'?'Optical path experiment':task==='ota'?'Matched sizing experiment':'Pipeline experiment'):job.selection.agents.split(',').map(a=>names[a]).join(' → ')),el('strong',status,job.recorded?'recordedTag':job.running?'pulse':job.interrupted||job.checkpoint!=='Verified'||!best?.passed?'caution':'ok'))
  const source=runSource(job),problem=runProblem(job)
  c.append(head,...(source?[source]:[]),outcome(job))
  if(problem)c.append(group('runOutcome runVerdict issue',el('b',problem.title),el('p',problem.text),el('p',problem.next,'runNext'),
    ...(demo&&!busy?[row(button('Check this computer',()=>guide(task)))]:[])))
  const ending=runVerdict(job,rows,base,best,objective)
  if(ending)c.append(verdictBox(ending,job,busy))
  if(job.selection.files?.length)c.append(runPart(detail('Selected sources',job.selection.files.map((n,i)=>'[R'+(i+1)+'] '+n).join('\n')),'sources'))
  if(job.selection.prompt)c.append(runPart(detail('Experiment request',job.selection.prompt),'request'))
  if(job.running){
    const stop=runPart(button(job.stopping?'Stopping…':'Stop after this trial',async e=>{
      await api('stop',{id:job.id})
      e.target.disabled=true
      e.target.textContent='Stopping…'
    }),'stop')
    stop.disabled=!!job.stopping
    c.append(row(el('p',job.log.split('\n').filter(l=>l.startsWith('Trial ')).at(-1)||'Evaluating baseline…'),stop))
  }
  if(!rows.length){
    c.append(el('pre',job.log))
    return
  }
  const menu=runPart(el('select'),'metric')
  menu.ariaLabel='Chart metric'
  menu.add(new Option(metricName(objective.metric)+' · '+(objective.direction==='maximize'?'higher':'lower')+' is better','score'))
  const keys=new Set(rows.flatMap(r=>Object.keys(r.metrics||{}).filter(k=>Number.isFinite(r.metrics[k])&&k!==objective.metric)))
  for(const key of keys)menu.add(new Option(metricLabel(key)?metricName(key):key,key))
  menu.value=keys.has(metric)?metric:'score'
  const graph=group('plot-chart',trace(rows,menu.value,null,job.running))
  menu.onchange=()=>graph.replaceChildren(trace(rows,menu.value,null,job.running))
  const chart=group('trace',row(menu,el('span','●  Kept','mint'),el('span','◆  Not kept','amber'),...(rows.length>1&&base.status==='baseline'?[el('span','┄  Starting design','startLine')]:[])),graph)
  const charges=rows.map(r=>r.cost_usd)
  if(job.invalid_charges)c.append(el('p','Recorded charges could not be read. Review the saved charges before resuming.','caution'))
  if(job.allowance&&!onlyLocal(job.selection.agents))c.append(countedCalls(job.allowance))
  if(!job.running&&job.allowance?.blocked)c.append(el('p','The remaining spending cap does not cover the next trial.','caution'))
  if(job.resumable===false&&job.checkpoint==='Verified'&&!job.selection.agents.startsWith('local-'))
    c.append(el('p','This checkpoint has no saved run permissions. Start a new reviewed run in a fresh workspace.','caution'))
  const duration=rows.map(r=>r.elapsed_s??r.duration_s)
  const sum=ns=>ns.every(Number.isFinite)?ns.reduce((a,b)=>a+b,0):null
  const stats=group('results',
    reading(best.passed?'Best passing score':'Current score',fmt(best.score)),
    reading('Better than the start',gain===null?'—':gain.toFixed(1)+'%'),
    // A run without a model has no cost to report. The score it started from says more.
    job.selection.agents.startsWith('local-')?reading('Starting score',fmt(base.score)):reading('Charges entered',money(sum(charges))),
    reading('Trial time',sum(duration)===null?'—':sum(duration).toFixed(1)+' s'),
    // Shown only for runs with a spending cap: calls made times the cost per call the user entered.
    ...(!job.allowance&&rows.some(r=>Number.isFinite(r.estimate_usd))?[reading('Estimated cost','about '+money(rows.reduce((a,r)=>a+(r.estimate_usd||0),0)))]:[]))
  // One version has no history to draw, so its numbers come first. More versions get both.
  if(rows.length>1||job.running)c.append(group('run-chart',chart,stats))
  if(!job.running&&best.metrics&&!runFault(best)){
    const numbers=group('runNumbers',el('h3',rows.length>1?'The version that this run kept':'What the test measured'),group('storyScroll',measureTable(best.metrics,limitsOf(state.tasks[task],job.selection.limits))))
    const each=cornerTable(best.metrics,best.metrics.corners,limitsOf(state.tasks[task],job.selection.limits))
    if(each){
      const more=el('details')
      more.append(el('summary','The value in each condition'),each)
      numbers.append(runPart(more,'corners'))
    }
    if('adp' in best.metrics)numbers.append(el('small','The area–delay product is cell area in µm² times minimum clock period in ns, divided by 1,000. It does not include latency.'))
    if('fom' in best.metrics)numbers.append(el('small','Bandwidth per bias current is the unity-gain bandwidth in MHz times the load in pF, divided by the supply current in mA. A higher one does more with the same current.'))
    c.append(numbers)
  }
  if(task==='mul16'&&base.passed&&best.passed){
    const changes=group('tradeoff')
    for(const [k,label,unit] of [['area_um2','Area','µm²'],['tmin_ns','Period','ns'],['latency_cycles','Latency','cycles']]){
      changes.append(group('',el('small',label),el('b',fmt(base.metrics[k])+' → '+fmt(best.metrics[k])+' '+unit)))
    }
    c.append(el('h3','From the starting design to the best one'),changes)
  }
  if(best.metrics?.footprint_mm2){
    const m=best.metrics
    c.append(el('p',(isPhotonic(task)?'SiEPIC EBeam mask':'Routed SKY130 block')+' · '+fmt(m.width_mm)+' × '+fmt(m.height_mm)+' mm · '+fmt(m.footprint_mm2)+' mm² · '+(best.passed?'All limits passed':'Check failed limits below')))
  }
  if(best.metrics?.spectrum)c.append(spectralPlot(best.metrics))
  if(best.metrics?.reference_spiral){
    const ref=best.metrics.reference_spiral
    c.append(el('h3','Reference load sensitivity · 5.8 GHz'),el('p','XLd replaced with '+fmt(ref.model.L_nH)+' nH and '+fmt(ref.model.R_ohm)+' Ω. Advisory only. Nominal → reference, worst case across five corners.'))
    for(const [key,val] of Object.entries(ref.worst))c.append(line(key,fmt(best.metrics[key])+' → '+fmt(val)))
  }
  const actions=row()
  if(!busy&&job.checkpoint==='Verified'){
    if(best.passed)actions.append(button('Download best design',()=>downloadBest(job.id),'primary'))
    if(drawsAsCircuit(task))actions.append(drawButton(()=>({task,id:job.id}),'Schematic of the design this run kept'))
    if(best.passed&&task==='wdm4')actions.append(button('Simulation',()=>{selectedJob=job.id; selectedBuild='';visit('Simulation')}))
    if(best.passed&&job.resumable!==false&&!demo&&!job.selection.agents.startsWith('local-'))actions.append(button('Review & resume',()=>resumeRun(job.id)))
  }
  const heading=el('header','','run-head')
  heading.append(el('h2','Design changes'),actions)
  c.append(heading)
  if(demo)c.append(el('p',isRF(task)?'SG13G2 · '+({lna:'Minimize worst noise figure (dB).',pa:'Maximize minimum power-added efficiency (%).',spdt:'Minimize worst insertion loss (dB).'}[rfFamily(task)]):task==='wdm4'?'Each trial adjusts three optical path lengths. Higher minimum isolation in dB is better.':task==='mzi'?'Higher worst-case contrast is better. Build the layout to check the Y splitter with Meep.':task==='ota'?'Matched transistor pairs · Higher worst-case FOM is better.':'Predefined RTL trials · ADP = area (µm²) × period (ns) / 1,000. Lower is better.'))
  const panel=el('div','','panel trials'),columns=group('trialsHead',...['Trial','Design','Decision','Score','Limits','Time'].map(text=>el('span',text)))
  // Each cell of a trial carries its own label for a screen reader, so this row is only for the eye.
  columns.setAttribute('aria-hidden','true')
  const labelled=(node,label)=>{node.prepend(el('span',label,'srOnly'));return node}
  rows.forEach((r,i)=>{
    const detail=el('details'),summary=el('summary')
    const who=r.agent==='-'?job.selection.imported||'Original':demo&&isRF(task)?'Variant '+i:demo&&isPhotonic(task)?'Path '+i:demo&&task==='ota'?'Pair '+i:demo?r.hypothesis.match(/\d+-bit/)?.[0]+' slices':names[r.agent]||r.agent
    const verdict=el('span',statusWord(r.status),r.status)
    verdict.title=statusHelp(r.status)
    summary.append(el('small',i?'#'+i:'Start'),el('b',who),labelled(verdict,'Decision'),
      labelled(el('code',amount(objective.metric,r.score)),'Score'),labelled(el('small',r.passed===true?'Pass':r.passed===false?runFault(r)?'No result':missedShort(r.failed):'—'),'Limits'),
      labelled(el('small',fmt(r.elapsed_s??r.duration_s)+' s'),'Time'))
    const body=el('section')
    const fault=r.passed===false&&runFault(r)
    if(fault)body.append(el('b',fault.title,'caution'),...fault.lines.map(text=>el('p',text)))
    body.append(el('p',trialReason(rows,i,objective),'trialReason'),el('p',r.hypothesis),...(fault||!r.failed?.length?[]:missLines(r.failed)).map(text=>el('p',text,'caution')))
    if(!demo&&r.status!=='baseline'&&!busy&&job.checkpoint==='Verified'){
      body.append(button('Provider charge · '+money(r.cost_usd),async()=>{
        const value=prompt('Actual USD charge for this attempt'+(r.reviewer?' including review by '+r.reviewer:''),r.cost_usd??'')
        if(!value?.trim())return
        await api('charge',{id:job.id,index:i,amount:Number(value)})
        render()
      }))
    }
    body.append(measureTable(r.metrics||{},limitsOf(state.tasks[task],job.selection.limits)))
    const each=cornerTable(r.metrics,r.metrics?.corners,limitsOf(state.tasks[task],job.selection.limits))
    if(each){
      const more=el('details')
      more.append(el('summary','The value in each condition'),each)
      body.append(runPart(more,'trial-corners-'+i))
    }
    if(r.reviewer)body.append(el('p',r.reviewer+' · '+r.review_note))
    if(r.diff)body.append(el('pre',r.diff))
    detail.append(summary,body)
    panel.append(runPart(detail,'trial-'+i))
  })
  const info=el('details')
  info.append(el('summary','Run settings and local log'),el('pre',job.path+'\n'+JSON.stringify(job.selection,null,2)+'\n'+job.log))
  c.append(columns,panel,runPart(info,'log'))
  if(job.report){
    const summary=el('details')
    summary.append(el('summary','Experiment report'),el('pre',job.report),button('Save report',()=>saveFile(job.report,task+'-'+job.id+'.md','text/markdown')))
    c.append(runPart(summary,'report'))
  }
}

// Every run of a design side by side: what it started from, whether its best version passes and its numbers.
function runsCompared(jobs,open){
  const done=jobs.map(job=>({job,best:job.records.findLast(r=>r.status==='keep'||r.status==='baseline')})).filter(r=>r.best&&!r.job.recorded)
  if(done.length<2)return null
  const goals=new Set(done.map(r=>r.job.selection.priority||state.tasks[task].objective.metric))
  const objective=goals.size===1?objectiveFor(state.tasks[task],done[0].job.selection.priority):state.tasks[task].objective
  const rules=limitsOf(state.tasks[task])
  const keys=[...new Set([objective.metric,...Object.keys(rules)])].filter(k=>k!=='illegal_lines'&&done.some(r=>Number.isFinite(r.best.metrics?.[k]))).slice(0,6)
  const table=el('table','','measureTable'),head=el('tr')
  for(const text of ['Experiment','Result',...keys.map(k=>metricName(k)+(metricUnit(k)?' ('+metricUnit(k)+')':''))])head.append(el('th',text))
  table.append(head)
  // An old checkpoint can be worth reading even when its numbers can no longer be compared.
  for(const r of done){
    r.note=r.job.running?'Running':r.job.interrupted||r.job.stopped?'Stopped':r.job.checkpoint!=='Verified'?'Unverified':
      runFault(r.best)||!Number.isFinite(r.best.metrics?.[objective.metric])?'No result':null
    r.limits=Object.entries(limitsOf(state.tasks[task],r.job.selection.limits)).map(
      ([key,rule])=>JSON.stringify([key,rule.min,rule.max])).sort().join('\n')
  }
  const eligible=done.filter(r=>!r.note&&r.best.passed)
  const different=goals.size>1||new Set(eligible.map(r=>r.limits)).size>1
  const scores=eligible.map(r=>r.best.metrics[objective.metric])
  const top=!different&&new Set(scores).size>1?(objective.direction==='maximize'?Math.max:Math.min)(...scores):null
  for(const r of done){
    const tr=el('tr','',r.note?'':r.best.passed?'met':'missed'),cell=el('td')
    cell.append(runPart(button(runLabel(r.job)+' · '+r.job.id.slice(-6),()=>open(r.job.id),'link'),'run-'+r.job.id))
    const result=r.note||(!r.best.passed?missedShort(r.best.failed):r.best.metrics[objective.metric]===top?'Best':'Pass')
    tr.append(cell,el('td',result),...keys.map(k=>el('td',Number.isFinite(r.best.metrics?.[k])?fmt(r.best.metrics[k]):'—')))
    table.append(tr)
  }
  return group('runsCompared',el('h3','The runs of this design, side by side'),
    ...(different?[el('p','These runs used different limits or objectives. Compare their measurements before choosing a design.')]:[]),
    group('storyScroll',table))
}

// One short line for a screen reader when a run moves on.
function runNews(job){
  const last=job.records.at(-1)
  if(job.stopping)return 'Stopping…'
  if(job.stopped)return 'Stopped by user'
  if(job.running)return last?(job.records.length-1?'#'+(job.records.length-1)+' · ':'')+statusWord(last.status):'Evaluating baseline…'
  return job.interrupted?'The run stopped before it finished':'The run has finished. Its result is on this page.'
}
function runPart(node,key){
  node.dataset.runPart=key
  return node
}
// New trials insert rows above the log. Positions are not stable across redraws.
function saveRunView(c){
  const open=new Set()
  let focus
  for(const part of c.querySelectorAll('[data-run-part]')){
    if(part.open)open.add(part.dataset.runPart)
    if(part===document.activeElement||part.firstElementChild===document.activeElement)focus=part.dataset.runPart
  }
  return ()=>{
    let target
    for(const part of c.querySelectorAll('[data-run-part]')){
      if(open.has(part.dataset.runPart))part.open=true
      if(focus===part.dataset.runPart)target=part.tagName==='DETAILS'?part.firstElementChild:part
    }
    if(focus)(target||c.querySelector('select'))?.focus({preventScroll:true})
  }
}
async function runs(c){
  const stamp=revision
  let signature=''
  async function update(){
    if(stamp!==revision)return
    const {jobs:saved,history,busy}=await api('runs',{task})
    if(stamp!==revision)return
    const jobs=recorded&&task==='mul16'&&!project?[...saved,recorded]:saved
    const job=jobs.find(j=>j.id===selectedJob)||jobs[0]
    const key=JSON.stringify([job?.id,job?.records.length,job?.log,job?.checkpoint,job?.stopping,job?.stopped,busy])
    if(signature!==key){
      taskSteps(job)
      // A run that just ended changes where the design stands.
      if(signature&&!busy)standing()
      // The page is drawn again at each step, so what changed is said from a place that stays.
      if(signature&&job)$('runNews').textContent=runNews(job)
      signature=key
      const restore=saveRunView(c)
      const metric=c.querySelector('.trace select')?.value
      const picker=runPart(el('select'),'history')
      picker.ariaLabel='Experiment history'
      for(const j of jobs)picker.add(new Option(j.recorded?'Recorded run · bundled example':runLabel(j)+' · '+j.id.slice(-6),j.id))
      picker.onchange=()=>{selectedJob=picker.value; render()}
      c.replaceChildren()
      if(job){
        picker.value=job.id
        c.append(row(picker,runPart(button('Refresh',render,'link'),'refresh')))
        monitor(c,job,busy,metric)
        const beside=runsCompared(saved,id=>{selectedJob=id;render();scrollTo({top:0})})
        if(beside)c.append(beside)
      }else if(activeBlock()?.bench&&await api('story').catch(()=>null)){
        if(stamp!==revision)return
        // The tests of the Assistant are reports of its own page. This page lists runs that change the circuit.
        c.append(group('emptyRun',el('h2','The results are in the Assistant'),el('p','The versions tested so far, with their numbers and limits, are on the page Where it stands. This page fills up when a run changes the circuit itself.'),
          row(button('See where it stands',()=>{
            const seen=reportViews.get(JSON.stringify([project,blockId]))
            if(seen)seen.section=standsTab
            visit('Assistant')
          },'primary'),button('Set up a run',()=>visit('Overview')))))
      }else c.append(group('emptyRun',el('h2','No results yet'),el('p','Each tested change appears here with its measurements and a kept or discarded verdict.'),
        row(button('Set up a run',()=>visit('Overview'),'primary'),...(knownTrials(task)?[button('Try known structures',()=>$('known').onclick())]:project||!builtIn(task)?[]:[button('Guided trials',()=>$('guide').onclick()),...(task==='mul16'?[button('See a recorded run',showRecorded)]:[])]))))
      if(!job?.recorded&&history.length)c.append(el('h3','Recent CLI experiments'))
      for(const r of job?.recorded?[]:history.reverse()){
        const d=el('details','','panel')
        d.append(el('summary',[r.ts.slice(0,16).replace('T',' '),r.agent==='-'?'':names[r.agent]||r.agent,statusWord(r.status),r.score?.toPrecision(4)].filter(Boolean).join(' · ')),el('pre',JSON.stringify(r,null,2)))
        c.append(runPart(d,'cli-'+r.ts))
      }
      restore()
    }
    if(busy)setTimeout(update,850)
  }
  await update()
}

function footprintControls(c){
  const fields=[['width_mm','Max width (mm)'],['height_mm','Max height (mm)'],['footprint_mm2','Max area (mm²)']]
  const box=el('section','','footprint panel'), inputs=row()
  const controls=fields.map(([name,title])=>{
    const label=el('label',title),input=el('input')
    input.type='number'
    input.step='any'
    input.min='0'
    input.placeholder='Optional'
    input.value=limits.find(r=>r.metric===name)?.value??''
    label.append(input)
    inputs.append(label)
    return input
  })
  const note=el('p')
  function describe(){
    const [w,h]=controls.map(e=>e.valueAsNumber)
    note.textContent=w>0&&h>0?'Envelope · '+fmt(w*h)+' mm². Both sides must fit in this orientation.':'Set both sides for a fixed rectangle. An area limit alone allows any aspect ratio.'
  }
  function edited(){
    describe()
    note.textContent+=' Apply the footprint before saving or running.'
    $('local').disabled=$('size').disabled=$('known').disabled=$('review').disabled=$('save').disabled=true
    box.dataset.pending='true'
  }
  controls.forEach(e=>e.oninput=edited)
  describe()
  const apply=button('Apply footprint',async()=>{
    const next=limits.filter(r=>!fields.some(([name])=>r.metric===name))
    for(const [i,e] of controls.entries()){
      if(!e.reportValidity())return
      if(e.value)next.push({metric:fields[i][0],bound:'max',value:e.valueAsNumber})
    }
    const inputsAtReview=controls.map(e=>e.value)
    await api('review',{data:{...selection(),prompt:'',limits:next}})
    if(!box.isConnected||controls.some((e,i)=>e.value!==inputsAtReview[i]))return
    limits=next
    dirty()
    render()
  },'primary')
  box.append(el('h3',isPhotonic(task)?'Mask limits':task==='ota'?'OTA layout limits':'Routed block limits'),el('p',task==='wdm4'?'Optional caps apply to the fixed die outline. A smaller cap rejects this die.':task==='mzi'?'Optional limits include the recognition layers in the exported GDS.':task==='ota'?'Each trial must fit the measured GDS bounds and pass DRC and LVS. Scoring uses extracted capacitances. Keep the supplied topology and matched pairs.':'Adds placement and detailed routing to each SKY130 evaluation. This can take several minutes per trial. Cell area is a separate synthesis estimate.'),inputs,note,row(apply,button('1 mm × 1 mm',()=>{
    controls[0].value=controls[1].value='1'
    edited()
  })))
  c.append(box)
}

function runLabel(job){
  const [,y,m,d,h,min]=job.id.match(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/)||[]
  const mode=job.selection.agents==='local-demo'?'Guided trials':job.selection.agents.split(',').map(a=>names[a]||a).join(' → ')
  const from=job.selection.imported
  return mode+(from?' · '+from:'')+' · '+(y?[y,m,d].join('-')+' · '+h+':'+min:job.id)
}
async function latestRun(c){
  const stamp=revision
  c.append(el('small','Checking run history…'))
  const {jobs}=await api('runs',{task})
  if(stamp!==revision)return
  const job=jobs[0]
  c.replaceChildren()
  if(!job){
    c.append(group('emptyRun',el('h2','No runs from this page yet'),el('p',blockId&&state.assistant_params?.[task]?'The versions that the Assistant tested are on its page. Here you check the circuit once more, or let a model change it.':project||!builtIn(task)?'Check the starting design locally before asking a model to change it.':'Choose Guided trials to compare four predefined designs, or check the starting design once.')))
    return
  }
  const records=job.records,best=records.findLast(r=>['baseline','keep'].includes(r.status))
  const objective=objectiveFor(state.tasks[task],job.selection.priority)
  const unit={db:'dB',pct:'%',mw:'mW',uw:'µW',dbm:'dBm',ns:'ns',mhz:'MHz',um2:'µm²',mm2:'mm²'}[objective.metric.split('_').at(-1)]||''
  const passed=job.checkpoint==='Verified'&&best?.passed&&!job.interrupted&&!job.running
  const status=job.stopping?'Stopping…':job.running?'Running':job.stopped?'Stopped by user':job.interrupted?'Stopped':job.checkpoint!=='Verified'?job.checkpoint:passed?(records.some(r=>r.status==='keep')?'Selected design passed':'Starting design passed'):'Design limits missed'
  const head=el('header')
  head.append(el('h2','Latest run'),el('small',runLabel(job)),button('View run →',()=>{selectedJob=job.id;visit('Runs')},'link'))
  const summary=group('lastRun',head,outcome(job))
  const metric=metricLabel(objective.metric)||objective.metric
  const stats=group('runValue',el('small',metric[0].toUpperCase()+metric.slice(1)),el('strong',Number.isFinite(best?.score)?fmt(best.score)+' '+unit:'—'),el('b',status,passed?'ok':'caution'))
  if(passed){
    const target=isRF(task)?'RF results':'Layout'
    stats.append(button(target+' →',()=>{selectedBuild='';selectedJob=job.id;visit(target)}))
  }
  if(records.some(r=>r.status!=='baseline'&&Number.isFinite(r.score))){
    const chart=group('trace',row(el('small','● Kept','mint'),el('small','◆ Not kept','amber')),group('plot-chart',trace(records,'score')))
    summary.append(group('snapshotChart',stats,chart))
  }else summary.append(stats)
  if(task==='lna'&&best?.metrics?.nf_db>2)summary.append(el('p','Noise is above the 2 dB design goal. This goal is separate from the required checks.','caution'))
  if(best?.failed?.length)summary.append(...missLines(best.failed).map(text=>el('p',text,'caution')))
  c.append(summary)
  if(job.running)setTimeout(()=>{if(stamp===revision)latestRun(c)},3000)
}
