// From one sentence to a system plan. Studio works every number out on this computer, and this page only shows it.
const planSteps=(low,high,count)=>{
  const raw=(high-low)/count,ten=10**Math.floor(Math.log10(raw)),step=[1,2,5,10].find(k=>k*ten>=raw)*ten
  return Array.from({length:Math.floor(high/step)-Math.ceil(low/step)+1},(_,i)=>(Math.ceil(low/step)+i)*step)
}
const planNumber=v=>String(Number(v.toPrecision(3))).replace('-','−')
const planAmount=(v,unit)=>planNumber(v)+(unit?' '+unit:'')
const planBound=r=>(r.kind==='min'?'≥ ':'≤ ')+planAmount(r.limit,r.unit)
// What stands behind a block: a tested design, a design still open, or no local test at all.
function planState(block){
  if(block.source)return {key:'tested',text:block.source.example?'Tested · verified example':'Tested · this project'}
  if(block.design)return {key:'open',text:'Design open'}
  return block.bench?{key:'ready',text:'Ready to design'}:{key:'missing',text:'No local test yet'}
}
// The road from the request to a chip, with only what is true today marked as done.
function planRoad(view){
  const tested=view.blocks.filter(b=>b.source).length,all=view.blocks.length,ran=view.test&&!view.stale
  return [
    {label:'Request',state:'done',note:'Understood as a motion radar'},
    {label:'Specs',state:'done',note:'Numbers you can change below'},
    {label:'Blocks',state:'done',note:all+' blocks with limits'},
    {label:'Transistors',state:tested===all?'done':'now',note:tested+' of '+all+' blocks tested with transistors'},
    {label:'Full test',state:ran?'done':'next',note:ran?'Run with simulated people':view.stale?'Numbers changed, run it again':'Not run yet'},
    {label:'Layout',state:'missing',note:'Silicø does not draw RF layouts yet'},
    {label:'Fabrication',state:'missing',note:'Needs the layout first'}]
}
function planVerdict(result,error){
  const share=result.pulse_right/result.people
  return {tone:share>=.9?'ok':share>=.5?'':'caution',text:'Heart rate right within '+planNumber(error)+' beats per minute for '+result.pulse_right+' of '+result.people+' simulated people'}
}
// Whether better electronics would help: the same people with a receiver that adds nothing.
function planCause(test){
  const gap=test.ideal.pulse_right-test.used.pulse_right,missed=test.ideal.people-test.ideal.pulse_right
  if(gap>=5)return 'A perfect receiver would get '+test.ideal.pulse_right+' right, so the blocks cost '+gap+' people. Improve the block with the largest share of the noise.'
  return missed?'A perfect receiver would get '+test.ideal.pulse_right+' right with the same people, so better blocks would change little.':'A perfect receiver would also get every one right.'
}
// A name of more than 20 letters takes two lines, so it stays inside its box in either language.
function nameLines(name){
  const at=name.length>20?name.lastIndexOf(' ',Math.ceil(name.length/2)+2):-1
  return at>0?[name.slice(0,at),name.slice(at+1)]:[name]
}
function planPicture(view,open){
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg')
  const tag=(type,attrs,text)=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text)node.textContent=text
    svg.append(node)
    return node
  }
  svg.setAttribute('viewBox','0 0 980 250')
  svg.setAttribute('role','img')
  svg.setAttribute('aria-label','The blocks of the radar: one path sends the carrier and one path receives the echo')
  const wire=d=>tag('path',{d,class:'planWire'})
  wire('M60 60H140');wire('M300 60H350');wire('M510 60H560');wire('M720 60H770')
  wire('M430 185V95');wire('M350 185H300');wire('M140 185H60');wire('M850 95V142')
  const part=(key,x,y)=>{
    const block=view.blocks.find(b=>b.key===key),now=planState(block)
    const box=tag('g',{class:'planPart',tabindex:0,role:'button','data-state':now.key,'aria-label':block.name+' · '+now.text})
    const put=(type,attrs,text)=>{
      const node=document.createElementNS(ns,type)
      for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
      if(text)node.textContent=text
      box.append(node)
    }
    put('rect',{x,y,width:160,height:70,rx:9})
    const lines=nameLines(say(block.name)),high=lines.length>1?24:32
    lines.forEach((line,i)=>put('text',{x:x+80,y:y+high+i*16,'text-anchor':'middle',class:'planName','data-keep':''},line))
    put('text',{x:x+80,y:y+(lines.length>1?58:52),'text-anchor':'middle',class:'planNote'},now.text.split(' · ')[0])
    box.onclick=()=>open(key)
    box.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open(key)}}
  }
  part('lna',140,25);part('mixer',350,25);part('baseband',560,25);part('adc',770,25)
  part('vco',350,150);part('pa',140,150)
  tag('path',{d:'M60 60V30M45 18L60 34L75 18M60 185V155M45 143L60 159L75 143',class:'planWire'})
  tag('text',{x:24,y:84,class:'planNote'},'Echo in')
  tag('text',{x:24,y:209,class:'planNote'},'Carrier out')
  tag('text',{x:438,y:128,class:'planNote'},'Same carrier')
  tag('text',{x:850,y:160,'text-anchor':'middle',class:'planNote'},'Heart and breathing rate')
  return svg
}
function planLines({x,lines,marks=[],unit,label}){
  const ns='http://www.w3.org/2000/svg',W=560,H=290,left=44,right=10,top=14,base=256
  const svg=document.createElementNS(ns,'svg')
  const tag=(type,attrs,text)=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text)node.textContent=text
    svg.append(node)
    return node
  }
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`)
  svg.setAttribute('role','img')
  svg.setAttribute('aria-label',label)
  const all=lines.flatMap(l=>l.y),low=Math.min(0,...all),high=Math.max(...all)*1.05
  const px=v=>left+(v-x[0])/(x.at(-1)-x[0])*(W-left-right),py=v=>base-(v-low)/(high-low)*(base-top)
  for(const v of planSteps(low,high,4))tag('line',{x1:left,x2:W-right,y1:py(v),y2:py(v),stroke:'#e6e9f4'}),tag('text',{x:left-6,y:py(v)+4,'text-anchor':'end',class:'planTick'},planNumber(v))
  for(const v of planSteps(x[0],x.at(-1),7))tag('text',{x:px(v),y:base+17,'text-anchor':'middle',class:'planTick'},planNumber(v))
  tag('text',{x:W-right,y:H-2,'text-anchor':'end',class:'planTick'},unit)
  for(const m of marks){
    tag('line',{x1:px(m.at),x2:px(m.at),y1:top,y2:base,stroke:m.color,'stroke-dasharray':'4 3'})
    tag('text',{x:px(m.at)+5,y:top+(m.row||0)*14+8,class:'planTick'},m.text)
  }
  for(const l of lines)tag('path',{d:l.y.map((v,i)=>(i?'L':'M')+px(x[i]).toFixed(1)+' '+py(v).toFixed(1)).join(''),fill:'none',stroke:l.color,'stroke-width':2,'stroke-linejoin':'round'})
  return svg
}
// Each person as one point: the true rate across, the rate the radar read upward.
function planScatter(rows,error,[low,high]=[40,140]){
  const ns='http://www.w3.org/2000/svg',W=300,H=270,left=40,base=232
  const svg=document.createElementNS(ns,'svg')
  const tag=(type,attrs,text)=>{
    const node=document.createElementNS(ns,type)
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
    if(text)node.textContent=text
    return node
  }
  const px=v=>left+(v-low)/(high-low)*(W-left-10),py=v=>base-(Math.min(high,Math.max(low,v))-low)/(high-low)*(base-10)
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`)
  svg.setAttribute('role','img')
  svg.setAttribute('aria-label','Heart rate read by the radar against the true heart rate of '+rows.length+' simulated people')
  for(let v=low;v<=high;v+=20)svg.append(tag('line',{x1:left,x2:W-10,y1:py(v),y2:py(v),stroke:'#e6e9f4'}),
    tag('text',{x:left-6,y:py(v)+4,'text-anchor':'end',class:'planTick'},String(v)),tag('text',{x:px(v),y:base+16,'text-anchor':'middle',class:'planTick'},String(v)))
  svg.append(tag('path',{d:`M${px(low)} ${py(low+error)}L${px(high-error)} ${py(high)}L${px(high)} ${py(high)}L${px(high)} ${py(high-error)}L${px(low+error)} ${py(low)}L${px(low)} ${py(low)}Z`,fill:'#dfeee9'}))
  for(const r of rows){
    if(r.pulse_read==null)continue
    const right=Math.abs(r.pulse-r.pulse_read)<=error
    const dot=tag(right?'circle':'path',right?{cx:px(r.pulse),cy:py(r.pulse_read),r:3.6,fill:'#257de0',stroke:'#fff'}:{d:`M${px(r.pulse)-4} ${py(r.pulse_read)-4}l8 8m0 -8l-8 8`,stroke:'#c2410c','stroke-width':2})
    dot.append(tag('title',{},'True '+r.pulse.toFixed(0)+', read '+r.pulse_read.toFixed(0)+', breathing '+r.breath.toFixed(0)+' per minute'))
    svg.append(dot)
  }
  svg.append(tag('text',{x:W-10,y:H-4,'text-anchor':'end',class:'planTick'},'True heart rate, beats per minute'),tag('text',{x:left,y:8,class:'planTick'},'Read by the radar'))
  return svg
}
// Where the numbers of a saved test came from. The test keeps its own list, so a later change of the plan cannot rewrite it.
function planOrigin(view,test){
  const own=[],part=[],rest=[]
  for(const b of view.blocks){
    const from=Object.values(test.sources?.[b.key]||{}).map(s=>s.from),measured=from.filter(f=>f!=='limit').length
    ;(!measured?rest:measured===from.length?own:part).push(b.name)
  }
  // Tests saved by earlier versions did not keep it: say nothing about them instead of guessing.
  return test.sources?{own,part,rest}:{own:[],part:[],rest:[]}
}
function planTest(view){
  // The result belongs to the limit it was tested with, also after that limit changes.
  const host=group('planResult'),test=view.test,error=test.bpm_error??view.specs.find(s=>s.key==='bpm_error').value,verdict=planVerdict(test.used,error)
  const {own,part,rest}=planOrigin(view,test)
  host.append(el('p',verdict.text,'verdict'+(verdict.tone?' '+verdict.tone:'')),...(test.when?[el('small','Tested on '+reportDate(test.when))]:[]),...(test.who==='infant'?[el('small','The simulated people were babies at rest.')]:[]))
  if(view.stale)host.append(el('p',test.ghz&&test.ghz!==view.specs.find(s=>s.key==='ghz').value?'These results are from the plan at '+planAmount(test.ghz,'GHz')+'. Run the test again.':'These results are from earlier numbers. Run the test again.','caution'))
  host.append(el('p','Breathing rate right within 2 per minute for '+test.used.breath_right+' of '+test.used.people+'.'),el('p',planCause(test)),...(test.used.lost?[el('p','The radar lost '+test.used.lost+' people: their signal was smaller than one step of the converter.','caution')]:[]),
    el('p','With every block just at its limit: '+test.limits.pulse_right+' of '+test.limits.people+'.'))
  // The plan may use another version by now. The result belongs to the ones it was tested with.
  const versions=view.blocks.map(b=>[b,Object.values(test.sources?.[b.key]||{}).find(s=>s.version||s.from&&s.from!=='limit')]).filter(([,s])=>s)
  if(versions.length)host.append(el('h4','Versions in this test'),...versions.map(([b,s])=>group('planRow',el('span',b.name),s.version?planVersion(b,s.version):el('small',s.from==='example'?'Verified example of Silicø':s.option==='model'?'The circuit that a model changed':'Verified build'))))
  const shown=test.used.example,person=test.used.rows[shown?.person||0]
  const figure=(title,note,svg)=>group('planFigure',el('h4',title),el('small',note),svg)
  if(shown)host.append(group('planFigures',
    figure('Chest motion of the first person','Displacement that the radar measured, in millimetres',planLines({x:shown.seconds,lines:[{y:shown.chest_mm,color:'#257de0'}],unit:'seconds',label:'Chest motion over twenty seconds'})),
    figure('Rhythms in that signal','Spectrum of the chest speed, largest heart line = 1',planLines({x:shown.per_minute,lines:[{y:shown.fast,color:'#257de0'}],unit:'per minute',label:'Strength of each rhythm',
      marks:[{at:person.breath,text:'breathing '+person.breath.toFixed(0),color:'#00755e'},{at:person.pulse,text:'heart '+person.pulse.toFixed(0),color:'#c2410c',row:1}]})),
    figure('Every person',say('In the green band the error is at most')+' '+planNumber(error)+' '+say('beats per minute. A cross is a miss.'),planScatter(test.used.rows,error,test.who==='infant'?[80,180]:undefined))))
  host.append(el('small',[own.length?'Measured on transistors: '+own.join(', ')+'.':'',part.length?'Measured in part, the rest at its limit: '+part.join(', ')+'.':'',rest.length?'Taken at their limit, not measured: '+rest.join(', ')+'.':''].filter(Boolean).join(' ')),
    el('small','The people sit still and alone. Their breathing and heartbeat follow published shapes with a natural irregularity. This is a design check, not a medical validation.'))
  return host
}
// After a full test: the one step that tells more than another run of the same test.
function planNext(view){
  const now=view.specs.find(s=>s.key==='ghz').value
  // When a receiver that adds nothing still misses one person in ten, the misses come from the person and not from a block.
  const ideal=view.test?.ideal,spec=key=>view.specs.find(s=>s.key===key)?.value
  if(ideal&&(ideal.people-ideal.pulse_right)*10>=ideal.people&&spec('lung_mm')&&spec('heart_mm'))
    return {text:'A perfect receiver still misses '+(ideal.people-ideal.pulse_right)+' of '+ideal.people+' people, so no block can fix that. Breathing moves the chest '+planNumber(spec('lung_mm')/spec('heart_mm'))+' times more than the heart, and its lines at multiples of the breathing rate fall near the heart rate. Check the two chest motions in Specs or allow a larger heart rate error, then run the test again. The blocks can be designed after.'}
  const ready=view.blocks.find(b=>b.bench&&!b.source)
  if(ready)return {key:ready.key,text:'This block has a transistor test here and the result still takes it at its limit. Design it next, then run the full test again: '+say(ready.name)+'.'}
  const here=view.bands.find(b=>b.ghz===now)?.tests?.length||0
  const most=Math.max(...view.bands.map(b=>b.tests?.length||0)),better=view.bands.filter(b=>(b.tests?.length||0)===most).map(b=>planAmount(b.ghz,'GHz'))
  if(most>here)return {text:'Every block with a test at this frequency is designed. If you may choose the frequency, more blocks have a transistor test at '+better.join(' · ')+': '+most+' there, '+here+' here.'}
  if(view.blocks.every(b=>b.source))return {text:'Every block of this plan is measured on transistors. What their tests leave out is listed below, under What is still missing.'}
  return {text:'Every block with a test at this frequency is designed. The other blocks stay at their limits until Silicø has a test for them.'}
}
// The save on its way of each project, if any.
const planSaves={}
async function planPanel(c){
  const stamp=revision,home=project
  let view
  await planSaves[home]
  if(stamp!==revision)return
  try{view=await api('plan-read')}
  catch(error){if(stamp===revision)c.append(el('p',error.message,'caution'));return}
  if(stamp!==revision)return
  if(!view)return c.append(el('p','This project has no system plan. Describe a radar that reads breathing or heartbeat on the start page to make one.'))
  let unsaved=()=>false
  const draw=next=>{
    view=next
    const host=group('planPage'),road=el('ol','','planRoad')
    for(const s of planRoad(view)){
      const item=el('li')
      item.dataset.state=s.state
      item.append(el('b',s.label),el('small',s.note))
      road.append(item)
    }
    const goal=el('blockquote',view.goal)
    goal.dataset.keep=''
    host.append(goal,road)

    const specs=group('planSpecs'),note=el('p','','caution')
    note.setAttribute('role','alert')
    const hold=on=>{for(const b of host.querySelectorAll('.planBlocks button,.planTest button'))b.disabled=on}
    const typed=()=>JSON.stringify(Object.fromEntries(fields.map(([k,f])=>[k,f.value===''?null:Number(f.value)])))
    let kept=JSON.stringify(Object.fromEntries(view.specs.map(s=>[s.key,s.value]))),saving=false,again=false
    // One save at a time. A number changed while one is on its way is saved after it, so the last one typed always wins.
    const settle=async()=>{
      if(saving){again=true;return}
      const asked=typed()
      if(asked===kept){
        // Typed back to what is saved: nothing to save, and the buttons work again.
        note.textContent=''
        for(const [,f] of fields)f.removeAttribute('aria-invalid')
        return hold(false)
      }
      saving=true;again=false
      hold(true)
      let next
      try{next=await api('plan-save',{project:home,specs:JSON.parse(asked)});kept=asked}
      catch(error){
        note.textContent=error.message
        for(const [,f] of fields)f.setAttribute('aria-invalid',String(!f.checkValidity()||f.value===''))
      }
      saving=false
      // The last number is saved also when the page was left meanwhile.
      if(typed()!==asked)return again?settle():undefined
      if(stamp===revision&&next)draw(next)
    }
    // A plan opened again waits for these saves, so it never shows the numbers before them.
    const keep=()=>{
      // The save already on its way also sends this number, so it is still the one to wait for.
      const busy=saving,done=settle()
      if(!busy)planSaves[home]=done
    }
    // What was typed here and is not saved yet.
    unsaved=()=>saving||typed()!==kept
    const fields=view.specs.map(s=>{
      const field=el('input'),label=el('label')
      label.append(el('span',s.label),...(s.unit?[el('span',' ('+s.unit+')')]:[]))
      field.type='number';field.step='any';field.min=s.low;field.max=s.high;field.value=s.value
      field.id=label.htmlFor='plan-'+s.key
      // While a number is being typed, saved or is not valid, nothing may run with the numbers before it.
      field.oninput=()=>hold(saving||typed()!==kept)
      field.onblur=field.onchange=keep
      specs.append(group('planSpec',label,field,el('small',s.grown?'Starting value measured on adults. Check it for a baby.':s.refused!=null?'You asked for '+planAmount(s.refused,s.unit)+'. This plan works from '+planNumber(s.low)+' to '+planNumber(s.high)+'.':s.unsure?'Read from your request as this motion. Check it.':s.said?'From your request':s.value===s.start?'Starting value: '+s.why:'Changed by you')))
      return [s.key,field]
    })
    // Who is measured sets the rates of the simulated people and where the test looks for them.
    const whoLabel=el('label','Who is measured'),who=el('select'),person=view.persons.find(p=>p.key===view.who)
    for(const p of view.persons){
      const o=el('option',p.key==='infant'?'A baby at rest':'An adult at rest')
      o.value=p.key
      who.append(o)
    }
    who.value=view.who
    who.id=whoLabel.htmlFor='plan-who'
    who.onchange=async()=>{
      who.disabled=true
      hold(true)
      await planSaves[home]
      try{
        const next=await api('plan-who',{project:home,who:who.value})
        if(stamp===revision)draw(next)
      }catch(error){
        note.textContent=error.message
        who.disabled=false
        hold(false)
      }
    }
    const rest=person.breath[0]+' to '+person.breath[1]+' breaths and '+person.pulse[0]+' to '+person.pulse[1]+' beats per minute'
    specs.append(group('planSpec',whoLabel,who,el('small',(view.who_said?'From your request · ':'')+rest)))
    host.append(el('h3','Specs'),el('p','What the request says is kept. Everything else starts from a usual value that you can change.'),...(view.ignored.length?[el('p','In your request and not used, because this plan has no number for it: '+view.ignored.join(', ')+'.','caution')]:[]),specs,note)

    const table=el('table','','planBands'),head=el('tr')
    for(const t of ['Frequency','Echo at the antenna','Heartbeat turns the phase by','Heartbeat above the noise','Transistor tests here'])head.append(el('th',t))
    table.append(head)
    const now=view.specs.find(s=>s.key==='ghz').value
    for(const b of view.bands){
      const line=el('tr','',b.ghz===now?'active':'')
      line.append(el('td',planAmount(b.ghz,'GHz')),el('td',planAmount(b.echo_dbm,'dBm')),el('td','± '+planNumber(b.heart_deg)+'°'),el('td',planAmount(b.margin_db,'dB')),el('td',b.tests?.map(k=>k==='mixer'?'Mixer':k.toUpperCase()).join(' · ')||'None yet'))
      table.append(line)
    }
    const why=view.bands.find(b=>b.ghz===now)
    host.append(el('h3','Frequency'),el('p',why.tested?'A higher frequency turns the phase more and returns a weaker echo. With the same antenna gain the two cancel out, so the margin barely moves. The table lists the transistor tests installed for each frequency.':'A higher frequency turns the phase more and returns a weaker echo. With the same antenna gain the two cancel out, so the margin barely moves. Silicø has no transistor tests at this frequency, so every block below is taken at its limit. Change the frequency to 5.8 or 10 GHz to use tested blocks.'),group('planScroll',table))
    if(view.working){
      const how=el('details','','planWorking'),sums=el('dl')
      for(const w of view.working){
        const line=el('dd',decimals(w.line))
        line.dataset.keep=''
        sums.append(el('dt',w.name),line)
      }
      how.append(el('summary','How these numbers are worked out'),el('p','Every block at its limit, at '+planAmount(now,'GHz')+'. The motion d is peak to peak, so the phase swings half of it to each side.'),sums,
        ...view.sources_read.map(r=>{const p=el('p',''),source=el('cite',r.line);source.dataset.keep='';p.append(el('b',r.name),el('br'),source);return p}))
      host.append(how)
    }

    const cards=group('planBlocks'),open=key=>{
      const card=cards.children[view.blocks.findIndex(b=>b.key===key)]
      card.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'})
      card.classList.add('seen')
      setTimeout(()=>card.classList.remove('seen'),1200)
    }
    for(const b of view.blocks){
      const state=planState(b),card=group('planBlock',group('measureName',el('strong',b.name),el('small',state.text)),el('p',b.role))
      card.dataset.state=state.key
      for(const r of b.rows)card.append(group('planRow',hinted(r.label),el('small',planBound(r)+(r.test_limit!=null?' · '+say('its test asks for')+' '+planBound({...r,limit:r.test_limit}):'')),el('b',r.measured==null?'not measured':planAmount(r.measured,r.unit),r.met===false?'caution':'')))
      if(b.source?.version)card.append(group('planRow',el('span','Version used'),planVersion(b)))
      else if(b.source?.changed)card.append(group('planRow',el('span','Version used'),el('small','The circuit that a model changed')))
      if(b.tunes)card.append(group('planRow',el('span','Tuning range'),el('small','must hold '+planAmount(now,'GHz')),el('b',b.tunes.map(v=>v.toFixed(2)).join('–')+' GHz')))
      if(!b.bench&&!b.source&&!b.design)card.append(el('small','Silicø has no test for it at this frequency. The button adds a design for ideas only.'))
      const exists=!b.other_ghz&&(state.key==='tested'&&!b.source.example&&b.source.block||b.design&&planHas(b.design)&&b.design)
      if(b.other_ghz&&planHas(b.design))card.append(group('planRow',el('span','The design you started is for '+planAmount(b.other_ghz,'GHz')),button('Open it',()=>openBlock(b.design),'link')))
      card.append(group('planOffer'),button(exists?'Open design':b.other_ghz?'Start one for '+planAmount(now,'GHz'):b.bench?'Design this block':'Sketch this block',async()=>{
        if(exists)return openBlock(exists)
        const made=await api('plan-block',{block:b.key,lang:language})
        if(stamp!==revision)return
        assistantDrafts.set(draftKey(project,'assistant',made.block,false),{prompt:made.prompt,name:designProvider(project,made.block),choice:'auto'})
        await openBlock(made.block)
      }))
      cards.append(card)
    }
    // A block that has no version here may be finished in another project.
    if(view.blocks.some(b=>b.bench&&(!b.source||b.source.example)))api('plan-elsewhere').then(found=>{
      if(stamp!==revision||!host.isConnected)return
      for(const [i,b] of view.blocks.entries()){
        const offers=b.bench&&(!b.source||b.source.example)?(found||[]).filter(f=>f.block===b.key).slice(0,3):[]
        if(!offers.length)continue
        cards.children[i].querySelector('.planOffer').append(el('small','Already tested in another project of yours. A copy brings its results here and leaves the original where it is.'),...offers.map(f=>{
          // What is known of it: its numbers for this plan, the range of an oscillator, and what was never measured.
          const known=[...f.rows.slice(0,2).map(r=>say(r.label)+' '+planAmount(r.value,r.unit)),
            ...(f.tunes?[say('Tuning range')+' '+f.tunes.map(v=>v.toFixed(2)).join('–')+' GHz']:[]),
            ...(f.open||[]).slice(0,f.rows.length?0:1).map(label=>say(label)+' '+say('not measured'))]
          const name=el('span',[f.title,f.name,...known].join(' · '))
          name.dataset.keep=''
          return group('planRow',name,button('Use a copy',async()=>{
            const next=await api('plan-take',{block:f.block,from:f.project,id:f.id})
            state.blocks=(await api('state')).blocks
            if(stamp===revision){draw(next);sidebar()}
          }))
        }))
      }
    }).catch(()=>{})
    host.append(el('h3','Blocks and limits'),el('p','The radar sends a steady carrier and compares the echo with it, so it needs two antennas and no transmit and receive switch. Select a block to see its limits.'),
      el('small','Slide the drawing sideways to see all of it.','slideHint'),group('planScroll planDrawing',planPicture(view,open)),cards)

    const result=group('planTest')
    const run=button('Test with 100 simulated people',async()=>{
      const meter=workMeter('Testing the whole radar')
      meter.show({seconds:0,typical:5})
      result.replaceChildren(group('workCard',meter))
      try{
        await api('plan-run',{digest:view.digest})
        // A number changed while the test ran is saved first, and it never goes back to the one before it.
        let next,before
        do{
          before=planSaves[home]
          await before
          next=stamp===revision&&await api('plan-read')
        }while(next&&before!==planSaves[home])
        if(!next||stamp!==revision)return
        if(unsaved())return result.replaceChildren(run,planTest({...next,stale:true}))
        draw(next)
        document.querySelector('.planResult')?.scrollIntoView({block:'nearest'})
      }
      catch(error){result.replaceChildren(el('p',error.message,'caution'),run)}
    },'primary')
    result.append(run)
    if(view.test)result.append(planTest(view))
    const after=view.test&&!view.stale&&planNext(view)
    if(after)result.append(group('planNext',el('h4','What to do now'),el('p',after.text),...(after.key?[button('Show the block',()=>open(after.key))]:[])))
    host.append(el('h3','Full test'),el('p','Simulated people breathe in front of the radar. The test follows the echo through every block, with its noise, its errors and its converter, and reads the two rates from the result.'),el('p',(view.who==='infant'?'They are babies at rest: ':'They are adults at rest: ')+rest+'.'),result)
    // The blocks that a transistor test covers at some frequency and not at this one.
    const apart=view.blocks.filter(b=>['vco','pa','lna','mixer'].includes(b.key)&&!b.bench).map(b=>b.name)
    host.append(el('h3','What is still missing'),...(why.tested&&apart.length?[el('p','At this frequency some blocks have no transistor test yet, and the plan takes them at their limits:'),el('p',apart.map(say).join(', '))]:[]),el('p','The amplifier test covers the first stage of one channel, without the removal of the fixed level. The converter test covers one converter with ideal references and logic. At 5.8 and 10 GHz the mixer test covers one channel. After a test, the plan uses the loss and the upper bound on the flicker corner for both channels. The oscillator has an ideal current source. A real one will add noise. The RF blocks still need layouts.'))
    c.replaceChildren(host)
  }
  draw(view)
}
const planVersion=(b,version=b.source.version)=>{const node=el('small',decimals(storyValues(version,state.assistant_params?.[b.bench||b.key]||[])));node.dataset.keep='';return node}
const planHas=id=>state.blocks.some(b=>b.id===id)
