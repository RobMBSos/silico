// The server validates exact OTA topology and extracts W/L from the requested netlist.
const otaRoles={
  xm1:'Non-inverting input',xm2:'Inverting input',xm3:'Mirror reference',
  xm4:'Mirror output',xmt:'Tail current source',xmb:'Bias reference'
}
function circuitDiagram(devices,id=''){
  const node=(name,attrs,text='')=>{
    const n=document.createElementNS('http://www.w3.org/2000/svg',name)
    for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v)
    n.textContent=text
    return n
  }
  const svg=node('svg',{viewBox:'0 0 680 464',role:'group','aria-label':'SKY130 OTA schematic. Select a transistor for its dimensions and connections.'})
  const wire=(d,host=svg)=>host.append(node('path',{d,fill:'none',stroke:'currentColor','stroke-width':2,'stroke-linejoin':'round'}))
  const label=(x,y,s,anchor='middle')=>svg.append(node('text',{x,y,'text-anchor':anchor,fill:'#b9caed'},s))
  wire('M245 42 H565 M280 42 V74 M530 42 V74 M280 134 V202 M530 134 V202 M280 262 V292 H530 V262 M405 292 V328 M405 388 V420 M75 420 H560 M105 388 V420')
  wire('M280 166 H395 V104 M326 104 H484 M530 166 H640 M157 232 H234 M576 232 H643')
  wire('M105 277 V328 M105 311 H206 V358 M151 358 H359')
  for(const [x,y] of [[280,42],[530,42],[280,166],[395,104],[530,166],[405,292],[105,311],[206,358],[105,420],[405,420]])
    svg.append(node('circle',{cx:x,cy:y,r:4,fill:'#9cbbef'}))
  label(405,29,'VDD')
  label(405,446,'VSS')
  label(105,265,'IBIAS')
  label(155,221,'VIN+','start')
  label(644,221,'VIN−','end')
  label(644,155,'VOUT','end')
  label(377,155,'N1','end')
  label(417,315,'TAIL','start')
  const inspector=group('deviceInfo')
  const symbols=new Map()
  function select(key){
    const d=devices[key],type=['xm3','xm4'].includes(key)?'PMOS':'NMOS'
    for(const [k,g] of symbols)g.setAttribute('aria-pressed',String(k===key))
    inspector.replaceChildren(el('small',type+' · '+key.toUpperCase()),el('h2',otaRoles[key]),
      line('Width',d.width+' µm'),line('Length',d.length+' µm'),
      el('h3','Connections'),...d.nets.map((net,i)=>line(['Drain','Gate','Source','Body'][i],net.toUpperCase())),
      el('p',transistorNotes[key]),inspectTransistor(key,d,id))
  }
  for(const [key,x,y,side] of [['xm3',280,104,1],['xm4',530,104,-1],['xm1',280,232,-1],['xm2',530,232,1],['xmb',105,358,1],['xmt',405,358,-1]]){
    const d=devices[key],p=key==='xm3'||key==='xm4'
    const g=node('g',{transform:'translate('+x+' '+y+')',role:'button',tabindex:0,'aria-label':key.toUpperCase()+' · '+otaRoles[key]})
    const part=node('g',{transform:'scale('+side+' 1)'})
    g.append(node('rect',{x:-48,y:-31,width:96,height:62,rx:9}),part)
    wire('M0 -30 V-17 H17 M0 30 V17 H17 M17 -23 V23 M24 -21 V21 M'+(p?35:24)+' 0 H46',part)
    if(p)part.append(node('circle',{cx:29.5,cy:0,r:5.5,fill:'#10183b',stroke:'currentColor','stroke-width':2}))
    const a=side===1?'end':'start'
    g.append(node('text',{x:-side*20,y:-3,'text-anchor':a},key.toUpperCase()),
      node('text',{x:-side*20,y:17,'text-anchor':a,class:'dims'},d.width+' / '+d.length))
    g.onclick=()=>select(key)
    g.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();select(key)}}
    symbols.set(key,g)
    svg.append(g)
  }
  select('xm1')
  return group('schematic',group('circuitSheet',svg),inspector)
}

async function otaPanel(c,initial3D=false){
  const stamp=revision
  const builds=(await api('build-list',{task:'ota'})).filter(b=>b.passed&&b.archive)
  if(stamp!==revision)return
  const source=el('select')
  source.ariaLabel='Circuit source'
  source.add(new Option('Starting design',''))
  for(const b of builds)source.add(new Option('Build · '+b.id,b.id))
  const built=builds.find(b=>b.geometry)
  if(builds.some(b=>b.id===selectedBuild))source.value=selectedBuild
  const stage=group(''),note=el('p'),sheet=button('Schematic',()=>view(false)),stack=button('3D layout',()=>view(true))
  stack.disabled=!built
  let sequence=0,mode=false
  async function view(three){
    mode=three
    const index=++sequence
    if(three&&!builds.find(b=>b.id===source.value)?.geometry)source.value=built.id
    const id=source.value
    selectedBuild=id
    if(id)selectedJob=builds.find(b=>b.id===id).job
    stack.className=three?'primary':''
    sheet.className=three?'':'primary'
    note.textContent=three?'Saved GDS polygons · layer heights and thicknesses are illustrative. Drag to rotate.':
      'Six MOS devices · W / L in µm · '+(id?'Saved pre-layout netlist':'Current source')+(built?'':' · Verify a layout to enable 3D.')
    stage.replaceChildren(el('p','Loading circuit…'))
    try{
      const data=await api(three?'build-view':'ota-circuit',{task:'ota',id})
      if(stamp!==revision||index!==sequence)return
      stage.replaceChildren(three?layerStack(data):circuitDiagram(data,id))
    }catch(error){
      if(stamp===revision&&index===sequence)stage.replaceChildren(el('p',error.message,'caution'),button('Inspect source',()=>visit('Design')))
    }
  }
  source.onchange=()=>view(mode&&!!builds.find(b=>b.id===source.value)?.geometry)
  c.append(row(sheet,stack,source,button('Layout checks →',()=>visit('Layout'),'link')),note,stage)
  await view(initial3D&&!!built)
}

// Orthographic projection of the GDS masks. Z spacing is for inspection only.
function layerStack(data){
  const order=['N-well','Diffusion','Tap','Poly','Licon','LI','Mcon','M1','Via 1','M2','Via 2','M3','Via 3','M4','Via 4','M5']
  const palette=['#626fc4','#33cc9e','#90db62','#fc7a92','#f5d58b','#69b4ff','#f5d58b','#aa91ff','#ffd384','#42e0dc']
  const layers=order.filter(n=>data.layers[n]?.length)
  const [x0,y0,x1,y1]=data.bounds,cx=(x0+x1)/2,cy=(y0+y1)/2
  const visible=new Set(layers),bar=group('layerbar',el('b','Process layers'))
  const canvas=el('canvas'),ctx=canvas.getContext('2d')
  canvas.ariaLabel='Rotatable 3D view of the OTA mask layers'
  let angle=-.64,tilt=.60,drag
  const gap=el('input')
  gap.type='range'
  gap.min=0
  gap.max=8
  gap.step=.1
  gap.value=2.4
  gap.ariaLabel='Layer spacing'
  const color=i=>palette[i%palette.length]
  function draw(){
    const w=canvas.width,h=canvas.height,ca=Math.cos(angle),sa=Math.sin(angle),ct=Math.cos(tilt),st=Math.sin(tilt)
    const spanX=Math.abs(ca)*(x1-x0)+Math.abs(sa)*(y1-y0)
    const spanY=Math.abs(sa)*(x1-x0)+Math.abs(ca)*(y1-y0)
    const top=(layers.length-1)*Number(gap.value)
    const scale=.87*Math.min(w/spanX,h/(spanY*st+(top+2)*ct))
    ctx.clearRect(0,0,w,h)
    function point(x,y,z){
      const u=x-cx,v=y-cy
      return [w/2+(ca*u-sa*v)*scale,h/2-((sa*u+ca*v)*st+(z-top/2)*ct)*scale]
    }
    function face(points,fill,alpha){
      ctx.beginPath()
      for(const [x,y] of points)ctx.lineTo(x,y)
      ctx.closePath()
      ctx.fillStyle=fill
      ctx.globalAlpha=alpha
      ctx.fill()
      ctx.strokeStyle=fill
      ctx.lineWidth=.85
      ctx.stroke()
    }
    function slab(poly,z,thick,fill){
      const front=[],back=[]
      for(let j=0;j<poly.length;j+=2){
        front.push(point(poly[j],poly[j+1],z))
        back.push(point(poly[j],poly[j+1],z-thick))
      }
      for(let j=0;j<front.length;j++){
        const k=(j+1)%front.length
        face([back[j],back[k],front[k],front[j]],fill,.48)
      }
      face(front,fill,.92)
    }
    slab([x0,y0,x1,y0,x1,y1,x0,y1],-.6,1.3,'#304278')
    layers.forEach((name,i)=>{
      if(!visible.has(name))return
      for(const poly of data.layers[name])slab(poly,i*Number(gap.value),.32,color(i))
    })
    ctx.globalAlpha=1
  }
  const checks=group('layers')
  bar.append(checks)
  layers.forEach((name,i)=>{
    const label=el('label'),check=el('input')
    check.type='checkbox'
    check.checked=true
    check.style.accentColor=color(i)
    check.onchange=()=>{if(check.checked)visible.add(name);else visible.delete(name);draw()}
    label.append(check,name)
    checks.append(label)
  })
  const others=Object.keys(data.layers).filter(k=>!order.includes(k))
  if(others.length)bar.append(el('small','Additional masks in 2D only · '+others.join(', ')))
  canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag=[e.clientX,e.clientY,angle,tilt]}
  canvas.onpointermove=e=>{
    if(!drag)return
    angle=drag[2]+(e.clientX-drag[0])*.009
    tilt=Math.max(.08,Math.min(1.56,drag[3]+(e.clientY-drag[1])*.007))
    draw()
  }
  canvas.onlostpointercapture=()=>{drag=null}
  gap.oninput=draw
  const controls=row(button('Rotate',()=>{angle+=Math.PI/6;draw()}),button('Reset',()=>{angle=-.64;tilt=.60;gap.value=2.4;draw()}),el('small','Spacing'),gap)
  const monitor=new ResizeObserver(()=>{
    if(!canvas.isConnected){monitor.disconnect();return}
    canvas.width=canvas.clientWidth*2
    canvas.height=canvas.clientHeight*2
    draw()
  })
  monitor.observe(canvas)
  return group('mask otaStack',group('viewport',controls,canvas,el('output',(x1-x0).toFixed(2)+' × '+(y1-y0).toFixed(2)+' µm · vertical scale exaggerated')),bar)
}
