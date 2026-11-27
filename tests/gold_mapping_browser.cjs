// Regression for reaction accidentally reading "User request: codes".
(async()=>{
 const fs=require('fs'),path=require('path'),assert=require('node:assert/strict');
 const browser=await require('playwright').chromium.launch({headless:true,...(process.env.CCA_LAB_BROWSER_CHANNEL?{channel:process.env.CCA_LAB_BROWSER_CHANNEL}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1100}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('response',r=>{if(r.status()>=500)errors.push(r.status()+' '+r.url());});
  const url=process.env.CCA_LAB_TEST_URL||'http://127.0.0.1:8101';await require('./browser_auth.cjs')(page,url);
  const post=async(p,data)=>{const r=await page.request.post(url+'/api'+p,{data});assert.ok(r.ok(),await r.text());return r.json();};
  const poll=async fn=>{for(let i=0;i<200;i++){if(await fn())return;await new Promise(r=>setTimeout(r,100));}throw Error('Timed out');};
  const keys=['request','reply','reaction'],tasks=[],codes=['U15','G11','R11'];
  const book=JSON.parse(fs.readFileSync(path.join(__dirname,'../examples/task.cca.json'),'utf8'));
  book.task.classification_mode='multi_label';book.examples=[];
  for(let i=0;i<3;i++)tasks.push(await post('/tasks',{codebook:{...book,title:'Mapping '+keys[i],task:{...book.task,categories:[{id:codes[i],label:codes[i],definition:'Test category'}]}},empty_text:{mode:'not_applicable'}}));
  const members=keys.map((key,i)=>({key,task_id:tasks[i].id}));
  const task=await post('/tasks',{composite:{title:'Mapping retention',members}}),otherTask=await post('/tasks',{composite:{title:'Same named members',members}});
  const fields=['doc_id','alternate_id','Request text','Reply text','Reaction text','User request: codes','Reply codes','Reaction codes'];
  const data=fields.join(',')+'\n'+Array.from({length:14},(_,i)=>[i+1,'a'+(i+1),'Question','Answer',i===13?'Thanks':'','U15','G11',i===13?'R11':'NA'].join(',')).join('\n')+'\n';
  const first=await page.request.post(url+'/api/datasets?filename=human-headers.csv',{data}).then(r=>r.json());
  const second=await page.request.post(url+'/api/datasets?filename=another-csv.csv',{data}).then(r=>r.json());
  await poll(async()=>(await page.request.get(url+'/api/datasets').then(r=>r.json())).filter(d=>[first.id,second.id].includes(d.id)&&d.status==='ready').length===2);
  await post('/profiles',{name:'Mapping mock',provider:'mock'});
  await page.goto(url+'/#tasks');await page.locator(`[data-action=composite-gold][data-id="${task.id}"]`).click();
  await page.locator('[name=dataset_id]').selectOption(first.id);
  for(const key of keys){assert.equal(await page.locator('[name=gold_text_'+key+']').inputValue(),'');assert.equal(await page.locator('[name=gold_labels_'+key+']').inputValue(),'');}
  const texts=['Request text','Reply text','Reaction text'],golds=['User request: codes','Reply codes','Reaction codes'];
  const fill=async separator=>{for(let i=0;i<3;i++){await page.locator('[name=gold_text_'+keys[i]+']').selectOption(texts[i]);await page.locator('[name=gold_labels_'+keys[i]+']').selectOption(golds[i]);await page.locator('[name=gold_separator_'+keys[i]+']').fill(separator);await page.locator('[name=gold_empty_'+keys[i]+']').check();}};
  await fill('; ');await page.locator('[name=doc_id_column]').selectOption('alternate_id');
  await page.locator('[name=gold_composite]').selectOption(otherTask.id);
  for(let i=0;i<3;i++){assert.equal(await page.locator('[name=gold_labels_'+keys[i]+']').inputValue(),golds[i]);assert.equal(await page.locator('[name=gold_separator_'+keys[i]+']').inputValue(),'; ');}
  assert.equal(await page.locator('[name=doc_id_column]').inputValue(),'alternate_id');
  await page.locator('[name=dataset_id]').selectOption(second.id);
  for(const key of keys)assert.equal(await page.locator('[name=gold_labels_'+key+']').inputValue(),'');
  await fill('|');await page.locator('[name=dataset_id]').selectOption(first.id);
  assert.equal(await page.locator('[name=doc_id_column]').inputValue(),'alternate_id');
  for(let i=0;i<3;i++){assert.equal(await page.locator('[name=gold_labels_'+keys[i]+']').inputValue(),golds[i]);assert.equal(await page.locator('[name=gold_separator_'+keys[i]+']').inputValue(),'; ');assert.equal(await page.locator('[name=gold_empty_'+keys[i]+']').isChecked(),true);}
  await page.locator('[name=dataset_id]').selectOption(second.id);assert.equal(await page.locator('[name=gold_separator_reaction]').inputValue(),'|');
  await page.locator('[name=dataset_id]').selectOption(first.id);await page.locator('[name=doc_id_column]').selectOption('doc_id');
  await page.locator('[name=gold_labels_reaction]').selectOption('User request: codes');
  await page.locator('#editor-form button[type=submit]').click();await page.locator('#editor').waitFor({state:'hidden'});
  const gold=(await page.request.get(url+'/api/gold-sets').then(r=>r.json())).find(g=>g.spec.dataset_id===first.id);
  await page.goto(url+'/#tasks');await page.locator(`[data-action=workflow-evaluate-task][data-id="${task.id}"]`).click();
  await page.locator('#evaluation-gold-check [role=alert]').waitFor();
  const error=await page.locator('#evaluation-gold-check').innerText();assert.match(error,/Gold-Row 14/);assert.match(error,/User request: codes/);assert.match(error,/U15/);assert.match(error,/member\(s\) request/);
  assert.match(await page.locator('#evaluation-registered-gold-mappings').innerText(),/reaction.*User request: codes/);
  await page.waitForFunction(()=>document.querySelector('[name=config_models]')?.options.length>0);await page.locator('[name=config_models]').selectOption({index:0});
  await page.locator('[data-action=config-generate]').click();assert.equal(await page.locator('#editor-form button[type=submit]').isDisabled(),true);
  assert.equal((await page.request.get(url+'/api/jobs').then(r=>r.json())).length,0);
  assert.equal((await page.request.get(url+'/api/gold-sets').then(r=>r.json())).length,1);
  await page.locator('#editor [data-action=close]').first().click();await page.goto(url+'/#gold');await page.locator(`[data-action=gold-edit][data-id="${gold.id}"]`).click();
  await page.locator('[name=gold_labels_reaction]').selectOption('Reaction codes');await page.locator('#editor-form button[type=submit]').click();await page.locator('#editor').waitFor({state:'hidden'});
  await page.goto(url+'/#tasks');await page.locator(`[data-action=workflow-evaluate-task][data-id="${task.id}"]`).click();
  await page.waitForFunction(()=>edit.goldCheck?.valid===true);
  assert.match(await page.locator('#evaluation-gold-check').innerText(),/14 rows.*3 task members.*13 N\/A/);
  await page.waitForFunction(()=>document.querySelector('[name=config_models]')?.options.length>0);await page.locator('[name=config_models]').selectOption({index:0});await page.locator('[name=config_task_execution]').selectOption('combined');
  await page.locator('[data-action=config-generate]').click();await page.waitForFunction(()=>!document.querySelector('#editor-form button[type=submit]').disabled);
  await page.locator('#editor-form button[type=submit]').click();await page.locator('#editor').waitFor({state:'hidden'});
  const evaluation=(await page.request.get(url+'/api/evaluations').then(r=>r.json())).find(e=>e.task_snapshot.task_id===task.id);
  await poll(async()=>(await page.request.get(url+'/api/evaluations/'+evaluation.id).then(r=>r.json())).report_ready);
  assert.equal((await page.request.get(url+'/api/evaluations/'+evaluation.id).then(r=>r.json())).failed,0);
  assert.deepEqual(errors,[]);
  console.log('PASS: explicit mapping choices, retained edits across CSV/task changes, row-14 namespace error before Start, and corrected evaluation');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
