// Preview the local experiment for the current request. Never rewrite the brief.
function designRouting(prompt,draft,onChange,fresh=false,begin=null){
  const domain=el('span','','routeGroup'),title=el('strong','','routeTitle')
  const picker=el('select'),scope=el('small','','routeScope')
  picker.ariaLabel='Experiment'
  const details=group('routeDetails',picker,scope)
  details.hidden=true
  const change=button('Change',()=>{
    if(!current)return refresh()
    details.hidden=!details.hidden
    change.textContent=details.hidden?'Change':'Done'
    change.setAttribute('aria-expanded',String(!details.hidden))
    if(!details.hidden)picker.focus()
  },'link routeChange')
  change.setAttribute('aria-expanded','false')
  const head=group('routeHead',domain,title,change)
  title.setAttribute('aria-live','polite')
  const reason=el('small','','routeReason'),questions=group('routeQuestions'),read=group('routeRead')
  read.hidden=true
  const split=group('routeParts')
  split.hidden=true
  const node=group('designRouting',head,details,reason,read,split,questions)
  const catalog=state.assistant_params
  const args=()=>({...(fresh?{block:'',project:''}:{}),prompt:prompt.value,previous:draft.previous,choice:draft.choice||'auto'})
  let timer,current

  function show(route){
    const choice=draft.choice||'auto'
    const bench=route.bench,concept=route.state==='concept'
    node.setAttribute('data-state',route.state)
    domain.textContent=route.group
    title.textContent=concept?'Concepts only':bench?benchName(bench):
      route.verilog?'Digital circuit in Verilog':route.state==='unsupported'?'No matching experiment':route.state==='multiple'?'Choose an experiment':'Needs details'
    picker.replaceChildren(new Option('Auto','auto'))
    const candidates=new Set(route.candidates)
    if(bench)candidates.add(bench)
    const groups=new Map()
    for(const id of candidates){
      if(!Object.hasOwn(catalog,id)&&!state.source?.includes(id))continue
      const group=state.domains[id]
      if(!groups.has(group)){
        const heading=el('optgroup')
        heading.label=group
        groups.set(group,heading)
        picker.append(heading)
      }
      groups.get(group).append(new Option(benchName(id),id))
    }
    if(!['auto','concept'].includes(choice)&&!candidates.has(choice)){
      const stale=new Option(benchName(choice)+' (incompatible)',choice)
      stale.disabled=true
      picker.add(stale)
    }
    picker.add(new Option('Concepts only','concept'))
    picker.value=choice
    scope.textContent=bench?benchDesc(bench):'Only compatible experiments appear here.'
    reason.textContent=route.reason
    reason.hidden=!reason.textContent
    reason.className='routeReason'+(route.leaves?' caution':'')
    // The numbers it read become limits. One that the test does not measure is named, not dropped.
    read.replaceChildren()
    const {limits=[],apart=[]}=route.asked||{}
    if(limits.length)read.append(el('span',say('Limits from your request')+': '+limits.map(r=>storyLimit({metric:r.metric,[r.bound]:r.value})).join(' · ')))
    const {conditions=[]}=route.asked||{},same=conditions.filter(r=>r.same),unlike=conditions.filter(r=>!r.same)
    if(same.length)read.append(el('span',say('Tested as you ask')+': '+same.map(r=>say(r.label)+' '+sayRange(r.asked)).join(' · ')))
    for(const r of unlike)read.append(el('span',conditionNote(r),'caution'))
    if(apart.length)read.append(el('span',say('This test does not measure')+': '+apart.map(storyLimit).join(' · '),'caution'))
    if(bench&&state.layouts&&(isRF(bench)||!state.layouts.includes(bench)))read.append(el('small','Studio designs and simulates this circuit. It has no layout step yet.'))
    if(route.waiting)read.append(el('small',say(route.waiting)+' '+say('You can write now and start when it ends.')))
    read.hidden=!read.children.length
    // A circuit with no test of its own is made of parts, and most of them have one.
    const parts=route.parts?.items||[],tested=parts.filter(p=>p.bench),own=route.verilog&&!concept&&typeof begin==='function'
    split.replaceChildren()
    split.hidden=!begin||!tested.length&&!own
    if(own){
      node.setAttribute('data-state','parts')
      const go=button('Open the Verilog page',async()=>{
        go.disabled=true
        try{await begin('verilog')}finally{go.disabled=false}
      },fresh?'primary':'')
      split.append(el('small','There you can paste your files, or ask a model to write them from this request. Studio simulates them, turns them into gates and lays them out.'),go)
    }else if(!split.hidden){
      title.textContent='Tested part by part'
      node.setAttribute('data-state','parts')
      reason.textContent='There is no test for the whole circuit yet. '+(tested.length===1?'1 of its '+parts.length+' usual parts has one':tested.length+' of its '+parts.length+' usual parts have one')+' and can be simulated now.'
      const list=el('ul')
      for(const part of parts){
        const item=el('li','',part.bench?'tested':'')
        item.append(el('i',part.bench?'✓':'·'),el('span',part.name),el('small',part.bench?'has a test':'starts as a brief'))
        list.append(item)
      }
      const go=button('Start from its parts',async()=>{
        go.disabled=true
        try{await begin('parts')}finally{go.disabled=false}
      },fresh?'primary':'')
      split.append(list,go)
    }
    questions.replaceChildren()
    if(!concept&&split.hidden&&route.questions.length){
      const answer=el('input')
      answer.type='text'
      answer.ariaLabel='Clarification'
      answer.placeholder='Add a detail to the request'
      const apply=button('Add',()=>{
        const value=answer.value.trim()
        if(!value)return answer.focus()
        const next=prompt.value.trim()+'\n'+value
        if(next.length>prompt.maxLength)throw Error('Shorten the design request before adding details.')
        prompt.value=next
        prompt.oninput()
        prompt.focus()
      })
      answer.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();apply.click()}}
      const choices=group('routeChoices')
      if(route.state==='multiple'||route.candidates.length<=3){
        for(const id of route.candidates)choices.append(button(benchName(id),()=>{
          picker.value=id
          picker.onchange()
        }))
      }
      choices.append(button('Concepts only',()=>{picker.value='concept';picker.onchange()}))
      questions.append(choices)
      const ask=el('details')
      ask.open=fresh||!draft.previous
      ask.append(el('summary',route.questions[0]),row(answer,apply))
      questions.append(ask)
      if(route.questions.length>1){
        const more=el('details')
        more.append(el('summary','Other useful details'),...route.questions.slice(1).map(text=>el('small',text)))
        questions.append(more)
      }
    }
    questions.hidden=!questions.children.length
    change.disabled=picker.disabled=false
    onChange(route)
  }
  picker.onchange=()=>{
    draft.choice=picker.value
    refresh()
    onChange()
  }

  // Debounced previews and immediate reviews share the same in-flight lookup.
  function lookup(){
    const payload=args(),key=JSON.stringify(payload)
    if(current?.key===key)return current.promise
    const job={key}
    current=job
    function live(){
      if(current!==job)return false
      if(node.isConnected&&key===JSON.stringify(args()))return true
      current=null
      return false
    }
    job.promise=api('design-route',payload).then(route=>{
      if(!live())return null
      show(route)
      return route
    }).catch(error=>{
      if(!live())return null
      current=null
      node.setAttribute('data-state','error')
      title.textContent='Experiment check failed'
      reason.textContent=error.message
      reason.hidden=false
      details.hidden=true
      change.setAttribute('aria-expanded','false')
      change.textContent='Retry'
      change.disabled=false
      throw error
    })
    return job.promise
  }
  function refresh(){
    clearTimeout(timer)
    node.hidden=!prompt.value.trim()
    if(current?.key===JSON.stringify(args()))return
    current=null
    node.setAttribute('data-state','checking')
    change.textContent=details.hidden?'Change':'Done'
    domain.textContent=scope.textContent=''
    reason.hidden=questions.hidden=read.hidden=split.hidden=true
    change.disabled=picker.disabled=true
    if(!prompt.value.trim()){
      title.textContent='Describe a design to check available experiments.'
      return
    }
    title.textContent='Checking experiments…'
    timer=setTimeout(()=>{
      if(node.isConnected)lookup().catch(()=>{}) // Errors are shown inline.
    },250)
  }
  async function resolve(){
    while(node.isConnected){
      clearTimeout(timer)
      const result=await lookup()
      if(result&&node.isConnected&&current?.key===JSON.stringify(args()))return result
    }
    return null
  }
  refresh()
  return {node,refresh,resolve}
}
