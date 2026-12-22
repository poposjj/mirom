'use strict'
const $ = id => document.getElementById(id)
const all = s => [...document.querySelectorAll(s)]
const symbols = {
 info:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5M12 7.5v.25',
 chat:'M21 11.5A9.3 8.5 0 0 1 8 19.2L3 21l1.6-4.8A9.2 8.5 0 1 1 21 11.5ZM8 11.5h.2m3.7 0h.2m3.7 0h.2',
 copy:'M9 8h10q2 0 2 2v9q0 2-2 2H9q-2 0-2-2v-9q0-2 2-2ZM3 15V5q0-2 2-2h10',
 cart:'M2 3h3l3 13h11l3-9H6M10 20a1 1 0 1 1-2 0 1 1 0 1 1 2 0M20 20a1 1 0 1 1-2 0 1 1 0 1 1 2 0',
 stack:'m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5',
 heart:'M12 21 3.8 13A5.9 5.9 0 0 1 12 4.7 5.9 5.9 0 0 1 20.2 13Z',
 zoom:'M16.7 16.7 21 21 M18.5 10.5a8 8 0 1 1-16 0 8 8 0 1 1 16 0 M7 10.5h7 M10.5 7v7',
 grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 down:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',minus:'M4 12h16',
 gear:'M10 3h4l.7 2.2L17 6.5l2.3-.5 2 3.5-1.6 1.7v2l1.6 1.6-2 3.5-2.3-.5-2.3 1.2-.7 2h-4l-.7-2L7 17.8l-2.3.5-2-3.5 1.6-1.6v-2L2.7 9.5l2-3.5 2.3.5 2.3-1.3z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
 search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0 M16 16l5 5',
 star:'M12 2.5l3 6.1 6.8 1-4.9 4.8 1.1 6.8-6-3.2-6 3.2 1.1-6.8-4.9-4.8 6.8-1z',
 globe:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M3 12h18M12 3q8 9 0 18-8-9 0-18',
 chev:'M9 5l7 7-7 7',refresh:'M4 5v5h5M20 19v-5h-5M4 10a8 8 0 0 1 15-2M20 14a8 8 0 0 1-15 2',
 phone:'M8 2.5h8q2 0 2 2v15q0 2-2 2H8q-2 0-2-2v-15q0-2 2-2M10 18.5h4',
 pad:'M6 3h12q2 0 2 2v14q0 2-2 2H6q-2 0-2-2V5q0-2 2-2M11 18h2',
 folder:'M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2z',
 speed:'M3 18a10 10 0 1 1 18 0H3M12 15l5-6M6 12h1M11 7v1',
 check:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6'
}
const svg = name => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+symbols[name]+'"/></svg>'
const icon = n => '<i>'+svg(n)+'</i>'
all('[data-i]').forEach(n=>n.innerHTML=svg(n.dataset.i))
const esc = value => String(value??'').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const norm = t => t.toLowerCase().replace(/xiaomi|小米/g,'mi').replace(/红米/g,'redmi').replace(/至尊版/g,'ultra').replace(/平板/g,'pad').replace(/一加/g,'oneplus').replace(/华为/g,'huawei').replace(/荣耀/g,'honor').replace(/真我/g,'realme').replace(/[^\p{L}\p{N}+]/gu,'')
const kinds={fastboot:'线刷包',recovery:'卡刷包',ota:'增量包',archive:'存档',component:'组件'}
const clock = n => new Date(n*1000).toTimeString().slice(0,5)
const hms = n => {
 if(!(n>=0) || !isFinite(n))return '—'
 const s=Math.floor(n)
 return [Math.floor(s/3600), Math.floor(s/60)%60,s%60].map(x=>String(x).padStart(2,'0')).join(':')
}
const bytes = n => n>=1073741824 ? (n/1073741824).toFixed(2)+' GB' : (n/1048576).toFixed(1)+' MB'
const rate = n => n>=1 ? n.toFixed(2)+' MB/s' : Math.round(n*1024)+' KB/s'
const lineTitle = tag=>/^cdn-\d+$/.test(tag)?'线路 '+tag.slice(4):({archive:'公开网盘',official:'厂商直链',bigota:'BigOTA',hugeota:'HugeOTA',cdnorg:'CDN 原站',aliyun:'阿里云',bn:'BN'}[tag] || tag)
let bridge, models=[], prefs={favorites:[]}, current, page='', rows=[], expanded='', filter='all', favorites=false
let routes=new Map(), indexWarning='', pageWarning='', tab='library', task=null, toastTimer, syncing=false
// 在本次运行中标记新增项。首次显示某个列表时没有可比较的基准。
const addedModels=new Set(), addedRegions=new Set(), addedFiles=new Set(), addedLines=new Set()
const previousVersions=new Map(), checkedPages=new Set()
let epoch=0
const badge='<em class="fresh">新</em>'
const routeKey=(file,line)=>file+'|'+line.tag+'|'+line.host
const send = (action,params={})=>bridge.send(JSON.stringify({action,...params}))
function notify(s){
 $('toast').textContent=s
 $('toast').hidden=false
 clearTimeout(toastTimer)
 toastTimer=setTimeout(()=>$('toast').hidden=true,3400)
}
all('[data-pay]').forEach(button=>button.onclick=()=>{
 const source=button.querySelector('img')
 $('payImage').src=source.src
 $('payImage').alt=$('payTitle').textContent=source.alt
 $('payDialog').showModal()
})
$('payClose').onclick=()=>$('payDialog').close()
$('payDialog').onclick=e=>{if(e.target===$('payDialog'))$('payDialog').close()}
function showTab(name){
 if(name!=='library')dismissGuide()
 if($('payDialog').open)$('payDialog').close()
 tab=name
 for(const e of all('.page')) e.hidden=e.id!==tab
 for(const e of all('nav [data-tab]')) e.classList.toggle('on',e.dataset.tab===tab)
 $('downloads').classList.remove('floating')
 $('library').inert=false
 document.querySelector('nav').inert=false
 $('settings').inert=false
 if(name==='downloads')showQueue()
 mini()
 draw()
}
function floating(){
 showTab('library')
 $('downloads').hidden=false
 $('downloads').classList.add('floating')
 $('library').inert=true
 document.querySelector('nav').inert=true
 $('collapse').focus()
 $('downloads').querySelector('section').scrollTop=0
 mini()
 draw()
}
function syncNote(){
 $('warning').textContent=pageWarning||indexWarning
 $('warning').hidden=!$('warning').textContent
}
function indexedModel(d){
 return {...d,key:norm(d.name),alias:norm([d.name,d.code,...(d.aliases||[]),d.regions?.[0]?.page||''].join(' '))}
}
function savedModels(){
 const local=new Map(models.map(d=>[d.code,d]))
 return prefs.favorites.map(code=>{
   const saved=prefs.favorite_info[code]
   const d=local.get(code)||indexedModel({...saved,code,name:saved?.name||code})
   let brand=saved?.brand
   // 旧版小米、红米和 POCO 共用同一份索引。共享机型按代号只显示一次。
   if(brand==='xiaomi'&&!belongs(d,brand))brand=belongs(d,'redmi')?'redmi':'poco'
   if(!brand&&local.has(code))brand=maker
   return {...d,brand,alias:d.alias+norm(brand?manufacturer(brand)+wordmarks[brand]:'')}
 })
}
function renderDevices(){
 const q=norm($('query').value)
 const list=favorites?savedModels():models
 const visible=q?list.filter(d=>d.alias.includes(q)):list
 if(q)visible.sort((a,b)=>Number(b.key===q)-Number(a.key===q)||Number(b.key.startsWith(q))-Number(a.key.startsWith(q)))
 $('heading').textContent=favorites?'我的收藏':maker==='xiaomi'?'选择机型':manufacturer(maker)+' 机型'
 $('query').placeholder=favorites?'搜索收藏的机型或代号':'搜索'+manufacturer(maker)+'机型或代号'
 $('count').textContent=visible.length
 $('models').innerHTML=visible.map(d=>{
   const selected=current?.code===d.code, saved=prefs.favorites.includes(d.code)
   const description=favorites?(d.brand?wordmarks[d.brand]+' · '+(d.display||d.code):'本地目录暂未收录'):
     (d.display||d.code)+'　·　'+(d.display==='第三方存档'?'按型号查看':plusFamily()?'版本目录':d.regions.length+' 个地区')
   const code=esc(d.code),name=esc(d.name)
   const hint=saved?'取消收藏':'收藏'
   return '<div class="deviceRow"><button class="model '+(selected?'on':'')+'" data-code="'+code+'" title="'+name+'">'+
     '<span class="device">'+icon(/pad|平板/i.test(d.name)?'pad':'phone')+'</span><span><b>'+name+'</b><small>'+esc(description)+'</small></span>'+
     (addedModels.has(d.code)?badge:'')+'</button>'+
     '<button class="rowStar icon '+(saved?'filled':'')+'" data-star="'+code+'" aria-pressed="'+saved+'" aria-label="'+hint+' '+name+'" title="'+hint+'">'+icon('star')+'</button></div>'
 }).join('')||'<div class="empty">'+(favorites&&!q?'点击机型旁的星标，收藏会显示在这里':'未找到机型，可尝试输入设备代号')+'</div>'
 $('fav').disabled=!current
 $('fav').classList.toggle('filled',prefs.favorites.includes(current?.code))
 $('fav').setAttribute('aria-pressed',String($('fav').classList.contains('filled')))
 $('fav').title=$('fav').classList.contains('filled')?'取消收藏':'收藏当前机型'
 $('fav').setAttribute('aria-label',$('fav').title)
}
function openModel(code){
 const device=models.find(d=>d.code===code)
 if(device){
   pendingFavorite=''
   choose(device)
   return
 }
 const saved=savedModels().find(d=>d.code===code)
 if(saved?.brand)switchBrand(saved.brand,code)
 else notify('本地目录暂未收录此机型，请刷新对应品牌的目录')
}
function choose(device,target,fresh=false){
 if(!device)return
 current=device
 const region=device.regions.find(r=>r.page===target)||device.regions[0]
 const change=page!==region.page
 page=region.page
 $('region').innerHTML=device.regions.map(r=>'<option value="'+esc(r.page)+'">'+esc(regionText(r.name))+(addedRegions.has(r.page)?' · 新增':'')+'</option>').join('')
 $('region').value=page
 $('name').textContent=device.name
 $('name').title=device.name
 $('code').textContent=device.display?device.display+'　·　'+(device.display==='第三方存档'?'请核对设备型号与地区':plusFamily()?'正在读取版本':device.regions.length+' 个地区'):'设备代号  '+device.code+'　·　'+device.regions.length+' 个地区'
 if(change){
   rows=[]; expanded='';filter='all';market='全部地区';pageWarning=''
   $('version').value=''
   $('versions').innerHTML='<div class="empty">正在同步版本记录…</div>'
   $('rowCount').textContent=''
   $('versions').scrollTop=0
   syncNote()
 }
 renderDevices()
 const regionCount=device.regions.filter(r=>addedRegions.has(r.page)).length
 if(regionCount)$('code').textContent+='（新增 '+regionCount+'）'
 send('versions',{page,fresh:fresh||(epoch>0&&!checkedPages.has(page))})
}
function panel(r){
 const info=routes.get(r.file)
 const cloud=info?.backup?'<button class="text cloudBackup">夸克网盘备用 ↗</button>':''
 if(isExternal(r))return '<div class="route-panel outside"><div class="file">'+esc(r.kind==='archive'&&r.version==='查看来源页'?'':r.file)+'</div><div>'+esc(r.note||info?.note)+'。点击“来源页”将在浏览器中打开。'+cloud+'</div></div>'
 let detail=''
 if(info?.error) detail='<span>'+esc(info.error)+'</span><button class="text reload">重新读取</button>'
 else if(!info) detail='正在读取下载线路…'
 else {
  detail='<b>'+info.routes.length+' 条线路</b>'+info.routes.map(line=>{
    const job=byFile.get(r.file)
    const test=job?.speed?.find(x=>x.tag===line.tag)
    const best=job?.winner===line.tag
    const suffix=test?(!test.ok?' · 不可用':test.sampled?' · 分片 '+rate(test.stall_kbps/1024):''):''
    return '<span class="route '+(best?'best':'')+'" title="'+esc(line.host)+'">'+esc(lineTitle(line.tag)+suffix)+(addedLines.has(routeKey(r.file,line))?badge:'')+'</span>'
  }).join('')
 }
 return '<div class="route-panel"><div class="file">'+esc(r.file)+'</div><div class="lines">'+detail+'</div><div class="hint">'+(info?.warning?'当前显示缓存。':'')+(info?.sha256?'下载后校验 SHA-256。':info?.md5?'完整 MD5 可用。':'')+(r.drive?'第三方公开镜像，受网盘配额限制。':r.origin?esc(r.origin)+' · ':'')+(!info?.routes?.length?'':info.routes.length===1?'单线路分段下载，按实际速度调整连接。':'下载时自动比较可用线路，测速分片计入进度。')+(r.brand?'<button class="text origin">来源页</button>':'')+cloud+'</div></div>'
}
function requestRoutes(r,fresh=false){
 if(!r||r.external)return
 const old=routes.get(r.file)
 if(!fresh && old?.epoch===epoch && !old.error)return
 fresh=fresh||epoch>0
 send('routes',{page,file:r.file,fresh})
}
const hasDirect=r=>!isExternal(r)&&!!(routes.get(r.file)?.routes?.length||r.known)
function visibleRows(){
 const q=norm($('version').value)
 return rows.filter(r=>(!marketFilter()||market==='全部地区'||r.region===market||r.markets?.includes(market))&&(filter==='all'||filter===r.kind||filter==='direct'&&hasDirect(r)) && norm(r.version+' '+r.file+' '+r.channel).includes(q))
}
function renderVersions(){
 const list=visibleRows()
 $('rowCount').textContent=list.length+(rows.some(r=>r.kind==='component')?' 个组件':plusFamily()||rows[0]?.kind==='archive'?' 条记录':' 个刷机包')
 const direct=!miFamily()&&rows.some(hasDirect)&&(plusFamily()||rows.some(isExternal))
 if(filter==='direct'&&!direct){filter='all';return updateList()}
 document.querySelector('[data-kind="direct"]').hidden=!direct
 all('[data-kind]').forEach(b=>b.classList.toggle('on',b.dataset.kind===filter))
 const offset=$('versions').scrollTop
 $('versions').innerHTML=list.map(r=>{
  const open=expanded===r.file
  const name=esc(r.version)
  const busy=inProgress(r.file), outside=isExternal(r), pending=vendorWait.has(r.file)
  const label=r.android?'Android '+esc(r.android)+' · ':''
  const badgeText=outside?'来源页':hasDirect(r)?'直链':kinds[r.kind]
  return '<article class="record '+(open?'expanded':'')+'" data-file="'+esc(r.file)+'"><div class="cols version"><input class="pick" type="checkbox" aria-label="选择 '+name+' '+kinds[r.kind]+'" '+(busy||outside?'disabled':cart.has(r.file)||pending?'checked':'')+'><button class="details" aria-expanded="'+open+'" title="查看文件和所有下载线路">'+icon('chev')+'<span><b>'+name+'</b><small>'+(addedFiles.has(r.file)?badge:'')+label+esc(r.channel)+'</small></span></button><span class="badge '+r.kind+'">'+(r.brand&&plusFamily()?badgeText:kinds[r.kind])+'</span><span>'+esc(r.size)+'</span><span>'+esc(r.date)+'</span><button class="get '+(outside?'outside':'')+'" '+(pending?'disabled':'')+'>'+(outside?'来源页 ↗':pending?'核对中':icon('down')+(busy?'查看':'下载'))+'</button></div>'+(open?panel(r):'')+'</article>'
 }).join('') || '<div class="empty">没有符合条件的版本</div>'
 $('versions').scrollTop=offset
 reflectCart()
}
function updateList(){
 const choices=visibleRows()
 const r=choices[0]
 expanded=r?.file||''
 requestRoutes(r)
 renderVersions()
 $('versions').scrollTop=0
}
function showReferences(groups){
 const list=$('siteList')
 list.replaceChildren()
 for(const [group,sites] of Object.entries(groups)){
   const title=document.createElement('dt')
   title.textContent=group
   const links=document.createElement('dd')
   for(const site of sites){
     const button=document.createElement('button')
     button.textContent=site
     button.title='在系统浏览器中打开 '+site
     button.onclick=()=>send('reference',{group,site})
     links.append(button)
   }
   list.append(title,links)
 }
 $('siteCount').textContent=list.querySelectorAll('button').length+' 个站点'
}
$('copyQQ').onclick=()=>send('copyQQ')
function reflectSettings(){
 const busy=activeJobs().length>0
 for(const id of ['folder','reset','limiter','limit','saveLimit']) $(id).disabled=!!busy
 $('locked').hidden=!busy
 $('path').textContent=prefs.folder
 $('limiter').checked=prefs.limit>0
 $('limitRow').hidden=!prefs.limit
 $('limit').value=prefs.limit||2
}
let cloudCheck=null
function submitFiles(entries,batch=false){
 const items=entries.map(({page,row,retry})=>({page,file:row.file,retry,drive:row.drive}))
 const commit=()=>batch?send('batch',{items}):send('start',items[0])
 const archives=items.filter(x=>x.drive)
 if(!archives.length)return commit()
 if(cloudCheck||$('confirmArchive').open)return notify('正在核对上次选择的网盘文件')
 cloudCheck={archives,commit}
 notify('正在核对网盘下载权限…')
 send('checkCloud',{items:archives})
}
function finishCloud(direct){
 if(!cloudCheck)return
 if($('toast').textContent==='正在核对网盘下载权限…')$('toast').hidden=true
 const {archives,commit}=cloudCheck
 cloudCheck=null
 for(const item of archives)if(direct.includes(item.drive))item.directCloud=item.drive
 const confirm=archives.filter(x=>!x.directCloud)
 if(!confirm.length)return commit()
 const dialog=$('confirmArchive')
 $('archiveCount').textContent=confirm.length===1?confirm[0].file:'本次选择中有 '+confirm.length+' 份存档需要确认。'
 $('getArchive').onclick=()=>{
   for(const item of confirm)item.archiveConfirmed=item.drive
   dialog.close()
   commit()
 }
 $('backArchive').onclick=()=>dialog.close()
 dialog.onclose=()=>{$('getArchive').onclick=null}
 dialog.showModal()
}
function start(row,regionPage){
 submitFiles([{page:regionPage,row}])
}
function results(){
 const max=Math.max(1,...task.speed.map(s=>s.stall_kbps||0))
 const lines=task.lines||routes.get(task.row.file)?.routes||[]
 const saved=task.speed.reduce((n,v)=>n+(v.sampled||0),0)
 const measured=task.speed.filter(v=>v.sampled||!v.ok).length
 $('reuse').textContent=saved?'已计入下载 '+(saved<1048576?Math.round(saved/1024)+' KB':bytes(saved)):task.done?'':'核对文件并比较可用线路'
 $('winner').textContent=task.winner?'已选用 '+lineTitle(task.winner):task.done?'':measured+' / '+lines.length+' 已测'
 $('results').innerHTML=lines.map(line=>{
   const r=task.speed.find(v=>v.tag===line.tag)
   let value=r&&!r.ok?(r.err?.match(/HTTP \d+/)?.[0]||'不可用'):r?.sampled?rate(r.stall_kbps/1024):(task.done||task.winner?'未采样':'检测中…')
   const sample=r?.sampled?'<small title="分片请求速度，含建立连接的时间，扣除等待限速配额的时间">'+r.lanes+' 连接采样</small>':''
   const good=task.winner===line.tag
   return '<div class="result '+(good?'good':'')+'" title="'+esc(r?.err||line.host)+'"><span>'+esc(lineTitle(line.tag))+(addedLines.has(routeKey(task.row.file,line))?badge:'')+(good?'　✓':'')+sample+'</span><div class="bar"><div style="width:'+(r?.ok&&r.sampled?r.stall_kbps/max*100:0)+'%"></div></div><span>'+esc(value)+'</span></div>'
 }).join('')||'暂未取得可用线路'
}
function recordDecision(task,choice){
 const old=task.choice
 if(!choice?.seq||choice.seq<=(old?.seq||0))return
 task.choice=choice
 if(!old||choice.reason==='initial')return
 const switched=choice.tag!==old.tag
 const reason={stall:'连续 3 秒无写入',budget:'重新分配多任务连接',trial:'尝试增加连接',rollback:'提速不足 8%，回退',errors:'发生重试，减少连接',
               slow:'持续低速',failure:'请求失败'}[choice.reason]||'调整连接'
 const label=switched?'切到 '+lineTitle(choice.tag):old.conns+' → '+choice.conns
 const detail=switched?lineTitle(old.tag)+' → '+lineTitle(choice.tag)+'，目标 '+choice.conns:label
 task.events.push({at:choice.elapsed,switched,label,tip:reason+' · '+detail})
}
function outcome(task,r){
 return r.error || (r.cancelled?(r.resumable?'下次将自动续传':'任务已停止'):
   r.mode==='verify_only'&&!r.ok?'同名文件未通过校验，已保留原件。请更换目录或移走原件。':
   r.verification==='failed'?'校验失败，请勿使用该文件。':
   r.ok?(r.verification==='passed'?(r.full_sha256?'SHA-256 一致':r.full_md5?'完整 MD5 一致':'文件名 MD5 前缀一致'):'文件已保存，来源未提供可核对的校验值'):
   task.speed.length&&!task.speed.some(x=>x.ok)?'所有线路均不可用，请稍后重试。':'请查看下方任务日志')
}
function message(raw){
 const e=JSON.parse(raw)
 switch(e.type){
 case 'cloudChecked':finishCloud(e.direct);break
 case 'presence':
   $('presenceToggle').checked=e.enabled
   $('presenceToggle').disabled=!e.available
   $('presenceState').textContent=e.status
   break
 case 'init':
   prefs=e.prefs
   countries=e.countries||{}
   initBrands(e.guide)
   restoreHistory(e.history||[])
   $('ver').textContent='v'+e.version
   $('aboutVer').textContent='v'+e.displayVersion
   $('contactQQ').textContent=e.contactQQ
   showReferences(e.references)
   reflectSettings();break
 case 'preferences':
   prefs=e.prefs;reflectSettings();renderDevices();break
 case 'index':{
   if(e.brand&&e.brand!==maker)break
   const before=page||prefs.last_by_brand?.[maker]||(maker==='xiaomi'?prefs.last:'')
   e.devices=e.devices.filter(d=>belongs(d))
   if(!e.devices.length){
     indexWarning='暂无该品牌的机型记录，请刷新';syncing=false;syncNote();renderDevices();break
   }
   if(!e.cached&&!e.warning){
     epoch++
     checkedPages.clear()
     const previous=new Map(models.map(d=>[d.code,d]))
     if(previous.size)for(const d of e.devices){
       const prior=previous.get(d.code)
       if(!prior)addedModels.add(d.code)
       else for(const r of d.regions)if(!prior.regions.some(v=>v.page===r.page))addedRegions.add(r.page)
     }
   }
   models=e.devices.map(indexedModel)
   const wanted=models.find(d=>d.code===pendingFavorite)
   if(pendingFavorite&&!wanted){
     renderDevices()
     if(!e.cached||e.warning||e.snapshot){
       indexWarning='该收藏暂未收录，请刷新目录或选择其他机型'
       $('syncState').textContent='未找到收藏机型'
       syncing=false;syncNote()
     }
     return
   }
   pendingFavorite=''
   const pick=wanted||models.find(d=>d.regions.some(r=>r.page===before))||models.find(d=>d.code===makers[maker][3]||d.name===makers[maker][3])||models[0]
   models.sort((a,b)=>Number(b.code===pick.code)-Number(a.code===pick.code)||Number(addedModels.has(b.code))-Number(addedModels.has(a.code)))
   $('syncState').textContent=(e.source||'XiaomiROM')+' · '+(e.cached||e.warning?'本地缓存':'同步于 '+clock(e.stamp))
   indexWarning=e.warning||''
   syncNote()
   syncing=!e.cached
   choose(pick,before,!e.cached)
   break
 }
 case 'versions':{
   if(e.path!==page)break
   pageWarning=e.warning||'';syncNote()
   const previous=previousVersions.get(page)
   if(!e.cached&&!e.warning){
     checkedPages.add(page)
     if(previous)for(const row of e.rows)if(!previous.has(row.file))addedFiles.add(row.file)
   }
   rows=e.rows
   regionOptions()
   for(const kind of ['recovery','fastboot'])document.querySelector('[data-kind="'+kind+'"]').hidden=plusFamily()||!miFamily()&&!rows.some(r=>r.kind===kind)
   if(filter!=='all'&&filter!=='direct'&&!rows.some(r=>r.kind===filter))filter='all'
   previousVersions.set(page,new Set(rows.map(row=>row.file)))
   document.querySelector('[data-kind="ota"]').hidden=!rows.some(r=>r.kind==='ota')
   if(!rows.some(r=>r.file===expanded))updateList()
   else {
     const open=rows.find(r=>r.file===expanded)
     requestRoutes(open,!e.cached && syncing)
     renderVersions()
   }
   if(!e.cached||e.warning)syncing=false
   break
 }
 case 'routes':{
   const previous=routes.get(e.file)
   if(previous?.routes&&!e.cached&&!e.warning){
     const keys=new Set(previous.routes.map(line=>routeKey(e.file,line)))
     for(const line of e.routes){
       const key=routeKey(e.file,line)
       if(!keys.has(key))addedLines.add(key)
     }
   }
   if(e.forTask&&previous?.backup)e.backup=true
   e.epoch=epoch
   routes.set(e.file,e)
   if(!e.forTask&&(!e.cached||e.warning||e.snapshot))checkedVendor(e.file,!e.external&&e.routes.length>0&&!e.warning)
   if(e.external&&cart.delete(e.file))reflectCart()
   if(e.forTask && transfers.has(e.id))transfers.get(e.id).lines=e.routes
   if(e.file===expanded||plusFamily()&&rows.some(r=>r.file===e.file))renderVersions()
   if(task && e.file===task.row.file)results()
   document.body.dataset.ready='yes'
   break
 }
 case 'failure':
   if(e.action==='index'&&e.path!==(miFamily()?'/series/':'@'+maker))return
   if(e.action==='index'){
     indexWarning=e.message;syncing=false;$('syncState').textContent='同步失败'
     if(!models.length&&!favorites)$('models').textContent='暂无机型，请刷新'
   }else if(e.action==='versions'&&e.path===page){
     syncing=false;pageWarning=e.message
     if(!rows.length)$('versions').innerHTML='<div class="empty">请切换地区或点击下方刷新</div>'
   }else if(e.action==='routes'){
     routes.set(e.file,{error:e.message});checkedVendor(e.file,false);renderVersions()
   }
   syncNote();break
 case 'queued':acceptJobs(e);break
 case 'cleared':clearArchived();break
 case 'stage':case 'speed':case 'log':case 'meta':case 'progress':
 case 'paused':case 'stopping':case 'done':transferEvent(e);break
 case 'notice':notify(e.message);break
 }
}
let windowSec=60, pointer=null
// 线路优先占用标签空间。密集事件仍可在虚线处查看详情。
function drawDecisions(c,events,x,w,h){
 const occupied=[]
 let near=null,distance=10
 for(const event of events){
   const cx=x(event.at), delta=Math.abs(cx-pointer)
   if(pointer!==null && delta<distance){near=event;distance=delta}
   const color=event.switched?'#7950bf':'#137e7a'
   c.setLineDash([3,3])
   c.fillStyle=color+'80';c.fillRect(cx-1.5,18,3,3)
   c.beginPath();c.moveTo(cx,21);c.lineTo(cx,h-24)
   c.strokeStyle=color+'70';c.lineWidth=1;c.stroke();c.setLineDash([])
   const width=Math.min(118,c.measureText(event.label).width+12)
   const start=Math.max(44,Math.min(w-14-width,cx-width/2))
   if(occupied.some(([a,b])=>start<b+4&&start+width>a-4))continue
   occupied.push([start,start+width])
   c.fillStyle=event.switched?'#f2ecfd':'#e6f5f3'
   c.beginPath();c.roundRect(start,0,width,17,5);c.fill()
   c.fillStyle=color;c.fillText(event.label,start+width/2,12,width-10)
 }
 return near
}
function draw(){
 const canvas=$('chart'),box=canvas.getBoundingClientRect()
 if(!task||box.width<90||box.height<45)return
 const ratio=window.devicePixelRatio||1,w=box.width,h=box.height
 canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio)
 const c=canvas.getContext('2d')
 c.scale(ratio,ratio)
 const pts=task.points, end=pts.at(-1)?.[0]||0
 const right=Math.max(end,windowSec||10), left=windowSec?Math.max(0,right-windowSec):0
 const visible=windowSec?pts.slice(-250).filter(p=>p[0]>=left):pts
 const events=task.events.filter(v=>v.at>=left&&v.at<=right).sort((a,b)=>b.switched-a.switched)
 $('switchKey').hidden=!events.some(v=>v.switched)
 $('adjustKey').hidden=!events.some(v=>!v.switched)
 const top=Math.max(1,Math.ceil(Math.max(visible.reduce((m,p)=>Math.max(m,p[1]),0),task.avg||0)*1.15))
 const x=t=>48+(t-left)/(right-left)*(w-67), y=v=>h-24-v/top*(h-(events.length?46:38))
 function line(x1,y1,x2,y2,color,width=1){
   c.beginPath();c.moveTo(x1,y1);c.lineTo(x2,y2);c.strokeStyle=color;c.lineWidth=width;c.stroke()
 }
 c.font='11px '+getComputedStyle(document.body).fontFamily
 c.fillStyle='#838b99';c.textAlign='right'
 for(let j=0;j<5;j++){
   const n=j*top/4
   line(48,y(n),w-19,y(n),'#e9edf2')
   c.fillText(Number(n.toFixed(top>10?1:2)),40,y(n)+4)
 }
 c.textAlign='center'
 for(let j=0;j<6;j++){
   const t=left+j*(right-left)/5
   c.fillText(t>=3600?hms(t):hms(t).slice(-5),x(t),h-5)
 }
 $('graphWait').hidden=!!visible.length
 if(!visible.length){
   $('hover').hidden=true
   $('graphWait').textContent=task.done?'本次没有传输速度采样':'传输开始后显示速度曲线'
   return
 }
 c.beginPath()
 for(const p of visible)c.lineTo(x(p[0]),y(p[1]))
 c.lineJoin='round';c.lineWidth=2;c.strokeStyle='#f26721';c.stroke()
 c.lineTo(x(visible.at(-1)[0]),h-24);c.lineTo(x(visible[0][0]),h-24)
 const g=c.createLinearGradient(0,12,0,h-24)
 g.addColorStop(0,'#ff752951');g.addColorStop(1,'#ff752905');c.fillStyle=g;c.fill()
 c.setLineDash([5,4]);line(48,y(task.avg),w-19,y(task.avg),'#6583b9',1.5);c.setLineDash([])
 const near=drawDecisions(c,events,x,w,h)
 let p=visible.at(-1)
 if(pointer!==null){
   const at=near?x(near.at):pointer
   p=visible.reduce((best,i)=>Math.abs(x(i[0])-at)<Math.abs(x(best[0])-at)?i:best,p)
   line(at,near?20:10,at,h-24,'#acb5c3')
   const tip=$('hover')
   tip.textContent=hms(near?.at??p[0])+'  '+rate(p[1])+(near?'  ·  '+near.tip:'')
   tip.hidden=false
   const half=tip.offsetWidth/2
   tip.style.left=Math.max(half,Math.min(w-half,at))+'px'
 }
 c.beginPath();c.arc(x(p[0]),y(p[1]),3.5,0,Math.PI*2);c.fillStyle='#eb550e';c.fill()
}
new ResizeObserver(()=>draw()).observe($('plot'))
$('chart').onmousemove=e=>{pointer=e.offsetX;draw()}
$('chart').onmouseleave=()=>{pointer=null;$('hover').hidden=true;draw()}
all('[data-window]').forEach(b=>b.onclick=()=>{
 windowSec=Number(b.dataset.window)
 all('[data-window]').forEach(v=>v.classList.toggle('on',v===b)); draw()
})
all('[data-tab]').forEach(b=>b.onclick=()=>showTab(b.dataset.tab))
$('collapse').onclick=()=>showTab('library')
$('mini').onclick=()=>{const list=activeJobs(); if(list.length===1)openDetail(list[0].id,true);else showTab('downloads')}
$('models').onclick=e=>{
 const star=e.target.closest('[data-star]')
 if(star)return send('favorite',{code:star.dataset.star})
 const code=e.target.closest('[data-code]')?.dataset.code
 if(code)openModel(code)
}
$('query').oninput=()=>{dismissGuide();renderDevices();$('models').scrollTop=0}
$('query').onkeydown=e=>{if(e.key==='Enter')$('models').querySelector('button')?.click()}
$('region').onchange=()=>{
 if(marketFilter()){market=$('region').value;updateList()}
 else choose(current,$('region').value)
}
$('fav').onclick=()=>current&&send('favorite',{code:current.code})
for(const id of ['stars','all'])$(id).onclick=()=>{
 dismissGuide()
 if(favorites!==(id==='stars'))$('query').value=''
 favorites=id==='stars'
 $('stars').classList.toggle('on',favorites);$('all').classList.toggle('on',!favorites)
 $('models').scrollTop=0
 renderDevices()
}
$('version').oninput=updateList
all('[data-kind]').forEach(b=>b.onclick=()=>{filter=b.dataset.kind;updateList()})
$('versions').onclick=e=>{
 const article=e.target.closest('.record')
 if(!article)return
 const r=rows.find(r=>r.file===article.dataset.file)
 if(e.target.closest('.pick')){selectRow(r,e.target.checked);reflectCart();return}
 if(e.target.closest('.cloudBackup'))return send('backup',{page,file:r.file})
 if(e.target.closest('.origin')||(isExternal(r)&&e.target.closest('.get')))return send('source',{page,file:r.file})
 if(e.target.closest('.get')){
   if(inProgress(r.file))return openDetail(byFile.get(r.file).id,true)
   if(plusFamily()&&!routes.get(r.file)?.routes?.length){expanded=r.file;checkVendor(r,'start');renderVersions();return}
   return start(r,page)
 }
 if(e.target.closest('.reload')){requestRoutes(r,true);renderVersions();return}
 if(!e.target.closest('.version'))return
 expanded=expanded===r.file?'':r.file
 if(expanded)requestRoutes(r)
 renderVersions()
}
$('refresh').onclick=()=>{
 if(syncing)return
 syncing=true
 $('syncState').textContent='正在同步…'
 send('sync')
}
$('pause').onclick=()=>send('pause',{id:task.id})
$('cancel').onclick=()=>send('cancel',{id:task.id})
$('retry').onclick=()=>submitFiles([{retry:task.id,page:task.page,row:task.row}])
for(const id of ['reset','folder'])$(id).onclick=()=>send(id)
all('.open').forEach(b=>b.onclick=()=>send('open',{id:!$('task').hidden&&tab!=='settings'?task?.id:null}))
function presenceDialog(ask){
 $('presenceAgree').hidden=!ask
 $('presenceBack').textContent=ask?'暂不开启':'知道了'
 $('presenceDialog').showModal()
}
$('presenceToggle').onchange=()=>{
 if($('presenceToggle').checked){
   $('presenceToggle').checked=false
   presenceDialog(true)
 }else send('presence',{enabled:false})
}
$('presenceInfo').onclick=()=>presenceDialog(false)
$('presenceBack').onclick=()=>$('presenceDialog').close()
$('presenceAgree').onclick=()=>{
 $('presenceDialog').close()
 send('presence',{enabled:true})
}
$('limiter').onchange=()=>{
 $('limitRow').hidden=!$('limiter').checked
 if(!$('limiter').checked)send('limit',{value:0})
 else {$('limit').value=2;$('limit').focus();$('limit').select();send('limit',{value:2})}
}
$('saveLimit').onclick=()=>{
 if(!$('limit').value||!$('limit').reportValidity())return
 send('limit',{value:Number($('limit').value)})
}
$('limit').onkeydown=e=>{if(e.key==='Enter')$('saveLimit').click()}
bindQueue()
document.onkeydown=e=>{
 if(document.querySelector("dialog[open]"))return
 if(e.key==='Escape')dismissGuide()
 if(e.key==='Escape'&&$('downloads').classList.contains('floating'))showTab('library')
 else if(e.key==='Escape'&&tab==='downloads'&&!$('task').hidden)showQueue()
 if(e.ctrlKey&&e.key.toLowerCase()==='k'){e.preventDefault();showTab('library');$('query').select()}
}
document.fonts.ready.then(()=>draw())
new QWebChannel(qt.webChannelTransport,channel=>{
 bridge=channel.objects.app
 bridge.updateUI.connect(message)
 send('ready')
})
