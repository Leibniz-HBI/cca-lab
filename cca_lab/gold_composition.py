"""Snapshot registered per-task gold annotations into one aligned composite."""
import json
import time
from collections import Counter

from .db import dumps, uid
from .models import CompositeTask, GoldSet


def resolve_gold_sources(db, task, member_gold_ids, name):
    """Resolve mappings and source identities without writing a registration."""
    if not isinstance(task, CompositeTask):
        raise ValueError('Per-member gold registrations require a composite classification task.')
    keys = [m.key for m in task.composite.members]
    if set(member_gold_ids) != set(keys):
        missing = ', '.join(sorted(set(keys)-set(member_gold_ids))) or 'none'
        extra = ', '.join(sorted(set(member_gold_ids)-set(keys))) or 'none'
        raise ValueError(f'Map one gold registration to every composite member. Missing: {missing}; unknown members: {extra}.')
    sources, members, registrations = {}, {}, []
    first = None
    for member in task.composite.members:
        row = db.execute('SELECT * FROM gold_sets WHERE id=?', (member_gold_ids[member.key],)).fetchone()
        if row is None:
            raise ValueError(f"Member '{member.key}': gold registration no longer exists; select an available registration.")
        spec = json.loads(row['spec'])
        if spec.get('members'):
            raise ValueError(f"Member '{member.key}': select an ordinary gold registration. Use a complete composite registration through Gold dataset instead.")
        if spec['mode'] != member.task.mode:
            raise ValueError(f"Member '{member.key}': gold registration and codebook must use the same label mode ({member.task.mode}).")
        if first is not None and spec['dataset_id'] != first['dataset_id']:
            raise ValueError(f"Member '{member.key}': all member gold registrations must use the same imported CSV. Related targets must be columns of the same source row.")
        if first is not None and spec['doc_id_column'] != first['doc_id_column']:
            raise ValueError(f"Member '{member.key}': all member gold registrations must use the same document-ID column. Remap the registration before evaluating.")
        first = first or spec
        members[member.key] = {field: spec[field] for field in ('text_column','gold_column','context_column','mode','separator','allow_empty') if field in spec}
        sources[member.key] = {'gold_id': row['id'], 'spec': spec}
        registrations.append(row)
    # Validates all cross-member gold leakage and column restrictions together.
    mapping = GoldSet(name=(name+' · composite gold')[:200], dataset_id=first['dataset_id'],
                      doc_id_column=first['doc_id_column'], members=members)
    dataset = db.execute('SELECT * FROM datasets WHERE id=?', (mapping.dataset_id,)).fetchone()
    if not dataset or dataset['status'] != 'ready' or not dataset['total']:
        raise ValueError('The shared CSV must be fully imported and nonempty.')
    if any(r['total'] != dataset['total'] for r in registrations):
        raise ValueError('Member gold registrations do not cover the same source rows. Register them against the complete shared CSV.')
    return mapping, sources, registrations, dataset


def aligned_gold_rows(db, keys, registrations, dataset, include_data=False):
    # At most 50 member joins (SQLite supports 64). Stream annotations without
    # loading all member/row label lists into memory. IDs and rows must both align.
    fields = ','.join(f'g{i}.labels AS labels_{i}' for i in range(len(keys)))
    joins = ' '.join(f'JOIN gold_rows g{i} ON g{i}.gold_id=? AND g{i}.row_no=g0.row_no AND g{i}.doc_id=g0.doc_id' for i in range(1,len(keys)))
    data_join=' JOIN records d ON d.row_no=g0.row_no AND d.dataset_id=?' if include_data else ''
    rows = db.execute(f'SELECT g0.row_no,g0.doc_id,{fields}'+(',d.data' if include_data else '')+f' FROM gold_rows g0 {joins}{data_join} WHERE g0.gold_id=? ORDER BY g0.row_no',
                      (*[r['id'] for r in registrations[1:]], *([dataset['id']] if include_data else []), registrations[0]['id']))
    total=0
    for row in rows:
        result={'row_no':row['row_no'],'doc_id':row['doc_id'],'labels':{key:json.loads(row[f'labels_{i}']) for i,key in enumerate(keys)}}
        if include_data:result['data']=json.loads(row['data'])
        total+=1
        yield result
    if total != dataset['total']:
        raise ValueError('Member gold registrations have missing or misaligned document IDs. Remap them against the same CSV and document-ID column.')


def compose_gold(db, task, member_gold_ids, name):
    """Called inside evaluation creation's transaction; errors leave no artifacts."""
    mapping,sources,registrations,dataset=resolve_gold_sources(db,task,member_gold_ids,name)
    gold_id = uid()
    db.execute('INSERT INTO gold_sets(id,dataset_id,spec,total,label_counts,created) VALUES(?,?,?,?,?,?)',
               (gold_id, mapping.dataset_id, mapping.model_dump_json(), dataset['total'], '{}', time.time()))
    counts=Counter()
    for row in aligned_gold_rows(db,list(mapping.members),registrations,dataset):
        labels=row['labels']
        counts.update(key+'::'+label for key,values in labels.items() for label in (values or []))
        db.execute('INSERT INTO gold_rows VALUES(?,?,?,?)', (gold_id,row['row_no'],row['doc_id'],dumps(labels)))
    db.execute('UPDATE gold_sets SET label_counts=? WHERE id=?',(dumps(dict(counts)),gold_id))
    return dict(db.execute('SELECT * FROM gold_sets WHERE id=?',(gold_id,)).fetchone()), sources
