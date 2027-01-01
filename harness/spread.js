// Beyond the fixed test of an RF design: 200 simulated chips, the corner behind each worst value and the parts that make the noise.
const chipCounts=200,chipSeconds={lna:9,spdt:18,pa:48,ldo:8,ota5t:17,miller:26,comparator:24,iref:60,ringosc:60}
// The analog circuits whose transistors can differ inside one chip.
const isMatched=name=>!!state.matched?.includes(name)
const chipsOf=name=>isMatched(name)?100:chipCounts
const chipKinds={transistors:'the transistors',resistors:'the resistors',capacitors:'the capacitors'}
const chipProcess={tt:'typical transistors',ss:'slow transistors',ff:'fast transistors',typ:'typical parts',wcs:'slow parts at 1.9 V',bcs:'fast parts at 2.1 V',sf:'slow NMOS and fast PMOS',fs:'fast NMOS and slow PMOS'}
const chipNumber=v=>String(Number(v.toPrecision(4))).replace('-','−')
const chipUnit=metric=>({dbm:' dBm',dbc:' dBc',db:' dB',mw:' mW',pct:' %'})[metric.split('_').at(-1)]||(typeof metricUnit==='function'?storySpaced(metricUnit(metric)):'')
// A spread with two figures, and the middle to the same decimal.
function chipSpread(m){
  const places=Math.max(0,Math.min(6,1-Math.floor(Math.log10(m.sd||1))))
  return m.mean.toFixed(places).replace('-','−')+' ± '+m.sd.toFixed(places)+chipUnit(m.metric)
}
// mos_ss_27, mos_tt_125_rx or hbt_wcs_85, as the tests name their corners.
function cornerName(key){
  const found=/^(?:mos_|hbt_)?([a-z]{2,3})_(-?\d+)(?:_([a-z]+))?$/.exec(key||'')
  if(!found)return key||''
  const state={tx:'transmit',rx:'receive'}[found[3]]
  return [chipProcess[found[1]]||found[1].toUpperCase(),found[2].replace('-','−')+'\u00a0°C',state].filter(Boolean).join(' · ')
}
// The kind of part that moves a measurement most, when it clearly leads. Variances add, so shares use squares.
function chipDriver(alone={}){
  const parts=Object.entries(alone).map(([kind,sd])=>[kind,sd*sd]).sort((a,b)=>b[1]-a[1])
  const total=parts.reduce((sum,[,v])=>sum+v,0)
  if(!total)return ''
  return parts[0][1]/total>=.6?'Moved mostly by '+chipKinds[parts[0][0]]:'Moved by '+chipKinds[parts[0][0]]+' and '+chipKinds[parts[1][0]]
}
// What the page says about the chips, without drawing it.
function chipFacts(data){
  const share=data.passed/data.chips,low=Math.round(data.interval[0]*100),high=Math.round(data.interval[1]*100)
  // A measurement every chip shares to within a hundredth of a percent says nothing here, unless it fails.
  const shown=data.metrics.filter(m=>m.failed||m.sd>Math.abs(m.mean)*1e-4)
  const worst=data.metrics.filter(m=>m.failed).sort((a,b)=>b.failed-a.failed)[0]
  return {shown,tone:share>=.95?'ok':share>=.5?'':'caution',
    title:data.passed+' of '+data.chips+' chips meet every limit',
    range:'With this many simulated chips, the true share is likely '+(low===high?low:low+'–'+high)+'%. Real silicon can differ.',
    worst:worst?worst.metric:'',
    missing:data.chips-data.simulated}
}
function chipPlot(m){
  const ns='http://www.w3.org/2000/svg',W=420,H=86,base=62
  const tag=(type,attrs,text='')=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text)node.textContent=text
    return node
  }
  const bounds=[m.min,m.max].filter(v=>v!=null),least=Math.min(...m.values),most=Math.max(...m.values),reach=most-least||Math.abs(most)||1
  // A limit far from every chip would squeeze the chips into one column: it is named below instead of drawn.
  const near=bounds.filter(v=>v>least-reach*2&&v<most+reach*2)
  const low=Math.min(least,...near)-reach*.08,high=Math.max(most,...near)+reach*.08
  const x=v=>8+(v-low)/(high-low)*(W-16),bins=34,width=(high-low)/bins,counts=Array.from({length:bins},()=>[0,0])
  const outside=v=>(m.min!=null&&v<m.min)||(m.max!=null&&v>m.max)
  for(const v of m.values)counts[Math.min(bins-1,Math.floor((v-low)/width))][outside(v)?1:0]++
  const peak=Math.max(...counts.map(([a,b])=>a+b))
  const svg=tag('svg',{viewBox:`0 0 ${W} ${H}`,role:'img'})
  svg.setAttribute('aria-label',metricName(m.metric)+': '+chipNumber(least)+' to '+chipNumber(most)+' over '+m.values.length+' chips')
  counts.forEach(([good,bad],i)=>{
    const at=x(low+i*width)+1,wide=(W-16)/bins-2
    for(const [count,under,fill] of [[good,0,'#257de0'],[bad,good,'#c2410c']])if(count){
      const tall=count/peak*48
      svg.append(tag('rect',{x:at,y:base-under/peak*48-tall,width:wide,height:tall,fill,rx:1}))
    }
  })
  svg.append(tag('line',{x1:8,x2:W-8,y1:base,y2:base,stroke:'#c9cfe2'}))
  for(const v of near)svg.append(tag('line',{x1:x(v),x2:x(v),y1:6,y2:base+5,stroke:'#131837','stroke-width':1.5,'stroke-dasharray':'4 3'}),
    tag('text',{x:x(v),y:H-6,'text-anchor':x(v)>W-60?'end':x(v)<60?'start':'middle','font-size':12,'font-weight':600,fill:'#131837'},chipNumber(v)))
  // The ends of the axis, unless a limit is written there already.
  for(const [v,anchor] of [[least,'start'],[most,'end']])if(near.every(b=>Math.abs(x(b)-x(v))>62))
    svg.append(tag('text',{x:Math.max(8,Math.min(W-8,x(v))),y:H-6,'text-anchor':anchor,'font-size':12,fill:'#586383'},chipNumber(v)))
  return svg
}
const noiseNames={xlb:'XLb · loss of the base coil',xle:'XLe · loss of the emitter coil',xlc:'XLc · loss of the load coil',xq1:'XQ1 · input transistor',xq2:'XQ2 · cascode transistor',xqb:'XQB · bias transistor',xrp:'XRp · load resistor',xr1:'XR1 · cascode bias resistor',xr2:'XR2 · cascode bias resistor',
  xlg:'XLg · loss of the gate coil',xls:'XLs · loss of the source coil',xld:'XLd · loss of the load coil',xm1:'XM1 · input transistor',xm2:'XM2 · cascode transistor',
  xmb:'XMB · bias transistor',xrb:'XRB · bias resistor',xrg:'XRG · gate bias resistor',xcin:'XCin · input capacitor',xco:'XCo · output capacitor'}
function noiseList(noise){
  const list=group('noiseList'),big=noise.parts.filter(p=>p.share>=.01),rest=noise.parts.filter(p=>p.share<.01).reduce((sum,p)=>sum+p.share,0)
  for(const p of big){
    const bar=el('i'),name=noiseNames[p.part]||p.part.toUpperCase()
    bar.style.setProperty('width',(p.share/big[0].share*100).toFixed(1)+'%')
    list.append(group('noiseRow',el('span',name),group('noiseBar',bar),el('b',Math.round(p.share*100)+'%'),el('small','NF '+p.without_db.toFixed(2)+' dB without it')))
  }
  if(rest>=.005)list.append(el('small','Everything else: '+(rest*100).toFixed(1)+'%'))
  return list
}
function chipResult(data,bench){
  const facts=chipFacts(data),host=group('chipResult',el('p',facts.title,'verdict'+(facts.tone?' '+facts.tone:'')),el('p',facts.range))
  if(facts.missing)host.append(el('p',facts.missing+' chips did not simulate and count as failed.','caution'))
  const grid=group('chipGrid')
  for(const m of facts.shown){
    const limits=[m.min!=null?'limit ≥ '+chipNumber(m.min):'',m.max!=null?'limit ≤ '+chipNumber(m.max):''].filter(Boolean).join(' · ')
    const card=group('chipMetric',group('measureName',el('span',metricName(m.metric)),el('b',chipSpread(m))),chipPlot(m),
      el('small',[limits||'no limit set',limits?(m.failed?m.failed+' of '+data.simulated+' chips outside':'every chip inside'):''].filter(Boolean).join(' · '),m.failed?'caution':''),
      el('small',chipDriver(m.sd_alone)),...(m.silent?[el('small',m.silent+' of them gave no value: the circuit did not do its job in those chips.','caution')]:[]))
    if(m.corner)card.append(el('small','Fixed test: '+chipNumber(m.fixed)+chipUnit(m.metric)+' · set by '+cornerName(m.corner)))
    grid.append(card)
  }
  host.append(grid)
  if(data.noise)host.append(el('h3','Where the noise comes from'),
    el('p','Noise figure '+data.noise.nf_db.toFixed(2)+' dB at '+rfGHzOf(bench)+' GHz with typical parts. Each bar is the share of the noise the amplifier adds.'),noiseList(data.noise))
  if(isMatched(bench))host.append(el('small','ngspice with the mismatch models of SKY130, typical process at 27 °C. Only the transistors of one chip differ from each other. The process and the temperature are in the fixed test, which still decides.'))
  else host.append(el('small','ngspice with the statistical models of the IHP kit, at 27 °C and '+rfVolts(bench)+'. The coils are exact, and differences between two devices of the same chip are not included. Advisory: the fixed test still decides.'))
  return host
}
// load(peek) returns the kept chips of a design, or runs them. With peek it never starts anything.
function chipPanel(bench,load){
  const count=chipsOf(bench)
  const host=group('chipPanel'),intro=el('p',(isMatched(bench)?'The fixed test makes every transistor of a chip exactly alike. In a real chip two equal transistors always differ a little, and that moves the offset and the bias. This simulates '+count+' chips of this version with those differences.':rfFacts(bench).bipolar?'The fixed test moves all the parts and the supply to their ends together. Real chips are seldom that far off. This simulates '+chipCounts+' chips where transistors, resistors and capacitors vary as the process kit says they do.':
    'The fixed test varies the transistors and the temperature, one corner at a time, and keeps resistors and capacitors typical. This simulates '+chipCounts+' chips where all three vary together, as the process kit says they do.'))
  const go=button('Simulate '+count+' chips',async()=>{
    const meter=workMeter('Simulating '+count+' chips')
    meter.show({seconds:0,typical:chipSeconds[rfFamily(bench)]})
    host.replaceChildren(group('workCard',meter))
    try{host.replaceChildren(chipResult(await load(false),bench))}
    catch(error){host.replaceChildren(el('p',error.message,'caution'),go)}
  })
  host.append(intro,go)
  load(true).then(data=>{
    if(!data||!go.isConnected)return
    if(!data.earlier)return host.replaceChildren(chipResult(data,bench))
    const past=el('details')
    past.append(el('summary','Earlier result with another or unknown test setup'),chipResult(data.earlier,bench))
    host.append(past)
  }).catch(()=>{})
  return host
}
