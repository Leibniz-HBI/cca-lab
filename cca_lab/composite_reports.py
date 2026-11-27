"""Score the same named outputs in independent and combined experiments."""
import json
import time

from . import __version__
from .db import connect
from .models import load_task
from .runtime import runtime_metrics
from .composite import task_results


def select_report(report, member=None):
    if not member:
        return report
    if member not in report.get('members', {}):
        raise ValueError('Unknown composite task member')
    return report['members'][member]


def member_snapshot(snapshot,member):
    """Keep member reports compact while retaining the entire experiment identity.

The full composite lives in task_snapshot and the actual immutable job snapshot;
do not repeat every sibling's full codebook in every member/seed metric row.
"""
    from .repetitions import experiment_key
    mapping=snapshot['member_mappings'][member.key]
    return {'task_id':member.task_id,'task_revision':member.task_revision,'task':member.task.model_dump(),
            'profile':snapshot['profile'],'query':snapshot['query'],'text_column':mapping['text_column'],
            'context_column':mapping.get('context_column'),'prompt_protocol':snapshot['prompt_protocol'],
            'experiment_name':snapshot.get('experiment_name'),
            'composite_context':{'task_id':snapshot['task_id'],'task_revision':snapshot['task_revision'],
                'member_key':member.key,'experiment_key':experiment_key(snapshot)}}


def build(evaluation, gold_set, gold, runs):
    from .evaluation import score, POLICIES
    from .repetitions import aggregate_runs
    from .uncertainty import confidence_metrics, group_confidence
    task_snapshot = json.loads(evaluation['task_snapshot'])
    task = load_task(task_snapshot['task'])
    definitions = {m.key: m for m in task.composite.members}
    member_names = {m.key: m.task.name for m in task.composite.members}
    eligible = [r for r in runs if r['status'] in ('completed', 'completed_with_errors')]
    outputs = {}
    runtime_diagnostics={}
    from .empty_text import inapplicable_rows
    with connect() as db:excluded=inapplicable_rows(db,json.loads(runs[0]['snapshot']),gold_set['dataset_id'])
    for run in runs:
        snapshot = json.loads(run['snapshot'])
        with connect() as db:
            from .diagnostics import job_diagnostics
            runtime_diagnostics[run['id']]=job_diagnostics(db,run)
            # Only committed parent rows count; in-flight or cancelled partial tuples do not.
            rows = [r[0] for r in db.execute('SELECT row_no FROM results WHERE job_id=? ORDER BY row_no', (run['id'],))]
            outputs[run['id']] = {}
            for row in rows:
                values=task_results(db,run['id'],row,snapshot)
                outputs[run['id']][row]={key:{field:value.get(field) for field in ('status','labels','self_reported_confidence','binary_confidence','empty_target') if field in value} for key,value in values.items()}
    base = dict(schema_version=3, framework_version=__version__, evaluation_id=evaluation['id'], name=evaluation['name'],
                generated=time.time(), task_snapshot=task_snapshot,
                gold={'id':gold_set['id'],'total':len(gold),'spec':json.loads(gold_set['spec']),'label_counts':json.loads(gold_set['label_counts'])},
                policies={**POLICIES,
                    'composite':'Overall accuracy is exact agreement across every member. Overall class averages use member-scoped categories; inspect each member separately for its original single/multi-label metrics. Missing or failed members are never empty label sets.',
                    'runtime':'Runtime and token totals belong to the entire composite job. Member report views show shared job runtime, not attributed task costs. Batch size counts source items.',
                    'confidence':'Confidence is evaluated separately per member; no whole-composite probability is manufactured.',
                    'evidence':'Evidence and candidate supporting quotes are validated against the member target text only. Other inputs may inform interpretation where permitted.'},
                member_names=member_names)
    reports = {}
    for key in [None, *definitions]:
        member = definitions.get(key)
        labels = [c.id for c in member.task.categories] if member else [m.key+'::'+c.id for m in task.composite.members for c in m.task.categories]
        applicable=set(gold)-excluded[key]
        truth = {row: values[key] if member else [k+'::'+label for k, assigned in values.items() if row not in excluded[k] for label in (assigned or [])] for row,values in gold.items()}
        predicted, valid = {}, {}
        for run in runs:
            assigned, successful = {}, set()
            for row, values in outputs[run['id']].items():
                if row not in applicable:continue
                selected = [values[key]] if member else [v for v in values.values() if v['status']!='not_applicable']
                if all(v['status'] in ('ok','fallback') for v in selected):
                    assigned[row] = values[key]['labels'] if member else [k+'::'+label for k,v in values.items() if v['status']!='not_applicable' for label in (v['labels'] or [])]
                if all(v['status']=='ok' for v in selected):
                    successful.add(row)
            predicted[run['id']], valid[run['id']] = assigned, successful
        common = set(applicable) if eligible else set()
        for run in eligible:
            common.intersection_update(predicted[run['id']])
        report = {**base, 'labels':labels, 'mode':member.task.mode if member else 'multi',
                  'selected_member':key, 'common_n':len(common), 'scopes':{'valid':{'runs':[]},'common':{'runs':[]}}}
        for run in runs:
            snapshot = json.loads(run['snapshot'])
            predictions = predicted[run['id']]
            fallback = len(predictions)-len(valid[run['id']])
            item = {'job_id':run['id'],'variant':run['variant_name'],'status':run['status'],'snapshot':member_snapshot(snapshot,member) if member else snapshot,
                    'diagnostics':runtime_diagnostics[run['id']],
                    'gold_n':len(gold),'applicable_n':len(applicable),'not_applicable_n':len(excluded[key]),'valid_n':len(valid[run['id']]),'prediction_n':len(predictions),'fallback_n':fallback,
                    'failed_n':len(set(outputs[run['id']])&applicable)-len(valid[run['id']]),'unprocessed_n':len(applicable-set(outputs[run['id']])),
                    'policy_assigned_n':sum(any(v.get('empty_target') for v in ([values[key]] if member else list(values.values()))) for row,values in outputs[run['id']].items() if row in applicable),
                    'coverage':len(valid[run['id']])/len(applicable) if applicable else None,'output_coverage':len(predictions)/len(applicable) if applicable else None,
                    'accuracy_all':sum(set(value)==set(truth[row]) for row,value in predictions.items())/len(applicable) if applicable else None,
                    'runtime':runtime_metrics(run), 'requests':run['requests'] if not member else None,
                    'prompt_tokens':run['prompt_tokens'] if not member else None,'completion_tokens':run['completion_tokens'] if not member else None}
            for scope, rows in [('valid',sorted(predictions)),('common',sorted(common & predictions.keys()))]:
                applicability = None if member else [{m.key+'::'+c.id for m in task.composite.members if row not in excluded[m.key] for c in m.task.categories} for row in rows]
                result = score([truth[row] for row in rows],[predictions[row] for row in rows],labels,report['mode'],applicability)
                confidence, binary = {}, {}
                if member:
                    pairs = [(outputs[run['id']][row][key].get('self_reported_confidence'),int(set(predictions[row])==set(truth[row])))
                             for row in rows if row in valid[run['id']]]
                    confidence = confidence_metrics((p,y) for p,y in pairs if p is not None)
                    for category in member.task.categories:
                        scores = []
                        for row in rows:
                            value = outputs[run['id']][row][key]
                            probability = value.get('binary_confidence',{}).get(category.id)
                            if value['status']=='ok' and probability is not None:
                                scores.append((probability,int((category.id in predictions[row])==(category.id in truth[row]))))
                        if scores:binary[category.id]=confidence_metrics(scores)
                report['scopes'][scope]['runs'].append({**item,**result,'confidence':confidence,'binary_confidence':binary})
        for scope in report['scopes'].values():
            scope['groups'] = aggregate_runs(scope['runs'])
            for group in scope['groups']:
                members = [r for r in scope['runs'] if r['job_id'] in group['job_ids']]
                group['confidence'] = group_confidence(members)
                categories = set().union(*(r['binary_confidence'] for r in members))
                group['binary_confidence'] = {c:group_confidence([{**r,'confidence':r['binary_confidence'].get(c,{})} for r in members]) for c in categories}
        reports[key] = report
    overall = reports.pop(None)
    overall['members'] = reports
    return overall


def prediction_rows(evaluation, gold_set, runs, job_id=None, after=0, limit=None):
    from .db import dumps
    selected = [r for r in runs if job_id is None or r['job_id']==job_id]
    for run in selected:
        snapshot = json.loads(run['snapshot'])
        task = load_task(snapshot['task'])
        cursor, emitted = after, 0
        while limit is None or emitted < limit:
            size = min(500,limit-emitted) if limit is not None else 500
            with connect() as db:
                rows = db.execute('''SELECT g.row_no,g.doc_id,g.labels,d.data FROM gold_rows g
                    JOIN records d ON d.dataset_id=? AND d.row_no=g.row_no
                    WHERE g.gold_id=? AND g.row_no>? ORDER BY g.row_no LIMIT ?''',
                    (gold_set['dataset_id'],gold_set['id'],cursor,size)).fetchall()
                if not rows:break
                page = [(dict(row),task_results(db,run['job_id'],row['row_no'],snapshot)) for row in rows]
            for row,values in page:
                truth, data = json.loads(row['labels']), json.loads(row['data'])
                for member in task.composite.members:
                    value = values[member.key]
                    yield {'row_no':row['row_no'],'doc_id':row['doc_id'],'text':data[snapshot['member_mappings'][member.key]['text_column']],
                        'gold_labels':truth[member.key],'predicted_labels':value['labels'],
                        'exact_match':set(value['labels'])==set(truth[member.key] or []) if value['labels'] is not None else None,
                        'variant':run['name'],'job_id':run['job_id'],'seed':snapshot['query'].get('seed'),
                        'composite_id':snapshot['task_id'],'member_key':member.key,'task_id':member.task_id,
                        'task_revision':member.task_revision,'component_results':[], 'attempt_outputs':[],
                        'thinking':None,'raw':None,'seconds':None,**value}
            cursor=rows[-1]['row_no'];emitted+=len(rows)


def agreement_rows(group_id, first, eligible, duplicates, cancelled, after, limit):
    from .db import dumps
    from .uncertainty import agreement_summary
    from .repetitions import experiment_key
    snapshot=first['snapshot'];task=load_task(snapshot['task']);cursor=after;emitted=0
    while limit is None or emitted<limit:
        size=min(100,limit-emitted) if limit is not None else 100
        with connect() as db:
            records=db.execute('SELECT row_no FROM records WHERE dataset_id=? AND row_no>? ORDER BY row_no LIMIT ?', (first['dataset_id'],cursor,size)).fetchall()
            if not records:return
            by_run={}
            for run in eligible:
                rows=db.execute('SELECT row_no FROM results WHERE job_id=? AND row_no>? AND row_no<=?', (run['id'],cursor,records[-1]['row_no'])).fetchall()
                by_run[run['id']]={row[0]:task_results(db,run['id'],row[0],run['snapshot']) for row in rows}
        for record in records:
            row_no=record['row_no']
            for member in [None,*task.composite.members]:
                outputs=[]
                for run in eligible:
                    values=by_run[run['id']].get(row_no)
                    if not values:continue
                    if member:
                        output=values[member.key]
                        outputs.append({'status':output['status'],'labels':dumps(output['labels'] or [])})
                    else:
                        statuses={v['status'] for v in values.values()}-{'not_applicable'}
                        status='not_applicable' if not statuses else 'ok' if statuses=={'ok'} else 'fallback' if statuses<={'ok','fallback'} else 'failed'
                        outputs.append({'status':status,'labels':dumps([k+'::'+label for k,v in values.items() for label in (v['labels'] or [])])})
                labels=[c.id for c in member.task.categories] if member else [m.key+'::'+c.id for m in task.composite.members for c in m.task.categories]
                yield {'group_id':experiment_key(member_snapshot(snapshot,member)) if member else group_id,'task_id':member.task_id if member else snapshot['task_id'],
                    'task_name':member.task.name if member else task.name,'composite_id':snapshot['task_id'],'member_key':member.key if member else None,
                    'configuration':snapshot.get('experiment_name',task.name),'temperature':snapshot['query']['temperature'],
                    'model':snapshot['query']['model'],'dataset_id':first['dataset_id'],'row_no':row_no,
                    'seeds':[r['snapshot']['query'].get('seed') for r in eligible],'cancelled_runs':cancelled,'duplicate_seed_runs':duplicates,
                    **agreement_summary(outputs,labels,len(eligible))}
            emitted+=1
        cursor=records[-1]['row_no']
