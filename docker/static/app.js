"use strict";
const $=id=>document.getElementById(id), esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const drawings={
 folder:"M3 6 Q3 4 5 4 H10 L13 7 H20 Q22 7 22 9 V18 Q22 20 20 20 H4 Q2 20 2 18 V6 Z M3 10 H21",
 upload:"M12 17V3 M6 9L12 3 18 9 M3 15V20H21V15",done:"M21 12A9 9 0 1 1 12 3 M8 11L12 15 21 5",
 speed:"M3 18A10 10 0 1 1 21 18 M12 15L18 8 M11 15A1 1 0 1 0 13 15 A1 1 0 1 0 11 15",
 settings:"M3 6H9 M15 6H21 M3 18H6 M12 18H21 M9 6A3 3 0 1 0 15 6A3 3 0 1 0 9 6 M6 18A3 3 0 1 0 12 18 A3 3 0 1 0 6 18",
 plus:"M12 4V20 M4 12H20",close:"M5 5L19 19 M19 5L5 19",play:"M6 3L21 12 6 21Z",
 edit:"M4 15L16 3 21 8 9 20 3 21Z M13 6L18 11",remove:"M3 6H21 M9 5V3H15V5 M5 7L6 21H18L19 7 M10 10V17 M14 10V17",
 exit:"M10 4H4V20H10 M9 12H21 M16 7L21 12 16 17"
};
const icon=k=>'<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+drawings[k]+'"/></svg>';
document.querySelectorAll("[data-icon]").forEach(el=>el.insertAdjacentHTML("afterbegin",icon(el.dataset.icon)));
document.querySelectorAll("[data-close]").forEach(b=>b.onclick=()=>b.closest('dialog').close());
let state,tab='全部',rel='',uid='',revision='',pending=[],question='',busy=false,version=0,toastTimer,blocked=false;
const rates=Array(25).fill(0),active=j=>['上传中','暂停中','已暂停','排队中'].includes(j.status);
const mib=x=>(x/1048576).toFixed(2),duration=x=>[Math.floor(x/3600),Math.floor(x/60)%60,Math.floor(x)%60].map(x=>String(x).padStart(2,'0')).join(':');
function notify(text){
 const t=$('toast');([...document.querySelectorAll('dialog[open]')].at(-1)||document.body).append(t);
 t.textContent=text;t.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.hidden=true,4200);
}
function auth(){
 document.querySelectorAll("dialog[open]").forEach(d=>d.close());
 $('main').hidden=true;$('auth').showModal();$('password').focus();
}
async function api(path,data){
 const r=await fetch('/api/'+path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Queue':'web'},body:JSON.stringify(data)});
 if(r.status===401 && path!=='login'){auth();throw Error("请登录")}
 if(!r.ok){const err=await r.json().catch(()=>({}));throw Error(err.detail||'操作失败')}
 return r.json();
}
const safe=fn=>async e=>{e?.preventDefault();try{await fn(e)}catch(err){notify(err.message)}};
function metric(k,title,value){return '<div class="metric"><div class="line"><span class="symbol">'+icon(k)+'</span>'+title+'</div><strong>'+value+'</strong></div>'}
function button(a,t,k){return '<button data-act="'+a+'" title="'+t+'" '+(k?'class="icon" aria-label="'+t+'"':'')+'>'+(k?icon(k):t)+'</button>'}
function task(j){
 const pct=j.total?100*j.done/j.total:0, speed=j.speed, s=j.status, running=active(j);
 const cls=({'上传中':'working','已完成':'success','已暂停':'paused','失败':'error'})[s]||'';
 const actions=running?(s==='已暂停'?button('resume','继续'):button('pause','暂停'))+button('cancel','取消'):button('start',s==='待上传'?'开始':'重试')+button('edit','编辑','edit')+button('remove','移除','remove');
 const title=j.rel==='.'?'媒体根目录':j.rel.split('/').pop();
 return '<div class="task" data-id="'+j.id+'"><div class="source"><span class="symbol">'+icon('folder')+'</span><div><strong class="cut" title="'+esc(j.rel)+'">'+esc(title)+'</strong><div class="dim cut">'+(j.auto?'监控 · ':'')+esc(state.groups[j.group]||'未分类')+'</div><div class="dim cut">'+esc(j.name)+' · '+esc(j.prefix||'无标签')+'</div></div></div>'+
 '<div><span class="badge '+cls+'">'+s+'</span></div><div><div class="line"><b>'+pct.toFixed(1)+'%</b><span class="dim">'+j.index+' / '+j.count+'</span></div><progress value="'+pct+'" max="100"></progress>'+
 '<span class="dim '+(s==='失败'?'error':'cut')+'" title="'+esc(j.note)+'">'+esc(j.note||mib(j.total)+' MiB')+'</span></div>'+
 '<div title="源读取 '+mib(j.read)+' MiB/s"><b>'+(speed?mib(speed)+' MiB/s':'—')+'</b><div class="dim">'+(speed?duration((j.total-j.done)/speed):'—')+'</div></div><div class="actions">'+actions+'</div></div>';
}
let visibleWaiting=[],lastList='',lastTab='';
function list(){
 const q=$('search').value.toLowerCase();
 const filtered=state.jobs.filter(j=>(!$('filterGroup').value||$('filterGroup').value===(j.group||'-'))&&(tab==='全部'||(tab==='进行中'?active(j):tab===j.status))&&[j.rel,j.name,j.prefix].join(' ').toLowerCase().includes(q));
 visibleWaiting=filtered.filter(j=>j.status==='待上传');
 $('startAll').disabled=!visibleWaiting.length;
 $('startAll').textContent=($('filterGroup').value||q||tab!=='全部')?'开始筛选结果':'开始全部';
 if(lastTab!==tab){lastTab=tab;$('tabs').innerHTML=['全部','待上传','进行中','已完成','失败'].map(t=>'<button class="'+(tab===t?'selected':'')+'">'+t+'</button>').join('');
 }
 const content=filtered.map(task).join('')||'<div class="empty"><span class="symbol">'+icon('folder')+'</span><strong>'+(state.jobs.length?'没有匹配的任务':'从一个 NAS 目录开始')+'</strong><p>'+(state.jobs.length?'请调整筛选条件':'选择目录和目标频道，预览文件后再开始上传')+'</p><button data-act="new">添加目录</button></div>';
 if(lastList!==content&&!$('list').matches(':active')){lastList=content;$('list').innerHTML=content}
 $('count').textContent='显示 '+filtered.length+' / '+state.jobs.length+' 个任务';
}
function render(){
 renderLibrary();renderDownloads();
 const {jobs,channels,connection:c,config:g,demo}=state;
 const total=jobs.reduce((n,j)=>n+j.speed,0);
 rates.shift();rates.push(total);const top=Math.max(...rates,1);
 const points=rates.map((r,i)=>i*5+','+(55-r/top*48)).join(' ');
 $('stats').innerHTML=metric('folder','目录任务',jobs.length)+metric('upload','正在上传',jobs.filter(j=>j.status==='上传中').length)+metric('done','已完成',jobs.filter(j=>j.status==='已完成').length)+metric('speed','总上传速度',mib(total)+' <small>MiB/s</small>');
 $('stats').lastElementChild.insertAdjacentHTML('beforeend','<svg class="graph" viewBox="0 0 120 60" preserveAspectRatio="none"><polygon points="0,60 '+points+' 120,60" fill="#79bcff30"/><polyline fill="none" stroke="#86d2ff" stroke-width="2" points="'+points+'"/></svg>');
 $('network').textContent=(g.viaProxy?'独立 SOCKS5':'系统默认')+' · '+c.network+'  ·  '+state.backend;
 $('connection').textContent=(demo?'演示':c.phase==='离线'?'连接 Telegram':c.phase)+' · 上传 '+Object.keys(channels).length+' / 下载 '+Object.keys(state.sources).length;
 $('connection').classList.toggle('live',c.phase==='已连接');
 $('logout').hidden=demo;
 $('limits').textContent='并行目录 '+g.limit+'  ·  每目录分块 '+g.workers+'  ·  目标连接 '+g.links;
 $('updated').textContent=new Date().toLocaleTimeString()+' 已刷新';

 $('phase').textContent=c.phase+' · '+c.network;
 $('connectBtn').disabled=demo||c.phase==='断开中';
 $('connectBtn').textContent=c.phase==='离线'?'开始连接':c.phase==='连接中'?'取消连接':'断开连接';
 if(c.qr&&!$('qr').firstChild)$('qr').innerHTML='<img alt="请用 Telegram 扫码登录" src="/api/qr?t='+Date.now()+'">';
 if(!c.qr)$('qr').replaceChildren();
 list();
 const p=state.prompts[0];
 if(!p){$('question').close();question=''}
 else if(question!==p.id){
   question=p.id;$('questionText').textContent=p.text;$('answer').value='';
   $('answer').type=p.kind==='secret'?'password':'text';$('answer').hidden=p.kind==='check';
   $('negative').hidden=p.kind!=='check';$('positive').textContent=p.kind==='check'?'已发，跳过':'确认';
   $('question').showModal();if(p.kind!=='check')$('answer').focus();
 }
}
async function refresh(){
 if(busy||$('auth').open||blocked)return;
 busy=true;
 try{state=await api('state');$('main').hidden=false;render()}
 catch(e){if(!$('auth').open)$('updated').textContent='连接中断，正在重试'}
 finally{busy=false}
}
$('auth').oncancel=e=>e.preventDefault();
$('loginForm').onsubmit=safe(async()=>{await api('login',{password:$('password').value});$('password').value='';$('auth').close();await refresh()});
$('logout').onclick=safe(async()=>{blocked=true;try{await api('logout',{});auth()}finally{blocked=false}});
$('connection').onclick=()=>$('account').showModal();
$('connectBtn').onclick=safe(async()=>{await api(state.connection.phase==='离线'?'connect':'disconnect',{});await refresh()});
async function reply(value){await api('answer/'+question,{value});$('answer').value='';$('question').close();await refresh()}
$('replyForm').onsubmit=safe(()=>reply($('answer').hidden?true:$('answer').value));
$('abort').onclick=safe(()=>reply(null));$('negative').onclick=safe(()=>reply(false));$('question').oncancel=safe(()=>reply(null));
$('tabs').onclick=e=>{if(e.target.tagName==='BUTTON'){tab=e.target.textContent;list()}};
$('search').oninput=list;
$('settings').onclick=()=>{
 for(const [id,n] of [['limit',4],['workers',8],['links',4]]){
   $(id).replaceChildren(...Array.from({length:n},(_,i)=>new Option(i+1,i+1)));
   $(id).value=state.config[id];$(id).disabled=id!=='limit'&&!state.demo&&state.connection.phase!=='离线';
 }
 for(const k of ['upRate','downRate'])$(k).value=state.config[k];
 $('routeBox').hidden=!state.proxyAvailable&&!state.config.viaProxy;
 $('viaProxy').checked=!!state.config.viaProxy;
 $('viaProxy').disabled=state.connection.phase!=='离线';
 $('routeHint').textContent=$('viaProxy').disabled?'请先断开 Telegram 再切换。下方测试不会切换当前出口。':'默认关闭。打开后登录、上传、下载均走代理，失败不回退直连。保存后再连接。';
 $('options').showModal();
};
$('saveSettings').onclick=safe(async()=>{await api('settings',{viaProxy:$('viaProxy').checked,...Object.fromEntries(['limit','workers','links','upRate','downRate'].map(id=>[id,+$(id).value]))});$('options').close();await refresh()});
let autoTimer,methodTag=false;
function invalidate(){
 clearTimeout(autoTimer);revision='';version++;$('save').disabled=true;
 $('previewHint').textContent=$('channel').value?'正在更新预览…':'请选择上传目标频道';
}
function schedulePreview(){
 invalidate();
 if(!$('editor').open||loadingDirs)return;
 autoTimer=setTimeout(()=>$('previewBtn').click(),380);
}
let browseId=0;
async function browse(path,quiet=false){
 if(quiet&&loadingDirs)return;
 const n=++browseId;if(!quiet){loadingDirs=true;invalidate();$('folders').textContent='读取目录中…';
 }let dirs;try{dirs=await api('folders?rel='+encodeURIComponent(path))}finally{if(n===browseId)loadingDirs=false}
 if(n!==browseId)return;
 if(quiet&&(!$("editor").open||path!==rel||JSON.stringify(dirs)===lastDirs))return;
 lastDirs=JSON.stringify(dirs);if(!quiet){if(!uid)applyRule(path);$('preview').replaceChildren();schedulePreview()}
 rel=path;$('path').textContent='/media/'+path;$('parent').disabled=!path;
 $('folders').innerHTML=dirs.map(d=>'<button class="plain">'+icon('folder')+'<span class="cut">'+esc(d)+'</span></button>').join('')||'<p>当前目录下没有子目录</p>';
 [...$('folders').querySelectorAll('button')].forEach((b,i)=>b.onclick=safe(()=>browse([rel,dirs[i]].filter(Boolean).join('/'))));
}
$('parent').onclick=safe(()=>browse(rel.split('/').slice(0,-1).join('/')));
function nameOptions(){
 return {enabled:$('useSuffix').checked,suffix:$('suffixText').value.trim(),clean:$('cleanName').checked,remove:$('removeText').value,links:$('stripLinks').checked,number:$('onlyNumber').checked}
}
function namesVisible(){
 $('suffixText').disabled=!$('useSuffix').checked;
 $('cleanBox').hidden=!$('cleanName').checked;
}
function loadNames(n={}){
 $('useSuffix').checked=n.enabled??false;
 $('suffixText').value=n.suffix??'';
 $('cleanName').checked=!!n.clean;$('removeText').value=n.remove||'';
 $('stripLinks').checked=!!n.links;$('onlyNumber').checked=!!n.number;
 namesVisible()
}
async function edit(j){
 loadNames(j?.naming);
 $('upSearch').value='';methodTag=false;
 uid=j?.id||'';$('editorTitle').textContent=uid?'编辑任务':'添加目录';$('save').textContent=uid?'保存修改':'加入队列';
 $('prefix').value=j?.prefix||'';$('append').checked=j?.append||false;$('dedup').checked=j?.dedup??true;
 $('channel').replaceChildren(new Option('请选择目标频道',''),...Object.entries(state.channels).map(([k,v])=>new Option(v+' · '+k,k)));
 $('channel').value=j?.channel||'';
 if(!Object.keys(state.channels).length)$('channel').options[0].text='请先连接 Telegram 获取频道';
 $('bindingTools').hidden=!!uid;fillGroups('jobGroup',j?.group||'');$('editor').showModal();rel='';$('path').textContent='/media/';
 await browse(j&&j.rel!=='.'?j.rel:'');
}
$('add').onclick=safe(()=>edit());
for(const id of ['channel','prefix','append','dedup','useSuffix','suffixText','cleanName','removeText','stripLinks','onlyNumber'])$(id).oninput=()=>{
 namesVisible();
 if(id==='prefix')methodTag=true;schedulePreview()
};
function draft(){return {uid,rel,naming:nameOptions(),group:$('jobGroup').value,prefix:$('prefix').value,channel:$('channel').value,append:$('append').checked,dedup:$('dedup').checked,revision}}
$('previewBtn').onclick=safe(async()=>{
 invalidate();const v=version;
 const opts=nameOptions();
 if(opts.enabled&&!opts.suffix){$('previewHint').textContent='请填写后缀或关闭添加上传后缀';return}
 let p;
 try{p=await api('preview',draft())}catch(err){if(v===version){$('previewHint').textContent=err.message;$('preview').replaceChildren()}return}
 if(v!==version||!$('editor').open)return;
 $('previewHint').textContent=$('channel').value?'预览已更新，可加入队列':'已读取文件，请选择上传目标频道';
 revision=p.revision;$('preview').innerHTML='<b>'+p.files.length+' 个视频 · '+mib(p.files.reduce((s,f)=>s+f[1],0))+' MiB</b>'+p.files.map(([name,size,caption],i)=>'<div class="file">'+(p.originals[i]!==name?'<span>原名：'+esc(p.originals[i])+'</span>':'')+esc(name)+' · '+mib(size)+' MiB<span>说明：'+esc(caption||'留空')+'</span></div>').join('');
 $('save').disabled=!$('channel').value;
});
$('save').onclick=safe(async()=>{
 $('save').disabled=true;
 try{
 if(!uid&&($('watch').checked!==!!ruleFor(rel)?.enabled))throw Error('监控设置有变化，请先保存目录绑定');
 await api('jobs',draft());$('filterGroup').value='';$('editor').close();tab='全部';$('search').value='';await refresh()}
 finally{$('save').disabled=!revision}
});
function confirmJobs(rows){
 pending=rows.map(j=>j.id);
 $('details').innerHTML=rows.map(j=>'<div class="file">'+esc(j.rel)+' · '+j.count+' 个视频 → <b>'+esc(j.name)+'</b> ('+esc(j.channel)+')<span>'+esc(j.prefix||'无前缀')+(j.append?' · 追加文件名':'')+(j.dedup?' · 频道查重':' · 仅本地记录')+(j.naming.enabled?' · 后缀 '+esc(j.naming.suffix):' · 无后缀')+(j.naming.clean?' · 清理名称':'')+'</span></div>').join('');
 $('proceed').textContent=state.demo?'开始模拟':'确认发送';$('confirmBox').showModal()
}
$('startAll').onclick=()=>confirmJobs(visibleWaiting);
$('proceed').onclick=safe(async()=>{await api('action/start',{ids:pending});$('confirmBox').close();tab='全部';await refresh()});
$('list').onclick=safe(async e=>{
 const b=e.target.closest('button');if(!b)return;
 const act=b.dataset.act;if(act==='new')return edit();
 const id=b.closest('.task').dataset.id,j=state.jobs.find(j=>j.id===id);
 if(act==='edit')return edit(j);if(act==='start')return confirmJobs([j]);
 if(['cancel','remove'].includes(act)&&!confirm((act==='remove'?'从列表移除任务？':'取消此任务？')+' 原文件和已发送消息将保留。'))return;
 await api('action/'+act,{ids:[id]});await refresh()
});

let loadingDirs=false,lastDirs='',libraryKey='',ruleKey='',channelKey='';
const ruleFor=path=>state.rules.find(r=>r.rel===(path||'.'));
function fillGroups(id,value){
 const el=$(id),filter=id==='filterGroup';
 el.replaceChildren(...(filter?[new Option('全部分类','')]:[]),new Option('未分类',filter?'-':''),...Object.entries(state.groups).map(([k,v])=>new Option(v,k)));
 el.value=value;if(el.selectedIndex<0)el.selectedIndex=0;
}
function generateTag(path){
 return (path.split('/').pop()||'').split(/[^\p{L}\p{N}_]+/u).filter(Boolean).map(t=>'#'+t).join(' ');
}
function applyRule(path){
 const r=ruleFor(path);loadNames(r?.naming);
 if(!r){
  if(!methodTag)$('prefix').value=generateTag(path);
  $('watch').checked=false;return
 }
 $('upSearch').value='';filterOptions('channel','upSearch');
 $('channel').value=r.channel;$('prefix').value=r.prefix;methodTag=false;
 $('append').checked=r?.append||false;$('dedup').checked=r?.dedup??true;
 $('watch').checked=!!r?.enabled;fillGroups('jobGroup',r?.group||'');
}
function renderLibrary(){
 const key=JSON.stringify(state.groups);
 if(key!==libraryKey){
  libraryKey=key;fillGroups('filterGroup',$('filterGroup').value);fillGroups('jobGroup',$('jobGroup').value);
  $('groupRows').innerHTML=Object.entries(state.groups).map(([k,v])=>'<div class="tools" data-key="'+k+'"><input maxlength="32" value="'+esc(v)+'"><button>重命名</button><button>删除</button></div>').join('')||'<p>还没有分类，可在上方创建。</p>';
 }
 const ck=JSON.stringify(state.channels);
 if(ck!==channelKey){
  channelKey=ck;
  if($('editor').open){
   const old=$('channel').value;
   $('channel').replaceChildren(new Option('请选择目标频道',''),...Object.entries(state.channels).map(([k,v])=>new Option(v+' · '+k,k)));
   $('channel').value=old;filterOptions('channel','upSearch');schedulePreview();
  }
 }
 if($('dlForm').open&&$('dlChannel').dataset.snapshot!==JSON.stringify(state.sources)){
   const el=$('dlChannel'),old=el.value;
   el.replaceChildren(new Option('选择已加入的频道',''),...Object.entries(state.sources).map(([id,name])=>new Option(name+' · '+id,id)));
   el.value=old;el.dataset.snapshot=JSON.stringify(state.sources);filterOptions('dlChannel','downSearch');
 }
 const rk=JSON.stringify([state.rules,key,ck]);
 if(rk===ruleKey)return;
 ruleKey=rk;
 $('watchHelp').textContent='每 '+(state.demo?5:30)+' 秒检查一次。开启时跳过已有文件，新增或变更的 MP4 连续两次稳定后加入待上传，需确认发送。仅检查当前目录。';
 $('ruleRows').innerHTML=state.rules.map((r,i)=>'<div class="rule" data-i="'+i+'"><strong>/media/'+esc(r.rel==='.'?'':r.rel)+'</strong><p>'+esc(state.channels[r.channel]||r.name+'（未连接）')+' · '+esc(state.groups[r.group]||'未分类')+' · '+esc(r.prefix||'无标签')+'</p><div class="tools"><b>'+esc(r.enabled?r.notice||'已开启':'已关闭')+'</b><button>'+(r.enabled?'关闭监控':'开启监控')+'</button><button>配置</button><button>解绑</button></div></div>').join('')||'<p>选择目录，设置频道和标签后保存绑定。</p>';
}
$('filterGroup').onchange=list;
$('manage').onclick=()=>$('groupsBox').showModal();
$('bindings').onclick=()=>$('rulesBox').showModal();
$('createGroup').onclick=safe(async()=>{await api('groups',{name:$('newGroup').value});$('newGroup').value='';await refresh()});
$('groupRows').onclick=safe(async e=>{
 if(e.target.tagName!=='BUTTON')return;
 const row=e.target.parentElement,remove=e.target.textContent==='删除';
 if(remove&&!confirm('删除分类后，关联任务和目录将移到未分类。继续吗？'))return;
 await api('groups',{key:row.dataset.key,name:row.querySelector('input').value,remove});await refresh();
});
$('newRule').onclick=safe(async()=>{$('rulesBox').close();await edit()});
$('ruleRows').onclick=safe(async e=>{
 if(e.target.tagName!=='BUTTON')return;
 const r=state.rules[+e.target.closest('.rule').dataset.i],act=e.target.textContent;
 if(act==='配置'){$('rulesBox').close();return edit(r)}
 if(act==='解绑'&&!confirm('停止监控并忘记该目录的配置？已有任务会保留。'))return;
 await api('rules',{...r,remove:act==='解绑',enabled:!r.enabled,channel:r.enabled?'':r.channel});await refresh();
});
$('saveRule').onclick=safe(async()=>{
 await api('rules',{...draft(),enabled:$('watch').checked});await refresh();$('editor').close();$('rulesBox').showModal()
});
$('makeTag').onclick=()=>{$('prefix').value=generateTag(rel);methodTag=true;schedulePreview()};
setInterval(()=>{if($('editor').open)browse(rel,true).catch(()=>invalidate())},8000);

let view='Upload',dlRel='',downloadKey='';
function changeView(v){
 view=v;
 for(const id of ['Upload','Download','Auto'])$('to'+id).classList.toggle('primary',id===v);
 $('uploadView').hidden=v!=='Upload';$('downloadView').hidden=v==='Upload';
 $('autoBar').hidden=v!=='Auto';renderDownloads();
}
for(const v of ['Upload','Download','Auto'])$('to'+v).onclick=()=>changeView(v);
$('autoUploads').onclick=()=>{changeView('Upload');$('bindings').click()};
function renderDownloads(){
 if(view==='Upload')return;
 const all=state.downloads,rows=all.filter(j=>view!=='Auto'||j.watch);
 $('dlTitle').textContent=view==='Auto'?'自动化任务':'下载队列';

 $('dlNew').disabled=false;
 const disks=state.volumes.map(v=>(v.rel||'/downloads')+' '+(v.write?'可写':'只读或权限不足')+' · '+(v.free/1073741824).toFixed(1)+' GiB 可用');
 $('dlInfo').textContent=Object.keys(state.sources).length+' 个下载频道 · '+(disks.join('　|　')||'未检测到挂载，请检查 /downloads 或其子目录');
 if($('dlForm').open)updateDrive();
 $('watchCount').textContent=state.rules.filter(r=>r.enabled).length+' 个上传目录 · '+all.filter(j=>j.watch).length+' 个下载监控';
 $('dlStats').innerHTML=metric('folder','下载任务',rows.length)+metric('done','已保存文件',rows.reduce((s,j)=>s+j.done,0))+metric('folder','已去重',rows.reduce((s,j)=>s+j.skip,0))+metric('speed','下载速度',mib(rows.reduce((s,j)=>s+j.speed,0))+' <small>MiB/s</small>');
 const html=rows.map(j=>{
  const active=['排队中','下载中','检查中'].includes(j.status);
  return '<div class="dlRow" data-id="'+j.id+'"><div><strong>'+esc(j.name)+'</strong><p>/downloads/'+esc(j.rel==='.'?'':j.rel)+' · '+esc(j.tag||'全部标签')+'</p><span class="dim">'+esc(j.note||('已保存 '+j.done+' · 跳过 '+j.skip))+'</span></div><div><b>'+j.status+'</b> · '+mib(j.speed)+' MiB/s<progress max="'+(j.total||1)+'" value="'+j.current+'"></progress><span class="dim">消息进度 '+j.cursor+'</span></div><div class="tools">'+(active?button('pause','暂停'):button('start',j.status==='完成'?'检查新增':'开始 / 继续'))+button('watch',j.watch?'关闭监控':'开启监控')+(active?'':button('remove','移除'))+'</div></div>'
 }).join('')||'<div class="empty"><strong>'+(view==='Auto'?'暂无下载监控':'还没有下载任务')+'</strong><p>选择频道与 NAS 保存目录，按日期、类型或标签备份。</p></div>';
 if(html!==downloadKey&&!$('dlList').matches(':active')){$('dlList').innerHTML=html;downloadKey=html}
}
async function dlBrowse(rel){
 const dirs=await api('download-folders?rel='+encodeURIComponent(rel));
 dlRel=rel;updateDrive();$('dlPath').textContent='/downloads/'+rel;$('dlParent').disabled=!rel;
 $('dlDirs').replaceChildren(...dirs.map(d=>{
  const b=document.createElement('button');b.textContent=d;b.onclick=safe(()=>dlBrowse([rel,d].filter(Boolean).join('/')));return b
 }));
}
$('dlParent').onclick=safe(()=>dlBrowse(dlRel.split('/').slice(0,-1).join('/')));
$('dlMkdir').onclick=safe(async()=>{
 const p=await api('download-folder',{rel:dlRel,name:$('dlFolder').value});$('dlFolder').value='';await dlBrowse(p)
});
$('dlNew').onclick=safe(async()=>{
 $('downSearch').value='';$('dlChannel').replaceChildren(new Option('选择已加入的频道',''),...Object.entries(state.sources).map(([id,name])=>new Option(name+' · '+id,id)));
 $('dlChannel').dataset.snapshot=JSON.stringify(state.sources);
 $('dlWatch').checked=view==='Auto';$('dlFuture').checked=false;
 dlRel='';updateDrive();$('dlDirs').replaceChildren();$('dlForm').showModal();await dlBrowse('')
});
$('dlFuture').onchange=()=>{if($('dlFuture').checked)$('dlWatch').checked=true};
$('dlWatch').onchange=()=>{if(!$('dlWatch').checked)$('dlFuture').checked=false};
$('dlAdd').onclick=safe(async()=>{
 const v=k=>$('dl'+k).value;
 if(!v('Channel'))throw Error('请选择来源频道');
 const kinds=[...$('dlKinds').querySelectorAll(':checked')].map(x=>x.value);
 if(!kinds.length)throw Error('请至少选择一种文件类型');
 await api('downloads',{channel:v('Channel'),rel:dlRel,kinds,start:v('Start')||null,end:v('End')||null,low:+v('Low'),high:+v('High'),tag:v('Tag'),template:v('Template'),organize:v('Org'),caption:$('dlCaption').checked,watch:$('dlWatch').checked,future:$('dlFuture').checked});
 $('dlForm').close();changeView('Download');await refresh()
});
$('dlList').onclick=safe(async e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.act==='remove'&&!confirm('移除任务？已下载文件和未完成的 .part 文件会保留。'))return;
 await api('downloads/'+b.closest('.dlRow').dataset.id+'/'+b.dataset.act,{});await refresh()
});
function filterOptions(id,search){
 const q=$(search).value.trim().toLowerCase();
 for(const opt of $(id).options)opt.hidden=!!opt.value&&!opt.text.toLowerCase().includes(q)
}
$('upSearch').oninput=()=>filterOptions('channel','upSearch');
$('downSearch').oninput=()=>filterOptions('dlChannel','downSearch');
$('syncChannel').onclick=safe(async()=>{await api('refresh-channels',{});notify(state.demo?'演示模式使用模拟频道':'已请求刷新频道，列表会自动更新')});
function updateDrive(){
 const disk=state.volumes.find(v=>v.rel&&dlRel.split('/')[0]===v.rel)||state.volumes.find(v=>!v.rel);
 $('driveStatus').textContent=!disk?'请选择下方的下载盘':!disk.write?'此盘不可写，请检查目录权限':'可写 · '+(disk.free/1073741824).toFixed(1)+' GiB 可用';
 $('dlAdd').disabled=$('dlMkdir').disabled=!disk?.write;
}
refresh();setInterval(refresh,1200);
for(const [id,kind] of [['testProxy','telegram'],['testIP','ip']]){
 $(id).onclick=safe(async()=>{
  $('testProxy').disabled=$('testIP').disabled=true;
  $('probeResult').textContent='正在通过代理测试…';
  try{
   const x=await api('probe/'+kind,{});
   $('probeResult').textContent=x.ip?'代理出口 '+x.ip:'Telegram HTTPS 已连接 · 建连耗时 '+x.ms+' ms';
  }catch(e){$('probeResult').textContent=e.message}
  finally{$('testProxy').disabled=$('testIP').disabled=false}
 })
}
