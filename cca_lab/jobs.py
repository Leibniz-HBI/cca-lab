from . import __version__
import json
import time

from .db import dumps, uid
from .models import Task, Profile, ExecutionOptions, CompositeTask, load_task


def resolved_task(task, query):
    resolved = task.model_copy(deep=True)
    resolved._execution = ExecutionOptions(**{field:getattr(query,field) for field in ExecutionOptions.model_fields})
    if resolved.default_label is not None and resolved.default_label not in {c.id for c in resolved.categories}:
        raise ValueError("Default label must be an existing category ID")
    return resolved


def snapshot_for(task_row, profile_row, query, text_column, context_column=None, member_mappings=None):
    from .composite import validate_configuration, validate_bindings
    task = load_task(task_row['spec'])
    validate_configuration(task, query)
    composite = isinstance(task, CompositeTask)
    query=query.model_copy(update={"prompt_protocol":"composite-v1" if composite else "experiment-v3"})
    if composite:
        mappings = {k: v.model_dump() if hasattr(v, 'model_dump') else dict(v) for k,v in (member_mappings or {}).items()}
        validate_bindings(task, mappings)
        mappings={member.key:mappings[member.key] for member in task.composite.members}
        from .thinking import thinking_body
        thinking_body(Profile.model_validate_json(profile_row['spec']), query.thinking, query.extra_body)
        return {'prompt_protocol': 'composite-v1', 'task': task.model_dump(), 'task_id': task_row['id'],
                'task_revision': task_row['revision'], 'profile': json.loads(profile_row['spec']),
                'query': query.model_dump(), 'text_column': text_column, 'context_column': context_column,
                'member_mappings': mappings, 'framework_version': __version__}
    task = resolved_task(task, query)
    if query.strategy == "binary" and task.mode != "multi":
        raise ValueError("Binary decomposition requires a multi-label task")
    if query.use_context and not context_column:
        raise ValueError("Map a context column before enabling context")
    from .thinking import thinking_body
    thinking_body(Profile.model_validate_json(profile_row["spec"]), task.thinking, query.extra_body)
    return {"prompt_protocol": query.prompt_protocol, "task": {"codebook": task.codebook}, "task_id": task_row["id"], "task_revision": task_row["revision"],
            "profile": json.loads(profile_row["spec"]), "query": query.model_dump(), "text_column": text_column, "context_column": context_column,
            "framework_version": __version__}


def enqueue(db, name, dataset, snapshot, created=None):
    id, now = uid(), time.time() if created is None else created
    db.execute("INSERT INTO jobs(id,name,dataset_id,snapshot,status,total,created,updated,runtime_complete) VALUES(?,?,?,?,?,?,?,?,1)", (
        id, name, dataset["id"], dumps(snapshot), "queued", dataset["total"], now, now))
    return id


def request_counts(total, snapshot):
    import math
    q = snapshot['query']
    if 'composite' in snapshot['task']:
        from .composite import decision_keys
        from .models import Query
        categories = len(decision_keys(load_task(snapshot['task']), Query(**q)))
    else:
        categories = len(snapshot['task']['codebook']['task']['categories']) if q.get('strategy') == 'binary' else 1
    planned = math.ceil(total / q.get('batch_size', 1)) * categories
    # Character-based splits can increase base requests up to one item/request.
    return {'planned': planned, 'decisions': total * categories,
            'maximum_attempts': total * categories * (q['retries'] + 1),
            'runs': 1, 'documents': total}


def validate_mapping(dataset, text_column, context_column):
    columns = json.loads(dataset['columns_json'])
    if text_column not in columns or (context_column and context_column not in columns):
        raise ValueError('Unknown text or context column')
    if context_column == text_column:
        raise ValueError('Context and text must use separate columns')


def validate_job_mapping(dataset, task, text_column, context_column, member_mappings=None):
    if isinstance(task, CompositeTask):
        from .composite import validate_bindings
        validate_bindings(task, member_mappings or {}, dataset)
    else:
        if member_mappings:
            raise ValueError('Member mappings require a composite task')
        validate_mapping(dataset, text_column, context_column)

