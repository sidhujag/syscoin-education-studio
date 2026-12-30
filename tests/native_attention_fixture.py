"""Offline attention scenarios expressed as actual native tools and ordinary private text."""
import json


def native_attention_fixture(result,kw):
    from studio import agent_models
    if not isinstance(result,tuple) or not isinstance(result[0],str):
        return result
    raw,usage=result
    functions={tool['name']:tool['parameters'] for tool in kw.get('functions',())}
    try:
        old=json.loads(raw)
    except ValueError:
        return agent_models.NativeTurn(raw),usage
    if not isinstance(old,dict) or 'action' not in old or 'text' not in old:
        return agent_models.NativeTurn(raw),usage
    action,body=old['action'],old['text']
    calls=[];prose=''
    def call(name,args):
        calls.append(dict(id=f'fixture-attention-{len(calls)}',name=name,arguments=args))
    preference=False
    if action=='answer':
        prose='I considered the local observations.' if body=='Local consideration complete.' else body
        if reply:=old.get('mail_reply'):
            if reply.get('id') or reply.get('text'):
                call('reply_email',reply)
    elif action.startswith('studio:'):
        call('studio_action',dict(choice=action,input=body))
        preference=isinstance(body,dict) and set(body)=={'member','mode'}
    elif action=='reconsider' and isinstance(body,dict):
        call('mailbox_read' if 'mailbox' in body else 'local_recall',body)
    else:
        call('unoffered_action',{})
    # Old fixture dispositions are not on the production wire. An omitted
    # source deliberately deferred in that scenario is an explicit optional
    # manage call; plain retain-all is the default actual consideration.
    if 'consider' in old and (action=='answer' or preference):
        ids=functions['manage_observations']['properties']['discard']['items']['enum']
        values=old['consider']
        keys=[v['id'] for v in values]
        discard=[v['id'] for v in values if not v['retain']]
        defer=[k for k in ids if k not in keys]
        if len(set(keys))!=len(keys) or set(keys)-set(ids):
            discard=keys  # actual invalid native selection remains invalid
        if discard or defer:
            call('manage_observations',dict(discard=discard,defer=defer))
    if 'remember_reflection' in functions and (lesson:=old.get('reflection')):
        if any(lesson.get(k) for k in ('topic','insight','used','replaces','feeling','performance')):
            defaults=dict(topic='',insight='',summary='',used=[],importance='normal',feeling='',performance=None,replaces=0)
            call('remember_reflection',{k:lesson.get(k,defaults[k]) for k in functions['remember_reflection']['properties']})
    return agent_models.NativeTurn(prose,calls[0] if len(calls)==1 else tuple(calls) if calls else None),usage
