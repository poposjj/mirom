'use strict'
// 颜色、标志和机型页分别由本地配置与目录提供。外部网页的内容不进入图标。
const makers={
 xiaomi:['小米','#ff6200','#cb4600','pudding'],
 redmi:['红米','#ee482d','#c83822','Redmi'],
 poco:['POCO','#ffce24','#946100','POCO'],
 oneplus:['一加','#ed1c24','#d1252d','一加 13'],
 oppo:['OPPO','#04885f','#067658','OPPO Find X8'],
 realme:['真我','#ffc700','#926200','真我 Realme 10'],
 vivo:['vivo','#1164e6','#1858c7','vivo X100'],
 iqoo:['iQOO','#ffae00','#9d5c00','iQOO 13'],
 huawei:['华为','#d52538','#bf2537','华为 Pura 70 Pro HBN-AL00'],
 honor:['荣耀','#354761','#435879','荣耀 100 Pro MAP-AN10']
}
const wordmarks={xiaomi:'小米',redmi:'REDMI',poco:'POCO',oneplus:'一加',oppo:'OPPO',
 realme:'realme',vivo:'vivo',iqoo:'iQOO',huawei:'HUAWEI',honor:'HONOR'}
let maker='xiaomi', market='全部地区'
const miFamily=()=>['xiaomi','redmi','poco'].includes(maker)
const plusFamily=()=>['oneplus','oppo','realme'].includes(maker)
const manufacturer=key=>makers[key]?.[0]||'小米'
// 每次启动只洗牌一次。保留小米原始图标，并让左右、上下各有示例。
const poses=(()=>{
 const pool=['top-left','top-right','top-right','left','right','lower-left','lower-right','lower-left','lower-right']
 for(let i=pool.length-1;i>0;i--){
  const j=Math.floor(Math.random()*(i+1))
  ;[pool[i],pool[j]]=[pool[j],pool[i]]
 }
 return Object.fromEntries(Object.keys(makers).filter(k=>k!=='xiaomi').map((k,i)=>[k,pool[i%pool.length]]))
})()
function bearIcon(key,pose=poses[key]){
 if(key==='xiaomi')return '<img src="/xiaomi.png" alt="">'
 const [,bg]=makers[key], i=Object.keys(makers).indexOf(key)
 const ink=['poco','realme','iqoo'].includes(key)?'#17191b':'#fff'
 const word={redmi:'Redmi',poco:'POCO',oppo:'oppo',realme:'realme',vivo:'vivo',iqoo:'iQOO',honor:'HONOR'}[key]
 let mark
 if(key==='oneplus')mark='<path d="M143 106H82v103h103v-60M185 88v42m-21-21h42M112 141l21-11v54m-16 0h32" stroke="white" stroke-width="11" fill="none"/>'
 else if(key==='huawei')mark='<g fill="#fff">'+[-66,-46,-27,-9,9,27,46,66].map((a,j)=>'<path transform="translate(133 174) rotate('+a+')" d="M0 -3 Q-17 -40 -1 -'+(72-Math.abs(j-3.5)*6)+' Q14 -40 0 -3Z"/>').join('')+'<text x="133" y="208" text-anchor="middle" font-family="Arial" font-size="28" font-weight="700">HUAWEI</text></g>'
 else mark='<text text-anchor="middle" x="132" y="172" font-family="Arial, sans-serif" font-weight="'+(['poco','redmi','iqoo'].includes(key)?'700':'600')+'" textLength="148" lengthAdjust="spacingAndGlyphs" font-size="'+(word.length>5?42:53)+'" fill="'+ink+'">'+word+'</text>'
 const right=pose.endsWith('right'), lower=pose.startsWith('lower'), side=pose==='left'||pose==='right'
 const x=side?57:36, y=side?34:lower?7:62
 const turn=right?'translate(256 0) scale(-1 1)':''
 const tile='<rect x="'+x+'" y="'+y+'" width="192" height="187" rx="50" stroke="#fff" stroke-width="5" fill="'+bg+'"/>'
 const eyes='<g fill="#171a20" stroke="none"><circle cx="54" cy="36" r="3.4"/><circle cx="77" cy="35" r="3.4"/><ellipse cx="51" cy="45" rx="8.5" ry="4.6"/></g>'
 const head='<path d="M52 28Q51 9 65 12Q74 13 75 22L93 20Q93 5 102 5Q115 5 113 26Q130 39 133 71L122 100L34 113Q37 92 48 77Q25 69 31 52Q34 42 45 41Q45 35 52 28Z"/><path d="M48 77Q54 76 58 79M61 20Q77 12 95 19" fill="none"/>'+eyes
 const paw=(x,y,angle)=>'<g transform="translate('+x+' '+y+') rotate('+angle+')"><path d="M-14 -6Q-10 -17 3 -14Q17 -12 18 1Q18 14 0 15Q-18 13 -14 -6Z"/><path fill="none" d="M17 -1Q12 -5 6 -4M15 8Q10 3 5 4"/></g>'
 let animal
 if(side){
  // 从侧边探头，一只爪子搭在边缘，另一只抱住下方。
  animal='<g transform="translate(-22 51) rotate(-14 75 57)">'+head+'</g>'+
   '<path d="M14 134Q-3 179 24 191Q48 204 73 189L79 122Z" stroke="none"/>'+
   '<path d="M14 134Q-4 181 24 191Q48 204 73 189" fill="none"/>'+
   tile+paw(56,123,-16)+paw(57,174,18)
 }else if(lower){
  // 头朝上，圆耳和鼻子露在角外，避免把熊或品牌字倒置。
  animal='<path d="M19 176Q2 218 30 237Q72 262 128 247Q151 237 147 187L66 143Z"/>'+
   tile+'<g transform="translate(4 142) rotate(-15 42 46)">'+
   '<path d="M8 40Q-2 22 12 19Q22 16 27 27Q35 21 48 23Q55 8 65 14Q74 18 70 32Q79 39 79 50Q97 55 92 69Q88 82 67 83Q45 96 21 81Q3 72 8 40Z"/>'+
   '<path d="M64 82Q57 82 52 84" fill="none"/><g fill="#171a20" stroke="none"><circle cx="43" cy="47" r="3.4"/><circle cx="68" cy="46" r="3.4"/><ellipse cx="76" cy="57" rx="9" ry="4.8"/></g></g>'+
   paw(99,195,-95)+paw(137,194,-78)
 }else{
  const tilt=i%3===1?'translate(4 1) rotate(7 75 48)':i%3===2?'translate(-1 4) rotate(-6 78 40)':''
  animal='<g transform="'+tilt+'">'+head+'</g>'+tile+paw(113,61,106)+paw(37,103,28)
 }
 // 镜像只作用于白熊和色块，字标独立居中且始终正向。
 const cx=right?256-x-96:x+96
 return '<svg data-pose="'+pose+'" viewBox="0 0 256 256" aria-hidden="true">'+
  '<g transform="'+turn+'" fill="white" stroke="#20242c" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">'+animal+'</g>'+
  '<g transform="translate('+(cx-132)+' '+(y-62)+')">'+mark+'</g></svg>'
}
function belongs(d,key=maker){
 if(key==='redmi')return /红米|redmi/i.test(d.name)
 if(key==='poco')return /poco/i.test(d.name)
 if(key==='xiaomi')return /小米|xiaomi/i.test(d.name)||!/红米|redmi|poco/i.test(d.name)
 return true
}
// 侧栏和列表复用相同的图文组合。只有外层 button 可聚焦、可点击。
function buttonFace(key){
 return '<span class="brandIcon">'+bearIcon(key)+'</span><b>'+wordmarks[key]+'</b>'
}
function paintBrand(key){
 maker=key
 const [name,color,accent]=makers[key]
 document.body.dataset.brand=key
 document.body.style.setProperty('--accent',accent)
 document.body.style.setProperty('--brand-color',color)
 document.body.style.setProperty('--wash','color-mix(in srgb,'+color+' 10%,white)')
 $('brandButton').innerHTML=buttonFace(key)
 $('brandButton').setAttribute('aria-label',wordmarks[key]+'，切换手机品牌，当前为'+name)
 $('brandList').innerHTML=Object.keys(makers).map(b=>{
   const selected=key===b
   return '<li><button data-maker="'+b+'" aria-pressed="'+selected+'" style="--brand-ink:'+makers[b][2]+'">'+
    buttonFace(b)+'</button></li>'
 }).join('')
 $('dateHead').textContent=plusFamily()?'收录日期':'发布日期'
}
let pendingFavorite=''
function switchBrand(key, favoriteCode=''){
 dismissGuide()
 $('brandDialog').close()
 if(!makers[key])return
 showTab('library')
 if(maker===key&&!favoriteCode)return
 pendingFavorite=favoriteCode
 paintBrand(key)
 models=[];rows=[];current=null;page='';expanded='';filter='all';market='全部地区'
 syncing=true;epoch=0;checkedPages.clear()
 indexWarning=pageWarning=''
 $('version').value=''
 if(!favoriteCode)$('query').value=''
 $('name').textContent=manufacturer(key)+' 固件库'
 $('code').textContent='';$('region').replaceChildren()
 renderDevices()
 if(!favorites){
   $('models').scrollTop=0
   $('count').textContent='…'
   $('models').innerHTML='<div class="empty">正在读取机型目录…</div>'
 }
 $('syncState').textContent='正在读取目录'
 syncNote();renderVersions()
 send('brand',{brand:key})
}
function dismissGuide(){
 $('brandGuide').hidden=true
 $('modelHead').hidden=false
}
function initBrands(guide){
 paintBrand('xiaomi')
 if(guide){
   $('brandGuide').hidden=false
   $('modelHead').hidden=true
   $('closeGuide').onclick=dismissGuide
   $('guideSwitch').onclick=()=>$('brandButton').click()
   setTimeout(dismissGuide,12000)
   send('guideSeen')
 }
 const dialog=$('brandDialog')
 $('brandButton').onclick=()=>{
   dismissGuide()
   $('brandButton').classList.add('visited')
   $('brandButton').setAttribute('aria-expanded','true')
   dialog.showModal()
   $('brandList').querySelector('[aria-pressed=true]').focus()
 }
 dialog.onclose=()=>$('brandButton').setAttribute('aria-expanded','false')
 dialog.onclick=e=>{if(e.target===dialog)dialog.close()}
 $('brandClose').onclick=()=>dialog.close()
 $('brandList').onclick=e=>{
  const key=e.target.closest('[data-maker]')?.dataset.maker
  if(key)switchBrand(key)
 }
 $('brandList').onkeydown=e=>{
  const delta=({ArrowLeft:-1,ArrowRight:1,ArrowUp:-1,ArrowDown:1})[e.key]
  if(!delta)return
  const list=all('#brandList button')
  list[(list.indexOf(document.activeElement)+delta+list.length)%list.length].focus()
  e.preventDefault()
 }
}
let countries={}
function regionText(raw){
 const country=raw.split(' · ')[0].replace(/\s*\(.*/,'').replace(/版$/,'')
 const alias={国行:'中国',中国大陆:'中国',韩:'韩国',台湾:'中国台湾',全球:'全球',国际:'国际',欧:'欧洲',美:'美国',印尼:'印度尼西亚'}
 const name=alias[country]||countries[country.toLowerCase()]||country
 const code=Object.keys(countries).find(k=>countries[k]===name&&k!=='uk')
 if(code){
   // 只映射显示用的旗帜，固件仍按原始地区筛选。
   const flagCode=code==='tw'?'cn':code
   const flag=String.fromCodePoint(...[...flagCode].map(c=>0x1f1e6+c.charCodeAt(0)-97))
   const title=name==='中国'?'中国（国行）':name==='欧洲'?'欧洲版':name
   return flag+'  '+title
 }
 if(/^C\d+$/.test(raw))return '🌐  地区代码 '+raw
 return '🌐  '+({NA:'北美',GLO:'国际版',EX:'海外',EEA:'欧洲版'}[raw]||raw)
}
const marketFilter=()=>plusFamily()||current?.regions.length===1&&rows.some(r=>r.region)
function regionOptions(){
 if(!marketFilter())return
 const areas=['全部地区',...new Set(rows.flatMap(r=>r.markets?.length?r.markets:[r.region]).filter(Boolean))]
 if(!areas.includes(market))market=areas[0]
 $('region').innerHTML=areas.map(x=>'<option value="'+esc(x)+'">'+esc(regionText(x))+'</option>').join('')
 $('region').value=market
 if(plusFamily())$('code').textContent=(current.display==='Realme Firmware'?current.display:'欧加真 · oplusrom')+'　·　'+rows.length+' 条记录'
}
const isExternal=r=>!!r.external||!!routes.get(r.file)?.external
const vendorWait=new Map()
const vendorBusy=new Set()
function drainChecks(){
 while(vendorBusy.size<2){
  const x=[...vendorWait.values()].find(v=>!vendorBusy.has(v.row.file))
  if(!x)break
  vendorBusy.add(x.row.file)
  send('routes',{page:x.page,file:x.row.file,fresh:true})
 }
 reflectCart()
}
function checkVendor(row,act){
 if(isExternal(row))return
 vendorWait.set(row.file,{row,page,act,title:current.name+' · '+(row.region||'全部地区')})
 drainChecks()
}
function checkedVendor(file,ok){
 const info=vendorWait.get(file)
 if(!vendorBusy.delete(file))return
 if(!info){drainChecks();return}
 vendorWait.delete(file)
 if(ok){
  if(info.act==='start')start(info.row,info.page)
  else cart.set(file,{row:info.row,page:info.page,title:info.title})
 }else if(info.act==='start'||!vendorWait.size)notify('未取得厂商直链，请查看版本下方的来源说明')
 drainChecks();renderVersions()
}
