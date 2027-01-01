// Circuit simulator: a netlist or an xschem drawing of your own, simulated with ngspice on the models of a kit.
const benchKits=[['sky130A','SKY130',1.8],['ihp-sg13g2','IHP SG13G2',1.2],['gf180mcuD','GF180MCU',3.3],['ideal','Ideal parts only',1]]
const benchCorners=[['tt','TT · Typical'],['ss','SS'],['ff','FF'],['sf','SF'],['fs','FS'],['all','All five']]
const benchCornerName=Object.fromEntries(benchCorners)
const benchKinds=[['op','Operating point'],['dc','DC sweep'],['ac','AC response'],['tran','Transient'],['noise','Noise']]
const benchExamples=[
  {name:'Common-source amplifier',kit:'sky130A',probes:['out'],analysis:{kind:'ac',start:'1k',stop:'10g'},
    text:'* Common-source amplifier, SKY130\nVdd vdd 0 1.8\nVin in 0 dc 0.8 ac 1\nXM1 out in 0 0 sky130_fd_pr__nfet_01v8 w=10 l=0.5 nf=2\nR1 vdd out 10k\nC1 out 0 50f'},
  {name:'CMOS inverter',kit:'ihp-sg13g2',probes:['out'],analysis:{kind:'dc',source:'vin',start:'0',stop:'1.2'},
    text:'* CMOS inverter, IHP SG13G2\n.subckt inv in out vdd vss\nXN out in vss vss sg13_lv_nmos w=1u l=0.13u ng=1\nXP out in vdd vdd sg13_lv_pmos w=2u l=0.13u ng=1\n.ends\nVdd vdd 0 1.2\nVin in 0 dc 0.6 ac 1\nX1 in out vdd 0 inv'},
  {name:'Differential pair',kit:'gf180mcuD',probes:['outn','outp'],analysis:{kind:'dc',source:'vid',start:'-0.5',stop:'0.5'},
    text:'* Differential pair with resistor loads, GF180MCU\nVdd vdd 0 3.3\nVcm cm 0 1.5\nVid inp cm dc 0 ac 1\nR3 inn cm 1\nXM1 outn inp tail 0 nfet_03v3 w=20u l=0.5u nf=4 m=1\nXM2 outp inn tail 0 nfet_03v3 w=20u l=0.5u nf=4 m=1\nR1 vdd outn 10k\nR2 vdd outp 10k\nI1 tail 0 200u'},
  {name:'Ring oscillator',kit:'ihp-sg13g2',probes:['a'],analysis:{kind:'tran',stop:'2n'},
    text:'* Three-stage ring oscillator, IHP SG13G2\n.subckt inv a y vdd vss\nXP y a vdd vdd sg13_lv_pmos w=2u l=0.13u ng=1\nXN y a vss vss sg13_lv_nmos w=1u l=0.13u ng=1\n.ends\nVdd vdd 0 1.2\nX1 a b vdd 0 inv\nX2 b c vdd 0 inv\nX3 c a vdd 0 inv\n.ic v(a)=0'},
  {name:'RC filter',kit:'ideal',probes:['out'],analysis:{kind:'ac',start:'100',stop:'100meg'},
    text:'* Low-pass filter, ideal parts\nV1 in 0 dc 0 ac 1 pulse(0 1 0 1n 1n 5u 10u)\nR1 in out 1k\nC1 out 0 1n'}]
const benchDraft={text:'',kit:'sky130A',corner:'tt',temp:'27',kind:'op',fields:{},probes:[],svg:'',result:null}
// 2.5e9 as 2.5 G, the way a designer reads it.
function benchNumber(value,unit=''){
  if(!Number.isFinite(value))return '—'
  if(['dB','dBV','°',''].includes(unit))return String(+value.toPrecision(4)).replace('-','−')+(unit?' '+unit:'')
  if(!value)return '0 '+unit
  const power=Math.max(-18,Math.min(12,Math.floor(Math.log10(Math.abs(value))/3+1e-9)*3))
  const prefix={'-18':'a','-15':'f','-12':'p','-9':'n','-6':'µ','-3':'m',0:'',3:'k',6:'M',9:'G',12:'T'}[power]
  return String(+(value/10**power).toPrecision(4)).replace('-','−')+' '+prefix+unit
}
// Supplies, an input and a call for a netlist that only describes a block.
function benchRole(pin){
  if(/^(?:[adpv]*vss|[advp]*gnd|vee|0|sub|bulk)[\w!]*$/i.test(pin))return 'ground'
  if(/^(?:[ad]?vdd|vcc|vpwr)[\w!]*$/i.test(pin))return 'supply'
  if(/bias|^(?:vb|ib|iref|vref|tail)/i.test(pin))return ''
  if(/^(?:v?in[pmn]?|vi[pm]|a|rf_?in|clk|en)\d*$/i.test(pin))return 'input'
  return 'open'
}
function benchStand(name,pins,supply){
  const nodes=[],lines=[]
  for(const {pin,role,value} of pins){
    if(!role)throw Error('Choose how to drive '+pin+'.')
    nodes.push(role==='ground'?'0':pin)
    if(role==='ground'||role==='open')continue
    const v=role==='supply'?supply:role==='input'?supply/2:value.trim().replace(',','.').replace('µ','u')
    if(!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(?:meg|[tgkmunpfa])?$/i.test(v))throw Error('Enter the bias for '+pin+'.')
    const src=(role==='sink'||role==='inject'?'I':'V')+(lines.length+1)
    if(role==='inject')lines.push(src+' 0 '+pin+' '+v)
    else lines.push(src+' '+pin+' 0 dc '+v+(role==='input'&&!lines.some(l=>l.endsWith('ac 1'))?' ac 1':''))
  }
  return '\n* Supplies, input and call\n'+lines.join('\n')+'\nX1 '+nodes.join(' ')+' '+name+'\n'
}
function benchPins(blocks,top,apply){
  const [name,ports]=Object.entries(blocks).at(-1)
  const pins=ports.filter(p=>!p.includes('=')&&!/^params:$/i.test(p)).map(pin=>({pin,role:benchRole(pin),value:''}))
  const roles=[['','Choose a role'],['ground','Ground'],['supply','Supply'],['input','Input'],['open','No drive'],['bias','Bias voltage (V)'],['inject','Current into pin (A)'],['sink','Current out of pin (A)']]
  const fields=pins.map(p=>{
    const value=deviceInput('Bias value','',v=>{p.value=v})
    function change(role){p.role=role;value.hidden=!['bias','inject','sink'].includes(role)}
    change(p.role)
    return group('benchFields',benchSelect(p.pin,roles,p.role,change),value)
  })
  modal('Check the pins',el('p','The first input gets AC drive. Inputs start at half the supply. Choose each bias and enter its value, such as 10u for 10 µA.'),...fields,
    button('Add sources',()=>{
      try{const lines=benchStand(name,pins,top);$('modal').close();apply(lines)}
      catch(e){$('error').textContent=e.message}
    },'primary'))
}
const benchInk=['#257de0','#f47230','#00b894','#f2a600','#ee7fac','#6a4ce2']
// One chart, one axis. lines: [{name,x,y,color}]
function benchChart({title,lines,unit,xUnit,xName,log=false,logY=false,independent=false}){
  const ns='http://www.w3.org/2000/svg',small=innerWidth<700,W=small?440:900,H=small?250:300,X0=small?70:84,X1=W-30,Y0=14,Y1=H-40
  const tag=(type,attrs={},text='')=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text!=='')node.textContent=text
    return node
  }
  const xs=independent?[...new Set(lines.flatMap(l=>l.x))].sort((a,b)=>a-b):lines[0].x
  const fx=log?Math.log10:v=>v,lo=fx(xs[0]),hi=fx(xs.at(-1)),x=v=>X0+(fx(v)-lo)/(hi-lo||1)*(X1-X0)
  let values=lines.flatMap(l=>l.y)
  if(logY)values=values.filter(v=>v>0).map(Math.log10)
  let low=values.reduce((a,b)=>Math.min(a,b),Infinity),high=values.reduce((a,b)=>Math.max(a,b),-Infinity)
  if(logY){low=Math.floor(low+1e-9);high=Math.max(low+1,Math.ceil(high-1e-9))}
  const span=high-low||Math.abs(high)||1,rough=span/4,ten=10**Math.floor(Math.log10(rough)),step=logY?Math.max(1,Math.ceil(span/6)):[1,2,2.5,5,10].map(m=>m*ten).find(v=>v>=rough*(1-1e-9))
  low=Math.floor(low/step+1e-9)*step
  high=Math.ceil(high/step-1e-9)*step
  if(high===low)high=low+step
  const raw=v=>Y1-(v-low)/(high-low)*(Y1-Y0),y=v=>raw(logY?(v>0?Math.log10(v):low):v)
  const svg=tag('svg',{viewBox:`0 0 ${W} ${H}`,role:'img',tabindex:0,'aria-label':say(title)+' ('+lines.map(l=>l.name).join(', ')+'). Arrow keys move along the points.'}),tip=el('div','','rfTip'),stage=group('rfStage',svg,tip)
  for(let v=low;v<=high+step/2;v+=step)svg.append(tag('line',{x1:X0,x2:X1,y1:raw(v),y2:raw(v),stroke:'#e3e7f2'}),tag('text',{x:X0-8,y:raw(v)+4,'text-anchor':'end',fill:'#586383'},benchNumber(logY?10**v:Math.abs(v)<step/1e6?0:v,unit).replace(/ $/,'')))
  const wide=(hi-lo)/(small?3:5)
  if(log)for(let d=Math.ceil(lo-1e-9),n=Math.max(1,Math.ceil((hi-lo)/(small?4:9)));d<=hi+1e-9;d+=n)svg.append(tag('line',{x1:x(10**d),x2:x(10**d),y1:Y0,y2:Y1,stroke:'#eef0f7'}),tag('text',{x:x(10**d),y:Y1+18,'text-anchor':'middle',fill:'#586383'},benchNumber(10**d,xUnit)))
  else{
    const t=10**Math.floor(Math.log10(wide)),s=[1,2,2.5,5,10].map(m=>m*t).find(v=>v>=wide*(1-1e-9))
    for(let v=Math.ceil(lo/s-1e-9)*s;v<=hi+s/1e6;v+=s)svg.append(tag('line',{x1:x(v),x2:x(v),y1:Y0,y2:Y1,stroke:'#eef0f7'}),tag('text',{x:x(v),y:Y1+18,'text-anchor':'middle',fill:'#586383'},benchNumber(Math.abs(v)<s/1e6?0:v,xUnit)))
  }
  svg.append(tag('text',{x:(X0+X1)/2,y:H-4,'text-anchor':'middle',fill:'#586383'},say(xName)))
  for(const l of lines)svg.append(tag('polyline',{points:l.x.map((v,i)=>x(v).toFixed(1)+','+y(l.y[i]).toFixed(1)).join(' '),fill:'none',stroke:l.color,'stroke-width':2,'stroke-linejoin':'round'}))
  const hair=tag('g')
  svg.append(hair)
  let at=null
  const nearest=(list,v)=>{
    let a=0,b=list.length-1
    while(b-a>1){const m=(a+b)>>1;if(list[m]<=v)a=m;else b=m}
    return Math.abs(fx(list[b])-fx(v))<Math.abs(fx(list[a])-fx(v))?b:a
  }
  function show(){
    hair.replaceChildren()
    tip.hidden=at==null
    if(at==null)return
    const v=xs[at]
    hair.append(tag('line',{x1:x(v),x2:x(v),y1:Y0,y2:Y1,stroke:'#131837','stroke-dasharray':'3 3'}))
    tip.replaceChildren(el('b',benchNumber(v,xUnit)),...lines.filter(l=>!independent||v>=l.x[0]&&v<=l.x.at(-1)).map(l=>{
      const i=nearest(l.x,v),r=group('rfTipRow',el('i'),el('span',l.name),el('strong',benchNumber(l.y[i],unit)))
      r.firstChild.style.background=l.color
      hair.append(tag('circle',{cx:x(l.x[i]),cy:y(l.y[i]),r:4.5,fill:l.color,stroke:'#fff','stroke-width':2}))
      return r
    }))
    const share=(x(v)-X0)/(X1-X0)
    tip.style.left=share>.55?'':'calc('+(x(v)/W*100).toFixed(1)+'% + 14px)'
    tip.style.right=share>.55?'calc('+(100-x(v)/W*100).toFixed(1)+'% + 14px)':''
  }
  svg.onpointermove=event=>{
    const box=svg.getBoundingClientRect(),p=lo+(Math.min(X1,Math.max(X0,(event.clientX-box.left)/box.width*W))-X0)/(X1-X0)*(hi-lo)
    at=nearest(xs,log?10**p:p)
    show()
  }
  svg.onpointerleave=()=>{at=null;show()}
  svg.onkeydown=event=>{
    const jump={ArrowLeft:-1,ArrowRight:1,PageDown:-25,PageUp:25}[event.key]
    if(!jump)return
    event.preventDefault()
    at=Math.min(xs.length-1,Math.max(0,(at??(jump>0?-1:xs.length))+jump))
    show()
  }
  show()
  const keys=group('rfKeys',...lines.length>1?lines.map(l=>{
    const k=el('span','','benchKey'),i=el('i')
    i.style.background=l.color
    k.append(i,el('span',l.name))
    return k
  }):[])
  return group('rfPlot benchPlot',group('row',el('b',lines.length>1?title:title+' · '+lines[0].name),keys),stage)
}
function benchTable(head,rows,caption){
  const table=el('table','','benchTable'),top=el('tr'),thead=el('thead'),body=el('tbody')
  top.append(...head.map(h=>el('th',h)))
  thead.append(top)
  for(const r of rows){
    const line=el('tr')
    // A cell is text, or a control such as a button.
    line.append(...r.map((v,i)=>{const cell=el(i?'td':'th',v?.tagName?'':v);if(v?.tagName)cell.append(v);if(!i)cell.scope='row';return cell}))
    body.append(line)
  }
  if(caption)table.append(el('caption',caption))
  table.append(thead,body)
  return group('tableScroll',table)
}
const benchStates={saturated:'Saturated',linear:'Linear',off:'Off'}
function benchOutcome(host,result){
  if(result.error){
    host.replaceChildren(el('p',result.error,'verdict caution'),el('pre',result.log||'','benchLog'),row(button('Download the SPICE file',()=>saveFile(result.deck,'circuit.spice','text/plain'),'link')))
    return
  }
  const good=result.results.filter(r=>!r.error),first=good[0],many=good.length>1,box=group('')
  const lead=el('p',benchKinds.find(k=>k[0]===result.kind)[1],'verdict'),about=el('small',result.kit+' · '+(result.results.length>1?say('five corners'):say(benchCornerName[first.corner]))+' · '+String(result.temp).replace('-','−')+' °C · ngspice · '+result.seconds+' s')
  const inputUnit=result.source?.startsWith('i')?'A':'V'
  const reading=first.readings?.[0]
  if(result.kind==='ac'){
    const summary=reading?first.corner.toUpperCase()+' · '+say(reading.name)+' = '+benchNumber(reading.value,reading.unit)+'. ':''
    lead.textContent=summary+say(result.reference?'Gain compares the output to the voltage at '+result.reference+'.':'Output is relative to 1 V. Choose an input node to measure gain.')
  }
  else if(result.kind==='noise')lead.textContent=say('Noise at the output is '+benchNumber(reading?.value,'V')+'. Input noise is referred to '+result.source+'.')
  else if(first.devices.length){
    // With several corners the summary speaks for all of them, whichever the table below shows.
    const off=good.map(r=>[r.corner.toUpperCase(),r.devices.filter(d=>d.state==='off').length]),some=off.filter(([,n])=>n)
    lead.textContent=!many?off[0][0]+' · '+off[0][1]+' of '+first.devices.length+' transistors are off.'+(off[0][1]?' '+say('Check the bias.'):'')
      :some.length?say('Transistors that are off')+': '+some.map(([corner,n])=>corner+' '+n+' / '+first.devices.length).join(' · ')+'. '+say('Check the bias.')
      :'No transistor is off at any corner.'
  }else if(reading)lead.textContent=reading.name+' · '+benchNumber(reading.value,reading.unit)
  else lead.textContent='These are the steady voltages before any signal is applied.'
  box.append(lead,about)
  for(const r of result.results.filter(r=>r.error))box.append(el('p',say(benchCornerName[r.corner])+': '+say(r.error),'caution'))
  if(first.readings?.length){
    const names=[...new Set(good.flatMap(r=>r.readings.map(v=>v.name)))]
    box.append(benchTable(['Reading',...good.map(r=>benchCornerName[r.corner])],names.map(n=>{
      const cut=n.indexOf(': '),label=cut<0?say(n):n.slice(0,cut)+' · '+say(n.slice(cut+2))
      return [label,...good.map(r=>{const v=r.readings.find(x=>x.name===n);return v?benchNumber(v.value,v.unit):'—'})]
    })))
  }
  if(first.curve){
    const charts=group('')
    const axis=result.kind==='dc'?{xName:result.source,xUnit:result.source[0]==='i'?'A':'V'}:result.kind==='tran'?{xName:'Time',xUnit:'s'}:{xName:'Frequency',xUnit:'Hz',log:true}
    const sets=result.kind==='ac'?[[result.reference?'Gain':'Output voltage','series',result.reference?'dB':'dBV'],['Phase','phase','°']]:result.kind==='noise'?[['Output noise density','output','V/√Hz'],['Input noise density','input',inputUnit+'/√Hz']]:[['Voltage','volts','V'],['Current into the sources','amps','A']]
    const pick=(curve,key)=>result.kind==='noise'?{[key]:curve.series[key]}:key==='phase'?curve.phase:key==='series'?curve.series:Object.fromEntries(Object.entries(curve.series).filter(([n])=>n.startsWith('i(')===(key==='amps')))
    const names=[...new Set(sets.flatMap(s=>Object.keys(pick(first.curve,s[1]))))].filter(n=>!n.startsWith('i('))
    let chosen=names[0]
    const label=n=>result.kind==='noise'?say(n==='output'?'At the output':'Referred to the input'):n
    const paint=()=>charts.replaceChildren(...sets.flatMap(([title,key,unit])=>{
      const own=pick(first.curve,key),keys=Object.keys(own)
      // All five corners: color is the corner, one node at a time. One corner: color is the node.
      const node=result.kind==='noise'?key:chosen
      const lines=many?(key==='amps'?[]:good.filter(r=>pick(r.curve,key)[node]).map((r,i)=>({name:say(benchCornerName[r.corner]),x:r.curve.x,y:pick(r.curve,key)[node],color:benchInk[i]})))
        :keys.map((n,i)=>({name:label(n),x:first.curve.x,y:own[n],color:benchInk[i%benchInk.length]}))
      if(!lines.length)return []
      return [benchChart({title:say(title)+(many?' · '+label(node):'')+' ('+unit+')',lines,unit,logY:result.kind==='noise',...axis})]
    }))
    if(many&&result.kind!=='noise'&&names.length>1){
      const tabs=group('row placeChips',...names.map(n=>button(label(n),()=>{chosen=n;for(const [i,b] of [...tabs.children].entries())b.classList.toggle('active',names[i]===n);paint()},n===chosen?'active':'')))
      box.append(tabs)
    }
    paint()
    box.append(charts)
    if(result.sure===false)box.append(el('p','Silicø cannot read how fast a source of this circuit repeats. A fast wave may look slower than it is here, so no frequency is given. Use a shorter stop time to check.','caution'))
    const cut=good.find(r=>r.curve.samples)?.curve
    if(cut)box.append(el('small','The simulation gave '+cut.samples+' samples. The chart draws '+cut.x.length+' of them: the lowest and the highest of every short stretch, so fast waves show as a filled band. The readings use every sample.'))
  }
  if(good.some(r=>r.devices.length)){
    const table=group('')
    function show(corner){
      const devices=good.find(r=>r.corner===corner).devices
      const rows=devices.map(d=>[d.name,say(benchStates[d.state]),benchNumber(Math.abs(d.id),'A'),d.state==='off'?'—':benchNumber(d.gm,'S'),d.gm_id&&d.state!=='off'?benchNumber(d.gm_id)+' 1/V':'—',d.gain&&d.state!=='off'?benchNumber(d.gain):'—',d.ft&&d.state!=='off'?benchNumber(d.ft,'Hz'):'—',benchNumber(Math.abs(d.vgs),'V'),benchNumber(Math.abs(d.vth),'V'),benchNumber(Math.abs(d.vds),'V'),benchNumber(Math.abs(d.vdsat),'V')])
      table.replaceChildren(benchTable(['Transistor','State','Current','gm','gm/Id','Gain gm/gds','fT','Vgs','Vth','Vds','Vdsat'],rows,'Operating point · '+corner.toUpperCase()))
    }
    show(first.corner)
    box.append(el('h3','Transistors at the operating point'),benchSelect('Device corner',good.map(r=>[r.corner,benchCornerName[r.corner]]),first.corner,show),table,
      el('small','Saturated means that Vds is at least Vdsat. fT counts the gate capacitance of the model, without wiring.'))
  }
  const volts=Object.entries(first.nodes)
  if(volts.length)box.append(el('h3','Node voltages at the operating point'),benchTable(['Node',...good.map(r=>benchCornerName[r.corner])],volts.slice(0,40).map(([n])=>[n,...good.map(r=>benchNumber(r.nodes[n]??NaN,'V'))])))
  if(result.left_out.length)box.append(detail('Lines of your file that were left out',result.left_out.join('\n')),el('small','Silicø adds the models and the analysis you chose, so these lines were not used.'))
  // A saved run keeps the chart. Its other samples are gone, and the file says so in its name.
  const told=el('p','','caution'),part=()=>!result.samples&&good.some(r=>r.curve?.samples)
  const lost=()=>{told.textContent='Only the points of the chart are left of this run. Simulate it again to download every sample.';save.textContent=say('Download the chart points')}
  const csv=async()=>{
    const cols=[],head=[]
    let rows=good
    if(result.samples)try{
      // The chart has fewer points than the simulation. A table needs all of them.
      const all=await api('bench-samples',{key:result.samples})
      rows=good.map(r=>all.find(a=>a.corner===r.corner)||r)
    }catch(error){
      if(error instanceof TypeError){told.textContent=error.message;return}
      result.samples=''
      return lost()
    }
    for(const r of rows){
      if(!cols.length){cols.push(r.curve.x);head.push(result.kind==='dc'?result.source+'_'+inputUnit:result.kind==='tran'?'time_s':'frequency_hz')}
      else if(r.curve.x.length!==cols[0].length||r.curve.x.some((v,i)=>v!==cols[0][i])){cols.push(r.curve.x);head.push(head[0]+'_'+r.corner)}
      for(const [n,y] of Object.entries(r.curve.series)){cols.push(y);head.push(n+'_'+(result.kind==='ac'?(result.reference?'dB':'dBV'):result.kind==='noise'?(n==='input'?inputUnit:'V')+'_per_sqrt_Hz':n.startsWith('i(')?'A':'V')+(many?'_'+r.corner:''))}
      for(const [n,y] of Object.entries(r.curve.phase)){cols.push(y);head.push(n+'_deg'+(many?'_'+r.corner:''))}
    }
    const size=Math.max(...cols.map(c=>c.length))
    saveFile([head.join(','),...Array.from({length:size},(_,i)=>cols.map(c=>c[i]??'').join(','))].join('\n'),part()?'chart-points.csv':'curves.csv','text/csv')
  }
  const save=button('Download CSV',csv)
  if(part())lost()
  box.append(row(...first.curve?[save]:[],button('Download the SPICE file',()=>saveFile(result.deck,'circuit.spice','text/plain'))),told,detail('Messages from ngspice',result.log||'No messages.'))
  host.replaceChildren(box)
}
function benchSelect(label,options,value,change){
  const box=el('select'),wrap=el('label',label,'benchField')
  for(const [key,name] of options)box.add(new Option(name,key,false,key===value))
  box.value=value
  box.onchange=()=>change(box.value)
  wrap.append(box)
  return wrap
}
const benchTitle=text=>{
  const first=text.trimStart().split('\n')[0].trim()
  return first.startsWith('*')?first.replace(/^\*+/,'').trim().slice(0,96):''
}
// What was picked to check, as far as the new run still has it.
function benchKeep(options,result){
  if(!options)return null
  return {...options,limits:options.limits.filter(r=>Object.hasOwn(result.metrics||{},r.name)),supply:Object.hasOwn(result.supplies||{},options.supply)?options.supply:''}
}
function benchTool(c){
  const draft=benchDraft,text=el('textarea'),file=el('input'),facts=group('benchFacts'),form=group('benchForm'),host=group('benchResult'),picture=group('benchPicture')
  let circuit=null,asked=0,timer,serial=0
  const page=revision
  draft.cancel?.()
  function stale(){
    serial++
    draft.cancel?.()
    if(draft.result||host.children.length)host.replaceChildren(el('p','Circuit or settings changed. Simulate again for current readings.','caution'))
    // The readings and limits that were picked come back after the next simulation.
    Object.assign(draft,{result:null,reports:{},kept:draft.options||draft.kept,options:null})
  }
  function show(result){
    benchOutcome(host,result)
    if(result.token){
      const checks=benchChecks(draft),save=benchSave(draft)
      const jump=target=>target.scrollIntoView({block:'start'})
      host.prepend(row(button('Corners and mismatch',()=>jump(checks),'link'),button('Save this run',()=>jump(save),'link')))
      host.append(checks,save)
    }
  }
  function disconnect(){
    draft.svg=draft.drawing=''
    picture.replaceChildren()
  }
  text.rows=15
  text.spellcheck=false
  text.ariaLabel='SPICE netlist'
  text.maxLength=200000
  text.placeholder='* Paste a SPICE netlist here, or open a file or an example'
  text.value=draft.text
  file.type='file'
  file.accept='.spice,.sp,.cir,.net,.txt,.sch'
  file.hidden=true
  const select=(label,list,v,change)=>benchSelect(label,list,v,x=>{stale();change(x)})
  const field=(label,key,start,hint)=>{
    const input=el('input'),wrap=el('label',label,'benchField')
    draft.fields[key]??=start
    input.value=draft.fields[key]
    input.autocomplete='off'
    input.oninput=()=>{stale();draft.fields[key]=input.value}
    input.onkeydown=e=>{if(e.key==='Enter')run.click()}
    if(hint)input.title=hint
    wrap.append(input)
    return wrap
  }
  const run=button('Simulate',async()=>{
    draft.cancel?.()
    draft.result=null
    const mine=++serial
    run.disabled=true
    run.textContent='Simulating…'
    $('notice').textContent=''
    host.replaceChildren(group('benchWait',el('progress'),el('span','ngspice is running. Most circuits take a few seconds.')))
    try{
      const f=draft.fields,analysis={kind:draft.kind,...draft.kind==='dc'?{source:f.source,start:f.from,stop:f.to}:draft.kind==='tran'?{stop:f.time}:draft.kind==='op'?{}:{start:f.low,stop:f.high,...draft.kind==='noise'?{source:f.source,node:f.node}:{reference:f.reference}}}
      const result=await api('bench-run',{drawing:draft.drawing,text:text.value,kit:draft.kit,corner:draft.corner,temp:draft.temp,probes:draft.probes,analysis})
      if(page===revision&&mine===serial){
        draft.result=result
        draft.reports={}
        draft.options=benchKeep(draft.options||draft.kept,result)
        draft.kept=null
        show(result)
        host.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'})
      }
    }catch(error){if(page===revision&&mine===serial)host.replaceChildren(el('p',error.message,'caution'))}
    finally{run.disabled=!circuit?.ready;run.textContent='Simulate'}
  },'primary')
  function controls(){
    const sources=(circuit?.sources||[]).map(s=>[s,s]),nodes=(circuit?.nodes||[]).map(n=>[n,n]),top=benchKits.find(k=>k[0]===draft.kit)[2]
    draft.probes=draft.probes.filter(n=>nodes.some(([k])=>k===n))
    if(!draft.probes.length&&nodes.length)draft.probes=[(nodes.find(([n])=>/^v?out/.test(n))||nodes.at(-1))[0]]
    if(!sources.some(([s])=>s===draft.fields.source))draft.fields.source=(sources.find(([s])=>/in/.test(s))||sources.at(-1)||[''])[0]
    if(!nodes.some(([n])=>n===draft.fields.node))draft.fields.node=draft.probes[0]||''
    const kinds=group('row placeChips',...benchKinds.map(([key,name])=>button(name,()=>{if(draft.kind!==key)stale();draft.kind=key;controls()},key===draft.kind?'active':'')))
    const fields=group('benchFields')
    if(draft.kind==='dc')fields.append(select('Source to sweep',sources,draft.fields.source,v=>{draft.fields.source=v}),field('From','from','0'),field('To','to',String(top)))
    if(draft.kind==='tran')fields.append(field('Stop time (s)','time','10n','For example 10n or 5u'))
    if(draft.kind==='ac'||draft.kind==='noise')fields.append(field('From (Hz)','low','1k','For example 1k or 10meg'),field('To (Hz)','high','10g','For example 100meg or 10g'))
    if(draft.kind==='ac'){
      const drives=Object.values(circuit?.drives||{})
      if(draft.fields.reference!==''&&!nodes.some(([n])=>n===draft.fields.reference))draft.fields.reference=drives.length===1?drives[0]:''
      fields.append(select('AC input node',[['','None · dBV'],...nodes],draft.fields.reference,v=>{draft.fields.reference=v}))
    }
    if(draft.kind==='noise')fields.append(select('Output node',nodes,draft.fields.node,v=>{draft.fields.node=v}),select('Input source',sources,draft.fields.source,v=>{draft.fields.source=v}))
    form.replaceChildren(group('benchFields',select('Kit',benchKits.map(([k,n])=>[k,n]),draft.kit,v=>{disconnect();draft.kit=v;if(v==='ideal')draft.corner='tt';controls()}),select('Corner',draft.kit==='ideal'?benchCorners.slice(0,1):benchCorners,draft.kit==='ideal'?'tt':draft.corner,v=>{draft.corner=v}),
      (()=>{const input=el('input'),wrap=el('label','Temperature (°C)','benchField');input.value=draft.temp;input.oninput=()=>{stale();draft.temp=input.value};wrap.append(input);return wrap})()),
      el('b','Analysis'),kinds,...fields.children.length?[fields]:[])
    if(['dc','ac','tran'].includes(draft.kind)&&nodes.length){
      const chips=group('row placeChips benchNodes',...nodes.map(([n])=>{
        const b=button(n,()=>{
          stale()
          draft.probes=draft.probes.includes(n)?draft.probes.filter(p=>p!==n):[...draft.probes,n].slice(-6)
          b.classList.toggle('active',draft.probes.includes(n))
          for(const other of chips.children)other.classList.toggle('active',draft.probes.includes(other.textContent))
        },draft.probes.includes(n)?'active':'')
        b.translate=false
        return b
      }))
      form.append(el('b','Nodes to look at'),chips)
    }
    if(draft.kind==='ac'&&circuit?.ready&&!Object.keys(circuit.drives||{}).length)form.append(el('p','There is no AC drive. Add ac 1 to the input source.','caution'))
    run.disabled=!circuit?.ready
    form.append(row(run))
  }
  async function look(){
    if(page!==revision)return
    const mine=++asked
    draft.text=text.value
    if(!text.value.trim()){circuit=null;facts.replaceChildren(el('small','Nothing is uploaded. The circuit stays on this computer.'));controls();return}
    try{
      const found=await api('bench-read',{text:text.value})
      if(mine!==asked||page!==revision)return
      circuit=found
      const ports=Object.values(found.blocks).at(-1)
      facts.replaceChildren(...found.ready?[el('small',found.nodes.length+' '+say(found.nodes.length===1?'node':'nodes')+' · '+found.sources.length+' '+say(found.sources.length===1?'source':'sources')+(found.left_out.length?' · '+found.left_out.length+' '+say('lines left out, such as models and analyses'):''))]
        :ports?[el('p','This netlist describes a block on its own. It needs supplies, an input and a call to the block.','caution'),button('Check the pins',()=>benchPins(found.blocks,benchKits.find(k=>k[0]===draft.kit)[2],lines=>{
          text.value=text.value.trimEnd()+'\n'+lines
          text.oninput()
        }))]:[el('p','This netlist has no source. Add a supply, such as: Vdd vdd 0 1.8','caution')])
    }catch(error){
      if(mine!==asked||page!==revision)return
      circuit=null
      facts.replaceChildren(el('p',error.message,'caution'))
    }
    controls()
  }
  text.oninput=()=>{
    clearTimeout(timer);asked++;stale();disconnect()
    // The first line of a netlist is its title. Another first line is another circuit, with a name of its own.
    if(benchTitle(text.value)!==benchTitle(draft.text))draft.title=benchTitle(text.value)
    draft.text=text.value
    circuit=null
    run.disabled=true
    facts.replaceChildren()
    timer=setTimeout(look,350)
  }
  function drawn(){
    if(!draft.svg)return picture.replaceChildren()
    const image=el('img','','netlistDrawing'),url=URL.createObjectURL(new Blob([draft.svg],{type:'image/svg+xml'}))
    image.src=url
    image.alt='Your xschem drawing'
    image.onload=()=>URL.revokeObjectURL(url)
    picture.replaceChildren(image,row(button('Save as SVG',()=>saveFile(draft.svg,'schematic.svg','image/svg+xml'),'link')),el('small','Drawn by xschem from your file. The netlist above comes from the same drawing.'))
  }
  async function take(name,value){
    stale();disconnect();clearTimeout(timer)
    const mine=++asked
    draft.fields.reference=undefined
    draft.title=name.slice(0,96)
    run.disabled=true
    host.replaceChildren()
    if(value.trimStart().startsWith('v {xschem')){
      const kit=/sky130/.test(value)?'sky130A':/sg13/.test(value)?'ihp-sg13g2':/gf180|[np]fet_0\dv\d/.test(value)?'gf180mcuD':draft.kit
      facts.replaceChildren(el('small','xschem is reading the drawing…'))
      const read=await api('bench-schematic',{text:value,kit})
      if(mine!==asked||page!==revision)return
      draft.kit=kit
      draft.drawing=read.drawing
      text.value=read.netlist
      draft.svg=read.svg
    }else{
      const kit=/sky130_/.test(value)?'sky130A':/sg13_|sg13g2|npn13/.test(value)?'ihp-sg13g2':/[np]fet_0\dv\d/.test(value)?'gf180mcuD':''
      if(kit)draft.kit=kit
      text.value=value
    }
    drawn()
    await look()
  }
  file.onchange=async()=>{
    const picked=file.files[0]
    file.value=''
    if(!picked)return
    if(picked.size>2000000){$('notice').textContent='This file is larger than 2 MB.';return}
    const mine=++asked
    try{
      const value=await picked.text()
      if(mine===asked&&page===revision)await take(picked.name,value)
    }catch(error){facts.replaceChildren(el('p',error.message,'caution'));run.disabled=!circuit?.ready}
  }
  const examples=el('select')
  examples.ariaLabel='Examples'
  examples.add(new Option('Open an example…',''))
  benchExamples.forEach((e,i)=>examples.add(new Option(e.name,i)))
  examples.onchange=async()=>{
    const e=benchExamples[examples.value]
    examples.value=''
    if(!e)return
    Object.assign(draft,{kit:e.kit,kind:e.analysis.kind,probes:[...e.probes],corner:'tt'})
    Object.assign(draft.fields,{source:e.analysis.source,...e.analysis.kind==='dc'?{from:e.analysis.start,to:e.analysis.stop}:e.analysis.kind==='tran'?{time:e.analysis.stop}:{low:e.analysis.start,high:e.analysis.stop}})
    await take(e.name,e.text)
  }
  const draw=drawButton(()=>({text:text.value}),'Schematic of your netlist')
  if(!state.drawing)draw.disabled=true
  c.append(el('p','Simulate a circuit of your own with ngspice and the models of an open kit. Paste a SPICE netlist, or open a netlist or an xschem drawing (.sch).','placeIntro'),
    group('benchTop',group('',row(button('Open a file',()=>file.click()),examples,draw),file,text,facts,picture),form),host)
  drawn()
  look()
  if(draft.result)show(draft.result)
}

function benchReport(report,units){
  const {mode,metrics,total,passed,missing,cases,fixed,options}=report
  const chips=mode==='chips',what=chips?'simulated chips':'operating conditions'
  const box=group('benchSummary',el('h3',chips?(report.local?'Mismatch only':'Process and mismatch')+' · seed '+options.seed:'Operating conditions · '+options.supply))
  box.append(el('p',passed==null?'No limits set. The readings show how much the circuit changes.':passed+' of '+total+' '+what+' met every limit.','verdict'))
  if(missing)box.append(el('p',missing+' cases lack a reading. They cannot pass. Statistics use available readings only.','caution'))
  if(fixed.length)box.append(el('p','No confirmed statistical model for '+fixed.join(', ')+'. Treat their variation as untested.','caution'))
  const format=(m,v)=>benchNumber(v,units[m.name])
  if(chips){
    if(report.local)box.append(el('p','This kit describes the spread from chip to chip only for a few exact transistor sizes, and this circuit uses others. Here only the transistors of one chip differ from each other. For the spread of the process, run the 45 conditions.','caution'))
    box.append(el('small','Sigma measures the spread between chips. The bars count chips from the lowest reading to the highest.'))
    if(metrics.some(m=>m.sigma===0))box.append(el('p','A reading did not change. Check whether it depends on a device with a statistical model.','caution'))
    box.append(benchTable(['Reading','Measured','Mean','Sigma','Outside limits'],metrics.map(m=>[m.name,m.count,format(m,m.mean),format(m,m.sigma),m.failed])))
    for(const m of metrics.filter(m=>m.count)){
      const bars=group('benchHistogram',...m.bins.map(count=>{
        const bar=el('span')
        bar.style.height=100*count/Math.max(...m.bins)+'%'
        bar.title=count+' chips'
        return bar
      }))
      bars.setAttribute('role','img')
      bars.setAttribute('aria-label','Chip counts, low to high: '+m.bins.join(', '))
      box.append(group('benchDistribution',el('b',m.name),el('span',format(m,m.low)),bars,el('span',format(m,m.high))))
    }
  }else{
    box.append(el('small','★ marks the smallest margin to a limit. With no limit, both extremes are marked. × means outside a limit.'))
    const rows=cases.map(({corner,percent,temp,volts},i)=>[corner.toUpperCase(),percent+'%',benchNumber(volts,'V'),temp+' °C',...metrics.map(m=>{
      const v=m.values[i]
      if(v==null)return 'Missing'
      return (m.worst.includes(i)?'★ ':'')+(v<m.min||v>m.max?'× ':'')+format(m,v)
    })])
    box.append(benchTable(['Corner','Change','Supply','Temperature',...metrics.map(m=>m.name)],rows))
  }
  return box
}

function benchChecks(draft){
  const {result}=draft,units=result.metrics
  const opts=draft.options??={limits:[],supply:'',seed:1}
  const box=group('benchForm benchChecks'),picks=group(''),output=group(''),status=group(''),actions=row()
  const paint=()=>output.replaceChildren(...Object.values(draft.reports||{}).map(r=>benchReport(r,units)))
  function edited(){
    draft.reports={}
    paint()
    status.replaceChildren()
    draft.cancel?.()
  }
  function choose(){
    const available=Object.keys(units).filter(n=>!opts.limits.some(r=>r.name===n))
    picks.replaceChildren(...opts.limits.map(rule=>{
      const field=(key,label)=>deviceInput(say(label)+' ('+(units[rule.name]||say('ratio'))+')',rule[key]??'',v=>{rule[key]=v;edited()})
      return group('benchPick',el('b',rule.name),field('min','Lower'),field('max','Upper'),button('Remove',()=>{
        opts.limits=opts.limits.filter(r=>r!==rule);edited();choose()
      },'link'))
    }))
    if(available.length&&opts.limits.length<12)picks.append(benchSelect('Add a reading',[['','Choose a reading…'],...available.map(n=>[n,say(n)+' ('+(units[n]||say('ratio'))+')'])],'',name=>{
      if(name){opts.limits.push({name});edited();choose()}
    }))
  }
  async function check(mode){
    const progress=el('progress'),label=el('span','Starting…')
    let job,stopped=false
    const cancel=()=>{
      stopped=true
      label.textContent='Stopping…'
      if(job)api('bench-stop',{job}).catch(()=>{})
    }
    draft.cancel=cancel
    status.replaceChildren(group('benchWait',progress,label,button('Stop',cancel)))
    for(const b of actions.children)b.disabled=true
    try{
      const started=await api('bench-start',{token:result.token,mode,options:opts})
      job=started.job
      progress.max=started.total
      if(stopped)cancel()
      while(!stopped){
        const {report,done}=await api('bench-status',{job})
        if(stopped||draft.result!==result)break
        if(report){
          draft.reports??={}
          draft.reports[mode]=report
          paint()
          status.replaceChildren()
          break
        }
        progress.value=done
        label.textContent=done+' of '+started.total+' complete'
        await new Promise(resolve=>setTimeout(resolve,500))
      }
    }catch(error){status.replaceChildren(el('p',error.message,'caution'))}
    finally{
      if(stopped)status.replaceChildren(el('small','Stopped.'))
      if(draft.cancel===cancel)draft.cancel=null
      for(const b of actions.children)b.disabled=false
    }
  }
  box.append(el('h3','Corners and mismatch'),el('p','Pick readings from this run. Limits are optional. Use the units shown, for example 10u for 10 µA.'),picks)
  choose()
  if(draft.kit==='ideal')box.append(el('small','Ideal parts have no process corners or statistical models.'))
  else{
    const supplies=Object.entries(result.supplies).map(([name,v])=>[name,name+' · '+benchNumber(v,'V')])
    box.append(group('benchFields',benchSelect('Supply',[['','Choose a source…'],...supplies],opts.supply,v=>{opts.supply=v;edited()}),
      deviceInput('Seed',opts.seed,v=>{opts.seed=Number(v);edited()})))
    if(draft.kit==='sky130A')box.append(el('small','SKY130 describes the spread from chip to chip only for some exact transistor sizes. With any other size, only the transistors of one chip differ from each other.'))
    if(!supplies.length)box.append(el('small','For the matrix, add a constant voltage source such as Vdd vdd 0 1.8.'))
    box.append(el('small','The matrix checks five corners at −10%, nominal and +10% supply, each at −40, 27 and 125 °C. Chips use the original supply at '+result.temp+' °C. Repeat the seed to repeat the sample.'))
    actions.append(button('Run 45 conditions',()=>check('matrix')),button('Run 100 chips',()=>check('chips')))
    box.append(actions,status,output)
    paint()
  }
  return box
}

function benchSave(draft){
  const {result}=draft,message=el('small')
  let destination=project||state.projects?.[0]||'',title=draft.title||''
  const save=button('Save to a project',async()=>{
    if(draft.cancel){message.textContent='Wait for the check to finish or stop it first.';return}
    save.disabled=true
    try{
      const item=await api('bench-save',{token:result.token,project:destination,block:'',name:title,options:draft.options})
      const entry=state.catalog.items.find(p=>p.name===destination)
      if(entry)entry.count++
      if(project===destination)state.blocks.push(item)
      message.textContent='Saved '+item.name+' in '+titled(destination)+'. Open it from Designs.'
    }catch(e){message.textContent=e.message}
    finally{save.disabled=false}
  })
  if(!state.projects?.length)return group('benchForm',el('p','Create a private project to save this run.'),button('New project',()=>newProject()))
  return group('benchForm benchSave',el('b','Save this run as a new design'),group('benchFields',
    benchSelect('Project',state.projects.map(p=>[p,titled(p)]),destination,v=>{destination=v}),
    deviceInput('Design name',title,v=>{title=v},96)),row(save,message))
}

async function benchOpen(item){
  const stamp=revision
  const {inputs,result,options,reports,drawing,svg}=await api('bench-open',{key:item.id})
  if(revision!==stamp)return
  const {analysis:a,...base}=inputs
  benchDraft.cancel?.()
  Object.assign(benchDraft,base,{kind:a.kind,fields:{source:a.source,node:a.node,reference:a.reference,
    from:a.start,to:a.stop,time:a.stop,low:a.start,high:a.stop},title:item.name,result,options,reports,drawing,svg,cancel:null})
  openTool('Netlist schematic')
}
