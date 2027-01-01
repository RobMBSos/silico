// Self-contained engineering drawings. Exports use the same nodes as the viewer.
const DesignSheets=(()=>{
  const ink='#192946',muted='#50627b',line='#ccd6e3',brand='#4043bc',teal='#007569'
  const width=1400
  let serial=0
  function add(parent,tag,attrs={},text){
    const e=document.createElementNS('http://www.w3.org/2000/svg',tag)
    for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v)
    if(text!=null)e.textContent=text
    if(parent)parent.append(e)
    return e
  }
  const box=(g,x,y,w,h,fill,attrs={})=>add(g,'rect',{x,y,width:w,height:h,fill,...attrs})
  const path=(g,d,stroke,weight=1,attrs={})=>add(g,'path',{d,stroke,'stroke-width':weight,fill:'none',...attrs})
  const label=(g,x,y,text,size=16,color=ink,weight=500,anchor='start')=>
    add(g,'text',{x,y,fill:color,'font-size':size,'font-weight':weight,'text-anchor':anchor},text)
  const move=(g,x,y,scale=1)=>add(g,'g',{transform:'translate('+x+' '+y+') scale('+scale+')'})
  const short=(s,n)=>s.length>n?s.slice(0,n-1)+'…':s
  function sheet(title,note,h){
    const svg=add(null,'svg',{viewBox:'0 0 '+width+' '+h,width,height:h,role:'img','aria-label':title,'font-family':'Arial, Helvetica, sans-serif'})
    box(svg,0,0,width,'100%','white')
    label(svg,32,49,title,31,ink,700)
    label(svg,width-32,49,'SILICØ   /   DESIGN SHEETS',17,brand,700,'end')
    label(svg,32,80,note,18,muted)
    return svg
  }
  function headings(g,y,cols){
    box(g,0,y,width,40,'#eef2f8')
    for(const [x,title] of cols)label(g,x,y+26,title,16,muted,700)
  }
  function legend(g,items,top){
    let x=32,y=top
    for(const [key,fill] of items){
      const size=46+key.length*9
      if(x+size>width-20){x=32;y+=30}
      box(g,x,y-13,20,13,fill,{rx:2})
      label(g,x+27,y,key,15,ink,600)
      x+=size
    }
    return y+22
  }

  async function download(svg,name,png){
    const xml=new XMLSerializer().serializeToString(svg)
    if(!png)return saveFile(xml,name+'.svg','image/svg+xml')
    const url=URL.createObjectURL(new Blob([xml],{type:'image/svg+xml'}))
    try{
      const img=new Image()
      img.src=url
      await img.decode()
      const canvas=el('canvas')
      canvas.width=width*2
      canvas.height=svg.viewBox.baseVal.height*2
      canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height)
      const blob=await new Promise(resolve=>canvas.toBlob(resolve))
      if(!blob)throw Error('PNG export failed. Try SVG instead.')
      saveFile(blob,name+'.png','image/png')
    }finally{URL.revokeObjectURL(url)}
  }
  function viewer(name,draw,...controls){
    const frame=group('sheetFrame'),size=el('output'),tools=row(...controls),actions=row()
    frame.tabIndex=0
    frame.ariaLabel='Design sheet, scroll to inspect details'
    let svg,zoom=100
    function scale(next){
      zoom=Math.min(400,Math.max(100,next))
      size.textContent=zoom+'%'
      frame.style.setProperty('--sheet-width',zoom+'%')
      frame.classList.toggle('sheetFit',zoom===100)
      minus.disabled=zoom===100
      plus.disabled=zoom===400
    }
    const step=()=>frame.clientWidth<540?100:25
    const minus=button('−',()=>scale(zoom-step())),plus=button('+',()=>scale(zoom+step()))
    minus.ariaLabel='Zoom out'
    plus.ariaLabel='Zoom in'
    actions.append(minus,size,plus,button('Fit',()=>scale(100)),
      button('SVG',()=>download(svg,name,false)),button('PNG',()=>download(svg,name,true),'primary'))
    const node=group('sheetViewer',group('sheetBar',tools,actions),frame)
    function refresh(){
      svg=draw()
      frame.replaceChildren(svg)
    }
    scale(100)
    refresh()
    return {node,refresh}
  }

  // This teaching diagram has no process dimensions or foundry rules.
  const n='#77d4c6',p='#ffcb70',gate='#ec806d',route='#6c4a99',bl='#3876cd',wl='#218358',rail='#b3c1d2'
  function section(g,i){
    box(g,0,110,184,22,'#d7e1eb')
    label(g,92,126,'Si',14,muted,600,'middle')
    const stacked=i===3
    box(g,stacked?50:4,i===0?68:13,stacked?84:176,i===0?29:97,gate,{rx:2})
    for(const j of [0,1]){
      const x=stacked?92:46+j*92,c=j?p:n
      label(g,stacked?18:x,stacked?(j?43:91):4,j?'p':'n',16,ink,700,'middle')
      if(i===0){
        box(g,x-44,97,88,13,c)
      }else if(i===1){
        for(const dx of [-20,8])box(g,x+dx,4,12,106,c,{stroke:'white','stroke-width':2})
      }else{
        for(let k=0;k<3;k++)box(g,x-28,stacked?21+(1-j)*49+k*13:25+k*28,56,stacked?8:15,c,{rx:4,stroke:'white','stroke-width':2})
      }
    }
    if(stacked)path(g,'M50 61H134','white',4)
  }
  function bitcell(g,w,routing,labels){
    const a=Math.round(w*.18),b=Math.round(w*.35),mid=w/2,bit=11
    const contact=(x,y)=>box(g,x-4,y-4,8,8,'white',{stroke:ink,'stroke-width':1.5})
    for(const side of [0,1]){
      const x=t=>side?w-t:t
      box(g,x(a)-15,12,30,154,n)
      box(g,x(b)-14,12,28,92,p)
      box(g,x(a)-23,122,46,16,gate)
      box(g,side?w-b-20:a-20,39,b-a+40,19,gate)
      if(routing){
        box(g,x(a)-18,7,36,13,rail)
        box(g,x(b)-18,7,36,13,rail)
        path(g,'M'+x(bit)+' 0V178M'+x(bit)+' 155H'+x(a),bl,7,{opacity:.8})
        // A white gap distinguishes the Q / QB crossover from a junction.
        if(side)path(g,'M'+(b+13)+' 66V88','white',13)
        path(g,'M'+x(a)+' 88H'+x(b)+'V'+(side?99:77)+'H'+(mid+(side?8:-8))+'V'+(side?111:65)+'H'+x(w-b-13)+'V49',route,8)
        for(const [cx,cy] of [[a,13],[b,13],[a,88],[b,88],[a,155],[b+13,49]])contact(x(cx),cy)
      }
      if(labels){
        const tag=(cx,cy,s,color=ink)=>label(g,x(cx),cy,s,13,color,700,'middle')
        tag(a,36,'PD'+side)
        tag(b,36,'PU'+side)
        tag(a,118,'PG'+side)
        tag(a,5,'VSS')
        tag(b,5,'VDD')
        if(routing){
          tag((a+b)/2,80,side?'QB':'Q',route)
          tag(a,176,side?'BLB':'BL',bl)
        }
      }
    }
    if(routing){
      path(g,'M0 130H'+w,wl,6)
      for(const x of [a+17,w-a-17])contact(x,130)
      if(labels)label(g,mid,149,'WL',13,wl,700,'middle')
    }
    box(g,0,0,w,178,'none',{stroke:muted,'stroke-dasharray':'5 4'})
  }
  function sram(routing=true,labels=true){
    const svg=sheet('6T SRAM   /   Four device architectures','Concept illustration   ·   Hypothetical footprints at a common pitch. No PDK, simulation or physical verification.',1100)
    const keys=[['n-type',n],['p-type',p],['Gate',gate]]
    if(routing)keys.push(['Local route',route],['BL / BLB',bl],['Word line',wl],['VDD / VSS',rail],['Contact outline',ink])
    legend(svg,keys,115)
    headings(svg,136,[[32,'Architecture'],[245,'Channel section'],[554,'Single bit cell'],[1010,'3 × 3 array   /   ⅓ scale']])
    const defs=add(svg,'defs')
    const rows=[['Planar','Surface channel',360],['FinFET','Vertical fins',324],['GAA','Nanosheets',292],['CFET','Stacked n and p',252]]
    rows.forEach(([name,desc,w],i)=>{
      const y=176+i*214,id='sram-'+(++serial)
      label(svg,32,y+80,name,28,ink,700)
      label(svg,32,y+109,desc,17,muted)
      box(svg,32,y+130,w*.4,4,teal)
      label(svg,32,y+157,w+' × 178 u',16,teal,600)
      section(move(svg,230,y+44),i)
      bitcell(move(svg,617-w/2,y+20),w,routing,labels)
      bitcell(add(defs,'g',{id}),w,routing,false)
      const origin=1135-w/2
      for(let j=0;j<3;j++){
        for(let k=0;k<3;k++){
          const cell=move(svg,origin+k*w/3,y+22+(j===1?2:j)*178/3,1/3)
          add(cell,'use',{href:'#'+id,transform:j===1?'scale(1 -1)':'scale(1)'})
        }
        if(labels&&routing){
          label(svg,origin-9,y+27+(j*178+(j===1?48:130))/3,'WL'+j,13,wl,700,'end')
          label(svg,origin+j*w/3+2,y+15,'BL'+j,12,bl,700)
          label(svg,origin+(j+1)*w/3-2,y+15,'BLB'+j,12,bl,700,'end')
        }
      }
      path(svg,'M32 '+(y+214)+'H1368',line)
    })
    label(svg,32,1060,'PD  Pull-down      PU  Pull-up      PG  Pass gate      Q / QB  Complementary storage nodes',16,ink,600)
    label(svg,32,1085,'u = arbitrary units. The middle array row is mirrored. Routing is symbolic. A white gap at a crossing indicates separate nets.',16,muted)
    return svg
  }
  function lab(host){
    const routing=el('input'),labels=el('input')
    function toggle(input,text){
      input.type='checkbox'
      input.checked=true
      const l=el('label')
      l.append(input,el('span',text))
      return l
    }
    const v=viewer('silico-sram',()=>sram(routing.checked,labels.checked),toggle(routing,'Routing'),toggle(labels,'Labels'))
    routing.onchange=labels.onchange=v.refresh
    host.append(el('p','Explore a 6T SRAM example here. For your own design, open a saved Assistant report or a build in Layout and choose Design sheet.'),v.node,
      anchor('Comparison format inspired by @Dr_happymouse ↗','https://x.com/Dr_happymouse/status/2132055363667317039'))
  }

  // Intersect a horizontal scanline with each polygon. Half-open edges count
  // a shared vertex just once, including for concave polygon boundaries.
  function intervals(poly,y){
    const hits=[]
    for(let i=0,j=poly.length-2;i<poly.length;j=i,i+=2){
      const a=poly[j+1],b=poly[i+1]
      if((a>y)!==(b>y))hits.push(poly[j]+(y-a)*(poly[i]-poly[j])/(b-a))
    }
    return hits.sort((a,b)=>a-b)
  }
  const layerOrder=['N-well','Tap','Diffusion','Poly','Licon','LI','Mcon','M1','Via 1','M2','Via 2','M3','Via 3','M4','Via 4','M5','Waveguide','PinRec','DevRec','Outline']
  const colors=['#bbc9df','#aab14c','#24ad98','#dc6143','#633853','#7354b8','#875119','#267bc6','#db9811','#138264','#b94884','#5652cb','#862735','#ba8734','#206745','#7f408c','#376ecc','#009e86','#aab8ca','#798eab']
  const unit=v=>Number(v.toFixed(3))
  function geometrySheet(task,builds,fx,fy){
    const names=new Set(builds.flatMap(b=>Object.keys(b.data.layers)))
    const layers=[...layerOrder.filter(k=>names.has(k)),...[...names].filter(k=>!layerOrder.includes(k)).sort()]
    const keys=layers.map((k,i)=>[k,colors[layerOrder.indexOf(k)]||['#536282','#9c5987','#c78947','#547b81'][i%4]])
    const h=Math.max(356,110+layers.length*17)
    const svg=sheet((titles[task]||task)+'   /   Layout','GDS preview polygons   ·   Common scale within columns. The horizontal cut shows coverage by layer, with symbolic vertical spacing.',1)
    const top=legend(svg,keys,115)
    const height=top+44+h*builds.length+48
    svg.setAttribute('height',height)
    svg.setAttribute('viewBox','0 0 '+width+' '+height)
    headings(svg,top,[[32,'Build'],[315,'Full layout'],[642,'Detail   /   4×'],[1018,'Layer coverage at cut']])
    const dims=builds.map(({data:{bounds:[x,y,r,t]}})=>[r-x,t-y])
    const scale=292/Math.max(...dims.flat()),defs=add(svg,'defs')
    builds.forEach(({id,data},i)=>{
      const [x0,y0]=data.bounds,[w,h0]=dims[i]
      const g=move(svg,0,top+44+i*h),cy=h/2
      const x=x0+w*fx,y=y0+h0*fy,ref='layout-'+(++serial)
      const shapes=add(defs,'g',{id:ref})
      const pitch=Math.min(33,(h-80)/layers.length)
      for(const [j,[k,color]] of keys.entries()){
        const polys=data.layers[k]||[],yy=cy+(layers.length/2-1-j)*pitch
        label(g,1070,yy+pitch*.68,k,14,muted,600,'end')
        box(g,1080,yy,292,pitch*.78,'#f3f5fa')
        if(!polys.length)continue
        const outline=k==='DevRec'||k==='Outline'||k.includes('/')
        add(shapes,'path',{d:polys.map(p=>'M'+p.join(' ')+'Z').join(''),fill:outline?'none':color,opacity:.76,
          stroke:outline||k==='Waveguide'?color:'none','stroke-width':outline?0.45/scale:0.35/scale})
        for(const poly of polys){
          const xs=intervals(poly,y)
          for(let t=0;t+1<xs.length;t+=2)
            box(g,1226+(xs[t]-x0-w/2)*scale,yy,(xs[t+1]-xs[t])*scale,pitch*.78,color)
        }
      }
      label(g,32,cy-68,i?'Comparison':'Selected',22,ink,700)
      label(g,32,cy-36,id,14,muted)
      label(g,32,cy+8,unit(w)+' × '+unit(h0)+' µm',20,brand,700)
      label(g,32,cy+43,'Cut at y = '+unit(y)+' µm',16,muted)
      label(g,32,cy+69,'Detail x = '+unit(x)+' µm',16,muted)
      for(const [center,zoom,cx,cut] of [[361,1,x0+w/2,y0+h0/2],[717,4,x,y]]){
        const pane=add(g,'svg',{x:center-146,y:cy-146,width:292,height:292,overflow:'hidden'})
        box(pane,0,0,292,292,'#f5f7fb')
        const s=scale*zoom
        add(pane,'use',{href:'#'+ref,transform:'translate('+(146-cx*s)+' '+(146+cut*s)+') scale('+s+' '+(-s)+')'})
        const yy=146+(cut-y)*s
        path(pane,'M0 '+yy+'H292','#b51650',1.8,{'stroke-dasharray':'7 4'})
        if(zoom===1)box(pane,146+(x-cx)*s-36.5,yy-36.5,73,73,'none',{stroke:ink,'stroke-width':1.7})
        label(g,center,cy+169,unit(292/s)+' µm across',15,muted,500,'middle')
      }
      label(g,1226,cy+pitch*layers.length/2+23,unit(292/scale)+' µm across',15,muted,500,'middle')
      path(g,'M32 '+h+'H1368',line)
    })
    label(svg,32,height-16,'Dashed line = horizontal cut. Frame = detail window. Annotation layers are included. This view does not establish process thickness or DRC / LVS status.',16,muted)
    return svg
  }
  function layout(scope,b,data,others){
    const builds=[{id:b.id,data}],compare=el('select')
    compare.ariaLabel='Compare build'
    compare.add(new Option('Single build',''))
    for(const o of others)compare.add(new Option('Compare '+o.id,o.id))
    compare.disabled=!others.length
    const ranges=['Detail X','Cut Y'].map(name=>{
      const input=el('input'),l=el('label',name)
      input.type='range'
      input.min=0
      input.max=1000
      input.value=name==='Cut Y'&&scope.task==='ota'?155:500
      l.append(input)
      return {input,l}
    })
    const v=viewer('silico-'+scope.task+'-'+b.id,()=>geometrySheet(scope.task,builds,...ranges.map(r=>r.input.value/1000)),compare,...ranges.map(r=>r.l))
    for(const r of ranges)r.input.onchange=v.refresh
    compare.onchange=async()=>{
      const id=compare.value
      $('error').textContent=''
      builds.splice(1)
      v.refresh()
      if(!id)return
      try{
        const data=await api('build-view',{...scope,id})
        if(compare.value!==id)return
        builds.push({id,data})
        v.refresh()
      }catch(err){
        if(compare.value!==id)return
        compare.value=''
        throw err
      }
    }
    modal('Layout sheet',v.node)
  }

  function sweep(g,result,axes){
    const {lo,hi,x0,x1}=axes
    const px=x=>956+382*(x-x0)/(x1-x0),py=y=>247-175*(y-lo)/(hi-lo)
    label(g,956,53,result.labels[1],16,ink,600)
    for(let i=0;i<5;i++){
      const v=lo+i*(hi-lo)/4
      path(g,'M956 '+py(v)+'H1338',line)
      label(g,945,py(v)+5,Number(v.toPrecision(6)),15,muted,500,'end')
    }
    for(let i=0;i<5;i++){
      const v=x0+i*(x1-x0)/4
      label(g,px(v),269,Number(v.toPrecision(4)),15,muted,500,'middle')
    }
    label(g,1147,294,result.labels[0],16,ink,600,'middle')
    if(result.waves){
      const y=py(result.values.target)
      path(g,'M956 '+y+'H1338','#b84b22',2,{'stroke-dasharray':'6 5'})
      label(g,1338,53,'Target  '+result.values.target+' GHz',16,'#a44021',600,'end')
    }
    path(g,'M'+result.rows.map(([x,y])=>px(x)+' '+py(y)).join('L'),brand,3)
    if(result.rows.length<=20)for(const [x,y] of result.rows)add(g,'circle',{cx:px(x),cy:py(y),r:5,fill:brand,stroke:'white'})
  }
  function reportSheet(report){
    const results=report.options.map(o=>o.result).filter(r=>r?.rows?.length)
    const values=results.flatMap(r=>r.rows.map(row=>row[1]))
    for(const r of results)if(r.waves)values.push(r.values.target)
    const xs=results.flatMap(r=>r.rows.map(row=>row[0]))
    const min=Math.min(...values),max=Math.max(...values),pad=(max-min)*.09||.01
    const axes={lo:min-pad,hi:max+pad,x0:Math.min(...xs),x1:Math.max(...xs)}
    const labels=Object.fromEntries((state.assistant_params?.[report.bench]||[]).map(([k,l])=>[k,l]))
    const height=182+report.options.length*350
    const svg=sheet(benchName(report.bench)+'   /   Options','Saved report   ·   '+report.id+'   /   '+report.stage,height)
    headings(svg,100,[[32,'Option and inputs'],[350,drawn(report)?'Circuit or proposed stages':'Proposed stages'],[895,results.length?'Response   /   shared axes':'Evaluation']])
    report.options.forEach((opt,i)=>{
      const g=move(svg,0,140+350*i),r=opt.result
      label(g,32,47,optionLetter(i)+'   /   '+short(opt.name.replace(/^[AB]\s*[·:–—-]\s*/i,''),22),20,ink,700)
      const [status]=designOutcome(report,opt)
      label(g,32,79,short(status,31),16,muted,600)
      const entries=Object.entries(opt.values)
      entries.slice(0,7).forEach(([k,v],j)=>{
        label(g,32,119+28*j,short(labels[k]||k,21),16,muted)
        label(g,302,119+28*j,v,16,brand,700,'end')
      })
      if(entries.length>7)label(g,32,321,'+'+(entries.length-7)+' inputs in report',15,muted)
      if(drawn(report)&&entries.length){
        const {svg:drawing}=report.bench==='vco'?vcoDrawing(opt.values):rfDrawing(report.bench,fullValues(report.bench,opt.values))
        box(g,346,26,495,296,'#152339',{rx:10})
        for(const [k,v] of Object.entries({x:346,y:35,width:495,height:278,'font-size':19}))drawing.setAttribute(k,v)
        g.append(drawing)
      }else{
        const blocks=opt.blocks||[]
        if(!blocks.length)label(g,350,120,'No proposed stages',17,muted)
        blocks.slice(0,6).forEach((name,j)=>{
          const y=32+j*49
          if(j)path(g,'M367 '+(y-14)+'v14',brand,2)
          box(g,347,y,482,36,'#eff2fc',{rx:6})
          label(g,362,y+24,j+1,17,brand,700)
          label(g,395,y+24,short(name,43),17,ink,600)
        })
      }
      if(r?.rows?.length){
        sweep(g,r,axes)
        label(g,1147,322,r.waves&&r.estimate!=null?'Interpolated control ≈ '+r.estimate.toFixed(4)+' V   ·   '+r.model:r.model,15,muted,500,'middle')
      }else{
        const readings=Object.entries(opt.test?.readings||{}).filter(([,v])=>Number.isFinite(v))
        label(g,895,49,readings.length?'Recorded measurements':status,20,ink,700)
        readings.slice(0,7).forEach(([k,v],j)=>{
          label(g,895,90+j*32,short(k,32),17,muted)
          label(g,1352,90+j*32,Number(v.toPrecision(6)),17,brand,600,'end')
        })
        if(!readings.length)label(g,895,87,'No measurements available',17,muted)
        if(readings.length>7)label(g,895,320,'+'+(readings.length-7)+' measurements in report',16,muted)
      }
      path(g,'M32 350H1368',line)
    })
    label(svg,32,height-15,'Only saved results are shown. Proposed stages describe intent. Circuit diagrams do not establish physical layout or fabrication readiness.',16,muted)
    return svg
  }
  function assistant(report){
    modal('Compare design options',viewer('silico-'+report.id,()=>reportSheet(report)).node)
  }
  return {lab,assistant,layout,sram,intervals,geometrySheet,reportSheet}
})()
