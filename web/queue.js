'use strict'
// 一个 group 代表一次提交。文件事件只更新自己的 id，详情页始终绑定用户选中的文件。
const cart=new Map(), transfers=new Map(), groups=new Map(), byFile=new Map()
const activeJobs=()=>[...transfers.values()].filter(j=>!j.done)
const inProgress=file=>byFile.has(file)&&!byFile.get(file).done
const stages={queued:'等待下载',fetch:'获取最新线路',probe:'核对线路',sample:'边下边测速',tune:'选择线路',download:'正在下载',verify:'校验文件'}
const status=j=>j.done?(j.result.cancelled?'已取消':j.result.ok?(j.result.mode==='verify_only'?'已有文件校验通过':'下载完成'):'未完成'):
 j.stopping?'正在停止':j.paused?'已暂停':stages[j.stage]||j.label||'准备中'
const speedOf=j=>j.done||j.paused||j.stopping||j.stage==='verify'?0:j.progress?.speed||0
const percent=j=>j.result?.ok?100:j.progress?.pct||0
const canPause=j=>!j.stopping&&['queued','download','sample'].includes(j.stage)
const dateLabel=seconds=>new Date(seconds*1000).toLocaleString('zh-CN',{hour12:false})
let past=false
function sizeEstimate(text){
 const match=/([\d.]+)\s*([KMG])i?B/i.exec(text||'')
 return match?Math.round(Number(match[1])*1024**(' KMG'.indexOf(match[2].toUpperCase()))):0
}
// 服务端确认长度后，列表、详情与历史统一用同一份字节数。目录标称值只用于预估。
const measuredSize=j=>j.progress?.total||j.size||j.row.exact||0
function transferSize(j){
 const total=measuredSize(j)
 if(total)return bytes(total)
 return sizeEstimate(j.row.size)?'约 '+j.row.size:'待确认'
}
function selectRow(row,checked){
 if(inProgress(row.file)||isExternal(row))return
 if(!checked&&vendorWait.has(row.file)){vendorWait.delete(row.file);drainChecks()}
 if(checked&&plusFamily()&&!routes.get(row.file)?.routes?.length){
  checkVendor(row,'select');return
 }
 if(checked)cart.set(row.file,{page,row,title:current.name+' · '+(row.region||current.regions.find(r=>r.page===page).name)})
 else cart.delete(row.file)
}
function reflectCart(){
 const available=visibleRows().filter(r=>!inProgress(r.file)&&!isExternal(r))
 const count=available.filter(r=>cart.has(r.file)||vendorWait.has(r.file)).length
 $('pickAll').checked=count>0&&count===available.length
 $('pickAll').indeterminate=count>0&&count<available.length
 $('pickAll').disabled=!available.length
 const pending=[...vendorWait.values()].filter(v=>v.act==='select').length
 $('cartBar').hidden=!cart.size&&!pending
 $('cartView').disabled=!cart.size
 $('batch').disabled=$('cartStart').disabled=!!pending||!cart.size
 $('picked').textContent='已选 '+cart.size+' 个'+(pending?' · 核对 '+pending+' 个':'')
 const entries=[...cart.values()]
 const sizes=entries.map(v=>v.row.exact||sizeEstimate(v.row.size))
 const total=sizes.every(Boolean)?'约 '+bytes(sizes.reduce((a,b)=>a+b,0)):''
 $('pickedSize').textContent=total
 if(!$('cartDialog').open)return
 if(!entries.length){$('cartDialog').close();return}
 $('cartTotal').textContent='共 '+cart.size+' 个文件　'+total
 $('pickedRows').innerHTML=entries.map(({row,title})=>
   '<div class="row"><div class="grow"><b>'+esc(title)+'</b><small>'+esc(row.version)+' · '+kinds[row.kind]+' · '+esc(row.size)+'</small></div>'+
   '<button class="text" data-remove="'+esc(row.file)+'">移除</button></div>').join('')
}
function submitCart(){
 if(!cart.size)return
 $('cartDialog').close()
 submitFiles([...cart.values()],true)
}
function remember(info,archived=false){
 const title=info.title.replace(' · 按型号查看','')
 const j={...info,title,points:[],events:[],logs:[],speed:[],winner:info.result?.selected||'',paused:false,
          done:archived,archived,avg:info.progress?.avg||0,peak:info.progress?.peak||0,stage:'queued',limit:prefs.limit}
 transfers.set(j.id,j)
 if(!archived||!byFile.has(j.row.file))byFile.set(j.row.file,j)
 if(!groups.has(j.group))groups.set(j.group,[])
 groups.get(j.group).push(j)
 return j
}
function restoreHistory(items){
 for(const i of items)remember(i,true)
 for(const list of groups.values())list.sort((a,b)=>a.position-b.position)
 past=!!items.length
 mini()
}
function clearArchived(){
 for(const [id,list] of groups){
   if(!list.every(j=>j.done))continue
   for(const j of list){
     transfers.delete(j.id)
     if(byFile.get(j.row.file)===j)byFile.delete(j.row.file)
   }
   groups.delete(id)
 }
 if(task?.done&&!transfers.has(task.id))task=null
 showQueue()
 renderVersions()
}
function acceptJobs(e){
 for(const info of e.jobs){remember(info);cart.delete(info.row.file)}
 past=false
 renderVersions();reflectSettings();mini()
 if(e.batch)showTab('downloads')
 else openDetail(e.jobs[0].id,true)
}
function mini(){
 const list=activeJobs()
 $('mini').hidden=!list.length||tab!=='library'||!$('downloads').hidden
 $('dot').hidden=!list.length
 $('miniText').textContent=new Set(list.map(j=>j.group)).size+' 个任务 · '+rate(list.reduce((n,j)=>n+speedOf(j),0))
}
function summary(list){
 let speed=0,complete=0,done=0,total=0,ended=0,finished=0,waiting=0,paused=0,known=true,estimated=false
 for(const j of list){
   speed+=speedOf(j)
   const actual=measuredSize(j)
   const size=actual||sizeEstimate(j.row.size)
   if(!actual)estimated=true
   known=known&&size>0
   total+=size
   done+=j.result?.ok?size:j.progress?.done||0
   if(j.done){ended++;finished=Math.max(finished,j.finished||0);if(j.result.ok)complete++}
   else if(j.paused)paused++
   else if(j.stage==='queued')waiting++
 }
 const count=list.length,closed=ended===count,active=count-ended-waiting-paused
 const pct=known&&total?done/total*100:list.reduce((a,j)=>a+percent(j),0)/count
 const label=count===1?status(list[0]):closed?(complete===count?'全部完成':complete+' 个完成 · '+(count-complete)+' 个未完成'):
   [active?active+' 个进行中':'',paused?paused+' 个暂停':'',waiting?waiting+' 个等待':''].filter(Boolean).join(' · ')
 return {speed,closed,complete,count,finished,label,pct,done,estimated,total:known?total:0}
}
function showQueue(){
 $('task').hidden=$('members').hidden=$('back').hidden=true
 $('queue').hidden=false
 $('downloadsTitle').textContent='下载'
 $('downloads').scrollTop=0
 renderQueue()
}
function renderQueue(){
 const allGroups=[...groups.values()].map(list=>({list,...summary(list)}))
 const live=allGroups.filter(s=>!s.closed)
 const history=allGroups.filter(s=>s.closed).sort((a,b)=>b.finished-a.finished)
 const rows=past?history:live
 $('live').textContent='进行中  '+live.length
 $('past').textContent='下载记录  '+history.length
 $('live').classList.toggle('on',!past);$('past').classList.toggle('on',past)
 $('clearHistory').hidden=!past||!rows.length
 $('sumSpeed').textContent=past||!live.length?'':'总速度  '+rate(live.reduce((n,s)=>n+s.speed,0))+(prefs.limit?'　限速 '+prefs.limit+' MB/s':'')
 $('noTask').hidden=!!rows.length
 $('emptyTitle').textContent=past?'暂无下载记录':history.length?'当前没有进行中的任务':'还没有下载任务'
 $('emptyText').textContent=past?'结束的任务会保存在这里。':history.length?'点击「下载记录」查看已结束的任务。':'可直接下载，也可勾选多个版本后一键下载。'
 const host=$('jobList')
 const keep=new Set()
 rows.forEach((s,index)=>{
   const first=s.list[0],multi=s.count>1
   const title=multi?'批量下载 · '+s.count+' 个文件':first.title+' · '+kinds[first.row.kind]
   const caption=multi?[...new Set(s.list.map(j=>j.title.split(' · ')[0]))].join('、')+'　已完成 '+s.complete+' / '+s.count:
        [first.row.version,first.winner?lineTitle(first.winner):first.row.drive?'公开网盘':'',past?transferSize(first):''].filter(Boolean).join(' · ')
   const total=s.total?(s.estimated?'约 ':'')+bytes(s.total):'待确认'
   const meta=past?dateLabel(s.finished):bytes(s.done)+' / '+total
   let b=host.children[index]
   if(!b||b.dataset.group!==first.group){
     b=document.createElement('button'); b.dataset.group=first.group
     host.insertBefore(b,host.children[index]||null)
   }
   keep.add(b)
   b.className='qItem'+(past?s.complete===s.count?' success':' incomplete':'')
   b.innerHTML='<span class="qIcon">'+icon(multi?'stack':past&&s.complete?'check':'down')+'</span>'+
     '<span class="qInfo"><b>'+esc(title)+'</b><small>'+esc(caption)+'</small>'+
     (!past?'<span class="qTrack"><span style="width:'+s.pct+'%"></span></span>':'')+
     '<small>'+esc(meta)+'</small></span><span class="qRight"><b>'+esc(s.label)+'</b>'+
     (past?'<small>查看详情</small>':'<strong>'+s.pct.toFixed(1)+'%</strong><small>'+rate(s.speed)+'</small>')+'</span>'+icon('chev')
 })
 for(const b of [...host.children])if(!keep.has(b))b.remove()
}
function showMembers(){
 const list=groups.get(task.group)
 $('members').hidden=list.length===1
 if(list.length===1)return
 const s=summary(list)
 $('groupTitle').textContent='共 '+s.count+' 个文件　·　已完成 '+s.complete+' 个'
 $('groupSpeed').textContent=s.closed?'':s.label+'　'+rate(s.speed)
 const pending=list.filter(j=>!j.done&&!j.stopping&&j.stage!=='verify')
 const resume=pending.length&&pending.every(j=>j.paused)
 $('batchPause').hidden=$('batchCancel').hidden=!pending.length
 $('batchPause').disabled=pending.some(j=>!canPause(j))
 $('batchPause').textContent=resume?'全部继续':'全部暂停'
 $('batchPause').dataset.action=resume?'resumeGroup':'pauseGroup'
 const host=$('memberList')
 if(host.dataset.group!==task.group){
   host.dataset.group=task.group
   host.innerHTML=list.map(j=>'<button data-job="'+esc(j.id)+'"></button>').join('')
 }
 for(const [i,j] of list.entries()){
   const b=host.children[i]
   b.classList.toggle('on',j===task)
   b.title=j.row.file
   b.innerHTML='<b>'+esc(j.title)+' · '+kinds[j.row.kind]+'</b><small>'+esc(j.row.version)+'</small>'+
      '<span>'+esc(status(j))+(j.done?'':'　'+percent(j).toFixed(1)+'%')+'</span>'
 }
}
function openDetail(id,asFloat=false){
 const j=transfers.get(id)
 if(!j)return
 task=j
 pointer=null
 $('hover').hidden=true
 $('queue').hidden=true
 $('task').hidden=$('back').hidden=false
 $('downloadsTitle').textContent=groups.get(j.group).length>1?'批量下载':'下载详情'
 $('downloads').scrollTop=0
 $('task').querySelector('details').open=false
 if(asFloat)floating()
 showMembers()
 if(!$('members').hidden)$('memberList').querySelector('.on')?.scrollIntoView({block:'nearest',inline:'nearest'})
 renderDetail()
}
function renderDetail(){
 const j=task,p=j.progress||{},s=speedOf(j),frozen=j.done||j.stage==='verify'
 $('task').className=['probe','sample','tune'].includes(j.stage)&&!j.done?'testing':''
 $('taskTitle').textContent=j.title+' · '+kinds[j.row.kind]
 $('filename').textContent=j.row.file
 $('recordInfo').hidden=!j.done
 $('recordInfo').textContent=j.done?dateLabel(j.finished)+'　·　'+j.folder+(j.archived&&j.winner?'　·　'+lineTitle(j.winner):''):''
 $('taskStatus').textContent=status(j)
 $('fill').style.width=percent(j)+'%'
 $('pct').textContent=percent(j).toFixed(1)+'%'
 $('traffic').textContent=p.total?bytes(j.result?.ok?p.total:p.done)+' / '+transferSize(j):transferSize(j)
 $('speed').textContent=s?rate(s):''
 $('eta').textContent=frozen||j.stopping?'':j.paused?'已暂停':p.eta>0?'预计剩余 '+hms(p.eta):j.stage==='queued'?'等待空闲位置':'正在估算'
 $('limitBadge').hidden=!j.limit||j.archived
 $('limitBadge').title='所有任务共用一个限速，包含测速分片。'
 $('limitBadge').textContent=j.limit?'总限速 '+j.limit+' MB/s':''
 $('pause').textContent=j.paused?'继续':'暂停'
 $('pause').disabled=!canPause(j)
 $('cancel').disabled=j.stopping||j.stage==='verify'
 $('cancel').hidden=$('pause').hidden=j.done
 $('retry').hidden=!j.done||!!j.result?.ok
 $('retry').textContent=j.result?.cancelled?'继续下载':'重试'
 $('retry').disabled=inProgress(j.row.file)
 $('outcome').textContent=j.done?outcome(j,j.result):''
 for(const [id,v] of [['nowSpeed',frozen||j.paused?null:s],['avgSpeed',j.avg],['peakSpeed',j.peak||null]]){
   $(id).innerHTML=v!=null&&p.total?v.toFixed(2)+'<small>MB/s</small>':'—'
 }
 $('elapsed').textContent=hms(p.elapsed)
 $('connections').textContent=frozen?'0 / 0':(j.paused?0:p.active??0)+' / '+(j.stage==='sample'?'—':j.choice?.conns||p.conns||'—')
 $('logs').textContent=j.logs.join('\n')
 $('task').querySelector('details').hidden=!j.logs.length
 $('task').querySelector('.routes-box').hidden=j.archived||!!(j.done&&!j.speed.length)||j.stage==='queued'
 $('task').querySelector('.chart').hidden=j.stage==='queued'&&!j.archived||j.archived&&!p.total
 $('plot').hidden=$('task').querySelector('.legend').hidden=j.archived
 $('peakLabel').textContent=j.archived&&!j.progress?.windowSeconds?'峰值速度':'3 秒峰值'
 $('task').querySelector('.chart h2').textContent=j.archived?'传输统计':'实时速度'
 $('ranges').hidden=j.archived
 if(!j.archived){results();draw()}
}
function transferEvent(e){
 const j=e.id?transfers.get(e.id):task
 if(!j||j.done&&e.id)return
 switch(e.type){
 case 'stage':j.stage=e.key;j.label=e.label;break
 case 'meta':j.size=e.size;break
 case 'speed':
   j.speed=e.rows
   recordDecision(j,e.winner)
   j.winner=j.choice?.tag||e.winner?.tag||''
   if(expanded===j.row.file)renderVersions()
   break
 case 'log':
   j.logs.push(e.line)
   if(j.logs.length>300)j.logs.shift()
   if(task===j){$('logs').textContent=j.logs.join('\n');$('task').querySelector('details').hidden=false}
   return
 case 'paused':j.paused=e.paused;break
 case 'stopping':j.stopping=true;break
 case 'progress':{
   const p=j.progress=e.progress
   j.avg=p.avg
   j.peak=p.peak??j.peak
   if(!j.paused&&!p.paused)j.points.push([p.elapsed,p.speed])
   break
 }
 case 'done':
   j.done=true;j.result=e.result;j.finished=e.finished
   reflectSettings();renderVersions()
   if(groups.get(j.group).every(m=>m.done)){
     const stat=summary(groups.get(j.group))
     if($('downloads').hidden)notify(stat.count>1?'批量下载 · '+stat.label:j.row.version+' · '+status(j))
     if(!activeJobs().length)past=true
     // 长时间运行只为近期任务保留逐点数据，历史摘要继续可查。
     const ended=[...groups.values()].filter(g=>g.every(f=>f.done)).sort((a,b)=>summary(b).finished-summary(a).finished)
     for(const old of ended.slice(10))for(const f of old){
       if(f===task||f.archived)continue
       f.points=[];f.events=[];f.logs=[];f.speed=[];f.archived=true
     }
   }
   break
 }
 mini()
 if(!$('queue').hidden&&tab==='downloads')renderQueue()
 if(task?.group===j.group&&!$('task').hidden)showMembers()
 if(task===j)renderDetail()
}
function bindQueue(){
 $('pickAll').onchange=()=>{
   const checked=$('pickAll').checked
   for(const row of visibleRows())selectRow(row,checked)
   renderVersions()
 }
 $('cartView').onclick=()=>{$('cartDialog').showModal();reflectCart()}
 $('cartClose').onclick=()=>$('cartDialog').close()
 $('pickedRows').onclick=e=>{
   const remove=e.target.closest('[data-remove]')
   if(remove){cart.delete(remove.dataset.remove);renderVersions()}
 }
 $('clearCart').onclick=()=>{cart.clear();for(const [k,x] of vendorWait)if(x.act==='select')vendorWait.delete(k);drainChecks();renderVersions()}
 $('batch').onclick=$('cartStart').onclick=submitCart
 $('jobList').onclick=e=>{
   const list=groups.get(e.target.closest('[data-group]')?.dataset.group)
   if(list)openDetail((list.find(j=>!j.done&&!j.paused)||list.find(j=>!j.result?.ok)||list[0]).id)
 }
 $('memberList').onclick=e=>openDetail(e.target.closest('[data-job]')?.dataset.job)
 $('back').onclick=()=>{if($('downloads').classList.contains('floating'))showTab('downloads');else showQueue()}
 $('live').onclick=()=>{past=false;showQueue()}
 $('past').onclick=()=>{past=true;showQueue()}
 $('batchPause').onclick=()=>send($('batchPause').dataset.action,{group:task.group})
 $('batchCancel').onclick=()=>$('confirmStop').showModal()
 $('keepBatch').onclick=()=>$('confirmStop').close()
 $('stopBatch').onclick=()=>{$('confirmStop').close();send('cancelGroup',{group:task.group})}
 $('clearHistory').onclick=()=>$('confirmClear').showModal()
 $('keepHistory').onclick=()=>$('confirmClear').close()
 $('eraseHistory').onclick=()=>{$('confirmClear').close();send('clearHistory')}
}
