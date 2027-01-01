// Compact-model powers and local Fourier fields have different physical meanings.
function opticalSimulation({routing,fields,optics},metrics){
  const root=group('optics')
  const modes={chip:'Full circuit',split:'Y splitter',mmi:'MMI coupler',strip:'3D waveguide',section:'Mode profile'}
  const tabs=row(),channels=row(),readout=group('powerReadings'),note=el('p'),legend=el('small')
  const slider=el('input'),lambda=el('output'),play=button('',toggle),display=el('select')
  const canvas=el('canvas'),context=canvas.getContext('2d')
  const {spectrum}=metrics
  const indices=fields.nm.map(n=>spectrum.nm.indexOf(n))
  const colors=['#4ce6db','#ffbc63','#ac9bff','#ff87bd']
  let mode='chip',index=indices[0],all=true,phase=0,request,last=0,paint
  let replayStart=null
  const replay=button('Replay',()=>{replayStart=phase;playing=true;refresh()})
  const zoom=button('Zoom in',()=>{
    const large=canvas.classList.toggle('zoomed')
    zoom.textContent=large?'Fit':'Zoom in'
  },'opticalZoom')
  let playing=!window.matchMedia('(prefers-reduced-motion: reduce)').matches
  slider.type='range'
  slider.ariaLabel='Input wavelength in nm'
  slider.min=0
  slider.max=spectrum.nm.length-1
  display.ariaLabel='Field display'
  display.add(new Option('Signed field','field'))
  display.add(new Option('Squared magnitude','power'))
  display.onchange=refresh
  const buttons=Object.entries(modes).map(([key,title])=>button(title,()=>{
    if(key!=='chip'){
      index=indices.reduce((a,b)=>Math.abs(a-index)<=Math.abs(b-index)?a:b)
      all=false
    }
    replayStart=null
    mode=key
    refresh()
  }))
  const picks=fields.nm.map((nm,i)=>{
    const b=button(nm+' nm',()=>{all=false;index=indices[i];refresh()})
    b.style.setProperty('--beam',colors[i])
    return b
  })
  const white=button('All four',()=>{all=true;refresh()})
  slider.oninput=()=>{index=+slider.value;all=false;refresh()}
  tabs.append(...buttons)
  channels.append(white,...picks)
  const sweep=row(slider,lambda)
  tabs.className='row opticalTabs'
  channels.className='row wavelengths'
  sweep.className='row nmSweep'
  root.append(tabs,group('opticalScreen',channels,canvas,group('opticalTools',play,replay,display,sweep,legend,zoom)),readout,note)

  function tick(time){
    if(!canvas.isConnected)return
    if(time-last>=32){
      phase+=Math.min(100,time-last)*.001
      last=time
      draw()
    }
    request=requestAnimationFrame(tick)
  }
  function draw(){
    const front=replayStart===null?960:63+(phase-replayStart)*255
    if(front>=960)replayStart=null
    paint(phase,front)
  }
  function toggle(){playing=!playing;refresh()}
  function refresh(){
    cancelAnimationFrame(request)
    const chip=mode==='chip'
    const slot=indices.indexOf(index)
    buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(Object.keys(modes)[i]===mode)))
    picks.forEach((b,i)=>b.setAttribute('aria-pressed',String(!all&&i===slot)))
    white.hidden=!chip
    white.setAttribute('aria-pressed',String(all))
    replay.hidden=!chip
    display.hidden=chip
    sweep.hidden=!chip
    legend.hidden=chip
    slider.value=index
    lambda.textContent=all?'Four carriers':spectrum.nm[index].toFixed(2)+' nm'
    slider.setAttribute('aria-valuetext',lambda.textContent)
    readout.replaceChildren()
    const value=(key,amount)=>readout.append(group('',el('small',key),el('b',amount)))
    if(chip){
      for(let i=0;i<4;i++){
        const j=all?indices[i]:index
        value('CH'+(i+1)+' · '+spectrum.nm[j]+' nm',spectrum.outputs_db[i][j].toFixed(2)+' dB')
      }
      note.textContent='SAX · On-chip transmission at the nominal design. '+(all?'Each reading uses that output’s target wavelength. ':'All outputs use the selected wavelength. ')+'Color identifies the carrier. Brightness follows modeled amplitude. Marker speed and replay timing are illustrative. Bends are drawn between layout ports.'
      paint=lightRoutes(canvas,context,routing,all?indices:[index],all?colors:[colors[slot]||'#e4f2ff'],spectrum)
    }else{
      const data=fields[mode],planar=mode==='split'||mode==='mmi'
      const squared=display.value==='power'
      const symbol=planar?'H_z':'E_y'
      legend.textContent=squared?'0   ·   normalized |'+symbol+'|²   ·   1':'Blue −   ·   '+symbol+'   ·   + amber'
      value('Solver',fields.solver+' · '+(planar?'2D':'3D'))
      value('Grid',data.resolution+' px/µm')
      if(planar){
        const pct=data.upper_share[slot]*100
        value('Upper flux share',pct.toFixed(2)+'%')
        value('Lower flux share',(100-pct).toFixed(2)+'%')
      }else{
        value('MPB · effective index',fields.modes[slot].neff.toFixed(4))
        value('MPB · group index',fields.modes[slot].ng.toFixed(4))
      }
      const what={split:'Y junction from the GDS, excited from the left.',mmi:'Isolated two-input combiner from the GDS. Only the upper input is excited here. The full circuit drives both arms.',
        strip:'Horizontal mid-plane of a 5 µm straight test section, excited in the fundamental TE-like mode.',
        section:'Transverse slice 1 µm beyond the center of the straight test section. The outline marks the core.'}[mode]
      note.textContent=what+' '+(planar?'2D approximation with indices 2.8 and 1.444. Percentages compare output fluxes only.':'Assumed 500 × 220 nm silicon strip in oxide with indices 3.48 and 1.444.')+' '+(squared?'Normalized squared field component, not absolute power.':'One optical cycle reconstructed from complex Fourier samples. Each map has its own scale.')
      paint=fieldPainter(canvas,context,data,slot,mode,optics[mode],squared)
    }
    canvas.ariaLabel=modes[mode]+' · '+lambda.textContent
    play.hidden=!chip&&display.value==='power'
    play.textContent=playing?'Pause':'Play'
    draw()
    if(playing&&!play.hidden){last=performance.now();request=requestAnimationFrame(tick)}
  }
  refresh()
  return root
}

function lightRoutes(canvas,ctx,{paths,stages},waves,colors,spectrum){
  canvas.width=1920
  canvas.height=904
  ctx.scale(2,2)
  const X=x=>x+63,Y=y=>226-y
  const point=([x,y])=>[X(x),Y(y)]
  const lookup=new Map(paths.map(p=>[p.name,p]))
  const lines=[]
  function trace(names){
    const first=lookup.get(names[0]),path=new Path2D()
    path.moveTo(...point(first.p))
    for(const name of names){
      const {p,q,kind}=lookup.get(name)
      const [x,y]=point(p),[u,v]=point(q)
      if(kind==='bend_s')path.bezierCurveTo((x+u)/2,y,(x+u)/2,v,u,v)
      else if(kind==='bend_euler'){
        const vertical=/[37]$/.test(name)
        path.quadraticCurveTo(vertical?x:u,vertical?v:y,u,v)
      }else path.lineTo(u,v)
    }
    lines.push({path,db:lookup.get(names.at(-1)).db,start:first.p[0]})
  }
  trace(['entry'])
  for(const [name,stage] of Object.entries(stages)){
    if(name!=='root')trace([name+'_feed'])
    for(const side of ['u','l'])trace(Array.from({length:7},(_,i)=>name+'_'+side+(i+1)))
    for(let i=0;i<2;i++){
      const branch=new Path2D()
      branch.moveTo(...point(stage.split[0]))
      branch.lineTo(...point(stage.split[i+1]))
      lines.push({path:branch,db:lookup.get(name+(i?'_l1':'_u1')).db,start:stage.split[0][0]})
    }
  }
  for(let i=1;i<=4;i++)trace(['ch'+i+'_route','ch'+i+'_exit'])
  const pen=(path,color,width,alpha)=>{
    ctx.globalAlpha=alpha
    ctx.strokeStyle=color
    ctx.lineWidth=width
    ctx.stroke(path)
    ctx.globalAlpha=1
  }
  function text(label,x,y,color,size=14,align='left'){
    ctx.fillStyle=color
    ctx.font='500 '+size+'px ui-monospace,Menlo,monospace'
    ctx.textAlign=align
    ctx.fillText(label,x,y)
  }
  const base=document.createElement('canvas')
  base.width=canvas.width
  base.height=canvas.height
  const active=[]
  for(const {path,db,start} of lines){
    pen(path,'#35486c',5,1)
    waves.forEach((j,k)=>{
      const amplitude=Math.pow(10,db[j]/20)
      if(amplitude>.002)active.push({path,start,k,amplitude})
    })
  }
  for(const [name,s] of Object.entries(stages)){
    const [x,y]=point(s.mmi[0]),width=s.mmi[2][0]-s.mmi[0][0]
    const tx=x+width/2
    ctx.fillStyle='#213765'
    ctx.fillRect(x,y-11,width,24)
    text('MMI',tx,y+6,'#d5e0ff',14,'center')
    text(name.toUpperCase(),tx,y-23,'#a8bde6',13,'center')
    if(waves.length===1)text('Δφ '+(s.relative_phase_rad[waves[0]]*180/Math.PI).toFixed(1)+'°',tx,y+34,'#cbd8f2',13,'center')
  }
  text('IN',20,231,'#f1f5ff',17)
  text('SAX   /   TE',24,33,'#98aed8',13)
  text('NOMINAL  ·  dB',24,427,'#98aed8',13)
  for(let i=0;i<4;i++){
    const [x,y]=point(lookup.get('ch'+(i+1)+'_exit').q)
    const strongest=Math.max(...waves.map(j=>spectrum.outputs_db[i][j]))
    const col=colors[waves.findIndex(j=>spectrum.outputs_db[i][j]===strongest)]
    text('CH'+(i+1),x+18,y+5,strongest>-10?col:'#9daed2',16)
    text(strongest.toFixed(1),940,y+5,'#dae5fd',15,'right')
  }
  base.getContext('2d').drawImage(canvas,0,0)
  return (time,front=960)=>{
    ctx.clearRect(0,0,960,452)
    ctx.drawImage(base,0,0,960,452)
    ctx.save()
    ctx.beginPath()
    ctx.rect(0,0,front,452)
    ctx.clip()
    ctx.lineCap='round'
    for(const {path,k,amplitude} of active){
      const alpha=amplitude/Math.sqrt(waves.length)
      pen(path,colors[k],13,alpha*.15)
      pen(path,colors[k],3.2,alpha*.82)
    }
    ctx.setLineDash([6,42])
    for(const {path,start,k,amplitude} of active){
      ctx.lineDashOffset=start-time*78-k*12
      pen(path,colors[k],5,Math.min(1,amplitude*1.6))
    }
    ctx.restore()
  }
}

function fieldPainter(canvas,ctx,data,slot,mode,mask,squared){
  const {width:w,height:h}=data
  const raw=atob(data.frames[slot].samples)
  if(raw.length!==w*h*4)throw Error('Incorrect field dimensions')
  const bytes=new DataView(Uint8Array.from(raw,c=>c.charCodeAt(0)).buffer)
  const a=new Float32Array(w*h),b=new Float32Array(w*h)
  for(let i=0;i<a.length;i++){
    a[i]=bytes.getInt16(4*i,true)/32767
    b[i]=bytes.getInt16(4*i+2,true)/32767
  }
  const map=document.createElement('canvas')
  map.width=w;map.height=h
  const pixels=map.getContext('2d')
  const frame=pixels.createImageData(w,h)
  const [dx,dy]=data.span_um
  canvas.width=1920
  canvas.height=mode==='mmi'?540:904
  ctx.scale(2,2)
  const height=canvas.height/2,scale=Math.min(900/dx,(height-66)/dy)
  const x=v=>480+v*scale,y=v=>height/2-v*scale
  const outline=new Path2D()
  if(mask){
    for(const [u,v] of mask.outline)outline.lineTo(x(u),y(v))
    outline.closePath()
  }else if(mode==='section')outline.rect(x(-.25),y(.11),.5*scale,.22*scale)
  else outline.rect(x(-dx/2),y(.25),dx*scale,.5*scale)
  return time=>{
    const angle=time*Math.PI*1.15,cos=Math.cos(angle),sin=Math.sin(angle)
    for(let i=0;i<a.length;i++){
      const v=squared?a[i]*a[i]+b[i]*b[i]:a[i]*cos+b[i]*sin
      const t=Math.min(1,Math.abs(v))
      const q=4*i
      frame.data[q]=13+(v<0?38:242)*t
      frame.data[q+1]=24+(v<0?155:178)*t
      frame.data[q+2]=52+(v<0?203:34)*t
      frame.data[q+3]=255
    }
    pixels.putImageData(frame,0,0)
    ctx.clearRect(0,0,960,height)
    ctx.drawImage(map,x(-dx/2),y(dy/2),dx*scale,dy*scale)
    ctx.lineWidth=1
    ctx.strokeStyle='#c1d9ff70'
    ctx.stroke(outline)
    ctx.fillStyle='#bdceeb'
    ctx.font='15px ui-monospace,Menlo,monospace'
    ctx.fillText((mode==='section'?'Y–Z':'X–Y')+'    '+dx+' × '+dy+' µm',24,height-12)
  }
}
