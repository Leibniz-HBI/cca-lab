'use strict';
// Composition is application metadata; constituent CCA codebooks stay intact.
const defaultCompositeInstructions='No specific dependency between the named input fields or task decisions is assumed. Apply each codebook to its own target, using shared context only as permitted by its coding rules. Do not invent dependencies or force agreement between task outputs.';
const compositeGuidance='The default assumes no specific dependency. If your input fields, data items, or task decisions depend on one another, edit the composite instructions below: describe which items belong together, which context each task may use, and how the decisions relate. Different CSV rows are always separate items; place related texts in columns of the same row.';
function compositeMemberHTML(member={}){
 const ordinary=state.tasks.filter(t=>!t.spec.composite);
 const pinned=member.task?`<p class="small">Pinned revision ${member.task_revision}: ${esc(taskTitle(member.task))}. Empty target: ${esc(({no_label:'no labels',not_applicable:'N/A',default_label:'category '+member.task.empty_text?.label})[member.task.empty_text?.mode||'no_label'])}. To change this rule, edit the ordinary task, then select “Use latest revision” here and save the composite.</p>`:'';
 return `<div class="composite-member category" data-pinned="${esc(JSON.stringify(member))}"><div class="category-head"><strong>Task member</strong><button type="button" data-action="composite-remove">Remove</button></div><div class="grid">${input('Unique member key','member_key',member.key||'','text','required pattern="[A-Za-z][A-Za-z0-9_\\-]{0,63}" maxlength="64"')}${select('Codebook','member_task',ordinary.map(t=>option(t.id,taskTitle(t.spec),member.task_id)).join('')+(member.task&&!ordinary.some(t=>t.id===member.task_id)?option(member.task_id,taskTitle(member.task)+' (saved snapshot)',member.task_id):''))}</div>${pinned}<button type="button" data-action="composite-latest">Use latest revision</button></div>`;
}
function compositeEditor(id=null,seed=null){
 const saved=state.tasks.find(t=>t.id===id),spec=saved?.spec||seed;
 if(!spec&&!state.tasks.some(t=>!t.spec.composite)){toast('Create at least one ordinary codebook before composing tasks.');return;}
 const c=spec?.composite||{title:'',description:'',instructions:defaultCompositeInstructions,members:[{key:'task_1'}],examples:[]};
 openEditor(saved?'Edit composite task':'Create composite task',`${input('Title','title',c.title,'text','required maxlength=200')}${area('Description','description',c.description)}<div class="notice">${esc(compositeGuidance)}</div>${area('Composite instructions / meta prompt','composite_instructions',c.instructions)}<p id="composite-default-notice" class="small" role="status"></p><section><div class="section-title"><h3>Named task members</h3><button type="button" data-action="composite-add">+ Member</button></div><p class="small">Use any member names, such as topic, sentiment or actor. Each member gets its own target-column mapping and results. You may reuse a codebook. Codebook revisions are pinned when saved.</p><div id="composite-members">${c.members.map(compositeMemberHTML).join('')}</div></section><details><summary>Complete composite examples (optional)</summary><p class="small">Author complete examples explicitly; unrelated codebook examples are never joined. JSON array of {"inputs":{"member_key":"text"},"tasks":{"member_key":{"labels":["ID"],"explanation":"optional"}}}, with every member included. Keep evaluation gold rows separate.</p>${area('Composite example annotations (JSON)','composite_examples',JSON.stringify(c.examples||[],null,2))}</details><details><summary>Combined prompt preview</summary><button type="button" data-action="composite-preview">Generate preview</button><div id="composite-preview" hidden></div></details>`,'composite',id);
 edit.revision=saved?.revision;updateCompositeNotice();
}
function updateCompositeNotice(){
 if(edit?.kind!=='composite')return;
 const unchanged=$('[name=composite_instructions]').value.trim()===defaultCompositeInstructions;
 $('#composite-default-notice').textContent=unchanged?'Default dependency instructions are unchanged. Edit them if dependencies exist between your input items or task decisions.':'Your dependency instructions will be included in the combined meta prompt and saved in the task revision.';
}
function readComposite(){
 const members=[...document.querySelectorAll('.composite-member')].map(el=>{
  const pinned=JSON.parse(el.dataset.pinned),task_id=el.querySelector('[name=member_task]').value;
  return {...(pinned.task_id===task_id?pinned:{}),key:el.querySelector('[name=member_key]').value.trim(),task_id};
 });
 if(!members.length)throw Error('Add at least one task member.');
 if(new Set(members.map(m=>m.key)).size!==members.length)throw Error('Each task member needs a unique key.');
 const instructions=$('[name=composite_instructions]').value.trim();if(!instructions)throw Error('Enter composite instructions. Describe any dependencies or retain the default.');
 const examples=JSON.parse($('[name=composite_examples]').value||'[]');if(!Array.isArray(examples))throw Error('Composite examples must be a JSON array.');
 return {composite:{title:$('[name=title]').value,description:$('[name=description]').value,instructions,members,examples}};
}
function renderMemberMappings(){
 const box=$('#member-mappings');if(!box)return;
 const previous={};box.querySelectorAll('select').forEach(el=>previous[el.name]=el.value);
 const tasks=selectedExperimentTasks(),members=tasks.flatMap(t=>t.spec.composite?.members||[]),unique=[...new Map(members.map(m=>[m.key,m])).values()];
 const dataset=state.datasets.find(d=>d.id===$('[name=dataset_id]')?.value),columns=dataset?.columns||[];
 const allComposite=tasks.length>0&&tasks.every(t=>t.spec.composite);
 for(const name of ['text_column','context_column']){const el=$(`[name=${name}]`);if(el)el.closest('label').hidden=allComposite;}
 box.innerHTML=unique.length?`<h3>Composite target mappings</h3><p class="small">One row is one input item. Map each member to its target column. Columns may be shared. Combined execution sees every member target. Independent execution sees other targets only when context is enabled.</p>${unique.map(m=>`<div class="grid"><strong>${esc(m.key)} · ${esc(taskTitle(m.task))}</strong>${select('Target text','member_text_'+m.key,columns.map(c=>option(c,c,previous['member_text_'+m.key]||m.key)).join(''))}${select('Additional context (optional)','member_context_'+m.key,option('','No additional context')+columns.map(c=>option(c,c,previous['member_context_'+m.key])).join(''))}</div>`).join('')}`:'';
}
function compositeGoldEditor(datasetId=null,goldId=null,taskId=null){
 const saved=state.goldSets.find(g=>g.id===goldId),composites=state.tasks.filter(t=>t.spec.composite),ready=state.datasets.filter(d=>d.status==='ready'&&d.total);
 if(saved)composites.unshift({id:'saved-members',spec:{composite:{title:'Saved gold member mappings',members:Object.entries(saved.spec.members).map(([key,value])=>({key,task:{codebook:{title:key,task:{classification_mode:value.mode==='single'?'single_label':'multi_label'}}}}))}}});
 if(!composites.length||!ready.length){toast('Create a composite task and import a dataset first.');return;}
 const matching=composites.find(t=>t.id===taskId)||composites.find(t=>JSON.stringify(Object.keys(saved?.spec.members||{}).sort())===JSON.stringify(t.spec.composite.members.map(m=>m.key).sort()))||composites[0];
 openEditor(saved?'Edit composite gold dataset':'Register composite gold dataset',`${input('Name','name',saved?.spec.name||'Composite gold standard','text','required')}${select('Imported CSV','dataset_id',ready.map(d=>option(d.id,d.name,saved?.spec.dataset_id||datasetId)).join(''))}${select('Composite task for mapping','gold_composite',composites.map(t=>option(t.id,taskTitle(t.spec),matching.id)).join(''))}${select('Document ID','doc_id_column','')}<div id="composite-gold-mappings"></div><p class="small">Gold columns are never included in prompts. Reusing the same target column is allowed. For empty targets, blank gold means no labels and NA or N/A marks unavailable gold. For nonempty multi-label targets, blank gold means no labels only when explicitly enabled. The task controls empty-target handling. Used registrations are revised to preserve previous evaluations.</p>`,'composite-gold',goldId);
 edit.savedGold=saved?.spec;edit.goldTasks=composites;edit.goldMappingDrafts={};updateCompositeGoldColumns();
}
function updateCompositeGoldColumns(){
 const d=state.datasets.find(d=>d.id===$('[name=dataset_id]').value),task=edit.goldTasks.find(t=>t.id===$('[name=gold_composite]').value);
 if(edit.goldMappingDataset){
  const previous=edit.goldMappingDrafts[edit.goldMappingDataset]||{},members={...previous.members};
  document.querySelectorAll('#composite-gold-mappings [data-gold-member]').forEach(el=>{
   const key=el.dataset.goldMember,value=name=>el.querySelector('[name='+name+'_'+key+']');
   members[key]={...members[key],text_column:value('gold_text').value,gold_column:value('gold_labels').value,context_column:value('gold_context').value,
    separator:value('gold_separator')?.value??members[key]?.separator??'|',allow_empty:value('gold_empty')?.checked??members[key]?.allow_empty??false};
  });
  edit.goldMappingDrafts[edit.goldMappingDataset]={doc_id_column:$('[name=doc_id_column]').value,members};
 }
 const saved=edit.goldMappingDrafts[d.id]||(edit.savedGold?.dataset_id===d.id?edit.savedGold:null);
 const valid=(value,fallback='')=>d.columns.includes(value)?value:d.columns.includes(fallback)?fallback:'';
 const docId=valid(saved?.doc_id_column??'doc_id');
 $('[name=doc_id_column]').innerHTML=option('','Choose the document-ID column',docId)+d.columns.map(c=>option(c,c,docId)).join('');
 $('[name=doc_id_column]').required=true;
 $('#composite-gold-mappings').innerHTML=task.spec.composite.members.map(m=>{
  const v=saved?.members?.[m.key]||{},multi=m.task.codebook.task.classification_mode==='multi_label';
  const text=valid(v.text_column??m.key),gold=valid(v.gold_column??m.key+'_gold');
  return `<section class="cca-section" data-gold-member="${esc(m.key)}"><h3>${esc(m.key)} · ${esc(taskTitle(m.task))}</h3><div class="grid">${select('Target text','gold_text_'+m.key,option('','Choose target text',text)+d.columns.map(c=>option(c,c,text)).join(''))}${select('Gold labels','gold_labels_'+m.key,option('','Choose gold labels',gold)+d.columns.map(c=>option(c,c,gold)).join(''))}${select('Additional context (optional)','gold_context_'+m.key,option('','No additional context')+d.columns.map(c=>option(c,c,v.context_column)).join(''))}${multi?input('Gold separator','gold_separator_'+m.key,v.separator||'|','text','required maxlength=16')+`<label><input type="checkbox" name="gold_empty_${esc(m.key)}" ${v.allow_empty?'checked':''}>Empty gold cell = no labels</label>`:'<p>Single-label: exactly one category ID.</p>'}</div></section>`;
 }).join('');
 $('#composite-gold-mappings').querySelectorAll('select[name^=gold_text_],select[name^=gold_labels_]').forEach(el=>el.required=true);
 edit.goldMappingDataset=d.id;
}
async function submitCompositeGold(f){
 const task=edit.goldTasks.find(t=>t.id===f.get('gold_composite'));
 for(const member of task.spec.composite.members)if(!f.get('gold_text_'+member.key)||!f.get('gold_labels_'+member.key))throw Error('Member “'+member.key+'”: choose its target-text and gold-label columns.');
 const members=Object.fromEntries(task.spec.composite.members.map(m=>[m.key,{text_column:f.get('gold_text_'+m.key),gold_column:f.get('gold_labels_'+m.key),context_column:f.get('gold_context_'+m.key)||null,mode:m.task.codebook.task.classification_mode==='single_label'?'single':'multi',separator:f.get('gold_separator_'+m.key)||'|',allow_empty:f.has('gold_empty_'+m.key)}]));
 await api('/gold-sets'+(edit.id?'/'+edit.id:''),{method:edit.id?'PUT':'POST',body:JSON.stringify({name:f.get('name'),dataset_id:f.get('dataset_id'),doc_id_column:f.get('doc_id_column'),members})});
}
document.addEventListener('input',e=>{if(e.target.name==='composite_instructions')updateCompositeNotice();});
document.addEventListener('change',e=>{if(edit?.kind==='composite-gold'&&['dataset_id','gold_composite'].includes(e.target.name))updateCompositeGoldColumns();});
document.addEventListener('click',async e=>{
 const el=e.target.closest('[data-action]');if(!el)return;
 try{
  const a=el.dataset.action;
  if(a==='new-composite')compositeEditor();
  if(a==='composite-add')$('#composite-members').insertAdjacentHTML('beforeend',compositeMemberHTML({key:'task_'+(document.querySelectorAll('.composite-member').length+1)}));
  if(a==='composite-remove')el.closest('.composite-member').remove();
  if(a==='composite-latest'){const row=el.closest('.composite-member');row.dataset.pinned='{}';const notice=row.querySelector('p');if(notice)notice.textContent='The current library revision will be pinned when saved.';}
  if(a==='composite-preview'){const preview=await api('/tasks/preview-request',{method:'POST',body:JSON.stringify({task:readComposite(),query:{model:'preview',task_execution:'combined'}})});$('#composite-preview').hidden=false;$('#composite-preview').innerHTML=jsonViewer(preview.request);}
  if(a==='composite-gold')compositeGoldEditor(null,null,el.dataset.id);
 }catch(error){if($('#editor').open)$('#form-error').textContent=error.message;else toast(error.message);}
});
