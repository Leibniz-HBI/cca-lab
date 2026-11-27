// Immediate, actionable composite validation without browser dependencies.
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const listeners={},elements={'#editor':{open:true},'#configuration-validation':{},'#editor-form button[type=submit]':{},'#configurations-table tbody':{children:[]}};
const ctx=vm.createContext({document:{addEventListener(type,fn){(listeners[type]??=[]).push(fn);}},$:(s)=>elements[s],edit:{kind:'prediction'},state:{},taskTitle:s=>s.composite?.title||s.codebook?.title,assert});
vm.runInContext(fs.readFileSync('cca_lab/static/configurations.js','utf8'),ctx);
vm.runInContext(`
const single={codebook:{title:'Topic',task:{classification_mode:'single_label',categories:[{id:'YES'}]}}};
const multi={codebook:{title:'Reasons',task:{classification_mode:'multi_label',categories:[{id:'NO'}]}}};
const instrument={spec:{composite:{title:'Any grouping',members:[{key:'topic',task:single},{key:'reasons',task:multi}]}}};
const mapping={member_mappings:{topic:{text_column:'first'},reasons:{text_column:'second'}}};
assert.match(configurationProblems({task_execution:'combined',strategy:'binary'},[instrument],mapping).join(' '),/Choose full-codebook classification or independent/);
assert.match(configurationProblems({task_execution:'independent',strategy:'binary'},[instrument],mapping).join(' '),/topic.*single-label/);
assert.match(configurationProblems({task_execution:'combined',strategy:'joint'},[{spec:single}],{}).join(' '),/requires a composite/);
assert.match(configurationProblems({task_execution:'independent',strategy:'joint',default_label:'YES'},[instrument],mapping).join(' '),/missing from “reasons”/);
assert.equal(configurationProblems({task_execution:'combined',strategy:'joint'},[instrument],mapping).length,0);
selectedExperimentTasks=()=>[instrument];experimentMapping=()=>mapping;
let selectedStrategy='binary';
configurationValues=()=>({task_execution:['combined'],strategy:[selectedStrategy],use_context:[false]});
experimentVariants=[{query:{task_execution:'combined',strategy:'joint'}}];
validateExperimentSelections();
assert.match($('#configuration-validation').textContent,/does not support binary/);
assert.equal($('#editor-form button[type=submit]').disabled,true);
selectedStrategy='joint';validateExperimentSelections();
assert.equal($('#configuration-validation').textContent,'');
assert.equal($('#editor-form button[type=submit]').disabled,false);
`,ctx);
assert.ok(listeners.change.length>0&&listeners.input.length>0);
console.log('PASS: generic composition, live actionable errors, and blocked/cleared Start state');
