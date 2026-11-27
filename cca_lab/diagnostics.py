"""Prompt-capacity estimates and actionable provider/runtime diagnostics.

Estimates never reject a request: only the server's tokenizer knows exact usage.
Actual usage and explicit provider errors govern retry growth and protective pauses.
"""
import json
import math
from collections import Counter


def warning(code, message, level='warning'):
    return {'code':code,'level':level,'message':message}


def token_count(value):
    return value if type(value) is int and value>=0 else 0


def prompt_diagnostics(body, query, provider):
    messages=body.get('messages',[])
    contents=[m.get('content','') for m in messages if isinstance(m.get('content',''),str)]
    message_chars=sum(map(len,contents))
    schema=body.get('format') if isinstance(body.get('format'),dict) else (body.get('response_format',{}).get('json_schema',{}).get('schema'))
    schema_bytes=len(json.dumps(schema,ensure_ascii=False).encode('utf-8')) if schema else 0
    estimated=math.ceil((sum(len(c.encode('utf-8')) for c in contents)+schema_bytes)/4)+8*len(messages)+3
    examples=0
    for msg in messages:
        if msg.get('role')!='assistant':continue
        try:
            reference=json.loads(msg['content'])
            examples+=len(reference['results']) if isinstance(reference.get('results'),list) else int('labels' in reference)
        except (ValueError,TypeError,KeyError,AttributeError):pass
    if query.prompt_compiler=='system' and query.examples_per_category:
        # The sole compiler appends JSON annotation arrays in these named sections.
        # Count the same references in either compiler without modifying prompts.
        system=messages[0].get('content','') if messages else ''
        for title in ('Annotated reference examples','Annotated member reference examples','Annotated composite reference examples'):
            marker='\n\n# '+title+'\n'
            position=system.rfind(marker)
            if position<0:continue
            section=system[position+len(marker):]
            start=section.find('[')
            if start<0:continue
            try:
                references,_=json.JSONDecoder().raw_decode(section[start:])
                if isinstance(references,list) and all(isinstance(r,dict) and ('labels' in r or 'tasks' in r) for r in references):examples+=len(references)
            except (ValueError,TypeError):pass
    stats={'message_chars':message_chars,'message_count':len(messages),'reference_examples':examples,
           'estimated_input_tokens':estimated,'output_budget':query.max_tokens,'context_window':query.context_window,
           'estimate_method':'Approximate UTF-8 bytes / 4 plus message and schema allowance; not the model tokenizer.'}
    warnings=[]
    if query.context_window:
        if estimated+query.max_tokens>query.context_window:
            warnings.append(warning('estimated_context_overflow',
                f'Estimated input ({estimated:,} tokens) plus output allowance ({query.max_tokens:,}) exceeds the configured model context window ({query.context_window:,}). '
                'Reduce examples or batch size, or increase the context window. This estimate is approximate and includes codebooks, examples and schema allowance.'))
        elif estimated+query.max_tokens>=query.context_window*.85:
            warnings.append(warning('low_context_headroom','The estimated request uses at least 85% of the model context window. Longer records or tokenizer differences may exhaust it. Inspect a representative long record before a large run.'))
        if provider=='openai':
            warnings.append(warning('context_window_advisory','For OpenAI-compatible connections, Model context window is a planning/diagnostic limit. Configure the actual capacity on the server; this value is not sent as an unsupported API parameter.','info'))
    elif estimated>=6000:
        warnings.append(warning('unknown_context_capacity',
            f'This request has {message_chars:,} message characters (approximately {estimated:,} input tokens), but the model context window is unspecified. '
            'The server default may truncate instructions or leave no room for an answer. Set Model context window and verify server capacity.'))
    if examples>=30:
        warnings.append(warning('many_reference_examples',
            f'The compiled request contains {examples} annotated reference examples. Few-shot limits apply per category, not to the entire prompt. '
            'Setting the limit to 1 may still include almost every category; use 0 for a small diagnostic run.'))
    return {'prompt':stats,'warnings':warnings}


def length_diagnostics(output, query):
    """Do not interpret every length stop as hitting the requested output budget."""
    prompt=token_count(output.get('prompt_tokens'))
    generated=token_count(output.get('completion_tokens'))
    budget=token_count(output.get('max_tokens')) or query.max_tokens
    reason=output.get('finish_reason')
    total=prompt+generated
    limited=reason in ('length','max_tokens') or generated>=budget
    kind=None;warnings=[]
    if limited:
        if query.context_window and prompt and total>=query.context_window:
            kind='context'
            warnings.append(warning('context_limit_reached',
                f'The response reached the configured context window: {prompt:,} prompt + {generated:,} generated tokens versus {query.context_window:,} context tokens. '
                'Increase Model context window or shorten codebooks, examples or inputs. Increasing Maximum output tokens alone cannot add context capacity.','error'))
        elif generated and generated>=budget:
            kind='output'
            warnings.append(warning('output_budget_reached',
                f'The response used its {budget:,}-token output allowance, including provider-counted thinking. Unresolved results may retry with more output capacity, bounded by the known context window.'))
        elif prompt and generated and generated<=budget*.9:
            kind='context_suspected'
            warnings.append(warning('context_limit_suspected',
                f'Generation stopped at a length limit after only {generated:,} tokens, below the requested {budget:,}; the prompt used {prompt:,} tokens ({total:,} total). '
                'A context-window or server-side generation limit is likely. '+
                (f'The configured context window is {query.context_window:,} tokens; verify the server allocation. ' if query.context_window else 'Check Model context window and the server allocation. ')+
                'Larger output allowances alone may not help.','error'))
        else:
            kind='unknown'
            warnings.append(warning('length_limit_unknown',
                'The server reported a length stop, but the available usage does not clearly distinguish output exhaustion from a context/server limit. Check server capacity and token reporting. Output allowance will not be increased blindly.'))
    elif not output.get('content') and output.get('thinking'):
        kind='unknown'
        warnings.append(warning('thinking_without_answer',
            'The server returned thinking without a JSON answer or usable stop metadata. Check context capacity, output allowance and the model thinking settings; the cause cannot be determined from this response.'))
    if query.context_window and prompt and total>=query.context_window*.95 and not any(w['code']=='context_limit_reached' for w in warnings):
        warnings.append(warning('observed_low_context_headroom',
            f'Reported usage ({total:,} tokens) is at least 95% of the configured context window ({query.context_window:,}). Longer records may fail or lose input context.'))
    return {'limit_kind':kind,'warnings':warnings,'observed_total_tokens':total,
            'output_limit_reached':kind=='output','context_limit_reached':kind in ('context','context_suspected')}


def next_output_budget(query, output):
    if not output.get('output_limit_reached'):return query.max_tokens
    next_budget=query.max_tokens*2
    if query.context_window:
        prompt=token_count(output.get('prompt_tokens'))
        next_budget=min(next_budget,max(0,query.context_window-max(1,prompt)))
    return max(query.max_tokens,next_budget)


def http_diagnostic(response):
    """Keep actionable context errors; never include headers or echoed prompts."""
    try:
        data=response.json()
        error=data.get('error',{}) if isinstance(data,dict) else {}
        text=error if isinstance(error,str) else ' '.join(str(error.get(k,'')) for k in ('code','type','message')) if isinstance(error,dict) else ''
        if isinstance(data,dict) and isinstance(data.get('detail'),str):text+=' '+data['detail']
    except (ValueError,TypeError):text=response.text[:4096]
    lower=text[:4096].lower()
    if any(term in lower for term in ('context_length_exceeded','context window','context length','maximum context','prompt too long','input too long','too many input tokens','n_ctx')):
        return warning('context_rejected',f'HTTP {response.status_code}: the server rejected the request because its input/context capacity was exceeded. Increase Model context window on Ollama or the actual server capacity, or reduce examples and batch size.','error')
    if any(term in lower for term in ('out of memory','cannot allocate memory','insufficient memory','cuda oom')):
        return warning('server_memory_exhausted',f'HTTP {response.status_code}: the model server ran out of memory. Reduce request concurrency, batch size or allocated context, and inspect server logs.','error')
    if response.status_code in (401,403):
        return warning('authentication_failed',f'HTTP {response.status_code}: the model server rejected authentication or access. Check the connection credentials and server permissions.','error')
    if response.status_code==404:
        return warning('model_or_endpoint_unavailable','HTTP 404: the model or API endpoint was not found. Check the selected model ID and connection base URL.','error')
    if response.status_code==413:
        return warning('request_too_large','HTTP 413: the server rejected the request size. Reduce examples or batch size, or increase the server request-size limit. Increasing the output allowance cannot fix an oversized input.','error')
    if response.status_code in (400,422) and any(term in lower for term in ('schema','structured output','response_format')):
        return warning('structured_output_rejected',f'HTTP {response.status_code}: the server rejected the structured-output format or schema. Check model/server support, or test JSON object/prompt-only output with the same local validation.','error')
    if response.status_code in (400,422) and any(term in lower for term in ('thinking','think','reasoning_effort')):
        return warning('thinking_control_rejected',f'HTTP {response.status_code}: the server rejected the thinking control. Choose Server default or a level supported by this model/server.','error')
    return None


def job_diagnostics(db, job):
    """Read compact metadata for the latest 100 requests, including historical logs."""
    from .models import Query
    snapshot=json.loads(job['snapshot']) if isinstance(job['snapshot'],str) else job['snapshot']
    query=Query(**snapshot['query'])
    rows=db.execute('''SELECT id,status,prompt_tokens,completion_tokens,
        json_extract(output_json,'$.finish_reason') AS finish_reason,
        json_extract(output_json,'$.max_tokens') AS max_tokens,
        json_extract(output_json,'$.error') AS error,
        json_extract(output_json,'$.warnings') AS warnings,
        json_extract(output_json,'$.valid_results') AS valid_results,
        json_extract(output_json,'$.invalid_results') AS invalid_results
        FROM llm_requests WHERE job_id=? ORDER BY created DESC,id DESC LIMIT 100''',(job['id'],)).fetchall()
    found={};totals=[];completed=0;bad=0
    for row in rows:
        if row['status']!='finished':continue
        completed+=1
        meta=dict(row)
        diagnostics=length_diagnostics(meta,query)
        stored=[w for w in json.loads(row['warnings'] or '[]') if w['code'] not in ('empty_target','empty_context')]
        for item in [*stored,*diagnostics['warnings']]:
            found.setdefault(item['code'],{**item,'occurrences':0})
            # Some diagnostics were stored and can also be recomputed; count once/request.
        for code in {w['code'] for w in [*stored,*diagnostics['warnings']]}:found[code]['occurrences']+=1
        if (row['finish_reason'] in ('length','max_tokens') and token_count(row['prompt_tokens']) and token_count(row['completion_tokens'])
                and token_count(row['completion_tokens'])<(token_count(row['max_tokens']) or query.max_tokens)
                and (row['error'] or row['invalid_results'])):
            totals.append((diagnostics['observed_total_tokens'],token_count(row['prompt_tokens'])))
        if row['error'] or (row['invalid_results'] and not row['valid_results']):bad+=1
    # Input warnings also exist for items with no API call. Count source items,
    # not duplicated binary-category components or repeated requests.
    for row in db.execute('''SELECT w.value,COUNT(DISTINCT c.row_no) AS occurrences
        FROM components c,json_each(c.result,'$.warnings') w
        WHERE c.job_id=? AND json_extract(w.value,'$.code') IN ('empty_target','empty_context')
        GROUP BY json_extract(w.value,'$.code'),json_extract(w.value,'$.member_key')''',(job['id'],)):
        diagnostic=json.loads(row['value'])
        found[diagnostic['code']+'::'+str(diagnostic.get('member_key'))]={**diagnostic,'occurrences':row['occurrences'],'scope':'items'}
    if len(totals)>=2:
        ceiling,n=Counter(total for total,prompt in totals).most_common(1)[0]
        if n>=2:
            varying_prompts=len({prompt for total,prompt in totals if total==ceiling})>1
            found['repeated_context_ceiling']=warning('repeated_context_ceiling',
                f'{n} recent length-limited requests stopped at the same {ceiling:,} total tokens. '+
                ('Different prompt lengths reached the same total, strongly suggesting an effective server context ceiling. ' if varying_prompts else 'Repeated context or server-side generation limits may be preventing progress. ')+
                'Verify server capacity before resuming or rerunning.','error')
    if completed>=3 and bad==completed:
        found['no_valid_responses']=warning('no_valid_responses',f'None of the latest {completed} completed requests produced a valid classification. Inspect errors and test a small corrected configuration before continuing.','error')
    done=job.get('done',0);failed=job.get('failed',0)
    if done>=3 and failed/done>=.5:
        found['high_failure_rate']=warning('high_failure_rate',f'{failed:,} of {done:,} processed items failed or used fallback labels. Quality metrics and coverage may be dominated by execution failures.','error')
    return {'warnings':list(found.values()),'recent_requests':len(rows),'recent_completed':completed,
            'sample_limit':100}
