// Where a design stands, in plain words: the goal, what was tested, what was found, what is still open and one next step.
// Every number comes from the saved runs. Studio works it out on this computer and no model is asked.
const storyNumber=v=>String(Number(v.toPrecision(4))).replace('-','−')
// A value that rounds onto its limit gets more figures, so 1.9996 never reads as a round 2.
const storyNear=(value,...bounds)=>{
  let figures=4
  while(figures<9&&bounds.some(b=>b!=null&&b!==value&&Number(value.toPrecision(figures))===b))figures++
  return String(Number(value.toPrecision(figures))).replace('-','−')
}
// Within one percent of its limit: it passes, and little is left for anything the test does not see.
const storyTight=r=>r.state==='met'&&r.value!=null&&!['illegal_lines','decisions'].includes(r.metric)&&[r.min,r.max].some(b=>b!=null&&b!==0&&b!==r.value&&Math.abs(r.value-b)<=.01*Math.abs(b))
// The limits that simulated chips miss, with how many chips miss each one.
const storyMissed=chips=>chips.missed.map(([metric,n])=>say(storyName(metric))+' ('+n+')').join(', ')
const storyName=metric=>typeof metricLabel==='function'&&metricLabel(metric)?metricName(metric):metric
const storyLabel=label=>say(label).replace(/ \([^)]*\)$/,'')
const storyUnit=label=>label.match(/\(([^)]*)\)$/)?.[1]||''
// A space before every unit but the degree sign.
const storySpaced=unit=>unit==='°'?unit:unit?' '+unit:''
const storyBound=r=>[r.min!=null&&'≥ '+storyNumber(r.min),r.max!=null&&'≤ '+storyNumber(r.max)].filter(Boolean).join(' · ')+storySpaced(r.unit)
// The area of a transistor-level design is the sum of W × L. Its layout is larger, so the name says which one it is.
const storyLimit=r=>say(r.metric==='area_um2'&&storyName(r.metric)!=='Area'?storyName(r.metric):r.label||storyName(r.metric))+' '+storyBound({...r,unit:r.unit||(typeof metricUnit==='function'&&metricUnit(r.metric))})
// A condition of the request that the test does not hold, such as another load.
// "−40 to 85 °C": the word between two numbers is the only one to translate.
const sayRange=text=>/\d.* to .*\d/.test(text)?text.replace(' to ',' '+say('to')+' '):say(text)
const conditionNote=r=>r.key==='answer'?say('You ask for a circuit without a clock, and this one gives its result one clock after the input'):say(r.label)+': '+say('you ask for')+' '+sayRange(r.asked)+' · '+say('this test uses')+' '+sayRange(r.tested)
const storyValues=(values,params)=>params.filter(([k])=>k!=='target'&&k in values).map(([k,label])=>storyLabel(label)+' '+storyNumber(values[k])+(storyUnit(label)?' '+storyUnit(label):'')).join(' · ')
// The change of one input that should bring the range onto the target, from the two points that show its effect.
function storyAim(s,params){
  const move=s.inputs.find(i=>i.key==='cap')?.moves?.find(m=>m.metric==='centre_ghz'),cap=s.inputs.find(i=>i.key==='cap')
  if(!move||move.after===move.before)return null
  const limits=params.find(([k])=>k==='cap'),slope=(move.after-move.before)/(cap.to-cap.from)
  const value=Math.round(s.best.values.cap+(s.target-s.best.readings.centre_ghz)/slope)
  return value>=limits[3]&&value<=limits[4]&&value!==s.best.values.cap?value:null
}
function storyText(s,params){
  const open=s.limits.filter(r=>r.state==='untested'),missed=s.limits.filter(r=>r.state==='missed')
  const names=list=>list.map(r=>r.label||storyName(r.metric)).join(', ')
  const vco=s.bench==='vco',best=s.best,holds=vco&&best?.readings.margin_mhz>=0
  const title=s.state==='concept'?'Only ideas so far. Nothing was simulated.'
    :s.state==='waiting'?'No result yet.'
    :s.state==='failed'?'The test did not finish.'
    :s.state==='moved'?'The circuit, its limits or its test changed. No version was tested that way yet.'
    :s.state==='curve'?'The curves are ready to read.'
    :s.state==='reached'&&s.unlike?.length?'It meets its limits, but not in the conditions you asked for.'
    :s.state==='reached'?(vco?'It reaches '+storyNumber(s.target)+' GHz'+(s.limits.length&&!open.length?' and meets every limit.':'.'):'This design meets every limit that its test checks.')
    :s.state==='stuck'?s.remade?.leads?'The circuit that a model changed comes closest and still misses a limit.':'A wide search did not find a version that works.':holds?'It reaches '+storyNumber(s.target)+' GHz and misses a limit.':vco?'It does not reach '+storyNumber(s.target)+' GHz yet.':'It does not meet every limit yet.'
  const unlike=s.unlike||[]
  const tone=s.state==='reached'?unlike.length?'miss':'pass':s.state==='short'||s.state==='stuck'||s.state==='failed'?'miss':''
  const sub=s.state==='failed'?s.broken.error:s.state==='moved'?'The versions before the last local run used another circuit or test setup, or do not say which one, so they do not count for it.':open.length&&s.state==='reached'?'Still not tested: '+names(open)+'.':missed.length?'Still missing: '+names(missed)+'.':''

  const tested=!s.points?s.state==='moved'?[s.apart===1?'1 version with another or unknown test setup is not compared.':s.apart+' versions with another or unknown test setup are not compared.']:[]:[s.points===1?'1 version was simulated.':s.points+' different versions were simulated in '+(s.runs===1?'1 run.':s.runs+' runs.'),
    s.state==='curve'?'':vco?(s.covered?s.covered+' of '+s.points+' hold '+storyNumber(s.target)+' GHz inside their tuning range.':'None holds '+storyNumber(s.target)+' GHz inside its tuning range.')
      :s.good?s.good+' of '+s.points+' meet every limit.':'None meets every limit.',
    s.apart?(s.apart===1?'1 version with another or unknown test setup is not compared.':s.apart+' versions with another or unknown test setup are not compared.'):''].filter(Boolean)

  if(s.broken&&s.points)tested.push(s.broken.all?'The last run did not finish, so these results are from the runs before it.':'One version of the last run did not finish.')
  if(['mixer','baseband','adc'].includes(s.bench)&&s.points)tested.push(benchDesc(s.bench))
  const found=[],remade=s.remade
  if(remade?.leads&&s.points&&!s.good)tested[1]=s.state==='reached'?'None of these versions meets every limit. The circuit that a model changed afterwards does.':'None of those meets every limit.'
  if(remade?.leads)found.push((s.state==='reached'?'Best version: ':'Closest version: ')+'the circuit that the model changed. It tried '+(remade.tried===1?'1 change':remade.tried+' changes')+' and kept the one with '+(s.state==='reached'?'the numbers above, which meet every limit.':'the numbers above.'))
  else if(remade)tested.push('A model also tried '+(remade.tried===1?'1 change':remade.tried+' changes')+' to the circuit. '+(remade.kept?'None came closer to the limits than the version below.':'It kept none.'))
  if(best&&s.state!=='curve'&&!remade?.leads){
    found.push((s.state==='reached'?'Best version: ':'Closest version: ')+storyValues(best.values,params))
    if(s.bench==='mixer'&&best.readings.output!=null&&best.readings.drive!=null){
      found.push('At 1 Hz the output noise is at most '+storyNumber(best.readings.output)+' nV/√Hz in this model. Each side needs '+storyNumber(best.readings.drive)+' mA RMS of LO current.')
      if(s.good>1)found.push('Of the versions that meet both limits, this one has the lowest noise bound at 1 Hz.')
    }
    if(s.bench==='baseband'&&best.readings.noise!=null&&best.readings.power!=null){
      found.push('At 1 Hz the noise at the input is '+storyNumber(best.readings.noise)+' nV/√Hz. The stage draws '+storyNumber(best.readings.power)+' mW.')
      if(s.good>1)found.push('Of the versions that meet every limit, this one has the least noise at 1 Hz.')
    }
    if(s.bench==='adc'&&best.readings.line!=null&&best.readings.slow!=null&&best.readings.power!=null){
      found.push('A straight line misses its answers by '+storyNumber(best.readings.line)+' µV RMS. Slow noise adds '+storyNumber(best.readings.slow)+' µV RMS at the input. One converter draws '+storyNumber(best.readings.power)+' mW.')
      if(s.good>1)found.push('Of the versions that meet the limit, this one has the most useful bits.')
    }
    if(vco)found.push('It tunes from '+best.readings.low_ghz.toFixed(3)+' to '+best.readings.high_ghz.toFixed(3)+' GHz. '+(best.readings.margin_mhz>=0?'The target is '+Math.round(best.readings.margin_mhz)+' MHz inside the nearest end.':'The target is '+Math.round(-best.readings.margin_mhz)+' MHz outside.'))
    if(vco&&best.why==='noise')found.push('Several versions reach the target about equally well. This one has the lowest phase noise of those measured.')
    if(vco&&best.why==='swing')found.push('Several versions reach the target about equally well. This one swings the most, which normally lowers phase noise.')
  }
  if(best?.chips&&!remade?.leads){
    found.push(best.chips.passed+' of '+best.chips.count+' simulated chips of this version meet every limit.')
    if(best.chips.missed)found.push(say('The chips that fail miss')+': '+storyMissed(best.chips)+'.')
    if(s.cheaper)found.push('The version that the fixed test ranks first reached '+s.cheaper.passed+' of '+s.cheaper.count+': '+storyValues(s.cheaper.values,params)+'. Clearly more chips of this one pass, so this is the one to carry on with.')
    if(s.steady)found.push('Another version that passes reached '+s.steady.passed+' of '+s.steady.count+': '+storyValues(s.steady.values,params)+(s.steady.sure?'. Prefer it for a chip that you will manufacture.':'. A difference this small can be chance.'))
  }
  const effects=s.inputs.filter(i=>i.state==='seen').map(i=>{
    const unit=storyUnit(i.label),span=storyNumber(i.from)+' → '+storyNumber(i.to)+(unit?' '+unit:'')
    const limit=m=>s.limits.find(r=>r.metric===m.metric)
    const what=m=>['mixer','baseband','adc'].includes(s.bench)&&limit(m)?[limit(m).label,storyNumber(m.before)+' → '+storyNumber(m.after)+' '+limit(m).unit]:m.metric==='centre_ghz'?['Frequency',m.before.toFixed(3)+' → '+m.after.toFixed(3)+' GHz']:m.metric==='noise_dbc'?['Phase noise',m.before.toFixed(1).replace('-','−')+' → '+m.after.toFixed(1).replace('-','−')+' dBc/Hz']:m.metric==='swing_v'?['Swing',m.before.toFixed(2)+' → '+m.after.toFixed(2)+' V']:[storyName(m.metric),storyNumber(m.before)+' → '+storyNumber(m.after)+(typeof metricUnit==='function'&&metricUnit(m.metric)?' '+metricUnit(m.metric):'')]
    return {name:storyLabel(i.label),span,moves:i.moves.map(m=>[...what(m),m.little])}
  })
  const same=s.inputs.filter(i=>i.state==='fixed'&&s.points>1).map(i=>storyLabel(i.label))

  const unknown=[...unlike.map(r=>conditionNote(r)+'. '+say('The numbers do not say what happens in yours.')),...open.map(r=>vco&&s.retest?r.label+': these versions were tested before Silicø could measure it. It can now.':(r.label||storyName(r.metric))+': this test does not measure it. Another run of the same kind cannot answer it.')]
  if(vco&&s.retest&&!open.length)unknown.push('Phase noise: these versions were tested before Silicø could measure it. It can now.')
  if(vco&&best?.readings.noise_dbc!=null)unknown.push('The current source: here it is ideal and adds no noise, so a real one will make the phase noise worse.')
  if(s.bench==='mixer'&&s.points)unknown.push('The flicker bound covers the switches alone. LO noise, carrier leakage and mismatch can raise the noise near zero frequency.')
  if(s.bench==='baseband'&&s.points)unknown.push('The stage after this one, and the removal of the fixed level that leakage leaves at the mixer output: the test has neither.')
  if(s.bench==='adc'&&s.points)unknown.push('The logic, the references and the supply: here they are ideal and add no noise.')
  if(s.points&&isGates(s.bench))unknown.push('The slowest conditions: the clock period is for 25 °C and 1.80 V. A hot chip with a low supply needs a longer one.')
  if(s.alike)unknown.push('Equal transistors that differ a little: the test makes them exactly alike. Simulate 100 chips of this version to see what that does.')
  if(s.points)unknown.push(...s.unseen||[])
  if(s.points)unknown.push('The layout: the numbers come from the circuit, without the wires of a real chip.')

  // With one design in the project there is no system to put it in.
  const alone=(state.blocks?.length??0)<2
  // Fewer than 95 of 100 simulated chips pass: the fixed test alone says too much.
  const few=best?.chips?.missed&&!remade?.leads&&best.chips.passed<.95*best.chips.count
  let next
  // A design of a radar plan goes on from the changed circuit as any other does.
  if(remade?.leads&&s.state!=='reached')next={text:'The changed circuit is closer and still misses a limit. Let the model go on from that circuit.',go:'circuit',label:'Let a model change it again'}
  else if(s.broken?.all&&s.broken.again)next={text:'The same numbers failed twice. Change one of them and test again.',go:'adjust',label:'Change a number and test'}
  else if(s.state==='failed'||s.broken?.all)next={text:'Run the same numbers again. If it fails again, change them.',go:'retry',label:'Test again'}
  else if(s.plan&&vco&&s.target!==s.plan.ghz&&s.state==='reached')next={text:'The radar plan now works at '+storyNumber(s.plan.ghz)+' GHz and this design was tested at '+storyNumber(s.target)+' GHz. The plan can start a design for the new frequency.',go:'plan',label:'Go to the radar plan'}
  else if(s.state==='reached'&&!remade?.leads&&best.option==null&&!best.manual)next={text:'The best version comes from a search. Test it again to save it as a version of its own, then you can use it.',go:'adjust',set:best.values,label:'Test this version'}
  else if(s.state==='reached'&&s.retest&&best.manual)next={text:'Run this version again to measure its phase noise. It takes about a minute on this computer and asks no model.',go:'adjust',set:{target:s.target},label:'Measure the phase noise'}
  else if(s.state==='reached'&&s.retest)next={text:'Measure its phase noise next to a version with another tail current. It takes about a minute on this computer and asks no model.',go:'adjust',set:s.retest,label:'Measure the phase noise'}
  else if(s.state==='reached'&&s.plan&&!s.plan.usable)next={text:'This block has done what its test can check. The radar plan now works at '+storyNumber(s.plan.ghz)+' GHz, where this test says nothing, so the plan takes the block at its limits.',go:'plan',label:'Go to the radar plan'}
  else if(s.state==='reached')next=s.plan?{text:'This block has done what its test can check, so you can stop here. Go to the radar plan and test the whole system with it.',go:'plan',label:'Go to the radar plan'}
    :s.built?.same&&s.built.state!=='building'?s.built.state==='failed'?{text:'The layout of this version was built and did not pass its checks. Its page says what failed and what to change.',go:'built',label:'See what failed'}
      :isRF(s.bench)?{text:'This version was checked again and its files are ready: the circuit, the curves and the frequency files. RF designs have no layout step here yet.',go:'built',label:'See the files'}
      :{text:'The layout of this version is built and passed its checks. Its page has the drawing, the numbers with wires and the files to download.',go:'built',label:'See the layout'}
    :s.built?.state==='building'?{text:'The layout is being built now.',go:'built',label:'Watch the layout'}
    :state.layouts?.includes(s.bench)&&isRF(s.bench)?{text:'This version has done what its test can check. The next step checks it once more, draws its curves and writes its files. RF designs have no layout step here yet. It all runs on this computer and asks no model.',go:'layout',label:'Check and export'}
    :state.layouts?.includes(s.bench)?{text:'This version has done what its test can check. The next step is its layout, with the wires of a real chip. Studio saves the version as a checkpoint first. It all runs on this computer and asks no model.',go:'layout',label:'Go to the layout'}
    :s.alike&&best.option!=null&&!best.manual&&!remade?.leads?{text:'This version meets every limit with transistors that are exactly alike. In a real chip they differ a little. Simulate 100 chips to see how many still pass. It runs on this computer and asks no model.',go:'chips',label:'Go to the chips'}
    :few&&s.roomy&&!s.roomy.chips?{text:best.chips.passed+' of '+best.chips.count+' simulated chips of this version meet every limit. The search with room for the spread found another version that passes the fixed test: '+storyValues(s.roomy.values,params)+'. Simulate its chips to see how many pass now.',go:'chips',at:{report:s.roomy.report,option:s.roomy.option},label:'Simulate its chips'}
    :few&&s.roomed?{text:best.chips.passed+' of '+best.chips.count+' simulated chips of this version meet every limit. The chips that fail miss: '+storyMissed(best.chips)+'. A search with room for the spread found no version that clearly more chips pass. The spread itself has to shrink: transistors that should be equal differ less when they are larger. Try larger ones by hand and simulate the chips of that version, or decide whether that limit can be looser.',go:'adjust',label:'Change a number and test'}
    :few&&best.chips.room&&best.option!=null&&!best.manual?{text:best.chips.passed+' of '+best.chips.count+' simulated chips of this version meet every limit, so the fixed test alone says too much. The chips that fail miss: '+storyMissed(best.chips)+'. Search again with room for that spread: Studio aims further inside those limits. It runs on this computer and asks no model.',go:'search',room:true,label:'Search with room for the spread'}
    :few?{text:best.chips.passed+' of '+best.chips.count+' simulated chips of this version meet every limit, so the fixed test alone says too much. The chips that fail miss: '+storyMissed(best.chips)+'. Transistors that should be equal differ less when they are larger: make the matched ones wider and longer, or ask for a tighter limit on that number, and simulate the chips again.',go:'chips',label:'See the chips'}
    :s.part?{text:'This part meets its limits. The next one with a test is ready: '+s.part.name+'.',go:'part',label:'Go to the next part'}
    :remade?.leads?{text:'This design meets every limit of its test. What the test does not see is listed below. Read what the model changed and download the result.',go:'results',label:'See the changed circuit'}
    :alone?{text:'This design meets every limit of its test. What the test does not see is listed below. There is no layout recipe for this circuit yet. You can read its circuit and download it.',go:'source',label:'See the circuit'}
    :{text:'This design meets every limit of its test. What the test does not see is listed below. Use this version in your system.',go:'use',label:'Use this version'}
  else if(s.state==='stuck')next={text:'A search of '+s.searched+' versions did not reach the limits. It is no proof, but more runs like these are unlikely to help. Change the circuit itself.',go:'circuit',label:'Let a model change the circuit'}
  else if(s.state==='short'&&holds){
    const top=params.find(([k])=>k==='tail')?.[4],tail=top&&Math.min(top,Math.round(best.values.tail*12.5)/10)
    next=tail>best.values.tail?{text:'The frequency is right. Raise the tail current to '+tail+' mA: a larger swing usually lowers the phase noise.',go:'adjust',set:{tail},label:'Test '+tail+' mA'}
      :{text:'The frequency is right and the tail current is at its top. Better coils would lower the phase noise, and that is a change of circuit.',go:'circuit',label:'Let a model change the circuit'}
  }else if(s.state==='short'&&s.bench==='mixer')next={text:'Change the LO swing or switch width and check both limits again.',go:'adjust',label:'Change a number and test'}
  else if(s.state==='short'&&(s.bench==='baseband'||s.bench==='adc'))next=storyLarger(s,params)
  else if(s.state==='short'&&vco){
    const aim=storyAim(s,params)
    next=aim?{text:'Set the tank capacitance to about '+aim+' fF. The versions tested so far say that this brings the range onto the target.',go:'adjust',set:{cap:aim},label:'Test '+aim+' fF'}
      :{text:(best.readings.centre_ghz>s.target?'Raise':'Lower')+' the tank capacitance: the range sits too '+(best.readings.centre_ghz>s.target?'high.':'low.'),go:'adjust',label:'Change a number and test'}
  }else if(s.state==='short'&&s.searches)next={text:'One search was not enough. Search again from the closest version: the next one starts from everything tested so far.',go:'search',label:'Search again on this computer'}
  else if(s.state==='short')next={text:'Let Studio try many values around the closest version on this computer. It says whether any of them meets every limit.',go:'search',label:'Search on this computer'}
  else if(s.state==='curve')next={text:'Look at the curves and choose the size or setting that fits your circuit.',go:'curves',label:'See the curves'}
  else if(s.state==='moved')next={text:'Test two versions of the circuit in use now. It runs on this computer and asks no model.',go:'adjust',label:'Choose numbers and test'}
  else if(s.state==='concept'&&params.length)next={text:'The model gave ideas and no numbers, so nothing could be tested. Test the installed circuit with numbers of your own. It runs on this computer and asks no model.',go:'adjust',label:'Choose numbers and test'}
  else if(s.state==='concept'&&s.verilog)next={text:'An idea cannot be tested. Let a model write the chosen option in Verilog: Studio then simulates it, turns it into gates, reads how fast the clock can be and lays it out.',go:'verilog',label:'Write it in Verilog and test it'}
  else if(s.state==='concept')next={text:'This idea has no test here yet. Divide it into blocks, so that the ones with a test can be simulated.',go:'split',label:'Break into blocks'}
  return {title,tone,sub,tested,found,effects,same,unknown,next}
}
// What to ask of a model when numbers alone did not do it: the limits still missed and how far the best version got.
function storyChange(s){
  const missed=s.limits.filter(r=>r.state==='missed').map(r=>storyLimit(r)+', best so far '+storyNear(r.value,r.min,r.max)+storySpaced(r.unit||metricUnit(r.metric)))
  return (missed.length?'Change the circuit itself so that it meets every limit. Not met yet: '+missed.join('. ')+'.':'Improve this circuit and keep every limit.')+(s.remade?.leads?'':' Choosing other numbers for the same circuit was not enough.')+'\n\nThe request was: '+s.request
}
// The best point of a local search that is still running, limit by limit.
function bestSoFar(now){
  const list=el('ul','','storyLimits')
  // Two limits on one measurement are one line.
  const rows=new Map()
  for(const r of now.limits)rows.set(r.metric,{...rows.get(r.metric),...r,met:r.met&&rows.get(r.metric)?.met!==false})
  for(const r of rows.values()){
    const item=el('li','',r.met?'met':'missed')
    // A search with room aims further inside the limits that simulated chips miss.
    const aim=r.aim?' · '+say('this search aims at')+' '+storyBound({...r.aim,unit:metricUnit(r.metric)}):''
    item.append(el('i',r.met?'✓':'✗'),el('span',storyLimit(r)+aim),el('b',storyNear(r.value,r.min,r.max)+storySpaced(metricUnit(r.metric))))
    list.append(item)
  }
  return group('soFar',el('strong',now.point?'Best so far: point '+now.point:'Best so far: the starting point'),el('small',!now.passed?'No point meets every limit yet.':now.room?'Points that meet every limit: '+now.passed+'. The search goes on for one with more room.':'Points that meet every limit: '+now.passed+'. The search goes on for a better one.'),list)
}
// A slow circuit that misses its noise limit needs more gate area: the next size up, when there is one.
function storyLarger(s,params){
  const v=s.best.values,top=key=>params.find(([k])=>k===key)?.[4],grow=(key,by)=>Math.min(top(key),Number((v[key]*by).toPrecision(3)))
  const adc=s.bench==='adc',wide=adc?'pair':'width'
  const gain=s.limits.find(r=>r.metric==='bb_gain_db'&&r.state==='missed'),room=grow('load',.8)
  if(gain)return {text:'The gain is short. The load resistor may be too large for the tail current, which leaves the pair no room, or too small. Try a smaller load first, then a larger one.',go:'adjust',set:{load:room},label:'Test '+room+' kΩ'}
  const set={[wide]:grow(wide,2),length:grow('length',2)}
  if(set[wide]>v[wide]||set.length>v.length)return {text:'Near 1 Hz the noise comes from the input transistors, and it falls as their gate area grows. Test a larger pair: '+set[wide]+' µm wide and '+set.length+' µm long.',go:'adjust',set,label:'Test the larger pair'}
  if(adc&&(v.load<top('load')||v.bits<top('bits')))return {text:'The input transistors are at their largest. Raise the comparator load and the counter bits to their top: both lower what is left of the noise.',go:'adjust',set:{load:top('load'),bits:top('bits')},label:'Test these numbers'}
  return {text:'The inputs are at their top and a limit is still missed. This circuit cannot do better. One that cancels its own slow noise, with chopping or auto-zero, could.',go:'adjust',label:'Change a number and test'}
}
function storyPanel(s,params,act,suggest,running,watch){
  const t=storyText(s,params),host=group('story'),part=(title,...items)=>{
    const box=group('storyPart',el('h3',title),...items)
    host.append(box)
    return box
  }
  host.append(group('storyHead '+t.tone,el('h2',t.title),...(t.sub?[el('p',t.sub)]:[])))
  if(running)part('A test is running',el('p','This page is worked out again when it finishes.')).classList.add('storyNext')
  else if(s.running)part('A run is changing this design',el('p','Studio tests each change and keeps it only when it is better. The numbers below are the best so far. This page follows the run.'),button('Watch the run',()=>watch(s.running),'primary')).classList.add('storyNext')
  else if(t.next){
    const box=part('What to do now',el('p',t.next.text))
    box.classList.add('storyNext')
    const tell=el('p','','caution')
    box.append((t.next.go==='retry'||t.next.set?starter:button)(t.next.label,async()=>{
      try{await act(t.next,s)}catch(error){tell.textContent=error.message}
    },'primary'),tell)
  }
  const goals=el('ul','','storyLimits')
  const mark={met:['✓','met'],missed:['✗','missed'],untested:['?','not tested'],waiting:['·','waiting']}
  const goal=(state,text,value,warn,about,more)=>{
    const item=el('li','',state+(warn?' tight':''))
    item.append(el('i',warn?'≈':mark[state][0]),hinted(text,about),el('b',value||mark[state][1]),...(warn?[el('small',warn)]:[]),...(more?[el('small',more,'yours')]:[]))
    goals.append(item)
  }
  if(s.target!=null)goal(!s.best?'waiting':s.best.readings.margin_mhz>=0?'met':'missed','Reach '+storyNumber(s.target)+' GHz')
  for(const r of s.conditions||[])if(r.asked)goal(r.same?s.points||s.remade?.leads?'met':'waiting':'untested',say(r.label)+' '+sayRange(r.asked),r.same?'':say('tested at')+' '+sayRange(r.tested))
  for(const r of s.limits)goal(r.state,storyLimit(r),r.value==null?'':storyNear(r.value,r.min,r.max)+storySpaced(r.unit||(typeof metricUnit==='function'&&metricUnit(r.metric))),storyTight(r)?'It passes with almost nothing to spare':'',r.label||storyName(r.metric),r.yours&&say('You ask for')+' '+storyBound({...r.yours,unit:r.unit||metricUnit(r.metric)})+'. '+say('This test has a stricter limit of its own.'))
  const ask=el('p',s.plan?s.plan.role:s.request,'storyAsk')
  if(!s.plan)ask.dataset.keep=''
  part('What we want',ask,...(goals.children.length?[goals]:[]))
  if(t.tested.length)part('What was tested',el('p',t.tested[0]),...t.tested.slice(1).map(x=>el('p',x)),...(s.broken&&s.points?[el('p',s.broken.error,'caution')]:[]))
  if(t.found.length||t.effects.length){
    const box=part('What was found',...t.found.map((x,i)=>el('p',x,i?'':'storyBest')))
    if(t.effects.length){
      const table=el('table','','storyEffects')
      for(const e of t.effects)e.moves.forEach(([name,change,little],i)=>{
        const tr=el('tr','',little?'little':'')
        tr.append(el('th',i?'':e.name),el('td',i?'':e.span),el('td',name),el('td',change),el('td',little?'hardly moves':'moves'))
        table.append(tr)
      })
      box.append(el('small','What each input does. Each row compares two tested versions that differ only in that input, not the best one with the first:'),group('storyScroll',table))
    }
    if(t.same.length)box.append(el('small','Never changed: '+t.same.join(', ')+'.'))
  }
  if(t.unknown.length)part('What is not known yet',...t.unknown.map(x=>el('p',x)))
  if(s.suggestion&&suggest){
    // An idea has no test: what the model would do next is often a build step that a request here cannot run.
    const idea=s.state==='concept'&&!params.length
    const more=el('details','','storyMore'),said=el('p',s.suggestion)
    more.append(el('summary',idea?'What the model would do next':'Optional: the experiment the model suggested'),said,...(s.repeated?[el('p','Those values were already tested here, so this run would add nothing.','caution')]:[]),
      idea?el('p','A request here gets a description and builds nothing, so sending these words would not do them. What to do now, above, leads to something that can be tested.','caution'):button('Write it as my next request',()=>suggest(s.suggestion)))
    host.append(more)
  }
  return host
}
// A circuit made of parts: what was asked of the whole, which no test here covers, and how far each part is.
const partStates={reached:['✓','met','Meets its limits'],curve:['✓','met','Curves ready'],short:['✗','missed','Misses a limit'],stuck:['✗','missed','Misses a limit'],failed:['✗','missed','Its test did not finish'],
  moved:['·','waiting','Changed, test it again'],concept:['?','untested','Only ideas, no test yet'],waiting:['·','waiting','Not tested yet'],open:['·','waiting','Not tested yet'],none:['?','untested','No test here yet']}
function partsPanel({asked,parts},open){
  const list=rows=>{
    const host=el('ul','','storyLimits')
    for(const [state,mark,name,note] of rows){
      const item=el('li','',state)
      item.append(el('i',mark),name,el('b',note))
      host.append(item)
    }
    return host
  }
  const done=parts.filter(p=>partStates[p.state][1]==='met').length
  const host=group('story partsPanel',el('h2','Where the whole circuit stands'),el('p','Parts that meet their limits: '+done+' of '+parts.length+'.'),el('p','No test here covers the whole circuit, so its own numbers stay open even when every part passes.'))
  if(asked.length)host.append(group('storyPart',el('h3','Asked of the whole'),list(asked.map(a=>['untested','?',el('span',say(a.label)+' '+a.asked),'Not tested']))))
  host.append(group('storyPart',el('h3','Its parts'),list(parts.map(p=>{
    const [mark,state,note]=partStates[p.state],link=button(p.name,()=>open(p.id),'link')
    link.dataset.keep=''
    return [state,mark,link,note]
  }))))
  return host
}
// Where the phase noise of an oscillator comes from, as shares of the whole.
function noisePanel(noise){
  const host=group('noisePanel',el('h3','Phase noise'))
  if(noise.error){
    host.append(el('p',noise.error,'caution'))
    return host
  }
  host.append(el('p',noise.dbc.toFixed(1).replace('-','−')+' dBc/Hz at 100 kHz from the carrier, with '+noise.control.toFixed(3)+' V on the control.','storyBest'))
  for(const [name,share] of Object.entries(noise.parts).sort((a,b)=>b[1]-a[1])){
    const bar=el('i'),percent=share*100
    bar.style.width=Math.max(1,percent)+'%'
    host.append(group('noiseRow',el('span',name),group('noiseBar',bar),el('b',percent<1?'< 1%':percent.toFixed(0)+'%')))
  }
  host.append(el('small','Small pulses show how far noise shifts the phase at each moment of the cycle. The current source is ideal and adds nothing, so a real one will be noisier. More swing and better coils lower this number.'))
  return host
}
