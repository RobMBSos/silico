// Any SPICE netlist as a picture. aispice places the parts from the netlist itself: no model, no fixed drawing.
// What a drawing leaves out or renames, in words. The tool draws a ground symbol for one net only.
function drawingNote(d){
  return [d.ground?'Each ground symbol is the net '+d.ground+'.':'',
    d.hidden?'The body or substrate pin of a resistor or a bipolar transistor is not drawn.':''].filter(Boolean).join(' ')
}
async function drawNetlist(args,title){
  const drawings=await api('draw',args),items=[]
  for(const d of drawings){
    const picture=el('img','','netlistDrawing'),url=URL.createObjectURL(new Blob([d.svg],{type:'image/svg+xml'}))
    picture.src=url
    picture.alt='Schematic of '+d.name
    picture.onload=()=>URL.revokeObjectURL(url)
    items.push(el('h3',d.name),picture)
    if(d.text)items.push(el('small',d.text+' calls to other subcircuits stay on the sheet as text lines.'))
    if(drawingNote(d))items.push(el('small',drawingNote(d)))
    items.push(button('Save as SVG',()=>saveFile(d.svg,d.name.replace(/\W+/g,'-')+'.svg','image/svg+xml'),'link'))
  }
  modal(title,el('p','Drawn from the netlist by aispice. It places the parts automatically, so the picture can look untidy. The wiring is the netlist as written and no model is involved.'),...items)
}
function drawButton(args,title){
  const draw=button(state.drawing?'Draw schematic':'Draw schematic · needs a package',async()=>{
    // Say what is missing and open the place that installs it, before anything fails.
    if(!state.drawing)return modal('Schematics need one more package',el('p','The drawing tool is a separate download, so that Silicø stays small for those who do not use it.'),
      button('Open Tools',()=>{$('modal').close();visit('Tools')},'primary'))
    draw.disabled=true
    try{await drawNetlist(args(),title)}finally{draw.disabled=false}
  })
  draw.title=state.drawing?'Draw this netlist as a schematic':'Needs the package Drawing and 3D viewers, under Tools'
  return draw
}
const drawsAsCircuit=name=>['analog','rf'].includes(state.tasks?.[name]?.domain)

// Diagram questions are independent of design runs. Keep drafts and answers in this tab.
const partSessions=new Map()
function partQuestion(facts,suggestion,identity,draftCheck){
  const key=JSON.stringify([draftScope(project),blockId,identity,facts.part])
  const session=partSessions.get(key)||{text:'',provider:$('content').querySelector('[data-role=model]')?.value||designProvider()}
  partSessions.set(key,session)
  function compose(){
    const question=el('textarea'),provider=el('select'),prior=el('input')
    question.ariaLabel='Question about '+facts.part
    question.rows=3
    question.maxLength=2000
    question.value=session.text
    question.placeholder='What would you like to understand?'
    question.oninput=()=>{session.text=question.value}
    const prompts=row(...[suggestion,'How does this part affect the rest of the design?','What should I test first, and why?'].map(text=>button(text,()=>{
      session.text=question.value=text
      question.focus()
    },'link')))
    provider.ariaLabel='Answer provider'
    for(const n of ['codex','claude','antigravity'])provider.add(new Option(names[n],n))
    if(names[session.provider]&&!session.provider.startsWith('local-'))provider.value=session.provider
    provider.onchange=()=>{session.provider=provider.value}
    const include=el('label')
    prior.type='checkbox'
    prior.checked=true
    include.append(prior,' Include the last question and answer')
    const review=button('Review question',async()=>{
      if(!question.value.trim())return question.focus()
      const stamp=revision
      // What the test covers goes along, so the answer does not call a tested condition untested.
      const {test,...shown}=facts
      if(test)shown.conditions=await api('read',{task:test,name:'spec.md'})
      if(stamp!==revision)return
      const args={name:provider.value,question:question.value.trim(),config:configFor(provider.value),timeout:preferences.timeout,
        diagram:{...shown,...(prior.checked&&session.last?{previous:session.last}:{})}}
      const ready=await reviewAccounts({agents:args.name},()=>api('part-review',args))
      if(!ready||stamp!==revision)return
      const feedback=activityBox()
      feedback.update('Waiting for approval','One model call. No design edits or simulations.',false)
      const send=button('Send question',async()=>{
        send.disabled=true
        session.busy=true
        feedback.update('Asking '+names[args.name]+'…','You can close this window and return to the same part in this tab.')
        try{
          const reply=await api('part-ask',{...args,token:ready.review.token,accounts:accountMap(ready.entries)})
          session.last={question:args.question,...reply}
          session.text=''
          if(send.isConnected&&$('modal').open&&stamp===revision)answer()
        }catch(error){
          if(send.isConnected){feedback.update('Could not get an answer',error.message,false);send.disabled=false}
        }finally{session.busy=false}
      },'primary')
      modal('Review question',el('p',accountText(ready.entries[0],args.config)+' · '+timeoutNames[args.timeout]),
        el('h3',facts.part),el('p',args.question,'briefText'),
        el('p','Only the part, its measurements, its limits, the description of its test, your question and any included exchange go to the provider. This uses your account quota.'),
        detail('Full message',ready.review.prompt),button('Edit question',compose,'link'),group('approvalBar',feedback,send))
    },'primary')
    modal('Ask about '+facts.part,el('small',facts.design),group('partPrompts',prompts),question,
      ...(session.last?[include]:[]),row(provider,review),el('p','Review the exact message first. No project files are attached.'))
    question.focus()
  }
  function answer(){
    const last=session.last
    modal(facts.part,el('small',facts.design),el('h3',last.question),el('p',last.answer,'briefText'),
      el('h3','How to check it'),el('p',last.check,'briefText'),
      row(button('Ask a follow-up',compose,'primary'),...(draftCheck?[button('Draft this check',()=>{
        $('modal').close()
        draftCheck(facts.part,last.check)
      })]:[])),
      el('p','This answer stays in memory until you reload or close the tab. The suggested check has not run.'))
  }
  const open=button('Ask about this part',()=>{
    if(session.busy)return modal(facts.part,el('p','Waiting for the answer. Reopen this part in a moment.'))
    if(session.last&&!session.text)answer()
    else compose()
  },'partAsk')
  open.ariaLabel='Ask about '+facts.part
  return open
}

const transistorNotes={
  xm1:'VIN+ controls this side of the input pair. More current here drives the mirror reference and tends to pull the output up.',
  xm2:'VIN− controls this side of the input pair. More current here tends to pull VOUT down.',
  xm3:'Its gate and drain share N1. The input branch current sets the gate voltage for both PMOS devices.',
  xm4:'This PMOS copies current from the reference branch into VOUT. Its current competes with the current through XM2.',
  xmt:'This device draws the current shared by the two input transistors. Its gate bias comes from XMB.',
  xmb:'Its gate and drain are connected. The bias current sets a voltage that also drives XMT.'
}
function inspectTransistor(key,device,id){
  const part=key.toUpperCase()+' · '+otaRoles[key]
  const facts={part,design:'SKY130 differential OTA · '+(id?'saved build':'starting design'),role:transistorNotes[key],
    values:{width_um:device.width,length_um:device.length},connections:Object.fromEntries(['drain','gate','source','body'].map((k,i)=>[k,device.nets[i]]))}
  return partQuestion(facts,'How does the width-to-length ratio affect this transistor?', ['ota',id,device])
}

function vcoParts(values,study){
  const estimate=study?.estimate
  const tuning=study?(estimate==null?'The target falls outside the saved tuning sweep.':
    'The sweep suggests about '+estimate.toFixed(4)+' V for '+values.target+' GHz by interpolation.'):'The test sweeps control voltage from 0 to 1.2 V.'
  return [
    {name:'Tuning varactor',value:'VCTRL · 0–1.2 V',zones:[[272,69,216,118]],
      role:'The control voltage changes the capacitance seen by the resonator. That moves the oscillation frequency.',
      check:tuning,question:'How do I estimate tuning sensitivity from this sweep?'},
    {name:'Tank capacitors',inputs:['cap'],value:values.cap+' fF per side',zones:[[54,175,129,108],[577,175,129,108]],
      role:'These fixed capacitors set the coarse tuning range with the inductors. More capacitance generally lowers the frequency.',
      check:'Change tank C while keeping tail current fixed. Compare the minimum and maximum frequencies.',question:'What happens if I increase the fixed capacitance by 5%?'},
    {name:'Inductors and loss',value:values.target>7.5?'0.65 nH and 3 Ω per branch':'1 nH and 3 Ω per branch',zones:[[133,47,105,95],[522,47,105,95]],
      role:'Energy moves between the inductors and capacitors. The series resistance dissipates some energy on every cycle.',
      check:'This template fixes both values. A loss sweep would need a different test.',question:'How does series resistance affect the energy needed to sustain oscillation?'},
    {name:'Cross-coupled pair',value:values.target>7.5?'X1 and X2 · 24 / 0.13 µm':'X1 and X2 · 32 / 0.13 µm',zones:[[142,192,476,106],[40,326,247,42]],
      role:'Each output drives the opposite transistor. This feedback can replace energy lost in the resonator and sustain the differential waveform.',
      check:'A current pulse starts this test. A stable waveform here does not establish unassisted startup.',question:'Why does cross-coupling help the oscillator sustain a waveform?'},
    {name:'Tail current source',inputs:['tail'],value:values.tail+' mA · ideal source',zones:[[314,313,196,91]],
      role:'The two transistors share this bias current. Changing it can affect output swing and current consumption.',
      check:'Hold tank C fixed and compare swing at the same control voltage.',question:'How can I check whether more bias current improves the output swing?'},
    {name:'Differential outputs',value:'OUT+ and OUT−',zones:[[37,119,94,54],[629,119,94,54]],
      role:'The waveform is the difference between the two output voltages. Rising zero crossings of this difference give the frequency.',
      check:study?.rows?.[study.nearest]?'At the nearest sampled point, '+study.rows[study.nearest][0]+' V control, the swing is '+study.rows[study.nearest][2].toFixed(3)+' Vpp.':'Inspect the differential waveform after running a sweep.',question:'How are frequency and swing measured from the differential waveform?'},
    {name:'Supply rail',value:'VDD · 0.9 V',zones:[[197,4,366,41]],
      role:'Both resonator branches draw energy from this rail through the inductors. The bias current flows through the pair to the tail source.',
      check:'This sweep uses a fixed supply. Supply sensitivity remains untested.',question:'Which measurements would show how sensitive this circuit is to supply voltage?'}
  ]
}

// One drawn circuit with selectable parts. `kind` names the drawing in labels and in the remembered selection.
// The inputs a drawn part owns, as fields, and a button that tests the edited circuit against this one.
function partAdjust(part,values,ranges,adjust,whole=[]){
  const rows=(part.inputs||[]).map(k=>ranges.find(r=>r[0]===k)).filter(Boolean)
  if(!rows.length)return null
  const form=group('partAdjust'),fields={}
  for(const [key,title,,lo,hi] of rows){
    const input=el('input')
    input.type='number'
    input.min=lo
    input.max=hi
    input.step=whole.includes(key)?'1':'any'
    input.value=values[key]
    input.required=true
    const label=el('label',title)
    label.append(el('small',lo+'–'+hi),input)
    form.append(label)
    fields[key]=input
  }
  const run=button('Simulate this change',async()=>{
    const edited={...values}
    for(const [k,input] of Object.entries(fields)){
      if(!input.reportValidity())return
      edited[k]=input.valueAsNumber
    }
    if(Object.keys(fields).every(k=>edited[k]===values[k]))throw Error('Change the value first.')
    run.disabled=true
    try{await adjust(edited)}finally{run.disabled=false}
  })
  form.append(run,el('small','Tests this option and the edited one with the same local test. No model call.'))
  return form
}
function partSheet(svg,node,parts,{kind,design,scope,values,report,index,view,draftCheck,adjust}){
  const opt=report?.options[index],marks=[]
  const menu=el('select'),info=group('partDetail'),slot=kind.toLowerCase()+'Part'
  menu.ariaLabel='Explore '+kind+' components'
  info.setAttribute('aria-live','polite')
  function choose(i){
    const part=parts[i]
    if(view)view[slot]=i
    menu.selectedIndex=i
    marks.forEach((g,j)=>g.setAttribute('aria-pressed',String(j===i)))
    const facts={part:part.name,design,role:part.role,values:{...values,component:part.value,scope},
      status:opt?.result||opt?.test?'Saved simulation':'No simulation included',measurements:opt?.test,...testedWith(report,index)}
    const change=adjust?partAdjust(part,values,state.assistant_params?.[report.bench]||[],adjust,state.whole?.[report.bench]):null
    info.replaceChildren(el('strong',part.value),el('p',part.role),el('small',part.check),...(change?[change]:[]),
      partQuestion(facts,part.question,[report?.id,index,i,values],draftCheck))
  }
  for(const [i,part] of parts.entries()){
    menu.add(new Option(part.name,String(i)))
    const mark=node('g',{class:'partMark',role:'button',tabindex:'0','aria-label':part.name})
    mark.append(node('title',{},part.name))
    for(const [x,y,width,height] of part.zones)mark.append(node('rect',{x,y,width,height,rx:9}))
    mark.onclick=()=>choose(i)
    mark.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();choose(i)}}
    marks.push(mark)
    svg.append(mark)
  }
  menu.onchange=()=>choose(menu.selectedIndex)
  const cycle=(label,direction)=>{
    const step=button(direction<0?'‹':'›',()=>choose((menu.selectedIndex+direction+parts.length)%parts.length))
    step.ariaLabel=label
    return step
  }
  choose(Math.min(view?.[slot]??0,parts.length-1))
  return group('partCanvas',group('assistSheet',svg),group('partGuide',el('small',adjust?'Select a part to read it or change it':'Select a circuit part'),row(cycle('Previous part',-1),menu,cycle('Next part',1)),info))
}

function vcoInspector(svg,node,values,report,index,view,draftCheck,adjust){
  return partSheet(svg,node,vcoParts(values,report?.options[index]?.result),{kind:'VCO',
    design:report?'LC VCO · Option '+optionLetter(index):'LC VCO · starting example',
    scope:'IHP SG13G2 at TT, 27 °C, VDD 0.9 V, pulsed startup, '+(values.target>7.5?0.65:1)+' nH and 3 ohms per branch, ideal tail source. Tank C in fF per side, tail current in mA, target in GHz.',
    values,report,index,view,draftCheck,adjust})
}

const mosFingers=(w,high)=>Math.max(1,Math.round(w/(high?4:5)))
const short3=v=>Number(v.toPrecision(3))
const dcBlock='The RF port sits at 0 V. This capacitor passes the signal and keeps the gate bias out of the source.'
const mirrorRole='XRB sets a reference current through XMB. XM1 copies it, scaled by the width ratio. The large resistor XRG keeps the RF signal out of the bias.'
const mirrorCheck='A longer XRB means less current and less power. Power is measured at the worst corner.'
const coilCheck='The testbench gives every inductor a quality factor of 10 at 5.8 GHz. A real spiral may differ.'
const railPart={name:'Supply rail',value:'VDD · 1.2 V',zones:[[286,6,180,30]],
  role:'Both branches draw from this rail. Power is the supply voltage times the total current.',
  check:'The limit applies to the highest power over five process and temperature corners.',question:'Which corner draws the most current, and why?'}

function cascodePart(values,high){
  return {name:'Cascode transistor',inputs:['cascode_w'],value:'XM2 · '+values.cascode_w+' / 0.13 µm · '+mosFingers(values.cascode_w,high)+' fingers',zones:[[424,134,224,60]],
      role:'The cascode holds the drain of XM1 still. That isolates the input from the output, which helps stability and gain.',
      check:'Stability is measured as mu from 0.1 to 20 GHz. Compare mu after a width change.',question:'What does the cascode width change?'}
}

function lnaParts(values,high){
  return [
    {name:'Input DC block',value:high?'XCin · 2 × 45 µm MIM · about 6.08 pF':'XCin · MIM',zones:[[60,208,126,62]],role:dcBlock,
      check:high?'The two capacitors pass the signal to the gate inductor.':'Check the input match with the capacitor in the circuit.',question:'How does the input capacitor affect the match in this band?'},
    {name:'Gate inductor',inputs:['gate'],value:'XLg · '+values.gate+' nH',zones:[[196,226,110,78]],
      role:'With the source inductor it tunes out the gate capacitance of XM1, so the input looks like 50 Ω in this band.',
      check:'Change XLg alone and compare S11. Its series loss adds noise directly at the input.',question:'How do XLg and XLs set the input match together?'},
    {name:'Input transistor',inputs:['input_w'],value:'XM1 · '+values.input_w+' / 0.13 µm · '+mosFingers(values.input_w,high)+' fingers',zones:[[424,222,224,58]],
      role:'This device turns the input voltage into signal current. Its width and bias current set gain, noise and the gate capacitance the input match must tune out.',
      check:'XM1 copies the bias branch, so a wider device also draws more current. Compare gain and power together.',question:'How does the width of XM1 trade gain, noise and power?'},
    {name:'Source inductor',inputs:['source'],value:'XLs · '+values.source+' nH',zones:[[436,284,150,92]],
      role:'Feedback through this inductor gives the input a real 50 Ω part without a noisy resistor. More inductance helps the match and lowers gain.',
      check:'Change XLs alone and compare S11 with S21.',question:'Why does source degeneration create a resistive input?'},
    cascodePart(values,high),
    {name:'Drain inductor',inputs:['drain'],value:'XLd · '+values.drain+' nH',zones:[[436,44,150,58]],
      role:'The load resonates with the capacitance at the drain near the carrier. Its loss sets the load resistance, and so the gain.',
      check:high?'The assumed coil Q peaks near 10 at 10 GHz.':coilCheck,question:'How does the quality factor of the load limit the gain?'},
    {name:'Output capacitor',inputs:['out_c'],value:'XCo · '+values.out_c+' µm MIM · about '+short3(values.out_c**2*1.5)+' fF',zones:[[600,44,150,96]],
      role:'This capacitor blocks DC and, with XLd, transforms the drain impedance down to the 50 Ω output.',
      check:'Change XCo alone and compare S22 with S21.',question:'How do XLd and XCo set the output match?'},
    {name:'Bias network',inputs:['bias_l'],value:'XRB · '+values.bias_l+' µm · about '+short3(values.bias_l*.52)+' kΩ',zones:[[200,44,110,172],[310,88,72,46]],
      role:mirrorRole,check:mirrorCheck,question:'How do I lower the supply power without losing too much gain?'},
    railPart
  ]
}

function paParts(values,high){
  return [
    {name:'Input DC block',inputs:['in_c'],value:'XCin · 2 × '+values.in_c+' µm MIM · about '+short3(values.in_c**2*.003)+' pF',zones:[[60,208,144,86]],role:dcBlock,
      check:'Its size changes the input match together with XLg. Compare S11 after a change.',question:'How does the input capacitor affect the match in this band?'},
    {name:'Gate inductor',inputs:['gate'],value:'XLg · '+values.gate+' nH',zones:[[206,226,100,78]],
      role:'It tunes out part of the gate capacitance of XM1, so more of the input power reaches the gate.',
      check:'Change XLg alone and compare S11 with output power.',question:'How do I match the input of a class AB stage?'},
    {name:'Power transistor',inputs:['width'],value:'XM1 · '+values.width+' / 0.13 µm · '+mosFingers(values.width,high)+' fingers',zones:[[424,222,224,72]],
      role:'This device turns the input signal into current in the load. Its width and bias set the output power, the gain and the supply current.',
      check:'XM1 copies the bias branch, so a wider device also draws more current. Compare output power with supply power.',question:'How does the width of XM1 trade output power against efficiency?'},
    {name:'Drain inductor',inputs:['drain'],value:'XLd · '+values.drain+' nH',zones:[[436,44,150,58]],
      role:'It feeds the supply current to the stage and resonates with the capacitance at the drain near the carrier.',
      check:high?'The assumed coil Q peaks near 10 at 10 GHz.':coilCheck,question:'How does the drain inductor shape the output swing?'},
    {name:'Output capacitor',inputs:['out_c'],value:'XCo · '+values.out_c+' µm MIM · about '+short3(values.out_c**2*1.5)+' fF',zones:[[600,84,150,90]],
      role:'This capacitor blocks DC and, with XLd, sets the load that XM1 sees. That load decides the output power and the efficiency.',
      check:'Change XCo alone and compare output power, efficiency and the second harmonic.',question:'What load does this stage need for the best efficiency?'},
    {name:'Bias network',inputs:['bias_l'],value:'XRB · '+values.bias_l+' µm · about '+short3(values.bias_l*(high?1.4:.52))+' kΩ',zones:[[200,44,110,172],[310,88,72,46]],
      role:mirrorRole,check:mirrorCheck,question:'How do I bias this stage deeper into class AB?'},
    railPart
  ]
}

function spdtParts(values){
  return [
    {name:'Antenna port',value:'ANT · 50 Ω',zones:[[346,26,68,138]],
      role:'The antenna joins both paths here. Only one path is on at a time.',
      check:'Loss and match are measured in both states, at the worst of five corners.',question:'Why does the path that is off still load the antenna?'},
    {name:'TX series switch',inputs:['series'],value:'XM1 · '+values.series+' / 0.13 µm',zones:[[226,118,128,92]],
      role:'When VTX is high this device connects the transmitter to the antenna. A wider device has less resistance when on and more capacitance when off.',
      check:'Widen it and compare insertion loss with isolation.',question:'How does the series width trade loss against isolation?'},
    {name:'RX series switch',inputs:['series'],value:'XM3 · '+values.series+' / 0.13 µm',zones:[[406,118,128,92]],
      role:'When VRX is high this device connects the antenna to the receiver. It has the same width as XM1.',
      check:'Both series devices change together in this template.',question:'Should the two paths use different widths?'},
    {name:'TX shunt switch',inputs:['shunt'],value:'XM2 · '+values.shunt+' / 0.13 µm',zones:[[166,214,186,112]],
      role:'When the receive path is on, this device shorts the transmit side to ground. That improves isolation.',
      check:'A wider shunt device isolates better and adds capacitance to its path when it is off.',question:'How does the shunt width affect isolation?'},
    {name:'RX shunt switch',inputs:['shunt'],value:'XM4 · '+values.shunt+' / 0.13 µm',zones:[[408,214,186,112]],
      role:'When the transmit path is on, this device shorts the receive side to ground and protects the receiver input.',
      check:'It has the same width as XM2 in this template.',question:'How much isolation does the receiver need here?'},
    {name:'Gate resistors',inputs:['gate_r'],value:'XR1 to XR4 · '+values.gate_r+' µm · about '+short3(values.gate_r*2.8)+' kΩ',zones:[[262,24,90,90],[442,24,90,90],[52,214,112,60],[596,214,112,60],[270,354,220,26]],
      role:'Each gate is driven through a resistor. It lets the gate follow the RF signal, so less signal leaks away through the gate.',
      check:'A longer resistor can lower the loss a little. Switching speed is not measured here.',question:'Why does a larger gate resistor reduce insertion loss?'},
    {name:'TX and RX ports',value:'TX and RX · 50 Ω',zones:[[70,112,84,52],[606,112,84,52]],
      role:'The transmitter and the receiver connect here. Both ports sit at 0 V DC.',
      check:'Return loss is measured at both ends of the path that is on.',question:'What limits the return loss of this switch?'}
  ]
}

// What the fixed RF drawings are called, what they assume and which parts they offer.
const rfParts={
  lna:{parts:lnaParts,kind:'LNA',title:'Cascode LNA'},
  pa:{parts:paParts,kind:'PA',title:'Class AB PA'},
  spdt:{parts:spdtParts,kind:'switch',title:'Series-shunt SPDT'}
}
const tenGHzScope={
  lna:'IHP SG13G2, VDD 1.2 V, cascode LNA with inductive source degeneration. Worst case over five process and temperature corners, 9.925 to 10.075 GHz. Each inductor assumes a peak Q near 10. Inductances in nH, widths and lengths in µm.',
  pa:'IHP SG13G2, VDD 1.2 V, cascode class AB power amplifier. Worst case over five process and temperature corners at 10 GHz with -10 dBm input. Each inductor assumes a peak Q near 10. Inductances in nH, widths and lengths in µm.'
}
function hbtParts(values){
  return [
    {name:'Input DC block',value:'XCin · 30 µm MIM · about 1.35 pF',zones:[[60,208,126,62]],role:'The RF port sits at 0 V. This capacitor passes the signal and keeps the base bias out of the source.',
      check:'Fixed in this template. Its reactance at 24 GHz is about 5 Ω, so it changes the match very little.',question:'When does the input capacitor start to affect the match?'},
    {name:'Base inductor',inputs:['base'],value:'XLb · '+values.base+' nH',zones:[[196,226,110,78]],
      role:'With the emitter inductor it tunes out the base capacitance of XQ1, so the input looks like 50 Ω in this band.',
      check:'Change XLb alone and compare S11. Its series loss adds noise directly at the input.',question:'How do XLb and XLe set the input match together?'},
    {name:'Input transistor',inputs:['q1'],value:'XQ1 · '+values.q1+' emitters of 0.07 × 0.9 µm',zones:[[424,222,224,58]],
      role:'This device turns the input voltage into signal current. More emitters lower its base resistance, which is the main noise of a bipolar input stage.',
      check:'XQ1 copies the bias branch once for each emitter, so more of them also draw more current. Compare noise and power together.',question:'How does the number of emitters trade noise, gain and power?'},
    {name:'Emitter inductor',inputs:['emitter'],value:'XLe · '+values.emitter+' nH',zones:[[436,284,150,92]],
      role:'Feedback through this inductor gives the input a real 50 Ω part without a noisy resistor. More inductance helps the match and lowers gain.',
      check:'This is the size of a short connection, so the layout decides it. Change XLe alone and compare S11 with S21.',question:'Why does emitter degeneration create a resistive input?'},
    {name:'Cascode transistor',inputs:['q2'],value:'XQ2 · '+values.q2+' emitters of 0.07 × 0.9 µm',zones:[[438,134,180,60]],
      role:'The cascode holds the collector of XQ1 still. That isolates the input from the output, and the two transistors share the supply, so neither one sees all of it.',
      check:'Each transistor breaks down near 1.6 V with an open base. Stability is measured as mu from 0.1 to 100 GHz.',question:'How does the supply divide between the two transistors?'},
    {name:'Cascode bias',value:'XR1 · XR2 · XC2',zones:[[382,62,54,180]],
      role:'The two resistors set the base of XQ2, and so the collector voltage of XQ1. The capacitor keeps that base still at 24 GHz.',
      check:'Fixed in this template.',question:'What happens if the base of the cascode moves with the signal?'},
    {name:'Collector inductor',inputs:['load'],value:'XLc · '+values.load+' nH',zones:[[436,44,120,58]],
      role:'The load resonates with the capacitance at the collector near the carrier. Its loss sets the load resistance, and so the gain.',
      check:'The assumed coil Q peaks near 10 at 24 GHz.',question:'How does the quality factor of the load limit the gain?'},
    {name:'Load resistor',inputs:['load_r'],value:'XRp · '+values.load_r+' µm · about '+short3(values.load_r*260)+' Ω',zones:[[562,44,118,62]],
      role:'It lowers the Q of the load, so the output match holds when the process and the temperature move.',
      check:'A shorter resistor improves S22 in the corners and costs gain.',question:'Why does a lower Q make the output match easier to hold?'},
    {name:'Output capacitor',inputs:['out_c'],value:'XCo · '+values.out_c+' µm MIM · about '+short3(values.out_c**2*1.5)+' fF',zones:[[630,94,64,78]],
      role:'This capacitor blocks DC and, with XLc, transforms the collector impedance down to the 50 Ω output.',
      check:'Change XCo alone and compare S22 with S21.',question:'How do XLc and XCo set the output match?'},
    {name:'Bias network',inputs:['bias_l'],value:'XRB · '+values.bias_l+' µm · about '+short3(values.bias_l*.13)+' kΩ',zones:[[200,44,110,172],[310,88,62,46]],
      role:'XRB sets a reference current through XQB. XQ1 copies it once for each emitter. XRG keeps the RF signal out of the bias.',check:mirrorCheck,question:'How do I lower the supply power without losing too much gain?'},
    {name:'Supply rail',value:'VDD · 2.0 V',zones:[[286,6,180,30]],role:railPart.role,
      check:'The limit applies to the highest power over five corners, where the supply also moves from 1.9 to 2.1 V.',question:railPart.question}
  ]
}
const hbtSheet={parts:hbtParts,kind:'LNA',title:'Bipolar cascode LNA',note:'IHP SG13G2 · 2.0 V · Five corners at 24 GHz, assumed peak Q of 10.',
  scope:'IHP SG13G2, VDD 2.0 V, cascode LNA with npn13G2 bipolar transistors and inductive emitter degeneration. Worst case over five corners of process, temperature and supply, 24.0 to 24.25 GHz. Every inductor assumes a peak Q near 10 at 24 GHz. Inductances in nH, lengths in µm, transistor sizes in emitters of 0.07 by 0.9 µm.'}
function rfSheet(bench){
  const facts=rfFacts(bench)
  if(facts.bipolar)return hbtSheet
  const family=rfFamily(bench),sheet=rfParts[family]
  if(facts.ghz!==10)return {...sheet,note:facts.note||sheet.title,scope:facts.scope||sheet.title}
  return {...sheet,note:'IHP SG13G2 · 1.2 V · Five corners at 10 GHz, assumed peak Q of 10.',scope:tenGHzScope[family]}
}
function rfInspector(svg,node,values,report,index,view,draftCheck,adjust){
  const sheet=rfSheet(report.bench),parts=sheet.parts(values,rfGHzOf(report.bench)===10)
  if(values.interstage)parts.push(cascodePart(values,true),
    {name:'Interstage resonator',value:'XLx · '+values.interstage+' nH',inputs:['interstage'],zones:[[554,190,115,50]],
      role:'XLx and XCx tune the node between the transistors.',check:'Compare output power and DC power together.',question:'What does the interstage inductor change?'},
    {name:'Second harmonic trap',value:'XC2 · XL2',zones:[[677,160,79,180]],
      role:'The series branch shunts the second harmonic at the load.',check:'Check H2 relative to the carrier.',question:'How does the trap change the load at 10 GHz?'})
  return partSheet(svg,node,parts,{kind:sheet.kind,design:sheet.title+' · Option '+optionLetter(index),scope:sheet.scope,
    values,report,index,view,draftCheck,adjust})
}

function pathInspector(report,index,draftCheck){
  const opt=report.options[index],path=opt.blocks,route=group('assistPath'),body=group('pathDetail')
  body.setAttribute('aria-live','polite')
  const description=benchName(report.bench)+' · Option '+optionLetter(index)
  function select(i){
    const part=path[i]
    for(const [j,item] of [...route.children].entries())item.firstChild.setAttribute('aria-pressed',String(i===j))
    const role=opt.explanations?.[i]||pathRole(part)
    const neighbors=[i?'Follows '+path[i-1]:'First stage',i<path.length-1?'Feeds '+path[i+1]:'Last stage'].join(' · ')
    const facts={design:description,part,role,connections:path,values:opt.values,measurements:opt.test,...testedWith(report,index),
      status:opt.test&&!opt.test.error?'Whole-option results only':'No successful simulation for this option'}
    body.replaceChildren(el('small',neighbors),el('p',role),
      partQuestion(facts,'What inputs and outputs should this block have?', [report.id,index,i],draftCheck))
  }
  path.forEach((part,i)=>route.append(group('pathNode',button(part,()=>select(i)))))
  select(0)
  return group('pathInspector',el('small','Proposed signal path · select a block'),route,body)
}
function pathRole(name){
  const roles=[
    [/divider|divide by/i,'The divider reduces the input clock rate. Check its ratio and the frequency required by the next stage.'],
    [/phase detector|phase.frequency|\bPFD\b/i,'This detector compares the reference and feedback edges. Its output tells the loop which way to correct a timing error.'],
    [/charge pump/i,'The charge pump converts timing corrections into current pulses that charge or discharge the loop filter.'],
    [/filter/i,'The filter shapes the frequency content passed to the next stage. Check its bandwidth and the loading at its output.'],
    [/\bVCO\b|oscillator/i,'The oscillator generates a periodic signal. Check that the tuning range covers the frequencies required downstream.'],
    [/\bLNA\b|low.noise/i,'This stage amplifies a weak input. Check gain, added noise and input matching together.'],
    [/matching|match network/i,'This network transforms the impedance seen by the adjacent stages. Check the match across the intended frequency band.'],
    [/mixer/i,'A mixer translates a signal in frequency. Check the input, local oscillator and output frequency plan.'],
    [/\bALU\b|arithmetic logic/i,'This unit applies arithmetic or logical operations to its operands. Check input widths, result width and how overflow is handled.'],
    [/scheduler|dispatch/i,'This stage selects work for execution. Check dependencies and how the downstream stage signals that it is ready.'],
    [/register|pipeline stage/i,'This stage holds state between operations. Check when inputs are captured and when outputs become valid.'],
    [/memory|cache/i,'This block stores and supplies data. Check address range, interface width, latency and backpressure.'],
    [/multipl/i,'This stage forms products. Check operand widths, signedness and how the result is rounded or truncated.'],
    [/photodetector/i,'This stage converts optical power into an electrical signal. Check responsivity, bandwidth and output loading.'],
    [/splitter|coupler/i,'This block distributes a signal between paths. Check the split ratio, loss and phase at each output.']
  ]
  return roles.find(([pattern])=>pattern.test(name))?.[1]||'The proposal names this stage without a separate description. Ask about its role, interfaces and a test that would verify it.'
}
