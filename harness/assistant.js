// A draft belongs to this project and design. Reports are stored by Studio.
const assistantDrafts=new Map(),assistantQuery=new Map()
const reportDate=id=>id.slice(0,8).replace(/(....)(..)(..)/,'$1-$2-$3')+' · '+id.slice(9,15).replace(/(..)(..)(..)/,'$1:$2:$3')

function vcoDrawing(values){
  const node=(name,attrs,text='')=>{
    const n=document.createElementNS('http://www.w3.org/2000/svg',name)
    for(const [key,value] of Object.entries(attrs))n.setAttribute(key,value)
    n.textContent=text
    return n
  }
  const svg=node('svg',{viewBox:'0 0 760 414',role:'group','aria-label':'Differential LC oscillator with a shared MOS varactor, cross-coupled NMOS pair and tail current source'})
  const wire=(d,color='#c4d6ff')=>svg.append(node('path',{d,fill:'none',stroke:color,'stroke-width':2,'stroke-linejoin':'round'}))
  const label=(x,y,text,fill='#ecf1ff')=>svg.append(node('text',{x,y,fill,'text-anchor':'middle'},text))
  const dot=(x,y)=>svg.append(node('circle',{cx:x,cy:y,r:4,fill:'#5ce8d9'}))
  const ground=(x,y)=>wire('M'+(x-12)+' '+y+'h24m-19 5h14m-10 5h6')
  label(380,24,'VDD   0.9 V')
  wire('M216 39 H544')
  for(const x of [216,544]){
    const left=x===216,sign=left?1:-1,end=left?86:674
    wire('M'+x+' 39v9l-6 4 12 6 -12 6 12 6 -6 4v7'+
      'c-18 0 -18 13 0 13'.repeat(4)+'V236h'+sign*18+'v40h'+(-sign*18)+'v32')
    wire('M'+(x+sign*25)+' 233v46')
    wire('M'+x+' 161H'+end+'v39m-14 0h28m-28 9h28m-14 0v48')
    ground(end,257)
    wire('M'+x+' 161H'+(x+sign*103)+'m0 -13v26m'+(sign*9)+' -26v26m0 -13H380')
    wire('M'+(x+sign*93)+' 178l'+sign*28+' -34m'+(-sign*8)+' 2l'+sign*8+' -2v9','#5ce8d9')
    for(const y of [161,202])dot(x,y)
    label(end,144,left?'OUT+':'OUT−','#5ce8d9')
    label(end+sign*50,234,values.cap+' fF')
    label(x-sign*54,68,'3 Ω')
    label(x-sign*54,111,values.target>7.5?'0.65 nH':'1 nH')
    label(x-sign*43,273,left?'X1':'X2')
  }
  wire('M380 161V126')
  dot(380,161)
  label(380,114,'VCTRL   0–1.2 V','#5ce8d9')
  label(380,88,'MOS varactor')
  wire('M216 202H303L457 256H519 M544 202H457L303 256H241','#5ce8d9')
  wire('M216 308H544 M380 308V326 M380 366V389')
  dot(380,308)
  svg.append(node('circle',{cx:380,cy:346,r:20,stroke:'#c4d6ff','stroke-width':2,fill:'none'}))
  wire('M380 334V358l-6 -8m6 8l6 -8')
  ground(380,389)
  label(453,352,values.tail+' mA','#5ce8d9')
  label(172,352,values.target>7.5?'NMOS pair   24 / 0.13 µm':'NMOS pair   32 / 0.13 µm')
  return {svg,node}
}

function vcoSheet(values,report,index,view,draftCheck,adjust){
  const {svg,node}=vcoDrawing(values)
  return vcoInspector(svg,node,values,report,index,view,draftCheck,adjust)
}
function rfCircuit(values,report,index,view,draftCheck,adjust){
  const {svg,node}=rfDrawing(report.bench,values)
  const twin=report.options[1-index]
  let differs=0
  if(twin&&Object.keys(twin.values).length){
    // Both drawings write the same labels in the same order, so a label that reads differently is a changed value.
    const theirs=rfDrawing(report.bench,fullValues(report.bench,twin.values)).svg.querySelectorAll('text')
    svg.querySelectorAll('text').forEach((text,i)=>{
      if(theirs[i]?.textContent===text.textContent)return
      text.classList.add('differs')
      differs++
    })
  }
  const bar=signalControl(svg,node,rfFacts(report.bench).bipolar?'hbt':values.interstage?'lna':rfFamily(report.bench),view)
  if(differs)bar.append(el('small','Amber values differ from option '+optionLetter(1-index),'differKey'))
  const sheet=rfInspector(svg,node,values,report,index,view,draftCheck,adjust)
  sheet.querySelector('.assistSheet').append(bar)
  return sheet
}

// Reports saved before an input existed left it at the starting value.
const fullValues=(bench,values)=>Object.keys(values).length?
  {...Object.fromEntries((state.assistant_params?.[bench]||[]).map(([key,,start])=>[key,start])),...values}:values
const drawn=report=>report.bench==='vco'||isRF(report.bench)

// Shared pen for the fixed RF drawings: wires, labels and the few symbols they need.
function rfPen(label){
  const node=(name,attrs,text='')=>{
    const n=document.createElementNS('http://www.w3.org/2000/svg',name)
    for(const [key,value] of Object.entries(attrs))n.setAttribute(key,value)
    n.textContent=text
    return n
  }
  const svg=node('svg',{viewBox:'0 0 760 414',role:'group','aria-label':label})
  const wire=d=>svg.append(node('path',{d,fill:'none',stroke:'#c4d6ff','stroke-width':2,'stroke-linejoin':'round'}))
  return {svg,node,wire,set:'#5ce8d9',
    label:(x,y,text,fill='#ecf1ff',anchor='start')=>svg.append(node('text',{x,y,fill,'text-anchor':anchor},text)),
    dot:(x,y)=>svg.append(node('circle',{cx:x,cy:y,r:4,fill:'#5ce8d9'})),
    port:(x,y)=>svg.append(node('circle',{cx:x,cy:y,r:5,fill:'#10183b',stroke:'#5ce8d9','stroke-width':2})),
    ground:(x,y)=>wire('M'+(x-12)+' '+y+'h24m-19 5h14m-10 5h6'),
    // Drain on top, source below, gate lead running to x = gate on either side.
    nmos:(x,y,gate)=>{
      const s=gate<x?-1:1
      wire('M'+x+' '+(y-30)+'V'+(y-14)+'h'+14*s+'M'+(x+14*s)+' '+(y-18)+'v36M'+(x+14*s)+' '+(y+14)+'H'+x+'V'+(y+30)+
        'M'+(x+22*s)+' '+(y-14)+'v28M'+(x+22*s)+' '+y+'H'+gate+'M'+(x+8*s)+' '+(y+10)+'l'+(-6*s)+' 4 '+6*s+' 4')
    },
    // Collector on top, emitter below with its arrow pointing out, base lead running to x = base on the left.
    npn:(x,y,base)=>wire('M'+x+' '+(y-30)+'V'+(y-18)+'L'+(x-16)+' '+(y-7)+'M'+(x-16)+' '+(y-16)+'v32M'+(x-16)+' '+(y+7)+'L'+x+' '+(y+18)+'V'+(y+30)+
      'M'+(x-16)+' '+y+'H'+base+'M'+(x-9)+' '+(y+17)+'l9 1 -4 -8')}
}

// The fixed amplifier templates: bias mirror, input match and tuned load. The LNA adds a
// source inductor and a cascode. The PA drives the load straight from one device.
function rfDrawing(bench,values){
  return rfFacts(bench).bipolar?hbtDrawing(values):rfDrawings[rfFamily(bench)](values,rfGHzOf(bench)===10)
}
function rfAmpDrawing(values,pa,high){
  const cascode=!pa||high
  const {svg,node,wire,label,dot,port,ground,nmos,set}=rfPen(pa&&high?'Cascode power amplifier with an interstage resonator and second harmonic trap':pa?
    'Single-transistor class AB power amplifier with a gate inductor, tuned drain load and a resistor-fed bias mirror':
    'Cascode low-noise amplifier with a gate inductor, source inductor, tuned drain load and a resistor-fed bias mirror')
  const out=cascode?112:150
  label(375,24,'VDD   1.2 V','#ecf1ff','middle')
  wire('M290 40H460')
  // Bias: XRB feeds the diode-connected XMB. XRG carries the gate voltage to XM1.
  wire('M290 40V56l-6 4 12 8 -12 8 12 8 -12 8 12 8 -6 4V135')
  nmos(290,165,250)
  wire('M250 165V120H305l4 -6 8 12 8 -12 8 12 8 -12 8 12 4 -6H370V'+(high&&!pa?'212H182V250':'250'))
  ground(290,195)
  dot(290,120)
  label(272,82,'XRB','#ecf1ff','end')
  label(272,102,values.bias_l+' µm',set,'end')
  label(238,196,'XMB','#ecf1ff','end')
  label(329,104,'XRG','#ecf1ff','middle')
  // Input: DC block, gate inductor, common-source device.
  wire('M95 250H150m0 -13v26m9 -26v26m0 -13H210'+'c0 -18 20 -18 20 0'.repeat(4)+'H438')
  port(90,250)
  dot(high&&!pa?182:370,250)
  label(90,228,'RFin',set,'middle')
  label(155,228,'XCin','#ecf1ff','middle')
  if(pa)label(155,286,'2 × '+values.in_c+' µm',set,'middle')
  label(250,276,'XLg','#ecf1ff','middle')
  label(250,296,values.gate+' nH',set,'middle')
  nmos(460,250,438)
  label(492,246,'XM1')
  label(492,266,(pa?values.width:values.input_w)+' / 0.13 µm',set)
  if(pa)ground(460,280)
  else{
    wire('M460 280V290'+'c18 0 18 12 0 12'.repeat(4)+'V358')
    ground(460,358)
    label(492,312,'XLs')
    label(492,332,values.source+' nH',set)
  }
  if(pa&&high){
    // Gate shunt, series LC branch on the cascode node and output trap.
    wire('M370 250V302h-12h24m-24 8h24m-12 0V355')
    ground(370,355)
    label(328,316,'XCg')
    dot(460,205)
    wire('M460 205H585'+'c0 -12 12 -12 12 0'.repeat(4)+'H655V268h-12h24m-24 8h24m-12 0V355')
    ground(655,355)
    label(560,230,'XLx '+values.interstage+' nH',set)
    label(602,290,'XCx')
    dot(694,112)
    wire('M694 112V187h-12h24m-24 8h24m-12 0V247'+'c16 0 16 12 0 12'.repeat(4)+'V355')
    ground(694,355)
    label(710,195,'XC2')
    label(720,280,'XL2')
  }
  if(cascode){
    // Cascode with its gate on the supply.
    nmos(460,160,410)
    wire('M410 160V40M460 190V220')
    label(492,162,'XM2')
    label(492,182,values.cascode_w+' / 0.13 µm',set)
  }
  // Tuned load and series output capacitor.
  wire('M460 40V50'+'c18 0 18 12 0 12'.repeat(4)+'V'+(cascode?130:220))
  wire('M460 '+out+'H640m0 -13v26m9 -26v26m0 -13H715')
  port(720,out)
  dot(460,out)
  label(492,66,'XLd')
  label(492,86,values.drain+' nH',set)
  label(720,out-22,'RFout',set,'middle')
  label(645,out-50,'XCo','#ecf1ff','middle')
  label(645,out-30,values.out_c+' µm',set,'middle')
  return {svg,node}
}
// The 24 GHz bipolar cascode: a diode-connected mirror, a base coil for the match and a divider that holds the base of XQ2.
function hbtDrawing(values){
  const {svg,node,wire,label,dot,port,ground,npn,set}=rfPen('Bipolar cascode low-noise amplifier with a base inductor, emitter inductor, tuned collector load and a resistor-fed bias mirror')
  label(375,24,'VDD   2.0 V','#ecf1ff','middle')
  wire('M290 40H610')
  // Bias: XRB feeds the diode-connected XQB, XCB holds its voltage and XRG carries it to the base of XQ1.
  wire('M290 40V56l-6 4 12 8 -12 8 12 8 -12 8 12 8 -6 4V135')
  npn(290,165,250)
  wire('M250 165V120H305l4 -6 8 12 8 -12 8 12 8 -12 8 12 4 -6H370V250')
  wire('M250 140H190V158m-12 0h24m-24 8h24m-12 0V190')
  ground(290,195)
  ground(190,190)
  dot(290,120)
  dot(250,140)
  label(272,82,'XRB','#ecf1ff','end')
  label(272,102,values.bias_l+' µm',set,'end')
  label(268,206,'XQB','#ecf1ff','end')
  label(170,168,'XCB','#ecf1ff','end')
  label(329,104,'XRG','#ecf1ff','middle')
  // Input: DC block, base inductor, common-emitter device with a short coil to ground.
  wire('M95 250H150m0 -13v26m9 -26v26m0 -13H210'+'c0 -18 20 -18 20 0'.repeat(4)+'H438')
  port(90,250)
  dot(370,250)
  label(90,228,'RFin',set,'middle')
  label(155,228,'XCin','#ecf1ff','middle')
  label(250,276,'XLb','#ecf1ff','middle')
  label(250,296,values.base+' nH',set,'middle')
  npn(460,250,438)
  label(492,246,'XQ1')
  label(492,266,values.q1+' emitters',set)
  wire('M460 280V290'+'c18 0 18 12 0 12'.repeat(4)+'V358')
  ground(460,358)
  label(492,312,'XLe')
  label(492,332,values.emitter+' nH',set)
  // Cascode: XR1 and XR2 divide the supply and XC2 keeps the base still.
  npn(460,160,410)
  wire('M460 190V220M410 40V70l-6 4 12 8 -12 8 12 8 -12 8 12 8 -6 4V160M410 160H392V168l-6 3 12 6 -12 6 12 6 -6 3V206H425V190m-12 0h24m-24 -8h24m-12 0V160')
  ground(408,206)
  dot(410,160)
  dot(425,160)
  label(424,94,'XR1')
  label(402,234,'XR2','#ecf1ff','end')
  label(412,234,'XC2')
  label(492,162,'XQ2')
  label(492,182,values.q2+' emitters',set)
  // Tuned load with the resistor that lowers its Q, and the series output capacitor.
  wire('M460 40V50'+'c18 0 18 12 0 12'.repeat(4)+'V130M610 40V50l-6 3 12 6 -12 6 12 6 -12 6 12 6 -6 3V112')
  wire('M460 112H652m0 -13v26m9 -26v26m0 -13H715')
  port(720,112)
  dot(460,112)
  dot(610,112)
  label(492,66,'XLc')
  label(492,86,values.load+' nH',set)
  label(594,66,'XRp','#ecf1ff','end')
  label(626,86,values.load_r+' µm',set)
  label(720,144,'RFout',set,'middle')
  label(657,144,'XCo','#ecf1ff','middle')
  label(657,164,values.out_c+' µm',set,'middle')
  return {svg,node}
}
const lnaDrawing=(values,high)=>rfAmpDrawing(values,false,high)
const paDrawing=(values,high)=>rfAmpDrawing(values,true,high)

// Series-shunt switch: one series device per path, one shunt device on each side.
function spdtDrawing(values){
  const {svg,node,wire,label,dot,port,ground,nmos,set}=rfPen('Series-shunt antenna switch with four transistors and a resistor on every gate')
  // A device lying on the signal line, gate on top.
  const series=x=>wire('M'+(x-30)+' 150H'+(x-14)+'v-14M'+(x-18)+' 136h36M'+(x+14)+' 136v14H'+(x+30)+'M'+(x-14)+' 128h28M'+x+' 128V112l-6 -4 12 -8 -12 -8 12 -8 -12 -8 12 -8 -6 -4V52')
  wire('M380 66V150M105 150H260M320 150H440M500 150H655')
  port(380,61)
  port(100,150)
  port(660,150)
  for(const x of [200,380,560])dot(x,150)
  label(380,44,'ANT',set,'middle')
  label(100,128,'TX',set,'middle')
  label(660,128,'RX',set,'middle')
  for(const [x,name,control,resistor] of [[290,'XM1','VTX','XR1'],[470,'XM3','VRX','XR3']]){
    series(x)
    label(x,40,control,set,'middle')
    label(x+16,86,resistor)
    label(x,184,name,'#ecf1ff','middle')
    label(x,204,values.series+' / 0.13 µm',set,'middle')
  }
  for(const [x,name,control,resistor,s] of [[200,'XM2','VRX','XR2',-1],[560,'XM4','VTX','XR4',1]]){
    const end=x+s*48
    wire('M'+x+' 150V214')
    nmos(x,244,end)
    wire('M'+end+' 244l'+4*s+' -6 '+8*s+' 12 '+8*s+' -12 '+8*s+' 12 '+8*s+' -12 '+8*s+' 12 '+4*s+' -6h'+10*s)
    ground(x,274)
    label(x+s*130,249,control,set,'middle')
    label(x+s*72,226,resistor,'#ecf1ff','middle')
    label(x-s*14,300,name,'#ecf1ff',s<0?'start':'end')
    label(x-s*14,320,values.shunt+' / 0.13 µm',set,s<0?'start':'end')
  }
  label(380,372,'Gate resistors   '+values.gate_r+' µm',set,'middle')
  return {svg,node}
}
const rfDrawings={lna:lnaDrawing,pa:paDrawing,spdt:spdtDrawing}

const optionLetter=index=>'AB'[index]

// Readings of the open option. A reading with a limit shows where it sits against that limit and against the other option.
function measureList(report,index){
  const test=report.options[index].test,other=report.options[1-index]?.test?.readings||{}
  // The limits that the option was tested with, when its run kept them.
  const rules=report.options[index].evaluation?.limits??Object.fromEntries((state.tasks?.[report.bench]?.constraints||[]).map(r=>[r.metric,r]))
  const list=group('measureList')
  let meters=0,twins=0
  for(const [metric,raw] of Object.entries(test.readings)){
    const rule=rules[metric]||{},bounds=[rule.min,rule.max].filter(v=>v!=null)
    const figure=el('b'),name=group('measureName',el('span',metricLabel(metric)?metricName(metric):metric))
    figure.dataset.keep=''
    rollNumber(figure,report.id+':'+metric,Number(raw.toPrecision(4)))
    if(metricLabel(metric))name.append(el('code',metric))
    const item=group('measure',name,figure)
    if(bounds.length){
      // The evaluator decides. It checks every corner, so its verdict stands over a comparison made here.
      const ok=!(test.failed||[]).some(text=>text.startsWith(metric+'='))
      const twin=typeof other[metric]==='number'?other[metric]:null
      const seen=[raw,...bounds,...(twin==null?[]:[twin])],low=Math.min(...seen),high=Math.max(...seen)
      const pad=(high-low||Math.abs(high)||1)*.18,share=x=>(x-low+pad)/(high-low+2*pad)*100
      const meter=group('meter'),mark=(cls,x)=>{
        const m=el('i','',cls)
        m.style.setProperty('left',share(x).toFixed(1)+'%')
        meter.append(m)
        return m
      }
      const allowed=el('i','','allowed')
      allowed.style.setProperty('left',rule.min==null?'0%':share(rule.min).toFixed(1)+'%')
      allowed.style.setProperty('right',rule.max==null?'0%':(100-share(rule.max)).toFixed(1)+'%')
      meter.append(allowed)
      for(const bound of bounds)mark('limit',bound)
      if(twin!=null){mark('ghost',twin);twins++}
      const dot=el('i','','dot')
      meter.append(dot)
      glide(dot,report.id+':'+metric+':at','left',share(raw).toFixed(1)+'%')
      item.classList.add(ok?'passes':'fails')
      item.append(meter,el('small',[rule.min!=null?'limit ≥ '+rule.min:'',rule.max!=null?'limit ≤ '+rule.max:'',ok?'Passed':'Failed'].filter(Boolean).join(' · ')))
      meters++
    }
    list.append(item)
  }
  if(meters){
    const key=(cls,text)=>{
      const entry=el('span',text)
      entry.prepend(el('i','',cls))
      return entry
    }
    list.prepend(group('measureKey',key('dot','Option '+optionLetter(index)),...(twins?[key('ghost','Option '+optionLetter(1-index))]:[]),key('limit','Limit')))
  }
  return list
}
// Frequency response of the open option: one wide sweep, run once and kept beside the report.
const responses=new Map()
function responsePanel(report,index){
  const opt=report.options[index]
  if(!isRF(report.bench)||!opt.source||!state.tasks?.[report.bench])return null
  const host=group('response'),key=i=>report.id+':'+i
  const load=async i=>{if(!responses.has(key(i)))responses.set(key(i),await api('assistant-response',{id:report.id,index:i}))}
  function show(){
    const twin=responses.get(key(1-index))
    host.replaceChildren(rfResponse(report.bench,responses.get(key(index)),twin?{name:'Option '+optionLetter(1-index),curves:twin.curves}:null,opt.evaluation?.limits))
  }
  if(responses.has(key(index)))show()
  else host.append(el('p','Sweeping '+rfFacts(report.bench).sweep.join(' to ')+' GHz…','callout'))
  load(index).then(()=>{
    show()
    if(report.options[1-index]?.source&&!responses.has(key(1-index)))load(1-index).then(show).catch(()=>{})
  }).catch(error=>host.replaceChildren(el('p',error.message,'caution')))
  return host
}
// The input transistor of an amplifier option on its own: what it gives at the current the option draws and at the power limit.
function rfSettings(report,index){
  if(report.bench===task)return {limits,priority,em}
  const saved=report.options[index].evaluation
  if(!saved)return {}
  const rules=Object.entries(saved.limits).flatMap(([metric,bounds])=>
    Object.entries(bounds).map(([bound,value])=>({metric,bound,value})))
  const metric=saved.objective.metric
  return {limits:rules,priority:state.tasks[report.bench]?.objective?.metric===metric?'':metric}
}
function rfLimits(saved){
  return Object.entries(saved.limits).flatMap(([metric,bounds])=>
    Object.entries(bounds).map(([key,v])=>storyLimit({metric,[key]:v}))).join(' · ')
}
function rfSetup(saved){
  if(!saved)return el('small','Earlier report. Test setup unknown. Run the test again.')
  const setup=el('details')
  setup.append(el('summary','Saved test setup'),el('p',[saved.band_ghz.join(' to ')+' GHz',saved.supply+' V',saved.corners.join(', ')].join(' · ')),
    el('p',rfLimits(saved)),el('p',saved.objective.direction+' '+saved.objective.metric),
    el('p','Source SHA-256 · '+saved.source),el('p','Models · '+saved.image),el('p','Test SHA-256 · '+saved.conditions))
  return setup
}
function optionChips(report,index){
  const settings=rfSettings(report,index),note=el('small','This check uses the saved circuit and the selected limits at 27 °C.')
  const load=async peek=>{
    const data=await api('assistant-chips',{id:report.id,index,peek,settings})
    if(data?.evaluation){
      note.textContent='Chip limits at 27 °C · '+rfLimits(data.evaluation)
    }
    return data
  }
  return group('',...(isRF(report.bench)?[rfSetup(report.options[index].evaluation)]:[]),el('h3','Chip to chip'),el('p','Option '+optionLetter(index)+(report.options[index].name?' · '+say(report.options[index].name):'')),note,chipPanel(report.bench,load))
}
function deviceFacts(data,band=5.8){
  const n=(v,d=3)=>String(Number(v.toPrecision(d))).replace('-','−')
  const lines=[data.device+' · width: '+n(data.width,4)+' µm · length: '+data.length+' µm · drain: '+data.vds+' V']
  const say=row=>'gm '+n(row[2])+' mS · gm/Id '+n(row[3])+' 1/V · '+n(row[4])+' µA/µm · fT '+n(row[6])+' GHz · gate: '+n(row[0])+' V'
  // Sweeps kept before noise and gain were added have seven columns.
  const wide=data.ghz&&data.curve?.[0]?.length>=13
  if(wide)band=data.ghz
  if(data.own){
    lines.push('At the '+n(data.drawn_ma)+' mA this option draws: '+say(data.own))
    lines.push('fT is '+n(data.own[6]/band,2)+' times the '+band+' GHz band. The higher this ratio, the more gain the transistor has left at that frequency.')
    if(wide){
      lines.push('At '+band+' GHz and that current: lowest noise figure: '+n(data.own[7])+' dB · most gain: '+n(data.own[9])+' dB')
      const [re,im]=[data.own[11],data.own[12]],den=(1-re)**2+im**2
      // The source impedance that gives the lowest noise, from the best source reflection in 50 Ω.
      if(den>1e-9)lines.push('Source impedance for the lowest noise: '+n(50*(1-re*re-im*im)/den)+(im<0?' − j':' + j')+n(Math.abs(100*im/den))+' Ω')
      lines.push('These two figures are for the transistor alone, gate in and drain out. A cascode can give more gain. Inductor loss and wiring take gain away and add noise.')
    }
  }else if(data.drawn_ma)lines.push('The '+n(data.drawn_ma)+' mA this option draws is outside the swept gate voltages.')
  const rows=data.table.filter(r=>r.row).map(r=>[n(r.width,4),n(r.row[0]),n(r.row[2]),n(r.row[3]),n(r.row[4]),n(r.row[6]),...(wide?[n(r.row[7]),n(r.row[9])]:[])])
  return {lines,rows,wide,caption:data.limit_ma!=null?'Whole circuit at '+data.supply+' V · '+n(data.limit_ma)+' mA maximum. This is an upper bound for XM1.':''}
}
// The transistor's curves against current density, the axis a designer picks a bias on. One measure at a time, so there is one scale.
const deviceMeasures=[[6,'fT','GHz'],[3,'gm/Id','1/V'],[7,'NFmin','dB'],[9,'Most gain','dB']]
function deviceChart(data){
  const rows=(data.curve||[]).filter(r=>r[4]>=0.1)
  if(rows.length<4)return null
  const measures=deviceMeasures.filter(m=>rows[0].length>m[0])
  const ns='http://www.w3.org/2000/svg',W=760,H=300,X0=58,X1=W-22,Y0=18,Y1=H-44
  const tag=(type,attrs={},text='')=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text!=='')node.textContent=text
    return node
  }
  const n=v=>String(Number(v.toPrecision(3))).replace('-','−')
  const lo=Math.log10(rows[0][4]),hi=Math.log10(rows.at(-1)[4])
  const x=d=>X0+(Math.log10(d)-lo)/(hi-lo)*(X1-X0)
  // Where the option sits and where the power limit puts this width.
  const marks=[]
  if(data.own)marks.push(['This option',data.own[4]])
  const limit=data.table?.find(r=>r.width===data.width&&r.row)
  if(limit&&(!data.own||Math.abs(limit.row[4]/data.own[4]-1)>.04))marks.push(['Power limit',limit.row[4]])
  const svg=tag('svg',{viewBox:`0 0 ${W} ${H}`,role:'img',tabindex:0}),tip=el('div','','rfTip'),stage=group('rfStage',svg,tip)
  const picks=group('rfViews'),box=group('rfPlot deviceChart',group('row',el('b','Against current density'),picks),stage)
  let col=measures[0][0],at=null
  tip.hidden=true
  function draw(){
    const [,name,unit]=measures.find(m=>m[0]===col),values=rows.map(r=>r[col])
    let low=Math.min(...values),high=Math.max(...values)
    if(low>0&&low<high*.35)low=0
    // Round steps, with the curve inside the first and last line.
    const rough=(high-low||1)/4,unitStep=10**Math.floor(Math.log10(rough)),step=[1,2,2.5,5,10].map(m=>m*unitStep).find(v=>v>=rough)
    low=Math.floor(low/step+1e-9)*step
    high=Math.ceil(high/step-1e-9)*step
    const y=v=>Y1-(v-low)/(high-low)*(Y1-Y0)
    svg.replaceChildren()
    svg.setAttribute('aria-label',name+' in '+unit+' against current density in µA/µm, '+n(rows[0][4])+' to '+n(rows.at(-1)[4])+'. Arrow keys move along the points.')
    for(let v=low;v<=high+step/2;v+=step)svg.append(tag('line',{x1:X0,x2:X1,y1:y(v),y2:y(v),stroke:'#e3e7f2'}),tag('text',{x:X0-8,y:y(v)+4,'text-anchor':'end','font-size':12,fill:'#586383'},n(Math.abs(v)<step/1e6?0:v)))
    for(let d=Math.ceil(lo);d<=Math.floor(hi);d++)for(const m of [1,2,5]){
      const v=m*10**d
      if(Math.log10(v)<lo-1e-9||Math.log10(v)>hi+1e-9)continue
      svg.append(tag('line',{x1:x(v),x2:x(v),y1:Y0,y2:Y1,stroke:m===1?'#e3e7f2':'#f0f2f8'}),tag('text',{x:x(v),y:Y1+16,'text-anchor':'middle','font-size':12,fill:'#586383'},String(+v.toPrecision(1))))
    }
    svg.append(tag('text',{x:(X0+X1)/2,y:H-6,'text-anchor':'middle','font-size':12,fill:'#586383'},(typeof say==='function'?say('Current density'):'Current density')+' (µA/µm)'),
      tag('text',{x:X0,y:12,'font-size':12,fill:'#586383'},(typeof say==='function'?say(name):name)+' ('+unit+')'))
    marks.forEach(([label,d],i)=>{
      if(d<rows[0][4]||d>rows.at(-1)[4])return
      svg.append(tag('line',{x1:x(d),x2:x(d),y1:Y0,y2:Y1,stroke:'#131837','stroke-dasharray':i?'2 4':'5 4','stroke-width':1.5}),
        tag('text',{x:x(d)+(x(d)>X1-110?-6:6),y:Y0+12+i*15,'text-anchor':x(d)>X1-110?'end':'start','font-size':12,'font-weight':600,fill:'#131837'},typeof say==='function'?say(label):label))
    })
    svg.append(tag('polyline',{points:rows.map(r=>x(r[4]).toFixed(1)+','+y(r[col]).toFixed(1)).join(' '),fill:'none',stroke:'#257de0','stroke-width':2,'stroke-linejoin':'round'}))
    for(const r of rows)svg.append(tag('circle',{cx:x(r[4]),cy:y(r[col]),r:r===rows[at]?5:2.5,fill:'#257de0',stroke:'#fff','stroke-width':r===rows[at]?2:0}))
    for(const b of picks.children)b.setAttribute('aria-pressed',String(Number(b.dataset.col)===col))
    if(at==null){tip.hidden=true;return}
    const r=rows[at]
    tip.hidden=false
    tip.replaceChildren(el('b',n(r[4])+' µA/µm · '+n(r[1])+' mA'),...measures.map(([c,label,u])=>{
      const row=group('rfTipRow',el('i'),el('span',label),el('strong',n(r[c])),el('em',u))
      row.firstChild.style.background=c===col?'#257de0':'transparent'
      return row
    }),el('small','gate: '+n(r[0])+' V'))
    const share=(x(r[4])-X0)/(X1-X0)
    tip.style.left=share>.55?'':'calc('+(x(r[4])/W*100).toFixed(1)+'% + 14px)'
    tip.style.right=share>.55?'calc('+(100-x(r[4])/W*100).toFixed(1)+'% + 14px)':''
  }
  for(const [c,label,unit] of measures){
    const b=button(label,()=>{col=c;draw()},'rfKey')
    b.dataset.col=c
    b.title=label+' ('+unit+')'
    picks.append(b)
  }
  const nearest=event=>{
    const box=svg.getBoundingClientRect(),px=(event.clientX-box.left)/box.width*W
    at=rows.reduce((best,r,i)=>Math.abs(x(r[4])-px)<Math.abs(x(rows[best][4])-px)?i:best,0)
    draw()
  }
  svg.addEventListener('pointermove',nearest)
  svg.addEventListener('pointerdown',nearest)
  svg.addEventListener('pointerleave',()=>{at=null;draw()})
  svg.addEventListener('blur',()=>{at=null;draw()})
  svg.addEventListener('keydown',event=>{
    if(!['ArrowLeft','ArrowRight','Escape'].includes(event.key))return
    event.preventDefault()
    at=event.key==='Escape'?null:Math.max(0,Math.min(rows.length-1,(at??(event.key==='ArrowRight'?-1:rows.length))+(event.key==='ArrowRight'?1:-1)))
    draw()
  })
  draw()
  // The same points as a table, for reading exact values.
  const points=el('details'),table=el('table'),head=el('tr')
  head.append(...['Density (µA/µm)','Current (mA)','Gate (V)',...measures.map(m=>m[1]+' ('+m[2]+')')].map(text=>el('th',text)))
  table.append(head)
  for(const r of rows){
    const tr=el('tr')
    tr.append(...[r[4],r[1],r[0],...measures.map(m=>r[m[0]])].map(v=>el('td',n(v))))
    table.append(tr)
  }
  points.append(el('summary','Show the points'),table)
  box.append(points,el('small',measures.length>2?'NFmin and most gain are at '+data.ghz+' GHz, for the transistor alone. Below a stability factor of 1 the gain shown is the maximum stable gain.':'Run the characterization again to add noise and gain.'))
  return box
}
function devicePanel(report,index){
  const opt=report.options[index]
  // The sweep of one transistor is for the CMOS amplifiers.
  if(!amplifier(report.bench)||rfFacts(report.bench).bipolar||!opt.source||!state.tasks?.[report.bench])return null
  const host=group('devicePanel')
  const load=peek=>api('assistant-device',{id:report.id,index,peek,settings:rfSettings(report,index)})
  function show(data){
    const facts=deviceFacts(data)
    host.replaceChildren(...facts.lines.map(text=>el('p',text)))
    if(facts.rows.length){
      const table=el('table'),head=el('tr')
      head.append(...['Width (µm)','Gate (V)','gm (mS)','gm/Id (1/V)','Density (µA/µm)','fT (GHz)',...(facts.wide?['NFmin (dB)','Most gain (dB)']:[])].map(text=>el('th',text)))
      table.append(head)
      for(const cells of facts.rows){
        const tr=el('tr')
        tr.append(...cells.map((text,i)=>el(i?'td':'th',text)))
        if(Number(cells[0])===Number(Number(data.width.toPrecision(4))))tr.className='own'
        table.append(tr)
      }
      host.append(group('searchMoves',el('small',facts.caption),table))
    }
    const chart=deviceChart(data)
    if(chart)host.append(chart)
    host.append(el('small',data.model+' · Advisory. It changes no test and no verdict.'))
  }
  const go=button('Characterize XM1 on its own',async()=>{
    go.disabled=true
    go.textContent='Simulating the transistor…'
    try{
      show(await load(false))
    }catch(error){host.replaceChildren(el('p',error.message,'caution'))}
  })
  load(true).then(data=>{if(data&&!go.disabled)show(data)}).catch(()=>{})
  host.append(el('p','Before changing the circuit, see what its input transistor gives by itself: current, gm, gm/Id, fT, lowest noise figure and most gain, at this width and at narrower and wider ones.'),go)
  return host
}
function optionRequest(report,index){
  const opt=report.options[index],label='option '+optionLetter(index)
  if(!report.bench)return 'Develop '+label+' into two concrete design alternatives. Explain the tradeoffs and how to verify each one.'
  const target=opt.values.target?opt.values.target+' GHz':report.prompt.match(/\b[0-9]+(?:[.,][0-9]+)?\s*(?:G|M)Hz\b/i)?.[0]
  const adapt=Object.keys(opt.values).length?'':' Provide numeric values for both options.'
  if(report.bench==='vco')return 'Refine '+label+' for the VCO at '+(target||'the same target frequency')+'. Compare two settings for tank capacitance and tail current.'+adapt
  return 'Refine '+label+' for the '+benchName(report.bench)+'. Try two sets of parameters against the same targets.'+adapt
}

function discussStudy(result){
  const key=draftKey(project,'assistant')
  const draft=assistantDrafts.get(key)||{name:designProvider()}
  draft.experiment=result.id
  draft.prompt='Explain the saved '+benchName(activeBlock().bench)+' result. Propose two refinements to compare using the same test and target.'
  delete draft.option
  delete draft.previous
  draft.pending=true
  assistantDrafts.set(key,draft)
  visit('Assistant')
}
// The number to read first on an option: what the test improves, or the first one with a name.
function leadReading(bench,readings){
  const goal=state.tasks?.[bench]?.objective?.metric
  const usable=Object.keys(readings).filter(k=>Number.isFinite(readings[k]))
  return usable.includes(goal)?goal:usable.find(k=>k!=='illegal_lines'&&k!=='tests_passed'&&metricLabel(k))||usable[0]
}
// Which limits an option misses, by name. Anything the evaluator wrote in another form keeps the general words.
function missNames(failed){
  const names=(failed||[]).map(missedLimit)
  return names.length&&names.every(Boolean)?'Misses: '+names.map(m=>metricLabel(m.metric)?metricName(m.metric):m.metric).join(', '):'Checks failed'
}
function designOutcome(report,opt){
  const test=opt.test,study=opt.result
  if(test?.error)return ['Test interrupted',test.error,'Check the inputs and simulator before retrying.']
  if(study?.waves){
    const target=study.values.target,nearest=study.rows[study.nearest]
    const range=study.rows.map(r=>r[1])
    const lower=Math.min(...range),upper=Math.max(...range)
    const covered=study.estimate!=null
    return [target+' GHz '+(covered?'is in range':'is outside the sweep'),
      'Nine simulated control voltages span '+lower.toFixed(4)+'–'+upper.toFixed(4)+' GHz. '+
      (covered?'The target voltage is about '+study.estimate.toFixed(4)+' V by interpolation.':'The closest sample is '+nearest[1].toFixed(4)+' GHz.'),
      covered?'Inspect the waveform or change one input and repeat the sweep.':(target<lower?'Increase':'Decrease')+' tank capacitance and repeat the sweep.']
  }
  if(study?.limits)return mixerOutcome(study)
  if(study){
    const [label,value]=Object.entries(study.readings).at(-1)
    return [report.bench==='pll'?'PLL step response calculated':'DC sweep simulated',label+' · '+Number(value.toPrecision(6))+'. '+study.model,
      report.bench==='pll'?'Compare settling after changing the damping ratio. This model assumes the loop is already locked.':'Inspect the gate sweep or change the device width and rerun.']
  }
  if(test)return [test.passed?'Block checks passed':'Block checks failed',test.passed?'The local evaluator passed its configured checks. Other design goals may still need verification.':missLines(test.failed).join('\n')||'Inspect the evaluator results.',
    test.passed?'Review measurements or use this version in a system.':'Review the failed limits before refining this option.']
  if(Object.keys(opt.values).length&&['Incomplete','Interrupted','Stopped'].includes(report.stage))
    return ['No saved measurement',report.stage+' before this option was measured.','Review the original request to try again.']
  if(Object.keys(opt.values).length)return ['No test result yet',report.stage,'Wait for a result or check the run status.']
  return ['Concept only','No simulation ran. '+(report.bench?'This proposal did not supply compatible inputs for the selected test.':'This design has no matching local evaluator.'),
    report.bench?'Continue to adapt it to the available controls.':'Break the proposal into blocks or refine the interfaces.']
}
// What a local search found, as text: whether the limits can be met with these inputs, how close it came and what each input moves.
function searchFinding(report){
  const s=report.search,v=s?.verdict
  if(!v)return null
  const name=k=>typeof metricName==='function'?metricName(k):k
  const unit=k=>typeof metricUnit==='function'&&metricUnit(k)?' '+metricUnit(k):''
  // Readings to four digits, changes to two: a change is a slope from two points, not a measurement.
  const show=n=>String(Number(n.toPrecision(4))).replace('-','−')
  const tiny=n=>Math.abs(n)<5e-4
  const signed=n=>tiny(n)?'0':(n>0?'+':'−')+Number(Math.abs(n).toPrecision(2))
  const never=v.limits.filter(r=>!r.met)
  const title=v.state==='pass'?(v.passed===1?'1 tested point meets every limit':v.passed+' tested points meet every limit')
    :v.state==='never'?'No tested point reached '+never.map(r=>name(r.metric)).join(', ')
    :v.state==='conflict'?'Every limit was met, but never all at once':'Search finished'
  const lines=[v.points+' points tested on this setup · '+s.tested+' new in this search'+(s.stopped?' · stopped early':'')]
  const limits=(v.state==='pass'?[]:v.limits.filter(r=>v.state==='conflict'||!r.met)).map(r=>({name:name(r.metric),
    need:(r.bound==='min'?'≥ ':'≤ ')+show(r.limit)+unit(r.metric),
    text:(r.met?'met by '+r.met+' of '+v.points+' points':'best '+show(r.best)+unit(r.metric)+' · short by '+Number(Math.abs(r.limit-r.best).toPrecision(3))+unit(r.metric))+
      // Searches kept before this figure existed do not have it.
      (r.best_with_every_other_limit_met===undefined?'':r.best_with_every_other_limit_met===null?' · no point met the other limits at once':' · with every other limit met: '+show(r.best_with_every_other_limit_met)+unit(r.metric))}))
  // One row per input: what a step of about 5% changed at the best point. A step down is turned round so every row reads as a step up.
  const labels=Object.fromEntries((state.assistant_params?.[report.bench]||[]).map(([k,label])=>[k,label]))
  const failing=new Set((s.best?.failed||[]).map(f=>/^(\w+)=/.exec(f)?.[1]).filter(Boolean))
  const columns=[...new Set(v.limits.map(r=>r.metric))].filter(m=>(s.moves||[]).some(move=>!tiny(move.delta[m]||0)))
  const rows=[]
  for(const key of new Set((s.moves||[]).map(m=>m.key))){
    const both=s.moves.filter(m=>m.key===key)
    const up=both.find(m=>m.to>m.from),down=both.find(m=>m.to<m.from)
    const size=up?up.to-up.from:down.from-down.to
    const delta=Object.fromEntries(columns.map(m=>[m,up&&down?((up.delta[m]||0)-(down.delta[m]||0))/2:up?up.delta[m]||0:-(down.delta[m]||0)]))
    rows.push({key,label:labels[key]||key,size,step:'+'+Number(size.toPrecision(3)),delta})
  }
  const cells=rows.map(r=>({label:r.label,step:r.step,values:columns.map(m=>{
    const rule=v.limits.find(l=>l.metric===m),d=r.delta[m]
    // For a limit the best point misses: whether raising or lowering this input moves it the right way.
    const way=tiny(d)?'':((rule.bound==='min')===(d>0))?'raise':'lower'
    return {text:signed(d),mark:failing.has(m)?way:''}
  })}))
  for(const r of never){
    const best=rows.map(row=>[row,row.delta[r.metric]||0]).sort((a,b)=>Math.abs(b[1])-Math.abs(a[1]))[0]
    if(best&&!tiny(best[1])){
      // Written in the direction that helps: the input step takes the sign that moves the limit the right way.
      const up=(r.bound==='min')===(best[1]>0)
      lines.push('Strongest input for '+name(r.metric)+': '+best[0].label+' · '+signed(up?best[1]:-best[1])+unit(r.metric)+' for a step of '+(up?'+':'−')+Number(best[0].size.toPrecision(3)))
    }else if(rows.length)lines.push('No input moves '+name(r.metric)+' near the best point')
  }
  return {state:v.state,title,lines,limits,columns:columns.map(m=>name(m)+(unit(m)?' ·'+unit(m):'')),cells}
}
// The tested points against two limits at once: where the allowed corner is and how the points trade one measurement for the other.
function searchChart(report){
  const s=report.search,v=s?.verdict
  let metrics=[...new Set((v?.limits||[]).map(r=>r.metric))]
  const start=report.options?.[0]?.test?.readings
  const points=[...(start?[{values:s.start,readings:start,start:true}]:[]),...(s?.points||[]).filter(p=>p.test?.readings).map(p=>({values:p.values,readings:p.test.readings,passed:p.test.passed}))]
  // A measurement that is the same at every point has nothing to show on an axis.
  metrics=metrics.filter(m=>{
    const values=points.map(p=>p.readings[m]).filter(Number.isFinite)
    return values.length&&Math.max(...values)-Math.min(...values)>1e-9
  })
  if(metrics.length<2||points.length<4)return null
  const name=k=>typeof metricName==='function'?metricName(k):k
  const unit=k=>typeof metricUnit==='function'&&metricUnit(k)?' ('+metricUnit(k)+')':''
  const word=typeof say==='function'?say:text=>text
  const n=x=>String(Number(x.toPrecision(4))).replace('-','−')
  const key=x=>JSON.stringify(x)
  const best=s.best?points.find(p=>!p.start&&key(p.values)===key(s.best.values)):null
  // The two limits fewest points met open first: that is where the trade is.
  const hard=[...metrics].sort((a,b)=>Math.min(...v.limits.filter(r=>r.metric===a).map(r=>r.met))-Math.min(...v.limits.filter(r=>r.metric===b).map(r=>r.met)))
  let ax=hard[0],ay=hard[1],pinned=null,at=null
  const ns='http://www.w3.org/2000/svg',W=760,H=360,X0=64,X1=W-24,Y0=20,Y1=H-48
  const tag=(type,attrs={},text='')=>{
    const node=document.createElementNS(ns,type)
    for(const [k,val] of Object.entries(attrs))node.setAttribute(k,val)
    if(text!=='')node.textContent=text
    return node
  }
  const svg=tag('svg',{viewBox:`0 0 ${W} ${H}`,role:'img',tabindex:0}),tip=el('div','','rfTip'),stage=group('rfStage',svg,tip),picked=el('p','','searchPicked')
  const pick=(label,get,set)=>{
    const select=el('select')
    select.ariaLabel=label
    for(const m of metrics)select.add(new Option(name(m),m))
    select.value=get()
    select.onchange=()=>{set(select.value);draw()}
    return select
  }
  const selX=pick('Horizontal axis',()=>ax,m=>{if(m===ay){ay=ax;selY.value=ay}ax=m})
  const selY=pick('Vertical axis',()=>ay,m=>{if(m===ax){ax=ay;selX.value=ax}ay=m})
  const keyEntry=(cls,text)=>{
    const entry=el('span',text,'rfKey')
    entry.prepend(el('i','',cls))
    return entry
  }
  const edge=keyEntry('far','Beyond this view, drawn on its edge')
  const box=group('rfPlot searchChart',group('row',el('b','Tested points against two limits'),group('rfViews',selY,el('span','against'),selX)),stage,
    group('rfKeys',...(points.some(p=>p.passed)?[keyEntry('ok','Meets every limit')]:[]),keyEntry('miss','Misses a limit'),keyEntry('zone','Both of these limits met'),edge),picked)
  let place=[]
  function scale(metric,a,b){
    const values=points.map(p=>p.readings[metric]).filter(Number.isFinite),rules=v.limits.filter(r=>r.metric===metric)
    // A few wild points must not squeeze the rest: the view keeps the limits and the bulk of the points, and the others sit on its edge.
    const sorted=[...values].sort((p,q)=>p-q),q1=sorted[Math.floor((sorted.length-1)*.25)],q3=sorted[Math.ceil((sorted.length-1)*.75)],reach=1.5*(q3-q1||1)
    let lo=Math.min(Math.max(sorted[0],q1-reach),...rules.map(r=>r.limit)),hi=Math.max(Math.min(sorted.at(-1),q3+reach),...rules.map(r=>r.limit))
    const pad=(hi-lo||1)*.07
    lo-=pad
    hi+=pad
    return {lo,hi,rules,at:x=>a+(Math.min(hi,Math.max(lo,x))-lo)/(hi-lo)*(b-a),out:x=>x<lo||x>hi}
  }
  function draw(){
    const sx=scale(ax,X0,X1),sy=scale(ay,Y1,Y0)
    svg.replaceChildren()
    svg.setAttribute('aria-label',word(name(ay))+' against '+word(name(ax))+' for '+points.length+' tested points. Arrow keys move through the points and Enter keeps one.')
    // The corner where both limits are met.
    const span=sc=>{
      let lo=sc.lo,hi=sc.hi
      for(const r of sc.rules){
        if(r.bound==='min')lo=Math.max(lo,r.limit)
        else hi=Math.min(hi,r.limit)
      }
      if(lo>hi)return [0,0]
      const a=sc.at(lo),b=sc.at(hi)
      return [Math.min(a,b),Math.max(a,b)]
    }
    const [zx0,zx1]=span(sx),[zy0,zy1]=span(sy)
    svg.append(tag('rect',{x:X0,y:Y0,width:X1-X0,height:Y1-Y0,fill:'#fff',stroke:'#e3e7f2'}),
      tag('rect',{x:zx0,y:zy0,width:Math.max(0,zx1-zx0),height:Math.max(0,zy1-zy0),fill:'#2f8f5b',opacity:.12}))
    for(const [sc,horizontal] of [[sx,true],[sy,false]]){
      const {step,out}=rfSteps(sc.lo,sc.hi,5)
      for(const t of out){
        const q=sc.at(t)
        svg.append(horizontal?tag('line',{x1:q,x2:q,y1:Y0,y2:Y1,stroke:'#eef0f6'}):tag('line',{x1:X0,x2:X1,y1:q,y2:q,stroke:'#eef0f6'}),
          horizontal?tag('text',{x:q,y:Y1+16,'text-anchor':'middle','font-size':12,fill:'#586383'},n(Math.abs(t)<step/1e6?0:t)):tag('text',{x:X0-8,y:q+4,'text-anchor':'end','font-size':12,fill:'#586383'},n(Math.abs(t)<step/1e6?0:t)))
      }
      for(const r of sc.rules){
        const q=sc.at(r.limit),label=word('limit')+' '+(r.bound==='min'?'≥ ':'≤ ')+n(r.limit)
        svg.append(horizontal?tag('line',{x1:q,x2:q,y1:Y0,y2:Y1,stroke:'#131837','stroke-width':1.5,'stroke-dasharray':'6 4'}):tag('line',{x1:X0,x2:X1,y1:q,y2:q,stroke:'#131837','stroke-width':1.5,'stroke-dasharray':'6 4'}),
          horizontal?tag('text',{x:q+(q>X1-90?-6:6),y:Y0+13,'text-anchor':q>X1-90?'end':'start','font-size':12,'font-weight':600,fill:'#131837'},label):tag('text',{x:X1-6,y:q+(q<Y0+22?15:-6),'text-anchor':'end','font-size':12,'font-weight':600,fill:'#131837'},label))
      }
    }
    svg.append(tag('text',{x:(X0+X1)/2,y:H-8,'text-anchor':'middle','font-size':12,fill:'#586383'},word(name(ax))+unit(ax)),
      tag('text',{x:X0,y:13,'font-size':12,fill:'#586383'},word(name(ay))+unit(ay)))
    place=points.map(p=>[sx.at(p.readings[ax]),sy.at(p.readings[ay])])
    let outside=0
    points.forEach((p,i)=>{
      if(!Number.isFinite(place[i][0]+place[i][1]))return
      const on=i===at||i===pinned,far=sx.out(p.readings[ax])||sy.out(p.readings[ay]),ink=p.passed?'#2f8f5b':'#257de0'
      outside+=far
      // A point beyond the view is drawn hollow on the edge it left by.
      svg.append(tag('circle',{cx:place[i][0],cy:place[i][1],r:on?7:p.start||p===best?6:4.5,fill:far?'#fff':ink,'fill-opacity':far||on||p.start||p===best?1:.72,stroke:on?'#131837':far?ink:'#fff','stroke-width':on?2:1.5}))
    })
    edge.hidden=!outside
    for(const [p,label] of [[points.find(q=>q.start),'Starting point'],[best,'Best point']]){
      if(!p)continue
      const [px,py]=place[points.indexOf(p)]
      svg.append(tag('text',{x:px+(px>X1-60?-10:10),y:py-9,'text-anchor':px>X1-60?'end':'start','font-size':12,'font-weight':600,fill:'#131837',stroke:'#fff','stroke-width':3,'paint-order':'stroke'},word(label)))
    }
    const shown=at??pinned
    if(shown==null)tip.hidden=true
    else{
      const p=points[shown],[px]=place[shown]
      tip.hidden=false
      // The two axes, then any other limit this point misses.
      const shownMetrics=[ay,ax,...metrics.filter(m=>m!==ax&&m!==ay&&!v.limits.filter(r=>r.metric===m).every(r=>r.bound==='min'?p.readings[m]>=r.limit:p.readings[m]<=r.limit))]
      tip.replaceChildren(el('b',p.start?'Starting point':p===best?'Best point':p.passed?'Meets every limit':'Tested point'),...shownMetrics.map(m=>{
        const rule=v.limits.filter(r=>r.metric===m),value=p.readings[m]
        const ok=rule.every(r=>r.bound==='min'?value>=r.limit:value<=r.limit)
        const row=group('rfTipRow',el('i'),el('span',name(m)),el('strong',Number.isFinite(value)?n(value):'—'),el('em',ok?'✓':'✗'))
        row.firstChild.style.background=m===ax||m===ay?'#257de0':'transparent'
        return row
      }))
      tip.style.left=px>W*.55?'':'calc('+(px/W*100).toFixed(1)+'% + 14px)'
      tip.style.right=px>W*.55?'calc('+(100-px/W*100).toFixed(1)+'% + 14px)':''
    }
    const labels=Object.fromEntries((state.assistant_params?.[report.bench]||[]).map(([k,label])=>[k,label]))
    picked.replaceChildren()
    if(pinned!=null)picked.append(el('b','Inputs of the kept point'),el('span',Object.entries(points[pinned].values).map(([k,val])=>(labels[k]||k)+': '+n(val)).join(' · ')))
    else picked.append(el('span','Move over a point to read it. Click one to keep its inputs on screen.'))
  }
  const nearest=event=>{
    const r=svg.getBoundingClientRect(),px=(event.clientX-r.left)/r.width*W,py=(event.clientY-r.top)/r.height*H
    let hit=null,far=24**2
    place.forEach(([qx,qy],i)=>{
      const d=(qx-px)**2+(qy-py)**2
      if(d<far){far=d;hit=i}
    })
    return hit
  }
  svg.addEventListener('pointermove',event=>{at=nearest(event);draw()})
  svg.addEventListener('pointerleave',()=>{at=null;draw()})
  svg.addEventListener('click',event=>{const hit=nearest(event);pinned=hit===pinned?null:hit;draw()})
  svg.addEventListener('keydown',event=>{
    if(!['ArrowLeft','ArrowRight','Enter','Escape'].includes(event.key))return
    event.preventDefault()
    if(event.key==='Enter')pinned=at===pinned?null:at
    else at=event.key==='Escape'?null:((at??-1)+(event.key==='ArrowRight'?1:-1)+points.length)%points.length
    draw()
  })
  draw()
  return box
}
function searchNote(report){
  const f=searchFinding(report)
  if(!f)return null
  const box=group('searchNote '+f.state)
  box.setAttribute('role','note')
  box.append(el('b',f.title),...f.lines.map(text=>el('p',text)))
  for(const r of f.limits)box.append(line(r.name+' · limit '+r.need,r.text))
  if(f.cells.length&&f.columns.length){
    const table=el('table'),head=el('tr')
    head.append(el('th','Input'),el('th','Step'),...f.columns.map(c=>el('th',c)))
    table.append(head)
    for(const r of f.cells){
      const tr=el('tr')
      tr.append(el('th',r.label),el('td',r.step),...r.values.map(c=>{
        const td=el('td',c.text+(c.mark==='raise'?' ↑':c.mark==='lower'?' ↓':''),c.mark)
        if(c.mark)td.title=c.mark==='raise'?'Raising this input moves a missed limit the right way':'Lowering this input moves a missed limit the right way'
        return td
      }))
      table.append(tr)
    }
    const wrap=group('searchMoves',el('small','What a small step up in one input changes near the best point. For a missed limit, ↑ means raising the input helps and ↓ means lowering it helps.'),table)
    box.append(wrap)
  }
  const chart=searchChart(report)
  if(chart)box.append(chart)
  box.append(el('small','A search is not a proof. It says what these points reached.'))
  return box
}
// Limits that no tested point has met on this test setup, and what that says about the next step.
function progressNote(state,bench){
  if(!state)return null
  const box=group('stalled'),show=v=>Number(v.toPrecision(4))
  const stuck=state.untried.length?[]:state.limits.filter(rule=>!rule.moved)
  box.setAttribute('role','note')
  box.append(el('b',stuck.length?'These inputs cannot fix this design':'No tested point meets every limit yet'),
    el('p',state.points+' different points were tested on this setup. None met these limits.'))
  for(const rule of state.limits){
    const name=typeof metricName==='function'?metricName(rule.metric):rule.metric
    box.append(line(name+' · limit '+(rule.bound==='min'?'≥ ':'≤ ')+rule.limit,
      'best '+show(rule.best)+' · range '+show(rule.low)+' to '+show(rule.high)+(rule.moved?'':' · barely moves')))
  }
  if(state.untried.length)box.append(el('p','Not changed yet: '+state.untried.join(' · ')+'. Ask for these to change before more small steps.'))
  else{
    box.append(stuck.length?el('p','Every input was changed and the measurements marked “barely moves” stayed where they were. More requests of this kind will not help. The circuit has to change.','caution'):
      el('p','The inputs move these measurements but have not reached the limits. Try a larger change or another circuit.'))
    box.append(el('p',activeBlock()?.bench?'A model run from Runs can edit the whole source.':
      'To let a model edit the whole source, choose Use '+benchName(bench)+' in the design brief, then start a run from Runs.'))
  }
  return box
}
// A stuck option next to the verified example that passes the same fixed test.
function referenceWords(data){
  const name=m=>metricLabel(m)?metricName(m):m,sign=r=>r.bound==='min'?'≥ ':'≤ '
  return {
    limits:data.limits.map(r=>[name(r.metric)+' · limit '+sign(r)+amount(r.metric,r.limit),amount(r.metric,r.mine),amount(r.metric,r.theirs)]),
    goal:[name(data.goal.metric),amount(data.goal.metric,data.goal.mine),amount(data.goal.metric,data.goal.theirs)],
    out:data.rows.filter(r=>!r.reach).map(r=>r.part),
    rows:data.rows.map(r=>[r.part,r.mine||'none',r.theirs||'none',[r.reach?'Adjust the inputs':'Edit the source',r.moved?'connected differently':''].filter(Boolean).join(' · ')])
  }
}
// A request that ran out of time. Reports saved by earlier versions only have the words.
const lateReport=report=>!!report&&(report.late||report.error==='The model timed out. Try a shorter request.')
// Runs saved by earlier versions advise to relax a limit that Studio keeps fixed.
function nextWords(report){
  return /^Relax the limit no point met/.test(report.next||'')?'Change the circuit. These inputs did not reach every limit and more points of this kind are unlikely to help.':report.next
}
function referencePanel(report,index){
  const opt=report.options[index],host=group('referencePanel searchNote pass')
  host.hidden=true
  if(report.stage!=='Complete'||!isRF(report.bench)||!opt?.source||opt.test?.passed!==false||!state.tasks?.[report.bench])return host
  const load=()=>api('assistant-reference',{id:report.id,index,settings:rfSettings(report,index)})
  function show(data){
    if(!data)return
    if(data.stale){
      host.className='referencePanel caution'
      host.replaceChildren(el('p',data.stale))
      host.hidden=false
      return
    }
    const words=referenceWords(data),table=el('table'),parts=el('table')
    const fill=(where,head,rows,own)=>{
      const top=el('tr')
      top.append(...head.map(text=>el('th',text)))
      where.append(top,...rows.map(cells=>{
        const tr=el('tr')
        tr.append(...cells.map((text,i)=>el(i?'td':'th',text,own&&i===3&&words.out.includes(cells[0])?'raise':'')))
        return tr
      }))
    }
    fill(table,['Measurement','Option '+optionLetter(index),'Verified example'],[...words.limits,words.goal])
    fill(parts,['Part','Option '+optionLetter(index),'Verified example','Required change'],words.rows,true)
    const full=el('details')
    full.append(el('summary','Parts that differ: '+words.rows.length),group('searchMoves',parts))
    const start=button('Start a design from the example',async()=>{
      const b=activeBlock(),scope=project
      start.disabled=true
      try{
        const checked=await load()
        if(scope!==project||b.id!==activeBlock()?.id)return
        if(checked?.archive!==data.archive)throw Error('Example changed. Reopen this report.')
        const made=await api('new-block',{name:(b.name+' · example circuit').slice(0,96),brief:b.brief,choice:'auto',parent:b.id})
        await api('bind',{block:'',key:made,bench:report.bench})
        await api('import-design',{block:made,task:report.bench,body:data.source})
        if(project===scope)await openBlock(made,'Overview')
      }finally{start.disabled=false}
    },'primary')
    host.replaceChildren(el('b','The verified example meets every limit of this test'),
      el('p',words.out.length?'Edit the source for '+words.out.join(', ')+'.':'Each listed change has an adjustable input.'),
      group('searchMoves',table),full,row(start),
      el('small','The new design keeps this one as it is. From there you can check it here or let a model edit the whole circuit.'))
    host.hidden=false
  }
  load().then(show).catch(error=>show({stale:error.message}))
  return host
}
// A description of a digital circuit becomes something to test on the Verilog page of its block.
// The chosen option is the goal there, unless files are already being edited.
const digitalConcept=report=>{const b=activeBlock();return !!b&&!b.bench&&b.group==='Digital'&&!report.bench}
async function writeInVerilog(report,index){
  const b=activeBlock(),opt=report.options[index],scope={project,block:b.id}
  const current=()=>scope.project===project&&b.id===activeBlock()?.id
  const data=await api('hdl-read',scope)
  if(!current())return
  if(!data.draft.design.trim()&&!data.draft.bench.trim()){
    const goal=((b.brief||report.prompt||'')+'\n\nChosen design: '+opt.name+'. '+opt.reason).trim().slice(0,8000)
    await api('hdl-save',{...scope,base_version:data.draft_version,draft:{...data.draft,goal}})
  }
  if(current())return openBlock(b.id,'Verilog')
}
function splitOption(report,index){
  const opt=report.options[index],items=group('splitItems')
  const fields=opt.blocks.map(name=>{
    const field=inputFor('Block name',name.slice(0,96))
    items.append(field)
    return field
  })
  const create=button('Create block briefs',async()=>{
    const names=fields.map(f=>f.value.trim()).filter(Boolean)
    if(!names.length)return fields[0].focus()
    create.disabled=true
    try{
      await api('split-option',{id:report.id,index,names})
      $('modal').close()
      await openBlock()
    }finally{create.disabled=false}
  },'primary')
  modal('Break into blocks',el('p','Edit the proposed signal path to name the blocks you want. Clear a name to skip it. Each new brief stays under this design. You can connect versions later in System.'),items,create)
}
function comparison(report){
  const [a,b]=report.options
  const lines=group('comparison')
  const header=row(el('b','What changed'),el('b','A'),el('b','B'))
  lines.append(header)
  const labels=Object.fromEntries((state.assistant_params[report.bench]||[]).map(([k,label])=>[k,label]))
  const add=(name,x,y)=>lines.append(row(el('span',name),el('b',String(x)),el('b',String(y))))
  for(const [k,v] of Object.entries(a.values))if(v!==b.values[k])add(labels[k]||k,v,b.values[k])
  const measures=[]
  for(const [k,v] of Object.entries(a.test?.readings||{})){
    const w=b.test?.readings?.[k]
    if(Number.isFinite(v)&&Number.isFinite(w))measures.push([k,Number(v.toPrecision(6)),Number(w.toPrecision(6))])
  }
  if(a.result?.waves&&b.result?.waves){
    const voltage=o=>o.result.estimate==null?'Outside range':o.result.estimate.toFixed(4)
    measures.unshift(['Estimated control (V)',voltage(a),voltage(b)])
  }
  for(const args of measures.slice(0,4))add(...args)
  if(lines.children.length===1)return null
  const box=el('details')
  box.append(el('summary',measures.length>4?'Compare inputs and key measurements':'Compare options side by side'),lines)
  return box
}

const standsTab='Where it stands'
// A finished report opens on the version that passed its test when the first one did not.
// The result that opens first: what a search found, or the first option that passes.
const passingOption=report=>Math.max(0,report?.options?.[1]?.name==='Best point found'&&report.options[1].test?.passed?1:report?.options?.[0]?.test?.passed?0:report?.options?.findIndex(o=>o.test?.passed)??0)
function assistantResult(host,report,follow,view,compare,select,search,retry){
  host.replaceChildren()
  if(!report)return
  if(!report.options)return
  const sections=group('reportSections'),content=group('assistOption'),options=group('assistChoices')
  sections.setAttribute('role','group')
  sections.ariaLabel='Report sections'
  // The step named on the page starts from the best version, which may belong to an earlier run.
  async function takeStep(next,s){
    const best=s.best||{},here=best.report===report.id
    if(next.go==='plan')return openBlock('','Plan')
    if(next.go==='part')return openBlock(s.part.id)
    if(next.go==='curves')return visitSection('Simulation')
    if(next.go==='split')return splitOption(report,view.index)
    if(next.go==='verilog')return writeInVerilog(report,view.index)
    if(next.go==='retry')return retry(s.broken.report,s.bench)
    // The version that a run or a layout starts from: the circuit a model changed, or the best numbers.
    const start=s.remade?.leads?{job:s.remade.job}:best.report&&best.values?{report:best.report,values:best.values}:null
    if(next.go==='circuit'){
      if(!state.tasks?.[s.bench]||!activeBlock()?.bench)return visitSection('Summary')
      visit('Overview')
      startFrom=start
      $('prompt').value=storyChange(s)
      if(Number($('iters').value)<3)$('iters').value=3
      dirty()
      return $('prompt').focus()
    }
    if(next.go==='results'){selectedJob=s.remade.job;return visit('Runs')}
    if(next.go==='source'||next.go==='chips'){
      const section=next.go==='chips'?'Simulation':'Circuit'
      // The chips of another version, such as the one a search with room found, are on its own report.
      const at=next.at||best
      if(at.report!==report.id)return host.closest('.designWorkspace').querySelector('[data-role=reports]').onchange(at.option??0,at.report,section)
      view.index=at.option??view.index
      select(view.index)
      await visitSection(section)
      if(next.go==='chips')content.querySelector('.chipPanel')?.scrollIntoView({block:'center'})
      return
    }
    if(next.go==='built'){
      selectedBuild=s.built.id
      selectedJob=s.built.job
      return visit(isRF(s.bench)?'RF results':'Layout')
    }
    if(next.go==='layout'){
      // A layout is built from a checkpoint: the run a model made, or one local check of the best version.
      selectedBuild=''
      if(s.remade?.leads)selectedJob=s.remade.job
      else{
        selectedJob=await keepVersion(start)
        if(isRF(s.bench))exportNext=selectedJob
      }
      return visit(isRF(s.bench)?'RF results':'Layout')
    }
    // A version tested by hand lives in the form of its test, not in a report.
    if(best.manual){
      if(next.go==='use')return useInSystem(best.report,'study')
      studyDrafts.set(draftKey(project,s.bench),{...best.values,...next.set})
      return visit('Overview')
    }
    if(next.go==='use')return useInSystem(best.report,optionLetter(best.option))
    // With no version that worked, the change starts from the numbers that failed.
    if(!s.best||s.broken?.all&&next.go==='adjust'&&!next.set){
      const id=s.broken?.report||s.tested
      return compare(id===report.id?report:(await api('assistant-history',{id})).report,0)
    }
    const from=here?report:(await api('assistant-history',{id:best.report})).report
    // The best version of a search is no option of its report: its numbers are written into a new test.
    // Its neighbour in the new test is the option that the search started from.
    if(best.option==null)return compare(from,from.search?.from??Math.max(0,from.options.findIndex(o=>o.source)),{...best.values,...next.set})
    return next.go==='search'&&search?search(from,best.option,next.room):compare(from,best.option,next.set&&{...best.values,...next.set})
  }
  async function showStory(){
    const stamp=revision
    host.querySelector('.reportLead')?.remove()
    for(const entry of sections.children)entry.setAttribute('aria-pressed',String(entry.dataset.section===view.section))
    let told
    try{told=await api('story')}
    catch(error){told=null;if(stamp===revision&&view.section===standsTab)content.replaceChildren(el('p',error.message,'caution'))}
    if(!told||stamp!==revision||view.section!==standsTab)return
    content.replaceChildren(storyPanel(told,state.assistant_params[told.bench]||[],takeStep,report.stage==='Complete'?text=>follow(report,null,null,text):null,!['Complete','Stopped','Incomplete','Interrupted'].includes(report.stage),job=>{selectedJob=job;return visit('Runs')}))
    if(told.running)setTimeout(()=>{if(stamp===revision&&host.isConnected&&view.section===standsTab)showStory()},5000)
  }
  const draw=()=>{
    const opt=report.options[view.index],test=opt.test,params=opt.values
    const actions=row()
    const concept=!Object.keys(params).length
    const next=button('Ask for a change to '+optionLetter(view.index),()=>follow(report,view.index),'primary')
    const [verdict,evidence,guide]=designOutcome(report,opt)
    const proceed=group('decision')
    const choices=row(next)
    const done=report.stage==='Complete'
    next.disabled=!done&&report.stage!=='Incomplete'&&report.stage!=='Stopped'&&report.stage!=='Interrupted'
    if(done){
      const index=view.index
      const ask=partQuestion({part:'Option '+optionLetter(index),design:opt.name,role:opt.reason,
        connections:opt.blocks,values:params,status:verdict,measurements:test?.readings||{},...testedWith(report,index)},
        'Which tradeoff matters most for this option?', [report.id,index,'option'],
        (part,check)=>follow(report,index,{part,check}))
      ask.textContent='Ask about '+optionLetter(index)
      choices.append(ask)
    }
    if(done&&!concept&&(opt.result||opt.source)&&(!activeBlock()?.bench||activeBlock().bench===report.bench))choices.append(button('Change numbers and test',()=>compare(report,view.index)))
    if(search&&(done||report.stage==='Stopped')&&!concept&&opt.source&&state.tasks?.[report.bench]&&(!activeBlock()?.bench||activeBlock().bench===report.bench))choices.append(button('Search locally',()=>search(report,view.index)))
    if(done){
      if(concept&&digitalConcept(report)){
        next.classList.remove('primary')
        choices.prepend(button('Write '+optionLetter(view.index)+' in Verilog and test it',()=>writeInVerilog(report,view.index),'primary'))
      }
      if(concept)choices.append(button('Break into blocks',()=>splitOption(report,view.index)))
      choices.append(button('Use in system',()=>useInSystem(report.id,optionLetter(view.index)),'link'))
    }
    const assessment=el('details')
    assessment.append(el('summary',verdict),...evidence.split('\n').map(text=>el('p',text)),el('p',guide))
    if(opt.reused)assessment.append(el('small','Measured in the run of '+reportDate(opt.reused)+' with the same inputs and test setup. Not simulated again.'))
    assessment.open=!!test?.error||test?.passed===false||concept
    proceed.append(choices,assessment)
    for(const entry of sections.children)entry.setAttribute('aria-pressed',String(entry.dataset.section===view.section))
    for(const [i,item] of [...options.children].entries())item.setAttribute('aria-pressed',String(i===view.index))
    host.querySelector('.reportLead')?.remove()
    content.replaceChildren()
    options.hidden=view.section===standsTab
    if(view.section===standsTab)return showStory()
    options.classList.toggle('overview',view.section==='Summary')
    if(view.section==='Summary'){
      const lead=group('reportLead')
      const count=report.options.filter(o=>o.test&&!o.test.error).length
      const ownSearch=report.name==='local-search'&&report.search?.verdict
      const headline=ownSearch?'Local search · Points tested: '+report.search.verdict.points:concept?'Concepts only · no simulation ran':count===2?'Both options were simulated':count+' of 2 options tested'
      lead.append(el('h2',headline))
      if(concept)lead.append(el('p',evidence+' '+guide,'caution'))
      else if(count===2)lead.append(el('p',report.bench==='vco'?'Each option was simulated at nine control voltages. The range tells you whether the target is reachable under these test conditions.':benchDesc(report.bench)||'Review local measurements before choosing a design.'))
      else lead.append(el('p',report.stage==='Complete'?'Open each option to check what failed.':report.stage))
      lead.append(el('small',ownSearch?'A is the starting point and B the best point the search found. Select one to review it or continue.':'Select A or B to see how it works, review evidence or continue.'))
      const found=searchNote(report)
      if(found&&!ownSearch)lead.append(el('p','Neither option met the limits, so Studio searched around option '+optionLetter(report.search.from??0)+' on this computer.'))
      if(found)lead.append(found)
      if(found&&!ownSearch&&report.search.best)lead.append(button('Continue from the best point',()=>follow(report,null,null,
        'Continue from the best point of the local search: '+Object.entries(report.search.best.values).map(([k,v])=>k+'='+v).join(', ')+'. Say what holds back the limits no point met and propose two options that address them.'),'link'))
      const stalled=found?null:progressNote(report.progress,report.bench)
      if(stalled)lead.append(stalled)
      const failing=report.options.findLastIndex(o=>o.test?.passed===false&&o.source)
      if(failing>=0&&!report.options.some(o=>o.test?.passed))lead.append(referencePanel(report,failing))
      if(report.previous){
        const back=button('Open prior '+(report.previous_option==null?'report':'option '+optionLetter(report.previous_option))+' · '+reportDate(report.previous),()=>{
          const saved=host.closest('.designWorkspace').querySelector('[data-role=reports]')
          saved.value=report.previous
          if(saved.value)saved.onchange(report.previous_option)
        },'link')
        lead.append(back)
      }
      host.insertBefore(lead,options)
      const advice=report.recommendation||report.design
      const short=advice.match(/^.{1,260}?[.!?](?=\s|$)/)?.[0]
      if(short)content.append(el('h3',report.recommendation?'Suggested direction':'Approach'),el('p',short))
      const compare=comparison(report)
      if(compare)content.append(compare)
      if(short!==advice){
        const full=el('details')
        full.append(el('summary',report.recommendation?'Read the full recommendation':'Read the full approach'),el('p',advice))
        content.append(full)
      }
      if(report.research?.length){
        const papers=el('details')
        papers.append(el('summary','Papers to look for'),el('p','Review the search terms before sending them to Crossref.'))
        for(const query of report.research)papers.append(button(query+' ↗',()=>{
          assistantQuery.set(blockId,query)
          visit('Research')
          $('content').querySelector('input[type=search]')?.focus()
        },'link'))
        content.append(papers)
      }
      const context=el('details')
      context.append(el('summary','Request and sources'),el('p',report.prompt,'briefText'))
      if(report.recommendation)context.append(el('p',report.design))
      context.append(el('p',report.evidence))
      report.files.forEach((name,i)=>context.append(el('p','[R'+(i+1)+'] '+name)))
      content.append(context,button('Download report',()=>saveFile(JSON.stringify(report,null,2),report.id+'.json','application/json'),'link'))
      return
    }
    content.append(proceed)
    if(view.section==='Circuit'){
      const selected=view.index
      // The circuit that comes with the test has no proposed path: its source says what it is.
      const installed=opt.blocks?.join()==='Input,Circuit,Output'
      const draftCheck=done?(part,check)=>follow(report,selected,{part,check}):null
      // The same rule as "Change numbers and test": a tested option whose test still belongs to this design.
      const adjust=done&&!concept&&(opt.result||opt.source)&&(!activeBlock()?.bench||activeBlock().bench===report.bench)?values=>compare(report,selected,values):null
      if(report.bench==='vco'&&params.cap){
        content.append(vcoSheet(params,report,view.index,view,draftCheck,adjust),el('p','IHP SG13G2 · 27 °C · Ideal tail, lumped passives and pulsed startup. The layout remains unverified.'))
      }else if(rfDrawings[rfFamily(report.bench)]&&!concept){
        const path=el('details')
        path.append(el('summary','Signal path proposed by the model'),pathInspector(report,view.index,draftCheck))
        content.append(rfCircuit(fullValues(report.bench,params),report,view.index,view,draftCheck,adjust),
          el('p',rfSheet(report.bench).note+' Highlighted values are the inputs the Assistant can change. Layout and extracted parasitics remain unverified.'),path)
      }else if(!installed)content.append(pathInspector(report,view.index,draftCheck))
      const labels=Object.fromEntries((state.assistant_params[report.bench]||[]).map(([k,label])=>[k,label]))
      if(Object.keys(params).length)content.append(group('studyStats',...Object.entries(params).map(([k,v])=>reading(labels[k]||k,v))))
      const why=el('details')
      why.open=concept
      why.append(el('summary','How this design works'),el('p',opt.reason))
      const notes=sourceNotes(opt.source)
      if(notes)why.append(el('p',notes),el('small','From the notes of the source. A model can change the circuit without changing them.'))
      content.append(why)
      if(opt.source){
        actions.append(button('Download '+opt.filename,()=>saveFile(opt.source,opt.filename,'text/plain')))
        if(opt.filename.endsWith('.spice'))actions.append(drawButton(()=>({text:opt.source}),'Schematic of option '+optionLetter(view.index)))
        const source=detail('Candidate source',opt.source)
        source.open=installed
        content.append(source)
      }

    }else{
      if(concept||test?.error)return
      if(opt.result){
        const plots=group('studyResult')
        content.append(el('small',opt.result.model),plots)
        plotStudy(plots,opt.result)
      }else if(test){
        content.append(el('h3','Measurements'),measureList(report,view.index))
        const each=cornerTable(test.readings,test.corners,opt.evaluation?.limits??Object.fromEntries((state.tasks?.[report.bench]?.constraints||[]).map(r=>[r.metric,r])))
        if(each)content.append(el('h3','The value in each condition'),each)
        const sweep=responsePanel(report,view.index)
        if(sweep)content.append(el('h3','Frequency response'),sweep)
        const device=devicePanel(report,view.index)
        if(device)content.append(el('h3','Start from the transistor'),device)
        const index=view.index
        if((rfDrawings[rfFamily(report.bench)]||isMatched(report.bench))&&opt.source&&state.tasks?.[report.bench])content.append(optionChips(report,index))
      }else content.append(el('p','No result available yet.'))
    }
    if(actions.children.length)content.append(actions)
  }
  function visitSection(next){
    view.section=next
    draw()
    host.parentElement.scrollTop=0
  }
  const views=[standsTab,'Circuit','Simulation','Summary']
  const concepts=report.options.every(o=>!Object.keys(o.values).length)
  if(concepts&&view.section==='Simulation')view.section='Circuit'
  for(const name of views){
    if(concepts&&name==='Simulation')continue
    const label=name==='Circuit'&&!drawn(report)?'Design':name==='Simulation'&&!report.options.some(o=>o.result)?'Results':name
    const section=button(label,()=>visitSection(name))
    section.dataset.section=name
    sections.append(section)
  }
  for(const [i,opt] of report.options.entries()){
    const test=opt.test
    const status=test?.error?'Simulation failed':test?.passed===false?missNames(test.failed):test?.passed?'Checks passed':opt.result?.waves?(opt.result.estimate==null?'Outside range':'Target in range'):opt.result?'Simulated':Object.keys(opt.values).length?(['Incomplete','Interrupted','Stopped'].includes(report.stage)?'Not tested':'Awaiting test'):'Concept'
    const pick=button('',()=>{
      view.index=i
      select(i)
      if(view.section==='Summary')visitSection('Circuit')
      else draw()
    })
    pick.append(el('b',optionLetter(i)+' · '+opt.name.replace(/^[AB]\s*[·:–—-]\s*/i,'')),el('small',status))
    if(opt.result?.waves){
      const f=opt.result.rows.map(r=>r[1])
      pick.append(el('span',Math.min(...f).toFixed(4)+'–'+Math.max(...f).toFixed(4)+' GHz'),el('small',opt.values.cap+' fF · '+opt.values.tail+' mA'))
    }else if(opt.test?.readings){
      const metric=leadReading(report.bench,opt.test.readings)
      if(metric)pick.append(el('span',(metricLabel(metric)?metricName(metric):metric)+': '+amount(metric,opt.test.readings[metric])))
    }
    options.append(pick)
  }
  host.append(group('resultTabs',sections,button('Design sheet',()=>DesignSheets.assistant(report),'link')),options,content)
  draw()
}

// What the circuit is, in the words that head its source. The lines for people who edit the file stay out.
function sourceNotes(source){
  const lines=[]
  for(const line of (source||'').split('\n')){
    const text=/^\s*(?:\*|\/\/)\s?(.*)$/.exec(line)?.[1]
    if(text==null)break
    if(!/chip tune|A run may|Keep the module/.test(text))lines.push(text.trim())
  }
  const text=lines.join(' ').replace(/^(?:Starting design|Baseline): /,'').trim()
  return text.length>60?say(text[0].toUpperCase()+text.slice(1)):''
}
// The limits and the test behind the numbers of an option, for a question about it.
const testedWith=(report,index)=>{
  const saved=report?.options?.[index]?.evaluation
  return {...(saved?{limits:rfLimits(saved)}:{}),...(state.tasks?.[report?.bench]?{test:report.bench}:{})}
}
// The lines of a request that the person wrote: Studio quotes measurements in its own follow-ups.
const ownWords=(text,suggested)=>{
  if(!suggested)return text
  const given=new Set(suggested.split('\n').map(l=>l.trim()))
  return text.split('\n').filter(l=>!given.has(l.trim())).join('\n').trim()
}
// What every option will be tested against, with the numbers read from the request marked.
function checkedAgainst(review){
  const box=group('checkedAgainst',el('h3','Checked against'))
  const mine=new Map((review.asked?.limits||[]).map(r=>[r.metric+r.bound,r]))
  const list=el('ul')
  const rules=new Map()
  for(const r of review.limits||[])for(const bound of ['min','max'])if(r[bound]!=null){
    const key=r.metric+bound,old=rules.get(key)
    if(!old||(bound==='min'?r[bound]>old.value:r[bound]<old.value))rules.set(key,{metric:r.metric,bound,value:r[bound]})
  }
  for(const [key,r] of [...rules].sort((a,b)=>mine.has(b[0])-mine.has(a[0]))){
    if(r.metric==='illegal_lines')continue
    const line=el('li',storyLimit({metric:r.metric,[r.bound]:r.value}))
    // The test can ask for more than the request does. Then the number is the test's own.
    const own=mine.get(key)
    if(own)line.append(' · ',el('b',own.value===r.value?'from your request':'limit of this test, stricter than yours'),...(own.value===r.value?[]:[' ('+storyBound({[r.bound]:own.value,unit:metricUnit(r.metric)})+')']))
    list.append(line)
  }
  if(list.children.length)box.append(list)
  const asked=review.asked?.conditions||[],held=asked.filter(r=>r.same)
  if(held.length)box.append(el('p',say('Tested as you ask')+': '+held.map(r=>say(r.label)+' '+r.asked).join(' · ')+'.'))
  for(const r of asked)if(!r.same)box.append(el('p',conditionNote(r)+'.','caution'))
  if(review.objective)box.append(el('p',say('Among the versions that pass, the best one is chosen by this goal')+': '+goalText(review.objective)+'.'))
  for(const r of review.asked?.apart||[])box.append(el('p',storyLimit(r)+' · This test does not measure it, so nobody checks it here.','caution'))
  return box.children.length>1?box:''
}
async function assistantPanel(c,b){
  const stamp=revision,key=draftKey(project,'assistant')
  const draft=assistantDrafts.get(key)||{prompt:b.brief,choice:b.choice,name:designProvider()}
  const providerKey=draftKey(project,'provider',blockId,false)
  assistantDrafts.set(key,draft)
  const prompt=el('textarea'),provider=el('select'),status=el('p'),output=group('assistReport'),saved=el('select')
  prompt.ariaLabel='Design request'
  prompt.rows=3
  prompt.maxLength=8000
  lengthNote(prompt)
  prompt.value=draft.prompt
  prompt.placeholder='Describe the circuit, targets and tradeoffs you care about.'
  provider.ariaLabel='Design model'
  provider.dataset.role='model'
  for(const name of ['codex','claude','antigravity'])provider.add(new Option(names[name],name))
  provider.value=draft.name
  const modelButton=button(setupLabel(provider.value),setup,'link assistSetup')
  modelButton.ariaLabel='Model setup'
  saved.ariaLabel='Saved design reports'
  saved.dataset.role='reports'
  status.setAttribute('role','status')
  // Drafts stay in this tab. Changing reports never sends or replaces an edit.
  const inputs=draft.inputs??=new Map()
  const origin=el('select'),chips=group('draftChips'),attached=button('Attach',attach)
  origin.ariaLabel='Starting point for the next request'
  origin.onchange=()=>{
    if(origin.value==='none'){delete draft.previous;delete draft.option}
    else{
      draft.previous=currentReport?.options?view.id:currentReport?.previous
      draft.option=origin.value==='both'?undefined:Number(origin.value)
    }
    if(currentReport?.options&&draft.option!=null&&draft.option!==view.index){
      if(prompt.value===draft.suggested)prompt.value=''
      output.querySelectorAll('.assistChoices button')[draft.option]?.click()
    }
    remember()
    routing.refresh()
  }
  function showFiles(){
    chips.replaceChildren()
    const chip=(name,remove)=>{
      const item=button(name+'  ×',remove,'fileChip')
      item.ariaLabel='Remove '+name
      item.title='Remove '+name+' from this request'
      chips.append(item)
    }
    if(b.origin&&draft.includeParent!==false)chip('Parent option '+optionLetter(b.origin.index),()=>{
      draft.includeParent=false
      showFiles()
    })
    if(files.length>1){
      const summary=button(files.length+' files attached  ›',attach,'fileChip')
      summary.title=files.join('\n')
      summary.ariaLabel='Review '+files.length+' attached files'
      chips.append(summary)
      return
    }
    for(const name of files)chip(name,()=>{
      files=files.filter(n=>n!==name)
      showFiles()
      return rememberFiles()
    })
  }
  function attach(){
    const list=group('assistFiles')
    const entry=(name,checked,change)=>{
      const input=el('input'),label=el('label')
      input.type='checkbox'
      input.checked=checked
      input.onchange=()=>{change(input.checked);showFiles()}
      label.append(input,el('span',name))
      return label
    }
    if(b.origin)list.append(entry('Parent request and selected option',draft.includeParent!==false,value=>{draft.includeParent=value}))
    const builtIn=el('details')
    builtIn.append(el('summary','Built-in guidance'))
    const ordered=[...files,...state.files.filter(name=>!files.includes(name))]
    for(const name of ordered){
      const label=entry(name,files.includes(name),selected=>{
        files=selected?[...new Set([...files,name])]:files.filter(n=>n!==name)
        rememberFiles()
      })
      const target=state.starters.includes(name)&&!files.includes(name)?builtIn:list
      target.append(row(label,button('Read',()=>read(name),'link')))
    }
    if(!list.children.length)list.append(el('p','No project files yet. Add a paper, measurement or note.'))
    if(builtIn.children.length>1)list.append(builtIn)
    modal('Attach to this design',row(button('Upload or write a note',add),button('Copy from another project',()=>reuseLibrary(true)),
      button('Find papers',()=>{$('modal').close();visit('Research')})),
      el('p','Selections are saved for this design. You can review the exact request before sending.'),list,
      button('Done',()=>$('modal').close(),'primary'))
  }
  const baseline=el('select')
  baseline.ariaLabel='Include local simulation results'
  baseline.hidden=true
  baseline.add(new Option('Add simulation',''))
  baseline.onchange=()=>{draft.experiment=baseline.value;remember()}
  const viewKey=JSON.stringify([project,blockId])
  const view=reportViews.get(viewKey)||{section:standsTab,index:0}
  reportViews.set(viewKey,view)
  const routing=designRouting(prompt,draft,route=>{
    remember()
    if(route)start.textContent=state.source?.includes(route.bench)?'Set up the run':route.bench?'Review request':'Review concepts'
    if(route)alone.hidden=!!currentReport?.options||!route.bench||!(state.tasks?.[route.bench]||['vco','mixer','baseband','adc'].includes(route.bench))||!state.assistant_params[route.bench]
  },false,b.expanded?null:async how=>{
    await api(how==='verilog'?'use-verilog':'add-parts',{block:'',key:b.id})
    await (how==='verilog'?openBlock(b.id,'Verilog'):openBlock())
  })
  // The installed circuit can be measured before any model is asked.
  const measure=starter('Simulate the installed circuit now',async()=>{
    if(!prompt.value.trim())return prompt.focus()
    measure.disabled=true
    try{
      const route=await routing.resolve()
      if(!route?.bench||stamp!==revision)return
      const id=await api('assistant-first',{prompt:prompt.value,choice:draft.choice||'auto',settings:route.bench===task?currentSettings():{}})
      if(stamp!==revision)return
      // The design has its test from here on, so its pages open again with the limits and the runs.
      reportViews.set(viewKey,{id,section:standsTab,index:0})
      await openBlock(b.id,'Assistant')
    }finally{measure.disabled=false}
  })
  const alone=group('measureFirst',measure,el('small','It runs on this computer, takes a minute or two and asks no model. You see how far the circuit is from your limits before you send anything.'))
  alone.hidden=true
  function remember(){
    draft.prompt=prompt.value
    inputs.set(draft.report||'',{ready:!!currentReport?.options,prompt:draft.prompt,option:draft.option,previous:draft.previous,
      choice:draft.choice,experiment:draft.experiment,suggested:draft.suggested})
  }
  prompt.oninput=()=>{remember();routing.refresh();start.textContent='Review request'}
  prompt.onkeydown=e=>{
    if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)&&!e.isComposing){e.preventDefault();start.click()}
  }
  function restore(report){
    const id=report?.id||''
    const ready=!!report?.options
    const saved=inputs.get(id)
    if(draft.pending){
      draft.pending=false
      if(draft.previous!==id){delete draft.previous;delete draft.option}
    }else if(saved&&saved.ready===ready)Object.assign(draft,saved)
    else if(ready){
      Object.assign(draft,{prompt:'',previous:id,option:view.index,choice:'auto',experiment:'',suggested:''})
    }else if(id){
      Object.assign(draft,{prompt:report.prompt,previous:report.previous,option:report.previous_option,choice:report.choice||'auto',experiment:'',suggested:''})
    }
    draft.report=id
    prompt.value=draft.prompt||''
    prompt.placeholder=ready?'What should change in the next iteration?':'Describe the design and the targets you care about.'
    baseline.value=draft.experiment||''
    origin.hidden=!ready
    origin.replaceChildren(new Option('Both options','both'),new Option('Option A','0'),new Option('Option B','1'),new Option('No prior report','none'))
    origin.value=!draft.previous?'none':draft.option==null?'both':String(draft.option)
    if(!ready&&draft.previous){
      origin.hidden=false
      origin.replaceChildren(new Option('Prior '+(draft.option==null?'report':'option '+optionLetter(draft.option)),origin.value),new Option('No prior report','none'))
    }
    remember()
    routing.refresh()
  }
  function select(index){
    if(draft.previous===view.id&&draft.option!=null&&draft.option!==index){
      if(prompt.value===draft.suggested)prompt.value=''
      origin.value=String(index)
      origin.onchange()
    }
  }
  function follow(report,index,inspection,text){
    const suggested=text?text:inspection?('Focus on '+inspection.part+' in option '+optionLetter(index)+'. Explore this check or explain what setup is missing.\n\n'+inspection.check):index==null?nextWords(report):optionRequest(report,index)
    if(prompt.value.trim()&&prompt.value!==draft.suggested&&!confirm('Replace your current draft with this suggestion?'))return
    draft.suggested=prompt.value=suggested
    origin.value=index==null?'both':String(index)
    origin.onchange()
    prompt.focus()
    prompt.setSelectionRange(0,0)
    prompt.scrollTop=0
    prompt.scrollIntoView({block:'nearest'})
  }
  const progress=activityBox(),steps=stepTrack()
  const meter=workMeter()
  const ahead=group('searchAhead')
  progress.append(steps,meter,ahead)
  progress.hidden=true
  const stop=button('Stop after this step',async()=>{
    await api('assistant-stop',{id:running})
    stop.disabled=true
    progress.update('Stopping…','The current step will finish first.')
  })
  const live=button('View active run',()=>refresh(running),'link')
  const jump=button('See design ↓',()=>workspace.scrollIntoView({block:'start'}),'link jumpResult')
  const history=group('turnHistory'),tools=group('reportTools',saved,status,live,stop,jump)
  let running='',sequence=0,displayed='',initialized=false,currentReport
  function timeline(report){
    history.replaceChildren()
    if(!report)return
    const local=report.name==='local-check',hunt=report.name==='local-search'
    const prior=report.previous_option==null?'previous report':'option '+optionLetter(report.previous_option)
    const request=local&&!report.previous?report.prompt:local&&report.previous_option==null?'Test the same numbers again':local?'Compare my edits with '+prior:hunt?'Search the inputs around '+prior+' · '+report.search.budget+' tests'+(report.search.room?' · '+say('with room for the differences between chips'):''):report.prompt
    const question=group('userTurn',el('small','You'),el('p',request))
    if(report.previous)question.append(button('From '+prior+'  ↗',()=>saved.onchange(report.previous_option,report.previous),'link'))
    const response=group('modelTurn',el('b',names[report.name]||report.name))
    const info=settingText(report.config,'')
    if(info)response.append(el('small',info))
    if(report.rounds>1)response.append(el('small','Round '+report.round+' of '+report.rounds+(report.round>1?' · sent as approved, without a second review':'')))
    if(report.error)response.append(el('p',report.error,'caution'))
    // A request that ran out of time is sent again with the next longer limit, after the usual review.
    if(lateReport(report)&&report.id!==running){
      const had=report.timeout||150,longer=longerTime(had)
      if(longer)response.append(group('row lateOffer',button('Send it again with '+timeoutNames[longer],()=>{
        preferences.timeout=longer
        savePreferences()
        if(!prompt.value.trim())prompt.value=report.prompt
        remember()
        start.click()
      }),el('small','It had '+timeoutNames[had]+'. You review the request before it is sent. The longer time stays for later requests, and Model setup changes it.')))
      else response.append(el('p','That was the longest time Studio allows. Send a shorter request, or split it into two.'))
    }
    if(report.rounds>1&&report.stage==='Complete'&&!report.continued&&report.id!==running){
      const met=report.search?.verdict?.state==='pass'||(report.options||[]).some(o=>o.test?.passed)
      const why=met?'The rounds stopped here: a point meets every limit.':report.halted?'The next round could not start. '+report.halted:report.round>=report.rounds?'All '+report.rounds+' rounds are done.':''
      if(why)response.append(el('p',why))
    }
    if(report.continued)response.append(button('Next round  ↗',()=>saved.onchange(undefined,report.continued),'link'))
    if(report.options&&['Stopped','Incomplete','Interrupted'].includes(report.stage)){
      response.append(button('Edit original request',()=>{
        if(prompt.value.trim()&&!confirm('Replace this draft with the original request?'))return
        prompt.value=report.prompt
        draft.choice=report.choice||'auto'
        origin.value='none'
        origin.onchange()
        prompt.focus()
      },'link'))
    }
    if(!report.options&&report.stage==='Stopped')response.append(el('p','Stopped before results were saved. Your request is ready to edit or retry.'))
    if(!report.options&&report.stage==='Interrupted')response.append(el('p','The run was interrupted. Review the saved request before retrying.'))
    if(report.options){
      const text=report.recommendation||report.design
      const summary=el('p',text,'turnSummary'),links=group('turnLinks')
      response.append(summary)
      if(text.length>260){
        summary.classList.add('clamped')
        links.append(button('Read more',e=>{
          const closed=summary.classList.toggle('clamped')
          e.target.textContent=closed?'Read more':'Show less'
        },'link'))
      }
      if(links.children.length)response.append(links)
    }
    history.append(question,response)
  }
  async function refresh(id,index,section='Circuit'){
    const seq=++sequence
    const data=await api('assistant-history',{id})
    if(stamp!==revision||seq!==sequence)return
    const {report,ids}=data
    currentReport=report
    const newResult=!!report?.options&&!desk.classList.contains('hasResult')&&view.id===report.id&&initialized
    const changed=view.id!==report?.id||newResult
    running=data.active
    if(changed||!initialized||index!=null){
      if(changed||index!=null)Object.assign(view,{id:report?.id,index:index??passingOption(report),section:index==null?standsTab:section})
      restore(report)
      if(index!=null)select(index)
      else if(draft.previous===report?.id&&draft.option!=null)view.index=draft.option
      initialized=true
    }
    const selected=!!running&&report?.id===running
    start.disabled=!!running
    stop.hidden=!selected
    live.hidden=!running||selected
    progress.hidden=!selected
    status.hidden=selected
    tools.hidden=!ids.length
    saved.replaceChildren(...ids.map((k,i)=>new Option('Run no. '+(ids.length-i)+' · '+reportDate(k).slice(0,-3)+(k===running?'  ·  Active':''),k)))
    if(report)saved.value=report.id
    if(selected){
      const step=report.stage
      const detail=step.startsWith('Testing')?'Running the local evaluator.':step.startsWith('Comparing')?'Reviewing results and tradeoffs.':'Preparing the design request.'
      progress.update(stop.disabled?'Stopping…':step,stop.disabled?'The current step will finish first.':detail+' You can return later.')
      meter.show({...data.pace,stages:[]})
      steps.show(step,report.name==='local-check'||report.name==='local-search',!report.bench)
      ahead.replaceChildren(...(report.so_far?[bestSoFar(report.so_far)]:[]))
    }
    if(report)status.textContent=report.stage==='Complete'&&report.options?.every(opt=>!Object.keys(opt.values).length)?'Concepts only':report.stage
    const version=report?.id+':'+report?.stage
    if(displayed!==version||index!=null){
      // A report that just finished changes where the design stands.
      if(displayed&&displayed!==version&&!running)standing()
      displayed=version
      timeline(report)
      const ready=!!report?.options
      if(!prompt.value.trim())start.textContent='Review request'
      desk.classList.toggle('hasResult',ready)
      workspace.hidden=jump.hidden=!ready
      heading.textContent=ready?'Next request':report?'Edit and retry':'Design request'
      heading.hidden=selected&&!ready
      box.hidden=selected&&!ready
      if(ready)assistantResult(output,report,follow,view,compare,select,searchFrom,retry)
      if(ready)workspace.scrollTop=0
      if(ready)history.scrollTop=Math.min(history.scrollHeight-history.clientHeight,(history.querySelector('.userTurn')?.offsetHeight||0)+16)
    }
    // A request approved for several rounds moves on to a new report: follow it.
    if(running)setTimeout(()=>{if(stamp===revision&&seq===sequence)refresh(report.continued===running?running:report.id)},1600)
  }
  // Another tab can start or finish a run of this design. Coming back to this one shows it.
  const returned=async()=>{
    if(stamp!==revision)return window.removeEventListener('focus',returned)
    if(running||!initialized)return
    const {ids,active}=await api('assistant-history',{id:view.id}).catch(()=>({}))
    if(stamp!==revision||!ids||running||!active&&ids.length===saved.options.length)return
    displayed=''
    await refresh(view.id)
  }
  window.addEventListener?.('focus',returned)
  saved.onchange=(index,id,section)=>refresh(id||saved.value,typeof index==='number'?index:undefined,section)
  function currentSettings(){
    const data=selection()
    return task?Object.fromEntries(['limits','priority','supply','temperatures','optical','clock','em'].map(k=>[k,data[k]])):{}
  }
  async function searchFrom(report,index,room){
    const settings=report.bench===task?currentSettings():{}
    // Chips already simulated for this option, on this setup, say which limits need more room.
    const kept=(rfDrawings[rfFamily(report.bench)]||isMatched(report.bench))&&report.options[index]?.source?await api('assistant-chips',{id:report.id,index,peek:true,settings}).catch(()=>null):null
    if(stamp!==revision)return
    const aims=kept?.room||[]
    let budget=48,roomy=aims.length>0&&(room===true||kept.passed<.95*kept.chips)
    const pick=group('searchBudget')
    pick.setAttribute('role','group')
    pick.ariaLabel='Number of tests'
    const choices=[24,48,96].map(n=>{
      const b=button(n+' tests',()=>{budget=n; for(const c of choices)c.setAttribute('aria-pressed',String(c===b))})
      b.setAttribute('aria-pressed',String(n===budget))
      return b
    })
    pick.append(...choices)
    const go=starter('Start search',async()=>{
      go.disabled=true
      try{
        const id=await api('assistant-search',{id:report.id,index,budget,settings,...(roomy?{room:true}:{})})
        if(stamp!==revision)return
        if(go.isConnected&&$('modal').open)$('modal').close()
        stop.disabled=false
        await refresh(id)
      }finally{go.disabled=false}
    },'primary')
    const spread=[]
    if(aims.length){
      const box=el('input')
      box.type='checkbox'
      box.checked=roomy
      box.onchange=()=>{roomy=box.checked}
      const label=el('label','','searchRoom')
      label.append(box,el('span','Leave room for the differences between chips'))
      const list=el('ul','','searchAims')
      for(const r of aims){
        const unit=typeof metricUnit==='function'&&metricUnit(r.metric)||''
        list.append(el('li',storyLimit({metric:r.metric,[r.bound]:r.aim})+' · '+say('the limit is')+' '+storyNumber(r.limit)+storySpaced(unit)+(r.wide?' · '+say('the spread alone is wider than this limit'):'')))
      }
      spread.push(label,el('small',kept.passed+' of '+kept.chips+' simulated chips of this option meet every limit. With this choice the search aims further inside the limits that they miss, by twice their spread. The fixed test still decides what passes.'),list)
    }
    modal('Search around '+optionLetter(index),
      el('p','Studio tests many points itself, on this computer, with the same fixed test: a sweep of the allowed ranges, steps around the best point, then one input at a time. No model call and no approval for each step.'),
      el('p','The result says whether any tested version meets every limit, how close the best one comes and what each input moves. Points tested before are not tested again.'),
      ...spread,pick,go)
  }
  // Tests one option and an edited copy of it with the same local test, and opens the new report.
  async function runComparison(report,index,values){
    const id=await api('assistant-compare',{id:report.id,index,values,settings:report.bench===task?currentSettings():{}})
    if(stamp!==revision)return
    if($('modal').open)$('modal').close()
    stop.disabled=false
    await refresh(id)
  }
  // The same options once more, after a test that failed.
  async function retry(report,bench){
    const id=await api('assistant-retry',{id:report,settings:bench===task?currentSettings():{}})
    if(stamp!==revision)return
    stop.disabled=false
    await refresh(id)
  }
  function compare(report,index,edited){
    // A part of the drawing was edited: test it straight away, with no form in between.
    if(edited)return runComparison(report,index,edited)
    const own=report.options[index].values,start=state.assistant_params[report.bench]
    const params=Object.keys(own).length?fullValues(report.bench,own):Object.fromEntries(start.map(([k,,v])=>[k,v]))
    const form=group('studyParams'),inputs={}
    for(const [key,title,_,lo,hi] of state.assistant_params[report.bench]){
      const input=el('input')
      input.type='number'
      input.min=lo
      input.max=hi
      input.step=state.whole?.[report.bench]?.includes(key)?'1':'any'
      input.readOnly=report.bench==='vco'&&key==='target'||report.bench==='mixer'&&key==='lo'
      input.value=params[key]
      input.required=true
      // Name, range and box on their own lines, so every box in a row sits at the same height.
      const label=el('label',title)
      label.append(el('small',input.readOnly?'fixed':lo+'–'+hi),input)
      form.append(label)
      inputs[key]=input
    }
    const test=starter('Run local comparison',async()=>{
      const values={}
      for(const [k,input] of Object.entries(inputs)){
        if(!input.reportValidity())return
        values[k]=input.valueAsNumber
      }
      if(Object.entries(values).every(([k,v])=>v===params[k]))throw Error('Change at least one input to compare.')
      test.disabled=true
      try{await runComparison(report,index,values)}finally{test.disabled=false}
    },'primary')
    modal('Compare against '+optionLetter(index),el('p','Change an input while keeping the same target. Studio will test the original and the edited version under the current local conditions. No model call. Both results go into a new report.'),form,test)
  }
  const start=button('Review request',async()=>{
    if(!prompt.value.trim())return prompt.focus()
    start.disabled=true
    try{
      const route=await routing.resolve()
      if(!route||stamp!==revision)return
      if(!route.bench&&draft.choice&&!['auto','concept'].includes(draft.choice)){
        routing.node.querySelector('.routeChange').focus()
        throw Error(route.reason)
      }
      // Words that are not about the design go nowhere, unless the person asks for concepts in so many words.
      if(route.aside&&!route.bench&&draft.choice!=='concept'){
        prompt.focus()
        throw Error([route.reason,route.questions[0]].filter(Boolean).map(say).join(' '))
      }
      // This circuit has no inputs to pick: a model rewrites its source, round by round, on the run page.
      if(state.source?.includes(route.bench)){
        const request=prompt.value,scope=project
        changeDesignProvider(providerKey,provider.value)
        if(!b.bench)await api('bind',{key:b.id,bench:route.bench})
        if(stamp!==revision)return
        await openBlock(b.id,'Overview')
        if(project!==scope||blockId!==b.id||tab!=='Overview')return
        $('prompt').value=request
        return dirty()
      }
      if(baseline.value&&route.bench!==b.bench)throw Error('Remove the saved simulation or select its matching experiment.')
      const settings=route.bench===task?currentSettings():{}
      const args={name:provider.value,choice:draft.choice||'auto',include_parent:!!b.origin&&draft.includeParent!==false,config:configFor(provider.value),timeout:preferences.timeout,prompt:prompt.value,own:ownWords(prompt.value,draft.suggested),files:[...files],settings,previous:draft.previous,previous_option:draft.option,experiment:baseline.value}
      await selectionWrite
      if(stamp!==revision)return
      const prepared=await reviewAccounts({agents:args.name,files:args.files},()=>api('assistant-review',args))
      if(!prepared)return
      if(stamp!==revision)return $('modal').close()
      const {entries,review}=prepared
      const approval=activityBox()
      approval.update('Waiting for your approval','Nothing has been sent to '+names[args.name]+'. Close to keep editing.',false)
      // How far Studio goes without asking again: a local search after the tests, and more rounds.
      const searchable=!!review.bench&&!!state.tasks?.[review.bench]&&!state.study_params?.[review.bench]
      const plan={search:searchable?24:0,rounds:1}
      const calls=el('p'),autonomy=group('autonomy')
      const describe=()=>{
        calls.textContent=!review.bench?'One model call to develop two concepts. No local simulation will run.'
          :!plan.rounds?'One model call. The provider receives the request below and proposes two options. Studio tests them on this computer and sends nothing back.'
          :plan.rounds===1?'Two model calls. The first receives the request below and proposes two options. Studio tests them on this computer. The second call receives their settings and measurements and gives advice.'
          :'At most '+2*plan.rounds+' model calls: '+plan.rounds+' rounds of two. From round 2 the request is the model\u2019s own suggestion, sent with the same files and the results so far. You do not review those requests one by one. The rounds stop as soon as a point meets every limit, so it can end with fewer calls.'
      }
      const choose=(label,items,key)=>{
        const set=group('searchBudget')
        set.setAttribute('role','group')
        set.ariaLabel=label
        const all=items.map(([text,value])=>{
          const b=button(text,()=>{
            plan[key]=value
            for(const c of all)c.setAttribute('aria-pressed',String(c===b))
            describe()
          })
          b.setAttribute('aria-pressed',String(plan[key]===value))
          return b
        })
        set.append(...all)
        return set
      }
      if(review.bench){
        autonomy.append(el('h3','How far Studio goes on its own'))
        if(searchable)autonomy.append(el('p','After the two options are tested'),choose('Local search after the tests',[['No search',0],['Search · 24 tests',24],['Search · 48 tests',48]],'search'),
          el('small','If neither option meets the limits, Studio searches around the better one on this computer. The search itself makes no model call. When there is a second call, the model also reads what the search found.'))
        autonomy.append(el('p','How many times the model is asked'),choose('How many times the model is asked',[['Once · options only',0],['Twice · options, then advice',1],['At most 4 times · 2 rounds',2],['At most 6 times · 3 rounds',3]],'rounds'),
          el('small','A round is two calls: one proposes two options, the other reads their test results and advises. Each call counts against your provider plan like one long message with the files attached.'))
      }
      describe()
      const send=starter(review.bench?'Design and test':'Generate concepts',async()=>{
        send.disabled=true
        start.disabled=true
        $('error').textContent=''
        approval.update('Starting your request…','Studio is verifying the approved inputs before calling '+names[args.name]+'.')
        let id
        try{
          id=await api('assistant-start',{...args,token:review.token,accounts:accountMap(entries),search_after:plan.search,rounds:plan.rounds||1,advice:plan.rounds>0})
          if(stamp!==revision)return
          if(approval.isConnected&&$('modal').open)$('modal').close()
          // The design has its test from here on: open the page again, so Source, Limits and Runs appear beside it.
          if(!b.bench&&state.tasks?.[review.bench])return await openBlock(b.id,'Assistant')
          running=id
          inputs.delete(draft.report||'')
          stop.disabled=false
          progress.update('Request started','Checking the latest design status…')
          progress.hidden=false
          progress.scrollIntoView({block:'nearest'})
          await refresh(id)
        }catch(err){
          if(stamp!==revision)return
          if(id)progress.update('Request started','Refresh the page to check its progress.',false)
          else{
            // Studio answered no and said why, or no answer came back at all.
            const refused=!(err instanceof TypeError)
            approval.update(refused?'Not started':'Could not confirm the start',refused?err.message:'Studio did not answer. Check saved reports before trying again.',false)
            send.disabled=false
            if(!refused)throw err
          }
        }finally{start.disabled=!!running}
      },'primary')
      modal('Review design request',el('p',accountText(entries[0],args.config)+' · '+timeoutNames[args.timeout]+' per call'),el('p',args.prompt,'briefText'),
        el('p',args.files.length?'Selected library files · '+args.files.join(' · '):'No optional files selected.'),
        ...(args.include_parent?[el('p','Includes the parent request and selected option with its test summary.')]:[]),
        ...(!review.bench||review.route.leaves?[el('p',review.route.reason,'caution')]:[]),
        ...(review.progress?[progressNote(review.progress,review.bench)]:[]),
        el('p',review.bench?'Experiment · '+benchName(review.bench)+' · Includes test conditions and any starting source shown below.':'Design concepts only'),
        ...(args.previous?[el('p',args.previous_option==null?'Includes the previous request and result summaries.':'Includes the prior request and option '+optionLetter(args.previous_option)+' with its design details and any test summary.')]:[]),
        ...(args.experiment?[el('p','Includes your saved simulation summary.')]:[]),
        ...(review.explored?.length?[el('p','Includes what you kept in the transistor explorer · '+review.explored.join(' · '))]:[]),
        ...(review.bench?[checkedAgainst(review)]:[]),
        ...(review.bench?[autonomy]:[]),calls,
        el('p','Calls use your account quota. Your original design stays intact.'),providerNotice(),
        detail('Full request and evidence',review.prompt),...(review.analysis?[detail('Follow-up instructions',review.analysis)]:[]),group('approvalBar',approval,send))
    }finally{start.disabled=!!running}
  },'primary')
  const account=accountButton(provider)
  provider.onchange=()=>{
    draft.name=provider.value
    changeDesignProvider(providerKey,provider.value)
    modelButton.textContent=setupLabel(provider.value)
    account.sync()
  }
  const heading=el('h2','Design request')
  const box=group('assistBox',group('draftHead',heading,origin),prompt,chips,
    group('draftFiles',attached,button('Papers',()=>visit('Research'),'link'),baseline),
    routing.node,promptHelp(prompt,draft),group('draftModel',provider,modelButton,account),start,alone)
  const workspace=group('resultPane',output)
  const turns=group('requestPane',tools,progress,history,box)
  const desk=group('designWorkspace',turns,workspace)
  workspace.hidden=true
  box.hidden=true
  tools.hidden=true
  if(state.blocks.some(x=>x.parent===b.id)){
    const whole=group('')
    c.append(whole)
    api('parts').then(data=>{if(data&&stamp===revision)whole.replaceChildren(partsPanel(data,openBlock))}).catch(()=>{})
  }
  c.append(desk)
  showFiles()
  if(b.bench&&localStudy(b)){
    const list=await api('study-list')
    if(stamp!==revision)return
    for(const id of list)baseline.add(new Option('Include '+reportDate(id),id))
    baseline.hidden=!list.length
    baseline.value=draft.experiment||''
  }
  if(stamp===revision)await refresh(view.id)

}
