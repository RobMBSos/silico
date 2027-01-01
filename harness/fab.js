// The Fabrication tab: put the saved design in a whole die, export it for a shared shuttle, or add guard rings.
// Each section starts one local step, follows it and shows its checks. One step runs at a time.
const fabNames={die:'Your own die',shuttle:'Shared shuttle',ring:'Guard rings'}
const fabAbout={
  die:'A whole GF180MCU die for a wafer.space run: pads, pad ring, power and the design in the middle. The same Verilog is built again with the gates of that process. Takes about 16 minutes on the smallest slot.',
  shuttle:'A Tiny Tapeout project for a shared run: their pins, their tile and their own precheck. A tile takes 2 to 5 minutes.',
  ring:'A ring of substrate contacts around the NMOS devices and a well ring around the PMOS devices, then design rules and layout against schematic again. Takes a few seconds.'
}
const fabDoing={die:'Building the die',shuttle:'Building the tile',ring:'Adding guard rings'}
const fabPlanning={die:'Planning the pads',shuttle:'Writing the project'}
const fabProcess={sky130A:'SKY130','ihp-sg13g2':'IHP SG13G2',gf180mcuD:'GF180MCU'}
const fabTime=s=>s<90?Math.round(s)+' s':Math.floor(s/60)+' min '+Math.round(s%60)+' s'
const fabSize=([w,h],unit='µm')=>unit==='mm'?(w/1000).toFixed(2)+' × '+(h/1000).toFixed(2)+' mm':fmt(w)+' × '+fmt(h)+' µm'
function fabField(name,control){
  const label=el('label',name)
  control.ariaLabel=name
  label.append(control)
  return label
}
function fabTable(head,rows){
  const table=el('table'),top=el('tr')
  top.append(...head.map(h=>el('th',h)))
  table.append(top,...rows.map(cells=>{
    const tr=el('tr')
    tr.append(...cells.map(cell=>Array.isArray(cell)?el('td',cell[0],cell[1]):el('td',String(cell))))
    return tr
  }))
  return table
}
function fabFold(title,...items){
  const fold=el('details')
  fold.append(el('summary',title),...items)
  return fold
}
// Who makes a chip from an open design, what comes back and what it costs. Read on the public
// page of each service on the date below. Prices change, so each row links to the current one.
const fabRoutesRead='2026-12-18'
const fabRouteRows=[
  {name:'Tiny Tapeout',url:'https://app.tinytapeout.com/calculator',kits:['sky130A','ihp-sg13g2','gf180mcuD'],
    process:'SKY130, IHP SG13G2 or GF180MCU. Which one is open changes with each shuttle.',
    get:'One tile of a shared chip with 8 inputs, 8 outputs and 8 two-way pins, on a board that is ready to use.',
    price:'80 € for one tile and 300 € for the board with the chip, in their calculator.'},
  {name:'ChipFoundry chipIgnite',url:'https://chipfoundry.io/chipignite',kits:['sky130A'],
    process:'SKY130.',
    get:'Up to 15 mm² beside a ready RISC-V system, 38 pins for digital or analog signals, 100 packaged parts or bare dies, and a board.',
    price:'$14,950 for one tapeout.'},
  {name:'wafer.space',url:'https://wafer.space/',kits:['gf180mcuD'],
    process:'GF180MCU.',
    get:'1,000 dies of your own, from 1.94 × 2.53 mm to 3.93 × 5.12 mm, with your own pads.',
    price:'$3,000 for the smallest die to $8,000 for the largest, at the standard price.'}
]
function fabRoutes(kit){
  const rows=[...fabRouteRows].sort((a,b)=>b.kits.includes(kit)-a.kits.includes(kit))
  const table=el('table'),top=el('tr')
  top.append(...['Service','Process','What comes back','Price'].map(h=>el('th',h)))
  table.append(top,...rows.map(r=>{
    const tr=el('tr'),first=el('td')
    first.append(anchor(r.name+' ↗',r.url))
    tr.append(first,el('td',r.process),el('td',r.get),el('td',r.price))
    return tr
  }))
  const same=rows.filter(r=>r.kits.includes(kit)).map(r=>r.name)
  const fold=fabFold('Routes to a real chip and what they cost',
    el('p',fabProcess[kit]?(same.length?'This design is on '+fabProcess[kit]+'. Services that take that process: '+same.join(', ')+'.':'This design is on '+fabProcess[kit]+'. None of these services takes that process.')+' A route on another process builds the same source again with other gates, so its speed and area change.':'Each service works with one or more open processes.'),
    group('tableScroll',table),
    el('small','Prices as read on the public page of each service on '+fabRoutesRead+'. They change, and so do the dates of each run: follow the link before you plan. Shipping, taxes and extra boards are not in them. Silicø orders nothing and sends nothing to these services.'))
  fold.className='fabRoutes'
  return fold
}
function fabPath(name,path){
  const p=el('p')
  // Keep the label separate so translations match without the separator.
  p.append(el('span',name),' · ',el('code',path))
  return p
}
// Offer the optional pin test only for the bundled sources it models.
// The command checks the whole package and the exact pin plan independently.
const fabOriginal={
  crc32:'95204eea1f641a4733673f73adcfd1fc5689fdc1a97e13b7c764414716b81a38',
  mul16:'88c9e57c8db87975c4822c8e9c9b271635b848f4b9d829289d3af5c4c3562cab',
  popcount32:'004773aadc0f64a240163bd4d8c4caaf30bd88f2e72212ef7520c19fdc1197ad'
}
const fabBundled=r=>Object.hasOwn(fabOriginal,r.task)&&Object.keys(r.sources||{}).length===1&&r.sources[r.task+'.v']===fabOriginal[r.task]
function fabPinExample(kind,r){
  if(!fabBundled(r))return false
  if(kind==='die')return r.process==='gf180mcuD'&&r.task!=='crc32'
  return kind==='shuttle'&&(r.task==='popcount32'?['gf180mcuD','ihp-sg13g2'].includes(r.process):r.process==='sky130A')
}
function fabEvidence(kind,data){
  const zip=data.package,sha=data.package_sha256
  if(kind==='ring'||!zip||data.outdated||data.package_check||!data.result?.passed||!/^[a-f0-9]{64}$/.test(sha))return null
  if(kind==='die'&&data.result.clock_reference!=='clk_PAD')return null
  const file="'"+zip.replaceAll("'","'\"'\"'")+"'"
  const r=data.result
  const replay=r.package_review?.routed_clocks===4000&&/^sha256:[a-f0-9]{64}$/.test(r.image_id)?[
    el('p','To repeat the pin simulation, use only a design you trust and confirm the image ID separately. The command runs the Verilog in your local Docker image with networking off.'),
    el('code','python3 -I -B -S scripts/replay_handoff.py '+file+' --sha256 '+sha+' --expect-image '+r.image_id)
  ]:[]
  if(replay.length&&fabPinExample(kind,r))
    replay.push(el('p','Add --example to check the routed pins against a separate model of this example. The test must also detect seven deliberate faults. It checks simulated values only, without delays.'))
  const tools=[['Process kit revision',r.pdk_revision],['Cell library',r.cell_library],
    ['LibreLane',r.librelane_version],['Tool platform',r.platform],
    ['Extracted nets',r.package_review?.extracted_nets],['Wiring models',r.package_review?.rc_views?.join(', ')],
    ['Cell types in LVS',r.package_review?.lvs_cell_types]]
  return fabFold('Verify this package offline',
    fabPath('Package SHA-256',sha),
    ...tools.filter(([,value])=>value).map(([label,value])=>fabPath(label,value)),
    el('p','Studio verified this ZIP against its saved measurements. The check does not repeat the simulations or the layout.'),
    el('p','Run this from the Silicø source folder. The checker reads the saved measurements and pin tests without running the design.'),
    el('code','python3 -I -B -S scripts/check_handoff.py '+file+' --sha256 '+sha),
    ...replay,
    el('p','Save the hash separately. Review the design, reports and logs before sharing the ZIP.'))
}
// The layout finished, but the check of its ZIP did not confirm it: the reason first, then what the tools reported.
function fabUnconfirmed(data){
  const check=data.package_check
  if(!check)return null
  return group('verdict caution',el('b','The package check failed, so this result is not approved'),
    el('p',check.reason||'The package checker gave no usable answer.'),
    el('p','The measurements below are kept as the tools reported them. The package check did not confirm them. The layout, picture and package are not offered.'),
    el('p',check.status==='refused'?'The same source and settings will probably be refused again. Read the reason and the log before another run.':
      'The package itself was not judged. Fix the cause above before another run.'))
}
const fabMark=ok=>ok?['Pass','ok']:['Fail','caution']
const fabChecks=r=>(r.checks||[]).some(c=>c.value!==null)
function fabFacts(pairs){
  const facts=group('tradeoff')
  for(const [k,v] of pairs)if(v!==null&&v!==undefined)facts.append(group('',el('small',k),el('b',String(v))))
  return facts
}
function fabPads(r){
  const used=r.pads.filter(p=>p.use!=='unused')
  const info=[]
  if(r.mode==='direct')info.push(el('p','Each port bit has its own pad. Only assigned pads are listed.'))
  else{
    info.push(el('p','Use we to store a byte. On a rising edge, go applies all previously stored bytes together. A simultaneous write is saved for the next go.'),
      el('p','Inputs stay active until another go. A high enable can repeat a transaction every clock. Read one byte per rising edge while the result is stable.'))
    // The address and enable examples are only for the bundled design.
    if(r.task==='crc32'&&r.in_bytes===2&&r.out_bytes===4&&fabBundled(r)){
      info.push(el('b','Try one byte on CRC32'),
        el('p','Hold rst_n low for two rising edges, then set it high. To send hex 31, write hex 63 to address 0 and 00 to address 1 with we high and go low.'),
        el('p','On the next edge, set we and go high with address 0 and data 00. On the following edge keep go high and set we low. This disables the input after one byte.'),
        el('p','Set we and go low. Read addresses 0 through 3, one per rising edge. Expect B7 EF DC 83, least significant byte first.'))
    }
  }
  return fabFold('Pad map · '+used.length+' of '+r.pads.length+' signal pads used',...info,
    fabTable(['Pad','Use','Signal'],used.map(p=>[p.pad,p.use,p.signal||'-'])))
}
function fabCheckTable(r){
  const rows=r.checks.map(c=>[c.label,c.value===null?'-':fmt(c.value),fabMark(c.ok)])
  for(const n of r.notes||[])if(n.value)rows.push([n.label,fmt(n.value),'Note'])
  return fabTable(['Check','Count','Result'],rows)
}
const fabPins=r=>r.mode==='direct'?'One for each port bit':'Byte bus · '+r.in_bytes+' in, '+r.out_bytes+' out'
const fabSlack=r=>[r.setup_slack_ns,r.hold_slack_ns].some(Number.isFinite)?
  [r.setup_slack_ns,r.hold_slack_ns].map(n=>Number.isFinite(n)?n.toFixed(2):'—').join(' / '):null
function fabAssumptions(r){
  if(!('clock' in r))return []
  const reset=r.reset?r.reset+(r.reset_active_low===true?' · '+say('Active low'):r.reset_active_low===false?' · '+say('Active high'):''):say('None identified')
  const motion=Array.isArray(r.outputs_still)&&Number.isInteger(r.outputs_moved)?
    r.outputs_moved+' / '+(r.outputs_moved+r.outputs_still.length):null
  return [['Design clock',r.clock||say('None identified')],['Registers',r.registers],
    ['Assumed reset',reset],['Output bits that changed',motion],['Clocks checked against generic gates before layout',r.generic_checks],
    ['Clocks checked against routed cells',r.routed_checks]]
}
function fabTimingCoverage(r){
  const review=r.package_review
  if(!review||!Array.isArray(review.unconstrained_endpoints)||!Array.isArray(review.missing_input_delays))return null
  const endpoints=review.unconstrained_endpoints,inputs=review.missing_input_delays
  const details=[el('p','The timing tool counts drivers without extracted values. Review the report before relying on its filters.'),
    fabFacts([['Unannotated drivers',review.unannotated_drivers],['After filtering',review.unannotated_after_filtering]])]
  if(endpoints.length)details.push(fabPath('Unconstrained endpoints',endpoints.join(', ')))
  if(inputs.length)details.push(fabPath('Ports without input delay',inputs.join(', ')))
  if(!endpoints.length&&!inputs.length)return fabFold('Timing coverage',...details)
  return group('fabLimits',el('b','Timing excludes some pads'),
    el('p','The untimed endpoints are inputs, clock, reset or unused pads. Check the names against your pad map.'),
    fabFacts([['Unconstrained endpoints',endpoints.length],['Ports without input delay',inputs.length]]),
    fabFold('Timing coverage',...details))
}
function fabStill(r){
  if(!Array.isArray(r.outputs_still)||!r.outputs_still.length)return ''
  return r.outputs_still.slice(0,20).join(', ')+(r.outputs_still.length>20?' …':'')
}
const fabHasWarnings=r=>!!(r.notes?.some(n=>n.value>0)||Object.keys(r.package_review?.largest_excess||{}).length)
const fabCaution=r=>!!(fabStill(r)||fabHasWarnings(r)||r.package_review?.unconstrained_endpoints?.length||r.package_review?.missing_input_delays?.length)
function fabLimits(r){
  if(!fabHasWarnings(r))return null
  const limits=r.package_review?.largest_excess||{}
  const box=group('fabLimits',el('b','Electrical limits exceeded'),
    el('p','Review the affected pins before using this layout. Meeting the clock period does not clear these warnings.'))
  for(const [key,label,unit] of [['slew','Transition time',' ns'],['fanout','Fanout',''],['cap','Load capacitance',' pF']]){
    const over=limits[key]
    if(!over)continue
    const show=n=>unit?n.toFixed(3)+unit:String(n)
    const line=group('fabLimit',el('b',label),el('code',over.pin),
      el('span',show(over.value)+' / '+show(over.limit)),el('small',over.corners[0]))
    box.append(line)
  }
  if(Object.keys(limits).length)box.append(el('small','Each row shows a pin with the largest excess, the measured value, the limit and one affected corner.'))
  return box
}
const fabKept=id=>'Kept by run '+id
function fabDesign(data){
  const design=el('select'),built=data.options?.checkpoint||''
  design.add(new Option(project?'Choose a passing run':'Source tab',''))
  if(built)design.add(new Option(fabKept(built),built))
  design.value=built
  api('runs',{task}).then(({jobs})=>{
    for(const job of jobs){
      const best=job.records.findLast(r=>['baseline','keep'].includes(r.status))
      if(job.checkpoint!=='Verified'||!best?.passed)continue
      // The design already built is in the list: it only gains its score.
      const label=fabKept(job.id)+' · '+fmt(best.score),known=[...design.options].find(o=>o.value===job.id)
      if(known)known.textContent=label
      else design.add(new Option(label,job.id))
    }
    if(project&&!design.value&&design.options.length>1)design.selectedIndex=1
  }).catch(error=>{design.options[0].textContent=error.message})
  return design
}
const fabForms={
  die(form,data,start){
    const slot=el('select'),clock=el('input')
    for(const [name,s] of Object.entries(data.choices.slots))slot.add(new Option(name.replaceAll('p','.')+' · '+fabSize(s.die_um,'mm')+' · '+s.signal_pads+' signal pads',name))
    slot.value=data.options?.slot||data.choices.slot
    clock.type='number'
    clock.min=1
    clock.max=1000
    clock.step='any'
    clock.required=true
    clock.value=data.options?.clock_ns||data.choices.clock_ns
    const design=fabDesign(data)
    const go=plan=>()=>{if(clock.reportValidity())start({slot:slot.value,clock_ns:clock.valueAsNumber,plan,...(design.value?{checkpoint:design.value}:{})})}
    const buttons=[button('Plan pads',go(true)),button('Build die',go(false),'primary')]
    form.append(fabField('Design',design),fabField('Slot',slot),fabField('Clock period (ns)',clock),...buttons)
    return buttons
  },
  shuttle(form,data,start){
    const pdk=el('select'),tiles=el('select'),top=el('input'),clock=el('input')
    for(const [key,name] of Object.entries(data.choices.processes))pdk.add(new Option(name,key))
    pdk.value=data.options?.pdk||data.choices.pdk
    function sizes(keep){
      const offered=data.choices.tiles[pdk.value]||{}
      tiles.replaceChildren()
      for(const [name,size] of Object.entries(offered))tiles.add(new Option(name+' · '+fabSize(size),name))
      tiles.value=keep in offered?keep:'1x1'
    }
    sizes(data.options?.tiles)
    pdk.onchange=()=>sizes(tiles.value)
    top.placeholder='tt_um_silico_'+task
    top.pattern='tt_um_[a-z0-9_]+'
    top.value=data.options?.top||''
    clock.type='number'
    clock.min=1
    clock.max=1000
    clock.step='any'
    clock.placeholder=data.choices.clock_ns
    clock.value=data.options?.clock_ns||''
    const go=plan=>()=>{
      if(!top.reportValidity()||!clock.reportValidity())return
      start({pdk:pdk.value,tiles:tiles.value,top:top.value.trim(),clock_ns:clock.value===''?null:clock.valueAsNumber,plan})
    }
    const buttons=[button('Write project',go(true)),button('Build tile',go(false),'primary')]
    form.append(fabField('Process',pdk),fabField('Tiles',tiles),fabField('Top module',top),fabField('Clock period (ns)',clock),...buttons)
    form.pick=name=>{tiles.value=name}
    return buttons
  },
  ring(form,data,start){
    const design=fabDesign(data)
    design.required=!!project
    const buttons=[button('Add guard rings',()=>{
      if(design.reportValidity())start(design.value?{checkpoint:design.value}:{})
    },'primary')]
    form.append(fabField('Design',design),...buttons)
    if(project)form.append(el('small','Run a local check first if no passing run is listed.'))
    return buttons
  }
}
const fabResults={
  die(out,r,data){
    const built=fabChecks(r),good=(r.checks||[]).filter(c=>c.ok).length,met=r.passed||!!data?.package_check
    const external=r.clock_reference==='clk_PAD'
    if(r.error)out.append(el('p','The die build did not finish · '+r.error,'verdict caution'))
    else if(!r.checks)out.append(el('p','Pad plan written. No layout was built.','verdict'))
    else if(!external)out.append(el('p','The die clock must start at the external clk_PAD port. Rebuild the die to include the clock pad delay.','verdict caution'))
    else if(r.routed_error)out.append(el('p','The die passed the physical checks. Its routed pin test failed.','verdict caution'))
    else out.append(el('p',(met?'Die wrapper and physical checks passed · ':'Die checks failed · ')+good+' of '+r.checks.length+' checks pass · '+fabTime(r.duration_s),'verdict '+(r.passed&&!fabCaution(r)?'ok':'caution')))
    if(r.wrapper_checks)out.append(el('p','The wrapper test compares the pins with the same circuit. Run a separate testbench to check the circuit against its specification.'))
    if(built&&external)out.append(el('p','Timing includes the clock pad delay at clk_PAD. Input and output delays and loads come from the template. Check them against the external interface.'))
    if(built&&external&&!fabHasWarnings(r)&&r.setup_slack_ns<0&&r.checks.every(c=>c.ok||c.metric==='timing__setup_vio__count'))
      out.append(el('p','Only setup timing fails, by '+(-r.setup_slack_ns).toFixed(2)+' ns at a '+fmt(r.clock_ns)+' ns clock. Every other check passes.','caution'))
    out.append(fabFacts([['Design',data?.options?.checkpoint?fabKept(data.options.checkpoint):'Source tab'],['Process',fabProcess[r.process]||r.process],['Die',fabSize(r.die_um,'mm')+' · slot '+r.slot.replaceAll('p','.')],['Pads',fabPins(r)],
      ...fabAssumptions(r),['Wrapper simulation',r.wrapper_checks+' clocks match'],['Cells',r.cells],['Pad cells',r.pad_cells],
      ['Core use',r.core_utilization===null||r.core_utilization===undefined?null:(r.core_utilization*100).toFixed(0)+'%'],
      ['Setup / hold slack (ns)',external?fabSlack(r):null],['Clock (ns)',r.clock_ns]]))
    return built
  },
  shuttle(out,r,data,form,start){
    const built=fabChecks(r),marks=[...(r.checks||[]),...(r.precheck||[])],good=marks.filter(c=>c.ok).length,met=r.passed||!!data?.package_check
    if(r.needs){
      out.append(el('p','The design does not fit · it needs '+(r.needs*100).toFixed(0)+'% of the room in '+r.tiles+' tiles','verdict caution'))
      const next=r.larger[0]
      if(next)out.append(row(el('span','Larger tiles on this process: '+r.larger.join(', ')+'.'),button('Build with '+next,()=>{form.pick(next);start({pdk:data.options.pdk,tiles:next,top:data.options.top,clock_ns:data.options.clock_ns,plan:false})})))
      else out.append(el('p','There is no larger tile on this process.'))
    }else if(r.error)out.append(el('p','The tile build did not finish · '+r.error,'verdict caution'))
    else if(!r.checks)out.append(el('p',r.replay_passed?'Project written. The tile was not built.':'Project written, but its replay test fails.','verdict'+(r.replay_passed?'':' caution')))
    else if(r.routed_error)out.append(el('p','The tile passed the physical checks. Its routed pin test failed.','verdict caution'))
    else out.append(el('p',(met?'Tile wrapper and physical checks passed · ':'Tile checks failed · ')+good+' of '+marks.length+' checks pass · '+fabTime(r.duration_s),'verdict '+(r.passed&&!fabCaution(r)?'ok':'caution')))
    if(r.wrapper_checks)out.append(el('p','The wrapper test compares the pins with the same circuit. Run a separate testbench to check the circuit against its specification.'))
    if(built&&r.checks.some(c=>!c.ok&&c.metric==='timing__setup_vio__count'))out.append(el('p','Setup timing fails at a '+fmt(r.clock_ns)+' ns clock. Try a longer clock period.','caution'))
    if(!r.replay_passed)out.append(el('p','The replay test in the project fails. See test.txt beside the log.','caution'))
    const [w,h]=r.tile_um
    out.append(fabFacts([['Top module',r.top],['Process',fabProcess[r.process]||r.process],['Tile',r.tiles+' · '+fabSize([w,h])],['Pins',fabPins(r)],
      ...fabAssumptions(r),['Wrapper simulation',r.wrapper_checks+' clocks match'],['Replay test',r.replay_vectors+' clocks · '+(r.replay_passed?'passes':'fails')],['Cells',r.cells],
      ['Tile use',r.utilization===null||r.utilization===undefined?null:(r.utilization*100).toFixed(0)+'%'],
      ['Setup / hold slack (ns)',fabSlack(r)],['Clock (ns)',r.clock_ns]]))
    return built
  },
  ring(out,r){
    if(r.error)out.append(el('p','The ring step did not finish · '+r.error,'verdict caution'))
    else out.append(el('p',(r.passed?'The ringed layout passes':'The ringed layout fails')+' · '+fabTime(r.duration_s),'verdict '+(r.passed?'ok':'caution')))
    for(const ring of r.rings||[]){
      const [x1,y1,x2,y2]=ring.box_um
      out.append(el('p','Ring around the '+ring.around+' devices · '+fmt(x2-x1)+' × '+fmt(y2-y1)+' µm · '+ring.contacts+' contacts · tied to '+ring.net+' in '+ring.straps+' places'))
    }
    return false
  }
}
function fabDone(out,kind,data,form,start){
  const r=data.result
  if(kind==='ring')out.append(el('p',[project,data.options?.checkpoint?fabKept(data.options.checkpoint):'Source tab'].filter(Boolean).join(' · ')))
  if(data.outdated){
    out.append(el('p',data.problem,'verdict caution'))
    return
  }
  const unconfirmed=fabUnconfirmed(data)
  if(unconfirmed)out.append(unconfirmed)
  if(data.digest)out.append(fabPath('Source SHA-256',data.digest))
  const built=fabResults[kind](out,r,data,form,start)
  if(r.routed_error)out.append(group('verdict caution',el('b','Routed pin simulation failed'),
    el('p',r.routed_error),el('p','Check routed.txt and the build log. A clean layout alone does not confirm the pin comparison.')))
  if(r.routed_checks)out.append(el('small','The routed pin simulation uses functional models. Timing comes from a separate analysis.'))
  const limits=built&&fabLimits(r)
  if(limits)out.append(limits)
  const coverage=built&&fabTimingCoverage(r)
  if(coverage)out.append(coverage)
  const still=fabStill(r)
  if(still)out.append(group('verdict caution',el('b','No change observed on some output pins'),el('code',still),
    el('p','Routing is unconfirmed for these bits. Check the reset and drive both levels if the output can change.')))
  if(r.image_id)out.append(fabPath('Tool image ID',r.image_id))
  if(data.image&&!unconfirmed)out.append(preview(data.image,fabNames[kind]+' layout of '+r.task))
  // The frame is not ours: say whose it is and why its marks are there.
  if(data.image&&!unconfirmed&&kind==='die')out.append(el('small','The pad ring around the design comes from the open wafer.space template. The QR code and the numbers in the corner identify the die on the shared wafer, so they stay. The design is the block in the middle.','fabNote'))
  if(kind==='ring'&&r.rings?.length){
    const count=found=>Object.values(found).reduce((a,b)=>a+b,0)
    out.append(fabTable(['','Bare','Ringed'],[
      ['Size',fabSize(r.size_um_before),fabSize(r.size_um)],
      ['Design rule violations',count(r.rules_before),[String(count(r.rules)),count(r.rules)?'caution':'ok']],
      ['Extracted capacitance (fF)',fmt(r.capacitance_ff_before),fmt(r.capacitance_ff)],
      ['Layout against schematic','',r.lvs_match?['Match','ok']:['Fail','caution']]]))
    for(const [title,found] of [['The bare layout breaks',r.rules_before],['The ringed layout breaks',r.rules]]){
      if(Object.keys(found).length)out.append(fabFold(title+' · '+count(found),fabTable(['Rule','Count'],Object.entries(found).map(([rule,n])=>[rule,n]))))
    }
  }
  if(built)out.append(fabCheckTable(r))
  if(r.precheck?.length)out.append(fabFold('Tiny Tapeout precheck · '+r.precheck.filter(c=>c.ok).length+' of '+r.precheck.length+' pass',fabTable(['Check','Result'],r.precheck.map(c=>[c.name,fabMark(c.ok)]))))
  else if(built&&'precheck_passed' in r)out.append(el('p',"Tiny Tapeout's precheck did not report. See precheck/log.txt beside the log.",'caution'))
  if(kind==='shuttle'&&r.mode==='bus'&&r.project&&r.bus_guide!==1)
    out.append(el('p','This project has older bus instructions. Follow the pad map below to avoid repeating an input. Rebuild to update the project guide.','verdict caution'))
  if(r.pads)out.append(fabPads(r))
  if(data.advice&&!unconfirmed)out.append(el('p',data.advice))
  if(data.package&&!unconfirmed)out.append(fabPath('Checked package',data.package))
  const evidence=fabEvidence(kind,data)
  if(evidence)out.append(evidence)
  if(r.gds&&!unconfirmed)out.append(fabPath('Layout file',r.gds))
  if(r.project&&!unconfirmed)out.append(fabPath('Project folder',r.project))
  if(r.log)out.append(fabPath('Log',r.log))
}
function fabSection(box,kind,stamp,refreshOthers){
  const design=task,form=row(),out=group('fabResult')
  const head=el('header')
  head.append(el('h2',fabNames[kind]))
  box.append(head,el('p',fabAbout[kind]),form,out)
  let buttons=[],timer=0,made=false,running=false
  const alive=()=>stamp===revision
  const lock=on=>buttons.forEach(b=>{b.disabled=on})
  const later=ms=>{
    clearTimeout(timer)
    timer=setTimeout(()=>{if(alive())call('fab-status')},ms)
  }
  async function call(op,extra={}){
    try{
      const data=await api(op,{kind,task:design,...extra})
      if(alive())show(data)
      return true
    }catch(error){
      if(!alive())return false
      lock(false)
      out.replaceChildren(el('p',error.message,'caution'),button('Check again',()=>call('fab-status')))
      return false
    }
  }
  async function start(options){
    lock(true)
    if(await call('fab-start',{options}))refreshOthers()
  }
  function show(data){
    clearTimeout(timer)
    if(!data.choices.ready){
      form.replaceChildren()
      made=false
      const line=detail('From a terminal',data.choices.setup),name=data.choices.package,progress=group('fabInstall')
      let meter
      // The package installs here, with the same bar as in Tools, and the form appears when it is ready.
      const watch=async()=>{
        clearTimeout(timer)
        if(!alive())return
        let found
        try{found=await api('packages')}catch(error){timer=setTimeout(watch,3000);return}
        if(!alive())return
        const p=found.packages.find(p=>p.key===name)
        if(p?.installed)return call('fab-status')
        if(p?.job?.state==='running'){
          const parts=p.job.progress
          meter=meter||workMeter()
          meter.show({seconds:p.job.seconds,log:p.job.log,stages:parts?[{label:'Parts ready',done:parts.done,total:parts.total,finished:false}]:[]})
          install.disabled=true
          progress.replaceChildren(meter)
          timer=setTimeout(watch,1500)
        }else{
          install.disabled=false
          progress.replaceChildren(...(p?.job&&['failed','interrupted'].includes(p.job.state)?[el('p','The installation did not finish. Its messages are in Tools, under Packages.','caution')]:found.docker?[]:[el('p','Docker is not running, so its packages cannot be read or installed.','caution')]))
        }
      }
      const install=button('Install it now',async()=>{
        install.disabled=true
        try{await api('package-install',{name});watch()}
        catch(error){install.disabled=false;progress.replaceChildren(el('p',error.message,'caution'))}
      },'primary')
      out.replaceChildren(el('p','This step needs one more package. It is a separate download, so that Silicø stays small.','caution'),
        row(install,button('Open Tools',()=>visit('Tools')),button('Check again',()=>call('fab-status'))),progress,line)
      if(name)watch()
      else install.hidden=true
      return
    }
    if(!made){
      made=true
      form.replaceChildren()
      buttons=fabForms[kind](form,data,start)
    }
    lock(data.busy)
    out.replaceChildren()
    // The other sections wait for this one, so tell them as soon as it ends.
    if(running&&data.state!=='running')refreshOthers()
    running=data.state==='running'
    if(running){
      const meter=workMeter(data.options?.only_plan?fabPlanning[kind]:fabDoing[kind])
      meter.show({seconds:data.seconds,typical:data.options?.only_plan?null:data.typical,log:data.log,
        stages:data.steps?[{label:data.step||'Running the tools',finished:false,done:data.steps,total:data.expected}]:[]})
      out.append(group('workCard',meter,el('small','You can leave this page. The step goes on.')))
      const halt=button('Stop',async()=>{
        if(!confirm('Stop this step? Its progress is lost.'))return
        halt.disabled=true
        if(await call('fab-stop'))refreshOthers()
      })
      out.append(halt)
      later(3000)
      return
    }
    if(data.busy){
      const other=data.active
      out.append(el('p',other?.task===design?'Waiting for '+fabNames[other.kind].toLowerCase()+' above or below to finish.':'A fabrication step is running for '+(other?other.task.toUpperCase():'another design')+'. Wait for it to finish.'))
      later(4000)
    }
    if(data.state==='done')fabDone(out,kind,data,form,start)
    else if(data.state==='failed')out.append(el('p','The step did not finish · '+data.error,'verdict caution'))
    else if(data.state==='stopped')out.append(el('p','Stopped before it finished.','caution'))
    else if(data.state==='interrupted')out.append(el('p','Studio closed while this step ran. Run it again.','caution'),...(data.log?[el('pre',data.log)]:[]))
  }
  call('fab-status')
  return ()=>call('fab-status')
}
function fabPanel(c){
  const stamp=revision,kinds=(state.tasks[task]?.fab||[]).filter(kind=>!project||kind==='ring')
  c.append(el('p','Take '+task.toUpperCase()+' toward a real chip. Each step runs local tools and sends nothing anywhere. One step runs at a time.'),
    el('p',project?'Choose a passing run from this project.':'For a die or guard rings, choose the source or a passing run under Design.'))
  const refresh=[]
  kinds.forEach((kind,i)=>{
    const box=group('fab')
    c.append(box)
    refresh.push(fabSection(box,kind,stamp,()=>refresh.forEach((again,j)=>{if(j!==i)again()})))
  })
  const routes=group('fab fabRouteBox')
  routes.append(fabRoutes(state.tasks[task]?.pdk))
  c.append(routes)
}
