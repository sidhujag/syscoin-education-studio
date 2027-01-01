"""Offline conversation scenarios as actual model text and provider function calls."""
import json


def native_mail_fixture(result,kw):
    from studio import agent_models
    if not isinstance(result,tuple) or not isinstance(result[0],str):
        return result
    raw,usage=result
    functions={tool['name']:tool['parameters'] for tool in kw.get('functions',())}
    try:
        from studio.client_provider import _unique
        old=json.loads(raw,object_pairs_hook=_unique)
    except ValueError:
        # Ordinary prose, including JSON-looking text, remains actual prose.
        return (agent_models.NativeTurn(raw) if functions else raw),usage
    if not isinstance(old,dict) or 'action' not in old or 'text' not in old:
        return (agent_models.NativeTurn(raw) if functions else raw),usage
    action,body=old['action'],old['text']
    calls=[];prose=''
    if action=='answer':
        prose=body
    else:
        mapping={'worklog':('read_worklog','selector'),'task':('read_task','key'),
                 'search':('search_conversations','query'),'thread':('read_conversation','key'),
                 'apps':('search_apps','query'),
                 'answer_meet':('reply_meet','text')}
        if action in mapping:
            name,key=mapping[action];args={key:body}
        elif action=='answer_card':
            name='reply_card'
            args=json.loads(body)
            args['data_json']=json.dumps(args.pop('data'))
            if 'actions' in functions.get(name,{}).get('properties',{}):
                args['actions']=[dict(id=a['id'],label=a['label'],input_schema_json=json.dumps(a['inputSchema']))
                                 for a in args.get('actions',[])]
        elif action=='history':
            if isinstance(body,dict) and set(body)=={'query','cursor','open'}:
                name,args='local_recall',body
            elif isinstance(body,dict) and set(body)=={'mailbox','offset'}:
                name,args='mailbox_read',body
            else:
                name,args='read_studio_history',dict(selector=body)
        else:
            name={'resources':'list_resources','app_updates':'read_app_updates','read':'listen'}.get(action,'unoffered_action')
            args={}
        calls.append(dict(id='fixture-mail-action',name=name,arguments=args))
    if 'remember_reflection' in functions and (lesson:=old.get('reflection')):
        if any(lesson.get(k) for k in ('topic','insight','used','replaces','feeling','performance')):
            defaults=dict(topic='',insight='',summary='',used=[],importance='normal',feeling='',performance=None,replaces=0)
            args={k:lesson.get(k,defaults[k]) for k in functions['remember_reflection']['properties']}
            calls.append(dict(id='fixture-mail-reflection',name='remember_reflection',arguments=args))
    if not calls and not functions:return prose,usage
    return agent_models.NativeTurn(prose,calls[0] if len(calls)==1 else tuple(calls) if calls else None),usage
