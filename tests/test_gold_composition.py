"""Compose existing gold registrations without losing alignment or provenance."""
import json

import pytest

from cca_lab.db import connect
from test_composite import client, setup, post, finish


def registrations(client, dataset, mappings):
    return {key:post(client,'/gold-sets',{'name':key+' gold','dataset_id':dataset,
        **mapping,'gold_column':'gold_'+str(i),'mode':'multi','separator':['|',';',','][i%3],'allow_empty':True})
        for i,(key,mapping) in enumerate(mappings.items())}


def payload(composite, profile, sources):
    return {'name':'Registered gold mapping','task_id':composite,'member_gold_ids':sources,
        'variants':[{'name':'Independent','profile_id':profile,'query':{'model':'mock','task_execution':'independent','batch_size':2}},
                    {'name':'Combined','profile_id':profile,'query':{'model':'mock','task_execution':'combined','batch_size':2}}],
        'seeds':[7,9]}


def test_map_three_registered_gold_sets_and_preserve_reuse(client):
    dataset,_,composite,profile,original,mappings=setup(client,count=3,multi=True)
    sources=registrations(client,dataset,mappings)
    before=client.get('/api/gold-sets').json()
    checked=client.post('/api/evaluations/validate-gold',json={'task_id':composite,'member_gold_ids':sources})
    assert checked.status_code==200 and checked.json()['checked_rows']==3,checked.text
    assert client.get('/api/gold-sets').json()==before and client.get('/api/jobs').json()==[]
    evaluation=post(client,'/evaluations',payload(composite,profile,sources))
    info=finish(client,'/evaluations/'+evaluation)
    assert len(info['runs'])==4 and info['failed']==0
    assert set(info['task_snapshot']['member_gold_sources'])==set(sources)
    merged=next(g for g in client.get('/api/gold-sets').json() if g['id']==info['gold_id'])
    assert merged['id'] not in [original,*sources.values()]
    assert merged['spec']['dataset_id']==dataset and len(client.get('/api/datasets').json())==1
    for i,(key,gold_id) in enumerate(sources.items()):
        source=info['task_snapshot']['member_gold_sources'][key]
        assert source['gold_id']==gold_id
        assert merged['spec']['members'][key]['text_column']==mappings[key]['text_column']
        assert merged['spec']['members'][key]['separator']==['|',';',','][i]
        assert merged['spec']['members'][key]['allow_empty']
    for run in info['runs']:
        assert run['snapshot']['member_mappings']=={key:{**value,'context_column':None} for key,value in mappings.items()}
        assert run['snapshot']['member_gold_sources']==info['task_snapshot']['member_gold_sources']
    report=client.get('/api/evaluations/'+evaluation+'/report').json()
    assert report['common_n']==3 and len(report['members'])==3 and len(report['runs'])==4
    assert client.get('/api/evaluations/'+evaluation+'/export-predictions').status_code==200
    # Sources used indirectly by a composite must be revised, not overwritten.
    key,source_id=next(iter(sources.items()))
    saved=next(g for g in client.get('/api/gold-sets').json() if g['id']==source_id)
    edited=client.put('/api/gold-sets/'+source_id,json={**saved['spec'],'name':'Revised source','separator':'/'}).json()
    assert edited['id']!=source_id and edited['revised_from']==source_id
    assert next(g for g in client.get('/api/gold-sets').json() if g['id']==source_id)==saved
    source=info['runs'][-1]
    prediction=post(client,'/predictions',{'name':'Reuse mapped gold evaluation','dataset_id':dataset,'task_ids':[composite],
        'member_mappings':mappings,'source_evaluation_job_id':source['id']})
    predicted=finish(client,'/predictions/'+prediction)
    assert predicted['failed']==0
    assert len(client.get('/api/predictions/'+prediction+'/download/json').json())==9


@pytest.mark.parametrize('problem,message',[
    ('missing','Missing: dimension_1'),('extra','unknown members: unused'),('composite','ordinary gold registration'),
    ('mode','same label mode'),('csv','same imported CSV'),('id','same document-ID column'),
    ('leak','Gold columns must never'),('misaligned','misaligned document IDs'),
    ('missing_row','misaligned document IDs'),('invalid_labels','Unknown or duplicate labels'),
    ('bad_variant','does not support binary'),('ordinary_task','require a composite')])
def test_invalid_member_gold_mapping_is_atomic_and_actionable(client,problem,message):
    dataset,tasks,composite,profile,gold,mappings=setup(client,count=2,multi=True)
    sources=registrations(client,dataset,mappings)
    value=payload(composite,profile,sources)
    if problem=='missing':del value['member_gold_ids']['dimension_1']
    elif problem=='extra':value['member_gold_ids']['unused']=sources['dimension_0']
    elif problem=='composite':value['member_gold_ids']['dimension_1']=gold
    elif problem in ('mode','csv','id','leak'):
        source=next(g for g in client.get('/api/gold-sets').json() if g['id']==sources['dimension_1'])['spec']
        if problem=='mode':source={**source,'mode':'single','allow_empty':False}
        elif problem=='csv':
            other=client.post('/api/datasets?filename=other.csv',content=b'doc_id,text_1,gold_1\n1,Other,A\n').json()['id']
            from cca_lab.worker import tick
            tick();source={**source,'dataset_id':other}
        elif problem=='id':source={**source,'doc_id_column':'text_0'}
        elif problem=='leak':source={**source,'context_column':'gold_0'}
        value['member_gold_ids']['dimension_1']=post(client,'/gold-sets',source)
    elif problem in ('misaligned','missing_row'):
        with connect() as db:
            if problem=='misaligned':db.execute("UPDATE gold_rows SET doc_id='different' WHERE gold_id=? AND row_no=1",(sources['dimension_1'],))
            else:db.execute('DELETE FROM gold_rows WHERE gold_id=? AND row_no=1',(sources['dimension_1'],))
    elif problem=='invalid_labels':
        with connect() as db:db.execute('UPDATE gold_rows SET labels=? WHERE gold_id=? AND row_no=1',(json.dumps(['UNKNOWN']),sources['dimension_1']))
    elif problem=='bad_variant':value['variants'][1]['query']['strategy']='binary'
    elif problem=='ordinary_task':value['task_id']=tasks[0]
    before=client.get('/api/gold-sets').json()
    if problem!='bad_variant':
        checked=client.post('/api/evaluations/validate-gold',json={'task_id':value['task_id'],'member_gold_ids':value['member_gold_ids']})
        assert checked.status_code==422 and message in checked.text,checked.text
        assert client.get('/api/gold-sets').json()==before
    result=client.post('/api/evaluations',json=value)
    assert result.status_code==422 and message in result.text,result.text
    assert client.get('/api/gold-sets').json()==before
    assert client.get('/api/jobs').json()==[] and client.get('/api/evaluations').json()==[]


def test_gold_selection_is_exclusive_and_fifty_members_can_reuse_a_registration(client):
    dataset,tasks,_,profile,gold,mappings=setup(client,count=1,multi=True)
    source=registrations(client,dataset,mappings)['dimension_0']
    composite=post(client,'/tasks',{'composite':{'title':'Fifty arbitrary members','members':[{'key':'part_'+str(i),'task_id':tasks[0]} for i in range(50)]}})
    value=payload(composite,profile,{'part_'+str(i):source for i in range(50)})
    result=client.post('/api/evaluations',json={**value,'gold_id':gold})
    assert result.status_code==422 and 'do not supply both' in result.text
    result=client.post('/api/evaluations',json={**value,'member_gold_ids':{}})
    assert result.status_code==422 and 'Choose one gold registration' in result.text
    checked=client.post('/api/evaluations/validate-gold',json={'task_id':composite,'member_gold_ids':value['member_gold_ids']})
    assert checked.status_code==200 and checked.json()['members']==50,checked.text
    evaluation=post(client,'/evaluations',value)
    info=client.get('/api/evaluations/'+evaluation).json()
    merged=client.get('/api/gold-sets/'+info['gold_id']+'/preview').json()
    assert len(merged)==3 and len(merged[0]['gold_labels'])==50
