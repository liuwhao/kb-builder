'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths = {
  files:'M3 6V4a1 1 0 011-1h5l3 3h8a1 1 0 011 1v12a1 1 0 01-1 1H4a1 1 0 01-1-1V6z M3 10h18',
  result:'M5 3h14v18H5z M8 8h8m-8 4h8m-8 4h5',
  eval:'M4 3v17h17 M9 15v-4m5 4V5m5 10V9',
  help:'M21 12a9 9 0 11-18 0 9 9 0 0118 0 M9.4 9a2.7 2.7 0 115.1 1.2C14 11.6 12 11.8 12 14m0 3h.01',
  plus:'M12 5v14M5 12h14', clear:'M6 6l12 12M6 18L18 6',
  search:'M17 10a7 7 0 11-14 0 7 7 0 0114 0m-2 5 6 6',
  upload:'M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  note:'M9 5H5v16h14V5h-4M9 3h6v4H9zM8 12h8m-8 4h5',
  zoom:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',
  box:'M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5m-9 5v10M7 5l9 5',
  back:'M20 12H4m6-6-6 6 6 6', sheet:'M3 4h18v16H3z M3 9h18M9 4v16',
  clock:'M21 12a9 9 0 11-18 0 9 9 0 0118 0M12 7v5l3 2'
};
function icon(key,size=17) {
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7"><path d="${paths[key]}"/></svg>`;
}
const btn=(act,label,i,style='outline')=>`<button data-act="${act}" class="${style}">${i?icon(i):''}${label}</button>`;
const bytes=n=>n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB';
const ext=f=>f.title.split('.').pop().toLowerCase();
const fileIcon=f=>`<span class="doc ${esc(ext(f))}">${esc(ext(f).toUpperCase())}</span>`;
const local=!!initial.key;
const publicDemo=!local&&location.protocol!=='file:';
let page='files',selected=0,sheet=0,files=[],demo=true,batch,filter='',busy=false,timer;
let report=initial.report,question=0;
$('logo').src='data:image/png;base64,'+initial.icon;
document.querySelector('link[rel=icon]').href=$('logo').src;
$('help').innerHTML=icon('help',19);
$('close').innerHTML=icon('clear',19);
$('version').textContent='KB Builder  /  v'+initial.version;
$('mode').textContent=local?'本机运行':publicDemo?'只读演示':'离线演示';
for(const b of document.querySelectorAll('nav button')) b.insertAdjacentHTML('afterbegin',icon(b.dataset.page));
function notify(message){
  clearTimeout(timer);
  $('toast').textContent=message;
  $('toast').hidden=false;
  timer=setTimeout(()=>$('toast').hidden=true,4000);
}
function modal(title,html){
  $('modalTitle').textContent=title;
  $('modalBody').innerHTML=html;
  $('modal').showModal();
}
function loadDemo(){
  files=initial.previews.map((p,i)=>({...p,raw:initial.files?.[i]}));
  demo=true;selected=sheet=0;filter='';batch=initial.bundle;
  render('files');
}
function changed(){
  demo=false;batch=null;filter='';selected=sheet=0;
}
function goEmpty(){
  changed();files=[];render('files');
}
function intro(title,tag,sub,controls){
  $('title').textContent=title;
  $('tag').textContent=tag;
  $('sub').textContent=sub;
  $('controls').innerHTML=controls;
  $('foot').textContent=page==='eval'?'只读报告 · 不会发起新的检索':local?'临时工作区 · 刷新页面将清空本批资料':'仅展示公开样本 · 可下载示例结果';
}
function render(name){
  page=name;
  document.querySelectorAll('[data-page]').forEach(b=>b.setAttribute('aria-current',b.dataset.page===page?'page':'false'));
  ({files:workbench,result:results,eval:evaluation})[page]();
}
function workbench(){
  const size=files.reduce((v,f)=>v+f.size,0);
  const types=new Set(files.map(ext)).size;
  intro(demo?'声音档案馆':'我的资料',demo?'示例项目':'当前批次',
    `${files.length} 份资料　·　${types} 种格式　·　${bytes(size)}`,
    local?btn(demo?'new':'demo',demo?'新建批次':'载入示例',demo?'files':'back')+btn('add','添加文件','plus','solid'):btn('openResults','查看打包结果','result'));
  $('view').innerHTML=`<div class="board">
    <section class="panel" id="queue"><div class="panelhead"><div class="line"><h2>资料清单</h2><span class="counter">${files.length}</span></div>
    ${local?btn('paste','粘贴文本','note','link'):''}</div>
    <label class="search">${icon('search')}<input id="find" type="search" aria-label="搜索资料" placeholder="搜索文件名" value="${esc(filter)}"></label>
    <div class="list" id="list"></div>
    ${local?btn('add','拖放文件到这里，或点击添加','upload','drop'):''}</section>
    <section class="panel" id="reader"></section></div>
    <div class="bottom"><div class="info">${icon('box',24)}<div><p>离线打包</p><small>按工作表整理文件，生成 ZIP 文档包和来源清单</small></div></div>
    <div class="actions">${batch?btn('openResults','查看结果','result','link'):''}${btn(local?'pack':'download',local?'生成文档包':'下载示例包',local?'box':'download','solid')}</div></div>`;
  $('find').oninput=e=>{filter=e.target.value;drawList()};
  document.querySelector('[data-act="pack"]')?.toggleAttribute('disabled',!files.length);
  drawList();drawReader();
}
function drawList(){
  $('list').innerHTML=files.map((f,i)=>{
    if(!f.title.toLowerCase().includes(filter.trim().toLowerCase()))return '';
    return `<div class="file ${selected===i?'on':''}"><button class="choose" data-choose="${i}" aria-pressed="${selected===i}">
      ${fileIcon(f)}<span style="min-width:0"><span class="name">${esc(f.title)}</span>
      <small>${esc(ext(f).toUpperCase())}　·　${bytes(f.size)}${f.sheets.length?'　·　'+f.sheets.length+' 张表':''}</small></span></button>
      ${local?`<button class="iconbtn remove" data-remove="${i}" title="移除" aria-label="移除 ${esc(f.title)}">${icon('clear',15)}</button>`:''}</div>`;
  }).join('')||`<div class="empty">${files.length?'没有匹配的文件':'添加文件或粘贴一段文字'}</div>`;
}
function grid(rows){
  if(!rows.length)return '<div class="empty">这张工作表为空或预览范围内没有内容。</div>';
  const cols=Array.from({length:Math.max(...rows.map(r=>r.length))},(_,i)=>i);
  return `<div class="grid"><table class="sheet"><thead><tr><th></th>${cols.map(i=>'<th>'+String.fromCharCode(65+i)+'</th>').join('')}</tr></thead><tbody>
    ${rows.map((row,r)=>`<tr><td>${r+1}</td>${cols.map(i=>'<td>'+esc(row[i])+'</td>').join('')}</tr>`).join('')}</tbody></table></div>`;
}
function preview(f){
  const rows=f.sheets[sheet]?.rows||f.table_rows;
  const isTable=f.sheets.length||rows.length;
  const tabs=f.sheets.map((s,i)=>`<button aria-pressed="${i===sheet}" data-sheet="${i}">${esc(s.name)}</button>`).join('');
  return `<div class="preview">${tabs?'<div class="sheetbar">'+tabs+'</div>':''}
    ${isTable?grid(rows):'<pre>'+esc(f.text)+'</pre>'}
    <div class="status">${icon(isTable?'sheet':'note',15)}${isTable?'预览前 12 行 × 8 列 · 原始单元格值':esc(f.detail)}</div></div>`;
}
function drawReader(){
  const f=files[selected];
  $('reader').innerHTML=f?`<div class="panelhead"><div class="line">${fileIcon(f)}<div style="min-width:0"><h2 class="name">${esc(f.title)}</h2>
    <small>原文预览　·　${bytes(f.size)}</small></div></div>${btn('zoom','展开','zoom','iconbtn')}</div>${preview(f)}`:'<div class="empty">选择资料后在这里查看原文</div>';
}
function results(){
  if(!batch){
    intro('批次结果','待打包','打包后可查看每个文件和工作表的处理状态。',btn('files','回到资料工作台','back'));
    $('view').innerHTML=`<div class="panel empty"><div>${files.length?btn('pack','生成文档包','box','solid'):btn('files','先添加资料','plus')}</div></div>`;
    return;
  }
  const n=batch.rows.filter(r=>r.output).length;
  intro('批次结果',demo?'示例项目':'当前批次',`${files.length} 份输入　·　生成 ${n} 份文件　·　跳过 ${batch.rows.length-n} 项`,
    btn('html','下载报告','result')+btn('download','下载文档包','download','solid'));
  $('view').innerHTML=`<section class="panel"><div class="panelhead"><h2>处理明细</h2>${btn('files','返回资料','back','link')}</div>
    <div class="result"><table><thead><tr><th>资料来源</th><th>工作表</th><th>处理状态</th><th>输出文件</th></tr></thead><tbody>
    ${batch.rows.map(r=>`<tr><td>${esc(r.source)}</td><td>${esc(r.sheet||'—')}</td><td class="${r.output?'ok':'muted'}">${r.output?'已生成':'已跳过'}</td>
    <td>${esc(r.output||(r.reason==='empty sheet'?'空工作表':r.reason))}</td></tr>`).join('')}</tbody></table></div></section>`;
}

function evaluation(){
  const s=report.summary;
  const metric=v=>typeof v==='number'?v.toFixed(2):'未标注';
  intro('检索评测',report===initial.report?'示例报告':'导入的报告',
    `${report.results.length} 道问题　·　Hit@${s.top_k}  ${metric(s.hit_rate_at_k)}　·　MRR@${s.top_k}  ${metric(s.mrr_at_k)}`,
    (report!==initial.report?btn('resetEval','查看示例','back'):'')+(publicDemo?'':btn('import','导入评测报告','upload','solid')));
  const row=report.results[question];
  $('view').innerHTML=`<div class="board"><section class="panel">
    <div class="panelhead"><h2>测试问题</h2><small>首次命中</small></div>
    <div class="list">${report.results.map((q,i)=>`<button class="question ${i===question?'on':''}" data-question="${i}"><span>${esc(q.question)}</span>
    <span class="rank">${q.status==='failed'?'请求失败':q.first_relevant_rank?'第 '+esc(q.first_relevant_rank)+' 位':q.expected_sources?.length?'未命中':'未标注'}</span></button>`).join('')}</div></section>
    <section class="panel"><div class="panelhead"><h2>召回片段</h2><small>${row.hits.length} 条结果</small></div>
    <div class="preview"><h3>${esc(row.question)}</h3><p class="muted">预期来源　${esc(row.expected_sources?.join('、')||'未标注')}</p>
    ${row.hits.map((h,i)=>`<details ${i+1===(row.first_relevant_rank||1)?'open':''}><summary>${i+1}.　${esc(h.document_name||h.document_id||'未提供来源')}
    <small>　${typeof h.score==='number'?h.score.toFixed(4):''}</small>${i+1===row.first_relevant_rank?'<span class="rank">　命中</span>':''}</summary>
    <div class="passage">${esc(h.content)}</div></details>`).join('')||'<div class="empty">没有召回结果</div>'}</div></section></div>
    <div class="bottom"><small>${report===initial.report?'示例来自 ChromaDB 与 BGE 的五题实测。':'当前显示你导入的报告。'}排名按预期来源匹配，请结合片段正文判断是否回答了问题。</small>${btn('saveEval','下载 JSON','download')}</div>`;
}
function save(blob,name){
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob);a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),30000);
}
function download(type){
  if(!batch)return;
  const raw=atob(batch[type]);
  const data=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)data[i]=raw.charCodeAt(i);
  save(new Blob([data]),type==='zip'?'documents.zip':'preprocess_report.html');
}
async function post(route,items){
  const res=await fetch('/'+route,{method:'POST',headers:{'Content-Type':'application/json','X-KB-Key':initial.key},body:JSON.stringify(items)});
  const data=await res.json();
  if(!res.ok)throw new Error(data.error||'无法提交本批文件，请刷新或检查数量与大小。');
  return data;
}
async function task(label,fn){
  if(busy)return;
  busy=true;$('view').setAttribute('aria-busy','true');
  clearTimeout(timer);$('toast').hidden=false;$('toast').textContent=label;
  try{await fn();$('toast').hidden=true;}
  catch(e){notify(e instanceof TypeError?'无法连接工作台，请确认服务正在运行。':e.message)}
  finally{busy=false;$('view').removeAttribute('aria-busy');}
}
async function add(items){
  if(!local||!items.length||busy)return;
  await task('正在读取原文…',async()=>{
    const keep=demo?[]:files;
    const total=[...keep,...items];
    if(total.length>32||total.reduce((n,f)=>n+f.size,0)>16*1024*1024)throw new Error('每批最多 32 份文件，合计不超过 16 MiB。');
    if(new Set(total.map(f=>(f.title||f.name).toLowerCase())).size!==total.length)throw new Error('存在重名文件，请先移除或改名。');
    if(items.some(f=>!f.size||!/\.(md|txt|docx|xlsx|xls|pptx|csv|pdf)$/i.test(f.name)))throw new Error('请选择支持的非空文件，点击右上角帮助查看格式。');
    const raw=await Promise.all(items.map(f=>new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve({name:f.name,data:reader.result.split(',')[1]});
      reader.onerror=()=>reject(new Error('无法读取文件。'));reader.readAsDataURL(f);
    })));
    const previews=await post('preview',raw);
    changed();selected=keep.length;
    files=keep.concat(previews.map((f,i)=>({...f,raw:raw[i]})));
    render('files');
    $('list').querySelector('.on')?.scrollIntoView({block:'nearest'});
  });
}
function confirmReset(toDemo){
  if(demo||!files.length)return toDemo?loadDemo():goEmpty();
  modal(toDemo?'切换到示例项目？':'清空当前批次？',
    '<p>当前资料与尚未下载的打包结果将从页面移除。电脑上的原文件不受影响。</p><br>'+btn(toDemo?'confirmDemo':'confirmNew','确定',null,'solid'));
}
const actions={
  files:()=>render('files'),openResults:()=>render('result'),add:()=>$('upload').click(),
  new:()=>confirmReset(false),demo:()=>confirmReset(true),
  confirmDemo:()=>{$('modal').close();loadDemo()},confirmNew:()=>{$('modal').close();goEmpty()},
  zoom:()=>modal(files[selected].title,preview(files[selected])),
  paste:()=>{
    modal('粘贴文本','<textarea id="text" placeholder="在这里粘贴要整理的正文"></textarea>'+btn('insert','加入本批','plus','solid'));
    $('text').focus();
  },
  insert:()=>{
    const content=$('text').value.trim();
    if(!content)return $('text').focus();
    $('modal').close();add([new File([content],'笔记-'+Date.now()+'.txt',{type:'text/plain'})]);
  },
  pack:()=>task('正在整理文件并生成文档包…',async()=>{
    batch=await post('pack',files.map(f=>f.raw));render('result');
  }),
  download:()=>download('zip'),html:()=>download('html'),
  import:()=>$('import').click(),
  resetEval:()=>{report=initial.report;question=0;render('eval')},
  saveEval:()=>save(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}),'retrieval_report.json')
};
$('help').onclick=()=>modal('使用说明',`<p>${local?'选择文件或拖放到页面。首次添加会替换公开示例，后续添加会保留已选资料。支持 PDF、Word（DOCX）、Excel、CSV、PPTX、Markdown 和 TXT，PDF 和 XLS 仅显示文件信息，XLSX 可预览前 12 张表。每批最多 32 份，共 16 MiB。':'此页只包含公开示例。点击工作表名称预览内容，进入「批次结果」下载文档包。要处理自己的文件，请启动本机网页服务。'}</p>
  <p>「离线打包」生成文档和来源清单，不会写入远程知识库。${local?'文件会传至运行工作台的电脑，临时文件在请求结束时清理。请只处理可信文件。':''}</p>
  <p>${publicDemo?'「检索评测」展示示例问题与检索结果。':'「检索评测」可以在浏览器中读取 KB Builder 生成的 retrieval_report.json，报告不会上传。'}此页面不连接模型，也不会发起检索。</p>`);
$('close').onclick=()=>$('modal').close();
document.addEventListener('click',e=>{
  const b=e.target.closest('button');if(!b||busy)return;
  const d=b.dataset;
  if(d.page)render(d.page);
  else if(d.act)actions[d.act]();
  else if(d.choose!=null){selected=+d.choose;sheet=0;drawList();drawReader();}
  else if(d.sheet!=null){sheet=+d.sheet;drawReader();if($('modal').open)$('modalBody').innerHTML=preview(files[selected]);}
  else if(d.remove!=null){
    files.splice(+d.remove,1);changed();render('files');
  }else if(d.question!=null){const y=document.querySelector('.list').scrollTop;question=+d.question;evaluation();document.querySelector('.list').scrollTop=y}
});
$('upload').onchange=e=>{add([...e.target.files]);e.target.value=''};
$('import').onchange=async e=>{
  const f=e.target.files[0];e.target.value='';if(!f)return;
  try{
    if(f.size>8388608)throw new Error();
    const data=JSON.parse(await f.text());
    if(!Number.isInteger(data.summary?.top_k)||!Array.isArray(data.results)||!data.results.length||data.results.length>2000||
      !data.results.every(q=>typeof q.question==='string'&&Array.isArray(q.hits)&&q.hits.every(h=>h&&typeof h==='object')&&
      (!q.expected_sources||Array.isArray(q.expected_sources))))throw new Error();
    report=data;question=0;render('eval');
  }catch{notify('请选择有效的 retrieval_report.json，最多 8 MiB、2000 道题。')}
};
document.ondragover=e=>{e.preventDefault();if(local&&page==='files')document.body.classList.add('drag')};
document.ondragleave=e=>{if(!e.relatedTarget)document.body.classList.remove('drag')};
document.ondrop=e=>{
  e.preventDefault();document.body.classList.remove('drag');
  if(!local||page!=='files'||$('modal').open)return notify('请在本机版的资料工作台添加文件。');
  add([...e.dataTransfer.files]);
};
loadDemo();
