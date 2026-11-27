"""Task-defined handling of unavailable targets, separate from model failures."""
import json

from .models import CompositeTask


def text_value(value):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError('Mapped text must be a string or null')
    return value if value.strip() else ''


def empty_result(task):
    policy = task.empty_text
    labels = [policy.label] if policy.mode == 'default_label' else None if policy.mode == 'not_applicable' else []
    return {'status': 'not_applicable' if policy.mode == 'not_applicable' else 'ok',
            'labels': labels, 'empty_target': True, 'empty_text_policy': policy.mode,
            'rationale': 'Empty target text: ' + {'no_label': 'no labels assigned.',
                'not_applicable': 'not applicable; excluded from label scoring.',
                'default_label': 'assigned the task-defined category.'}[policy.mode],
            'evidence': [], 'candidate_interpretations': [], 'alternative_interpretations': [],
            'self_reported_confidence': None, 'error': None}


def input_warnings(item, task):
    from .diagnostics import warning
    members = [(m.key, m.task, item['inputs'][m.key], item.get('contexts', {})) for m in task.composite.members] if isinstance(task, CompositeTask) else [(None, task, item['text'], {'context': item['context']} if 'context' in item else {})]
    found = []
    for key, child, text, contexts in members:
        prefix = f"Member '{key}': " if key else ''
        if not text.strip():
            result = empty_result(child)
            description = result['rationale'].removeprefix('Empty target text: ')
            found.append({**warning('empty_target', prefix + 'target text is empty or unavailable; ' + description + ' This is a task policy assignment, not a model failure.'), 'member_key': key})
        context_key = key if key is not None else 'context'
        if context_key in contexts and not contexts[context_key].strip():
            found.append({**warning('empty_context', prefix + 'mapped context is empty or unavailable. Classification uses the available target and permitted context.'), 'member_key': key})
    return found


def initial_result(task, query, item, decision):
    """Return a local decision, or durable metadata for a pending model decision."""
    warnings = input_warnings(item, task)
    if not isinstance(task, CompositeTask):
        return {**(empty_result(task) if not item['text'].strip() else {'status': 'pending'}), 'warnings': warnings}
    empty = {m.key: empty_result(m.task) for m in task.composite.members if not item['inputs'][m.key].strip()}
    if query.task_execution == 'combined':
        return {'status': 'ok' if len(empty) == len(task.composite.members) else 'pending', 'tasks': empty, 'warnings': warnings}
    key, _ = json.loads(decision)
    return {**empty.get(key, {'status': 'pending'}), 'warnings': [w for w in warnings if w['member_key'] == key]}


def inapplicable_rows(db, snapshot, dataset_id):
    from .models import load_task
    task = load_task(snapshot['task'])
    columns = {m.key: snapshot['member_mappings'][m.key]['text_column'] for m in task.composite.members if m.task.empty_text.mode == 'not_applicable'} if isinstance(task, CompositeTask) else {None: snapshot['text_column']} if task.empty_text.mode == 'not_applicable' else {}
    excluded = {key: set() for key in columns}
    if columns:
        for row in db.execute('SELECT row_no,data FROM records WHERE dataset_id=?', (dataset_id,)):
            data = json.loads(row['data'])
            for key, column in columns.items():
                if not (data.get(column) or '').strip():excluded[key].add(row['row_no'])
    if isinstance(task, CompositeTask):
        for member in task.composite.members:excluded.setdefault(member.key, set())
        excluded[None] = set.intersection(*(excluded[m.key] for m in task.composite.members))
    else:excluded.setdefault(None, set())
    return excluded
