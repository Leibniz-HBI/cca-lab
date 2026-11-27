import csv
import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from cca_lab.api import app
from cca_lab.composite import decision_keys
from cca_lab.db import connect, dumps
from cca_lab.experiment import compile_request, perform
from cca_lab.models import Profile, Query, load_task, DEFAULT_COMPOSITE_INSTRUCTIONS
from cca_lab.repetitions import experiment_key
from cca_lab.worker import tick, recover_interrupted_work
from task_fixtures import task_spec


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CCA_LAB_DATA',str(tmp_path))
    with TestClient(app) as client:
        yield client


def post(client,path,payload):
    response=client.post('/api'+path,json=payload)
    assert response.status_code==201,response.text
    return response.json()['id']


def setup(client, count=2, multi=False):
    fields=['doc_id']+[field for i in range(count) for field in ('text_'+str(i),'gold_'+str(i))]
    stream=io.StringIO();writer=csv.writer(stream);writer.writerow(fields)
    for row in range(3):writer.writerow([str(row+1)]+[value for i in range(count) for value in ('Text '+str(i)+' row '+str(row),'A' if row!=1 else 'B')])
    response=client.post('/api/datasets?filename=composite.csv',content=stream.getvalue().encode())
    assert response.status_code==201,response.text
    dataset=response.json()['id'];tick()
    tasks=[post(client,'/tasks',task_spec(name='Codebook '+str(i),mode='multi' if multi or i%2 else 'single',categories=[{'label':'A','definition':'First'},{'label':'B','definition':'Second'}],examples=[{'text':'Example '+str(i),'labels':['A']}])) for i in range(count)]
    keys=['dimension_'+str(i) for i in range(count)]
    composite=post(client,'/tasks',{'composite':{'title':'Several constructs','members':[{'key':key,'task_id':task} for key,task in zip(keys,tasks)]}})
    profile=post(client,'/profiles',{'name':'Mock','provider':'mock'})
    bindings={key:{'text_column':'text_'+str(i)} for i,key in enumerate(keys)}
    gold=post(client,'/gold-sets',{'name':'Composite gold','dataset_id':dataset,'members':{
        key:{**bindings[key],'gold_column':'gold_'+str(i),'mode':'multi' if multi or i%2 else 'single'} for i,key in enumerate(keys)}})
    return dataset,tasks,composite,profile,gold,bindings


def finish(client,path):
    for _ in range(80):
        tick();response=client.get('/api'+path).json()
        if response.get('artifact_status')=='ready' or response.get('report_ready'):return response
        assert not response.get('artifact_error'),response
        assert not response.get('report_error'),response
    raise AssertionError(response)


def test_general_composite_modes_reports_exports_and_reuse(client):
    dataset,tasks,composite,profile,gold,bindings=setup(client,count=4)
    variants=[{'name':name,'profile_id':profile,'query':{'model':'mock','batch_size':2,'task_execution':execution,'use_context':context,'rationale':True,'confidence':True,'evidence':True,'alternatives':True}}
              for name,execution,context in [('isolated','independent',False),('contextual','independent',True),('combined','combined',False)]]
    evaluation=post(client,'/evaluations',{'name':'Methods','task_id':composite,'gold_id':gold,'variants':variants,'seeds':[11,22]})
    info=finish(client,'/evaluations/'+evaluation)
    assert len(info['runs'])==6
    report=client.get('/api/evaluations/'+evaluation+'/report').json()
    assert report['common_n']==3 and len(report['groups'])==3
    assert len(report['members'])==4
    assert all(group['repeat_n']==2 for group in report['groups'])
    assert report['runs'][0]['requests']==8 and report['runs'][-1]['requests']==2
    assert report['runs'][0]['summary']['accuracy']==pytest.approx(2/3)
    member=client.get('/api/evaluations/'+evaluation+'/report?member=dimension_0').json()
    assert member['mode']=='single' and member['runs'][0]['confusion_matrix']==[[2,0],[1,0]]
    assert member['groups'][0]['confidence']['metrics']['n']['mean']==3
    assert client.get('/api/evaluations/'+evaluation+'/chart?member=dimension_0&kind=confusion&job_id='+info['runs'][0]['id']).status_code==200
    assert client.get('/api/evaluations/'+evaluation+'/confidence-chart?member=dimension_0').status_code==200
    assert client.get('/api/evaluations/'+evaluation+'/report?member=missing').status_code==422
    rows=client.get('/api/evaluations/'+evaluation+'/predictions?job_id='+info['runs'][-1]['id']).json()
    assert len(rows)==12 and {r['member_key'] for r in rows}==set(bindings)
    csv_rows=list(csv.DictReader(io.StringIO(client.get('/api/evaluations/'+evaluation+'/export-predictions').text.lstrip('\ufeff'))))
    assert len(csv_rows)==72 and csv_rows[0]['member_key']=='dimension_0'
    archive=client.get('/api/evaluations/'+evaluation+'/report?format=zip')
    assert archive.status_code==200,archive.text[:1000]
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        assert 'members/dimension_0/metrics.csv' in bundle.namelist()
    # Reuse the full pinned instrument even after its library definition disappears.
    assert client.delete('/api/tasks/'+composite).status_code==200
    assert client.delete('/api/profiles/'+profile).status_code==200
    prediction=post(client,'/predictions',{'name':'Reuse','dataset_id':dataset,'task_ids':[composite],'member_mappings':bindings,'source_evaluation_job_id':info['runs'][-1]['id']})
    prediction_info=finish(client,'/predictions/'+prediction)
    assert len(prediction_info['runs'])==1 and prediction_info['runs'][0]['requests']==2
    exported=client.get('/api/predictions/'+prediction+'/download/json').json()
    assert len(exported)==12 and {r['task_id'] for r in exported}==set(tasks)
    assert all(r['composite_id']==composite and r['member_key'] in bindings and r['request_ids'] for r in exported)
    assert all(r['seconds'] is None and r['prompt_tokens']==0 for r in exported)
    assert client.get('/api/predictions/'+prediction+'/download/parquet').status_code==200
    agreement=client.get('/api/evaluations/'+evaluation+'/agreement').json()
    assert len(agreement)==45 and all(r['valid_runs']==2 for r in agreement)


@pytest.mark.parametrize('execution,strategy,message',[('combined','binary','does not support binary'),('independent','binary','single-label')])
def test_invalid_configuration_is_atomic_and_actionable(client,execution,strategy,message):
    dataset,tasks,composite,profile,gold,bindings=setup(client)
    variant={'name':'Invalid','profile_id':profile,'query':{'model':'mock','task_execution':execution,'strategy':strategy}}
    for endpoint,payload in [('/evaluations',{'name':'Bad','task_id':composite,'gold_id':gold,'variants':[{'name':'Valid','profile_id':profile,'query':{'model':'mock'}},variant]}),
                             ('/predictions',{'name':'Bad','dataset_id':dataset,'task_ids':[composite],'member_mappings':bindings,'variants':[variant]})]:
        response=client.post('/api'+endpoint,json=payload)
        assert response.status_code==422 and message in response.json()['detail'],response.text
        assert client.get('/api/jobs').json()==[]
    assert client.get('/api/evaluations').json()==[] and client.get('/api/predictions').json()==[]


def test_pinned_reusable_members_and_mapping_validation(client):
    dataset,tasks,composite,profile,gold,bindings=setup(client)
    saved=next(t for t in client.get('/api/tasks').json() if t['id']==composite)
    assert saved['spec']['composite']['instructions']==DEFAULT_COMPOSITE_INSTRUCTIONS
    assert all(m['task_revision']==1 for m in saved['spec']['composite']['members'])
    revised=task_spec(name='Revised',categories=[{'label':'DIFFERENT','definition':'Different'}])
    assert client.put('/api/tasks/'+tasks[0]+'?revision=1',json=revised).status_code==200
    saved_again=next(t for t in client.get('/api/tasks').json() if t['id']==composite)
    assert saved_again==saved
    duplicate={'composite':{'title':'Repeat same codebook','members':[saved['spec']['composite']['members'][0],{**saved['spec']['composite']['members'][0],'key':'same_instrument_again'}]}}
    assert client.post('/api/tasks',json=duplicate).status_code==201
    response=client.post('/api/jobs',json={'name':'Missing map','task_id':composite,'dataset_id':dataset,'profile_id':profile,'member_mappings':{},'query':{'model':'mock'}})
    assert response.status_code==422 and 'Missing: dimension_0' in response.json()['detail']
    leaked={key:{**value,'gold_column':'gold_'+str(i),'context_column':'gold_'+str(1-i)} for i,(key,value) in enumerate(bindings.items())}
    response=client.post('/api/gold-sets',json={'name':'Leak','dataset_id':dataset,'members':leaked})
    assert response.status_code==422 and 'never be mapped' in response.text


@pytest.mark.parametrize('compiler',['roles','system'])
@pytest.mark.parametrize('provider',['openai','ollama'])
def test_combined_prompt_and_atomic_item_validation(client,compiler,provider):
    _,_,composite,_,_,_=setup(client)
    spec=next(t['spec'] for t in client.get('/api/tasks').json() if t['id']==composite)
    task=load_task(spec);query=Query(model='mock',task_execution='combined',prompt_compiler=compiler,batch_size=2,evidence=True)
    profile=Profile(name='test',provider=provider,base_url='http://localhost')
    inputs=[{'id':str(i),'inputs':{'dimension_0':'Own text','dimension_1':'Other text'}} for i in (1,2)]
    path,body,target=compile_request(task,query,profile,inputs)
    system=body['messages'][0]['content']
    assert DEFAULT_COMPOSITE_INSTRUCTIONS in system and 'Different items are unrelated' in system
    schema=body['format'] if provider=='ollama' else body['response_format']['json_schema']['schema']
    assert set(schema['properties']['results']['items']['properties']['tasks']['required'])=={'dimension_0','dimension_1'}
    # One bad member invalidates that item's entire tuple; another item remains valid.
    good={'dimension_0':{'labels':['A'],'evidence':[]},'dimension_1':{'labels':[],'evidence':[]}}
    bad={'dimension_0':{'labels':['A'],'evidence':[]},'dimension_1':{'labels':['NO_SUCH_ID'],'evidence':[]}}
    response=dumps({'results':[{'id':'1','tasks':bad},{'id':'2','tasks':good}]})
    envelope={'message':{'content':response}} if provider=='ollama' else {'choices':[{'message':{'content':response}}]}
    with httpx.Client(transport=httpx.MockTransport(lambda _:httpx.Response(200,json=envelope))) as transport:
        output=perform(profile,query,target,inputs,path,body,transport)
    assert output['results']['1']['status']=='pending' and 'tasks' not in output['results']['1']
    assert output['results']['2']['tasks']['dimension_1']['labels']==[]
    good['dimension_0']['evidence']=[{'label':'A','quote':'Other text'}]
    from cca_lab.composite import parse_composite
    with pytest.raises(ValueError,match='dimension_0.*exact substring'):
        parse_composite({'tasks':good},task,query,inputs[0])


def test_independent_binary_components_and_configuration_identity(client):
    dataset,_,composite,profile,_,bindings=setup(client,count=2,multi=True)
    prediction=post(client,'/predictions',{'name':'Binary','dataset_id':dataset,'task_ids':[composite],'member_mappings':bindings,
        'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock','strategy':'binary','confidence':True,'batch_size':2}}]})
    info=finish(client,'/predictions/'+prediction)
    assert info['runs'][0]['requests']==8
    rows=client.get('/api/jobs/'+info['runs'][0]['id']+'/results').json()
    assert rows[0]['labels']==[] and rows[0]['task_results']['dimension_0']['labels']==['A','B']
    snapshot=info['runs'][0]['snapshot']
    assert experiment_key(snapshot)!=experiment_key({**snapshot,'query':{**snapshot['query'],'task_execution':'combined'}})
    assert experiment_key(snapshot)!=experiment_key({**snapshot,'member_mappings':{**snapshot['member_mappings'],'dimension_0':{'text_column':'text_1'}}})


def test_different_composites_and_ordinary_tasks_share_a_prediction_batch(client):
    dataset,tasks,composite,profile,_,bindings=setup(client)
    other=post(client,'/tasks',{'composite':{'title':'Another grouping','members':[{'key':'another_dimension','task_id':tasks[0]}]}})
    bindings={**bindings,'another_dimension':{'text_column':'text_0'}}
    prediction=post(client,'/predictions',{'name':'Mixed instruments','dataset_id':dataset,'task_ids':[composite,other,tasks[0]],
        'text_column':'text_0','member_mappings':bindings,'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock'}}]})
    info=finish(client,'/predictions/'+prediction)
    assert len(info['runs'])==3 and sum(r['requests'] for r in info['runs'])==12
    rows=client.get('/api/predictions/'+prediction+'/download/json').json()
    assert len(rows)==12 and {r['member_key'] for r in rows}=={None,'dimension_0','dimension_1','another_dimension'}


def test_combined_retry_pause_and_restart_preserve_complete_items_and_budgets(client,monkeypatch):
    import cca_lab.executor as executor
    dataset,_,composite,profile,gold,bindings=setup(client)
    evaluation=post(client,'/evaluations',{'name':'Resume combined','task_id':composite,'gold_id':gold,
        'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock','task_execution':'combined','batch_size':3,'max_tokens':128}}]})
    job=client.get('/api/evaluations/'+evaluation).json()['runs'][0]['id']
    real=executor.perform;calls=[]
    def perform(*args):
        query,items=args[1],args[3];calls.append((query.max_tokens,[i['id'] for i in items]))
        out=real(*args)
        if len(calls)==1:
            out['results']['1']={'status':'pending','error':'Member output truncated'}
            out['output_limit_reached']=True
            with connect() as db:db.execute("UPDATE jobs SET status='pausing' WHERE id=?",(job,))
        else:
            out['results']['1']['tasks']['dimension_0']['labels']=['B']
        return out
    monkeypatch.setattr(executor,'perform',perform)
    tick();tick()
    assert client.get('/api/jobs/'+job).json()['status']=='paused'
    assert [r['row_no'] for r in client.get('/api/jobs/'+job+'/results').json()]==[2,3]
    recover_interrupted_work()
    assert client.post('/api/jobs/'+job+'/resume').status_code==200
    finish(client,'/evaluations/'+evaluation)
    assert calls==[(128,['1','2','3']),(256,['1'])]
    results=client.get('/api/jobs/'+job+'/results').json()
    assert results[0]['task_results']['dimension_0']['labels']==['B']
    assert results[1]['task_results']['dimension_0']['attempts']==1
    info=client.get('/api/jobs/'+job).json()
    assert info['snapshot']['query']['max_tokens']==128 and info['metrics']['requests']==2
    assert info['error_statistics']['recovered']==1


def test_partial_independent_failure_retains_member_metrics(client,monkeypatch):
    import cca_lab.executor as executor
    dataset,_,composite,profile,gold,bindings=setup(client)
    real=executor.perform
    def perform(*args):
        out=real(*args)
        if args[2].name=='Codebook 0':
            out['results']={item['id']:{'status':'failed','error':'No valid decision'} for item in args[3]}
        return out
    monkeypatch.setattr(executor,'perform',perform)
    evaluation=post(client,'/evaluations',{'name':'Partial failure','task_id':composite,'gold_id':gold,
        'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock','retries':0}}]})
    finish(client,'/evaluations/'+evaluation)
    report=client.get('/api/evaluations/'+evaluation+'/report').json()
    assert report['common_n']==0 and report['runs'][0]['coverage']==0
    assert report['members']['dimension_0']['common_n']==0
    assert report['members']['dimension_1']['common_n']==3
    rows=client.get('/api/evaluations/'+evaluation+'/predictions?job_id='+report['runs'][0]['job_id']).json()
    assert rows[0]['predicted_labels'] is None and rows[1]['predicted_labels']==['A']


def test_cancelled_unresolved_tuple_exports_as_unprocessed(client,monkeypatch):
    import cca_lab.executor as executor
    dataset,_,composite,profile,_,bindings=setup(client)
    prediction=post(client,'/predictions',{'name':'Cancel','dataset_id':dataset,'task_ids':[composite],'member_mappings':bindings,
        'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock','task_execution':'combined','batch_size':3}}]})
    job=client.get('/api/predictions/'+prediction).json()['runs'][0]['id'];real=executor.perform
    def perform(*args):
        out=real(*args);out['results']['1']={'status':'pending','error':'Retry needed'}
        with connect() as db:db.execute("UPDATE jobs SET status='cancelling' WHERE id=?",(job,))
        return out
    monkeypatch.setattr(executor,'perform',perform)
    finish(client,'/predictions/'+prediction)
    rows=client.get('/api/predictions/'+prediction+'/download/json').json()
    assert len(rows)==6
    assert all(row['status']=='not_processed' and row['labels'] is None for row in rows if row['row_no']==1)
    assert all(row['status']=='ok' for row in rows if row['row_no']!=1)
