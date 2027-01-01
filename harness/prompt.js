// Help with a request before it is sent: what it says already, what is still open and what a test can check.
// Everything here runs on this computer. No model reads the request.
function writeRequest(text,lines,known,targets,use,most){
  const kept=text.split('\n').filter(line=>!known.some(start=>line.startsWith(start))).join('\n').trim()
  const add=[]
  if(targets.length)add.push(lines.targets+targets.join(', ')+'.')
  if(use.trim())add.push(lines.use+use.trim().replace(/\s+/g,' '))
  if(most)add.push(lines.most+most)
  return [kept,...add].filter(Boolean).join('\n')
}
// The numbers of an earlier help stay when it opens again.
function readRequest(text,lines,items){
  const line=start=>text.split('\n').find(l=>l.startsWith(start))?.slice(start.length)||''
  const said=line(lines.targets).replace(/\.$/,'').split(', ')
  const values={}
  for(const item of items){
    const begin=item.word+' '+item.bound+' ',one=said.find(s=>s.startsWith(begin))
    if(one)values[item.topic]=one.slice(begin.length).replace(' '+item.unit,'')
  }
  return {values,use:line(lines.use),most:line(lines.most)}
}
const requestNumber=text=>{
  const value=text.trim().replace(',','.')
  return /^-?\d+(\.\d+)?$/.test(value)?value:''
}
// The frequency of a radio circuit decides which test runs, so it is asked first. It goes in a line of its own.
const carrierLine=/^(?:Frequency|Frecuencia): .*$/m
function withCarrier(text,ghz,lang){
  const line=(lang==='es'?'Frecuencia: ':'Frequency: ')+ghz+' GHz.'
  return carrierLine.test(text)?text.replace(carrierLine,line):text.trim()+'\n'+line
}
function promptHelp(prompt,draft){
  const panel=group('promptHelp')
  panel.hidden=true
  panel.setAttribute('role','region')
  panel.ariaLabel='Help with the request'
  const toggle=button('Help me write this',async()=>{
    if(!panel.hidden)return close()
    toggle.disabled=true
    try{await open()}finally{toggle.disabled=false}
  },'promptHelpOpen')
  toggle.setAttribute('aria-expanded','false')
  const node=group('promptHelpBox',toggle,panel)
  function close(){
    panel.hidden=true
    toggle.setAttribute('aria-expanded','false')
  }
  // What the panel says is about the text it read.
  prompt.addEventListener('input',close)
  function put(text){
    prompt.value=text
    prompt.oninput()
  }
  async function open(){
    const help=await api('prompt-help',{...(project?{}:{block:'',project:''}),prompt:prompt.value,previous:draft.previous,choice:draft.choice||'auto',lang:language})
    if(!node.isConnected)return
    panel.replaceChildren(...(help.items.length?numbers(help):circuits(help)))
    panel.hidden=false
    toggle.setAttribute('aria-expanded','true')
    panel.querySelector('input,button')?.focus({preventScroll:true})
  }
  // No circuit yet: the first thing a request needs is which one.
  function circuits(help){
    const list=group('promptKinds')
    for(const kind of help.kinds)list.append(button(benchName(kind.bench),async()=>{
      const own=prompt.value.trim()
      put(own?kind.text+'.\n'+own:kind.text+'.')
      await open()
    }))
    if(help.planned)return [el('p','This is a whole system. Its plan asks for the numbers of every block, and you can change each one there.')]
    return [el('h3','Which circuit is it?'),el('p',help.reason||'Pick one and the next step asks for its numbers. These have a test on this computer.'),list,
      el('small','Not here? Describe it in your own words. A model can still draw two concepts, and nothing is measured.')]
  }
  function numbers(help){
    const old=readRequest(prompt.value,help.lines,help.items),fields=[]
    const table=group('promptRows')
    let at=null
    if(isRF(help.bench)&&amplifier(help.bench)){
      const own=prompt.value.replace(carrierLine,'').match(/\d+(?:[.,]\d+)?\s*GHz/i)?.[0]
      const line=group('promptRow'),name=el('label','Frequency'),about=group('promptAbout',name,el('small','Where it has to work. Each of these has its own test.'))
      line.append(about)
      if(own){
        line.classList.add('said')
        line.append(el('span','✓ '+own,'promptSaid'))
      }else{
        at=el('select')
        at.id='help-carrier'
        name.htmlFor=at.id
        for(const k of rfNames().filter(k=>rfFamily(k)===rfFamily(help.bench)).sort((a,b)=>rfGHzOf(a)-rfGHzOf(b)))at.add(new Option(rfGHzOf(k)+' GHz',rfGHzOf(k)))
        at.value=String(rfGHzOf(help.bench))
        // The limits belong to the test of that frequency, so they are read again.
        at.onchange=async()=>{put(compose());await open()}
        line.append(at)
      }
      table.append(line)
    }
    for(const item of help.items){
      const line=group('promptRow'),name=el('label',item.label),about=group('promptAbout',name,el('small',item.why))
      const mine=Object.hasOwn(old.values,item.topic)
      line.append(about)
      if(item.asked&&!mine){
        line.classList.add('said')
        line.append(el('span','✓ '+item.asked,'promptSaid'))
      }else{
        const value=el('input')
        value.type='text'
        value.inputMode='decimal'
        value.id='help-'+item.topic
        value.autocomplete='off'
        value.placeholder=item.floor==null?'':String(item.floor)
        value.value=old.values[item.topic]||''
        name.htmlFor=value.id
        value.oninput=()=>{
          const bad=value.value.trim()&&!requestNumber(value.value)
          value.setAttribute('aria-invalid',String(!!bad))
          show()
        }
        fields.push([item,value])
        line.append(group('promptValue',el('span',item.side==='min'?'at least':'at most'),value,el('span',item.unit)))
        if(item.vague){
          line.classList.add('vague')
          about.append(el('small','You wrote “'+item.vague+'”. With a number the test can check it.','promptVague'))
        }else about.append(el('small',item.floor==null?'Empty: it is measured and has no limit.':'Empty: the limit stays at '+item.floor+' '+item.unit+'.','promptFloor'))
      }
      table.append(line)
    }
    const use=el('input'),most=el('select'),preview=el('pre')
    use.type='text'
    use.maxLength=200
    use.id='help-use'
    use.placeholder='For example: a sensor that runs on a coin cell'
    use.value=old.use
    most.id='help-most'
    most.add(new Option('No preference',''))
    for(const item of help.items)most.add(new Option(item.label,item.word))
    most.value=old.most
    if(most.selectedIndex<0)most.value=''
    const chosen=()=>help.items.find(i=>i.word===most.value),ranked=el('small','','promptRanked')
    ranked.setAttribute('role','status')
    const caption=(text,field)=>{const l=el('label',text);l.htmlFor=field.id;return l}
    const compose=()=>writeRequest(at?withCarrier(prompt.value,at.value,language):prompt.value,help.lines,help.known,
      fields.filter(([,f])=>requestNumber(f.value)).map(([item,f])=>item.word+' '+item.bound+' '+requestNumber(f.value)+' '+item.unit),use.value,most.value)
    const apply=button('Use this request',()=>{
      const wrong=fields.find(([,f])=>f.value.trim()&&!requestNumber(f.value))
      if(wrong)return wrong[1].focus()
      const text=compose(),first=chosen()
      if(text.length>prompt.maxLength)throw Error('Shorten the design request before adding details.')
      put(text)
      close()
      // In a design with its test open, the choice is also the objective of its next runs.
      if(project&&blockId&&help.bench===task&&first?.ranks){
        priority=state.priorities[task]?.[first.metric]?first.metric:''
        dirty()
      }
      prompt.focus()
    },'primary')
    function show(){
      preview.textContent=compose()
      const first=chosen()
      ranked.textContent=!first?'':first.ranks?'Studio picks the best version by this number.':'The test cannot pick the best version by this number. Only a person or a model reads this line. Give it a limit above to have it checked.'
    }
    use.oninput=most.onchange=show
    show()
    return [el('h3','What should it reach?'),el('p','Fill in only what matters to you. Each number becomes a limit that the simulator checks.'),table,
      group('promptMore',caption('Where will it be used?',use),use,caption('What matters most?',most),most,ranked),
      el('small','Your request will read:'),preview,row(apply,button('Close',close,'link'))]
  }
  return node
}
