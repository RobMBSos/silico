// Optional packages: what is installed, what it takes on disk, and a button to add or remove each one.
const packageSize=bytes=>bytes>=1e12?(bytes/1e12).toFixed(1)+' TB':bytes>=1e9?(bytes/1e9).toFixed(1)+' GB':Math.max(1,Math.round(bytes/1e6))+' MB'
function packagesPart(){
  const host=group('packageList'),note=el('p','','packageNote'),part=group('packages',el('h2','Packages'),
    el('p','Silicø itself is small. These tools are large, so install only the ones you use. Projects and results always stay.','placeIntro'),note,host)
  const meters=new Map()
  part.id='packages'
  host.append(el('p','Checking what is installed…'))
  let timer
  async function act(op,name,b){
    b.disabled=true
    try{await api(op,{name});await load()}
    catch(error){b.disabled=false;$('notice').textContent=error.message}
  }
  function card(p){
    const running=p.job?.state==='running',box=group('packageItem'),head=group('packageHead',el('b',p.name),
      el('span',running?'Installing':p.installed?say('Installed')+' · '+packageSize(p.bytes):say('Not installed')+' · '+say('about')+' '+packageSize(p.gigabytes*1e9),running?'':p.installed?'ok':''))
    box.append(head,el('p',p.use))
    if(running){
      let meter=meters.get(p.key)
      if(!meter){meter=workMeter();meters.set(p.key,meter)}
      const parts=p.job.progress
      // Docker reports layers, the recipes report steps. With neither, the bar only says that it moves.
      meter.show({seconds:p.job.seconds,log:p.job.log,stages:parts?[{label:'Parts ready',done:parts.done,total:parts.total,finished:false}]:[]})
      box.append(meter,row(button('Stop',e=>act('package-stop',p.key,e.target))))
      return box
    }
    meters.delete(p.key)
    if(p.job&&['failed','interrupted'].includes(p.job.state)&&!p.installed)box.append(el('p',p.job.state==='failed'?'The last installation failed. Its messages are below.':'The last installation was interrupted. Install again to continue it.','caution'),detail('Messages',p.job.log||''))
    const actions=row()
    if(p.installed)actions.append(button('Remove',e=>{
      if(confirm(say('Remove this package? Projects and results stay, and you can install it again.')))act('package-remove',p.key,e.target)
    },'link'))
    else actions.append(button('Install',e=>act('package-install',p.key,e.target),'primary'))
    const how=el('code',p.command)
    how.translate=false
    if(!p.installed)actions.append(how)
    box.append(actions)
    return box
  }
  async function load(){
    clearTimeout(timer)
    let found
    try{found=await api('packages')}catch(error){if(part.isConnected)timer=setTimeout(load,3000);return}
    if(!part.isConnected&&host.dataset.ready)return
    host.dataset.ready='1'
    note.textContent=(found.docker?'':say('Docker is not running, so its packages cannot be read or installed.')+' ')+say('Free disk')+': '+packageSize(found.free)+' · '+say('Kept results')+': '+packageSize(found.results)
    note.classList.toggle('caution',!found.docker)
    host.replaceChildren(...found.packages.map(card))
    if(found.packages.some(p=>p.job?.state==='running'))timer=setTimeout(load,1500)
  }
  load()
  return part
}
