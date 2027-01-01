// A tool works on a file of your own. A reference flow is a fixed design, worked through, so it sits with the examples.
const toolTabs=['Netlist schematic','Verilog bench','Transistor explorer','S-parameters','Inductor calculator','GDS explorer']
const flowTabs=['RF simulation','Physical design','Design sheets']
const frameLab='Frame buffer exercise'
const labTabs=[...toolTabs,...flowTabs,'Schematics','Credits',frameLab]
const inLab=()=>labTabs.includes(tab)
const inFlow=()=>inLab()&&!toolTabs.includes(tab)&&tab!=='Credits'&&tab!==frameLab
const toolNames={'Transistor explorer':'Transistor explorer','S-parameters':'S-parameter viewer','Inductor calculator':'Spiral inductor calculator','Netlist schematic':'Circuit simulator','Verilog bench':'Digital circuits','GDS explorer':'Layout viewer',
  'RF simulation':'Spiral inductor','Physical design':'Multiplier on IHP','Design sheets':'SRAM cell concepts','Schematics':'RF schematics'}
const labHash={'Transistor explorer':'#transistor-explorer','S-parameters':'#sparameters','Inductor calculator':'#inductor-calculator','Netlist schematic':'#netlist','Verilog bench':'#verilog','GDS explorer':'#layout-viewer','RF simulation':'#inductor','Physical design':'#digital-flow','Design sheets':'#sheets',Credits:'#credits'}
labHash[frameLab]='#frame'
const toolList=()=>toolTabs
const flowList=()=>flowTabs
let revision=0, drawing='lna'
function openTool(n){
  if(n==='Schematics'&&isRF(task))drawing=task
  tab=n
  render()
}
function resetLab(){
  revision++
  document.body.classList.toggle('lab',inLab())
}
function anchor(title,url){
  const a=el('a',title)
  a.href=url
  a.target='_blank'
  a.rel='noopener noreferrer'
  return a
}
function group(cls,...items){
  const d=el('div','',cls)
  d.append(...items)
  return d
}
function reading(name,value){return group('',el('small',name),el('strong',value))}
function line(name,value){return group('ledger',el('span',name),el('b',value))}
function preview(url,alt){
  const pic=el('img','','preview')
  pic.src=url
  pic.alt=alt
  const link=anchor('',url)
  link.append(pic)
  return link
}
function frame(url){
  const f=el('iframe')
  f.src=url
  f.title='Tiny Tapeout Explorer'
  return f
}
function viewer(file=''){
  return state.viewer+'/viewer.html?'+(file?'file='+encodeURIComponent('/'+file)+'&pdk=ihp-sg13g2':'local=1')
}
function measure(points){
  const box=group('plot'), bar=el('header'), slider=el('input')
  slider.type='range'
  slider.min=0
  slider.max=points.length-1
  slider.value=points.findIndex(p=>p[0]===5.8)
  slider.ariaLabel='Frequency in sweep'
  const chart=el('div'), values=group('readings'), freq=el('strong')
  bar.append(el('h2','Quality factor'),freq)
  const x=f=>43+f*35.4,y=q=>223-q*8.9
  const path=points.map(([f,,,q])=>x(f)+','+y(q)).join(' ')
  function draw(){
    const [f,l,r,q]=points[slider.value]
    freq.textContent=f.toFixed(2)+' GHz'
    values.replaceChildren(reading('Q',q.toFixed(2)),reading('Inductance',l.toFixed(3)+' nH'),reading('Series loss',r.toFixed(3)+' Ω'))
    chart.innerHTML=`<svg role="img" aria-label="Quality factor versus frequency" viewBox="0 0 610 260">
      <defs><linearGradient id="tint" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#56e3c9" stop-opacity=".34"/><stop offset="1" stop-color="#56e3c9" stop-opacity="0"/></linearGradient></defs>
      <g font-size="13" fill="#b4cad8">${[0,5,10,15,20].map(v=>`<path d="M43 ${y(v)}H574" stroke="#304958"/><text x="30" y="${y(v)+4}" text-anchor="end">${v}</text>`).join('')}
      ${[0,3,6,9,12,15].map(v=>`<text x="${x(v)}" y="247" text-anchor="middle">${v}${v===15?' GHz':''}</text>`).join('')}</g>
      <polygon fill="url(#tint)" points="43,223 ${path} 574,223"/>
      <polyline stroke="#62e6cb" stroke-width="3" points="${path}" fill="none"/>
      <path d="M${x(f)} 12V223" stroke="#ffbf75" stroke-dasharray="4 5"/>
      <circle cx="${x(f)}" cy="${y(q)}" r="6" fill="#ffbf75" stroke="#102638" stroke-width="2"/></svg>`
  }
  slider.oninput=draw
  draw()
  box.append(bar,chart,slider,values,el('small','openEMS  /  Differential port  /  50 Ω reference'))
  return box
}
function recipe(node,tool,name,design,success){
  const stamp=revision
  async function check(start=false){
    try{
      const data=await api(start?'lab-start':'lab-status',{tool,task:design})
      if(stamp!==revision)return
      const base=(tool==='schematic'?tool+'-'+design:tool)+'/'+data.job+'/'
      node.replaceChildren()
      const run=button(data.state==='done'?'Run again':'Run '+name,()=>{run.disabled=true;check(true)})
      if(data.state==='done')success(node,data,base,run)
      else if(data.state==='running'){
        node.append(el('p',name+' is running…','callout'),el('pre',data.log))
        setTimeout(()=>{if(stamp===revision)check()},3000)
      }else{
        if(data.state!=='idle')node.append(el('p',name+' · '+data.state,'warn'),el('pre',data.log||'The design changed. Run again to refresh.'))
        node.append(run)
      }
    }catch(error){
      if(stamp===revision)node.replaceChildren(el('p',error.message,'warn'),button('Refresh',()=>check()))
    }
  }
  check()
}
// The file stays in this tab: nothing is uploaded or saved.
let touchstone=null,touchstoneOther=null
// The coil being sized stays while you look at another tool.
const coil={shape:'octagonal',turns:2,outer:200,width:10,spacing:2,sheet:10,ghz:5.8,target:null}
// A low-pass filter of ideal parts between 50 Ω ports, computed here, so there is something to look at before the first build.
function exampleS2P(){
  const mul=([a,b],[c,d])=>[a*c-b*d,a*d+b*c],add=([a,b],[c,d])=>[a+c,b+d],div=([a,b],[c,d])=>{const n=c*c+d*d;return [(a*c+b*d)/n,(b*c-a*d)/n]}
  const lines=['! Ideal low-pass filter: 1.37 nH in series, 1.1 pF to ground, 1.37 nH in series','# GHz S RI R 50']
  for(let i=1;i<=120;i++){
    const ghz=i/10,w=2*Math.PI*ghz*1e9,z=[0,w*1.37e-9],y=[0,w*1.1e-12]
    const a=add([1,0],mul(z,y)),b=add(add(z,z),mul(mul(z,z),y))
    const bn=[b[0]/50,b[1]/50],cn=[y[0]*50,y[1]*50],sum=add(add(a,a),add(bn,cn))
    const s11=div(add(bn,[-cn[0],-cn[1]]),sum),s21=div([2,0],sum)
    lines.push([ghz,...s11,...s21,...s21,...s11].map(v=>+v.toFixed(6)).join(' '))
  }
  return lines.join('\n')+'\n'
}
function sparamTool(c){
  const file=el('input'),second=el('input'),from=el('input'),to=el('input'),host=group(''),port=el('select')
  for(const [input,name] of [[file,'Touchstone file'],[second,'Second file to compare']]){
    input.type='file'
    input.accept='.s1p,.s2p,.s3p,.s4p,.snp'
    input.ariaLabel=name
  }
  for(const [input,name] of [[from,'Band from (GHz)'],[to,'Band to (GHz)']]){
    input.type='number'
    input.step='any'
    input.ariaLabel=name
    input.className='bandField'
    input.placeholder=name
  }
  port.ariaLabel='Driven port'
  const versus=el('label','Compare with','sparamSecond'),drop=button('Remove the second file',()=>{touchstoneOther=null;second.value='';show()},'link')
  versus.append(fileButton(second,'Choose a file'))
  function show(){
    host.replaceChildren()
    versus.hidden=!touchstone
    drop.hidden=!touchstoneOther
    if(!touchstone)return host.append(el('p','No file open yet. The ZIP of any RF results build holds .s2p files to try.','placeIntro'),
      row(button('Open an example',()=>open(new File([exampleS2P()],'low-pass-filter.s2p')))))
    const {name}=touchstone,low=from.valueAsNumber,high=to.valueAsNumber
    let data=touchstone.data,other=null,note=''
    if(touchstoneOther){
      const twin=touchstoneOther.data,a=Math.max(data.ghz[0],twin.ghz[0]),b=Math.min(data.ghz.at(-1),twin.ghz.at(-1)),cut=rfWindow(data,a,b)
      if(twin.ports!==data.ports)note='The second file has a different number of ports, so it is not drawn.'
      else if(cut.ghz.length<2)note='The two files share no frequency range, so the second one is not drawn.'
      else{
        if(cut.ghz.length<data.ghz.length)note='Both files are drawn where their frequencies overlap, from '+rfGHz(a)+' to '+rfGHz(b)+' GHz.'
        data=cut
        other={name:touchstoneOther.name,...rfResample(cut.ghz,twin)}
      }
    }
    const band=low<high&&low<data.ghz.at(-1)&&high>data.ghz[0]?[low,high]:null
    let keys=['s21_db','s11_db','s22_db','s12_db'].filter(k=>data.curves[k])
    if(data.ports>2)keys=Array.from({length:data.ports},(_,i)=>'s'+(i+1)+port.value+'_db')
    const roles=data.ports===2?{s21_db:'gain',s11_db:'match',s22_db:'match'}:{}
    if(note)host.append(el('p',note,'caution'))
    host.append(rfPlot({ghz:data.ghz,band,other,series:keys.map(k=>({key:k,values:data.curves[k],role:roles[k]})),
      caption:name+' · '+data.ports+(data.ports===1?' port':' ports')+' · '+data.ghz.length+' frequencies'}))
    if(other){
      // How far the two files are apart, inside the band when one is set.
      const gaps=rfDifference(data.ghz,data.curves,other.curves,keys,band),table=el('table'),head=el('tr')
      for(const title of ['Curve','Largest difference (dB)','At (GHz)','Average difference (dB)'])head.append(el('th',title))
      table.append(head,...gaps.map(g=>{
        const tr=el('tr')
        tr.append(el('th',rfLabel(g.key)),el('td',g.largest.toFixed(2)),el('td',rfAt(g.ghz)),el('td',g.mean.toFixed(2)))
        return tr
      }))
      host.append(group('rfPlot rfDiff',el('b','Difference between '+name+' and '+other.name),el('small',band?'Inside the band you set.':'Over the whole range drawn. Set a band to compare only there.','rfHint'),table))
    }
    // Reflections keep the colour they have in the chart above.
    const ports=Object.keys(data.gamma||{})
    if(ports.length)host.append(rfSmith({ghz:data.ghz,band,z0:touchstone.data.z0,other,
      traces:ports.map(k=>({key:k,label:rfLabel(k+'_db'),points:data.gamma[k],ink:keys.includes(k+'_db')?rfInk[keys.indexOf(k+'_db')%rfInk.length]:undefined})),
      caption:'Reference impedance '+touchstone.data.z0+' Ω, as the file states.'}))
  }
  async function read(picked){
    if(picked.size>20_000_000)throw new Error('This file is larger than 20 MB.')
    return {name:picked.name,data:rfTouchstone(await picked.text(),picked.name)}
  }
  async function open(picked,asSecond=false){
    if(!picked)return
    try{
      if(asSecond)touchstoneOther=await read(picked)
      else{
        touchstone=await read(picked)
        const {data}=touchstone
        port.replaceChildren(...Array.from({length:data.ports},(_,i)=>new Option('Driven port '+(i+1),i+1)))
        port.hidden=data.ports<3
      }
      $('notice').textContent=''
    }catch(error){
      $('notice').textContent=error.message
    }
    show()
  }
  file.onchange=()=>open(file.files[0])
  second.onchange=()=>open(second.files[0],true)
  from.oninput=to.oninput=port.onchange=show
  c.ondragover=e=>e.preventDefault()
  c.ondrop=e=>{e.preventDefault();open(e.dataTransfer.files[0])}
  port.hidden=!touchstone||touchstone.data.ports<3
  if(touchstone)port.replaceChildren(...Array.from({length:touchstone.data.ports},(_,i)=>new Option('Driven port '+(i+1),i+1)))
  c.append(el('p','Open a Touchstone file from a simulator or a network analyser, or drop it here. It is read in this browser and is never uploaded or saved.','placeIntro'),
    row(file,from,to,port),row(versus,drop),host)
  show()
}
// Planar spiral inductance by the modified Wheeler expression of Mohan, Hershenson, Boyd and Lee (1999).
// Each shape: the two fitted constants and the number of sides. Lengths in µm, sheet resistance in mΩ per square.
const spiralShapes={square:[2.34,2.75,4],hexagonal:[2.33,3.82,6],octagonal:[2.25,3.55,8]}
function spiral({shape,turns,outer,width,spacing,sheet=0,ghz=0}){
  const [k1,k2,sides]=spiralShapes[shape]
  const inner=outer-2*(turns*width+(turns-1)*spacing)
  if(!(inner>0)||!(turns>=1))return null
  const mean=(outer+inner)/2,fill=(outer-inner)/(outer+inner)
  const nh=k1*4e-7*Math.PI*turns**2*mean*1e-6/(1+k2*fill)*1e9
  // Each turn is taken as a polygon around the mean diameter.
  const length=turns*sides*mean*Math.tan(Math.PI/sides)
  const ohms=sheet*1e-3*length/width
  return {inner,fill,nh,length,ohms,q:ohms>0&&ghz>0?2*Math.PI*ghz*nh/ohms:null}
}
// The outer diameter that gives the wanted inductance with this many turns, or null when no coil up to 2 mm does.
function spiralFor(nh,coil){
  let low=2*(coil.turns*coil.width+(coil.turns-1)*coil.spacing)+.01,high=2000
  const at=outer=>spiral({...coil,outer})
  if(!(high>low)||at(high).nh<nh||at(low).nh>nh)return null
  for(let i=0;i<60;i++){
    const mid=(low+high)/2
    if(at(mid).nh<nh)low=mid
    else high=mid
  }
  return at(high)&&{outer:high,...at(high)}
}
function spiralSketch({shape,turns,outer,width,spacing}){
  const ns='http://www.w3.org/2000/svg',S=260,scale=(S-24)/outer,sides=spiralShapes[shape][2]
  const svg=document.createElementNS(ns,'svg')
  svg.setAttribute('viewBox',`0 0 ${S} ${S}`)
  svg.setAttribute('role','img')
  svg.setAttribute('aria-label','The turns of the coil, to scale')
  for(let i=0;i<Math.ceil(turns);i++){
    // The middle line of each turn, drawn as wide as the track.
    const across=outer-width-2*i*(width+spacing),radius=across/2/Math.cos(Math.PI/sides)*scale,ring=document.createElementNS(ns,'polygon')
    if(across<=0)break
    ring.setAttribute('points',Array.from({length:sides},(_,k)=>{
      const turn=(k+.5)*2*Math.PI/sides
      return (S/2+radius*Math.cos(turn)).toFixed(1)+','+(S/2+radius*Math.sin(turn)).toFixed(1)
    }).join(' '))
    ring.setAttribute('fill','none')
    ring.setAttribute('stroke','#2923bc')
    ring.setAttribute('stroke-width',Math.max(width*scale,1).toFixed(1))
    ring.setAttribute('stroke-linejoin','miter')
    svg.append(ring)
  }
  return svg
}
function inductorTool(c){
  const fields={},form=group('studyParams coilForm'),out=group('coilResult')
  const shape=el('select')
  shape.ariaLabel='Shape'
  for(const k of Object.keys(spiralShapes))shape.add(new Option(k[0].toUpperCase()+k.slice(1),k))
  shape.value=coil.shape
  const shapeLabel=el('label','Shape')
  shapeLabel.append(el('small','of each turn'),shape)
  form.append(shapeLabel)
  for(const [key,title,hint,low,high,whole] of [['turns','Turns','1–12',1,12,true],['outer','Outer diameter (µm)','flat to flat',10,2000],['width','Track width (µm)','',.5,100],
    ['spacing','Spacing (µm)','between turns',.5,50],['sheet','Sheet resistance (mΩ per square)','of the coil metal',0,1000],['ghz','Frequency (GHz)','for the reactance and Q',.01,300],['target','Wanted inductance (nH)','optional',.01,100]]){
    const input=el('input')
    input.type='number'
    input.min=low
    input.max=high
    input.step=whole?'1':'any'
    input.value=coil[key]??''
    const label=el('label',title)
    label.append(el('small',hint),input)
    form.append(label)
    fields[key]=input
    input.oninput=show
  }
  shape.onchange=show
  function show(){
    coil.shape=shape.value
    for(const [k,input] of Object.entries(fields))coil[k]=input.value===''?null:input.valueAsNumber
    out.replaceChildren()
    const sound=['turns','outer','width','spacing'].every(k=>coil[k]>0)&&Number.isInteger(coil.turns)&&coil.turns<=12
    if(!sound)return out.append(el('p','Enter a whole number of turns and a diameter, width and spacing above zero.','caution'))
    const now=spiral({...coil,sheet:coil.sheet||0,ghz:coil.ghz||0})
    if(!now)out.append(el('p','These turns do not fit: the track and the gaps take more than the outer diameter. Use fewer turns, a narrower track or a larger diameter.','caution'))
    else{
      const react=coil.ghz>0?2*Math.PI*coil.ghz*now.nh:null
      out.append(group('coilNow',spiralSketch(coil),group('studyStats',reading('Inductance',now.nh.toFixed(3)+' nH'),reading('Inner diameter',now.inner.toFixed(1)+' µm'),
        reading('Track length',(now.length/1000).toFixed(2)+' mm'),...(coil.sheet>0?[reading('Series resistance',now.ohms.toFixed(2)+' Ω')]:[]),
        ...(react?[reading('Reactance at '+coil.ghz+' GHz',react.toFixed(1)+' Ω')]:[]),...(now.q?[reading('Q, track loss only',now.q.toFixed(1))]:[]))))
      // A hollow coil is the usual advice: the inner turns add loss and little inductance.
      if(now.fill>.6)out.append(el('p','The turns fill most of the coil. The innermost turns add resistance and little inductance, so a hollow coil usually has a better Q.','caution'))
    }
    if(coil.target>0){
      const table=el('table'),head=el('tr')
      for(const title of ['Turns','Outer diameter (µm)','Inner diameter (µm)','Track length (mm)',...(coil.sheet>0?['Series resistance (Ω)']:[]),...(coil.sheet>0&&coil.ghz>0?['Q, track loss only']:[]),''])head.append(el('th',title))
      table.append(head)
      let any=false
      for(let n=1;n<=8;n++){
        const fit=spiralFor(coil.target,{...coil,turns:n,sheet:coil.sheet||0,ghz:coil.ghz||0})
        if(!fit)continue
        any=true
        const tr=el('tr'),use=button('Use this coil',()=>{fields.turns.value=n;fields.outer.value=+fit.outer.toFixed(1);show()},'link')
        tr.append(el('th',String(n)),el('td',fit.outer.toFixed(1)),el('td',fit.inner.toFixed(1)),el('td',(fit.length/1000).toFixed(2)),
          ...(coil.sheet>0?[el('td',fit.ohms.toFixed(2))]:[]),...(coil.sheet>0&&coil.ghz>0?[el('td',fit.q.toFixed(1))]:[]),el('td'))
        // A hole narrower than two tracks leaves no room for the field, and no kit draws it.
        tr.lastChild.append(fit.inner<2*coil.width?el('small','The hole is too small'):use)
        table.append(tr)
      }
      out.append(el('h3','Coils that give '+coil.target+' nH'),any?table:el('p','No coil up to 2 mm across gives this inductance with this track and spacing.','caution'))
      if(any)out.append(el('small','Same track width and spacing in every row. The Q counts only the track resistance, so use it to compare rows, not as the value to expect.'))
    }
  }
  c.append(el('p','A first size for a planar spiral inductor: enter the geometry and read the inductance, or enter the inductance you want and compare coils. Everything is worked out in this browser.','placeIntro'),
    form,out,
    el('p','This is where a coil starts, not where it ends. The inductance comes from the modified Wheeler expression of Mohan, Hershenson, Boyd and Lee (1999), which is usually within a few percent at low frequency. The Q counts only the track resistance at DC. The substrate, the skin effect and self-resonance all lower it, and they decide the real value at 5.8 GHz.'),
    row(el('span','Next step:'),button('Check a spiral with a field solver',()=>openTool('RF simulation'),'link')))
  show()
}
function showLab(c){
  $('crumb').textContent=toolTabs.includes(tab)||tab===frameLab?'Silicø  /  Tools':tab==='Credits'?'Silicø':'Examples  /  Reference flows'
  $('title').textContent=toolNames[tab]||tab
  if(tab==='S-parameters')return sparamTool(c)
  if(tab==='Inductor calculator')return inductorTool(c)
  if(tab==='Transistor explorer')return deviceTool(c)
  if(tab==='Netlist schematic')return benchTool(c)
  if(tab==='Verilog bench'||tab===frameLab)return hdlPage(c,{project:'',block:'',exercise:tab===frameLab})
  if(tab==='Design sheets')return DesignSheets.lab(c)
  const a=group(''),b=group('panel'),bench=group('bench',a,b)
  if(tab==='RF simulation'){
    $('crumb').textContent='Examples  /  Reference flows  /  IHP SG13G2'
    c.append(el('p','PDK reference structures · Use the mesh study below to check convergence.'),bench)
    const study=group('panel')
    c.append(study)
    meshStatus(study,revision)
    recipe(a,'openems','openEMS','lna',(node,d,path,run)=>{
      node.append(measure(d.sweep),group('legend',run,anchor('Touchstone ↗','/results/'+path+'spiral.s1p'),anchor('GDSII ↗','/results/'+path+'spiral.gds')))
    })
    b.append(el('h2','Two-port check'),el('p','Palace · 5.80 GHz · First-order FEM'))
    const ports=group('')
    b.append(ports,el('h3','Model details'),el('p','The two-port model uses a different substrate thickness and port definition. Check mesh convergence before using these values.'))
    recipe(ports,'palace','Palace','lna',(n,d,path,run)=>{
      for(const key of ['s11','s21','s22'])n.append(line(key.toUpperCase(),d[key].toFixed(3)+' dB'))
      n.append(group('legend',run,anchor('CSV ↗','/results/'+path+'port-S.csv')))
      if(d.mesh_warning)n.append(el('small','Gmsh flagged poor-quality elements.','warn'))
    })
  }else if(tab==='Physical design'){
    $('title').textContent='16 × 16 multiplier'
    $('crumb').textContent='Examples  /  Reference flows  /  IHP SG13G2'
    c.append(el('p','20 ns clock · Independent implementation of the baseline RTL. The SKY130 benchmark stays unchanged.'),bench)
    b.append(el('h2','Verification'),el('p','SiliconForge project check, SymbiYosys proof and ChipLeap physical flow.'))
    recipe(a,'digital','digital flow','mul16',(n,d,path,run)=>{
      const url='/results/'+path
      const view=group('panel',preview(url+'mul16.png','KLayout render of routed multiplier'))
      const menu=group('legend',run,anchor('Download GDSII',url+'mul16.gds'))
      if(state.viewer)menu.append(anchor('Open in 3D ↗',viewer(path+'mul16.gds')))
      n.append(view,menu)
      b.append(line('RTL contract','Proved'),line('Standard cells',grouped(d.cells)),line('Die area',grouped(d.die_um2)+' µm²'),
        line('Setup slack',d.setup_slack_ns+' ns'),line('Hold slack',d.hold_slack_ns+' ns'),
        line('KLayout DRC',d.drc_errors+' errors'),line('LVS',d.lvs_errors+' errors'),line('Antenna violations',String(d.antenna_nets)),
        el('small',d.antenna_retry?'IHP antenna deck passed on independent retry.':'IHP antenna deck passed.'),
        el('p','Block-level checks only. The proof covers one-cycle valid, reset and product behavior.'))
    })
  }else if(tab==='Schematics'){
    if(!isRF(drawing))drawing=rfNames()[0]
    $('title').textContent=titleOf(drawing)
    $('crumb').textContent='Examples  /  Reference flows  /  IHP SG13G2'
    c.append(bench)
    b.append(el('h2','RF schematics'),group('legend',...rfNames().map(v=>button(rfTitle(v),()=>{drawing=v;render()},v===drawing?'primary':''))),
      el('p','aispice draws the baseline SPICE connectivity. Testbench inductors appear as nominal L values. This preview does not replace the simulator netlist.'))
    recipe(a,'schematic','aispice',drawing,(n,d,path,run)=>{
      const url='/results/'+path+'view.png'
      n.append(group('panel',preview(url,'Schematic preview')))
      b.append(line('Symbols',d.symbols),group('legend',run,anchor('Open PNG ↗',url)))
      if(drawingNote(d))b.append(el('small',drawingNote(d)))
    })
  }else if(tab==='GDS explorer'){
    c.append(el('p','Open a GDSII or OASIS file from your computer and turn it in 3D. The file stays in this browser.','placeIntro'),
      el('p','No file at hand? The ZIP of any checked layout holds one, with the ending .gds.'),
      el('p','Tiny Tapeout Explorer by Alexander Mordvintsev · Local GDSII and OASIS files · WebGL 2'))
    if(!state.viewer)return c.append(el('p','Run the optional tools installer first.'))
    c.append(frame(viewer()))
  }else{
    c.append(el('p','The open tools and kits Silicø builds on, and the people who make them.','placeIntro'),group('panel',...[
      ['ngspice','Holger Vogt, Dietmar Warning and contributors','ngspice/ngspice'],
      ['Tiny Tapeout Explorer','Alexander Mordvintsev · Apache 2.0','znah/tiny_explorer'],
      ['LithoView','AuroralDiffraction · Apache 2.0','AuroralDiffraction/LithoView-GDS-Renderer'],
      ['aispice','Daniel Tyukov · MIT','danieltyukov/aispice'],
      ['ChipLeap','Daniel Tyukov · MIT','danieltyukov/chipleap'],
      ['SiliconForge','SiliconForge contributors · AGPL 3.0 or later','PundarikakshNTripathi/silicon-forge'],
      ['IHP Open PDK','IHP and contributors','IHP-GmbH/IHP-Open-PDK'],
      ['gds2openEMS','Volker Muehlhaus and contributors','VolkerMuehlhaus/gds2openEMS'],
      ['gds2palace','Volker Muehlhaus and contributors','VolkerMuehlhaus/gds2palace_ihp_sg13g2'],
      ['IIC-OSIC-TOOLS','Harald Pretl and contributors','iic-jku/IIC-OSIC-TOOLS'],
      ['openEMS','Thorsten Liebig and contributors','thliebig/openEMS'],
      ['Palace','AWS and contributors','awslabs/palace'],
      ['LibreLane','LibreLane contributors','librelane/librelane'],
      ['wafer.space GF180MCU template','Leo Moser and contributors · Apache 2.0','wafer-space/gf180mcu-project-template'],
      ['Yosys','YosysHQ and contributors','YosysHQ/yosys'],
      ['SymbiYosys','YosysHQ and contributors','YosysHQ/sby'],
      ['OpenROAD','The OpenROAD Project','The-OpenROAD-Project/OpenROAD'],
      ['gdstk','Lucas H. Gabrielli and contributors','heitzmann/gdstk'],
      ['Magic','Tim Edwards and contributors','RTimothyEdwards/magic'],
      ['Netgen','Tim Edwards and contributors','RTimothyEdwards/netgen'],
      ['SkyWater SKY130','SkyWater and contributors','google/skywater-pdk'],
      ['GF180MCU Open PDK','GlobalFoundries, Google and contributors','google/gf180mcu-pdk'],
      ['OpenSTA','Parallax Software and contributors','The-OpenROAD-Project/OpenSTA'],
      ['Verilator','Wilson Snyder and contributors','verilator/verilator'],
      ['Icarus Verilog','Stephen Williams and contributors','steveicarus/iverilog'],
      ['GDSFactory','GDSFactory contributors','gdsfactory/gdsfactory'],
      ['UBC PDK','UBC PDK contributors','gdsfactory/ubc'],
      ['SiEPIC EBeam','SiEPIC contributors','SiEPIC/SiEPIC_EBeam_PDK'],
      ['SAX','Floris Laporte and contributors','flaport/sax'],
      ['JAX','JAX authors','jax-ml/jax'],
      ['Meep','MIT and contributors','NanoComp/meep'],
      ['MPB','MIT and contributors','NanoComp/mpb'],
      ['KLayout','Matthias Köfferlein and contributors','KLayout/klayout']
    ].map(([label,by,repo])=>group('ledger',anchor(label+' ↗','https://github.com/'+repo),el('small',by)))))
  }
}

async function meshStatus(node,stamp,start=false){
  const data=await api(start?'mesh-start':'mesh-status')
  if(stamp!==revision)return
  const run=button('Run mesh study',()=>{run.disabled=true;meshStatus(node,stamp,true)})
  node.replaceChildren(row(el('h2','Mesh convergence'),data.running?el('span','Solving…','callout'):run))
  node.append(el('p','Three resolutions per reference at 5.8 GHz. Each solver is checked against its own previous mesh.'))
  if(data.report){
    node.append(el('small',data.id+' · '+data.report.image))
    for(const name of ['openems','palace']){
      const result=data.report[name]
      if(!result)continue
      const summary=el('details')
      summary.append(el('summary',name+' · '+result.state,result.state==='within tolerance'?'ok':'caution'))
      for(const row of result.rows)summary.append(line(row.cell_um+' µm',row.error||Object.entries(row.values).map(([k,v])=>k+' '+fmt(v)).join(' · ')))
      if(result.delta)summary.append(el('p','Last step · '+Object.entries(result.delta).map(([k,v])=>k+' '+fmt(v)+result.unit).join(' · ')+' · limit '+result.threshold+result.unit))
      if(result.warning)summary.append(el('p',name==='palace'?'Gmsh flagged ill-shaped elements.':'Missing solver convergence evidence.','warn'))
      node.append(summary)
    }
  }
  if(data.running)setTimeout(()=>{if(stamp===revision)meshStatus(node,stamp)},5000)
}
