// The coils of an RF result as shapes of the process kit, solved by the field simulator, and the circuit tested again with them.
const coilMetals=[['TopMetal1','#f0a25e'],['TopMetal2','#5b87dd'],['TopVia2','#1f3f80']]
const coilDigits=v=>String(Number(v.toPrecision(3))).replace('-','−')
function coilTag(type,attrs,text=''){
  const node=document.createElementNS('http://www.w3.org/2000/svg',type)
  for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
  if(text!=='')node.textContent=text
  return node
}
// The real outline, from the same file that the simulator read.
function coilDrawing(coil,part){
  const all=Object.values(coil.drawing).flat(2),xs=all.map(p=>p[0]),ys=all.map(p=>p[1])
  const left=Math.min(...xs),right=Math.max(...xs),low=Math.min(...ys),high=Math.max(...ys),pad=(right-left)*.04
  const svg=coilTag('svg',{viewBox:[left-pad,-high-pad,right-left+2*pad,high-low+2*pad].join(' '),role:'img',
    'aria-label':part+': octagonal coil, '+Math.round(right-left)+' by '+Math.round(high-low)+' µm'})
  for(const [metal,fill] of coilMetals)for(const points of coil.drawing[metal]||[])
    svg.append(coilTag('polygon',{points:points.map(([x,y])=>x+','+-y).join(' '),fill,'fill-opacity':metal==='TopVia2'?1:.85}))
  return {svg,wide:right-left,tall:high-low}
}
function coilCurve(name,unit,ghz,values,at,here){
  const W=250,H=112,X0=34,X1=W-8,Y0=12,Y1=H-22
  // A coil near its resonance grows without end: the picture stops at three times the value that counts.
  const top=Math.max(here*1.25,Math.min(Math.max(...values),here*2.2)),x=f=>X0+(f-ghz[0])/(ghz.at(-1)-ghz[0])*(X1-X0),y=v=>Y1-Math.max(0,Math.min(v,top))/top*(Y1-Y0)
  const svg=coilTag('svg',{viewBox:`0 0 ${W} ${H}`,role:'img','aria-label':name+' from '+coilDigits(ghz[0])+' to '+coilDigits(ghz.at(-1))+' GHz. '+coilDigits(here)+unit+' at '+at+' GHz.'})
  const {out}=rfSteps(0,top,3)
  for(const v of out)svg.append(coilTag('line',{x1:X0,x2:X1,y1:y(v),y2:y(v),stroke:'#e4e8f2'}),coilTag('text',{x:X0-5,y:y(v)+4,'text-anchor':'end','font-size':11,fill:'#586383'},coilDigits(v)))
  svg.append(coilTag('text',{x:X0-5,y:H-7,'text-anchor':'end','font-size':11,fill:'#586383'},'GHz'))
  for(const f of rfSteps(ghz[0],ghz.at(-1),4).out)svg.append(coilTag('text',{x:x(f),y:H-7,'text-anchor':'middle','font-size':11,fill:'#586383'},coilDigits(f)))
  svg.append(coilTag('polyline',{points:ghz.map((f,i)=>x(f).toFixed(1)+','+y(values[i]).toFixed(1)).join(' '),fill:'none',stroke:'#257de0','stroke-width':2,'stroke-linejoin':'round'}),
    coilTag('line',{x1:x(at),x2:x(at),y1:Y0,y2:Y1,stroke:'#131837','stroke-dasharray':'4 3'}),coilTag('circle',{cx:x(at),cy:y(here),r:4.5,fill:'#131837',stroke:'#fff','stroke-width':1.5}))
  return group('coilCurve',group('measureName',el('span',name),el('b',coilDigits(here)+unit)),svg)
}
function coilCard(row,ghz){
  if(row.line)return group('coilCard coilLine',group('measureName',el('span',row.part),el('b',coilDigits(row.wanted_nh*1000)+' pH')),
    el('small','So small that it is a short piece of wire. The layout sets it, so it keeps the assumed loss.'))
  const c=row.coil,{svg,wide,tall}=coilDrawing(c,row.part),turns=c.shape.turns
  return group('coilCard',group('measureName',el('span',row.part),el('b',coilDigits(c.l_nh)+' nH · Q '+c.q.toFixed(1))),
    group('coilBody',svg,group('',coilCurve('Inductance',' nH',c.ghz,c.curve_l,ghz,c.l_nh),coilCurve('Quality (Q)','',c.ghz,c.curve_q,ghz,c.q))),
    el('small','The design asks for '+coilDigits(row.wanted_nh)+' nH.'),
    el('small',(turns===1?'1 turn':turns+' turns')+' · track '+c.width_um+' µm · gap '+c.space_um+' µm · '+Math.round(wide)+' × '+Math.round(tall)+' µm with its leads'),
    c.resonance_ghz?el('small','Resonates at '+coilDigits(c.resonance_ghz)+' GHz'):'')
}
function coilTable(data){
  const table=el('table','','coilTable'),head=el('tr'),after=data.after,tuned=data.tuned?.better?data.tuned:null
  const sets=[['Assumed coils',data.before],['Simulated coils',after],...(tuned?[['After tuning',tuned]]:[])]
  head.append(el('th','Worst of the corners'),...sets.map(([name])=>el('th',name)),el('th','Limit'))
  table.append(head)
  const order=['nf_db','pae_pct','s21_db','pout_dbm','s11_db','s22_db','h2_dbc','pdc_mw','mu']
  for(const metric of order)if(after.readings[metric]!=null){
    const limit=data.limits[metric]||{},line=el('tr')
    line.append(el('th',metricName(metric)))
    for(const [,set] of sets){
      const v=set.readings[metric],bad=(limit.min!=null&&v<limit.min)||(limit.max!=null&&v>limit.max)
      const cell=el('td',chipNumber(v)+chipUnit(metric),bad?'caution':'')
      if(bad)cell.append(el('small','outside the limit'))
      line.append(cell)
    }
    line.append(el('td',[limit.min!=null?'≥ '+chipNumber(limit.min):'',limit.max!=null?'≤ '+chipNumber(limit.max):''].filter(Boolean).join(' · ')||'none'))
    table.append(line)
  }
  return group('tableScroll',table)
}
function coilVerdict(data){
  const tuned=data.tuned?.better?data.tuned:null
  if(data.after.passed)return ['The design still meets every limit with simulated coils','ok']
  if(tuned?.passed)return ['With simulated coils the first sizes do not meet every limit. Tuned again, they do','ok']
  return ['With simulated coils the design does not meet every limit, even after tuning the sizes again','caution']
}
function coilResult(data,bench,load,again){
  const [title,tone]=coilVerdict(data),tuned=data.tuned?.better?data.tuned:null
  // After tuning, the coils are the ones that were solved again.
  const shown=[...(tuned?.coils||data.coils.filter(c=>!c.line)),...data.coils.filter(c=>c.line).map(c=>{
    const moved=tuned?.changes.find(x=>x.label.split(' ')[0]===c.part)
    return moved?{...c,wanted_nh:moved.to}:c
  })]
  const host=group('coilResult',el('p',title,'verdict '+tone),coilTable(data),el('p',data.after.passed||tuned?.passed?say('To go on from here, use the numbers of this column')+': '+say(data.after.passed?'Simulated coils':'After tuning')+'.':''),group('coilGrid',...shown.map(row=>coilCard(row,data.ghz))))
  if(tuned){
    const list=el('ul')
    for(const c of tuned.changes)list.append(el('li',c.label+': '+chipNumber(c.from)+' → '+chipNumber(c.to)))
    host.append(el('h4','What the tuning changed'),list)
  }else if(data.tuned)host.append(el('small','The local search tested '+data.tuned.tested+' other sizes for the remaining parts and found nothing better.'))
  else host.append(el('small','The other parts were not tuned: this circuit is not the one that the local search knows.'))
  host.append(row(button('Save circuit and coils',async()=>{
    const raw=atob(await load('save'))
    saveFile(Uint8Array.from(raw,c=>c.charCodeAt(0)),bench+'-coils.zip','application/zip')
  }),button('Simulate again',again)),
  el('small','Shapes of the IHP kit in the top metals, solved by openEMS with the recipe that the kit compares with a measured coil. Two coils do not see each other here, and the wires between parts are not included. Advisory: the fixed test still decides.'))
  return host
}
// load('read') gives the kept state, load('start') begins the work. Closing the page does not stop it.
function coilPanel(bench,load){
  const host=group('chipPanel coilPanel')
  const intro=()=>el('p','The fixed test assumes how good a coil is. This draws each coil with a shape of the process kit, solves its fields and repeats the same test with the result. When a limit is missed, it tunes the sizes again around the real coils.')
  const note=()=>el('small','The first time takes about 5 to 20 minutes per coil. Solved coils are kept, so the next time is quick.')
  const go=()=>button('Simulate the coils',()=>begin())
  function wait(data,meter=null){
    if(!meter){
      meter=workMeter('Simulating the coils')
      const stop=button('Stop',async()=>{
        stop.disabled=true
        show(await load('stop').catch(()=>null))
      })
      meter.missed=el('p')
      host.replaceChildren(group('workCard',meter,meter.missed,row(stop,el('small','You can leave this page. The work goes on.'))))
    }
    meter.show({seconds:data.seconds,share:data.share,stages:data.stages})
    meter.missed.hidden=!data.missed?.length
    meter.missed.textContent=data.missed?.length?say('It tunes for the limits that are missed')+': '+data.missed.map(r=>say(metricName(r.metric))+' '+say('by')+' '+coilDigits(r.away)+chipUnit(r.metric)).join(' · '):''
    setTimeout(async()=>{
      if(!host.isConnected||!meter.isConnected)return
      try{
        const next=await load('read')
        if(!meter.isConnected)return
        next?.state==='Running'?wait(next,meter):show(next)
      }catch{wait(data,meter)}
    },2000)
  }
  async function begin(){
    try{show(await load('start'))}
    catch(error){host.replaceChildren(intro(),el('p',error.message,'caution'),go(),note())}
  }
  function show(data){
    if(data?.state==='Running')return wait(data)
    if(data?.state==='Done')return host.replaceChildren(coilResult(data,bench,load,begin))
    host.replaceChildren(intro(),...(data?.error?[el('p',data.error,'caution')]:[]),go(),note())
  }
  show(null)
  load('read').then(data=>{if(data)show(data)}).catch(()=>{})
  return host
}
