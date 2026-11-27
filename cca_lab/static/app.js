'use strict';
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num = n => Number(n || 0).toLocaleString('en-US');
const taskTitle = spec => spec?.composite?.title || spec?.codebook?.title || 'Task';
const statuses = {queued:'Queued',running:'Running',pausing:'Pausing',paused:'Paused',cancelling:'Cancelling',cancelled:'Cancelled',completed:'Completed',completed_with_errors:'Completed with errors',uploaded:'Waiting for import',importing:'Importing',ready:'Ready',failed:'Errors',evaluating:'Computing metrics',report_failed:'Report failed'};
const badge = s => `<span class="badge ${esc(s)}">${esc(statuses[s] || s)}</span>`;
let state = {tasks:[],datasets:[],profiles:[],jobs:[]}, page = '', edit = null, selectedJob = null, resultAfter = 0, loading = false;
let refreshPromise=null;
// A detail request may only update the dialog session that started it.
let detailSession=0;
function beginDetail(kind,id){
 detailSession++;
 selectedJob=kind==='job'?id:null;
 selectedEvaluation=kind==='evaluation'?id:null;
 selectedPrediction=kind==='prediction'?id:null;
 $('#detail-title').textContent='Loading…';$('#detail-body').innerHTML='';
 if(!$('#detail').open)$('#detail').showModal();
 return detailSession;
}
function currentDetail(session){return session===detailSession&&$('#detail').open;}
async function api(path, opts = {}) {
  const response = await fetch('/api'+path, { ...opts, headers:{...(opts.body ? {'Content-Type':'application/json'} : {}),...opts.headers} });
  if (!response.ok) { let body; try {body=await response.json()} catch {body={detail:response.statusText}}; const error=Error(typeof body.detail==='string' ? body.detail : (body.detail||[]).map(e=>e.msg).join('; '));error.details=Array.isArray(body.detail)?body.detail:[];throw error; }
  return response.json();
}
function toast(message) { $('#toast').textContent=message;$('#toast').style.display='block';clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('#toast').style.display='none',5000); }
const option = (value,label,selected) => `<option value="${esc(value)}" ${value===selected?'selected':''}>${esc(label)}</option>`;
const input = (label,name,value='',type='text',extra='') => `<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" ${extra}></label>`;
const area = (label,name,value='',hint='') => `<label>${label}<textarea name="${name}">${esc(value)}</textarea>${hint?`<small>${hint}</small>`:''}</label>`;
const select = (label,name,options) => `<label>${label}<select name="${name}">${options}</select></label>`;
const empty = (title,description,action,label) => `<div class="panel empty"><div class="glyph">▤</div><h2>${title}</h2><p>${description}</p><button class="primary" data-action="${action}">${label}</button></div>`;
function refresh(force=false) {
  if(!window.accountState?.ready||!accountState.project)return Promise.resolve();
  if(refreshPromise)return force?refreshPromise.then(()=>refresh(true)):refreshPromise;
  loading=true;const projectId=accountState.project.id;
  refreshPromise=(async()=>{try {
    const [tasks,datasets,profiles,jobs,evaluations,goldSets,predictions,health] = await Promise.all(['/tasks','/datasets','/profiles','/jobs','/evaluations','/gold-sets','/predictions','/health'].map(p=>api(p)));
    if(!accountState.ready||accountState.project?.id!==projectId)return;
    state={tasks,datasets,profiles,jobs,evaluations,goldSets,predictions};
    $('#app-version').textContent='CCA-Lab / '+health.version;
    $('#health').textContent=health.worker_online?'Worker connected':'Worker offline';
    render();
    if(typeof selectedPrediction!=='undefined' && selectedPrediction && $('#detail').open) await showPrediction(selectedPrediction,false);
    if(selectedJob && $('#detail').open) await showJob(selectedJob,false);
    if(typeof selectedEvaluation!=='undefined' && selectedEvaluation && $('#detail').open) await showEvaluation(selectedEvaluation,false);
  } finally { loading=false;refreshPromise=null; }})();
  return refreshPromise;
}
function render() {
  page=location.hash.slice(1)||'tasks';if(page==='data')page='datasets';
  if(!['jobs','tasks','datasets','profiles','evaluations','gold','prediction','results'].includes(page))page='tasks';
  const labels={prediction:['Run predictions','New prediction'],evaluations:['Evaluate & refine','New evaluation'],gold:['Prepare data','Register gold dataset'],jobs:['Jobs & monitoring','New job'],tasks:['Define tasks','New task'],datasets:['Prepare data','Upload CSV'],profiles:['LLM connections','New connection'],results:['Analyze & export','Refresh results']};
  $('#title').textContent=labels[page][0];$('#primary').textContent=labels[page][1];
  if(page==='prediction')renderPredictions();if(page==='evaluations')renderEvaluations();if(page==='gold')renderGold();if(page==='jobs')renderJobs();if(page==='tasks')renderTasks();if(page==='datasets')renderDatasets();if(page==='profiles')renderProfiles();if(page==='results')renderResults();
  renderWorkflowContext();
}

function renderJobs() {
 const jobs=state.jobs;
 const stats=[['Total jobs',jobs.length],['Active / queued',jobs.filter(j=>['running','queued'].includes(j.status)).length],['Processed texts',jobs.reduce((a,j)=>a+j.done,0)],['Failed texts',jobs.reduce((a,j)=>a+j.failed,0)]];
 $('#view').innerHTML=`<div class="stats">${stats.map(([k,v])=>`<div class="stat"><span>${k}</span><strong>${num(v)}</strong></div>`).join('')}</div>`+(jobs.length?`<div class="panel"><div class="panel-head"><h2>Runs</h2><span class="muted">Auto-refresh · 3 s</span></div><div class="table-wrap"><table><thead><tr><th>Job / model</th><th>Status</th><th>Progress</th><th>Errors</th><th></th></tr></thead><tbody>${jobs.map(j=>`<tr><td><button class="link-button" data-action="job-detail" data-id="${j.id}">${esc(j.name)}</button><div class="muted">${esc(j.model)} · ${esc(j.task_name)}</div></td><td>${badge(j.status)}</td><td class="progress">${num(j.done)} / ${num(j.total)}<progress value="${j.done}" max="${j.total}" aria-label="Progress"></progress></td><td>${num(j.failed)}</td><td><button data-action="job-detail" data-id="${j.id}">Open</button></td></tr>`).join('')}</tbody></table></div></div>`:empty('Your first classification','Create a task, upload a dataset and connect your language model to start a job.','new-job','Create job'));
}
function renderTasks() {
 $('#view').innerHTML=state.tasks.length?'<div class="cards">'+state.tasks.map(t=>{
 if(t.spec.composite){const c=t.spec.composite;return `<article class="card"><div class="muted">COMPOSITE · ${c.members.length} MEMBERS · REVISION ${t.revision}</div><h2>${esc(c.title)}</h2><p>${esc(c.description)}</p><div class="chips">${c.members.map(m=>`<span class="chip">${esc(m.key)} · ${esc(taskTitle(m.task))} · revision ${m.task_revision}</span>`).join('')}</div><div class="actions"><button data-action="edit-task" data-id="${t.id}">Edit</button><button data-action="download-task" data-id="${t.id}">CCA-Lab task JSON ↓</button><button data-action="composite-gold" data-id="${t.id}">Register composite gold</button><button data-action="workflow-evaluate-task" data-id="${t.id}">Evaluate this task →</button><button class="danger" data-action="delete-task" data-id="${t.id}">Delete</button></div></article>`;}
 const c=t.spec.codebook;return '<article class="card"><div class="muted">'+esc(c.task.classification_mode.replace('_',' ').toUpperCase())+' · CODEBOOK '+esc(c.version)+' · REVISION '+t.revision+'</div><h2>'+esc(c.title)+'</h2><p>'+esc(c.description)+'</p><div class="chips">'+c.task.categories.map(c=>'<span class="chip">'+esc(c.id)+' · '+esc(c.label)+'</span>').join('')+'</div><p>'+(c.examples||[]).length+' coding examples</p><div class="actions"><button data-action="edit-task" data-id="'+t.id+'">Edit</button><button data-action="download-task" data-id="'+t.id+'">CCA-Lab task JSON ↓</button><button data-action="cca-export" data-id="'+t.id+'">CCA JSON ↓</button><button data-action="workflow-evaluate-task" data-id="'+t.id+'">Evaluate this task →</button><button class="danger" data-action="delete-task" data-id="'+t.id+'">Delete</button></div></article>';
 }).join('')+'</div>':empty('Reusable CCA codebooks','Define categories, coding instructions and examples.','new-task','Create task');
 $('#view').insertAdjacentHTML('afterbegin','<div class="task-import-panel"><div><strong>Bring your own codebook</strong><p>Import a CCA 0.1 JSON file to create a reusable classification task.</p></div><button data-action="cca-import">Import CCA codebook JSON</button><span id="cca-import-status" role="status"></span></div>');ccaStatus(ccaImportMessage);$('[data-action=cca-import]').disabled=ccaImportBusy;
 $('#view').insertAdjacentHTML('afterbegin','<div class="notice"><strong>Classify several targets together.</strong> Create a composite from reusable codebooks, then compare independent and combined prompting.<div class="actions spaced"><button data-action="new-composite">New composite task</button></div></div>');
}
function renderDatasets() {
 $('#view').innerHTML=`<div class="notice">CSV files stream to the server and are imported in batches. Default limit: 1 GiB. Choose the delimiter and encoding when uploading.</div>`+(state.datasets.length?`<div class="panel table-wrap"><table><thead><tr><th>Dataset</th><th>Status</th><th>Rows</th><th>Size</th><th></th></tr></thead><tbody>${state.datasets.map(d=>`<tr><td><strong>${esc(d.name)}</strong><span class="muted">${esc(d.columns.join(' · ').slice(0,180))}</span>${d.error?`<p class="error">${esc(d.error)}</p>`:''}</td><td>${badge(d.status)}</td><td>${num(d.total)}</td><td>${(d.bytes/1024/1024).toFixed(1)} MiB</td><td><button data-action="dataset-preview" data-id="${d.id}">Preview</button> ${d.status==='ready'&&d.total?`<button data-action="gold-register" data-id="${d.id}">Register gold labels</button><button data-action="workflow-use-dataset" data-id="${d.id}">Use this dataset →</button>`:''} ${d.csv_available?`<button class="danger" data-action="remove-csv" data-id="${d.id}">Delete CSV file</button>`:'<span class="muted">CSV removed</span>'} <button class="danger" data-action="remove-dataset" data-id="${d.id}">Delete dataset</button></td></tr>`).join('')}</tbody></table></div>`:empty('Texts for classification','Upload a CSV with a header, such as id, text, date. Original columns are preserved for export.','new-dataset','Upload CSV'));
}
function renderProfiles() {
 $('#view').innerHTML=`<div class="notice">Ollama: native API, e.g. http://host.docker.internal:11434. vLLM: OpenAI-compatible API with /v1. Supply API keys through server environment variables.</div>`+(state.profiles.length?`<div class="cards">${state.profiles.map(p=>`<article class="card"><span class="muted">${esc(p.spec.provider.toUpperCase())}</span><h2>${esc(p.spec.name)}</h2><p class="break">${esc(p.spec.base_url)}</p><p>${p.spec.provider==='mock'?'Demo: always selects the first category.':`Timeout: ${p.spec.timeout} s · Key: ${esc(p.spec.api_key_env||'not required')}`}</p><div class="actions"><button data-action="edit-profile" data-id="${p.id}">Edit</button><button data-action="test-profile" data-id="${p.id}">List models</button><button class="danger" data-action="remove-profile" data-id="${p.id}">Delete</button></div></article>`).join('')}</div>`:empty('Connect your language model','Use Ollama, vLLM or another OpenAI-compatible API. A demo connection lets you test without a model server.','new-profile','Create connection'));
}
function openEditor(title,html,kind,id=null) {
 edit={kind,id};$('#dialog-title').textContent=title;$('#editor-body').innerHTML=html;$('#form-error').textContent='';$('#editor-form button[type=submit]').disabled=false;$('#editor-form button[type=submit]').textContent=kind==='job'?'Start job':kind==='dataset'?'Upload':'Save';$('#editor').showModal();
}
// Schema-first task editor is implemented in cca.js.
let categoryHTML, taskEditor, readTask;
function profileEditor(id) {
 const p=state.profiles.find(p=>p.id===id)?.spec||{name:'Local vLLM',provider:'openai',base_url:'http://host.docker.internal:8000/v1',api_key_env:'',timeout:120};
 openEditor(id?'Edit connection':'Connect LLM',`${input('Name','name',p.name,'text','required')}${select('API type','provider',['openai','ollama','mock'].map(v=>option(v,{openai:'OpenAI-compatible / vLLM',ollama:'Ollama (native API)',mock:'Demo without LLM — always the first label'}[v],p.provider)).join(''))}${input('Base URL','base_url',p.base_url,'url','required')}${input('API key environment variable (optional)','api_key_env',p.api_key_env)}${select('Thinking control for OpenAI-compatible APIs','thinking_adapter',['auto','reasoning_effort','chat_template'].map(a=>option(a,{auto:'Auto (reasoning_effort)',reasoning_effort:'reasoning_effort',chat_template:'Chat template (on/off only)'}[a],p.thinking_adapter||'auto')).join(''))}${input('Request timeout (seconds)','timeout',p.timeout,'number','min=1 max=1800 required')}<p class="muted">The backend and worker call this URL. Use localhost for a direct Python installation; host.docker.internal refers to the host in Docker.</p>`,'profile',id);
}
function datasetEditor() {
 openEditor('Upload CSV',`<label class="file-input">Choose file<input name="file" type="file" accept=".csv,.tsv,text/csv" required></label><div class="grid">${select('Delimiter','delimiter',option(',','Comma',',')+option(';','Semicolon')+option('\t','Tab')+option('|','Pipe'))}${select('Encoding','encoding',['utf-8-sig','utf-8','cp1252','latin-1'].map(v=>option(v,v,'utf-8-sig')).join(''))}</div><p class="muted">A header with unique column names is required. Select the text column when creating a job.</p><div class="upload-progress" hidden><span id="upload-label"></span><progress id="upload-progress" max=100 value=0></progress></div>`,'dataset');
}
async function submit(event) {
 event.preventDefault();const session=edit,kind=edit.kind,button=$('#editor-form button[type=submit]');button.disabled=true;$('#form-error').textContent='';
 try {
  const f=new FormData($('#editor-form'));
  if(kind==='gold')await submitGold(f);
  if(kind==='composite-gold')await submitCompositeGold(f);
  if(kind==='composite')await api('/tasks'+(session.id?'/'+session.id+'?revision='+session.revision:''),{method:session.id?'PUT':'POST',body:JSON.stringify(readComposite())});
  if(kind==='evaluation')await submitEvaluation(f);
  if(kind==='task') await api('/tasks'+(session.id?'/'+session.id+'?revision='+session.revision:''),{method:session.id?'PUT':'POST',body:JSON.stringify(readTask())});
  if(kind==='profile') await api('/profiles'+(session.id?'/'+session.id:''),{method:session.id?'PUT':'POST',body:JSON.stringify({name:f.get('name'),provider:f.get('provider'),base_url:f.get('base_url'),api_key_env:f.get('api_key_env'),timeout:Number(f.get('timeout')),thinking_adapter:f.get('thinking_adapter')})});
  if(kind==='dataset') await uploadFile(f);
  if(kind==='job'||kind==='prediction')await submitConfiguredJob(f);
  let refreshError;try{await refresh(true);}catch(error){refreshError=error;}
  if(edit!==session)return;
  $('#editor').close();toast(refreshError?'Saved, but the workspace could not refresh. Reload before editing again. '+refreshError.message:kind==='dataset'?'Upload completed. The worker will import the file.':'Saved.');
 }catch(e){if(edit===session){$('#form-error').textContent=e.message;if(kind==='task')showCCAErrors(e);}}finally{if(edit===session){button.disabled=false;if(typeof validateExperimentSelections==='function')validateExperimentSelections();}}
}
function uploadFile(f) {
 return new Promise((resolve,reject)=>{
  const file=f.get('file'),params=new URLSearchParams({filename:file.name,delimiter:f.get('delimiter'),encoding:f.get('encoding')});
  const xhr=new XMLHttpRequest();xhr.open('POST','/api/datasets?'+params);xhr.setRequestHeader('Content-Type','application/octet-stream');
  $('.upload-progress').hidden=false;
  xhr.upload.onprogress=e=>{if(e.lengthComputable){$('#upload-progress').value=e.loaded/e.total*100;$('#upload-label').textContent=Math.round(e.loaded/e.total*100)+' % uploaded';}};
  xhr.onerror=()=>reject(Error('Upload connection interrupted; upload again.'));
  xhr.onload=()=>{if(xhr.status>=200&&xhr.status<300)resolve();else{let m=xhr.statusText;try{m=JSON.parse(xhr.responseText).detail}catch{}reject(Error(m));}};
  xhr.setRequestHeader('X-CSRF-Token',accountState.csrf);xhr.setRequestHeader('X-Project-ID',accountState.project.id);
  xhr.send(file);
 });
}
function renderDiagnostics(diagnostics,title='Run warnings'){
 const warnings=diagnostics?.warnings||[];if(!warnings.length)return '';
 const unique=[...new Map(warnings.map(w=>[(w.run_name||'')+'|'+w.code+'|'+w.message,w])).values()].sort((a,b)=>({error:0,warning:1,info:2}[a.level]??1)-({error:0,warning:1,info:2}[b.level]??1));
 return `<section class="notice diagnostics ${unique.some(w=>w.level==='error')?'diagnostics-error':''}" role="${unique.some(w=>w.level==='error')?'alert':'status'}"><h3>${esc(title)}</h3><ul>${unique.slice(0,12).map(w=>`<li>${w.run_name?'<strong>'+esc(w.run_name)+': </strong>':''}${esc(w.message)}${w.occurrences?` <span class="small">(${num(w.occurrences)} ${w.scope==='items'?'items':'recent requests'})</span>`:''}</li>`).join('')}</ul>${unique.length>12?'<p>Additional warnings are available in individual runs and request logs.</p>':''}</section>`;
}
function renderErrorStatistics(stats){
 if(!stats)return '';
 return `<section class="error-statistics spaced"><h3>Error statistics</h3><p>${num(stats.documents)} documents affected · ${num(stats.recovered)} recovered by retries · ${num(stats.failed)} failed · ${num(stats.fallbacks)} used fallback labels</p><p class="small">Based on processed documents. Occurrences count failed document/category attempts, including recovered retries; input errors without an API attempt count once. A document may appear under several error messages. In-flight documents appear after their results are saved.</p>${stats.by_error.length?`<div class="table-wrap"><table data-sort-key="job-errors"><thead><tr><th>Error message</th><th>Occurrences</th><th>Documents</th><th>Recovered</th><th>Failed</th><th>Fallback</th></tr></thead><tbody>${stats.by_error.map(r=>`<tr><td class="result-text">${esc(r.message)}</td><td>${num(r.occurrences)}</td><td>${num(r.documents)}</td><td>${num(r.recovered)}</td><td>${num(r.failed)}</td><td>${num(r.fallbacks)}</td></tr>`).join('')}</tbody></table></div>`:'<p class="muted">No errors recorded in processed documents.</p>'}</section>`;
}
async function showJob(id,initial=true) {
 const session=initial?beginDetail('job',id):detailSession;
 const job=await api('/jobs/'+id);
 if(!currentDetail(session)||selectedJob!==id)return;
 if(initial){resultAfter=0;$('#detail-title').textContent=job.name;$('#detail-body').innerHTML='<div id="job-live"></div><div id="request-log"></div><div id="job-results" class="spaced"></div><details id="job-error-panel"><summary>Error log</summary><p class="small">Includes failed attempts, even if a retry later succeeded. Refresh to see newly committed results.</p><div class="actions"><button data-action="errors-first">Load / refresh error log</button><button data-action="errors-next">Next 50</button><a class="button" id="errors-download">Download JSONL ↓</a></div><label><input type="checkbox" id="errors-recovered" checked>Include recovered retry errors</label><div id="job-errors"></div></details><details><summary>View / download job snapshot</summary><div class="actions"><button data-action="snapshot" data-id="'+id+'">Snapshot JSON ↓</button></div><pre>'+esc(JSON.stringify(job.snapshot,null,2))+'</pre></details>';$('#detail').showModal();}
 if(!$('#job-live'))return;
 const allowed=[];if(['queued','running'].includes(job.status))allowed.push(['pause','Pause']);if(job.status==='paused')allowed.push(['resume','Resume']);if(['queued','running','paused','pausing'].includes(job.status))allowed.push(['cancel','Cancel']);
 $('#job-live').innerHTML=`<div class="section-title">${badge(job.status)}<div class="actions">${allowed.map(([a,l])=>`<button data-action="control" data-control="${a}" data-id="${id}">${l}</button>`).join('')}</div></div><div class="stats"><div class="stat"><span>Processed</span><strong>${num(job.done)}</strong></div><div class="stat"><span>Total</span><strong>${num(job.total)}</strong></div><div class="stat"><span>Errors / fallbacks</span><strong>${num(job.failed)}</strong><small>${num(job.fallback_count)} fallback labels</small><button class="stat-action" data-action="errors-open" type="button">Inspect errors →</button></div><div class="stat"><span>API attempts</span><strong>${num(job.metrics.requests)}</strong></div></div><progress value="${job.done}" max="${job.total}" aria-label="Job progress"></progress><p class="small">Planned requests: ${num(job.query_count?.planned)} · Actual requests: ${num(job.metrics.requests)} · Completed component decisions: ${num(job.component_progress?.ok)} <button type="button" data-action="request-log" data-id="${id}">Inspect LLM requests</button></p><p class="muted">Active: ${metricNumber(job.runtime.active_seconds)} s · ${metricNumber(job.runtime.documents_per_second)} docs/s · ${esc(job.model)} · Ø ${job.metrics.avg_seconds.toFixed(2)} s per text (including retries) · ${num(job.metrics.prompt_tokens)} Input- / ${num(job.metrics.completion_tokens)} Output-Tokens</p>${renderDiagnostics(job.diagnostics)}${job.last_error&&['paused','pausing'].includes(job.status)?'<p class="error">'+esc(job.last_error)+'</p>':''}${renderErrorStatistics(job.error_statistics)}<div class="actions">${['completed','completed_with_errors','cancelled'].includes(job.status)?['csv','jsonl','parquet'].map(fmt=>`<a class="button" href="/api/jobs/${id}/export?format=${fmt}">${fmt.toUpperCase()} ↓</a>`).join(''):'<span class="muted">Exports are available once the job has completed or cancellation has finished.</span>'}</div>`;
 if(initial){await loadResults();if(!currentDetail(session)||selectedJob!==id)return;$('#errors-download').href='/api/jobs/'+id+'/errors?format=jsonl';}
}
async function loadResults() {
 const session=detailSession,id=selectedJob,after=resultAfter;
 const rows=await api('/jobs/'+id+'/results?after='+after);
 if(!currentDetail(session)||selectedJob!==id||resultAfter!==after)return;
 $('#job-results').innerHTML=`<div class="section-title"><h3>Results</h3><div class="actions"><button data-action="results-first">First page / refresh</button>${rows.length?`<button data-action="results-next" data-after="${rows.at(-1).row_no}">Next</button>`:''}</div></div>`+(rows.length?`<div class="table-wrap"><table><thead><tr><th>Row</th><th>Source data</th><th>Labels</th><th>Confidence / alternatives</th><th>Status / Rationale</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${r.row_no}</td><td class="result-text">${esc(JSON.stringify(r.source).slice(0,650))}</td><td>${Object.keys(r.task_results||{}).length?Object.entries(r.task_results).map(([k,v])=>esc(k)+': '+esc(v.labels===null?v.status:v.labels.join(', ')||'∅')).join('<br>'):(r.labels===null?'N/A':r.labels.map(esc).join(', ')||'∅')}</td><td>${r.self_reported_confidence==null?'n/a':Number(r.self_reported_confidence).toFixed(2)}<span class="muted">${r.alternative_interpretations?.length||0} alternatives</span></td><td class="result-text">${esc(r.error||r.rationale||r.status)}<details><summary>Confidence / alternatives / evidence / thinking / attempts</summary><pre>${esc(JSON.stringify({task_results:r.task_results,component_results:r.component_results,evidence:r.evidence,candidate_interpretations:r.candidate_interpretations,rationale:r.rationale,labels:r.labels,self_reported_confidence:r.self_reported_confidence,alternative_interpretations:r.alternative_interpretations,thinking:r.thinking,attempt_outputs:r.attempt_outputs},null,2))}</pre></details></td></tr>`).join('')}</tbody></table></div>`:'<p class="muted">No more results available.</p>');
}
function download(name,value) {const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
async function action(event) {
 const el=event.target.closest('[data-action]');if(!el)return;
 const a=el.dataset.action,id=el.dataset.id;
 try {
  if(a==='close')$('#editor').close();if(a==='close-detail'){$('#detail').close();selectedJob=null;}
  if(a==='new-task'||a==='edit-task')taskEditor(id);if(a==='new-profile'||a==='edit-profile')profileEditor(id);if(a==='new-dataset')datasetEditor();if(a==='new-job')await jobEditor();
  if(a==='add-category')$('#categories').insertAdjacentHTML('beforeend',categoryHTML());if(a==='remove-category')el.closest('.category').remove();
  if(a==='prompt-preview')await previewTask();
  if(a==='download-task')download('cca_lab-task.json',state.tasks.find(t=>t.id===id).spec);
  if(a==='delete-task'&&confirm('Delete this task? Existing job snapshots are preserved.')){await api('/tasks/'+id,{method:'DELETE'});await refresh();}
  if(a==='test-profile'){const r=await api('/profiles/'+id+'/models');toast(r.models.join(', ')||'No models available.');}
  if(a==='job-detail'){selectedEvaluation=null;await showJob(id);}
  if(a==='control'){if(el.dataset.control==='cancel'&&!confirm('Cancel this job? Completed results will be preserved.'))return;await api('/jobs/'+id+'/'+el.dataset.control,{method:'POST'});await refresh();}
  if(a==='results-next'){resultAfter=Number(el.dataset.after);await loadResults();}if(a==='results-first'){resultAfter=0;await loadResults();}
  if(a==='snapshot')download('cca_lab-job-'+id+'.json',(await api('/jobs/'+id)).snapshot);
  if(a==='dataset-preview'){const session=beginDetail('preview',id);const r=await api('/datasets/'+id+'/preview');if(!currentDetail(session))return;$('#detail-title').textContent='Dataset preview · first 10 rows';$('#detail-body').innerHTML='<pre>'+esc(JSON.stringify(r,null,2))+'</pre>';$('#detail').showModal();}
 }catch(e){if($('#editor').open)$('#form-error').textContent=e.message;else toast(e.message);}
}
$('#primary').onclick=()=>({results:refresh,prediction:predictionEditor,jobs:jobEditor,tasks:taskEditor,datasets:datasetEditor,profiles:profileEditor,evaluations:evaluationEditor,gold:goldEditor}[page])();
$('#editor-form').addEventListener('submit',submit);document.addEventListener('click',action);
$('#editor-form').addEventListener('change',e=>{if(e.target.name==='dataset_id'){if(edit.kind==='gold')updateGoldColumns();else if(edit.kind!=='composite-gold')updateColumns();}});
$('#detail').addEventListener('close',()=>{detailSession++;selectedJob=null;});
window.addEventListener('hashchange',render);
refresh().catch(e=>toast(e.message));setInterval(()=>{if(!document.hidden)refresh().catch(e=>toast(e.message));},3000);
