"""A private directory of public account names. Never an authentication source."""
import re
import unicodedata

from . import model, org_access, org_brain, org_inboxes, org_mail, org_public, org_replies, org_requests, org_store as store


SCHEMA = """CREATE TABLE IF NOT EXISTS org_personal_accounts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_id TEXT NOT NULL REFERENCES org_members(id),
    revision INTEGER NOT NULL, channel TEXT NOT NULL, label TEXT NOT NULL,
    identifier TEXT NOT NULL COLLATE NOCASE, UNIQUE(member_id,channel,identifier));"""
_CHANNELS = ("email","x","reddit","social")
_PROVIDERS = {"agentmail":"AgentMail","botsinbox":"BotsInbox","x":"X","reddit":"Reddit"}
_MAX = 24
_GUIDE = ("\nUse search_studio @accounts privately. personal_account remembers unverified labels only "
          "(new id/revision 0, edit by lookup) or null. No credentials, links, wallet data or access grants.")
_STALE = store.Held("The private account list changed or was unavailable. Check @accounts before editing.")
_INVALID = store.Held("No account saved. Use a short plain label and a public handle or email address only.")
_SEPARATE = store.Held("No changes made. Handle private notes and account labels separately.")


def _active(db,actor):
    return bool(db.execute("""SELECT 1 FROM org_members WHERE id=? AND active
        AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=?)""",(actor,actor)).fetchone())


def _private(db,who,context):
    return (isinstance(context,dict) and isinstance(context.get("you"),dict)
            and context["you"].get("id")==who["id"]
            and not any(k in context for k in ("simulation","reading_project","group_review","group_id"))
            and not context.get("shared") and not context.get("public")
            and all(isinstance(context[k],dict) and context[k].get("source")=="Studio call"
                    for k in ("voice_request","voice_followup") if k in context)
            and org_access.private(context) and _active(db,who["id"]))


def worker_private(db,who,context,now):
    """A private worker reply needs a real outstanding DM or private call request."""
    if (not _private(db,who,context) or any(context.get(k) for k in
            ("open_checks","owner_followups","coaching_request","voice_followup","team_check"))):
        return False
    actor=who["id"]
    # A DM can take precedence over staff or room mail in the same packet.
    # Membership and previously seen posts alone do not change its audience.
    if any(p.get("body") and p.get("sender")!=actor
           for room in context.get("group_chats",()) for p in room.get("posts",())):
        return False
    # A fresh Start also carries the owner's routine control notice. It
    # neither authorizes a lookup nor adds another audience to a real DM.
    messages=[m for m in context.get("messages",())
              if m.get("sender")!="owner" or m.get("kind")!="control"]
    if voice:=context.get("voice_request"):
        from . import org_spoken
        if messages or not org_spoken.installed(db):
            return False
        return bool(db.execute("""SELECT 1 FROM org_voice_tools t JOIN org_calls c ON c.id=t.call
            JOIN org_notes n ON n.id=json_extract(t.result,'$.note')
            WHERE c.actor=? AND c.channel='Studio call' AND c.room='' AND n.member_id=c.actor
            AND n.id=? AND n.body=? AND n.created_at<=? AND n.withdrawn_at IS NULL
            AND n.superseded_by IS NULL AND json_extract(t.result,'$.work')=1 AND t.seen_turn IS NULL""",
            (actor,voice.get("note"),voice.get("request"),now)).fetchone())
    ids=[m["id"] for m in messages if type(m.get("id")) is int and m.get("sender")=="owner"
         and m.get("kind") in ("message","decision") and m.get("body")
         and not m.get("held_event") and not m.get("simulated")]
    if not ids or len(ids)!=len(messages):
        return False
    return db.execute("""SELECT count(*) FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
        WHERE e.id IN (SELECT value FROM json_each(?)) AND e.member_id='owner' AND e.peer_id=?
        AND e.kind IN ('message','decision') AND e.unread=1 AND e.created_at<=?
        AND l.thread=? AND l.inferred=0 AND e.id NOT IN (SELECT id FROM org_simulated_events)""",
        (store.compact(ids),actor,now,"dm:"+actor)).fetchone()[0]==len(ids)


def isolate(db,report,context):
    """Keep private directory traffic out of future model-facing history."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_private_exchanges(
        event INTEGER PRIMARY KEY REFERENCES org_events(id))""")
    keys=[report,*org_replies.questions(context)]
    db.executemany("INSERT OR IGNORE INTO org_private_exchanges VALUES(?)",((key,) for key in keys))


def prune_history(db,actor,context):
    """Leave directory conversations in the owner's chat, out of later ambient prompts."""
    fields=("earlier_owner_messages","direct_history")
    ids={row["id"] for field in fields for row in context.get(field,())}
    episodes=context.get("_episode_rows",(None,{}))[1].get("chat",())
    ids.update(r["id"] for r in episodes)
    ids.update(m["answers"]["id"] for m in context.get("messages",()) if m.get("answers"))
    if not ids:
        return
    extra=(" OR e.id IN (SELECT event FROM org_private_exchanges)"
           if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_private_exchanges'").fetchone() else "")
    rows=db.execute(f"""SELECT e.id,a.message FROM org_events e
        LEFT JOIN org_chat_answers a ON a.report=e.id
        WHERE e.member_id=? AND e.id>=? AND (e.kind IN ('personal_account','private_note'){extra})""",(actor,min(ids)))
    hidden={key for pair in rows for key in pair if key in ids}
    if not hidden:
        return
    for field in fields:
        if field in context:
            context[field]=[row for row in context[field] if row["id"] not in hidden]
    for m in context.get("messages",()):
        if m.get("answers",{}).get("id") in hidden:
            m.pop("answers")
    removed={(r["text"],r["at"],r["sender"]) for r in episodes if r["id"] in hidden}
    if removed:
        context["earlier_studio"]=[r for r in context.get("earlier_studio",())
            if r["via"]!="Studio" or (r["text"],r["at"],r["sender"]) not in removed]


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_personal_accounts'").fetchone()


# Short, typed identifiers only. Free-form notes and keys belong nowhere in this directory.
_PRIVATE = re.compile(
    r"(?:^|[^a-z0-9])(?:sk-|gh[pousr]_|github_pat_|am_|bi_(?:live|rec)_|xox[baprs]-|"
    r"AKIA|ASIA[A-Z0-9]{12}|0x[0-9a-f]{8}|(?:bc|tb|sys)1[a-z0-9]{12}|[xt]prv|"
    r"(?:api|private|wallet)[ _-]?key|(?:api|auth|refresh|access)[ _-]?token|"
    r"pass(?:word|code|phrase)|bearer|secret|token|credential|contrase[ñn]a|"
    r"otp(?![a-z])|seed(?![a-z])|mnemonic|recovery(?![a-z]))|[a-z0-9]{25,}|\d{7,}",re.I)


def _text(value,limit):
    clean=unicodedata.normalize("NFC",store.clean(value,limit,"account label"))
    if not clean.isprintable() or _PRIVATE.search(unicodedata.normalize("NFKC",clean)):
        raise ValueError
    return clean


def _identifier(channel,value):
    name=_text(value,128)
    if channel=="email":
        if "%" in name or not re.search(r"\.[a-zA-Z]{2,24}$",name):
            raise ValueError
        return org_mail._address(name)
    name=name.removeprefix("@")
    pattern={"x":r"\w{1,15}","reddit":r"[\w-]{1,20}","social":r"[\w-]{1,24}"}
    if channel not in pattern or not re.fullmatch(pattern[channel],name,re.ASCII) or not re.search("[a-zA-Z]",name):
        raise ValueError
    return name


# Provisioning appends a random 20-hex suffix. Digit runs there are normal
# for this exact verified format. User-entered handles keep stricter checks.
_ALIAS=re.compile(r"(?<![\w.+-])[a-z0-9]{1,11}-[a-f0-9]{20}@botsinbox\.com(?![\w-]|\.\w)")


def _linked(db,actor,now):
    """Read metadata only. Keep connection versions out of the model's view."""
    for row in db.execute("""SELECT a.channel,a.provider,a.handle,a.account_id,p.revision
            FROM org_accounts a LEFT JOIN org_mail_pool p ON p.provider=a.provider
            WHERE a.member_id=? AND a.checked_at<=? AND a.issue='' AND a.key_ref!=''
              AND (p.enabled IS NULL OR p.enabled>0) ORDER BY a.channel""",(actor,now)):
        channel,slot,value,account,revision=row
        provider,_,owner=slot.partition(":")
        if channel=="email":
            if not org_inboxes.provider_name(slot) or owner and owner!=actor:
                continue
        elif channel not in ("x","reddit") or slot!=channel:
            continue
        try:
            generated=channel=="email" and provider=="botsinbox" and _ALIAS.fullmatch(value)
            name=org_mail._address(value) if generated else _identifier(channel,value)
        except ValueError:
            continue
        yield (dict(source="verified",channel=channel,label=_PROVIDERS[provider],identifier=name),
               (slot,account,revision))
    if org_public.installed(db):
        for provider,value,account,revision in db.execute("""SELECT provider,handle,account_id,revision
                FROM org_public_accounts WHERE member_id=? AND state='ready' AND checked<=?
                ORDER BY provider""",(actor,now)):
            if provider in org_public.PROVIDERS:
                try:
                    name=_identifier(provider,value)
                except ValueError:
                    continue
                yield (dict(source="project",channel=provider,label="Project "+_PROVIDERS[provider],identifier=name),
                       (provider,account,revision))


def _directory(db,actor,now):
    rows,pins=[],[]
    for entry,pin in _linked(db,actor,now):
        rows.append(entry)
        pins.append(pin)
    if _installed(db):
        rows.extend(dict(r,source="remembered") for r in db.execute("""SELECT id,revision,channel,label,identifier
            FROM org_personal_accounts WHERE member_id=? ORDER BY id""",(actor,)))
    return rows,org_requests._key(actor,rows,pins)


def _counts(db,actor,now):
    result={}
    for row,_ in _linked(db,actor,now):
        key=row["source"]
        result[key]=result.get(key,0)+1
    if _installed(db):
        n=db.execute("SELECT count(*) FROM org_personal_accounts WHERE member_id=?",(actor,)).fetchone()[0]
        if n:
            result["remembered"]=n
    return result


def _choice():
    num={"type":"integer"}
    text={"type":"string"}
    return {"anyOf":[{"type":"null"},
        org_brain._object(action=org_brain._choice("remember","revise"),id=num,revision=num,
                          channel=org_brain._choice(*_CHANNELS),label=text,identifier=text),
        org_brain._object(action=org_brain._choice("forget"),id=num,revision=num)]}


def offer(db,who,context,schema,now,*,worker=None,browse=True):
    if worker is not None:
        if not worker_private(db,who,context,now):
            return ""
        worker.personal_scope=(who,context)
    elif not _private(db,who,context):
        return ""
    if counts:=_counts(db,who["id"],now):
        context["personal_accounts"]=counts
    schema["properties"]["personal_account"]=_choice()
    if worker is None:
        schema["required"].append("personal_account")
        return _GUIDE
    # Hosted strict responses add the key on wire. Already completed ordinary
    # replies may omit this new optional choice.
    schema["properties"].setdefault("other_answer",{"type":"string"})
    guide=_GUIDE if browse else ("\nNo private lookup this turn. Only remember a new unverified public "
        "account label with id/revision 0, or leave personal_account null. Never store credentials.")
    guide+=(" Only on the owner's request. Use a private reply only for a lookup or change. "
            "Never share these names or use them for access.")
    if len(ids:=org_replies.questions(context))>1:
        schema["properties"]["private_question"]={"type":"integer","enum":[0,*ids]}
        return guide+(" For a private note or account label lookup or change, set private_question to the "
            "one requesting DM ID. Leave other DMs for separate replies. Use 0 without a private action or lookup.")
    return guide+" Keep independent answers in other_answer."


def summary_current(db,who,context,now):
    return "personal_accounts" not in context or (
        _private(db,who,context) and context["personal_accounts"]==_counts(db,who["id"],now))


def lookup(db,who,query,inputs,now,context):
    if query!="@accounts" or inputs is None or not _private(db,who,context):
        return {"accounts":[]}
    actor=who["id"]
    rows,pin=_directory(db,actor,now)
    inputs.personal_views.append((actor,pin))
    inputs.verified_aliases={org_requests._key(actor,r["identifier"]) for r in rows
                             if r["source"]=="verified" and r["channel"]=="email"
                             and _ALIAS.fullmatch(r["identifier"])}
    return {"accounts":rows}


_OWN=r"\b(?:your|tus?) (?:saved |recorded |personal |work |linked |verified )*"
_ASK=re.compile(
    r"(?:^|[¿?!.;] *|\b(?:(?:what|which) (?:is|are)|what['’]s|know|share|give|send|show|remind|"
    r"tell|confirm|(?:can|could|may) (?:i|we) (?:have|get)|(?:reach you at|send [\w ]{1,60} to)|"
    r"cu[aá]l(?:es)? (?:es|son)|llama|sabes|dime|dame|dar|comparte|confirma) "
    r"(?:(?:me|us|of|de) )?)"+_OWN)
_MORE=re.compile(r"(?:, *(?:(?:and|or|y|o) )?| (?:and|or|y|o) )(?:"+_OWN+r")?")
_ACCOUNT=r"(?:user ?name|handle|account|profile|usuario|cuenta|perfil)s?"


def _named(site):
    return rf"(?:{site} {_ACCOUNT}|{_ACCOUNT} (?:for|on|de|en) {site})"


_IDENTIFIER=re.compile(
    r"(?:(?P<email>e-?mails?(?: address(?:es)?)?|(?:direcci[oó]n de )?correos?(?: electr[oó]nicos?)?)"
    r"|(?P<reddit>"+_named("reddit")+r")|(?P<x>"+_named("(?:x|twitter)")+r")"
    r"|(?P<social>social(?: media)? "+_ACCOUNT+r"|redes sociales)|(?P<all>accounts|cuentas))"
    r"(?=$|[?.!,;]| (?:please|por favor|again|now|ahora|and|or|y|o|for|para)\b)")

# Only narrow an already authorized lookup. A service can be named anywhere
# in the question. Generic words such as "accounts" do not grant wider scope.
_SERVICE=re.compile(r"(?<![\w@])(?:(?P<x>x|twitter)|(?P<reddit>reddit)|"
                    r"(?P<email>e-?mails?|correos?|botsinbox|agentmail))\b")


def handles(db,who,now,query):
    """A verified one-to-one call or stopped reply can read public identifiers only."""
    words=" ".join(unicodedata.normalize("NFC",query).casefold().split())
    # A stopped reply has no follow-up tool. Only continue a list after an
    # actual identifier request. Checking mail and signing in are regular work.
    channels={"all"} if words=="@accounts" else set()
    for lead in _ASK.finditer(words):
        start=lead.end()
        while item:=_IDENTIFIER.match(words,start):
            channels.add(item.lastgroup)
            if not (more:=_MORE.match(words,item.end())):
                break
            start=more.end()
    if not channels or not _active(db,who["id"]):
        return []
    return [{field:item[field] for field in ("channel","source","label","identifier")}
            for item in _directory(db,who["id"],now)[0] if "all" in channels or item["channel"] in channels]


def current(db,now,views):
    return all(_active(db,actor) and _directory(db,actor,now)[1]==pin for actor,pin in views)


def private_reply(who,result,*,inputs=None):
    """Project only a private answer and directory action before any work is staged."""
    change=result.get("personal_account")
    note=result.get("private_note")
    notes=note is not None or bool(getattr(inputs,"private_views",())) or getattr(inputs,"private_lookup",False)
    accounts=change is not None or bool(getattr(inputs,"personal_views",()))
    report=result["report"]
    other=result.get("other_answer","").strip()
    def sensitive(text):
        allowed=getattr(inputs,"verified_aliases",())
        if allowed:
            text=_ALIAS.sub(lambda m:" " if org_requests._key(who["id"],m[0]) in allowed else m[0],text)
        return _PRIVATE.search(unicodedata.normalize("NFKC",text))
    if change is not None or sensitive(report):
        # Never repeat the proposed edit. The commit supplies the actual receipt.
        report="Check the private account list. I can't confirm that information."
    if other==result["report"].strip() or sensitive(other):
        other=""
    # The directory is not a source for other tools, work, alerts, reminders,
    # messages, or persistent memory. An owner can still request a Meet exit.
    reply=dict(title="Private accounts",signal="progress",report=report,other_answer=other,
               personal_account=change,focus=who["focus"],outlook="",memory="",team_lesson="",
               messages=[],read="",reference="",deliverable={"kind":""},
               project={"action":""},management={"action":""},
               revisit_minutes=result["revisit_minutes"] if type(result["revisit_minutes"]) is int else 60)
    if result.get("meet_action")=="leave" or result.get("meet_status"):
        reply.update({k:result[k] for k in ("meet_request","meet_status") if k in result})
        reply["meet_action"]="leave" if result.get("meet_action")=="leave" else "none"
        if change is None:
            reply["other_answer"]=report
    if notes:
        # The note handler supplies its own receipt. A lookup must never echo
        # note contents in the report. Preserve both choices for mutual refusal.
        receipt=("I couldn't find a matching private note." if note is None and not inputs.private_views
                 else "I kept the private note contents out of chat.")
        reply.update(private_note=note,title="Private notes",other_answer="",
                     report=_SEPARATE if accounts else receipt)
    scope=getattr(inputs,"personal_scope",None)
    ids=org_replies.questions(scope[1]) if scope else []
    if len(ids)>1:
        # A private lookup cannot supply an answer to an unrelated DM.
        source=result.get("private_question")
        reply["private_question"]=source if type(source) is int and source in ids else 0
        if not source or reply.get("meet_request")!=source or change is not None or notes:
            reply["other_answer"]=""
    if scope and "email_setup" in scope[1] and change is None and note is None:
        # A lookup can accompany a local choice about this member's own
        # setup. No provider request, message or private text goes with it.
        plan=result.get("email_plan")
        if len(ids)==1 and plan in ("manager","defer"):
            reply["email_plan"]=plan
            if notes:
                reply["report"]+=(" I requested help with email setup." if plan=="manager"
                                  else " I deferred email setup.")
        elif plan:
            # A provider request cannot run during a private lookup. With
            # more than one DM we also cannot assign the local choice to
            # this one. Use a receipt instead of the uncommitted claim.
            if notes:
                reply["report"]+=" No new inbox was requested. Email setup is unchanged."
            else:
                reply["setup_held"]=True
            reply["other_answer"]=""
    return reply


def apply(db,who,context,result,now,*,inputs=None):
    """Called inside the existing turn commit. A remembered name never changes a connection."""
    change=result.get("personal_account")
    if change is None:
        if result.get("setup_held") and getattr(inputs,"personal_views",()):
            # Keep requested identifiers from the verified view, without
            # copying any prose about an action we did not take.
            held="No new inbox was requested. Email setup is unchanged."
            rows=_directory(db,who["id"],now)[0]
            if not rows:
                return "I have no saved accounts. "+held
            # Use only the bound question. A second DM can name a different
            # service or request an action which is still waiting for a turn.
            ids=org_replies.questions(context)
            source=result.get("private_question",ids[0] if len(ids)==1 else None)
            question=next((m["body"] for m in context.get("messages",())
                           if source and m.get("id")==source and m.get("sender")=="owner"),"")
            selected={m.lastgroup for m in _SERVICE.finditer(question.casefold())}
            present={row["channel"] for row in rows}
            missing=[_PROVIDERS.get(c,c) for c in _CHANNELS if c in selected-present]
            receipt=("I have no saved account for "+", ".join(missing)+". " if missing else "")+held
            for entry in rows:
                if selected and entry["channel"] not in selected:
                    continue
                identifier=entry["identifier"]
                mention="" if entry["channel"]=="email" else "@?"
                pattern=r"(?<![\w@.+-])"+mention+re.escape(identifier)+r"(?![\w@+-]|\.\w)"
                if found:=re.search(pattern,result["report"],re.I):
                    shown=("@"+identifier if found[0].startswith("@") else identifier)
                    line=f'\n{entry["label"]} ({entry["source"]}) · {shown}'
                    if len(receipt)+len(line)<=1700:
                        receipt+=line
            if receipt==held:
                return "I couldn't confirm a specific account from my directory. "+held
            return receipt
        return
    if result.get("private_note") is not None or getattr(inputs,"private_views",()):
        return _SEPARATE
    if not _private(db,who,context) or not summary_current(db,who,context,now):
        return _STALE
    actor=who["id"]
    views=inputs.personal_views if inputs is not None else []
    if not model._matches(change,_choice()):
        return _INVALID
    op=change["action"]
    key,revision=change["id"],change["revision"]
    rows,pin=_directory(db,actor,now)
    if any(v!=(actor,pin) for v in views):
        return _STALE
    if op=="remember":
        if key or revision:
            return _INVALID
    elif not views or not any(r.get("id")==key and r.get("revision")==revision for r in rows):
        return _STALE
    if op=="forget":
        db.execute("DELETE FROM org_personal_accounts WHERE member_id=? AND id=? AND revision=?",
                   (actor,key,revision))
        return "Forgot the private account label. No connection changed."
    channel=change["channel"]
    try:
        label=_text(change["label"],40)
        if not re.fullmatch(r"[^\W\d_][^\W_]{0,15}(?:[ -][^\W_]{1,16}){0,3}",label):
            return _INVALID
        name=_identifier(channel,change["identifier"])
    except ValueError:
        return _INVALID
    if any(r.get("id")!=key and r["channel"]==channel and r["identifier"].casefold()==name.casefold()
           for r in rows):
        return store.Held("That account is already listed. Check @accounts before editing.")
    if op=="remember":
        if sum(r["source"]=="remembered" for r in rows)>=_MAX:
            return store.Held("The private list is full. Forget a remembered account before adding another.")
        db.execute(SCHEMA)
        db.execute("""INSERT INTO org_personal_accounts(member_id,revision,channel,label,identifier)
            VALUES(?,1,?,?,?)""",(actor,channel,label,name))
    else:
        db.execute("""UPDATE org_personal_accounts SET revision=revision+1,channel=?,label=?,identifier=?
            WHERE member_id=? AND id=? AND revision=?""",(channel,label,name,actor,key,revision))
    return "Saved an unverified private account label only. No connection changed."
