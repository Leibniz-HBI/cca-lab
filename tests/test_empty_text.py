"""Incomplete tuples are usable data, not shared execution failures."""
import csv
import io
import json

import pytest
from jsonschema import validate

from cca_lab.db import connect
from cca_lab.models import Task, Query, Profile, load_task
from cca_lab.experiment import prepare_item, compile_request
from cca_lab.llm import parse_result
from cca_lab.worker import tick
from test_composite import client, post, finish
from task_fixtures import task_spec


def upload(client, fields, rows):
    stream=io.StringIO();writer=csv.writer(stream);writer.writerow(fields);writer.writerows(rows)
    result=client.post('/api/datasets?filename=incomplete.csv',content=stream.getvalue().encode())
    assert result.status_code==201,result.text
    tick();return result.json()['id']


def book(policy, single=False):
    return {**task_spec(mode='single' if single else 'multi',categories=[{'id':'A','label':'A','definition':'First'},{'id':'B','label':'B','definition':'Second'}]),'empty_text':policy}


@pytest.mark.parametrize('execution,strategy',[('combined','joint'),('independent','joint'),('independent','binary')])
def test_incomplete_tuples_evaluate_predict_and_preserve_siblings(client,execution,strategy):
    dataset=upload(client,['doc_id','one','two','three','context','g1','g2','g3'],[
        ['1','Alpha','Beta','Gamma','Earlier','A','A','A'],
        ['2','Alpha','Beta','','','A','A','NA'],
        ['3','','Beta','','','','A','NA'],
        ['4','  ','','','','','B','NA']])
    policies=[{'mode':'no_label'},{'mode':'default_label','label':'B'},{'mode':'not_applicable'}]
    tasks=[post(client,'/tasks',book(p)) for p in policies]
    keys=['question','answer','followup']
    composite=post(client,'/tasks',{'composite':{'title':'Arbitrary incomplete members','members':[{'key':key,'task_id':task} for key,task in zip(keys,tasks)]}})
    profile=post(client,'/profiles',{'name':'Mock','provider':'mock'})
    mappings={key:{'text_column':column,'context_column':'context'} for key,column in zip(keys,['one','two','three'])}
    gold=post(client,'/gold-sets',{'name':'Incomplete gold','dataset_id':dataset,'members':{key:{**mappings[key],'gold_column':'g'+str(i+1),'mode':'multi','allow_empty':True} for i,key in enumerate(keys)}})
    query={'model':'mock','task_execution':execution,'strategy':strategy,'batch_size':2,'use_context':True,'evidence':True,'confidence':True,'alternatives':True}
    evaluation=post(client,'/evaluations',{'name':'Incomplete evaluation','task_id':composite,'gold_id':gold,'variants':[{'name':'v','profile_id':profile,'query':query}]})
    info=finish(client,'/evaluations/'+evaluation);job=info['runs'][0]
    assert job['status']=='completed' and job['failed']==0 and job['fallback_count']==0
    rows=client.get('/api/jobs/'+job['id']+'/results').json()
    assert rows[1]['task_results']['answer']['status']=='ok'
    assert rows[1]['task_results']['answer']['attempts']>=1
    for row in rows[1:]:
        missing=row['task_results']['followup']
        assert missing['status']=='not_applicable' and missing['labels'] is None
        assert missing['attempts']==0 and missing['request_ids']==[] and missing['error'] is None
    last=rows[-1]['task_results']
    assert last['question']['labels']==[] and last['answer']['labels']==['B']
    assert all(value['attempts']==0 and not value['fallback_used'] and value['self_reported_confidence'] is None for value in last.values())
    detail=client.get('/api/jobs/'+job['id']).json()
    warning=next(w for w in detail['diagnostics']['warnings'] if w['code']=='empty_target' and w['member_key']=='followup')
    assert warning['level']=='warning' and warning['occurrences']==3 and warning['scope']=='items'
    assert detail['error_statistics']['documents']==0
    report=client.get('/api/evaluations/'+evaluation+'/report').json()
    followup=client.get('/api/evaluations/'+evaluation+'/report?member=followup').json()['runs'][0]
    assert followup['not_applicable_n']==3 and followup['applicable_n']==1
    assert followup['failed_n']==0 and followup['coverage']==1 and followup['n']==1
    assert report['runs'][0]['n']==4 and report['runs'][0]['failed_n']==0
    followup_b=next(c for c in report['runs'][0]['per_class'] if c['label']=='followup::B')
    assert sum(followup_b[k] for k in ('tp','fp','fn','tn'))==1
    assert client.get('/api/evaluations/'+evaluation+'/export-predictions').status_code==200
    # Reuse retains the pinned empty-text policies and mappings.
    prediction=post(client,'/predictions',{'name':'Reuse incomplete','dataset_id':dataset,'task_ids':[composite],'member_mappings':mappings,'source_evaluation_job_id':job['id']})
    predicted=finish(client,'/predictions/'+prediction)
    assert predicted['failed']==0
    exported=client.get('/api/predictions/'+prediction+'/download/json').json()
    assert len(exported)==12
    assert all(r['status']=='not_applicable' and r['labels'] is None and r['empty_target'] for r in exported if r['member_key']=='followup' and r['row_no']>1)
    assert client.get('/api/predictions/'+prediction+'/download/parquet').status_code==200
    assert client.get('/api/jobs/'+job['id']+'/export?format=parquet').status_code==200


@pytest.mark.parametrize('mode',['no_label','not_applicable','default_label'])
def test_single_label_empty_policies_and_empty_gold(client,mode):
    policy={'mode':mode,**({'label':'B'} if mode=='default_label' else {})}
    empty_gold='NA' if mode=='not_applicable' else 'B' if mode=='default_label' else ''
    dataset=upload(client,['doc_id','text','gold_label','context'],[['1','',empty_gold,''],['2','Available','A',''],['3',' \t',empty_gold,'']])
    task=post(client,'/tasks',book(policy,single=True));profile=post(client,'/profiles',{'name':'Mock','provider':'mock'})
    gold=post(client,'/gold-sets',{'name':'Single incomplete','dataset_id':dataset,'context_column':'context'})
    evaluation=post(client,'/evaluations',{'name':'Single','task_id':task,'gold_id':gold,'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock','batch_size':3,'use_context':True,'confidence':True}}]})
    info=finish(client,'/evaluations/'+evaluation);job=info['runs'][0]
    assert job['failed']==0 and job['requests']==1 and job['snapshot']['task']['empty_text']=={**policy,'label':policy.get('label')}
    rows=client.get('/api/jobs/'+job['id']+'/results').json()
    assert rows[0]['labels']==({'no_label':[],'not_applicable':None,'default_label':['B']}[mode])
    assert rows[0]['attempts']==0 and rows[0]['self_reported_confidence'] is None and rows[0]['error_count']==0
    report=client.get('/api/evaluations/'+evaluation+'/report').json()['runs'][0]
    assert report['not_applicable_n']==(2 if mode=='not_applicable' else 0)
    assert report['n']==(1 if mode=='not_applicable' else 3) and report['summary']['accuracy']==1
    assert report['confidence']['n']==1
    assert client.get('/api/evaluations/'+evaluation+'/predictions?job_id='+job['id']).status_code==200
    assert client.get('/api/jobs/'+job['id']+'/export?format=parquet').status_code==200
    prediction=post(client,'/predictions',{'name':'Single reused','dataset_id':dataset,'task_ids':[task],'source_evaluation_job_id':job['id'],'context_column':'context'})
    finish(client,'/predictions/'+prediction)
    assert client.get('/api/predictions/'+prediction+'/download/parquet').status_code==200


def test_policy_validation_and_default_context(client):
    assert Query(model='test').context_window==32768
    assert client.post('/api/tasks',json=book({'mode':'default_label','label':'UNKNOWN'})).status_code==422
    assert client.post('/api/tasks',json=book({'mode':'default_label'})).status_code==422
    assert client.post('/api/tasks',json=book({'mode':'not_applicable','label':'A'})).status_code==422
    assert client.post('/api/tasks',json=book({'mode':'guess'})).status_code==422
    task=Task(**book({'mode':'no_label'}))
    snapshot={'task':task.model_dump(),'query':Query(model='test',use_context=True).model_dump(),'text_column':'text','context_column':'context'}
    assert prepare_item(1,{'text':None,'context':None},snapshot)=={'id':'1','context':'','text':''}
    _,body,_=compile_request(task,Query(model='test'),Profile(name='Native',provider='ollama'),[{'id':'1','text':'Available'}])
    assert body['options']['num_ctx']==32768


@pytest.mark.parametrize('composite',[False,True])
def test_all_na_needs_no_requests_and_is_not_a_failed_run(client,composite):
    dataset=upload(client,['doc_id','text','gold_label'],[['1','','NA'],['2',' ','NA']])
    task=post(client,'/tasks',book({'mode':'not_applicable'},single=True))
    profile=post(client,'/profiles',{'name':'Mock','provider':'mock'})
    gold_spec={'name':'All unavailable','dataset_id':dataset}
    if composite:
        task=post(client,'/tasks',{'composite':{'title':'All unavailable','members':[{'key':'any_name','task_id':task}]}})
        gold_spec['members']={'any_name':{'text_column':'text','gold_column':'gold_label'}}
    gold=post(client,'/gold-sets',gold_spec)
    evaluation=post(client,'/evaluations',{'name':'All N/A','task_id':task,'gold_id':gold,'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock','task_execution':'combined' if composite else 'independent'}}]})
    info=finish(client,'/evaluations/'+evaluation);job=info['runs'][0]
    assert job['status']=='completed' and job['done']==2 and job['failed']==0 and job['requests']==0
    report=client.get('/api/evaluations/'+evaluation+'/report').json()['runs'][0]
    assert report['n']==0 and report['not_applicable_n']==2 and report['failed_n']==0
    assert report['summary']['accuracy'] is None and report['coverage'] is None
    diagnostics=client.get('/api/jobs/'+job['id']).json()['diagnostics']['warnings']
    assert diagnostics and all(w['level']=='warning' for w in diagnostics)


def test_mixed_batch_schema_omits_only_empty_members():
    child=Task(**book({'mode':'no_label'}))
    composite=load_task({'composite':{'title':'Mixed','members':[{'key':key,'task_id':key,'task_revision':1,'task':child.model_dump()} for key in ['left','right']]}})
    query=Query(model='test',task_execution='combined',batch_size=2)
    items=[{'id':'1','inputs':{'left':'Target','right':''}},{'id':'2','inputs':{'left':'','right':'Target'}}]
    _,body,_=compile_request(composite,query,Profile(name='Native',provider='ollama'),items)
    validate({'results':[{'id':'1','tasks':{'left':{'labels':['A']}}},{'id':'2','tasks':{'right':{'labels':[]}}}]},body['format'])
    samples=json.loads(body['messages'][-1]['content'])['samples']
    assert samples[0]['classify_members']==['left'] and samples[1]['classify_members']==['right']
    assert samples[0]['empty_target_results']=={'right':{'status':'ok','labels':[]}}
    assert 'never change them' in body['messages'][0]['content']
    # Prompt-only providers may return an extra empty-target output. Ignore it
    # with a warning; it must never override the task's local policy.
    from cca_lab.composite import parse_composite
    result=parse_composite({'tasks':{'left':{'labels':['A']},'right':{'labels':['B']}}},composite,query,items[0])
    assert result['tasks']['right']['labels']==[]
    assert result['tasks']['right']['warnings'][0]['code']=='empty_target_output_ignored'


@pytest.mark.parametrize('text,quote',[("That's a reply.",'That’s a reply.'),('An anti-Christian claim.','anti‑Christian'),('He said "yes".',r'He said \"yes\".'),('Two\r\nwords','Two words')])
def test_evidence_formatting_recovers_exact_source_span(text,quote):
    from cca_lab.jobs import resolved_task
    task=resolved_task(Task(**book({'mode':'no_label'})),Query(model='test',evidence=True))
    parsed=parse_result(json.dumps({'labels':['A'],'evidence':[{'label':'A','quote':quote}]}),task,text)
    evidence=parsed['evidence'][0]
    assert evidence['quote']==text[evidence['start']:evidence['end']]
    assert evidence['original_quote']==quote and parsed['warnings'][0]['code']=='evidence_typography_normalized'


@pytest.mark.parametrize('text,quote',[('An actual target','An invented paraphrase'),('a-b and a‐b','a‑b'),('Target text','Shared context')])
def test_evidence_does_not_accept_paraphrases_or_ambiguous_matches(text,quote):
    from cca_lab.evidence import source_quote
    with pytest.raises(ValueError,match='exact substring'):source_quote(quote,text)


def test_normalized_evidence_cannot_duplicate_an_exact_quote():
    from cca_lab.jobs import resolved_task
    task=resolved_task(Task(**book({'mode':'no_label'})),Query(model='test',evidence=True))
    with pytest.raises(ValueError,match='Duplicate evidence'):
        parse_result(json.dumps({'labels':['A'],'evidence':[{'label':'A','quote':"That's exact"},{'label':'A','quote':'That’s exact'}]}),task,"That's exact")
