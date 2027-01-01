// Sweep one reference finger. The server sizes and checks from the same cached sweep.
function deviceCircuit(request,size,pair){
  const {vgs,id}=size.predicted,sign=/pfet|pmos/.test(request.model)?-1:1
  const vds=+request.vds,drop=Math.min(vds,0.5),current=size.simulated?.id||id
  const n=v=>String(+v.toPrecision(12)),load=n(drop/current)
  const text=[pair?'* Differential pair':'* Common-source amplifier',
    'Vrail rail 0 '+n(sign*(vds+drop)),'Vbody b 0 '+n(-sign*request.vsb)]
  if(pair)text.push('Vcm cm 0 '+n(vgs),'Vid inp cm dc 0 ac 1','Itail tail 0 '+n(sign*2*current),
    'X1 outn inp tail b '+size.part,'X2 outp cm tail b '+size.part,'R1 rail outn '+load,'R2 rail outp '+load)
  else text.push('Vin in 0 dc '+n(vgs)+' ac 1','X1 out in 0 b '+size.part,'R1 rail out '+load)
  return {kit:request.kit,corner:request.corner,temp:String(request.temp),text:text.join('\n'),
    probes:pair?['outn','outp']:['out'],kind:'op',fields:{},svg:'',result:null}
}
function deviceInput(label,value,change,limit=32){
  const input=el('input'),wrap=el('label',label,'benchField')
  input.value=value
  input.maxLength=limit
  input.autocomplete='off'
  input.oninput=()=>change(input.value.trim())
  wrap.append(input)
  return wrap
}
function deviceError(error){
  const bin=error.message.startsWith('SKY130')?'SKY130 has no model for that length or finger width. ':''
  return el('p',bin+error.message,'caution')
}
function deviceSize(request,lines){
  const host=group('benchResult'),box=group('benchForm'),values={gm:'1',id:'',gm_id:'12'}
  const range=el('small')
  let length=String(lines[0].length),serial=0,pair=false
  const clear=()=>{serial++;host.replaceChildren()}
  function choose(v){
    length=v
    clear()
    const ratios=lines.find(l=>l.length===+v).points.map(p=>p.gm_id)
    range.textContent=say('Simulated gm/Id')+' · '+benchNumber(Math.min(...ratios))+' – '+benchNumber(Math.max(...ratios))+' 1/V'
  }
  const field=(label,key)=>deviceInput(label,values[key],v=>{values[key]=v;clear()})
  const table=({predicted,simulated})=>{
    const measures=[['vgs','VGS','V'],['id','Id','A'],['gm','gm','S'],['gm_id','gm/Id',''],['ft','fT','Hz'],['gain','Gain gm/gds',''],['cgg','Cgg','F']]
    return benchTable(['Reading','Predicted',...simulated?['Simulated']:[]],measures.map(([k,label,unit])=>
      [label,...[predicted,simulated].filter(Boolean).map(r=>benchNumber(r[k],unit)+(k==='gm_id'?' 1/V':''))]))
  }
  async function solve(action){
    const mine=++serial,targets={}
    for(const [k,v] of Object.entries(values)){
      if(v!=='')targets[k]=Number(v.replace(',','.'))*({gm:1e-3,id:1e-6,gm_id:1})[k]
    }
    if(Object.keys(targets).length!==2)return host.replaceChildren(el('p','Enter two values. Leave the third blank.','caution'))
    host.replaceChildren(el('small',action==='check'?'Checking this size with ngspice…':'Sizing…'))
    try{
      const size=await api('device-run',{...request,action,length,targets})
      if(mine!==serial)return
      const {width,fingers,groups}=size
      const split=(groups>1?groups+' '+say('parallel groups of')+' ':'')+fingers+' × '+(+(width/groups/fingers).toPrecision(5))+' µm'
      const use=button('Use in the circuit simulator',()=>{
        benchDraft.cancel?.()
        Object.assign(benchDraft,deviceCircuit(request,size,pair),{title:'',drawing:'',options:null,reports:{},cancel:null})
        openTool('Netlist schematic')
      })
      // A model asked about a design on this kit reads the kept transistors. Each is simulated first.
      const note=el('small')
      const keep=button('Keep for AI requests',async()=>{
        keep.disabled=true
        try{
          deviceKept.rows=await api('device-keep',{...request,length,targets})
          deviceKept.show()
          if(mine===serial)note.textContent='Kept. An AI request for a design on this kit now includes it.' 
        }catch(error){if(mine===serial)host.append(deviceError(error))}
        finally{keep.disabled=false}
      })
      keep.title='Simulates this size and keeps what it gives. An AI request for a design on the same kit then includes it.'
      host.replaceChildren(el('b','W = '+(+width.toPrecision(5))+' µm · '+say('Suggested fingers')+' · '+split),
        table(size),row(button('Check this size',()=>solve('check'),'primary'),
          benchSelect('Circuit',[['cs','Common-source amplifier'],['pair','Differential pair']],pair?'pair':'cs',v=>{pair=v==='pair'}),use,keep),note)
    }catch(error){if(mine===serial)host.replaceChildren(deviceError(error))}
  }
  choose(length)
  box.append(el('strong','Size a transistor'),el('p','Enter two values. Leave the third blank.'),
    group('benchFields',benchSelect('Length (µm)',lines.map(l=>[String(l.length),String(l.length)]),length,choose),
      field('gm (mS)','gm'),field('Id (µA)','id'),field('gm/Id (1/V)','gm_id')),
    row(button('Find width',()=>solve('size'),'primary'),range),host)
  return box
}
function devicePlots(request,{lines,width}){
  const charts=[['gm_id','gm/Id (1/V)',''],['ft','fT','Hz'],['gain','Intrinsic gain gm/gds',''],['vov','Vov = |VGS| − |VTH|','V']]
  return [deviceSize(request,lines),el('p','One '+width+' µm finger per length. fT = gm/(2π Cgg) without wiring. Move over a curve to read it.'),
    ...charts.map(([key,title,unit])=>benchChart({title,unit,log:true,independent:true,xName:'Current density |Id|/W',xUnit:'A/µm',
      lines:lines.map(({length,points},i)=>({name:length+' µm',color:benchInk[i],x:points.map(p=>p.density),y:points.map(p=>p[key])}))}))]
}
// The transistors kept for AI requests, under the tool. The list is the same for every project.
const deviceKept={rows:[],host:null,show(){
  const host=this.host
  if(!host?.isConnected)return
  host.replaceChildren()
  if(!this.rows.length)return
  const drop=async index=>{this.rows=await api('device-forget',index===undefined?{}:{index});this.show()}
  host.append(el('strong','Kept for AI requests'),
    el('p','An AI request for a design on the same kit includes these simulated transistors. The page that shows a request before it is sent lists them under explored_transistors.'),
    benchTable(['Device','L','W','VGS','Id','gm/Id','fT','Gain gm/gds',''],this.rows.map((r,i)=>[
      r.device+' · '+r.corner+' · '+r.temperature_C+' °C',r.L_um+' µm',(+r.W_um.toPrecision(5))+' µm',benchNumber(r.VGS_V,'V'),benchNumber(r.Id_A,'A'),
      benchNumber(r.gm_over_Id_per_V)+' 1/V',benchNumber(r.fT_Hz,'Hz'),benchNumber(r.intrinsic_gain_gm_over_gds),button('Remove',()=>drop(i),'link')])),
    row(button('Remove all',()=>drop(),'link')))
}}
async function deviceTool(c){
  const form=group('benchForm'),host=group('benchResult')
  deviceKept.host=group('benchForm')
  c.append(el('p','Sweep the gate voltage to compare lengths. Then choose a bias and check the width.','placeIntro'),form,host,deviceKept.host)
  api('device-kept').then(rows=>{deviceKept.rows=rows;deviceKept.show()}).catch(()=>{})
  let models
  try{models=await api('device-models')}catch(error){host.append(deviceError(error));return}
  let kit='sky130A',model,corner='tt',temp='27',vds,vsb='0',lengths,serial=0
  const clear=()=>{serial++;host.replaceChildren()}
  function choose(name){
    model=models.find(m=>m.name===name)
    vds=String(model.volts/2)
    lengths=[model.min_l,model.min_l<0.5?0.5:1,model.min_l<0.5?1:2].join(', ')
    clear()
    controls()
  }
  const run=button('Simulate',async()=>{
    const mine=++serial,request={kit,model:model.name,corner,temp,vds,vsb,lengths:lengths.trim().split(/[,\s]+/)}
    run.disabled=true
    host.replaceChildren(group('benchWait',el('progress'),el('span','Sweeping the gate voltage with ngspice…')))
    try{
      const result=await api('device-run',{...request,action:'sweep'})
      if(mine===serial)host.replaceChildren(...devicePlots(request,result))
    }catch(error){if(mine===serial)host.replaceChildren(deviceError(error))}
    finally{run.disabled=false}
  },'primary')
  function controls(){
    const choices=models.filter(m=>m.kit===kit).map(m=>[m.name,(/pfet|pmos/.test(m.name)?'PMOS':'NMOS')+' · '+m.volts+' V'])
    form.replaceChildren(group('benchFields',
      benchSelect('Kit',benchKits.slice(0,-1),kit,v=>{kit=v;choose(models.find(m=>m.kit===kit).name)}),
      benchSelect('Device',choices,model.name,choose),
      benchSelect('Corner',benchCorners.slice(0,-1),corner,v=>{corner=v;clear()}),
      deviceInput('Temperature (°C)',temp,v=>{temp=v;clear()})),
      group('benchFields',deviceInput('|VDS| (V)',vds,v=>{vds=v;clear()}),deviceInput('|VSB| (V)',vsb,v=>{vsb=v;clear()}),
        deviceInput('Lengths (µm)',lengths,v=>{lengths=v;clear()},120)),
      row(run,el('small',model.name+' · '+say('Up to six lengths. Use positive magnitudes for both polarities.'))))
  }
  choose(models[0].name)
}
