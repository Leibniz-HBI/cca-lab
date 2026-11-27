"""Regressions for the 8,192-total-token failure pattern in the supplied logs."""
import json

import httpx
import pytest

from cca_lab.db import connect,dumps
from cca_lab.diagnostics import prompt_diagnostics,length_diagnostics,next_output_budget
from cca_lab.experiment import compile_request,perform
from cca_lab.models import Query,Task,Profile
from cca_lab.worker import tick
from test_experiments import BOOK,client,setup


def response(query=None,provider='ollama',prompt=8165,generated=27,content='',reason='length',http_status=200,error=None):
    query=query or Query(model='test')
    profile=Profile(name='Test',provider=provider,base_url='http://test')
    items=[{'id':'1','text':'Alpha'}]
    path,body,task=compile_request(Task(**BOOK),query,profile,items)
    data=({'message':{'content':content,'thinking':'Brief thinking'},'done_reason':reason,'prompt_eval_count':prompt,'eval_count':generated}
          if provider=='ollama' else {'choices':[{'message':{'content':content,'reasoning':'Brief thinking'},'finish_reason':reason}],
                                     'usage':{'prompt_tokens':prompt,'completion_tokens':generated}})
    with httpx.Client(transport=httpx.MockTransport(lambda _:httpx.Response(http_status,json=error or data))) as client:
        return perform(profile,query,task,items,path,body,client)


@pytest.mark.parametrize('provider',['ollama','openai'])
@pytest.mark.parametrize('budget',[8192,16384,32768])
def test_under_budget_length_stop_is_not_output_exhaustion(provider,budget):
    query=Query(model='test',max_tokens=budget,context_window=None)
    out=response(query,provider)
    assert out['context_limit_reached'] and not out['output_limit_reached']
    assert out['limit_kind']=='context_suspected' and out['pause_recommended']
    assert '27' in out['error'] and 'context-window' in out['error']
    assert next_output_budget(query,out)==budget


def test_exact_context_limit_and_bounded_output_growth():
    query=Query(model='test',context_window=8192,max_tokens=1024)
    out=response(query,prompt=6500,generated=1024,content='{"results":[')
    assert out['output_limit_reached'] and not out['pause_recommended']
    assert next_output_budget(query,out)==1692
    query=query.model_copy(update={'max_tokens':1692})
    out=response(query,prompt=6500,generated=1692)
    assert out['limit_kind']=='context' and out['pause_recommended']
    assert not out['output_limit_reached'] and next_output_budget(query,out)==1692


def test_valid_answer_at_a_length_stop_is_retained_with_warning():
    out=response(content=dumps({'results':[{'id':'1','labels':['A']}]}))
    assert out['valid_results']==1 and out['results']['1']['status']=='ok'
    assert out['context_limit_reached'] and not out['pause_recommended']
    assert any(w['code']=='context_limit_suspected' for w in out['warnings'])


def test_unknown_stop_usage_and_thinking_only_do_not_trigger_blind_growth():
    query=Query(model='test')
    out=response(query,prompt=0,generated=0)
    assert out['limit_kind']=='unknown' and not out['output_limit_reached']
    assert next_output_budget(query,out)==8192
    out=response(query,prompt=0,generated=0,reason=None)
    assert any(w['code']=='thinking_without_answer' for w in out['warnings'])
    assert not out['output_limit_reached']


def test_invalid_usage_is_visible_and_does_not_break_diagnostics():
    out=response(prompt='unknown',generated=-1)
    assert out['prompt_tokens']==0 and out['completion_tokens']==0
    assert not out['output_limit_reached']
    assert any(w['code']=='invalid_token_usage' for w in out['warnings'])


@pytest.mark.parametrize('status,error,code',[
    (400,{'error':{'code':'context_length_exceeded','message':'Maximum context length is 8192'}},'context_rejected'),
    (500,{'error':'CUDA out of memory'},'server_memory_exhausted'),
    (401,{'error':'bad credential SECRET'},'authentication_failed'),
    (404,{'error':'model missing'},'model_or_endpoint_unavailable'),
    (413,{'error':'too large'},'request_too_large'),
    (400,{'error':'think is not supported by this model'},'thinking_control_rejected'),
    (422,{'error':'Invalid JSON schema'},'structured_output_rejected'),
])
def test_server_configuration_errors_are_actionable(status,error,code):
    out=response(http_status=status,error=error)
    assert out['pause_recommended'] and out['error_type']==code
    assert 'HTTP '+str(status) in out['error'] and 'SECRET' not in out['error']


def test_explicit_context_is_native_only_for_ollama_and_validated():
    query=Query(model='test',context_window=32768,max_tokens=8192)
    for provider in ('ollama','openai'):
        _,body,_=compile_request(Task(**BOOK),query,Profile(name='test',provider=provider),[{'id':'1','text':'A'}])
        if provider=='ollama':assert body['options']['num_ctx']==32768 and body['options']['num_predict']==8192
        else:assert 'context_window' not in body and 'options' not in body and body['max_tokens']==8192
    with pytest.raises(ValueError,match='smaller than the model context'):
        Query(model='test',context_window=8192,max_tokens=8192)
    with pytest.raises(ValueError,match='Model context window'):
        Query(model='test',extra_body={'num_ctx':32768})


def test_prompt_checks_include_codebooks_examples_schema_and_all_messages():
    messages=[{'role':'system','content':'A'*30341}]
    for i in range(62):
        messages.extend([{'role':'user','content':'Example '*20},{'role':'assistant','content':dumps({'member':'test','labels':['A']})}])
    messages.append({'role':'user','content':'Target'})
    diagnostics=prompt_diagnostics({'messages':messages},Query(model='test',context_window=None),'ollama')
    assert diagnostics['prompt']['message_count']==126 and diagnostics['prompt']['reference_examples']==62
    assert {w['code'] for w in diagnostics['warnings']}=={'unknown_context_capacity','many_reference_examples'}
    diagnostics=prompt_diagnostics({'messages':messages},Query(model='test',context_window=8192,max_tokens=4096),'ollama')
    assert 'estimated_context_overflow' in {w['code'] for w in diagnostics['warnings']}
    assert 'approximate' in diagnostics['warnings'][0]['message']


@pytest.mark.parametrize('compiler',['roles','system'])
def test_reference_count_matches_both_compilers(compiler):
    query=Query(model='test',prompt_compiler=compiler)
    _,body,_=compile_request(Task(**BOOK),query,Profile(name='test'),[{'id':'1','text':'Alpha'}])
    assert prompt_diagnostics(body,query,'openai')['prompt']['reference_examples']==1


@pytest.mark.parametrize('parent',['evaluation','prediction'])
def test_context_guard_pauses_without_wasting_retries_and_resume_preserves_budget(client,monkeypatch,parent):
    dataset,task,profile,gold,query=setup(client,{'concurrency':1,'context_window':32768})
    client.put('/api/profiles/'+profile,json={'name':'Ollama','provider':'ollama','base_url':'http://test'})
    variant={'name':'v','profile_id':profile,'query':query}
    if parent=='evaluation':
        result=client.post('/api/evaluations',json={'name':'Guard','task_id':task,'gold_id':gold,'variants':[variant]})
        endpoint='/api/evaluations/'+result.json()['id']
    else:
        result=client.post('/api/predictions',json={'name':'Guard','dataset_id':dataset,'task_ids':[task],'text_column':'text','variants':[variant]})
        endpoint='/api/predictions/'+result.json()['id']
    job=result.json()['job_ids'][0];requests=[];fixed=False;original_post=httpx.Client.post
    def fake_post(self,url,**kwargs):
        if not str(url).startswith('http://test/'):return original_post(self,url,**kwargs)
        body=kwargs['json'];requests.append(body)
        samples=json.loads(body['messages'][-1]['content'])['samples']
        data=({'message':{'content':'','thinking':'Thinking'},'prompt_eval_count':8165,'eval_count':27,'done_reason':'length'} if not fixed else
              {'message':{'content':dumps({'results':[{'id':i['id'],'labels':['A']} for i in samples]})},'prompt_eval_count':900,'eval_count':30,'done_reason':'stop'})
        return httpx.Response(200,json=data,request=httpx.Request('POST',url))
    monkeypatch.setattr(httpx.Client,'post',fake_post)
    tick();tick()
    info=client.get('/api/jobs/'+job).json()
    assert info['status']=='paused' and info['requests']==1 and info['done']==0
    assert requests[0]['options']['num_ctx']==32768
    assert any(w['code']=='context_limit_suspected' for w in client.get(endpoint).json()['diagnostics']['warnings'])
    assert any(w['code']=='protective_pause' for w in info['diagnostics']['warnings'])
    fixed=True
    assert client.post('/api/jobs/'+job+'/resume').status_code==200
    for _ in range(12):tick()
    info=client.get('/api/jobs/'+job).json()
    assert info['status']=='completed' and info['done']==3 and info['failed']==0
    assert all(r['options']['num_predict']==8192 for r in requests)
    assert info['snapshot']['query']['context_window']==32768


def test_historical_logs_show_context_ceiling_without_mutation(client):
    dataset,task,profile,_,query=setup(client)
    created=client.post('/api/jobs',json={'name':'Old failure','task_id':task,'dataset_id':dataset,'profile_id':profile,'text_column':'text','query':query})
    job=created.json()['id']
    with connect() as db:
        for i,budget in enumerate((8192,16384,32768,65536)):
            output={'content':'','finish_reason':'length','max_tokens':budget,'error':'ValueError: Output token budget exhausted before a JSON response was produced'}
            db.execute('INSERT INTO llm_requests(id,job_id,category,batch_start,inputs,request_json,status,output_json,created,prompt_tokens,completion_tokens) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (str(i),job,'',1,'[]','{}','finished',dumps(output),i,8165,27))
        before=[tuple(r) for r in db.execute('SELECT id,output_json FROM llm_requests ORDER BY id')]
    diagnostics=client.get('/api/jobs/'+job).json()['diagnostics']
    assert 'repeated_context_ceiling' in {w['code'] for w in diagnostics['warnings']}
    assert '8,192' in next(w['message'] for w in diagnostics['warnings'] if w['code']=='repeated_context_ceiling')
    with connect() as db:assert before==[tuple(r) for r in db.execute('SELECT id,output_json FROM llm_requests ORDER BY id')]


def test_compact_preflight_warns_on_long_codebooks_without_calling_model(client,monkeypatch):
    dataset,task,profile,_,query=setup(client,{'context_window':None})
    spec=json.loads(json.dumps(BOOK));spec['codebook']['task']['instructions']='Long coding instructions. '*3000
    task=client.post('/api/tasks',json=spec).json()['id']
    def no_call(*args,**kwargs):raise AssertionError('Preflight must never call a model')
    monkeypatch.setattr('cca_lab.executor.perform',no_call)
    result=client.post('/api/experiments/preflight',json={'task_id':task,'dataset_id':dataset,'profile_id':profile,'text_column':'text','query':query})
    assert result.status_code==200,result.text
    value=result.json()
    assert 'request' not in value and value['diagnostics']['prompt']['message_chars']>60000
    assert any(w['code']=='unknown_context_capacity' for w in value['diagnostics']['warnings'])


def test_near_budget_stop_is_reported_as_uncertain():
    out=response(Query(model='test',max_tokens=1024),prompt=1000,generated=1023)
    assert out['limit_kind']=='unknown' and not out['pause_recommended']
    assert not out['output_limit_reached']


def test_guard_does_not_leave_fully_drained_terminal_run_paused(client,monkeypatch):
    import threading
    dataset,task,profile,_,query=setup(client,{'concurrency':3,'retries':0})
    client.put('/api/profiles/'+profile,json={'name':'Ollama','provider':'ollama','base_url':'http://test'})
    job=client.post('/api/jobs',json={'name':'Drain','task_id':task,'dataset_id':dataset,'profile_id':profile,'text_column':'text','query':query}).json()['id']
    barrier=threading.Barrier(3);original=httpx.Client.post
    def limited(self,url,**kwargs):
        if not str(url).startswith('http://test/'):return original(self,url,**kwargs)
        barrier.wait(timeout=10)
        return httpx.Response(200,json={'message':{'content':''},'prompt_eval_count':8165,'eval_count':27,'done_reason':'length'},request=httpx.Request('POST',url))
    monkeypatch.setattr(httpx.Client,'post',limited)
    tick()
    value=client.get('/api/jobs/'+job).json()
    assert value['status']=='completed_with_errors' and value['done']==3 and value['failed']==3
