// Asynchronous gold checks must not apply stale results or call a model.
(async()=>{
 const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
 const elements={'#editor':{open:true},'#evaluation-gold-check':{}},requests=[];
 let timer;
 const ctx=vm.createContext({document:{addEventListener(){}},$:(s)=>elements[s],edit:{kind:'evaluation'},
  setTimeout:fn=>{timer=fn;return 1;},clearTimeout(){},
  esc:v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
  api:(url,options)=>new Promise((resolve,reject)=>requests.push({url,options,resolve,reject})),assert});
 vm.runInContext(fs.readFileSync('cca_lab/static/configurations.js','utf8'),ctx);
 vm.runInContext(`
 let selected='first';
 selectedExperimentTasks=()=>[{id:'composite',revision:4}];
 evaluationGoldSelection=()=>({gold_id:selected,spec:{dataset_id:'csv',name:selected}});
 validateExperimentSelections=()=>{};
 scheduleGoldCheck();assert.equal(edit.goldCheck.pending,true);
 `,ctx);
 let current=timer();assert.equal(requests.length,1);
 assert.equal(requests[0].url,'/evaluations/validate-gold');
 assert.deepEqual(JSON.parse(requests[0].options.body),{task_id:'composite',gold_id:'first'});
 requests[0].resolve({checked_rows:14,members:3,not_applicable_decisions:13});await current;
 vm.runInContext(`assert.equal(edit.goldCheck.valid,true);scheduleGoldCheck();`,ctx);
 assert.equal(requests.length,1); // Cache the same completed selection.
 vm.runInContext(`selected='stale';scheduleGoldCheck();`,ctx);const stale=timer();
 vm.runInContext(`selected='current';scheduleGoldCheck();`,ctx);current=timer();
 requests[2].resolve({checked_rows:14,members:3,not_applicable_decisions:13});await current;
 requests[1].reject(Error('Old mapping failed'));await stale;
 vm.runInContext(`assert.equal(edit.goldCheck.valid,true);assert.ok(!edit.goldCheck.error);`,ctx);
 assert.ok(!elements['#evaluation-gold-check'].innerHTML.includes('Old mapping'));
 vm.runInContext(`selected='bad';scheduleGoldCheck();`,ctx);current=timer();
 requests[3].reject(Error('<img src=x onerror=alert(1)> U15 belongs to another member'));await current;
 vm.runInContext(`assert.equal(edit.goldCheck.valid,false);`,ctx);
 assert.ok(!elements['#evaluation-gold-check'].innerHTML.includes('<img'));
 assert.ok(elements['#evaluation-gold-check'].innerHTML.includes('&lt;img'));
 assert.ok(elements['#evaluation-gold-check'].innerHTML.includes('gold-recheck'));
 vm.runInContext(`scheduleGoldCheck(true);`,ctx);current=timer();
 requests[4].resolve({checked_rows:14,members:3,not_applicable_decisions:13});await current;
 vm.runInContext(`assert.equal(edit.goldCheck.valid,true);selected='cancelled';scheduleGoldCheck();`,ctx);
 elements['#editor'].open=false;await timer();assert.equal(requests.length,5);
 console.log('PASS: read-only gold-check payloads, pending state, caching, stale responses, retry, escaping and cancelled dialogs');
})().catch(error=>{console.error(error);process.exit(1);});
