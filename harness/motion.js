// Motion that carries state. Plain CSS and the browser's own timers: no library, nothing fetched.
// With "reduce motion" set in the system, numbers and positions change at once.
const calm=()=>typeof matchMedia!=='function'||matchMedia('(prefers-reduced-motion: reduce)').matches
const nextFrame=fn=>typeof requestAnimationFrame==='function'?requestAnimationFrame(fn):fn()
const lastShown=new Map()

// A number that counts from the value last shown under the same key to the new one.
function rollNumber(node,key,value){
  const from=lastShown.get(key),text=decimals(String(value))
  lastShown.set(key,value)
  node.textContent=text
  if(calm()||typeof from!=='number'||from===value||!Number.isFinite(value))return node
  const places=(text.split(/[.,]/)[1]||'').length,start=performance.now(),span=280
  const step=now=>{
    if(lastShown.get(key)!==value||!node.isConnected)return
    const t=Math.min(1,(now-start)/span),eased=1-(1-t)**3
    node.textContent=t<1?(from+(value-from)*eased).toFixed(places).replace('.',text.includes(',')?',':'.'):text
    if(t<1)requestAnimationFrame(step)
  }
  requestAnimationFrame(step)
  return node
}

// A style value that travels from where it was last shown under the same key. The CSS transition does the moving.
function glide(node,key,property,value){
  const from=lastShown.get(key)
  lastShown.set(key,value)
  if(calm()||from==null||from===value){
    node.style.setProperty(property,value)
    return node
  }
  node.style.setProperty(property,from)
  nextFrame(()=>nextFrame(()=>node.style.setProperty(property,value)))
  return node
}

// The page content rises in once when the place changes. A refresh of the same place stays still.
let shownView='',enterTimer
function enterView(key,host){
  if(key===shownView)return
  shownView=key
  if(calm())return
  host.dataset.enter=''
  clearTimeout(enterTimer)
  enterTimer=setTimeout(()=>delete host.dataset.enter,450)
}

// The steps of an Assistant request as a track: done, current and still to come.
function stepTrack(){
  const track=group('stepTrack')
  track.setAttribute('aria-hidden','true')
  track.show=(stage,local,concept=false)=>{
    // A local search has no fixed steps: it shows how many of its tests are done.
    const count=/^Testing point (\d+) of (\d+)/.exec(stage)
    if(count){
      if(!track.bar){
        track.bar=el('progress')
        track.replaceChildren(track.bar)
      }
      track.bar.max=Number(count[2])
      track.bar.value=Number(count[1])-1
      return
    }
    if(track.bar){
      track.bar=null
      track.replaceChildren()
    }
    // Ideas on paper are not tested, so there are no tests to wait for.
    track.hidden=concept
    if(concept)return
    const names=local?['Test A','Test B']:['Design two options','Test A','Test B','Compare']
    const order=['Designing','Testing option 1','Testing option 2','Comparing'].findIndex(word=>stage.startsWith(word))
    const current=order<0?-1:local?order-1:order
    if(track.children.length!==names.length)track.replaceChildren(...names.map(name=>el('span',name)))
    for(const [i,item] of [...track.children].entries())item.dataset.state=i<current?'done':i===current?'now':'next'
  }
  return track
}

// Local work in progress: a bar with a percentage, the time so far against earlier runs, the steps and the log.
// The percentage comes from how long the same work took before on this computer. With no earlier run there is none to show.
const clockText=s=>{
  const all=Math.max(0,Math.round(s)),two=n=>String(n).padStart(2,'0')
  return all<3600?Math.floor(all/60)+':'+two(all%60):Math.floor(all/3600)+':'+two(Math.floor(all/60)%60)+':'+two(all%60)
}
function workShare(seconds,typical,steps=[]){
  // Work that counts its own steps and has no earlier run to compare with goes by the steps.
  const counted=steps.find(s=>!s.finished&&s.done&&s.total)
  if(typical)return Math.min(.97,seconds/typical)
  return counted?Math.min(.97,counted.done/counted.total):null
}
function workMeter(title=''){
  const name=el('strong',title),figure=el('b'),clock=el('small'),fill=el('i'),bar=group('workBar',fill)
  const list=el('ol'),pre=el('pre'),log=el('details','')
  log.open=true
  log.append(el('summary','Log'),pre)
  const box=group('workMeter',group('workHead',name,figure),bar,clock,list,log)
  list.className='workSteps'
  log.hidden=list.hidden=true
  bar.setAttribute('role','progressbar')
  bar.ariaLabel='Progress'
  let data={seconds:0},since=Date.now()
  function tick(){
    const seconds=data.seconds+(Date.now()-since)/1000,share=data.share??workShare(seconds,data.typical,data.stages)
    bar.classList.toggle('unknown',share==null)
    if(share==null){
      bar.removeAttribute('aria-valuenow')
      fill.style.removeProperty('width')
    }else{
      const percent=Math.round(share*100)
      fill.style.setProperty('width',percent+'%')
      bar.setAttribute('aria-valuenow',String(percent))
    }
    figure.textContent=share==null?'':Math.round(share*100)+'%'
    clock.textContent=(name.textContent||share==null?'':Math.round(share*100)+'% · ')+clockText(seconds)+(data.typical?' · '+(seconds>data.typical*1.1?'longer than the usual':'usually about')+' '+clockText(data.typical):'')
  }
  box.show=next=>{
    data={...data,...next}
    since=Date.now()
    if(next.title)name.textContent=next.title
    if(next.stages){
      const now=next.stages.findIndex(s=>!s.finished)
      list.hidden=!next.stages.length
      list.replaceChildren(...next.stages.map((s,i)=>{
        // Some steps run side by side: each one that is busy shows how far it is.
        const item=el('li'),on=!s.finished&&(i===now||s.busy)
        item.dataset.state=s.finished?'done':on?'now':'next'
        item.append(el('span',s.label),...(on&&s.done?[el('small',s.total===100?s.done+'%':s.total?s.done+' / '+s.total:String(s.done))]:[]))
        return item
      }))
    }
    if(next.log!=null){
      const follow=pre.scrollTop+pre.clientHeight>=pre.scrollHeight-8
      pre.textContent=next.log
      log.hidden=!next.log
      if(follow)pre.scrollTop=pre.scrollHeight
    }
    tick()
  }
  const timer=setInterval(()=>{
    if(box.isConnected)tick()
    else if(Date.now()-since>4000)clearInterval(timer)
  },500)
  box.show(data)
  return box
}

// The way the signal travels through a fixed RF drawing, as moving dots along the wires.
const signalPaths={
  lna:[['Signal path','M95 250H446M460 222V112H715','From RFin through XCin and XLg to the gate of XM1, then up through XM2 to RFout.']],
  hbt:[['Signal path','M95 250H444M460 232V112H715','From RFin through XCin and XLb to the base of XQ1, then up through XQ2 to RFout.']],
  pa:[['Signal path','M95 250H446M460 222V150H715','From RFin through XCin and XLg to the gate of XM1, then from its drain to RFout.']],
  spdt:[['Transmit','M105 150H380V70','VTX is high: XM1 passes TX to the antenna and XM4 shorts the RX side to ground.'],
    ['Receive','M380 70V150H655','VRX is high: XM3 passes the antenna to RX and XM2 shorts the TX side to ground.']],
}
function signalControl(svg,node,bench,view){
  const bar=group('signalBar'),note=el('small')
  const trace=node('path',{class:'flow',d:'',hidden:''})
  svg.append(trace)
  const choices=signalPaths[bench].map(([name,d,text])=>{
    const choice=button(name,()=>show(view.flow===name?'':name))
    return {name,d,text,choice}
  })
  function show(name){
    view.flow=name
    const on=choices.find(c=>c.name===name)
    for(const c of choices)c.choice.setAttribute('aria-pressed',String(c===on))
    if(on)trace.setAttribute('d',on.d)
    trace.toggleAttribute('hidden',!on)
    note.textContent=on?on.text:''
  }
  bar.append(...choices.map(c=>c.choice),note)
  show(choices.some(c=>c.name===view.flow)?view.flow:'')
  return bar
}
// Safari drops a comma in a number field, so 1,2 became 12. Keypads of many countries have no other decimal key.
document.addEventListener('keydown',e=>{
  if(e.key!==','||e.target.type!=='number'||e.metaKey||e.ctrlKey)return
  e.preventDefault()
  document.execCommand('insertText',false,'.')
})
document.addEventListener('paste',e=>{
  const text=(e.clipboardData?.getData('text')||'').trim()
  if(e.target.type!=='number'||!/^[-+]?\d*,\d+$/.test(text))return
  e.preventDefault()
  document.execCommand('insertText',false,text.replace(',','.'))
})
