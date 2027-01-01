// Spanish for Studio. English stays the source text in every script: nothing else in the page changes.
// In Spanish this file loads the phrase file, the one the command line uses, and rewrites the text
// that reaches the screen. A key with {0}, {1} is a template whose numbered parts are whatever the
// page filled in. Text with no entry stays English. Source code, logs and the text sent to a model
// (everything inside pre, code and textarea) are never touched.
const languageNames={en:'English',es:'Español'}
let language='en'
try{language=window.localStorage.getItem('silico-language')==='es'?'es':'en'}catch{}
const phraseBook={exact:new Map(),templates:[],seen:new Map()}
const untranslated=new Set()
function loadPhrases(table){
  phraseBook.exact.clear()
  phraseBook.templates.length=0
  phraseBook.seen.clear()
  for(const [english,other] of Object.entries(table)){
    const parts=english.split(/\{(\d+)\}/)
    if(parts.length===1){phraseBook.exact.set(english,other);continue}
    const literal=parts.filter((_,i)=>i%2===0),numbers=parts.filter((_,i)=>i%2).map(Number)
    const pattern=literal.map((text,i)=>text.replace(/[.*+?^${}()|[\]\\\/-]/g,'\\$&')+(i<numbers.length?'([^]+?)':'')).join('')
    phraseBook.templates.push({fixed:literal.reduce((a,b)=>a+b.length,0),anchor:literal.reduce((a,b)=>b.length>a.length?b:a,''),
      pattern:new RegExp('^'+pattern+'$'),numbers,other})
  }
  // The most specific template wins: the one with the most fixed text.
  phraseBook.templates.sort((a,b)=>b.fixed-a.fixed)
}
function phraseWhole(text,depth){
  if(phraseBook.exact.has(text))return phraseBook.exact.get(text)
  for(const t of phraseBook.templates){
    if(!text.includes(t.anchor))continue
    const match=t.pattern.exec(text)
    if(!match)continue
    // A few fixed letters around a long text is a sentence someone wrote, not a label.
    if(t.fixed<12&&match.slice(1).some(part=>part.length>40))continue
    const fill=part=>{
      if(depth>=2)return part
      const whole=phrase(part,depth+1)
      if(whole!==null)return whole
      // A list of names, such as two metrics, is translated only when every name is known.
      const names=part.split(', ').map(name=>phrase(name,depth+1))
      return names.length>1&&names.every(name=>name!==null)?names.join(', '):part
    }
    const filled=new Map(t.numbers.map((n,i)=>[n,fill(match[i+1])]))
    return t.other.replace(/\{(\d+)\}/g,(all,n)=>filled.has(Number(n))?filled.get(Number(n)):all)
  }
  return null
}
function phrasePieces(text,mark,depth){
  const parts=text.split(mark)
  if(parts.length===1)return null
  const out=parts.map(part=>phrase(part,depth))
  return out.every(part=>part===null)?null:parts.map((part,i)=>out[i]??part).join(mark)
}
// The translation of a text, or null when no entry covers it.
function phrase(text,depth=0){
  const core=text.trim()
  if(!core||!/[A-Za-z]/.test(core))return null
  const key=depth+'\u0000'+text
  if(phraseBook.seen.has(key))return phraseBook.seen.get(key)
  let out=phraseWhole(core,depth)
  if(out===null&&core.includes('\n'))out=phraseWhole(core.split(/\s+/).join(' '),depth)
  if(out===null)out=phrasePieces(core,'\n',depth)
  for(const mark of [' · ',': '])if(out===null)out=phrasePieces(core,mark,depth)
  if(out!==null){
    const start=text.length-text.trimStart().length
    out=text.slice(0,start)+out+text.slice(text.trimEnd().length)
  }
  if(phraseBook.seen.size<5000)phraseBook.seen.set(key,out)
  return out
}
// A text in the chosen language. English, and text with no entry, come back as given.
function say(text){
  if(language==='en'||typeof text!=='string')return text
  const out=phrase(text)
  if(out===null&&/[A-Za-z]{3,}/.test(text))untranslated.add(text.trim())
  return out??text
}
// Numbers as the language writes them: 2.34 dB reads 2,34 dB in Spanish. Versions and names keep their point.
const versioned=/(?:^|[\s(])(?:versi[oó]n|v|Python|KLayout|ngspice|Yosys|Magic|OpenROAD|Verilator|LibreLane|USB|PCIe|Apache|BY|BY-SA|GPL|SPICE|Opus|Sonnet|Haiku|Fable|Gemini|GPT|Grok|Kimi|GLM|Qwen|DeepSeek|Composer)\s$/i
function decimals(text,own=true){
  if(language!=='es'||typeof text!=='string')return text
  return text.replace(/(?<![\w.:\/@#]|\w-)(\d+)\.(\d+)(?![\w]|\.\w)/g,(all,whole,part,at)=>{
    if(versioned.test(text.slice(0,at)))return all
    // In a sentence a person or a model wrote, 12.345 can be twelve thousand.
    return !own&&part.length===3&&whole!=='0'&&whole.length<4?all:whole+','+part
  })
}
const written=text=>{
  const out=say(text)
  return decimals(out,out!==text||!/[A-Za-zÀ-ÿ]{3,}.*\s.*[A-Za-zÀ-ÿ]{3,}/.test(text))
}
// A count with its thousands apart.
const grouped=n=>language==='es'?String(n).replace(/\B(?=(\d{3})+$)/g,'\u202f'):n.toLocaleString('en-US')
// What the page showed and could not translate, for whoever maintains the phrase file.
const silicoUntranslated=()=>[...untranslated].sort()
function startLanguage(){
  const pick=document.getElementById('language')
  if(pick){
    // The button names the other language, in that language.
    pick.textContent=languageNames[language==='es'?'en':'es']
    pick.dataset.short=language==='es'?'EN':'ES'
    pick.onclick=()=>{
      try{window.localStorage.setItem('silico-language',language==='es'?'en':'es')}catch{}
      window.location.reload()
    }
  }
  if(language==='en'||typeof MutationObserver==='undefined')return
  document.documentElement.lang=language
  const marked=['placeholder','title','aria-label','alt','aria-valuetext','label']
  const done=new WeakMap(),doneMarks=new WeakMap()
  // Text outside any element, such as a piece still being built, waits until it joins the page.
  const kept=node=>{
    const host=node.nodeType===1?node:node.parentElement
    return !host||!!host.closest('pre,code,textarea,script,style,[data-keep]')
  }
  function text(node){
    if(done.get(node)===node.nodeValue||kept(node))return
    const out=written(node.nodeValue)
    done.set(node,out)
    if(out!==node.nodeValue)node.nodeValue=out
  }
  function marks(node){
    if(node.closest('[data-keep]'))return
    const mine=doneMarks.get(node)||{}
    for(const name of marked){
      const value=node.getAttribute(name)
      if(value===null||mine[name]===value)continue
      const out=written(value)
      mine[name]=out
      if(out!==value)node.setAttribute(name,out)
    }
    doneMarks.set(node,mine)
  }
  function sweep(root){
    if(root.nodeType===3)return text(root)
    if(root.nodeType!==1)return
    marks(root)
    const walk=document.createTreeWalker(root,5)
    for(let node=walk.nextNode();node;node=walk.nextNode())node.nodeType===3?text(node):marks(node)
  }
  let ready=false
  new MutationObserver(records=>{
    if(!ready)return
    for(const r of records){
      if(r.type==='characterData')text(r.target)
      else if(r.type==='attributes')marks(r.target)
      else r.addedNodes.forEach(sweep)
    }
  }).observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:marked})
  // Questions and warnings the browser shows in its own window.
  for(const name of ['confirm','alert','prompt']){
    const ask=window[name].bind(window)
    window[name]=(message,...rest)=>ask(written(String(message)),...rest)
  }
  // Labels drawn on a canvas never enter the page as text.
  const pen=window.CanvasRenderingContext2D?.prototype
  for(const name of pen?['fillText','strokeText','measureText']:[]){
    const draw=pen[name]
    pen[name]=function(label,...rest){return draw.call(this,written(String(label)),...rest)}
  }
  // The page stays hidden for a moment so it does not flash in English first.
  const root=document.documentElement
  root.style.visibility='hidden'
  const show=()=>{root.style.visibility=''}
  setTimeout(show,1500)
  fetch('/locale/es.json').then(reply=>reply.json()).then(table=>{
    loadPhrases(table)
    ready=true
    sweep(root)
  }).finally(show)
}
startLanguage()
