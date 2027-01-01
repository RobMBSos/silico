// Digital circuits of the user: their Verilog, their testbench, and what both give as gates and as a layout.
const hdlKits={sky130A:'SkyWater SKY130 · 1.8 V','ihp-sg13g2':'IHP SG13G2 · 1.2 V'}
// The same words the server looks for before it tells a model about wafer.space.
const hdlShuttle=text=>/wafer\s*\.?\s*space|gf\s*-?\s*180/i.test(text||'')
const hdlNumber=(v,places=4)=>!Number.isFinite(v)?'—':v>=1000?grouped(Math.round(v)):String(Number(v.toPrecision(places))).replace('-','−')
// A clock copied from the page must not be faster than the tested period.
function hdlMHz(period){
  if(!(Number.isFinite(period)&&period>0))return '—'
  const scale=10**(5-Math.floor(Math.log10(1000/period)))
  let units=Math.floor(1000*scale/period)
  if(1000/(units/scale)<period)units--
  return String(Number((units/scale).toPrecision(6)))+' MHz'
}
// A long step says that it is alive: the pass of the wire drawing, the places it still has to correct and its time.
function hdlUnderway(s){
  const parts=[]
  if(s.turn)parts.push('Pass '+s.turn)
  if(s.left!=null)parts.push(hdlNumber(s.left)+' places still to correct')
  if(s.spent>=20)parts.push(clockText(s.spent)+' in this step')
  return parts.length?{...s,done:parts.join(' · ')}:s
}
// The versions before and after the files on a page. Moving between them never drops what was on the page.
const hdlUndo=new Map(),hdlKept=20
const hdlVersion=draft=>JSON.stringify(['goal','design','bench','top','clock','tb','kit','mhz','expected_checks','unread'].map(k=>String(draft[k]??'')))
// What a test depends on. The goal is not part of it. Two drafts that agree here share their result.
const hdlTested=draft=>JSON.stringify([...['design','bench','top','clock','tb','kit'].map(k=>String(draft[k]??'').replace(/\r\n/g,'\n')),
  Number(draft.mhz),draft.expected_checks===''?null:draft.expected_checks??null])
// The version on disk that the edits of each page started from. A save names it, so the server can refuse
// to write over the work of another window. It moves only when this window reads a page or writes its draft.
const hdlBases=new Map(),hdlUnconfirmed=new Map()
// Edits that are not on disk yet, by page. They outlive the page, and only a successful save removes them.
const hdlUnsaved=new Map(),hdlQueues=new Map(),hdlAnswered=new Set()
window.addEventListener?.('beforeunload',event=>{
  if(!hdlUnsaved.size)return
  event.preventDefault()
  event.returnValue=''
})
// A deleted project leaves its folder name free, and a copy keeps the design IDs. Each project that takes
// a name gets a new age, so nothing kept for the one before it can reach it, not even a late reply.
const hdlAges=new Map(),hdlSavers=new Map()
const hdlAge=name=>hdlAges.get(name)||0
const hdlOwner=key=>JSON.parse(key)[0]
function hdlForget(name){
  if(!name)return
  hdlAges.set(name,hdlAge(name)+1)
  for(const kept of [hdlUndo,hdlUnsaved,hdlQueues,hdlSavers,hdlBases,hdlUnconfirmed])
    for(const key of [...kept.keys()])if(hdlOwner(key)===name)kept.delete(key)
  const mine=JSON.stringify([name]).slice(0,-1)+','
  for(const id of [...hdlAnswered])if(id.startsWith(mine))hdlAnswered.delete(id)
}
// Before a project is deleted, or before a new one may take a free name: save what can be saved and ask about the rest.
// Without a name, only edits of projects that are no longer on disk are at risk.
async function hdlMayForget(name=''){
  const held=()=>[...hdlUnsaved.keys()].filter(key=>name?hdlOwner(key)===name:hdlOwner(key))
  for(const key of held())await hdlSavers.get(key)?.()
  if(name)await Promise.all([...hdlQueues].filter(([key])=>hdlOwner(key)===name).map(([,sent])=>sent))
  let lost=held()
  if(lost.length&&!name){
    const {projects}=await api('state',{project:'',block:''})
    lost=lost.filter(key=>!projects.includes(hdlOwner(key)))
  }
  return !lost.length||confirm(say('Discard this unsaved draft?'))
}
// Requests that write the same draft go one after another, also when the page is opened again.
function hdlQueue(key,send){
  const sent=(hdlQueues.get(key)||Promise.resolve()).then(send)
  hdlQueues.set(key,sent.catch(()=>{}))
  return sent
}
function hdlPlain(tag,text,cls=''){
  const node=el(tag,text,cls)
  node.translate=false
  node.dataset.keep=''
  return node
}
// What the run means, in one sentence, and how it should look.
function hdlVerdict(run){
  if(run.historical)return ['Earlier test flow. Test again for a current result.','caution']
  if(run.open?.includes('test_record'))return ['The saved files and test record no longer match. Test the files again.','caution']
  if(run.open?.includes('layout_record'))return ['The layout files or measurements are missing or have changed. Rebuild the layout.','caution']
  if(run.verdict==='incomplete')return ['Some test results are missing. Test the files again.','caution']
  const r=run.result,asked=run.job.mhz+' MHz',slow=r.timing?.slow
  if(run.verdict==='reset')return ['The gates failed from an unknown start. Check the reset logic.','caution']
  if(r.simulation?.verdict==='inactive')return ['The selected testbench did not instantiate the circuit.','caution']
  if(r.simulation?.verdict==='wiring')return ['Check port widths, undeclared wires and unconnected inputs.','caution']
  if(r.simulation?.reason==='count_mismatch')return ['The testbench count differs from the planned checks. Review the testbench and the plan.','caution']
  if(r.simulation?.timed_out&&r.simulation.reason==='testbench')return ['The testbench reported a failure before timing out.','caution']
  if(r.simulation?.reason==='invalid_result'){
    const counts=r.simulation.lines?.length===1&&/^SILICO_RESULT PASS ([1-9][0-9]{0,14})\/([1-9][0-9]{0,14})$/.exec(r.simulation.lines[0])
    if(counts&&counts[1]!==counts[2])return ['The testbench reported PASS with unequal check counts. Review the counts below.','caution']
    return ['The simulator did not return one valid result.','caution']
  }
  if(run.verdict==='stopped'&&r.stopped?.step==='synthesis'&&/no driver|conflicting drivers|driver-driver conflict|drivers conflicting with a constant/i.test(r.stopped.text))
    return ['A signal has no driver or several drivers. Check the assignments below.','caution']
  if(run.verdict==='stopped')return [{synthesis:'The circuit cannot be turned into gates',timing:'The timing could not be measured',layout:'The layout stopped before verification. Only the test before layout is available.'}[r.stopped?.step]||'The run stopped','caution']
  if(run.verdict==='fails')return [{compile:'The files do not compile',endless:'The testbench did not end within 90 seconds',fail:'The testbench found a mistake'}[r.simulation?.verdict]||'The testbench did not pass','caution']
  if(run.verdict==='timing'&&r.timing?.generated)return ['A register generates another clock. The single-clock analysis misses these paths.','caution']
  if(run.verdict==='timing'&&r.timing?.gated)return ['Some registers use a different clock or logic on the clock path. Use one clock and register enables.','caution']
  if(run.verdict==='timing'&&r.synthesis?.cells===0)return ['Synthesis left no cells to measure. Check the outputs and testbench.','caution']
  if(run.verdict==='timing')return ['The timing could not be measured','caution']
  if(run.verdict==='unchecked')return ['The testbench did not confirm a complete set of checks.','caution']
  if(run.verdict==='gates'&&r.gates?.reason==='mixed_timeout')
    return ['A mixed startup test timed out.','caution']
  if(run.verdict==='gates'&&r.gates?.verdict==='endless')
    return ['The simulation of the mapped gates timed out.','caution']
  if(run.verdict==='gates'&&r.gates?.reason==='bench_width')
    return ['A testbench helper drops bits from a circuit output.','caution']
  if(run.verdict==='gates'&&r.gates?.output_test?.timeout?.phase==='reference')
    return ['The reference simulation timed out before the output fault test.','caution']
  if(run.verdict==='gates'&&r.gates?.reason==='output_test'&&r.gates.output_test?.timeout)
    return ['The output fault test ran out of time.','caution']
  if(run.verdict==='gates'&&r.gates?.reason==='output_test')
    return [hdlMissed(r.gates).length?'The testbench missed an inverted output.':'The output fault test could not confirm a failure.','caution']
  if(run.verdict==='gates'&&r.gates?.reason==='mixed_start')
    return ['A mixed startup state changed the result. Check reset and compare outputs with !==.','caution']
  if(run.verdict==='gates'&&Object.values(r.gates?.startup||{}).some(s=>!['pass','fail','silent'].includes(s)))return ['A startup check could not run to completion. Review the log.','caution']
  if(run.verdict==='gates'&&Object.values(r.gates?.startup||{}).some(s=>s==='fail'||s==='silent'))return ['Changing the starting values changed the test result. Check reset and compare outputs with !==.','caution']
  if(run.verdict==='gates'&&r.gates?.startup)return ['Gate test records are incomplete or the check counts differ. Review the log and test again.','caution']
  if(run.verdict==='gates')return ['The Verilog passes its testbench, but its gates do not','caution']
  if(r.layout){
    if(run.open?.includes('gates'))
      return ['The routed gates did not confirm the same testbench result. Review the final gate checks.','caution']
    if(run.job.clock!==''&&run.open?.includes('setup_ns')&&Number.isFinite(r.layout.setup_ns)&&r.layout.setup_ns<0)
      return ['After routing, the slowest path is '+hdlNumber(-r.layout.setup_ns,3)+' ns late at '+asked+'. Review the layout checks below.','caution']
    if(run.open?.includes('hold_ns')&&Number.isFinite(r.layout.hold_ns)&&r.layout.hold_ns<0)
      return ['After routing, a signal arrives '+hdlNumber(-r.layout.hold_ns,3)+' ns too early. Review the hold check below.','caution']
    if(run.verdict==='limits'||run.open?.length&&run.open.every(k=>hdlQuality.includes(k)))
      return ['The testbench passed. The layout exceeds electrical limits.','caution']
    if(run.verdict==='open'||run.open?.length||!Array.isArray(run.open))
      return ['The testbench passed. Some physical checks are missing or failed.','caution']
    if(run.job.clock==='')return ['The testbench and the layout checks passed. This design has no clock input.','ok']
    return ['The testbench and the layout checks passed at '+asked+'.','ok']
  }
  if(run.job.clock==='')return run.verdict==='slow'?
    ['The testbench passed. The estimated input-to-output delay exceeds the timing budget.','caution']:
    ['RTL and gate simulations passed. This design has no clock input.','ok']
  if(run.verdict==='slow')return ['The testbench passed. The estimate before layout missed '+asked,'caution']
  return [slow?.period?'RTL and gate simulations passed. The timing estimate meets '+asked+' before layout.':'RTL and gate simulations passed.','ok']
}
const hdlHelp={
  timing:'Check that the selected clock reaches every register. This flow supports a single clock. Review the uncovered paths below before testing again.',
  compile:'The lines below name the file and the line number.',
  endless:'End the testbench with $finish, and give it a time limit.',
  gates:'Often a register has no reset, or a signal is used before it has a value. The simulation of the Verilog can hide that.',
  output_test:'Check each output at full width after reset and during normal operation. Print SILICO_RESULT FAIL on a mismatch and on timeout.',
  output_timeout:'Use a shorter set of representative checks. Each inversion has up to 15 seconds and each round has 90 seconds.',
  output_wait:'Retry when other simulations finish. If the same signal still times out, check for a wait that never ends. Set a simulation deadline that prints SILICO_RESULT FAIL and calls $finish.',
  bench_width:'Match each task or function argument to the full output width. To check a slice, select it explicitly and check the remaining bits separately.',
  unchecked:'Count the checks against a fixed plan. On success, print only one line such as SILICO_RESULT PASS 40/40. A plain PASS cannot unlock layout.'
}
function hdlMissed(gates){
  const trials=gates?.output_test?.trials
  return Array.isArray(trials)?trials.filter(t=>t?.outcome==='missed'||t?.delayed==='missed').map(t=>t.signal):[]
}
function hdlUnmasked(probe){
  return Array.isArray(probe?.trials)?probe.trials.filter(t=>t?.signal&&!t.reset).map(t=>t.signal):[]
}
function hdlGateLabel(reason){
  if(reason==='bench_width'||reason==='output_test')return 'Check testbench'
  if(reason==='mixed_timeout')return 'Startup timed out'
  if(reason==='mixed_start')return 'Check reset'
  return 'gates fail'
}
function hdlTestEvidence(run){
  if(run.historical||!Number.isSafeInteger(run.testbench_checks)||run.testbench_checks<=0)return null
  const routed=run.result.layout&&!run.open?.some(k=>['gates','test_record','layout_record'].includes(k))
  const label=routed?'Checks per simulation across RTL, mapped gates, five startup states and routed gates':
    'Checks per simulation across RTL, mapped gates and five startup states'
  return group('hdlLesson hdlEvidence',hdlPlain('code',String(run.testbench_checks)),el('b',label),
    el('small',run.job?.expected_checks?'The count matches the plan saved with this run. Check which behaviours the testbench covers.':
      'The testbench sets the expected count. Check that it covers the behaviours you need.'))
}
// Explain why a pass from two uniform starts is insufficient.
const hdlKnown='The gates passed with all registers starting at 0 and again at 1. The simulation with unknown initial values failed. Mixed starting values were not tested. Check the reset logic before relying on this result.'
function hdlLines(title,lines,open=true){
  const box=el('details')
  box.open=open
  box.append(el('summary',title),hdlPlain('pre',lines.join('\n')||'—','hdlOutput'))
  return box
}
// One row per signal. The names stay in view while the drawing scrolls.
function hdlWaves(data){
  const unit=data.scale,rowHeight=30,names=group('hdlNames'),paper=group('hdlPaper'),box=group('hdlWaves',names,paper)
  names.translate=paper.translate=false
  names.dataset.keep=paper.dataset.keep=''
  const rows=data.signals.filter(s=>s.at.length)
  for(const s of rows)names.append(el('span',s.name))
  let zoom=1
  function draw(){
    const W=Math.max(620,paper.clientWidth||900)*zoom,H=rowHeight*rows.length+22,x=t=>t/Math.max(1,data.end)*(W-8)+2
    const svg=coilTag('svg',{width:W,height:H,viewBox:`0 0 ${W} ${H}`,role:'img','aria-label':'Signals of the testbench over time'})
    const {out}=rfSteps(0,data.end,Math.round(W/130))
    for(const t of out)svg.append(coilTag('line',{x1:x(t),x2:x(t),y1:0,y2:H-18,stroke:'#e4e8f2'}),coilTag('text',{x:x(t)+3,y:H-5,'font-size':11,fill:'#586383'},hdlTime(t,unit)))
    for(const [i,s] of rows.entries()){
      const top=i*rowHeight+6,low=top+18,mid=top+9
      // A signal that was cut short ends where its last change was kept.
      const ends=s.at.map((t,k)=>[x(t),x(s.at[k+1]??(s.cut?t:data.end)),s.to[k]])
      if(s.bits===1){
        let path=''
        for(const [a,b,v] of ends){
          const y=v==='1'?top:v==='0'?low:mid
          path+=(path?'L':'M')+a.toFixed(1)+' '+y+'L'+b.toFixed(1)+' '+y
          if(!'01'.includes(v)&&b-a>1)svg.append(coilTag('rect',{x:a,y:top,width:b-a,height:18,fill:'#f3d3c4'}))
        }
        svg.append(coilTag('path',{d:path,fill:'none',stroke:'#2923bc','stroke-width':1.5}))
      }else for(const [a,b,v] of ends){
        if(b-a<.4)continue
        svg.append(coilTag('rect',{x:a,y:top,width:b-a,height:18,fill:v==='x'||v==='z'?'#f3d3c4':'#eef0ff',stroke:'#2923bc','stroke-width':.8}))
        if(b-a>v.length*7+6)svg.append(coilTag('text',{x:(a+b)/2,y:low-4.5,'text-anchor':'middle','font-size':11.5,fill:'#131837'},v))
      }
    }
    const at=paper.scrollWidth>paper.clientWidth?paper.scrollLeft/paper.scrollWidth:0
    paper.replaceChildren(svg)
    paper.scrollLeft=at*W
  }
  const tools=row(button('Zoom in',()=>{zoom=Math.min(40,zoom*2);draw()}),button('Zoom out',()=>{zoom=Math.max(1,zoom/2);draw()}),button('Show all',()=>{zoom=1;draw()},'link'))
  const host=group('',tools,box,el('small','Buses show hexadecimal values. A red area is a value that is unknown or not driven.'+(rows.some(s=>s.cut)?' Signals with many changes are cut short.':'')))
  requestAnimationFrame(draw)
  return host
}
function hdlTime(t,scale){
  const m=/^(\d+)\s*(\w+)$/.exec(scale)||[0,1,'ns'],seconds=t*m[1]*({s:1,ms:1e-3,us:1e-6,ns:1e-9,ps:1e-12,fs:1e-15})[m[2]]
  return benchNumber(seconds,'s')
}
function hdlTable(rows){
  const table=el('table','','benchTable hdlTable')
  for(const [name,value,note] of rows.filter(Boolean)){
    const line=el('tr'),cell=el('td',value)
    if(note)cell.append(el('small',note))
    line.append(el('th',name),cell)
    table.append(line)
  }
  return group('tableScroll',table)
}
function hdlTimed(run){
  return run.job?.clock!==''&&!run.historical&&['pass','slow'].includes(run.before_layout??run.verdict)
}
function hdlNumbers(run){
  const {synthesis:s,timing:t}=run.result,rows=[]
  if(s&&Number.isSafeInteger(s.cells))rows.push(['Cells',hdlNumber(s.cells),s.flops?s.flops+' of them are registers':''])
  if(Number.isFinite(s?.area_um2))rows.push(['Area of the cells',hdlNumber(s.area_um2)+' µm²'])
  if(hdlTimed(run)){
    if(t?.slow?.period)rows.push(['Fastest clock, slowest corner',hdlMHz(t.slow.period),t.slow.period+' ns'])
    if(t?.typical?.period)rows.push(['Fastest clock, typical',hdlMHz(t.typical.period),t.typical.period+' ns'])
  }
  return hdlTable(rows)
}
function hdlPath(run){
  const t=run.result.timing
  if(!hdlTimed(run)||!t?.slow?.period||!t.path?.ends||t.path.ends.length<2)return null
  const [from,to]=t.path.ends,box=el('details')
  box.append(el('summary','Where the time goes'),group('hdlPath',el('span','At the requested clock, the path with the least margin goes from'),hdlPlain('code',from.name),el('span','to'),hdlPlain('code',to.name)),hdlPlain('pre',t.path.lines.join('\n'),'hdlOutput'))
  return box
}
const hdlChecks=[['drc_errors','Design rules (Magic)'],['klayout_errors','Design rules (KLayout)'],['lvs_errors','Layout matches the circuit'],['route_errors','Routing'],['antenna_errors','Antennas'],['slew_errors','Slow signals'],['cap_errors','Overloaded outputs'],['fanout_errors','Too many loads on a signal']]
const hdlQuality=['slew_errors','cap_errors','fanout_errors']
const hdlLimits='A slow signal or an overloaded output exceeds an electrical limit of a cell. Check the affected nets and loads, then try buffering or reducing fanout and run layout again. Passing timing and gate tests alone cannot clear this warning.'
// Distinguish a few slow transitions at one corner from broader problems.
const hdlMild=made=>!made.cap_errors&&!made.fanout_errors&&made.slew_errors<=20&&made.slew_typical===0
// Slack on a half-cycle or I/O path cannot be subtracted from a full period to infer Fmax.
function hdlNextClock(run){
  const {mhz}=run.job
  if(run.job.clock===''||run.open?.length||!(run.result.layout.setup_ns>=100/mhz))return null
  const trial=Math.min(2000,Number((1.1*mhz).toPrecision(4)))
  return trial>mhz?trial:null
}
// What a correct layout means and what to do with it, in plain words, before the list of checks.
function hdlMeaning(run,todo){
  const made=run.result.layout,asked=run.job.mhz+' MHz',facts=el('ul'),next=el('ul','','hdlNext')
  const tell=(...parts)=>facts.append(el('li',parts.join(' ')))
  if(made.width_um)tell('Your circuit is now drawn as a block of '+hdlNumber(made.width_um,3)+' × '+hdlNumber(made.height_um,3)+' µm. The layout passed the listed design rule and connectivity checks.')
  if(made.gates==='pass'&&!made.gates_start&&!run.open?.includes('gates'))tell('It still works: the finished gates pass the same testbench.')
  if(run.job.clock==='')tell('This design has no clock input. The timing budget applies to paths from inputs to outputs.')
  else if(run.open?.length)tell('Timing passes at '+asked+'. Electrical checks are still open.')
  else tell('Timing passes at '+asked+'. Setup slack is '+hdlNumber(made.setup_ns)+' ns. Test any new target with another layout.')
  const slow=made.slew_errors||0
  if(slow&&hdlMild(made))tell(slow===1?'One signal changes more slowly than allowed at the slowest corner.':slow+' signals change more slowly than allowed at the slowest corner.')
  tell('All of this is simulation. Nothing was made or measured.')
  const step=(text,act)=>{const item=el('li');item.append(el('span',text),...(act?[act]:[]));next.append(item)}
  if(run.open?.length){
    step('Review the signals over their limits below. Reduce the load or split high fanout, then test and build again.')
    return group('hdlMeaning',el('b','What this means'),facts,el('b','What you can do now'),next)
  }
  step('Check coverage before relying on the result. Introduce a known fault and confirm the testbench catches it.')
  if(todo.review)step('Optional model review shares the files with your provider after approval. Account charges may apply.',button('Choose a model',todo.review))
  const faster=hdlNextClock(run)
  if(todo.faster&&faster)step('Try a faster clock as a new experiment. This speed has not been tested.',button('Use '+faster+' MHz',()=>todo.faster(faster)))
  step(todo.shuttle?'This layout cannot go to wafer.space: they make chips on GF180MCU, and this page does not lay out on it yet.':'Save the files and review the timing and area reports. A fabrication run needs its own process kit, frame and checks.')
  return group('hdlMeaning',el('b','What this means'),facts,el('b','What you can do now'),next)
}
// Where the parts of the circuit sit in the layout: every cell at its real place, coloured by what it does.
function hdlMap(data,explanations={}){
  const canvas=el('canvas'),legend=group('hdlLegend'),ink={register:['#257de0','#f47230','#00b894'],rest:'#3b3b46',logic:'#b9b9c6',buffer:'#e2e2ea'}
  const prompt='Each dot is one cell of your circuit at its real place. Press a name to see only that part.'
  const detail=el('p',prompt)
  detail.setAttribute('role','status')
  let hue=0,only=null
  const parts=data.groups.map(g=>({...g,colour:g.kind==='register'?g.name?ink.register[hue++]:ink.rest:ink[g.kind]}))
  const wide=1200,scale=wide/data.width
  canvas.width=wide
  canvas.height=Math.round(data.height*scale)
  canvas.ariaLabel='Map of the finished layout: where each part of the circuit sits'
  canvas.role='img'
  const ctx=canvas.getContext('2d')
  const draw=()=>{
    ctx.fillStyle='#fff'
    ctx.fillRect(0,0,canvas.width,canvas.height)
    for(const g of parts){
      ctx.fillStyle=only&&only!==g?'#f0f0f4':g.colour
      // The layout counts its height from the bottom, the screen from the top.
      for(let i=0;i<g.boxes.length;i+=3)ctx.fillRect(g.boxes[i]*scale,canvas.height-(g.boxes[i+1]+data.row)*scale,Math.max(1,g.boxes[i+2]*scale-.4),Math.max(1,data.row*scale-.6))
    }
  }
  for(const g of parts){
    const swatch=el('i'),part=el('button','','hdlPart')
    swatch.style.background=g.colour
    part.type='button'
    part.ariaPressed='false'
    part.append(swatch,g.name?hdlPlain('code',g.name):el('b',{register:'Other registers',logic:'Logic',buffer:'Buffers'}[g.kind]),
      el('small',(g.kind==='register'?hdlNumber(g.cells)+' bits':hdlNumber(g.cells)+' cells')+' · '+hdlNumber(100*g.share,2)+' % of the cell area'))
    part.onclick=()=>{
      only=only===g?null:g
      for(const other of legend.children)other.ariaPressed=String(other===part&&only===g)
      const key=g.name||g.kind
      detail.textContent=only&&Object.hasOwn(explanations,key)?explanations[key]:prompt
      draw()
    }
    legend.append(part)
  }
  draw()
  return group('hdlMap',canvas,group('',detail,legend,
    el('small','The names are the registers in your Verilog that hold the most bits. Logic is everything that calculates. Buffers carry the clock and long wires. White is empty space and filler.')))
}
function hdlCanRetry(run){
  return !!(run.job.kit==='sky130A'&&run.job.clock&&!run.historical&&!run.optimize_corners&&
    ['pass','slow'].includes(run.before_layout??run.verdict)&&run.result.layout&&run.open?.length&&
    run.open.every(k=>['setup_ns','hold_ns',...hdlQuality].includes(k)))
}
const hdlPowerNote='The layout tool assumes how often signals switch. Your input data and the operating conditions can change the power estimate.'
const hdlPowerValid=w=>Number.isFinite(w)&&w>=0&&w<1e12
// Neither side of a retry comparison may use an interrupted or changed record.
const hdlLayoutIntact=run=>!run.open?.some(k=>['test_record','layout_record','interrupted'].includes(k))
function hdlCornerReview(run,earlier=[]){
  if(!run.optimize_corners||run.historical||!hdlLayoutIntact(run))return null
  const box=group('hdlLesson',el('b','Optimized across timing corners'),
    el('p','Placement and routing used typical, slow and fast corners. Resizing used slow and fast corners. Final checks are unchanged.'))
  const previous=earlier.find(item=>item.id===run.previous_layout&&item.mark===run.mark&&!item.historical&&!item.record_changed&&hdlLayoutIntact(item))
  if(!previous?.margins||previous.optimize_corners||!run.result.layout)return box
  const rows=[]
  for(const [key,name,unit,multiplier] of [['setup_ns','Setup slack',' ns',1],['hold_ns','Hold slack',' ns',1],
    ['slew_errors','Slow signals','',1],['power_w','Estimated power (mW)','',1000]]){
    const a=previous.margins[key],b=run.result.layout[key]
    if(key==='power_w'&&(!hdlPowerValid(a)||!hdlPowerValid(b)))continue
    if(Number.isFinite(a)&&Number.isFinite(b))rows.push([name,hdlNumber(a*multiplier,3)+unit+' → '+hdlNumber(b*multiplier,3)+unit])
  }
  if(rows.length)box.append(el('b','Previous layout → this retry'),hdlTable(rows))
  return box
}
function hdlLayout(run,load,todo={}){
  const made=run.result.layout,asked=run.job.mhz+' MHz',clean=!run.open.length
  const limits=!clean&&run.open.every(k=>hdlQuality.includes(k))
  const host=group('hdlLayout',el('h3','Layout'))
  if(run.result.stopped?.step==='layout')return group('hdlLayout',el('h3','Layout'),el('p','The layout did not finish','verdict caution'),hdlPlain('pre',run.result.stopped.text,'hdlOutput'))
  if(!hdlLayoutIntact(run))return group('hdlLayout',el('h3','Layout'),el('p','Layout measurements are unavailable for this run.','caution'))
  const late=run.job.clock!==''&&run.open.length===1&&run.open.includes('setup_ns')&&Number.isFinite(made.setup_ns)&&made.setup_ns<0
  const passed=run.job.clock===''?'All required layout checks passed.':'The layout is clean at '+asked+': every check passes'
  const over=run.job.clock===''?'The layout exceeds electrical limits.':'Timing passes, but electrical limits are exceeded'
  host.append(el('p',run.historical?'This layout used an earlier or unrecorded test flow. Review it as a saved result.':clean?passed:late?'The layout misses '+asked+' by '+hdlNumber(-made.setup_ns,3)+' ns':limits?over:'The layout still has open checks','verdict '+(clean&&!run.historical?'ok':'caution')))
  if(run.optimize_corners&&!run.historical&&!run.open.includes('optimizer'))host.append(hdlCornerReview(run,todo.history))
  if(!run.historical&&(clean||limits)&&(run.job.clock===''||Number.isFinite(made.setup_ns)))host.append(hdlMeaning(run,todo))
  if(['clock','routing_clock'].includes(run.result.repair)){
    const {first_layout:first,second_layout:second,chosen_attempt:chosen,repair_error:failed}=run.result
    const both=run.result.repair==='routing_clock'
    if(both)host.append(el('p','The second attempt used more routing space and closer clock buffers.'))
    host.append(el('p',chosen===2?'The second layout improved the checks. The saved results include both attempts.':failed?'The second attempt did not finish. The first layout was kept.':'The second layout did not improve the checks. The first layout was kept.'))
    if(first&&second){
      const readings=[...(both?[['Routing violations',first.route_errors,second.route_errors]]:[]),
        ['Fanout violations',first.fanout_errors,second.fanout_errors],['Capacitance violations',first.cap_errors,second.cap_errors],
        ...(both?[['Die area (µm²)',first.area_um2,second.area_um2]]:[])]
        .filter(([,a,b])=>Number.isFinite(a)&&Number.isFinite(b))
      if(hdlPowerValid(first.power_w)&&hdlPowerValid(second.power_w))
        readings.push(['Estimated power (mW)',first.power_w*1000,second.power_w*1000])
      if(readings.length)host.append(el('b','Clock buffers · first attempt → second attempt'),
        hdlTable(readings.map(([label,a,b])=>[label,hdlNumber(a)+' → '+hdlNumber(b)])))
    }
  }
  host.append(chipPictures({map:async()=>hdlMap(await load('hdl-places',{run:run.id}),todo.explanations),ask:more=>load('hdl-litho',{run:run.id,...more}),name:kind=>run.job.top+'-'+kind},todo.alive||(()=>true)))
  const list=el('ul','','hdlChecks')
  const mark=(ok,label,note)=>{
    const item=el('li','',run.historical?'':ok?'ok':'caution')
    item.append(el('i',run.historical?'·':ok?'✓':'✗'),el('span',label),el('small',note))
    list.append(item)
  }
  for(const [key,label] of hdlChecks){
    const count=Number.isInteger(made[key])&&made[key]>=0?made[key]:null,soft=hdlQuality.includes(key)&&count>0
    // A limit that only the slowest corner misses is milder than one missed at typical conditions too.
    const where=soft&&made[key.replace('errors','typical')]===0?'only in the slowest corner':''
    mark(count===0,label,count==null?'did not run':count===0?'':soft?(count===1?'1 place over the limit':hdlNumber(count)+' places over the limit')+(where?' · '+where:''):count===1?'1 error':count+' errors')
  }
  const knownStart=run.verdict==='reset'&&run.before_layout!=='reset'&&made.gates_start==='known'
    &&!run.open.some(k=>['test_record','layout_record'].includes(k))
  if(!run.historical){
    mark(made.gates==='pass'&&!made.gates_start&&!run.open.some(k=>['gates','test_record','layout_record'].includes(k)),
      'The testbench passes on the final gates',knownStart?'with every register started at 0, and at 1':'')
    const setup=run.job.clock===''?'Input-to-output timing':'Reaches '+asked
    if(Number.isFinite(made.setup_ns))mark(made.setup_ns>=0,setup,hdlNumber(Math.abs(made.setup_ns),3)+(made.setup_ns>=0?' ns to spare':' ns too late'))
    else if(run.open.includes('setup_ns'))mark(false,setup,'did not run')
    if(Number.isFinite(made.hold_ns))mark(made.hold_ns>=0,'No signal arrives too early',hdlNumber(Math.abs(made.hold_ns),3)+(made.hold_ns>=0?' ns to spare':' ns too early'))
    else if(run.open.includes('hold_ns'))mark(false,'No signal arrives too early','did not run')
  }
  if(run.open.includes('flow_errors'))mark(false,'Other layout checks','The layout flow did not finish successfully')
  const invalidPower=run.open.includes('power_w')||(made.power_w!=null&&!hdlPowerValid(made.power_w))
    ||(Array.isArray(made.unmeasured)&&made.unmeasured.includes('power__total'))
  if(invalidPower)mark(false,'Power, estimated','The layout tool returned an invalid power estimate.')
  if(run.open.includes('optimizer'))mark(false,'Timing corners','Unavailable or changed layout settings. Test this version again.')
  if(run.open.includes('unclocked'))mark(false,'Timing coverage','Missing or generated clocks and loops can leave paths outside the analysis.')
  if(run.open.some(key=>['simulation','synthesis','timing','interrupted','test_record'].includes(key))||run.open.includes('gates')&&made.gates==='pass')
    mark(false,'Checks before layout','Some test results are missing. Test the files again.')
  const facts=hdlTable([made.width_um&&['Size',hdlNumber(made.width_um)+' × '+hdlNumber(made.height_um)+' µm'],
    !invalidPower&&Number.isFinite(made.power_w)&&['Power, estimated',benchNumber(made.power_w,'W'),run.job.clock?asked:'']])
  host.append(el('h3','Every check'),group('hdlMade',list,facts))
  if(!invalidPower&&Number.isFinite(made.power_w))host.append(el('small',hdlPowerNote))
  if(hdlQuality.some(k=>made[k]>0))host.append(el('p',hdlLimits))
  if(knownStart)host.append(el('p',hdlKnown))
  return host
}
// How far a design got, in one line for the list of a project.
function hdlStanding(run){
  if(!run)return 'No test yet.'
  if(run.verdict==='changed')return 'The files or settings changed. Test this version again.'
  const clock=run.mhz+' MHz'
  if(run.verdict==='running')return 'A test is running.'
  if(run.historical)return 'Earlier test flow. Test again for a current result.'
  if(run.verdict==='stopped')return 'The run stopped'
  if(run.verdict==='timing')return 'Timing is incomplete. Check the clock and test again.'
  if(run.verdict==='incomplete')return 'Some test results are missing. Test the files again.'
  if(run.verdict==='unchecked')return 'The testbench did not confirm a complete set of checks.'
  if(!['pass','slow','limits','open'].includes(run.verdict))return 'The last test did not pass.'
  if(run.routed_gate_open)return 'Check the routed gates.'
  if(run.clock===''){
    if(run.layout==='clean')return 'All required layout checks passed.'
    if(run.layout==='limits')return 'The layout exceeds electrical limits.'
    if(run.layout)return 'The layout still has open checks'
    return run.verdict==='pass'?'Test passed. No clock input. Next step is layout.':'The testbench passed. The estimated input-to-output delay exceeds the timing budget.'
  }
  if(run.layout==='clean')return 'The testbench and the layout checks passed at '+clock+'.'
  if(run.layout==='limits')return 'Timing passes, but electrical limits are exceeded'
  if(run.layout)return 'The layout at '+clock+' has open checks.'
  return run.verdict==='pass'?'The timing estimate meets '+clock+'. Build the layout to check it.':'The testbench passed. The estimate before layout missed '+clock
}
// Explain only the bundled example. An unrelated design can have a register named mem too.
const frameParts={
  mem:'Each of 16 slots holds an eight-bit byte and a flag for the end of the frame. That takes 144 bits.',
  crc:'These eight bits track a running checksum. A mismatch at the end of a frame makes the buffer drop it.',
  held:'This byte waits until the next input tells the circuit whether the byte ends the payload.',
  register:'These registers track the read and write positions, the last good frame and dropped frames.',
  logic:'These cells calculate the checksum and decide when to read, write or discard a frame.',
  buffer:'These cells drive the clock and other signals that have many loads or long wires.'
}
function hdlRecordedFrame(){
  const view=group('hdlRecordedView'),status=el('small','Saved measurements. No tools required.')
  status.setAttribute('role','status')
  view.hidden=true
  const show=button('Explore a recorded layout',async()=>{
    if(show.disabled)return
    if(!view.children.length){
      show.disabled=true
      try{
        const data=await api('frame-sample')
        const {layout,placement}=data
        view.append(el('b','Frame buffer · SKY130 · 50 MHz'),
          el('p','Measured earlier on the bundled example. The editor and your run history are unchanged.'),
          hdlMap(placement,frameParts),
          el('p','The first clock network exceeded both fanout and capacitance limits. Closer buffers cleared both. Estimated power went up.'),
          hdlTable([
            ['Estimated power (mW)',hdlNumber(data.before_power_w*1000)+' → '+hdlNumber(layout.power_w*1000)],
            ['Setup slack',hdlNumber(layout.setup_ns)+' ns'],
            ['Hold slack',hdlNumber(layout.hold_ns)+' ns']
          ]),
          el('small',hdlPowerNote),' ',
          el('small','Both timing margins are positive at 50 MHz. These numbers come from simulation. No chip was fabricated.'))
      }catch(error){status.textContent=error.message;return}
      finally{show.disabled=false}
    }
    view.hidden=!view.hidden
    show.setAttribute('aria-expanded',String(!view.hidden))
    show.textContent=view.hidden?'Explore a recorded layout':'Hide recorded layout'
  })
  show.setAttribute('aria-expanded','false')
  return group('hdlLesson hdlRecorded',row(show,status),view)
}
// This exercise always uses the bundled, checked source files. A draft can only run in Docker.
function hdlQuickDemo(){
  const result=group('hdlQuickResult')
  result.setAttribute('role','status')
  const run=button('Simulate both versions',async()=>{
    if(run.disabled)return
    run.disabled=true
    result.replaceChildren(el('p','Running the same testbench twice…'))
    try{
      const report=await api('rtl-demo')
      result.replaceChildren(el('p','The faulty buffer failed as expected. The correction passed.','verdict ok'),
        el('p','250 frames arrived intact, 419 were dropped and reset cleared 2 more.'),
        el('p','A bad frame left the write pointer in the wrong place. The corrected buffer moves it back with this line.'),
        hdlPlain('code','wr <= commit;'),
        hdlLines('Simulation output',[report.simulator,...report.runs.flatMap(r=>
          [r.design,...new Set([r.first_message,r.observed])])],true))
    }catch(error){result.replaceChildren(el('p',error.message,'caution'))}
    finally{run.disabled=false}
  },'primary')
  const install=el('small','Install Icarus Verilog with brew install icarus-verilog on macOS or sudo apt install iverilog on Debian or Ubuntu.')
  const node=group('hdlLesson hdlQuick',el('b','Quick simulation with Icarus Verilog'),
    el('p','Run the bundled faulty and corrected buffers here. This leaves your files alone and skips synthesis and layout.'),
    row(run,install),result)
  node.hidden=true
  return {node,show:available=>{node.hidden=false;install.hidden=available;run.hidden=!available}}
}
function hdlPage(c,scope){
  const exercise=scope.exercise===true,kept=!!scope.block
  const age=hdlAge(scope.project),current=()=>age===hdlAge(scope.project)
  // A page of a deleted project sends nothing more: its name can belong to another project by now.
  const load=async(op,args={})=>{
    if(!current())throw Error('Not saved')
    if(op==='hdl-keep'&&hdlBases.has(key))args={...args,base_version:hdlBases.get(key)}
    return api(op,{...args,project:scope.project,block:scope.block,exercise})
  }
  const key=JSON.stringify([scope.project,scope.block,exercise,age]),page=revision
  const acknowledge=data=>{
    if(current()&&typeof data?.draft_version==='string'){
      hdlBases.set(key,data.draft_version)
      hdlUnconfirmed.delete(key)
    }
  }
  // A save can reach disk before a reply is lost or a test start is
  // refused. Reconcile only the exact draft we sent, including its goal.
  // A different draft still belongs to the other window.
  const reconcile=async()=>{
    const sent=hdlUnconfirmed.get(key)
    const kept=await load('hdl-read')
    if(!current())return
    // A read can overtake our own delayed write. Keep the pending bytes
    // while the server still shows the base we started with.
    if(kept?.draft_version!==hdlBases.get(key))hdlUnconfirmed.delete(key)
    if(kept?.draft&&typeof kept.draft_version==='string'&&
       hdlTested(kept.draft)===hdlTested(sent)&&
       kept.draft.goal===(sent.goal||'').replace(/\r\n/g,'\n')){
      acknowledge(kept)
      return kept
    }
  }
  // Every request that writes the draft. The base is read when its turn comes, after the writes before it.
  const store=(op,args)=>hdlQueue(key,async()=>{
    // If even the read-back failed, retry it before writing another edit.
    if(current()&&hdlUnconfirmed.has(key))await reconcile()
    try{
      const data=await load(op,{...args,...(hdlBases.has(key)?{base_version:hdlBases.get(key)}:{})})
      acknowledge(data)
      return data
    }catch(error){
      if(current()&&hdlBases.has(key)){
        hdlUnconfirmed.set(key,args.draft)
        const kept=await reconcile().catch(()=>null)
        if(kept&&op==='hdl-save')return kept
        // Show the actual running job and its Stop button. Never start a second job on retry.
        if(kept?.run?.state==='Running'&&kept.mark&&kept.run.mark===kept.mark&&
           !!kept.run.layout===(op==='hdl-layout'))return kept
      }
      throw error
    }
  })
  const alive=()=>page===revision&&c.isConnected&&current()
  const goal=el('textarea'),design=el('textarea'),bench=el('textarea'),mhz=el('input'),kit=el('select'),model=el('select'),planned=el('input')
  const fields=group('benchFields hdlFields'),facts=group('benchFacts'),out=group('benchResult'),offer=group(''),history=group(''),asking=group('')
  // A goal that names wafer.space asks for GF180MCU, which this page does not test on yet.
  const apart=el('small','Your goal names wafer.space, which makes chips on GF180MCU. This page tests and lays out on SKY130 and IHP for now, so its speed and its size are for the chosen kit and not for that slot.','caution hdlApart')
  apart.hidden=true
  const quick=exercise?hdlQuickDemo():null,health=group('hdlLesson')
  health.setAttribute('role','status')
  let draft=null,found=null,mark='',timer,mine=null,unread=false,problem='',deciding=false,refused=null,last=null,pending=false,canTest=false,dirty=false,tools=false,looks=0,layoutButton,retryButton
  const busy=()=>pending||last?.run?.state==='Running'
  function actions(){
    test.disabled=!canTest||busy()||!tools
    if(layoutButton)layoutButton.disabled=test.disabled
    if(retryButton)retryButton.disabled=test.disabled
    undo.disabled=redo.disabled=!draft||busy()
    for(const control of examples)control.disabled=!draft||busy()
  }
  async function checkTools(){
    tools=false
    actions()
    health.hidden=false
    health.replaceChildren(el('small','Checking Docker and the chip tools…'))
    try{
      const {eda,icarus}=await api('doctor',{verilog:true})
      if(!alive())return
      quick?.show(icarus)
      const missing=eda.filter(([,ok])=>!ok)
      tools=missing.length===0
      if(tools){health.hidden=true;return}
      const hint=missing[0][0]==='Docker'?missing[0][2]:'Open Tools to install the chip tools image (about 11.5 GB).'
      health.replaceChildren(el('b','Full tests and layout need Docker and the chip tools.'),el('p',hint),
        row(button('Open Tools',()=>visit('Tools')),button('Check again',checkTools),
          ...(!exercise&&icarus?[button('Try a simulation without Docker',()=>openTool(frameLab))]:[]),
          ...(exercise?[]:[button('Read a recorded run',showRecorded,'link')])))
    }catch(error){
      if(alive())health.replaceChildren(el('small',error.message,'caution'),row(button('Check again',checkTools)))
    }finally{if(alive())actions()}
  }
  for(const [box,label,lines,hint] of [[goal,'What the circuit should do',3,'For example: an SPI slave with four 8-bit registers. The controller writes and reads them, and register 0 drives 8 LEDs.'],
    [design,'Circuit in Verilog',22,'module my_circuit (input clk, input rst_n, …);'],[bench,'Testbench',22,'On success, print only SILICO_RESULT PASS 40/40 with your actual and planned counts.']]){
    box.ariaLabel=label
    box.rows=lines
    box.placeholder=hint
    box.spellcheck=box===goal
  }
  goal.maxLength=8000
  lengthNote(goal)
  design.maxLength=bench.maxLength=200000
  design.translate=bench.translate=false
  mhz.type='number'
  mhz.min=.001
  mhz.max=2000
  mhz.step='any'
  planned.type='number'
  planned.min=1
  planned.max=999999999999999
  planned.step=1
  planned.placeholder=say('From testbench')
  planned.title=say('Set the number of checks before running. A different count blocks layout.')
  for(const [k,label] of Object.entries(hdlKits))kit.add(new Option(label,k))
  for(const n of ['codex','claude','antigravity'])model.add(new Option(names[n],n))
  model.ariaLabel='Model'
  model.dataset.role='model'
  if(!exercise){
    const preference=draftKey(scope.project,'provider',scope.block,false)
    const assistant=draftKey(scope.project,'assistant',scope.block,false)
    model.value=assistantDrafts.get(assistant)?.name||designProvider(scope.project,scope.block)
    model.onchange=()=>{
      if(!current())return
      changeDesignProvider(preference,model.value)
      const draft=assistantDrafts.get(assistant)
      if(draft)draft.name=model.value
    }
  }
  const field=(label,input)=>{const wrap=el('label',label,'benchField');wrap.append(input);return wrap}
  // Keep the numeric controls mounted while a save refreshes the module choices.
  const choices=group('hdlChoices')
  fields.append(field('Clock (MHz)',mhz),field('Process kit',kit),field('Planned checks',planned),choices)
  const collect=()=>({...draft,goal:goal.value,design:design.value,bench:bench.value,mhz:mhz.valueAsNumber||0,kit:kit.value,
    expected_checks:planned.value===''?undefined:planned.valueAsNumber})
  // A version that passed has nothing known to correct: the request asks for what the testbench misses.
  const wish=()=>!design.value.trim()?'Ask a model to write it':last?.run?.verdict==='pass'&&!last.run.historical&&last.run.mark===mark?'Ask a model to check it':'Ask a model to correct it'
  // The page as typed. A number field that cannot be read stays invalid when it comes back.
  const typed=()=>({...collect(),mhz:mhz.value,expected_checks:planned.value,unread:unread||!!planned.validity?.badInput})
  function hold(){
    mine=typed()
    if(!current())return mine
    hdlUnsaved.set(key,mine)
    hdlSavers.set(key,look)
    return mine
  }
  const release=held=>{
    if(hdlUnsaved.get(key)!==held)return
    hdlUnsaved.delete(key)
    hdlSavers.delete(key)
  }
  function invalid(){
    const now=collect(),count=now.expected_checks
    if(!(now.mhz>=Number(mhz.min)&&now.mhz<=Number(mhz.max)))return 'Enter a clock between 0.001 and 2,000 MHz.'
    if(unread||planned.validity?.badInput||count!==undefined&&(!Number.isSafeInteger(count)||count<=0||count>Number(planned.max)))
      return 'Enter a positive whole number of planned checks, up to 15 digits.'
    return ''
  }
  // Everything on the page as text, also when a number is not valid yet.
  function localCopy(){
    const now=typed(),line=(name,value)=>value===''||value==null?[]:[name+': '+value]
    saveFile(['Silicø Verilog draft',...line('Clock (MHz)',now.mhz),...line('Process kit',now.kit),...line('Planned checks',now.expected_checks),
      ...line('Main module',now.top),...line('Clock signal',now.clock),...line('Testbench module',now.tb),
      '','===== Goal =====',now.goal,'','===== Circuit in Verilog =====',now.design,'','===== Testbench =====',now.bench,''].join('\n'),
      'silico-verilog-draft.txt','text/plain')
  }
  function notSaved(){
    const box=group('',el('b','Not saved','caution'),' ',el('small',problem,'caution'),' ',
      el('small','Your edits stay here until you close or reload Studio.'),...(invalid()?[]:[' ',button('Save again',look,'link')]),
      ' ',button('Save a local copy',localCopy,'link'))
    box.setAttribute('role','alert')
    return box
  }
  function fill({unread:bad=false,...next}){
    draft=next
    unread=bad
    for(const box of [goal,design,bench])box.disabled=false
    goal.value=next.goal
    design.value=next.design
    bench.value=next.bench
    mhz.value=next.mhz
    planned.value=next.expected_checks??''
    kit.value=next.kit
    outdated()
    write.textContent=wish()
  }
  // The fields are no longer the ones that the mark was made for.
  function outdated(){
    dirty=true
    canTest=false
    actions()
    if(mark&&last?.run?.state==='Done')paint({...last,mark:''})
    mark=''
  }
  function changed(event){
    if(!draft||!alive())return
    if(event?.target===planned)unread=false
    draft=collect()
    hold()
    if(event?.target!==goal)outdated()
    write.textContent=wish()
    clearTimeout(timer)
    timer=setTimeout(look,500)
  }
  for(const box of [goal,design,bench,mhz,planned])box.oninput=changed
  kit.onchange=changed
  // Tells whether these files reached the disk. What they hold is read after that.
  async function look(){
    clearTimeout(timer)
    // A page that was left only finishes its own last edit.
    if(alive())hold()
    else if(!mine||hdlUnsaved.get(key)!==mine)return false
    const sent=collect(),held=mine,turn=++looks
    // A slower answer to an earlier look says nothing about the last one.
    const settled=()=>alive()&&turn===looks&&JSON.stringify(sent)===JSON.stringify(collect())
    let saved=false
    try{
      const wrong=invalid()
      if(wrong)throw Error(wrong)
      await store('hdl-save',{draft:sent})
      saved=true
      release(held)
      const data=await load('hdl-look',{draft:sent})
      if(!settled())return saved
      const redraw=dirty||data.mark!==mark||data.correct_example!==last?.correct_example||data.faulty_example!==last?.faulty_example
      found=data.found
      dirty=false
      problem=''
      mark=data.mark
      describe()
      // The run on the page is compared with the files as they are now, not as they were when it was read.
      if(last&&redraw)paint({...last,mark,correct_example:data.correct_example,faulty_example:data.faulty_example})
    }catch(error){
      if(!settled())return saved
      dirty=true
      canTest=false
      problem=saved?'':error.message
      mark=''
      if(last)paint({...last,mark:''})
      actions()
      facts.replaceChildren(saved?el('small',error.message,'caution'):notSaved())
    }
    return saved
  }
  // The menus stay mounted, so a save in the background does not take the focus or close an open one.
  const picker=(label,key)=>{
    const select=el('select'),box=field(label,select)
    let shown=null
    select.translate=false
    select.dataset.keep=''
    select.onchange=()=>{draft[key]=select.value;changed()}
    box.hidden=true
    choices.append(box)
    return (wanted,list=[])=>{
      box.hidden=!wanted&&!(shown&&document.activeElement===select)
      if(!wanted)list=[...shown||[]]
      const names=new Set([draft[key],...list].filter(Boolean))
      // The same names in another order are the same menu.
      if(!shown||names.size!==shown.size||[...names].some(n=>!shown.has(n))){
        shown=names
        select.replaceChildren(new Option(say('Find it in the file'),''),...[...names].map(n=>new Option(n,n)))
        select.value=draft[key]||''
      }else if(select.value!==(draft[key]||''))select.value=draft[key]||''
    }
  }
  const pickTop=picker('Main module','top'),pickClock=picker('Clock signal','clock'),pickBench=picker('Testbench module','tb')
  function describe(){
    const clockPicker=found&&(found.clocks.length>1||draft.clock||last?.run?.verdict==='timing')
    pickTop(!!found&&(found.modules.length>1||!!draft.top),found?[found.top,...found.modules]:[])
    pickClock(!!clockPicker,found?[...found.clocks,...(found.inputs||[])]:[])
    pickBench(!!found&&(found.benches.length>1||!!draft.tb),found?.benches)
    const missing=!design.value.trim()?'Paste the Verilog of your circuit, open its file, or ask a model to write it.':!found?.top?'There is no module in the circuit yet.':!bench.value.trim()?'Add a testbench: it decides what right means.':
      draft.top&&!found.modules.includes(draft.top)?'The selected top module is missing. Choose a module from the circuit again.':
      draft.clock&&!found.inputs?.includes(draft.clock)?'The selected clock is missing. Choose an input or let Studio find it.':
      draft.tb&&!found.benches.includes(draft.tb)?'The selected testbench module is missing. Choose the testbench again.':
      !found.benches.length?'The testbench has no module of its own.':found.includes?'Files named with `include are not read. Put all the modules in the same text.':!found.uses?'The testbench does not use the circuit.':found.connection_issue||''
    const summary=found?.top?[hdlPlain('code',found.top),el('span',found.clocks.length?'with the clock':'has no clock'),...(found.clocks.length?[hdlPlain('code',found.clocks.includes(draft.clock)?draft.clock:found.clocks[0])]:[])]:[]
    facts.replaceChildren(...(problem?[notSaved()]:missing?[el('small',missing)]:[group('hdlPath',...summary)]))
    apart.hidden=!hdlShuttle(goal.value)
    canTest=!missing&&!dirty
    actions()
  }
  const opener=(box,label)=>{
    const file=el('input')
    file.type='file'
    file.accept='.v,.sv,.vh,.txt'
    file.multiple=true
    file.ariaLabel=label
    file.onchange=async()=>{
      const texts=await Promise.all([...file.files].map(f=>{
        if(f.size>200000)throw Error('Each Verilog file can hold up to 200,000 characters.')
        return f.text()
      }))
      if(!draft||!alive()||!remember())return
      box.value=texts.join('\n')
      changed()
    }
    return fileButton(file,'Open a file')
  }
  const lesson=group('hdlLesson')
  const loadExample=async example=>{
    if(!draft||busy())return
    const before=JSON.stringify(collect())
    const frame=example!=='spi'
    if((design.value.trim()||bench.value.trim()||(frame&&goal.value.trim()))&&!confirm(say(frame?
      'Load this exercise at 50 MHz on SKY130? It replaces the draft and files on this page. You can restore the previous draft.':
      'Replace the files in this page with the example?')))return
    try{
      const received=await load('hdl-sample',{example})
      if(!alive()||before!==JSON.stringify(collect())||busy())return
      if(!remember())return
      clearTimeout(timer)
      fill(frame?received:{...received,goal:goal.value,mhz:mhz.value,kit:kit.value})
      for(const name of c.querySelectorAll('.hdlTexts .fileName'))name.textContent='No file chosen'
      for(const input of c.querySelectorAll('.hdlTexts input[type=file]'))input.value=''
      await look()
      if(alive()&&frame&&!test.disabled){test.focus();test.scrollIntoView({block:'center'})}
    }catch(error){if(alive())facts.replaceChildren(el('small',error.message,'caution'))}
  }
  const sample=button('Try the example',()=>loadExample('spi'),'link')
  const broken=button('Load faulty buffer',()=>loadExample('frame-wrong'))
  const repaired=button('Load corrected buffer',()=>loadExample('frame'))
  const examples=[sample,broken,repaired]
  for(const control of examples)control.disabled=true
  if(exercise)lesson.append(el('b','Test the files and build a layout'),
    el('p','Load the faulty buffer and choose Test it. A damaged frame leaks bytes into the next one. Expect 60 failed checks.'),
    el('p','Load the corrected buffer and test again. The same testbench expects 250 delivered frames, 419 dropped and 2 cleared by reset. Then build the layout at 50 MHz. No model is used.'),
    row(broken,repaired,button('Back to my Verilog',()=>openTool('Verilog bench'),'link')))
  else lesson.append(row(button('Catch a faulty frame buffer',()=>openTool(frameLab)),
    el('small','Local exercise. Your draft and test history stay separate.')))
  const filled=()=>!!(design.value.trim()||bench.value.trim()||goal.value.trim())
  function versions(){
    const kept=hdlUndo.get(key)
    undo.hidden=!kept?.back.length
    redo.hidden=!kept?.forward.length
  }
  // Keeps the page before other files take its place. False means that the reader wants to keep things as they are.
  function remember(){
    if(!filled()||!current())return true
    const now=typed(),same=hdlVersion(now),kept=hdlUndo.get(key)||{back:[],forward:[]}
    // Later versions join the earlier ones, because new files start another line. One copy of each is enough.
    const back=[...kept.back,...[...kept.forward].reverse()].filter(old=>hdlVersion(old)!==same)
    if(back.length>=hdlKept){
      if(!confirm(say('This page keeps 20 earlier versions. Remove the oldest one and continue?')))return false
      back.splice(0,back.length-hdlKept+1)
    }
    hdlUndo.set(key,{back:[...back,now],forward:[]})
    versions()
    return true
  }
  async function step(from,to){
    const kept=hdlUndo.get(key)
    if(!draft||busy()||!kept?.[from].length)return
    const now=typed(),next=kept[from].pop()
    if(filled()&&hdlVersion(now)!==hdlVersion(next))kept[to].push(now)
    if(!kept.back.length&&!kept.forward.length)hdlUndo.delete(key)
    versions()
    fill(next)
    await look()
  }
  const test=button('Test it',()=>begin('hdl-run'),'primary')
  async function begin(op,corners=false){
    if(busy()||!canTest||!tools)return
    if(invalid())return look()
    clearTimeout(timer)
    pending=true
    actions()
    try{
      const sent=draft=collect(),held=hold()
      const data=await store(op,{draft:sent,...(corners?{optimize_corners:true}:{})})
      release(held)
      receive(data)
      out.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'})
    }catch(error){
      // The refused request may have carried an edit that no save has sent yet.
      if(hdlUnsaved.has(key))await look()
      if(alive()){out.prepend(el('p',error.message,'caution'));checkTools()}
    }finally{pending=false;actions()}
  }
  function wait(data,meter=null){
    const run=data.run
    if(!meter){
      meter=workMeter(run.layout?'Laying out the circuit':'Testing the circuit')
      const problem=el('p','','caution')
      problem.hidden=true
      problem.setAttribute('role','status')
      const stop=button('Stop',async()=>{
        stop.disabled=true
        problem.hidden=true
        try{receive(await load('hdl-stop'))}
        catch(error){
          problem.textContent=error.message
          problem.hidden=false
          stop.disabled=false
        }
      })
      out.replaceChildren(group('workCard',meter,problem,row(stop,el('small',run.layout?'A small circuit takes 2 to 5 minutes, one of many thousands of cells half an hour or more. Drawing the wires is the longest step. You can leave this page: the work goes on.':'This takes a few seconds for a small circuit.'))))
    }
    meter.show({seconds:run.seconds,share:run.share,stages:run.stages.map(hdlUnderway)})
    setTimeout(async()=>{
      if(!alive()||!meter.isConnected)return
      try{
        const next=await load('hdl-read')
        if(!meter.isConnected||!alive())return
        next.run?.state==='Running'?wait(next,meter):receive(next)
      }catch{wait(data,meter)}
    },run.layout?2500:900)
  }
  // A reply describes the draft that the server had. Its mark counts only when the page still holds those files.
  // Otherwise the mark of the last look stays, and an edit has already cleared that one.
  function receive(data){
    if(!alive())return
    const fits=!!data.draft&&hdlTested(data.draft)===hdlTested(collect())
    paint(fits?data:{...data,mark,correct_example:last?.correct_example,faulty_example:last?.faulty_example})
  }
  function paint(data){
    if(!alive())return
    last=data
    actions()
    if(data.run?.verdict==='timing')describe()
    mark=dirty?'':data.mark??''
    write.textContent=wish()
    proposal(data.proposal)
    earlier(data)
    const run=data.run
    if(!run)return out.replaceChildren()
    if(run.state==='Running')return wait(data)
    if(run.state==='Failed')return out.replaceChildren(el('p',run.error,'caution'))
    out.replaceChildren(...result(run))
  }
  async function download(id,job,previous=false,receipt=null){
    try{
      const raw=atob(await load('hdl-export',{run:id}))
      const name=job.top+(job.clock===''?'':'-'+String(job.mhz).replace('.','p')+'MHz')+(previous?'-'+id:'')+'.zip'
      const bytes=Uint8Array.from(raw,ch=>ch.charCodeAt(0))
      saveFile(bytes,name,'application/zip')
      if(receipt)await offerExportCheck(receipt,name,bytes)
    }catch(error){if(current())pageNote(error.message)}
  }
  function result(run){
    const r=run.result,[title,tone]=hdlVerdict(run),same=run.mark===mark,nodes=[]
    if(!same)nodes.push(el('p','The files or the settings changed after this run. Test again for current numbers.','caution'))
    const verdict=el('p',title,'verdict '+tone)
    nodes.push(verdict)
    if(run.open?.includes('test_record')){
      layoutButton=retryButton=null
      return nodes
    }
    const incomplete=run.verdict==='incomplete'||run.open?.includes('test_record')
    const protocol=!incomplete&&(r.simulation?.reason==='invalid_result'||run.verdict==='unchecked')
    const timeout=r.gates?.output_test?.timeout
    const stalled=r.gates?.verdict==='endless'||Object.values(r.gates?.startup||{}).includes('endless')
    const help=hdlHelp[protocol?'unchecked':run.verdict==='fails'?r.simulation?.verdict:
      r.gates?.reason==='bench_width'?'bench_width':
      stalled||r.gates?.reason==='mixed_timeout'||timeout?.phase==='reference'?'endless':
      timeout?.signal?'output_wait':timeout?'output_timeout':r.gates?.reason==='output_test'?'output_test':run.verdict]
    if(help&&!incomplete)nodes.push(el('p',help))
    if(protocol)nodes.push(hdlPlain('pre','if (errors == 0 && checks == planned && planned > 0)\n  $display("SILICO_RESULT PASS %0d/%0d", checks, planned);\nelse $display("SILICO_RESULT FAIL");','hdlOutput'))
    const evidence=hdlTestEvidence(run)
    if(evidence)nodes.push(evidence)
    if(r.stopped&&r.stopped.step!=='layout')nodes.push(hdlPlain('pre',r.stopped.text,'hdlOutput'))
    if(r.synthesis?.latches?.length)nodes.push(el('p','The circuit holds '+r.synthesis.latches.length+' latches. A value is not assigned in every case of an always block, so it has to be remembered.','caution'))
    const loose=r.timing?.loose||[]
    if(same&&run.job.clock!==''&&!run.historical&&run.verdict==='slow'&&!r.layout&&r.timing?.slow?.period){
      // Wires add delay, so the proposal leaves a fifth for them.
      const reach=Math.max(.001,Number((800/r.timing.slow.period).toPrecision(2)))
      nodes.push(el('p','Allowing a fifth of the clock budget for wires gives a starting point of '+hdlNumber(reach)+' MHz. Check timing again after layout.'))
      nodes.push(row(el('span','Ask for a slower clock, enough to show that the circuit works:'),button('Use '+hdlNumber(reach)+' MHz',()=>{mhz.value=reach;changed()})))
      if(!exercise&&same&&design.value.trim())nodes.push(row(el('span','Or let a model split the slowest path with a register:'),button('Ask a model to make it faster',()=>write.click())))
      nodes.push(el('p','Or build the layout as it is. It adds buffers to signals with many loads, which this number does not have yet, and often comes out faster.'))
    }
    nodes.push(hdlNumbers(run))
    if(r.synthesis)nodes.push(el('small',run.job.clock===''?'Before layout, a virtual clock sets the input and output delays.':'Before layout, without the wires. Inputs may arrive, and outputs must be ready, a fifth of the period away from the clock edge.'))
    if(r.layout||r.stopped?.step==='layout')nodes.push(hdlLayout(run,load,same?{alive,shuttle:hdlShuttle(goal.value),history:last.runs,
      explanations:exercise&&last.correct_example?frameParts:undefined,
      review:exercise?null:()=>{model.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'center'});model.focus({preventScroll:true})},
      faster:v=>{mhz.value=v;changed();mhz.scrollIntoView({block:'center'})}}:{alive,shuttle:hdlShuttle(goal.value)}))
    const ready=['pass','slow'].includes(run.before_layout??run.verdict)
    const again=!incomplete&&(ready||r.stopped?.step==='layout')
    layoutButton=again&&same&&!run.historical?button(r.layout||r.stopped?'Lay it out again':'Build the layout',()=>begin('hdl-layout',run.optimize_corners),run.verdict==='pass'&&!r.layout?'primary':''):null
    retryButton=same&&hdlCanRetry(run)?button('Retry with slow and fast corners',()=>begin('hdl-layout',true),'primary'):null
    if(retryButton)nodes.push(group('hdlLesson',el('b','Try the same clock with different routing'),
      el('p','Use slow and fast device models while choosing cells and wires. This takes another layout run and may still fail. The previous layout stays in your history.'),
      retryButton))
    actions()
    const receipt=ready&&same&&run.silico&&!run.historical&&r.layout&&!run.open.length?group(''):null
    if(receipt)receipt.setAttribute('aria-live','polite')
    const correct=!exercise&&same&&!run.historical&&!incomplete&&!ready&&!r.stopped&&design.value.trim()
    nodes.push(row(...(layoutButton?[layoutButton]:[]),
      ...(!run.open?.includes('layout_record')?[button('Save everything',()=>download(run.id,run.job,false,receipt))]:[]),
      ...(correct?[button('Ask a model to correct it',()=>write.click())]:[])))
    if(receipt)nodes.push(receipt)
    if(exercise&&same&&last.faulty_example&&r.simulation?.lines?.includes('FAIL: 60 checks'))
      nodes.push(el('p','60 checks failed. The write pointer stayed past the last good frame. The correction moves it back with this line.'),
        hdlPlain('code','wr <= commit;'),row(el('span','Keep the same testbench and test the correction.'),
        button('Load corrected buffer',()=>loadExample('frame'),'primary')))
    if(Array.isArray(r.simulation?.lines))nodes.push(hdlLines('What the testbench printed',r.simulation.lines))
    if(evidence){
      const probe=r.gates?.output_test
      nodes.push(el('p','The generic gates passed from all zeros, all ones and three mixed starts. Other starting states remain untested.'))
      if(Array.isArray(probe?.trials)){
        nodes.push(el('p','Output bits tested by inverting one at a time: '+probe.trials.length+' of '+probe.bits+'. The testbench rejected each change.'))
        if(probe.events>=4){
          nodes.push(el('p','The bench rejected both rounds. A single comparison can still miss later errors. Check full-width results during normal operation.'))
          if(probe.resets&&Object.keys(probe.resets).length)nodes.push(group('hdlReason',
            el('small','The second round skips each affected bit while its identified reset is active. Check these levels.'),
            hdlPlain('code',Object.entries(probe.resets).map(([pin,level])=>pin+' = '+level).join(', '))))
          if(probe.last_active)nodes.push(el('small','The second round starts separately for each reset domain. See gates.output_test.last_active in result.json.'))
          const unmasked=hdlUnmasked(probe)
          if(unmasked.length)nodes.push(group('hdlReason',
            el('small','A reset check could account for both detections on bits without an identified reset.','caution'),
            hdlPlain('code',unmasked.join(', '))))
        }
        else nodes.push(el('p','Too few input changes for a second round. Inversions were tested from startup only.','caution'))
        if(probe.trials.length<probe.bits)nodes.push(el('p','Only a sample of this wide output was tested. Review the untested bits.','caution'))
      }
      if(r.gates?.width_check&&r.gates.width_check!=='checked')
        nodes.push(el('p','The extra check for truncated testbench arguments did not finish. Check all output widths.','caution'))
    }
    const missed=hdlMissed(r.gates)
    if(missed.length)nodes.push(group('hdlReason',el('b','Changes the testbench missed'),hdlPlain('code',missed.join(', '))))
    if(!incomplete&&r.gates&&r.gates.verdict!=='pass'&&!r.gates.start)nodes.push(hdlLines(r.gates.reason?'Why testing stopped':'What it printed with the gates',r.gates.lines))
    if(!incomplete&&run.verdict==='reset'&&r.gates?.start==='known')nodes.push(el('p',hdlKnown),hdlLines('What the gates printed from an unknown start',r.gates.unknown||[],false))
    const wave=el('details')
    wave.append(el('summary','Signals over time'))
    wave.ontoggle=async()=>{
      if(!wave.open||wave.children.length>1)return
      const data=await load('hdl-waves',{run:run.id}).catch(()=>null)
      wave.append(data?.signals.length?hdlWaves(data):el('p','This run kept no signals.'))
    }
    nodes.push(wave)
    const path=hdlPath(run)
    if(path)nodes.push(path)
    if(r.lint?.length){
      const box=el('details')
      box.append(el('summary',r.lint.length===1?'1 note about the Verilog':r.lint.length+' notes about the Verilog'),hdlPlain('pre',r.lint.map(n=>n.code+'  '+n.text).join('\n'),'hdlOutput'))
      nodes.push(box)
    }
    if(loose.length)nodes.push(hdlLines('Paths that the timing does not cover',loose,false))
    return nodes
  }
  const words={pass:'Test passed',slow:'slow before layout',limits:'quality limits',open:'open checks',incomplete:'incomplete',fails:'fails',reset:'Check reset',unchecked:'not checked',timing:'The timing could not be measured',stopped:'stopped',running:'running'}
  function earlier(data){
    history.replaceChildren()
    for(const text of data.warnings||[])history.append(el('p',text,'caution'))
    if(!data.runs.length||data.runs.length<2&&!data.warnings?.length)return
    const table=el('table','','benchTable hdlHistory'),head=el('tr'),body=el('tbody')
    const headings=['Version','Result','Target clock','Pre-layout estimate','Cell area','Layout','']
    for(const title of headings){
      const label=el('th',title)
      label.scope='col'
      head.append(label)
    }
    const columns=el('thead')
    columns.append(head)
    table.append(columns,body)
    for(const r of data.runs){
      const line=el('tr'),back=el('td')
      if(!r.unavailable&&r.mark!==mark&&!busy())back.append(button('Bring back',async()=>{
        let files
        try{files=await load('hdl-files',{run:r.id})}
        catch(error){history.prepend(el('p',error.message,'caution'));return}
        if(!alive()||busy()||!remember())return
        fill(files)
        await look()
        const first=exercise?design:goal
        first.scrollIntoView({block:'center'})
      },'link'))
      else if(!r.unavailable&&r.mark===mark)back.textContent='in this page'
      if(r.id!==data.run?.id&&r.layout&&!r.record_changed)back.append(button('Save this layout',()=>download(r.id,r,true),'link'))
      const gap=r.count_difference
      const result=gap?'Check count differs':r.verdict==='gates'?hdlGateLabel(r.gate_reason):
        r.routed_gate_open&&r.verdict==='open'?'Check the routed gates.':words[r.verdict]
      const status=el('td',r.historical?'Earlier test flow':result,r.verdict==='pass'&&!r.historical?'ok':'')
      if(!r.historical&&gap)status.append(el('small','Reported '+gap.reported+' · planned '+gap.planned))
      else if(!r.historical&&r.testbench_checks)status.append(el('small','RTL and pre-layout gate checks · '+r.testbench_checks))
      const when=r.unavailable?r.id:new Date(r.began).toLocaleString(language==='es'?'es':undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'})
      line.append(el('th',when),status,el('td',r.unavailable?'—':r.clock===''?'No clock input':r.mhz+' MHz'),
        el('td',r.clock!==''&&r.period_ns?hdlMHz(r.period_ns):'—'),el('td',r.area_um2?hdlNumber(r.area_um2)+' µm²':'—'),el('td',r.historical&&r.layout?'Previous layout':r.layout==='clean'?'clean':r.layout==='limits'?'quality limits':r.layout?'open checks':'—'),back)
      if(r.optimize_corners)line.children[5].append(el('small','Optimized across timing corners'))
      line.children[0].scope='row'
      // Narrow views show the same labels beside each reading. The table
      // headers still identify the columns for assistive technology.
      for(let i=1;i<headings.length-1;i++){
        const key=el('span',headings[i],'hdlKey')
        key.setAttribute('aria-hidden','true')
        line.children[i].prepend(key)
      }
      body.append(line)
    }
    const box=el('details')
    box.append(el('summary','Versions you tested'),group('tableScroll hdlHistoryWrap',table))
    if(data.warnings?.length)box.open=true
    history.append(box)
  }
  let offered='',refusal=null
  function proposal(p){
    // A read that began before the decision can still bring the answered proposal.
    // A project copy can have a proposal with the same ID as the original.
    if(!p||p.id&&hdlAnswered.has(key+'|'+p.id)){
      offered=''
      offer.replaceChildren()
      return
    }
    const refusedNow=()=>{
      const shown=!!problem&&refused===p.id
      if(shown||!refusal.hidden)refusal.replaceChildren(...(shown?[notSaved()]:[]))
      refusal.hidden=!shown
    }
    // The same answer stays as the reader left it, with its files open or closed.
    const same=JSON.stringify(p)
    if(offered===same)return refusedNow()
    offered=same
    refusal=group('')
    refusal.hidden=true
    const decide=async take=>{
      if(deciding)return
      deciding=true
      try{
        if(take){
          const wrong=invalid()
          refused=p.id
          if(wrong){
            problem=wrong
            proposal(p)
            facts.replaceChildren(notSaved())
            return
          }
          // A second try must not replace the earlier files with the proposal itself.
          if((design.value!==p.design||bench.value!==p.bench||draft.top||draft.clock||draft.tb)&&!remember())return
          problem=''
          fill({...typed(),design:p.design,bench:p.bench,top:'',clock:'',tb:''})
          // The answer leaves the disk only after its files are on it.
          if(!await look()){
            if(alive())proposal(p)
            return
          }
        }
        // In the same line as the saves, so deleting the project waits for it too.
        const data=await hdlQueue(key,()=>load('hdl-decide',{proposal:p.id??null}))
        if(!current())return
        if(p.id)hdlAnswered.add(key+'|'+p.id)
        if(!alive())return
        // A newer answer can arrive while this one is on the page. It stays until it is read.
        if(last)last.proposal=data.proposal
        proposal(data.proposal)
      }catch(error){if(alive())pageNote(error.message)}
      finally{deciding=false}
    }
    refusedNow()
    offer.replaceChildren(group('workCard hdlOffer',el('b',names[p.name]+' wrote these files'),hdlPlain('p',p.notes,'briefText'),
      el('p','The same model wrote the circuit and the test that judges it. Read what the testbench checks before you trust a PASS.','caution'),
      hdlLines('Circuit in Verilog',[p.design],false),hdlLines('Testbench',[p.bench],false),
      row(button('Use these files',()=>decide(true),'primary'),button('Discard',()=>decide(false))),refusal,
      el('small','The files go into the two boxes below when you take them. Then press Test it.')))
  }
  const write=button('Ask a model to write it',async()=>{
    if(!goal.value.trim()){
      asking.replaceChildren(el('small','Say what the circuit should do first.','caution'))
      return goal.focus()
    }
    const wrong=invalid()
    if(wrong){
      asking.replaceChildren(el('small',wrong,'caution'))
      return
    }
    asking.replaceChildren()
    const args={name:model.value,config:configFor(model.value),timeout:Math.max(300,preferences.timeout),draft:collect()}
    const ready=await reviewAccounts({agents:args.name},()=>load('hdl-review',args))
    if(!ready||!alive())return
    const feedback=activityBox()
    feedback.update('Waiting for approval','One model call. Your files stay as they are until you take the new ones.',false)
    const send=button('Send',async()=>{
      send.disabled=true
      $('modal').close()
      const meter=workMeter('Waiting for '+names[args.name])
      asking.replaceChildren(group('workCard',meter,el('small','Usually 1 to 5 minutes. You can leave this page: the answer waits here.')))
      meter.show({seconds:0})
      write.disabled=true
      try{
        const data=await load('hdl-ask',{...args,token:ready.review.token,accounts:accountMap(ready.entries)})
        if(alive()){
          asking.replaceChildren()
          // The files, the run and its mark can be newer on the page than in this answer. Only the proposal is new.
          if(last){last.proposal=data.proposal;proposal(data.proposal)}
          else receive(data)
          offer.scrollIntoView({block:'start'})
        }
      }catch(error){
        if(!alive())return
        // Out of time: the same request goes again with the next longer limit, after the usual review.
        const longer=error.message==='The model did not answer in time.'&&longerTime(args.timeout)
        asking.replaceChildren(el('p',error.message,'caution'),...(longer?[group('row lateOffer',button('Ask again with '+timeoutNames[longer],()=>{
          preferences.timeout=longer
          savePreferences()
          write.click()
        }),el('small','It had '+timeoutNames[args.timeout]+'. You review the request before it is sent. The longer time stays for later requests, and Model setup changes it.'))]
          :error.message==='The model did not answer in time.'?[el('p','That was the longest time Studio allows. Ask for a smaller circuit, or for one part of it at a time.')]:[]))
      }
      finally{write.disabled=false}
    },'primary')
    modal(wish(),el('p',accountText(ready.entries[0],args.config)+' · '+timeoutNames[args.timeout]),
      el('p',ready.review.files?'What the circuit should do, both files and the result of the last test go to the provider. This uses your account quota.':'Only what the circuit should do, the clock and the process kit go to the provider. This uses your account quota.'),
      providerNotice(),detail('Full message',ready.review.prompt),group('approvalBar',feedback,send))
  })
  const undo=button('Back to my earlier files',()=>step('back','forward'),'link')
  const redo=button('Forward to my later files',()=>step('forward','back'),'link')
  versions()
  actions()
  if(!exercise)c.append(el('p','Bring the Verilog of a digital circuit and a testbench that checks it. Studio simulates both, turns the circuit into gates of an open kit, measures how fast the clock can be, and lays it out.','placeIntro'))
  c.append(...(quick?[quick.node,hdlRecordedFrame()]:[]),health,...(kept?[]:[lesson]),...(exercise?[row(undo,redo)]:[group('benchForm hdlGoal',el('b','What should it do?'),goal,row(model,write,undo,redo),asking),offer]),
    group('hdlTexts',group('',row(el('b','Circuit'),opener(design,'Verilog file')),design),group('',row(el('b','Testbench'),opener(bench,'Testbench file')),bench)),
    group('benchForm',facts,fields,apart,row(test,...(exercise?[]:[sample]))),out,history,...(kept?[]:[hdlKeep(load,async()=>{
      // The copy is made from the disk, so the edits have to be there first.
      if(hdlUnsaved.has(key)&&!await look())throw Error(problem||'Not saved')
    })]))
  checkTools()
  for(const box of [goal,design,bench])box.disabled=true
  const readDraft=()=>hdlQueue(key,async()=>{
    const data=await load('hdl-read'),left=hdlUnsaved.get(key)
    // An edit that is still waiting keeps the version it started from, or its save would hide a change made elsewhere.
    if(!left)acknowledge(data)
    return {data,left}
  }).then(async({data,left})=>{
    if(!alive())return
    fill(left||data.draft)
    dirty=!!left
    found=data.found
    mark=left?'':data.mark
    describe()
    paint(data)
    if(left)await look()
  }).catch(error=>{
    if(!alive())return
    const retry=button('Retry',()=>{
      if(!alive()||retry.disabled)return
      retry.disabled=true
      return readDraft()
    })
    out.replaceChildren(el('p',error.message,'caution'),retry)
  })
  readDraft()
}
// Files of the Tools page, copied with their runs into a project.
function hdlKeep(load,ready){
  const message=el('small')
  const destinations=new Map((state.catalog?.items||[]).map(item=>[item.name,item.project_id]))
  let destination=project||state.projects?.[0]||'',title='',pending=null
  if(!state.projects?.length)return group('benchForm',el('p','Create a private project to keep this circuit with your other designs.'),button('New project',()=>newProject()))
  const save=button('Save to a project',async()=>{
    save.disabled=true
    try{
      const to=destination,name=title
      await ready()
      // Reuse this identifier only for a retry without a confirmed reply.
      if(!pending||pending.to!==to||pending.name!==name){
        const id=globalThis.crypto?.randomUUID?.()||Date.now()+'-'+Math.random().toString(36).slice(2)
        pending={to,to_project_id:destinations.get(to),name,copy_id:id}
      }
      const item=await load('hdl-keep',pending)
      pending=null
      const entry=state.catalog.items.find(p=>p.name===to)
      if(entry&&entry.project_id===destinations.get(to)&&!(project===to&&state.blocks.some(b=>b.id===item.id))){
        entry.count++
        if(project===to)state.blocks.push(item)
      }
      message.textContent='Saved '+item.name+' in '+titled(to)+'. Open it from Designs.'
    }catch(error){message.textContent=error.message}
    finally{save.disabled=false}
  })
  return group('benchForm benchSave',el('b','Keep this circuit as a design'),group('benchFields',
    benchSelect('Project',state.projects.map(p=>[p,titled(p)]),destination,v=>{destination=v}),deviceInput('Design name',title,v=>{title=v},96)),row(save,message))
}
