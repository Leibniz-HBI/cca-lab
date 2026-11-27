import json
import os
import time
from collections import Counter
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse, FileResponse, JSONResponse
from starlette.background import BackgroundTask
from pathlib import Path

from .db import connect, dumps, uid
from .evaluation import gold_labels, TERMINAL
from .jobs import snapshot_for, enqueue
from .models import GoldSet, NewEvaluation, Task, CompositeTask, load_task, validate_labels, label_summary

router = APIRouter(prefix='/api', tags=['Evaluation'])


def fetch(db, table, id):
    row = db.execute(f'SELECT * FROM {table} WHERE id=?',(id,)).fetchone()
    if row is None:
        raise HTTPException(404,'Not found')
    return dict(row)


def gold_row(row):
    row = dict(row)
    for key in ('spec','label_counts'):
        row[key] = json.loads(row[key])
    return row


@router.get('/gold-sets')
def gold_sets():
    with connect() as db:
        return [gold_row(r) for r in db.execute('SELECT * FROM gold_sets ORDER BY created DESC')]


@router.post('/gold-sets',status_code=201)
def register_gold(spec: GoldSet):
    return save_gold(spec)


@router.put('/gold-sets/{id}')
def edit_gold(id: str, spec: GoldSet):
    return save_gold(spec, id)


def save_gold(spec: GoldSet, edit_id=None):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        dataset = fetch(db,'datasets',spec.dataset_id)
        if dataset['status'] != 'ready' or dataset['total'] == 0:
            raise HTTPException(409,'Dataset must be fully imported and nonempty')
        limit = int(os.environ.get('CCA_LAB_MAX_EVAL_ROWS','50000'))
        if dataset['total'] > limit:
            raise HTTPException(422,f'Evaluation datasets are limited to {limit} rows')
        required={spec.doc_id_column}
        if spec.members:
            for member in spec.members.values():
                required.update([member.text_column,member.gold_column])
                if member.context_column:required.add(member.context_column)
        else:required.update([spec.text_column,spec.gold_column])
        if not required.issubset(json.loads(dataset['columns_json'])):
            raise HTTPException(422,'Column mapping contains unknown columns')
        existing = fetch(db, 'gold_sets', edit_id) if edit_id else None
        used = existing and db.execute('''SELECT 1 FROM evaluations e WHERE e.gold_id=? OR EXISTS
            (SELECT 1 FROM json_each(e.task_snapshot,'$.member_gold_sources') s
             WHERE json_extract(s.value,'$.gold_id')=?) LIMIT 1''', (edit_id,edit_id)).fetchone()
        if spec.context_column and spec.context_column not in json.loads(dataset["columns_json"]):
            raise HTTPException(422,"Unknown context column")
        id = uid() if not existing or used else edit_id
        if existing and not used:
            db.execute('DELETE FROM gold_rows WHERE gold_id=?', (id,))
            db.execute('UPDATE gold_sets SET dataset_id=?,spec=?,total=? WHERE id=?', (spec.dataset_id,spec.model_dump_json(),dataset['total'],id))
        else:
            db.execute('INSERT INTO gold_sets(id,dataset_id,spec,total,label_counts,created) VALUES(?,?,?,?,?,?)',(id,spec.dataset_id,spec.model_dump_json(),dataset['total'],'{}',time.time()))
        seen, counts = set(), Counter()
        for row in db.execute('SELECT row_no,data FROM records WHERE dataset_id=? ORDER BY row_no',(spec.dataset_id,)):
            data = json.loads(row['data'])
            doc_id = data[spec.doc_id_column].strip()
            if not doc_id or doc_id in seen:
                raise HTTPException(422,f"Row {row['row_no']}: doc_id is empty or duplicated")
            seen.add(doc_id)
            try:
                labels = {key:gold_labels(data[member.gold_column],member,not (data.get(member.text_column) or '').strip()) for key,member in spec.members.items()} if spec.members else gold_labels(data[spec.gold_column],spec,not (data.get(spec.text_column) or '').strip())
            except ValueError as exc:
                raise HTTPException(422,f"Row {row['row_no']}: {exc}") from exc
            if spec.members:
                for key,values in labels.items():counts.update(key+'::'+label for label in (values or []))
            else:counts.update(labels or [])
            db.execute('INSERT INTO gold_rows VALUES(?,?,?,?)',(id,row['row_no'],doc_id,dumps(labels)))
        db.execute('UPDATE gold_sets SET label_counts=? WHERE id=?',(dumps(dict(counts)),id))
    return {'id':id, 'revised_from':edit_id if used else None}


@router.get('/gold-sets/{id}/preview')
def gold_preview(id: str):
    with connect() as db:
        gold = fetch(db,'gold_sets',id)
        spec = json.loads(gold['spec'])
        rows = db.execute('SELECT g.*,r.data FROM gold_rows g JOIN records r ON r.dataset_id=? AND r.row_no=g.row_no WHERE g.gold_id=? ORDER BY g.row_no LIMIT 10',(gold['dataset_id'],id)).fetchall()
    return [{'doc_id':r['doc_id'],'row_no':r['row_no'],'text':
             {k:json.loads(r['data'])[v['text_column']] for k,v in spec['members'].items()} if spec.get('members') else json.loads(r['data'])[spec['text_column']],
             'gold_labels':json.loads(r['labels'])} for r in rows]


@router.post('/evaluations',status_code=201)
def create_evaluation(spec: NewEvaluation):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        task_row = fetch(db,'tasks',spec.task_id)
        task = load_task(task_row['spec'])
        sources = {}
        if spec.member_gold_ids:
            from .gold_composition import compose_gold
            try:gold,sources=compose_gold(db,task,spec.member_gold_ids,spec.name)
            except ValueError as exc:raise HTTPException(422,str(exc)) from exc
        else:gold = fetch(db,'gold_sets',spec.gold_id)
        gold_id = gold['id']
        mapping = json.loads(gold['spec'])
        composite=isinstance(task,CompositeTask)
        if composite:
            if set(mapping.get('members',{})) != {m.key for m in task.composite.members}:
                raise HTTPException(422,'Select a composite gold registration with exactly the same member keys as the task')
            for member in task.composite.members:
                if mapping['members'][member.key]['mode'] != member.task.mode:
                    raise HTTPException(422,f"Member '{member.key}': gold labels and codebook must use the same label mode")
        elif mapping.get('members'):
            raise HTTPException(422,'Composite gold registrations require a composite task; choose a matching task or ordinary gold registration')
        elif mapping['mode'] != task.mode:
            raise HTTPException(422,'Gold dataset and task must use the same label mode')
        # Verify every gold assignment, including empty label sets, before enqueuing any request.
        for row in db.execute('SELECT g.row_no,g.doc_id,g.labels,r.data FROM gold_rows g JOIN records r ON r.dataset_id=? AND r.row_no=g.row_no WHERE g.gold_id=?',(gold['dataset_id'],gold_id)):
            try:
                data=json.loads(row['data'])
                def check(assigned,child,binding,revision):
                    empty=not (data.get(binding['text_column']) or '').strip()
                    if empty and child.empty_text.mode=='not_applicable':return
                    try:
                        if assigned is None:raise ValueError('N/A gold for an empty target requires the task’s Not applicable policy.')
                        validate_labels(assigned,child,allow_empty=empty)
                    except ValueError as exc:
                        raw=data.get(binding['gold_column'],'')
                        message=(str(exc)+f" Gold column {binding['gold_column']!r}, separator {binding.get('separator','|')!r}; "
                            f"raw cell {str(raw)[:240]!r}. Expected category IDs: "+label_summary([c.id for c in child.categories])+'. '
                            f"Task {child.name!r}, pinned revision {revision}.")
                        if empty:
                            message+=f" Target column {binding['text_column']!r} is empty; its task policy is {child.empty_text.mode!r}. "
                            message+=('To exclude unavailable posts from scoring, select Not applicable in the ordinary task, then Use latest revision for this member and save the composite. '
                                if composite else 'To exclude unavailable data from scoring, select Not applicable in the task. ')
                        message+='Check the gold column, separator and exact category IDs. After changing a gold mapping or separator, save the gold registration again.'
                        raise ValueError(message) from exc
                if composite:
                    for member in task.composite.members:
                        try:check(json.loads(row['labels'])[member.key],member.task,mapping['members'][member.key],member.task_revision)
                        except ValueError as exc:raise ValueError(f"Member '{member.key}': {exc}") from exc
                else:check(json.loads(row['labels']),task,mapping,task_row['revision'])
            except ValueError as exc:
                raise HTTPException(422,f"Gold-Row {row['row_no']} does not match task: {exc} Document ID: {str(row['doc_id'])[:120]!r}.") from exc
        dataset = fetch(db,'datasets',gold['dataset_id'])
        profiles = {v.profile_id:fetch(db,'profiles',v.profile_id) for v in spec.variants}
        id, now = uid(),time.time()
        task_snapshot={'task':task.model_dump(),'task_id':task_row['id'],'task_revision':task_row['revision']}
        if sources:task_snapshot['member_gold_sources']=sources
        db.execute('INSERT INTO evaluations(id,name,gold_id,task_snapshot,created) VALUES(?,?,?,?,?)',(id,spec.name,gold_id,dumps(task_snapshot),now))
        jobs = []
        ordinal = 0
        for variant in spec.variants:
            seeds = variant.seeds or spec.seeds or [variant.query.seed]
            for seed in seeds:
                query = variant.query.model_copy(update={'seed': seed})
                try:
                    bindings={k:{'text_column':v['text_column'],'context_column':v.get('context_column')} for k,v in mapping.get('members',{}).items()}
                    snapshot = snapshot_for(task_row,profiles[variant.profile_id],query,mapping['text_column'],mapping.get('context_column'),bindings)
                except ValueError as exc:
                    raise HTTPException(422,str(exc)) from exc
                run_name = variant.name + (f' · seed={seed}' if len(seeds)>1 else '')
                snapshot.update(evaluation_id=id,gold_id=gold_id,variant=run_name,experiment_name=variant.name)
                if sources:snapshot['member_gold_sources']=sources
                job_id = enqueue(db,f'{spec.name} / {run_name}',dataset,snapshot,now+ordinal*.000001)
                db.execute('INSERT INTO evaluation_runs VALUES(?,?,?,?)',(id,job_id,run_name,ordinal))
                jobs.append(job_id); ordinal += 1
    return {'id':id,'job_ids':jobs}


def evaluation_info(db, row, detail=False):
    row = dict(row)
    row.pop('report_json',None)
    row['task_snapshot'] = json.loads(row['task_snapshot'])
    runs = [dict(r) for r in db.execute('SELECT j.*,r.name AS variant_name FROM evaluation_runs r JOIN jobs j ON j.id=r.job_id WHERE r.evaluation_id=? ORDER BY r.ordinal',(row['id'],))]
    for run in runs:
        from .runtime import runtime_metrics
        run['runtime']=runtime_metrics(run)
        run['name']=run.pop('variant_name')
        snapshot = json.loads(run.pop('snapshot'))
        run['model'] = snapshot['query']['model']
        run['connection'] = {k:snapshot['profile'][k] for k in ('name','provider','base_url')}
        run['query'] = snapshot['query']
        if detail:
            run['snapshot'] = snapshot
            from .diagnostics import job_diagnostics
            run['diagnostics']=job_diagnostics(db,{**run,'snapshot':snapshot})
    statuses = [r['status'] for r in runs]
    ready = db.execute('SELECT report_json IS NOT NULL FROM evaluations WHERE id=?',(row['id'],)).fetchone()[0]
    if row['report_error']:
        status = 'report_failed'
    elif statuses and all(s in TERMINAL for s in statuses):
        status = ('cancelled' if all(s=='cancelled' for s in statuses) else 'completed_with_errors' if any(s!='completed' for s in statuses) else 'completed') if ready else 'evaluating'
    elif 'running' in statuses:
        status = 'running'
    elif 'cancelling' in statuses:
        status = 'cancelling'
    elif 'pausing' in statuses:
        status = 'pausing'
    elif 'queued' in statuses:
        status = 'queued'
    else:
        status = 'paused'
    row.update(status=status,report_ready=bool(ready),runs=runs,total=sum(r['total'] for r in runs),done=sum(r['done'] for r in runs),failed=sum(r['failed'] for r in runs))
    from .jobs import request_counts
    counts=[request_counts(r['total'],{'query':r['query'],'task':row['task_snapshot']['task']}) for r in runs]
    row['query_count']={k:sum(c[k] for c in counts) for k in ('planned','maximum_attempts','decisions','documents','runs')}
    if detail:row['diagnostics']={'warnings':[{**w,'run_name':r['name'],'job_id':r['id']} for r in runs for w in r.get('diagnostics',{}).get('warnings',[])]}
    return row


@router.get('/evaluations')
def evaluations():
    with connect() as db:
        return [evaluation_info(db,r) for r in db.execute('SELECT id,name,gold_id,task_snapshot,created,report_error FROM evaluations ORDER BY created DESC LIMIT 500')]


@router.get('/evaluations/{id}')
def evaluation_detail(id: str):
    with connect() as db:
        return evaluation_info(db,fetch(db,'evaluations',id),True)


@router.post('/evaluations/{id}/{action}')
def evaluation_control(id: str,action: Literal['pause','resume','cancel','retry-report']):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        evaluation = fetch(db,'evaluations',id)
        if action == 'retry-report':
            if not evaluation['report_error']:
                raise HTTPException(409,'No failed report to retry')
            db.execute('UPDATE evaluations SET report_error=NULL WHERE id=?',(id,))
            return {'ok':True}
        allowed,target = {'pause':(('queued','running'),'pausing'),'resume':(('paused',),'queued'),'cancel':(('queued','running','paused','pausing'),'cancelling')}[action]
        placeholders = ','.join('?' for _ in allowed)
        count = db.execute(f'UPDATE jobs SET status=?,updated=? WHERE id IN (SELECT job_id FROM evaluation_runs WHERE evaluation_id=?) AND status IN ({placeholders})',(target,time.time(),id,*allowed)).rowcount
        if not count:
            raise HTTPException(409,'No matching variant for this action')
    return {'updated_variants':count}


def ready_report(id):
    with connect() as db:
        evaluation = fetch(db,'evaluations',id)
    if not evaluation['report_json']:
        raise HTTPException(409,evaluation['report_error'] or 'The worker calculates the report after all variants finish')
    return json.loads(evaluation['report_json'])


@router.get('/evaluations/{id}/report')
def report(id: str,scope: Literal['valid','common']='common',format: Literal['json','csv','class_csv','html','zip']='json',member: str|None=None):
    result = ready_report(id)
    from .composite_reports import select_report
    try:result=select_report(result,member)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    from .reports import table_csv, html_report, report_zip
    headers = {'Content-Disposition':f'attachment; filename="evaluation-{id}-{scope}.{format if format!="class_csv" else "classes.csv"}"'}
    if format == 'json':
        return JSONResponse({**{k:v for k,v in result.items() if k!='scopes'},'scope':scope,'runs':result['scopes'][scope]['runs'],'groups':result['scopes'][scope].get('groups',[])},headers=headers)
    if format in ('csv','class_csv'):
        return Response(table_csv(result,scope,classes=format=='class_csv'),media_type='text/csv; charset=utf-8',headers=headers)
    if format == 'html':
        return Response(html_report(result,scope),media_type='text/html',headers=headers)
    path = report_zip(result,scope)
    return FileResponse(path,filename=f'evaluation-{id}-{scope}.zip',background=BackgroundTask(Path(path).unlink,missing_ok=True))


@router.get('/evaluations/{id}/chart')
def chart(id: str,scope: Literal['valid','common']='common',kind: Literal['overview','classes','confusion']='overview',metric: str='f1_macro',job_id: str|None=None,format: Literal['svg','png']='svg',member: str|None=None):
    from .reports import render_chart
    try:
        from .composite_reports import select_report
        content = render_chart(select_report(ready_report(id),member),scope,kind,metric,job_id,format)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    return Response(content,media_type='image/svg+xml' if format=='svg' else 'image/png',headers={'Content-Disposition':f'inline; filename="evaluation-{id}-{scope}-{kind}.{format}"'})


def prediction_rows(id, job_id=None, after=0, limit=None):
    with connect() as db:
        evaluation = fetch(db,'evaluations',id)
        gold = fetch(db,'gold_sets',evaluation['gold_id'])
        spec = json.loads(gold['spec'])
        runs = [dict(r) for r in db.execute('SELECT r.*,j.snapshot FROM evaluation_runs r JOIN jobs j ON j.id=r.job_id WHERE evaluation_id=? ORDER BY ordinal',(id,))]
    if job_id is not None:
        runs = [r for r in runs if r['job_id']==job_id]
        if not runs:
            raise HTTPException(404,'Variant does not belong to this evaluation')
    if 'composite' in json.loads(evaluation['task_snapshot'])['task']:
        from .composite_reports import prediction_rows as composite_rows
        yield from composite_rows(evaluation,gold,runs,job_id,after,limit)
        return
    for run in runs:
        cursor,emitted = after,0
        while True:
            size = min(500,limit-emitted) if limit is not None else 500
            if size<=0:
                break
            with connect() as db:
                rows = db.execute('''SELECT g.row_no,g.doc_id,g.labels gold_labels,d.data,
                    r.self_reported_confidence,r.alternative_interpretations,r.candidate_interpretations,r.labels,r.rationale,r.evidence,r.thinking,r.attempt_outputs,r.status,r.error,r.raw,r.attempts,r.seconds
                    FROM gold_rows g JOIN records d ON d.dataset_id=? AND d.row_no=g.row_no
                    LEFT JOIN results r ON r.job_id=? AND r.row_no=g.row_no
                    WHERE g.gold_id=? AND g.row_no>? ORDER BY g.row_no LIMIT ?''',
                    (gold['dataset_id'],run['job_id'],gold['id'],cursor,size)).fetchall()
            if not rows:
                break
            for row in rows:
                result = dict(row)
                result['gold_labels'] = json.loads(result['gold_labels'])
                raw_labels = result.pop('labels')
                result['predicted_labels'] = json.loads(raw_labels) if result['status'] in ('ok','fallback') else None
                result['text'] = json.loads(result.pop('data'))[spec['text_column']]
                for field in ('evidence','attempt_outputs','alternative_interpretations','candidate_interpretations'):
                    result[field] = json.loads(result[field] or '[]')
                result['status'] = result['status'] or 'not_processed'
                result['exact_match'] = set(result['gold_labels'] or []) == set(result['predicted_labels']) if result['predicted_labels'] is not None else None
                result.update(variant=run['name'],job_id=run['job_id'],seed=json.loads(run['snapshot'])['query'].get('seed'),fallback_used=result['status']=='fallback')
                from .executor import component_details
                with connect() as db:result['component_results']=component_details(db,run['job_id'],row['row_no'])
                local=next((p for p in result['component_results'] if p.get('empty_target')), {})
                result.update(empty_target=bool(local),empty_text_policy=local.get('empty_text_policy'),warnings=[w for p in result['component_results'] for w in p.get('warnings',[])])
                yield result
            cursor = rows[-1]['row_no']
            emitted += len(rows)


@router.get('/evaluations/{id}/predictions')
def predictions(id: str,job_id: str,after: int=0,limit: int=50):
    return list(prediction_rows(id,job_id,after,min(max(limit,1),200)))


@router.get('/evaluations/{id}/export-predictions')
def export_predictions(id: str,format: Literal['csv','jsonl']='csv'):
    ready_report(id)
    from .reports import prediction_chunks
    return StreamingResponse(prediction_chunks(id,format),media_type='text/csv' if format=='csv' else 'application/x-ndjson',headers={'Content-Disposition':f'attachment; filename="evaluation-{id}-predictions.{format}"'})
