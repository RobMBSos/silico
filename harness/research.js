// A draft stays in the current workspace and block until the user saves a reference.
const researchDrafts=new Map()
let researchOnly=false
function researchPanel(c){
  const key=draftKey(project,researchOnly?'standalone':task), t=state.tasks[task]
  const target=el('select')
  target.ariaLabel='Research target'
  target.hidden=state.study||!!blockId||!task
  for(const [name,block] of Object.entries(state.tasks)){
    target.add(new Option(titleOf(name)+' · '+block.pdk,name))
  }
  target.add(new Option('Other circuit or technology · research only','standalone'))
  target.value=researchOnly?'standalone':task
  target.onchange=()=>{
    researchOnly=target.value==='standalone'
    if(!researchOnly)selectTask(target.value)
    visit('Research')
  }
  const draft=researchDrafts.get(key)||{
    query:researchOnly?'': [titleOf(task),t.pdk,isRF(task)?rfGHzOf(task)+' GHz':''].join(' ').trim(),
    results:null, searched:'', sources:[]
  }
  if(blockId&&assistantQuery.has(blockId)){draft.query=assistantQuery.get(blockId);assistantQuery.delete(blockId)}
  researchDrafts.set(key,draft)
  const search=el('input'), list=el('section'), info=el('p'), brief=el('textarea')
  search.type='search'
  search.maxLength=300
  search.placeholder='Circuit, technology and frequency'
  search.value=draft.query
  search.ariaLabel='Public search terms'
  search.oninput=()=>{draft.query=search.value}
  info.setAttribute('role','status')
  brief.rows=3
  brief.maxLength=8000
  lengthNote(brief)
  brief.ariaLabel='Design brief'
  brief.placeholder=researchOnly||task==='pa'?'Example · Design a 5.8 GHz power amplifier in SG13G2. Compare output matching networks for higher efficiency at 1.2 V.':hintFor(task)
  brief.value=draft.note??((researchOnly?'':$('prompt').value)||activeBlock()?.brief||'')
  brief.oninput=()=>{draft.note=brief.value}
  const download=button('Save study as text',async()=>{
    const contents=await Promise.all(selected.map(name=>api('read',{name,task})))
    const parts=['Design study · Silicø '+state.version,brief.value,'Search terms · '+search.value,
      ...contents.map((text,i)=>selected[i]+'\n'+text)]
    saveFile(parts.join('\n\n'),'Silico-study.txt','text/plain')
  })
  const useBrief=button('Use as design request',()=>{
    if(!brief.value.trim()){
      brief.focus()
      throw Error('Write the design brief first. These buttons take its text.')
    }
    if(blockId){
      const key=draftKey(project,'assistant')
      const target=assistantDrafts.get(key)||{name:designProvider()}
      if(target.prompt&&target.prompt!==brief.value&&!confirm('Replace your current draft with this brief?'))return
      target.prompt=brief.value
      target.pending=true
      assistantDrafts.set(key,target)
      return visit('Assistant')
    }
    if($('prompt').value&&$('prompt').value!==brief.value&&!confirm('Replace the current design request?'))return
    $('prompt').value=brief.value
    dirty()
    visit('Overview')
  })
  const useTerms=button('Copy brief to search',()=>{
    if(!brief.value.trim()){
      brief.focus()
      throw Error('Write the design brief first. These buttons take its text.')
    }
    if(brief.value.length>300)throw Error('Shorten the public search terms to 300 characters.')
    draft.query=search.value=brief.value.replace(/\s+/g,' ').trim()
    search.focus()
  })
  const find=button('Search Crossref',async()=>{
    const query=search.value.trim()
    if(!query)return search.focus()
    find.disabled=true
    info.textContent='Searching Crossref…'
    try{
      draft.results=await api('search',{query})
      draft.searched=query
      draft.picks=null
      showResults()
    }catch(error){info.textContent=error.message}
    finally{find.disabled=false}
  },'primary')
  if(!state.scanner){
    find.disabled=true
    info.textContent='Install Gitleaks 8.24+ and restart to enable external search and AI. You can still add local documents.'
  }
  search.onkeydown=e=>{if(e.key==='Enter')find.click()}
  async function assist(rank){
    const name=assistantDrafts.get(draftKey(project,'assistant'))?.name||designProvider()
    const config=configFor(name)
    const query=rank?draft.searched:search.value.trim()
    const results=draft.results
    if(!query)return search.focus()
    const [entry]=await api('providers',{names:[name]})
    if(!suggest.isConnected||results!==draft.results)return
    if(!usable(entry))return setup()
    const titles=rank?results.map(r=>r.title):undefined
    const ask=button(rank?'Shortlist papers':'Generate keywords',async()=>{
      ask.disabled=true
      try{
        const answer=await api(rank?'shortlist':'suggest',{query,titles,name,config,accounts:accountMap([entry])})
        if(!ask.isConnected||!$('modal').open||results!==draft.results)return
        if(rank){
          draft.picks=answer
          $('modal').close()
          showResults()
          return
        }
        modal('Review suggested search',el('p','Edit the terms before sending them to Crossref.'),el('pre',answer),button('Use these terms',()=>{
          draft.query=search.value=answer
          $('modal').close()
          search.focus()
        },'primary'))
      }finally{ask.disabled=false}
    },'primary')
    modal(rank?'Shortlist by title':'Suggest search terms',el('p',accountText(entry,config)),
      el('pre',[query,...(titles||[])].join('\n\n')),
      el('p',rank?'One provider invocation uses quota. The model receives this search and these titles to suggest up to three papers. No documents or abstracts are sent.':'One provider invocation uses quota. Only this topic and a keyword instruction are sent. Crossref search is a separate step.'),ask)
  }
  const suggest=button('Suggest keywords with AI',()=>assist(false))
  suggest.disabled=!state.scanner
  function showResults(){
    if(!draft.results)return
    list.replaceChildren()
    info.textContent=draft.results.length?draft.results.length+' results for “'+draft.searched+'”':'No matches. Try a broader technology name or remove a numeric target.'
    if(draft.results.length)list.append(button('Shortlist with AI',()=>assist(true)))
    if(draft.picks)list.append(el('p',draft.picks.length?'Shortlisted by title. Check the paper before using it.':'No close title matches. Try broader terms.'))
    const rank=i=>draft.picks?.indexOf(i+1)??-1
    const indices=draft.results.map((_,i)=>i).sort((a,b)=>(rank(a)<0?9:rank(a))-(rank(b)<0?9:rank(b)))
    for(const i of indices){
      const paper=draft.results[i]
      const citation=[paper.title,[paper.authors,paper.venue,paper.year].filter(Boolean).join(' · '),paper.url].filter(Boolean).join('\n')
      const body=citation+'\n\n'+(paper.abstract?(paper.source||'Crossref')+' abstract\n'+paper.abstract:'Citation only. Full text has not been reviewed.')
      const title=el('h3',paper.title), card=group('paper panel',title,
        el('p',[paper.authors,paper.venue,paper.year].filter(Boolean).join(' · ')))
      if(rank(i)>=0)card.prepend(el('small','AI shortlist · '+(rank(i)+1),'ok'))
      if(paper.abstract)card.append(detail('Read abstract',paper.abstract),...(paper.source==='OpenAlex'?[el('small','Abstract from OpenAlex')]:[]))
      else card.append(el('small','Citation only · No abstract found. Add the PDF or paste an excerpt so its content reaches the model.'))
      // A paper saved under the suggested name, or under the name chosen when it was saved from this list.
      const key=paper.url||paper.title
      const saved=[draft.added?.[key],'References/'+referenceName(paper.title)+'.md'].find(name=>name&&state.files.includes(name))
      if(saved){
        card.classList.add('added')
        card.prepend(el('small','✓ Added to your references','ok'))
        card.append(row(anchor('Open DOI ↗',paper.url),button('View saved reference',()=>read(saved))))
      }else card.append(row(anchor('Open DOI ↗',paper.url),button('Review & add',()=>referenceEditor(paper.title,body,draft,name=>{draft.added={...draft.added,[key]:name}}))))
      list.append(card)
    }
  }
  const header=el('header')
  header.append(el('h2','Research'),target,button('Add PDF or text',()=>uploadReference(draft)))
  const available=state.files.filter(n=>n.startsWith('References/'))
  const selected=researchOnly&&!blockId?(project?available:draft.sources):available.filter(n=>files.includes(n))
  const sources=group('sourceList',row(el('b',(titled(project)||'Examples')+' · '+available.length+' saved references'),download))
  download.textContent=project&&researchOnly&&!blockId?'Export study with all references':'Save study as text'
  if(project&&!state.study)header.append(button('Reuse saved files',reuseLibrary))
  if(!available.length)sources.append(el('p','Save a paper below or add a document. It will stay in this library.'))
  for(const name of available){
    const link=button(name.slice(11),()=>read(name),'link')
    if(researchOnly&&project&&!blockId){
      sources.append(row(link))
      continue
    }
    const included=selected.includes(name)
    sources.append(row(link,button(included?'Deselect':researchOnly&&!blockId?'Include in study':'Select for model',async()=>{
      if(researchOnly&&!blockId)draft.sources=included?draft.sources.filter(n=>n!==name):[...draft.sources,name]
      else{
        files=included?files.filter(n=>n!==name):[...files,name]
        await rememberFiles()
      }
      render()
    })))
  }
  if(!researchOnly)sources.append(button('Manage files',()=>visit('Context'),'link'))
  const actions=row(useTerms)
  if(blockId||!researchOnly)actions.append(useBrief)
  if(!researchOnly)actions.append(button('Set limits',()=>visit('Limits'),'link'))
  c.append(header,el('p',researchOnly?(project?'Saved papers are available throughout this project. Local simulations use the circuit settings only.':'Papers are saved in Examples. Use Reuse saved files in a project to copy them there.'):'Search for any circuit or process. Papers guide a model and enforce nothing. Numbers that must be met go under Limits.'),
    sources,group('researchBox panel',el('b','Design brief'),brief,actions),
    group('researchBox panel',el('b','Find journal and conference papers'),search,
      el('p','Search sends only the visible search terms to Crossref, then the DOIs of papers that came back without an abstract to OpenAlex. Remove confidential details. AI suggestions are optional.'),
      row(find,suggest),info),list)
  showResults()
}

function uploadReference(draft){
  const upload=el('input')
  upload.type='file'
  upload.accept='.txt,.md,.pdf,.csv'
  upload.ariaLabel='Reference file'
  const note=el('p','Choose a document or paste a passage. Import stays on this computer.')
  upload.onchange=async()=>{
    const f=upload.files[0]
    if(!f)return
    if(f.size>11000000)throw Error('Choose a file up to 11 MB.')
    note.textContent='Extracting text locally…'
    const data=await new Promise((resolve,reject)=>{
      const r=new FileReader()
      r.onload=()=>resolve(r.result.split(',')[1])
      r.onerror=reject
      r.readAsDataURL(f)
    })
    const body=await api('extract',{name:f.name,data})
    if(upload.isConnected&&$('modal').open)referenceEditor(f.name,'Source · '+f.name+'\n\n'+body,draft)
  }
  modal('Add a reference',note,fileButton(upload,'Choose a file'),
    el('p',state.pdf?'PDF import reads text from the first 100 pages. Check equations and figures against the original.':'For PDF import install Poppler. You can paste an excerpt now.'),
    button('Paste an excerpt',()=>referenceEditor('','',draft)))
}

// A reference saved before its abstract was known can ask OpenAlex for it. Only the DOI is sent, and the result is saved as a new reference after review.
const bareCitation='Citation only. Full text has not been reviewed.'
function citationDoi(name,body){
  const doi=/^https:\/\/doi\.org\/(10\.\d{4,9}\/\S+)$/m.exec(body)?.[1]
  return name.startsWith('References/')&&body.trimEnd().endsWith(bareCitation)&&doi?decodeURIComponent(doi):null
}
function abstractLookup(name,body){
  const doi=citationDoi(name,body)
  if(!doi)return null
  const note=el('small','This reference holds a citation and no abstract. Only its DOI is sent to OpenAlex.')
  const go=button('Look for an abstract',async()=>{
    go.disabled=true
    try{
      const text=await api('abstract',{doi})
      if(!text){
        note.textContent='OpenAlex has no abstract for this paper. Add the PDF or paste an excerpt instead.'
        return
      }
      referenceEditor(body.split('\n')[0]+' with abstract',body.trimEnd().slice(0,-bareCitation.length)+'OpenAlex abstract\n'+text,{sources:[]})
    }finally{go.disabled=false}
  })
  return row(note,go)
}
// The file name suggested for a reference with this title.
const referenceName=title=>title.replace(/[^\p{L}\p{N} .()+_-]+/gu,' ').replace(/^[\W_]+/,'').trim().slice(0,86)
function referenceEditor(title,body,draft,onSaved){
  const standalone=researchOnly&&!blockId, scope=project, block=task, design=blockId
  const file=el('input'),text=el('textarea'),usage=el('small')
  file.value=referenceName(title)
  file.placeholder='Short reference name'
  file.ariaLabel='Reference name'
  text.rows=12
  text.value=body
  text.ariaLabel='Selected evidence'
  text.placeholder='Include the source, page number, measurements, operating point and relevant assumptions.'
  const bytes=()=>new TextEncoder().encode(text.value)
  const save=button(standalone&&project?'Save to project':'Save & select',async()=>{
    if(!file.value.trim())return file.focus()
    save.disabled=true
    try{
      const data=btoa(Array.from(bytes(),n=>String.fromCharCode(n)).join(''))
      if(!/^[\p{L}\p{N}_][\p{L}\p{N}_. ()+-]{0,92}$/u.test(file.value.trim()))throw Error('Use a short name without slashes or special characters.')
      const added=await api('add',{name:'References/'+file.value.trim()+'.md',data})
      if(project!==scope||task!==block||blockId!==design)return
      onSaved?.(added)
      if(standalone&&!project)draft.sources.push(added)
      await addToLibrary(added,!standalone)
      $('modal').close()
      $('notice').textContent='Saved in '+(titled(project)||'Examples')+' · '+added+(standalone?'':' · Selected for model review')
    }finally{save.disabled=false}
  },'primary')
  function count(){
    const n=bytes().length
    usage.textContent=grouped(n)+' / 80,000 bytes · 90 KB total with other notes and instructions'
    save.disabled=!text.value.trim()||n>80000
  }
  text.oninput=count
  count()
  modal('Review reference',el('p',standalone?(project?'This reference will be available to every design in '+titled(project)+'.':'Saved in Examples and selected for this study.'):'Keep the citation and only the evidence you have permission to share. Selected text is included in future model runs for this draft.'),
    file,text,row(button('Keep highlighted text',()=>{
      if(text.selectionEnd<=text.selectionStart)throw Error('Highlight a passage in the text first.')
      const passage=text.value.slice(text.selectionStart,text.selectionEnd)
      const citation=body.includes('\n\n')?body.split('\n\n')[0]:''
      text.value=(citation&&!passage.includes(citation)?citation+'\n\n':'')+passage
      count()
    }),usage),save)
}
