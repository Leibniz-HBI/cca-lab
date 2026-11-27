// Saved revisions must be loaded before an editor can be reopened.
(async()=>{
 const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
 const app=fs.readFileSync('cca_lab/static/app.js','utf8'),requests=[],writes=[];
 const accountState={ready:true,project:{id:'project-a'}};
 const elements={'#app-version':{},'#health':{},'#detail':{open:false},'#editor-form':{},'#editor-form button[type=submit]':{},'#form-error':{}};
 elements['#editor']={open:true,close(){this.open=false;}};
 const ctx=vm.createContext({accountState,window:{accountState},$:(s)=>elements[s],Promise,FormData:class {},toast(){},render(){},
  readTask:()=>({codebook:{title:'Task'}}),
  api:(path,options)=>options?.method?Promise.resolve(writes.push({path,options})):new Promise(resolve=>requests.push({path,resolve})),assert});
 vm.runInContext('let refreshPromise=null,loading=false,state={},selectedJob=null,edit=null;',ctx);
 vm.runInContext(app.slice(app.indexOf('function refresh('),app.indexOf('function render()')),ctx);
 vm.runInContext(app.slice(app.indexOf('async function submit('),app.indexOf('function uploadFile(')),ctx);
 const resolveBatch=(start,revision)=>requests.slice(start,start+8).forEach(r=>r.resolve(r.path==='/health'?{version:'test',worker_online:true}:r.path==='/tasks'?[{id:'task',revision}]:[]));
 const background=vm.runInContext('refresh()',ctx);
 assert.equal(requests.length,8);
 assert.equal(vm.runInContext('refresh()',ctx),background);
 vm.runInContext("edit={kind:'task',id:'task',revision:1};",ctx);
 const saved=vm.runInContext('submit({preventDefault(){}})',ctx);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(writes.length,1);assert.equal(elements['#editor'].open,true);
 resolveBatch(0,1);await background;await new Promise(resolve=>setImmediate(resolve));
 assert.equal(requests.length,16);assert.equal(elements['#editor'].open,true);
 resolveBatch(8,2);await saved;
 assert.equal(elements['#editor'].open,false);
 vm.runInContext('assert.equal(state.tasks[0].revision,2);assert.equal(loading,false);',ctx);
 // A response from the previous project must not replace current workspace state.
 const oldProject=vm.runInContext('refresh()',ctx);
 accountState.project={id:'project-b'};resolveBatch(16,999);await oldProject;
 vm.runInContext('assert.equal(state.tasks[0].revision,2);',ctx);
 console.log('PASS: shared refreshes, post-save forced refresh, editor close ordering and stale project responses');
})().catch(error=>{console.error(error);process.exit(1);});
