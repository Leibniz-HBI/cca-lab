"""The same gold/codebook checks for read-only preflight and evaluation start."""
import json

from .models import CompositeTask, label_summary, validate_labels


def validate_gold_rows(task, revision, mapping, rows):
    composite=isinstance(task,CompositeTask)
    if composite:
        if set(mapping.get('members',{}))!={m.key for m in task.composite.members}:
            raise ValueError('Select a composite gold registration with exactly the same member keys as the task')
        members=[(m.key,m.task,mapping['members'][m.key],m.task_revision) for m in task.composite.members]
    else:
        if mapping.get('members'):
            raise ValueError('Composite gold registrations require a composite task; choose a matching task or ordinary gold registration')
        members=[(None,task,mapping,revision)]
    for key,child,binding,_ in members:
        if binding['mode']!=child.mode:
            raise ValueError((f"Member '{key}': " if key else '')+'Gold dataset and task must use the same label mode')
    vocabularies={key:{c.id for c in child.categories} for key,child,_,_ in members}
    count=skipped=0
    for row in rows:
        data=json.loads(row['data']) if isinstance(row['data'],str) else row['data']
        labels=json.loads(row['labels']) if isinstance(row['labels'],str) else row['labels']
        for key,child,binding,pinned in members:
            assigned=labels[key] if composite else labels
            empty=not (data.get(binding['text_column']) or '').strip()
            if empty and child.empty_text.mode=='not_applicable':
                skipped+=1;continue
            try:
                if assigned is None:raise ValueError('N/A gold for an empty target requires the task’s Not applicable policy.')
                validate_labels(assigned,child,allow_empty=empty)
            except ValueError as exc:
                raw=data.get(binding['gold_column'],'')
                message=(str(exc)+f" Gold column {binding['gold_column']!r}, separator {binding.get('separator','|')!r}; "
                    f"raw cell {str(raw)[:240]!r}. Expected category IDs: "+label_summary([c.id for c in child.categories])+'. '
                    f"Task {child.name!r}, pinned revision {pinned}. ")
                if composite and isinstance(assigned,list):
                    unknown={label for label in assigned if isinstance(label,str)}-vocabularies[key]
                    owners=[str(other) for other,vocabulary in vocabularies.items() if other!=key and unknown&vocabulary]
                    if owners:message+='Rejected IDs occur in the codebook for member(s) '+', '.join(owners)+'. Check which gold column is assigned to this member. '
                if empty:
                    message+=f"Target column {binding['text_column']!r} is empty; its task policy is {child.empty_text.mode!r}. "
                    message+=('To exclude unavailable posts from scoring, select Not applicable in the ordinary task, then Use latest revision for this member and save the composite. '
                        if composite else 'To exclude unavailable data from scoring, select Not applicable in the task. ')
                message+='Check the gold column, separator and exact category IDs. After changing a gold mapping or separator, save the gold registration again.'
                scope=f"Member '{key}': " if key else ''
                raise ValueError(f"Gold-Row {row['row_no']} does not match task: {scope}{message} Document ID: {str(row['doc_id'])[:120]!r}.") from exc
        count+=1
    return {'valid':True,'checked_rows':count,'members':len(members),'not_applicable_decisions':skipped}
