"""Actionable diagnostics for pre-model gold/codebook mismatches."""
import pytest

from cca_lab.models import Task, validate_labels
from task_fixtures import task_spec
from test_composite import client, post, finish
from test_empty_text import upload


def setup(client, reaction_gold='[]', reaction_text='', policy='no_label'):
    keys=['request','reply','reaction'];tasks=[]
    for key,prefix in zip(keys,['U','G','R']):
        tasks.append(post(client,'/tasks',{**task_spec(name=key,mode='multi',categories=[
            {'id':prefix+'11','label':'First','definition':'First category'},
            {'id':prefix+'21','label':'Second','definition':'Second category'}]),
            'empty_text':{'mode':policy if key=='reaction' else 'no_label'}}))
    composite=post(client,'/tasks',{'composite':{'title':'Three posts','members':[{'key':key,'task_id':task} for key,task in zip(keys,tasks)]}})
    dataset=upload(client,['doc_id','request_text','reply_text','reaction_text','request_gold','reply_gold','reaction_gold'],
        [['001','Question','Answer',reaction_text,'U11','G11',reaction_gold]])
    gold=post(client,'/gold-sets',{'name':'Conversation gold','dataset_id':dataset,'members':{
        key:{'text_column':key+'_text','gold_column':key+'_gold','mode':'multi','allow_empty':True} for key in keys}})
    profile=post(client,'/profiles',{'name':'Mock','provider':'mock'})
    return tasks,composite,{'name':'Validation','task_id':composite,'gold_id':gold,
        'variants':[{'name':'v','profile_id':profile,'query':{'model':'mock'}}]}


@pytest.mark.parametrize('gold,text',[('[]',''),('nan',''),('R11,R21','Thanks'),('R999','Thanks')])
def test_rejected_gold_names_value_column_separator_and_pinned_task(client,gold,text):
    _,_,value=setup(client,gold,text)
    result=client.post('/api/evaluations',json=value)
    assert result.status_code==422,result.text
    detail=result.json()['detail']
    for expected in ['Gold-Row 1',"Member 'reaction'",'unknown category IDs',gold,
                     "Gold column 'reaction_gold'","separator '|'",'R11','R21',
                     'pinned revision 1',"Document ID: '001'"]:
        assert expected in detail,detail
    if not text:
        assert "Target column 'reaction_text' is empty" in detail
        assert "policy is 'no_label'" in detail and 'Not applicable' in detail and 'Use latest revision' in detail
    assert client.get('/api/jobs').json()==[] and client.get('/api/evaluations').json()==[]


def test_missing_reaction_requires_updating_the_composite_pin(client):
    tasks,composite,value=setup(client,'NA')
    current=next(t for t in client.get('/api/tasks').json() if t['id']==tasks[-1])
    changed={**current['spec'],'empty_text':{'mode':'not_applicable'}}
    assert client.put('/api/tasks/'+tasks[-1]+'?revision=1',json=changed).status_code==200
    # Saving the ordinary task does not change the composite's pinned revision.
    result=client.post('/api/evaluations',json=value)
    assert result.status_code==422
    assert 'pinned revision 1' in result.text and "policy is 'no_label'" in result.text
    pinned=next(t for t in client.get('/api/tasks').json() if t['id']==composite)['spec']
    pinned['composite']['members'][-1]={'key':'reaction','task_id':tasks[-1]}
    assert client.put('/api/tasks/'+composite+'?revision=1',json=pinned).status_code==200
    evaluation=post(client,'/evaluations',value)
    info=finish(client,'/evaluations/'+evaluation)
    assert info['failed']==0
    report=client.get('/api/evaluations/'+evaluation+'/report?member=reaction').json()['runs'][0]
    assert report['not_applicable_n']==1 and report['failed_n']==0 and report['n']==0


def test_unknown_and_duplicate_ids_are_distinguished_and_escaped():
    task=Task(**task_spec(mode='multi',categories=[{'id':'A','label':'A','definition':'First'}]))
    with pytest.raises(ValueError) as error:validate_labels(['A','A','\ufeffB'],task)
    assert 'unknown category IDs ["\\ufeffB"]' in str(error.value)
    assert 'duplicate category IDs ["A"]' in str(error.value)
    with pytest.raises(ValueError) as error:validate_labels(['X'*10000],task)
    assert len(str(error.value))<300
