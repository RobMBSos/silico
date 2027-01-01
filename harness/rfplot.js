// Frequency response chart. Every curve shares one dB axis, the scored band is shaded and the limits
// are drawn. The crosshair reads every curve at once, a click leaves a marker, a drag zooms, and the
// bandwidths are read from the curves themselves. Colours follow the curve, never its position.
const rfInk=['#257de0','#f47230','#00b894','#f2a600','#ee7fac','#008a17','#6a4ce2','#ec4647']
function rfLabel(key){
  if(key==='nf_db')return 'NF'
  const m=/^(?:[a-z]+_)?s(\d)(\d)_db$/.exec(key)
  return m?'S'+m[1]+m[2]:key
}
const rfGHz=f=>String(+f.toFixed(3))
const rfDB=v=>Number.isFinite(v)?(Math.abs(v)<.005?0:v).toFixed(2):'—'
const rfAt=f=>f.toFixed(3)
function rfSteps(lo,hi,count){
  const raw=Math.max(hi-lo,1e-9)/count,pow=10**Math.floor(Math.log10(raw))
  const step=[1,2,5,10].map(m=>m*pow).find(s=>s>=raw*.999)
  const out=[]
  for(let v=Math.ceil(lo/step-1e-9)*step;v<=hi+step*1e-6;v+=step)out.push(+v.toFixed(9))
  return {step,out}
}
// The row each marker flag is drawn on, so flags closer than their width do not cover each other. null positions are skipped.
function rfFlagRows(xs,width=28){
  const rows=xs.map(()=>0),last=[]
  for(const n of xs.map((_,i)=>i).filter(i=>xs[i]!=null).sort((a,b)=>xs[a]-xs[b])){
    let row=last.findIndex(end=>xs[n]-end>=width)
    if(row<0)row=last.length
    last[row]=xs[n]
    rows[n]=row
  }
  return rows
}
// Frequencies where a curve crosses a level, by straight lines between samples.
function rfCross(ghz,values,level){
  const out=[]
  for(let i=1;i<values.length;i++){
    const a=values[i-1]-level,b=values[i]-level
    if(a===0)out.push(ghz[i-1])
    else if(a*b<0)out.push(ghz[i-1]+(ghz[i]-ghz[i-1])*a/(a-b))
  }
  return out
}
const rfNear=(ghz,f)=>ghz.reduce((best,g,i)=>Math.abs(g-f)<Math.abs(ghz[best]-f)?i:best,0)
// What a reader of a paper looks for: the gain peak, its 3 dB bandwidth and where each port is matched.
// A switch has no peak: its loss and isolation are read at the middle of the band.
function rfDerive(ghz,series,band){
  const facts=[],middle=band?(band[0]+band[1])/2:(ghz[0]+ghz.at(-1))/2
  for(const s of series){
    if(s.role==='loss'||s.role==='isolation'){
      const at=rfNear(ghz,middle)
      facts.push({kind:s.role,key:s.key,ghz:ghz[at],db:-s.values[at]})
    }
    if(s.role==='gain'){
      const peak=Math.max(...s.values),at=s.values.indexOf(peak),level=peak-3
      const cuts=rfCross(ghz,s.values,level)
      const low=cuts.filter(f=>f<ghz[at]).pop(),high=cuts.find(f=>f>ghz[at])
      facts.push({kind:'peak',key:s.key,ghz:ghz[at],db:peak})
      facts.push({kind:'width',key:s.key,level,low,high,from:low??ghz[0],to:high??ghz.at(-1),open:low===undefined||high===undefined})
    }
    if(s.role==='match'){
      const centre=band?(band[0]+band[1])/2:ghz[s.values.indexOf(Math.min(...s.values))]
      const near=rfNear(ghz,centre)
      if(s.values[near]>-10){facts.push({kind:'unmatched',key:s.key,ghz:ghz[near],db:s.values[near]});continue}
      const cuts=rfCross(ghz,s.values,-10)
      const low=cuts.filter(f=>f<ghz[near]).pop(),high=cuts.find(f=>f>ghz[near])
      facts.push({kind:'match',key:s.key,low,high,from:low??ghz[0],to:high??ghz.at(-1),open:low===undefined||high===undefined})
    }
  }
  return facts
}
function rfPlot({ghz,series,band=null,limits=[],other=null,caption=''}){
  const X0=58,Y0=30,ns='http://www.w3.org/2000/svg'
  // The drawing takes the width it is given, so its text stays the same size in a narrow pane.
  let W=960,H=440,X1=W-66,Y1=H-42
  const word=typeof say==='function'?say:text=>text
  const tag=(type,attrs={},text='')=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text!=='')node.textContent=text
    return node
  }
  series=series.map((s,i)=>({...s,label:word(s.label||rfLabel(s.key)),ink:rfInk[i%rfInk.length]}))
  // Room at the right for the name at the end of each curve.
  const edge=Math.max(66,30+Math.max(...series.map(s=>s.label.length))*7.4)
  X1=W-edge
  const full=[ghz[0],ghz.at(-1)],hidden=new Set(),markers=[],span=full[1]-full[0]
  // A narrow band inside a wide sweep opens on the band's neighbourhood, where the design lives.
  const narrow=band&&(band[1]-band[0])<span*.5,centre=band?(band[0]+band[1])/2:0
  const near=narrow?[Math.max(centre-Math.max((band[1]-band[0])*6,span*.09),full[0]),Math.min(centre+Math.max((band[1]-band[0])*6,span*.09),full[1])]:[...full]
  let view=[...near],cursor=null,ghost=!!other,scale=null
  const shown=()=>series.filter(s=>!hidden.has(s.key))
  const nearest=f=>{
    let best=0
    for(let i=1;i<ghz.length;i++)if(Math.abs(ghz[i]-f)<Math.abs(ghz[best]-f))best=i
    return best
  }
  const inView=i=>ghz[i]>=view[0]-1e-9&&ghz[i]<=view[1]+1e-9
  const svg=tag('svg',{role:'img',tabindex:0,'aria-label':'Frequency response in dB by frequency in GHz. Arrow keys move the crosshair and Enter leaves a marker.'})
  const clip='rfclip'+Math.random().toString(36).slice(2,8)
  const base=tag('g'),marks=tag('g'),hair=tag('g',{'pointer-events':'none'}),pick=tag('rect',{fill:'#2923bc','fill-opacity':.1,stroke:'#2923bc','stroke-opacity':.5,visibility:'hidden'})
  svg.append(base,marks,hair,pick)
  const tip=el('div','','rfTip'),stage=group('rfStage',svg,tip),read=el('output','','rfRead')
  tip.hidden=true
  const legend=group('rfKeys'),views=group('rfViews'),table=el('table','','rfMarks'),facts=group('rfFacts'),values=el('details','','rfValues')
  function compute(){
    const idx=ghz.map((_,i)=>i).filter(inView)
    const all=[]
    for(const s of shown()){
      for(const i of idx)all.push(s.values[i])
      if(ghost&&other?.curves[s.key])for(const i of idx)all.push(other.curves[s.key][i])
      for(const l of limits)if(l.key===s.key)all.push(l.min??l.max)
    }
    if(!all.length)all.push(-1,1)
    let lo=Math.min(...all),hi=Math.max(...all)
    if(hi-lo<1){lo-=.5;hi+=.5}
    const {step}=rfSteps(lo,hi,7)
    lo=Math.floor((lo-step*.15)/step)*step
    hi=Math.ceil((hi+step*.15)/step)*step
    const x=f=>X0+(f-view[0])/(view[1]-view[0])*(X1-X0),y=d=>Y1-(d-lo)/(hi-lo)*(Y1-Y0)
    scale={x,y,lo,hi,step,idx}
  }
  function path(values,idx){
    // One sample outside each edge keeps the curve running to the frame.
    const from=Math.max(0,idx[0]-1),to=Math.min(ghz.length-1,idx.at(-1)+1)
    let d=''
    for(let i=from;i<=to;i++)d+=(d?'L':'M')+scale.x(ghz[i]).toFixed(1)+' '+scale.y(values[i]).toFixed(1)
    return d
  }
  function interp(values,f){
    const i=nearest(f),j=ghz[i]<=f?Math.min(i+1,ghz.length-1):Math.max(i-1,0)
    if(i===j||ghz[i]===ghz[j])return values[i]
    return values[i]+(values[j]-values[i])*(f-ghz[i])/(ghz[j]-ghz[i])
  }
  function draw(){
    compute()
    const {x,y,lo,hi,step,idx}=scale
    svg.setAttribute('viewBox',`0 0 ${W} ${H}`)
    pick.setAttribute('y',Y0)
    pick.setAttribute('height',Y1-Y0)
    base.replaceChildren()
    const defs=tag('defs'),cp=tag('clipPath',{id:clip})
    cp.append(tag('rect',{x:X0,y:Y0,width:X1-X0,height:Y1-Y0}))
    defs.append(cp)
    base.append(defs,tag('rect',{x:X0,y:Y0,width:X1-X0,height:Y1-Y0,fill:'#fff'}))
    if(band&&band[1]>view[0]&&band[0]<view[1]){
      const a=Math.max(x(band[0]),X0),b=Math.min(x(band[1]),X1)
      base.append(tag('rect',{x:a,y:Y0,width:Math.max(b-a,1.5),height:Y1-Y0,fill:'#2923bc','fill-opacity':.07}),
        tag('text',{x:Math.min(Math.max((a+b)/2,X0+70),X1-70),y:Y1-8,'text-anchor':'middle',class:'rfNote'},rfGHz(band[0])+' – '+rfGHz(band[1])+' GHz'))
    }
    for(let v=Math.round(lo/step)*step;v<=hi+step*1e-6;v+=step){
      base.append(tag('line',{x1:X0,x2:X1,y1:y(v),y2:y(v),class:'rfGrid'}),tag('text',{x:X0-8,y:y(v)+4,'text-anchor':'end',class:'rfTick'},String(+v.toFixed(6))))
    }
    for(const f of rfSteps(view[0],view[1],9).out){
      base.append(tag('line',{x1:x(f),x2:x(f),y1:Y1,y2:Y1+5,class:'rfAxis'}),tag('text',{x:x(f),y:Y1+20,'text-anchor':'middle',class:'rfTick'},String(+f.toFixed(4))))
    }
    base.append(tag('line',{x1:X0,x2:X1,y1:Y1,y2:Y1,class:'rfAxis'}),tag('text',{x:X1,y:H-6,'text-anchor':'end',class:'rfNote'},'GHz'),tag('text',{x:X0-8,y:Y0-14,'text-anchor':'end',class:'rfNote'},'dB'))
    // Limits with the same level share one line and one label.
    const levels=new Map()
    for(const l of limits){
      if(hidden.has(l.key)||!series.some(s=>s.key===l.key))continue
      const level=l.min??l.max,id=level+(l.min!==undefined?'min':'max')
      if(!levels.has(id))levels.set(id,{level,min:l.min!==undefined,keys:[]})
      levels.get(id).keys.push(series.find(s=>s.key===l.key).label)
    }
    const placed=[]
    for(const l of [...levels.values()].sort((a,b)=>b.level-a.level)){
      if(l.level<lo||l.level>hi)continue
      const text=l.keys.join(', ')+(l.min?' ≥ ':' ≤ ')+String(l.level).replace('-','−')+' dB',long=text.length*6.4
      // The label sits at the right end, and moves to its left or across its line until no curve or label is under it.
      const free=(tx,ty)=>placed.every(p=>Math.abs(p.y-ty)>=13||p.start>tx+6||p.end<tx-long-6)
        &&!shown().some(s=>idx.some(i=>x(ghz[i])>tx-long-6&&x(ghz[i])<tx+6&&Math.abs(y(s.values[i])-(ty-4))<10))
      let tx=X1-10,ty=y(l.level)+(l.min?14:-6)
      search:for(let at=X1-10;at-long>X0+10;at-=20)for(const down of l.min?[14,-6]:[-6,14])if(free(at,y(l.level)+down)){tx=at;ty=y(l.level)+down;break search}
      placed.push({y:ty,start:tx-long,end:tx})
      base.append(tag('line',{x1:X0,x2:X1,y1:y(l.level),y2:y(l.level),class:'rfLimit'}),tag('text',{x:tx,y:ty,'text-anchor':'end',class:'rfNote'},text))
    }
    const lines=tag('g',{'clip-path':`url(#${clip})`})
    if(idx.length){
      for(const s of shown()){
        if(ghost&&other?.curves[s.key])lines.append(tag('path',{d:path(other.curves[s.key],idx),fill:'none',stroke:s.ink,'stroke-width':1.6,'stroke-dasharray':'6 5','stroke-opacity':.75,'stroke-linejoin':'round'}))
        lines.append(tag('path',{d:path(s.values,idx),fill:'none',stroke:s.ink,'stroke-width':2.2,'stroke-linejoin':'round','stroke-linecap':'round'}))
      }
    }
    base.append(lines)
    for(const fact of rfDerive(ghz,shown(),band)){
      if(fact.kind!=='width'||fact.level<lo||fact.level>hi)continue
      const a=Math.max(x(fact.from),X0),b=Math.min(x(fact.to),X1)
      if(b-a<40)continue
      const yy=y(fact.level)
      base.append(tag('line',{x1:a,x2:b,y1:yy,y2:yy,class:'rfSpan'}),tag('line',{x1:a,x2:a,y1:yy-5,y2:yy+5,class:'rfSpan'}),tag('line',{x1:b,x2:b,y1:yy-5,y2:yy+5,class:'rfSpan'}))
      // On a phone the width is read from the figures below the chart.
      if(W>=520)base.append(
        tag('text',{x:(a+b)/2,y:yy+15,'text-anchor':'middle',class:'rfNote'},'−3 dB · '+(fact.open?'> ':'')+rfGHz(fact.to-fact.from)+' GHz'))
    }
    // Names at the right end of each curve, moved apart where they would touch.
    const ends=shown().map(s=>({s,y:Math.min(Math.max(y(interp(s.values,view[1])),Y0+6),Y1-4)})).sort((a,b)=>a.y-b.y)
    for(let i=1;i<ends.length;i++)if(ends[i].y-ends[i-1].y<15)ends[i].y=ends[i-1].y+15
    for(const e of ends)base.append(tag('line',{x1:X1+5,x2:X1+17,y1:e.y,y2:e.y,stroke:e.s.ink,'stroke-width':2.5,'stroke-linecap':'round'}),tag('text',{x:X1+21,y:e.y+4,class:'rfEnd'},e.s.label))
    drawMarks()
    drawHair()
    drawTable()
    drawFacts()
    drawValues()
  }
  function drawMarks(){
    const {x,y}=scale
    marks.replaceChildren()
    const rows=rfFlagRows(markers.map(i=>inView(i)?x(ghz[i]):null))
    markers.forEach((i,n)=>{
      if(!inView(i))return
      // Flags that would touch step down a row, so each name stays readable.
      const xx=x(ghz[i]),drop=rows[n]*17
      marks.append(tag('line',{x1:xx,x2:xx,y1:Y0,y2:Y1,class:'rfMark'}),tag('rect',{x:xx-13,y:Y0-1+drop,width:26,height:16,rx:4,class:'rfFlag'}),tag('text',{x:xx,y:Y0+11+drop,'text-anchor':'middle',class:'rfFlagText'},'M'+(n+1)))
      for(const s of shown())marks.append(tag('circle',{cx:xx,cy:y(s.values[i]),r:4.5,fill:s.ink,stroke:'#fff','stroke-width':2}))
    })
  }
  function drawHair(){
    hair.replaceChildren()
    if(cursor===null||!inView(cursor)){tip.hidden=true;read.textContent='';return}
    const {x,y}=scale,xx=x(ghz[cursor])
    hair.append(tag('line',{x1:xx,x2:xx,y1:Y0,y2:Y1,class:'rfHair'}))
    for(const s of shown())hair.append(tag('circle',{cx:xx,cy:y(s.values[cursor]),r:4,fill:s.ink,stroke:'#fff','stroke-width':2}))
    const head=el('b',rfAt(ghz[cursor])+' GHz')
    tip.replaceChildren(head)
    if(ghost&&other){
      const names=el('span','','rfTipRow')
      names.append(el('i'),el('strong'),el('small'),el('em',other.name))
      tip.append(names)
    }
    for(const s of shown()){
      const key=el('i'),line=el('span','','rfTipRow')
      key.style.background=s.ink
      line.append(key,el('strong',rfDB(s.values[cursor])),el('small',s.label))
      if(ghost&&other?.curves[s.key])line.append(el('em',rfDB(other.curves[s.key][cursor])))
      tip.append(line)
    }
    tip.hidden=false
    const left=xx/W*100
    tip.style.left=left<62?`calc(${left}% + 14px)`:'auto'
    tip.style.right=left<62?'auto':`calc(${100-left}% + 14px)`
    read.textContent=rfAt(ghz[cursor])+' GHz · '+shown().map(s=>s.label+' '+rfDB(s.values[cursor])+' dB').join(' · ')
  }
  function drawTable(){
    table.replaceChildren()
    table.hidden=!markers.length
    if(!markers.length)return
    const cols=shown(),head=el('tr')
    head.append(el('th','Marker'),el('th','GHz'),...cols.map(s=>{
      const th=el('th'),key=el('i')
      key.style.background=s.ink
      th.append(key,el('span',s.label+' (dB)'))
      return th
    }),el('th'))
    table.append(head)
    markers.forEach((i,n)=>{
      const tr=el('tr'),drop=button('Remove',()=>{markers.splice(n,1);draw()},'quiet')
      drop.ariaLabel='Remove marker M'+(n+1)
      const cell=el('td')
      cell.append(drop)
      tr.append(el('td','M'+(n+1)),el('td',rfAt(ghz[i])),...cols.map(s=>el('td',rfDB(s.values[i]))),cell)
      table.append(tr)
    })
    if(markers.length>1){
      const [a,b]=markers,tr=el('tr','','rfDelta')
      tr.append(el('td','M2 − M1'),el('td',rfAt(ghz[b]-ghz[a])),...cols.map(s=>el('td',rfDB(s.values[b]-s.values[a]))),el('td'))
      table.append(tr)
    }
  }
  function drawFacts(){
    const fact=(name,value,detail)=>group('',el('small',name),el('strong',value),el('span',detail||''))
    const range=f=>(f.low===undefined?'< ':'')+rfGHz(f.from)+' – '+(f.high===undefined?'> ':'')+rfGHz(f.to)+' GHz'
    const items=[]
    for(const f of rfDerive(ghz,shown(),band)){
      const name=rfLabel(f.key)
      if(f.kind==='loss')items.push(fact('Insertion loss',rfDB(f.db)+' dB',name+' at '+rfGHz(f.ghz)+' GHz'))
      if(f.kind==='isolation')items.push(fact('Isolation',rfDB(f.db)+' dB',name+' at '+rfGHz(f.ghz)+' GHz'))
      if(f.kind==='peak')items.push(fact('Peak '+name,rfDB(f.db)+' dB',rfGHz(f.ghz)+' GHz'))
      if(f.kind==='width')items.push(fact('3 dB bandwidth',(f.open?'> ':'')+rfGHz(f.to-f.from)+' GHz',range(f)))
      if(f.kind==='match')items.push(fact(name+' below −10 dB',(f.open?'> ':'')+rfGHz(f.to-f.from)+' GHz',range(f)))
      if(f.kind==='unmatched')items.push(fact(name+' below −10 dB','Not at '+rfGHz(f.ghz)+' GHz',rfDB(f.db)+' dB'))
    }
    facts.replaceChildren(...items)
    if(items.some(i=>/[<>]/.test(i.textContent)))facts.append(el('small','The signs < and > mean that the curve goes on past the range drawn here.'))
    facts.hidden=!items.length
  }
  function drawValues(){
    const cols=shown(),rows=scale.idx,stride=Math.max(1,Math.ceil(rows.length/60)),body=el('table'),head=el('tr')
    head.append(el('th','GHz'),...cols.map(s=>el('th',s.label+' (dB)')))
    body.append(head)
    for(let n=0;n<rows.length;n+=stride){
      const tr=el('tr')
      tr.append(el('td',rfAt(ghz[rows[n]])),...cols.map(s=>el('td',rfDB(s.values[rows[n]]))))
      body.append(tr)
    }
    values.replaceChildren(el('summary','Values as a table'),group('rfscroll',body))
  }
  function toggleMarker(i){
    const at=markers.indexOf(i)
    if(at>=0)markers.splice(at,1)
    else{
      if(markers.length>=6)markers.shift()
      markers.push(i)
    }
    draw()
  }
  function zoom(a,b){
    const lo=Math.max(Math.min(a,b),full[0]),hi=Math.min(Math.max(a,b),full[1])
    if(ghz.filter(f=>f>=lo&&f<=hi).length<4)return
    view=[lo,hi]
    draw()
  }
  const px=e=>{const r=svg.getBoundingClientRect();return (e.clientX-r.left)*W/r.width}
  const fx=xx=>view[0]+(Math.min(Math.max(xx,X0),X1)-X0)/(X1-X0)*(view[1]-view[0])
  let start=null,dragging=false
  svg.onpointerdown=e=>{
    if(e.button)return
    start=px(e)
    dragging=false
    svg.setPointerCapture(e.pointerId)
  }
  svg.onpointermove=e=>{
    const xx=px(e)
    if(start!==null&&Math.abs(xx-start)>6){
      dragging=true
      const a=Math.max(Math.min(start,xx),X0),b=Math.min(Math.max(start,xx),X1)
      pick.setAttribute('x',a)
      pick.setAttribute('width',Math.max(b-a,0))
      pick.setAttribute('visibility','visible')
    }
    cursor=nearest(fx(xx))
    drawHair()
  }
  svg.onpointerup=e=>{
    if(start===null)return
    const xx=px(e)
    pick.setAttribute('visibility','hidden')
    if(dragging)zoom(fx(start),fx(xx))
    else if(xx>=X0-4&&xx<=X1+4)toggleMarker(nearest(fx(xx)))
    start=null
    dragging=false
  }
  svg.onpointerleave=()=>{if(start===null&&document.activeElement!==svg){cursor=null;drawHair()}}
  svg.ondblclick=()=>{view=[...full];draw()}
  svg.onkeydown=e=>{
    const jump=e.shiftKey?10:1,first=scale.idx[0]??0,last=scale.idx.at(-1)??ghz.length-1
    if(e.key==='ArrowRight'||e.key==='ArrowLeft'){
      const from=cursor===null||!inView(cursor)?nearest((view[0]+view[1])/2):cursor
      cursor=Math.min(Math.max(from+(e.key==='ArrowRight'?jump:-jump),first),last)
      drawHair()
    }else if((e.key==='Enter'||e.key===' ')&&cursor!==null)toggleMarker(cursor)
    else if(e.key==='Escape'){cursor=null;drawHair()}
    else return
    e.preventDefault()
  }
  for(const s of series){
    const key=button('',()=>{
      if(hidden.has(s.key))hidden.delete(s.key)
      else if(shown().length>1)hidden.add(s.key)
      key.ariaPressed=String(!hidden.has(s.key))
      draw()
    },'rfKey'),swatch=el('i')
    swatch.style.background=s.ink
    key.append(swatch,el('span',s.label))
    key.ariaPressed='true'
    key.title=s.title||''
    legend.append(key)
  }
  if(other){
    const box=el('input'),label=el('label','','rfGhost')
    box.type='checkbox'
    box.checked=true
    box.onchange=()=>{ghost=box.checked;draw()}
    label.append(box,el('span','Dashed'),el('b',other.name))
    legend.append(label)
  }
  const preset=(name,range)=>button(name,()=>{view=range;draw()},'quiet')
  views.append(preset('Full sweep',[...full]))
  if(narrow){
    const margin=(band[1]-band[0])*.2
    views.append(preset('Near the band',[...near]),preset('Band only',[Math.max(band[0]-margin,full[0]),Math.min(band[1]+margin,full[1])]),
      button('Mark the band',()=>{
        markers.length=0
        markers.push(...new Set([band[0],centre,band[1]].map(nearest)))
        draw()
      },'quiet'))
  }
  views.append(button('Clear markers',()=>{markers.length=0;draw()},'quiet'))
  draw()
  const box=group('rfPlot',row(legend,views),stage,read,el('small','Move over the chart to read every curve. Click to leave a marker. Drag to zoom, double-click to see the whole sweep.','rfHint'),table,facts,values)
  if(caption)box.append(el('small',caption,'rfHint'))
  if(typeof ResizeObserver!=='undefined')new ResizeObserver(()=>{
    const wide=Math.round(stage.clientWidth)
    if(wide<280||Math.abs(wide-W)<2)return
    W=wide
    H=Math.round(Math.min(Math.max(wide*.46,300),470))
    X1=W-edge
    Y1=H-42
    draw()
  }).observe(stage)
  return box
}
// One pair of bounds for each measurement: the tightest of the limits that apply to it.
function tightest(rules){
  const bounds={}
  for(const r of rules){
    const b=bounds[r.metric]??={metric:r.metric}
    if(r.min!=null)b.min=Math.max(b.min??-Infinity,r.min)
    if(r.max!=null)b.max=Math.min(b.max??Infinity,r.max)
  }
  return bounds
}
// A wide sweep of one RF design, with the task's own limits where they are S-parameters.
// limits are the ones this version was tested with, which a request can make tighter than those of the test.
function rfResponse(bench,data,other=null,limits=null){
  const rules=limits||tightest(state.tasks?.[bench]?.constraints||[]),rule=m=>rules[m]||{}
  const note=()=>el('small','One sweep at the nominal corner, to read the shape of each curve. The scored test checks five corners inside the band.','rfHint')
  function plot(mode){
    let keys,lines=[],roles={}
    if(bench==='spdt'){
      const [thru,leak,a,b]={tx:['21','31','11','22'],rx:['32','12','22','33']}[mode].map(k=>mode+'_s'+k+'_db')
      keys=[thru,leak,a,b]
      roles={[thru]:'loss',[leak]:'isolation',[a]:'match',[b]:'match'}
      // The task limits loss, isolation and return loss as positive numbers.
      if(rule('il_db').max!=null)lines.push({key:thru,min:-rule('il_db').max})
      if(rule('iso_db').min!=null)lines.push({key:leak,max:-rule('iso_db').min})
      if(rule('rl_db').min!=null)lines.push({key:a,max:-rule('rl_db').min},{key:b,max:-rule('rl_db').min})
    }else{
      keys=['s21_db','s11_db','s22_db','s12_db','nf_db'].filter(k=>data.curves[k])
      roles={s21_db:'gain',s11_db:'match',s22_db:'match'}
      for(const k of keys){
        if(rule(k).min!=null)lines.push({key:k,min:rule(k).min})
        if(rule(k).max!=null)lines.push({key:k,max:rule(k).max})
      }
    }
    return rfPlot({ghz:data.ghz,band:data.band_ghz,series:keys.map(k=>({key:k,values:data.curves[k],role:roles[k]})),limits:lines,other,caption:'ngspice · '+data.corner})
  }
  if(bench!=='spdt')return group('rfResponse',plot(''),note())
  const host=group('rfResponse'),states={tx:'Transmit',rx:'Receive'}
  function show(mode){
    host.replaceChildren(row(...Object.entries(states).map(([k,name])=>button(name,()=>show(k),k===mode?'primary':''))),plot(mode),
      el('small','Port 1 · TX, port 2 · antenna, port 3 · RX.','rfHint'),note())
  }
  show('tx')
  return host
}
// Touchstone 1.x: any unit, real and imaginary, magnitude and angle or dB and angle, one to four ports.
function rfTouchstone(text,fileName=''){
  const ext=/\.s(\d)p$/i.exec(fileName)
  let unit=1e9,format='MA',ports=ext?+ext[1]:0,z0=50
  const numbers=[]
  for(const raw of text.split(/\r?\n/)){
    const line=raw.split('!')[0].trim()
    if(!line)continue
    if(line.startsWith('#')){
      const words=line.slice(1).trim().toUpperCase().split(/\s+/)
      for(const w of words){
        if(['HZ','KHZ','MHZ','GHZ'].includes(w))unit={HZ:1,KHZ:1e3,MHZ:1e6,GHZ:1e9}[w]
        if(['RI','MA','DB'].includes(w))format=w
      }
      if(!words.includes('S'))throw new Error('This file does not hold S-parameters.')
      const ref=+words[words.indexOf('R')+1]
      if(words.includes('R')&&ref>0)z0=ref
      continue
    }
    if(line.startsWith('['))continue
    for(const word of line.split(/\s+/)){
      const n=Number(word)
      if(!Number.isFinite(n))throw new Error('This file has a line that is not numbers.')
      numbers.push(n)
    }
  }
  if(!ports){
    const first=text.split(/\r?\n/).map(l=>l.split('!')[0].trim()).find(l=>l&&!l.startsWith('#')&&!l.startsWith('['))
    const count=first?first.split(/\s+/).length:0
    ports={3:1,9:2}[count]||0
  }
  if(ports<1||ports>4)throw new Error('Name the file .s1p, .s2p, .s3p or .s4p so the number of ports is known.')
  const width=1+2*ports*ports,ghz=[],curves={},gamma={}
  for(let at=0;at+width<=numbers.length;at+=width){
    const f=numbers[at]*unit/1e9
    // Two-port files may end with noise data, which starts again at a lower frequency.
    if(ghz.length&&f<=ghz.at(-1))break
    ghz.push(f)
    for(let k=0;k<ports*ports;k++){
      const a=numbers[at+1+2*k],b=numbers[at+2+2*k]
      // Two ports are listed S11 S21 S12 S22. Three and more go row by row.
      const rowPort=ports===2?k%2+1:Math.floor(k/ports)+1,colPort=ports===2?Math.floor(k/2)+1:k%ports+1
      const db=format==='DB'?a:20*Math.log10(Math.max(format==='RI'?Math.hypot(a,b):Math.abs(a),1e-12))
      ;(curves[`s${rowPort}${colPort}_db`]??=[]).push(db)
      if(rowPort!==colPort)continue
      // The reflection at each port keeps its angle: a Smith chart needs it.
      const size=format==='DB'?10**(a/20):a,turn=b*Math.PI/180
      ;(gamma[`s${rowPort}${colPort}`]??=[]).push(format==='RI'?[a,b]:[size*Math.cos(turn),size*Math.sin(turn)])
    }
  }
  if(ghz.length<2)throw new Error('This file has fewer than two frequencies.')
  return {ghz,curves,ports,gamma,z0}
}
// A value with its engineering prefix, as in 1.2 nH or 0.4 pF.
function rfSI(value,unit){
  if(!Number.isFinite(value)||value<=0)return ''
  const power=Math.min(0,Math.max(-15,Math.floor(Math.log10(value)/3)*3))
  return +(value/10**power).toPrecision(3)+' '+({0:'','-3':'m','-6':'µ','-9':'n','-12':'p','-15':'f'})[power]+unit
}
// What a reflection means as an impedance: R + jX, and the series coil or capacitor that gives X at this frequency.
function rfImpedance([re,im],z0,ghz){
  const size=Math.hypot(re,im),gap=(1-re)**2+im**2
  if(gap<1e-12)return {size,deg:0,r:Infinity,x:0,vswr:Infinity,part:''}
  const r=z0*(1-re*re-im*im)/gap,x=z0*2*im/gap,w=2*Math.PI*ghz*1e9
  const part=Math.abs(x)<z0*1e-3||!(w>0)?'':x>0?rfSI(x/w,'H'):rfSI(-1/(w*x),'F')
  return {size,deg:Math.atan2(im,re)*180/Math.PI,r,x,vswr:size<1?(1+size)/(1-size):Infinity,part}
}
// One file cut to a frequency range.
function rfWindow(data,low,high){
  const keep=data.ghz.map((f,i)=>f>=low-1e-12&&f<=high+1e-12?i:-1).filter(i=>i>=0),cut=list=>keep.map(i=>list[i])
  const each=set=>Object.fromEntries(Object.entries(set||{}).map(([k,list])=>[k,cut(list)]))
  return {...data,ghz:cut(data.ghz),curves:each(data.curves),gamma:each(data.gamma)}
}
// The curves of one file read at the frequencies of another, so two files can share a chart.
function rfResample(ghz,data){
  const from=data.ghz,spots=[]
  let j=0
  for(const f of ghz){
    while(j<from.length-2&&from[j+1]<f)j++
    const span=from[j+1]-from[j]
    spots.push([j,span>0?Math.min(Math.max((f-from[j])/span,0),1):0])
  }
  const mix=(a,b,t)=>a+(b-a)*t
  return {
    curves:Object.fromEntries(Object.entries(data.curves).map(([k,v])=>[k,spots.map(([i,t])=>mix(v[i],v[i+1],t))])),
    gamma:Object.fromEntries(Object.entries(data.gamma||{}).map(([k,v])=>[k,spots.map(([i,t])=>[mix(v[i][0],v[i+1][0],t),mix(v[i][1],v[i+1][1],t)])]))
  }
}
// How far two files are apart on each curve: the largest gap, where it is, and the average gap. Inside the band when one is given.
function rfDifference(ghz,curves,other,keys,band=null){
  const inside=ghz.map((f,i)=>!band||(f>=band[0]&&f<=band[1])?i:-1).filter(i=>i>=0)
  return keys.filter(k=>curves[k]&&other[k]&&inside.length).map(key=>{
    let worst=inside[0],sum=0
    for(const i of inside){
      const gap=Math.abs(curves[key][i]-other[key][i])
      sum+=gap
      if(gap>Math.abs(curves[key][worst]-other[key][worst]))worst=i
    }
    return {key,largest:Math.abs(curves[key][worst]-other[key][worst]),ghz:ghz[worst],mean:sum/inside.length}
  })
}
// Reflection curves on a Smith chart: where each port sits against the reference impedance, frequency by frequency.
function rfSmith({ghz,traces,other=null,band=null,z0=50,caption=''}){
  const ns='http://www.w3.org/2000/svg',S=520,C=S/2,R=S/2-40
  const word=typeof say==='function'?say:text=>text
  const tag=(type,attrs={},text='')=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text!=='')node.textContent=text
    return node
  }
  const X=u=>C+u*R,Y=v=>C-v*R,ohms=v=>String(+(v*z0).toPrecision(3))
  const svg=tag('svg',{viewBox:`0 0 ${S} ${S}`,role:'img',tabindex:0,'aria-label':'Smith chart of the reflection at each port. Arrow keys move along the frequencies.'})
  const clip='smith'+Math.random().toString(36).slice(2,8),defs=tag('defs'),hole=tag('clipPath',{id:clip}),grid=tag('g',{'clip-path':`url(#${clip})`})
  hole.append(tag('circle',{cx:C,cy:C,r:R}))
  defs.append(hole)
  svg.append(defs,tag('circle',{cx:C,cy:C,r:R,fill:'#fff',class:'rfAxis'}),grid)
  for(const level of [.2,.5,1,2,5]){
    // Circles of constant resistance, then the two arcs of constant reactance.
    grid.append(tag('circle',{cx:X(level/(1+level)),cy:C,r:R/(1+level),fill:'none',class:'rfGrid'}),
      tag('circle',{cx:X(1),cy:Y(1/level),r:R/level,fill:'none',class:'rfGrid'}),tag('circle',{cx:X(1),cy:Y(-1/level),r:R/level,fill:'none',class:'rfGrid'}))
    svg.append(tag('text',{x:X((level-1)/(level+1))+3,y:C+13,class:'rfTick'},ohms(level)))
    for(const side of [1,-1]){
      const u=(level*level-1)/(level*level+1),v=side*2*level/(level*level+1)
      svg.append(tag('text',{x:C+u*(R+20),y:C-v*(R+20)+4,'text-anchor':'middle',class:'rfTick'},(side>0?'+j':'−j')+ohms(level)))
    }
  }
  grid.append(tag('line',{x1:X(-1),x2:X(1),y1:C,y2:C,class:'rfGrid'}))
  svg.append(tag('text',{x:X(-1)-6,y:C+4,'text-anchor':'end',class:'rfTick'},'0'),tag('text',{x:X(1)+6,y:C+4,class:'rfTick'},'∞'),
    tag('text',{x:8,y:16,class:'rfNote'},word('Impedance in Ω')+' · Z0 '+z0+' Ω'))
  traces=traces.map((t,i)=>({...t,label:word(t.label||t.key.toUpperCase()),ink:t.ink||rfInk[i%rfInk.length]}))
  const line=points=>points.map(([u,v],i)=>(i?'L':'M')+X(u).toFixed(1)+' '+Y(v).toFixed(1)).join('')
  const inBand=ghz.map((f,i)=>band&&f>=band[0]&&f<=band[1]?i:-1).filter(i=>i>=0)
  for(const t of traces){
    if(other?.gamma[t.key])svg.append(tag('path',{d:line(other.gamma[t.key]),fill:'none',stroke:t.ink,'stroke-width':1.6,'stroke-dasharray':'6 5','stroke-opacity':.75}))
    svg.append(tag('path',{d:line(t.points),fill:'none',stroke:t.ink,'stroke-width':2,'stroke-linejoin':'round'}))
    // The band is drawn heavier, so the part that matters stands out on a wide sweep.
    if(inBand.length>1)svg.append(tag('path',{d:line(inBand.map(i=>t.points[i])),fill:'none',stroke:t.ink,'stroke-width':5,'stroke-linecap':'round','stroke-linejoin':'round'}))
    // The low end of the sweep, so the direction of each curve is known.
    svg.append(tag('circle',{cx:X(t.points[0][0]),cy:Y(t.points[0][1]),r:3,fill:'#fff',stroke:t.ink,'stroke-width':1.5}))
  }
  const dots=tag('g')
  svg.append(dots)
  const middle=band?(band[0]+band[1])/2:(ghz[0]+ghz.at(-1))/2
  let cursor=rfNear(ghz,Math.min(Math.max(middle,ghz[0]),ghz.at(-1)))
  const table=el('table','','rfMarks'),stage=group('rfStage',svg)
  const signed=(v,digits=1)=>(v<0?'− ':'+ ')+Math.abs(v).toFixed(digits)
  function show(){
    dots.replaceChildren()
    // One column for each curve, so the table stays narrow beside the chart.
    const columns=[]
    for(const t of traces){
      dots.append(tag('circle',{cx:X(t.points[cursor][0]),cy:Y(t.points[cursor][1]),r:6,fill:t.ink,stroke:'#fff','stroke-width':2}))
      columns.push([t,t.points[cursor],''])
      if(other?.gamma[t.key])columns.push([t,other.gamma[t.key][cursor],other.name])
    }
    const facts=columns.map(([,point])=>rfImpedance(point,z0,ghz[cursor]))
    const head=el('tr')
    head.append(el('th',rfAt(ghz[cursor])+' GHz'))
    for(const [t,,file] of columns){
      const name=el('th'),swatch=el('i')
      swatch.style.background=t.ink
      name.append(swatch,' '+t.label,...(file?[el('small',file)]:[]))
      head.append(name)
    }
    const line=(title,cell)=>{
      const tr=el('tr')
      tr.append(el('th',title),...facts.map(z=>el('td',cell(z))))
      return tr
    }
    table.replaceChildren(head,
      line('Impedance (Ω)',z=>Number.isFinite(z.r)?z.r.toFixed(1)+' '+signed(z.x)+'j':'∞'),
      line('Series part',z=>z.part||'—'),
      line('Reflection',z=>z.size.toFixed(3)+' ∠ '+z.deg.toFixed(0).replace('-','−')+'°'),
      line('VSWR',z=>Number.isFinite(z.vswr)?z.vswr.toFixed(2):'—'),
      line('Return loss (dB)',z=>z.size>0?(-20*Math.log10(z.size)).toFixed(1):'—'))
  }
  svg.onpointermove=e=>{
    const box=svg.getBoundingClientRect(),u=((e.clientX-box.left)/box.width*S-C)/R,v=(C-(e.clientY-box.top)/box.height*S)/R
    let best=cursor,near=Infinity
    for(const t of traces)t.points.forEach(([a,b],i)=>{
      const far=(a-u)**2+(b-v)**2
      if(far<near){near=far;best=i}
    })
    if(best!==cursor){cursor=best;show()}
  }
  svg.onkeydown=e=>{
    if(e.key!=='ArrowRight'&&e.key!=='ArrowLeft')return
    cursor=Math.min(Math.max(cursor+(e.key==='ArrowRight'?1:-1)*(e.shiftKey?10:1),0),ghz.length-1)
    show()
    e.preventDefault()
  }
  const legend=group('rfKeys')
  for(const t of traces){
    const key=group('rfKey'),swatch=el('i')
    swatch.style.background=t.ink
    key.append(swatch,el('span',t.label))
    legend.append(key)
  }
  if(other)legend.append(group('rfGhost',el('span','Dashed'),el('b',other.name)))
  show()
  const box=group('rfPlot rfSmith',row(legend),group('rfSmithBody',stage,table),
    el('small','Move along a curve to read the impedance at that frequency. The centre is a perfect match. The upper half is inductive and the lower half is capacitive. The open dot is the lowest frequency.','rfHint'))
  if(caption)box.append(el('small',caption,'rfHint'))
  return box
}
