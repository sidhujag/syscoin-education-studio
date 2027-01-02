"""Transaction-local invalidations. Never copy chat, work, or grant contents.

Native triggers capture only references in the writer's temporary journal.
Journal rows participate in the caller's savepoints and never survive commit.
A hint only asks an existing client to check its normal signed reads.
"""

from . import org_roster
from collections import defaultdict
import json
import time

from . import org_expenses, org_peer_access, org_shared_work


# Capture inserts and only meaningful changes. In particular, seen markers,
# serials, polling and search receipts, grant usage, host renewals and worker
# heartbeats must not turn a refresh into another refresh.
# Table suffix -> (source key, changed columns).
_WATCH = {
    "chat_log": ("event_id", ""),
    "chat_groups": ("id", "revision"),
    "group_actions": ("id", ""),
    "coord_audience": ("event", ""),
    "people_channels": ("person", ""),
    "work": ("id", ""),
    "cases": ("id", "status"),
    "decision_queue": ("event_id", "action"),
    "email_invites": ("ref", "state"),
    "assembly": ("batch", "state"),
    "arrivals": ("id", "state member"),
    # Owner refresh only, with no member wake or renewal feedback loop.
    "presence_reports": ("applicant", "state"),
    "arrival_appearance": ("applicant", "state"),
    # Managed installation journal commits change the owner's Apps catalog.
    "app_installations": ("id", ""),
    "members": ("id", "active parent_id sector role rank name"),
    "control": ("id", "goal staffing"),
    "shared_work": ("id", "enabled"),
    # A signed plan changes the owner's department overview, not worker authority.
    "team_plan": ("name", ""),
    "peer_entries": ("id", "state"),
    "peer_task_events": ("target", ""),
    "peer_claims": ("entry", ""),
    "peer_limits": ("actor", "blocked"),
    "peer_cpu_grants": ("id", "revoked"),
    "grants": ("id", "status revision"),
    "peer_host_jobs": ("id", "state"),
    "peer_cpu_jobs": ("id", "state"),
    "service_requests": ("id", "state"),
}
_CHAT = {"chat_log", "chat_groups", "group_actions", "people_channels", "coord_audience"}


def install(db):
    """Install native static triggers once, after the fresh shared schema."""
    for name, (key, fields) in _WATCH.items():
        changes = fields.split()
        active_appearance = name == "arrival_appearance"
        actions = [("INSERT", "NEW", "NEW.state='active'" if active_appearance else "")]
        if changes:
            when = " OR ".join(f"OLD.{c} IS DISTINCT FROM NEW.{c}" for c in changes)
            if active_appearance:
                when = f"({when}) AND NEW.state='active'"
            elif name == "grants":
                when = f"({when}) AND (OLD.status='active' OR NEW.status='active')"
            elif name == "peer_entries":
                # A same-state explicit tool endorsement can advance review.
                when += (" OR (NEW.state='checked' AND NEW.kind='contribution' "
                         "AND NEW.audience='studio' AND NEW.details::jsonb->>'format'='tool')")
            actions.append(("UPDATE OF " + ",".join(changes), "NEW", when))
        if name in ("peer_claims", "people_channels", "team_plan"):
            actions.append(("DELETE", "OLD", ""))
        capture = []
        for op, row, when in actions:
            event = op.split()[0]
            ref = f"{row}.{key}"
            prior = "NULL"
            if name == "control" and event == "UPDATE":
                ref = "CASE WHEN OLD.staffing IS DISTINCT FROM NEW.staffing THEN 'staffing'::text END"
            elif name == "members" and event == "UPDATE":
                prior = "json_build_array(OLD.parent_id,OLD.active,OLD.name,OLD.role,OLD.rank,OLD.sector)::text"
            elif name == "arrivals" and event == "UPDATE":
                prior = "json_build_array(OLD.member,OLD.state,OLD.sponsor,OLD.batch,OLD.identity)::text"
            elif name == "peer_entries" and event == "UPDATE":
                prior = "OLD.state"
            elif name == "coord_audience" and event == "INSERT":
                # Immutable coordination events install their whole audience
                # in this transaction. Save the exact applicant with the event.
                prior = "NEW.applicant::text"
            capture.append(f"""IF TG_OP='{event}' THEN
                INSERT INTO pg_temp.studio_changes(source,ref,prior)
                VALUES('{name}',to_jsonb({ref}),{prior});
            END IF;""")
        # The function uses only fixed table/column expressions above: no
        # row-to-JSON conversion of private bodies and no dynamic runtime SQL.
        db.execute(f"""CREATE FUNCTION studio_watch_{name}() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
            IF current_setting('studio.watch',true) IS DISTINCT FROM 'on' THEN
                RETURN NULL;
            END IF;
            {" ".join(capture)}
            RETURN NULL;
            END; $$""")
        for op, _, when in actions:
            event = op.split()[0]
            guard = f"WHEN ({when})" if when else ""
            db.execute(f"""CREATE TRIGGER studio_watch_{event.lower()}
                AFTER {op} ON org_{name} FOR EACH ROW {guard}
                EXECUTE FUNCTION studio_watch_{name}()""")


def watch(db):
    """Start one logical writer's transaction-local journal."""
    db.execute("""CREATE TEMP TABLE IF NOT EXISTS pg_temp.studio_changes(
        seq bigint GENERATED ALWAYS AS IDENTITY, source text NOT NULL,
        ref jsonb, prior text) ON COMMIT DELETE ROWS""")
    # Sequential writer scopes within one enclosing control transaction
    # each start from an empty journal; a savepoint rollback restores it.
    db.execute("DELETE FROM pg_temp.studio_changes")
    db.execute("SELECT set_config('studio.watch','on',true)")
    return True


def stop(db):
    db.execute("SELECT set_config('studio.watch','off',true)")


def _changed(db, watched):
    result = defaultdict(set)
    for name, key in db.execute("SELECT source,ref FROM pg_temp.studio_changes"):
        result[name].add(key)
    # General hosted approvals are not signed outside resource permissions.
    # Only the direct binding installed in the same transaction can change
    # the independent resource catalog (including a later revoke or pause).
    if keys := result.get("grants"):
        direct = set()
        if org_peer_access.installed(db,"org_peer_service_grants"):
            direct = {r[0] for r in db.execute("""SELECT grant_id FROM org_peer_service_grants
                WHERE grant_id=ANY(%s)""",(sorted(keys),))}
        if direct:
            result["grants"] = direct
        else:
            del result["grants"]
    return result


def _placed(db, *, actors=None):
    # An exact independently established candidate audience never needs to
    # materialize the rest of the current roster. None retains the original
    # full placed set for authority changes and broadcast projections.
    if actors is not None and not actors:
        return {}
    from . import cloud_assembly
    team = cloud_assembly.current(db)
    if not team or team["state"] != "active" or not org_peer_access.installed(db,"org_arrivals"):
        return {}
    # The partial index covers live applicants, not the invitation archive.
    selected = "" if actors is None else " AND a.member=ANY(%s::text[])"
    args = (team["batch"],) if actors is None else (team["batch"],list(actors))
    return dict(db.execute("""SELECT a.member,a.id FROM org_arrivals a
        JOIN org_members m ON m.id=a.member AND m.active=1
        WHERE a.batch=%s AND a.identity!='' AND a.state IN ('submitted','placed')
        AND a.state='placed' AND a.sponsor=''
        AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=a.member)"""+selected, args))


def _visible_stays(db, now, room, parent, recipients):
    """Use the same whole-branch check as signed and participant history."""
    if not parent:
        return (actor for actor,_ in recipients)
    from . import org_replies
    recipients = list(recipients)
    visible = org_replies.visible_branches(db,now,{(room,after):[parent] for _,after in recipients},committed=True)
    return (actor for actor,after in recipients if parent in visible[room,after])


def _chat(db, now, key):
    from . import org_agent_chat, org_app_chat, org_chat
    row = db.execute(f"""SELECT l.thread,e.member_id,e.peer_id,e.kind,e.reply_to,e.unread
        FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
        WHERE l.event_id=%s AND l.inferred=0 AND e.work_id IS NULL
        {org_app_chat.request_filter(db,include_interactive=True)}
        AND NOT EXISTS(SELECT 1 FROM org_simulated_events WHERE id=e.id)""", (key,)).fetchone()
    if not row:
        return
    thread, sender, peer, kind, parent, unread = row
    if sender=="owner" and peer and kind=="message" and thread=="dm:"+peer:
        yield peer
    elif peer and kind=="handoff" and thread==org_chat.pair(sender,peer):
        from . import org_arrival_mail
        if unread and not org_arrival_mail.contact_quiet(db,peer,sender,key):
            yield peer
    elif kind=="group" and thread.startswith("group:"):
        room = int(thread[6:])
        recipients = db.execute("""SELECT member_id,joined_after FROM org_chat_members
            WHERE group_id=%s AND joined_after<%s AND member_id!=%s""", (room,key,sender))
        yield from _visible_stays(db,now,room,parent if org_agent_chat.native(db,room) else None,recipients)


def _chat_targets(db, now, keys, sharing):
    # This is the existing current conversation eligibility and branch
    # projection, not an admission or wake grant. Deduplicate only hints
    # within this transaction, preserving candidate traversal order.
    if not (sharing["explicit"] or sharing["enabled"]):
        return ()
    return tuple(dict.fromkeys(actor for key in keys for actor in _chat(db,now,key)))


def _coord_targets(db):
    # Read only the final insertion journal, not every current placement or
    # the retained audience archive. No recipient is authorized by this list.
    rows = list(db.execute("""SELECT c.prior,a.member FROM pg_temp.studio_changes c
        LEFT JOIN LATERAL (SELECT member FROM org_arrivals
            WHERE id=c.prior::bigint LIMIT 1) a ON TRUE
        WHERE c.source='coord_audience'"""))
    if any(prior is None for prior,_ in rows):
        return None
    return tuple(dict.fromkeys(actor for _,actor in rows if actor))


def _group_state(db, now, rooms, placed):
    """Refresh only presently authorized room members, including a paused workspace."""
    from . import org_chat_cleanup, org_coord_events
    actors = [r[0] for r in db.execute("""SELECT DISTINCT c.member_id FROM org_chat_members c
        WHERE c.group_id=ANY(%s)""" +
        org_chat_cleanup.exclude_closed("c.group_id"), (sorted(rooms),)) if r[0] in placed]
    if actors:
        scope = org_peer_access.Scope(db,now,None,owner=True)
        for actor,row in org_coord_events.placements(db,actors,scope,capture=True).items():
            if placed.get(actor)==row["id"]:
                yield actor


def _draft_recipients(db, goal, key, row):
    """Only the author and exact private review audience, including a handoff."""
    if not row["draft"]:
        return None
    from . import org_peer_methods as methods, org_peers, org_tool_review
    details = json.loads(row["draft"])
    if methods.published(db, key, details):
        return None
    actors = {row["actor"]}
    old = db.execute("""SELECT prior FROM pg_temp.studio_changes
        WHERE source='peer_entries' AND ref=to_jsonb(%s::bigint) ORDER BY seq LIMIT 1""", (key,)).fetchone()
    prior = old[0] if old else None
    state = row["state"] if row["state"] in ("pending", "checked") else prior
    if state in ("pending", "checked"):
        try:
            # A held draft no longer has a reviewer to remove. Use the
            # same parent, author and predecessor projection as Board.
            review = org_peers.draft_review(db, goal, key, row["actor"], row["seat"], row["root"], details, state)
            if review:
                awaiting = review["awaiting"]
                actors.add(awaiting)
                if prior == row["state"] == "checked":
                    route = org_tool_review.path(db, row["actor"])
                    if awaiting in route and (index := route.index(awaiting)):
                        actors.add(route[index-1])
        except ValueError:
            pass  # A stale review never grants a new draft audience.
    return actors


def _board(db, keys):
    """Exact current recipients, or None for a Studio-wide publication."""
    targets, teams, actors = set(), [], set()
    goal = org_expenses.current(db)
    for key in keys:
        row = db.execute("""SELECT e.audience,e.circle,e.actor,e.seat,e.state,
            CASE WHEN e.kind='contribution' AND e.audience='studio' AND e.state<>'active'
                 AND e.details::jsonb->>'format'='tool' THEN e.details END AS draft,
            CASE e.kind WHEN 'opportunity' THEN e.id WHEN 'contribution' THEN e.target
                WHEN 'evidence' THEN p.target END AS root
            FROM org_peer_entries e LEFT JOIN org_peer_entries p
            ON e.kind='evidence' AND p.id=e.target AND p.goal=e.goal AND p.kind='contribution'
            WHERE e.id=%s AND e.goal=%s""", (key,goal)).fetchone()
        if row and row["audience"]=="studio":
            private = _draft_recipients(db, goal, key, row)
            if private is None:
                return None
            targets.update(private)
        elif row and row["audience"]=="team":
            circle = json.loads(row["circle"])
            # The Board also projects current descendant opportunities to
            # strict supervisors outside the circle. Only those task branches
            # expose contributions and evidence counts, not ordinary records.
            root = db.execute("""SELECT actor,seat FROM org_peer_entries
                WHERE id=%s AND goal=%s AND kind='opportunity' AND audience='team'""",
                (row["root"],goal)).fetchone() if row["root"] else None
            teams.append((circle,root))
            actors.update(circle)
            if root:
                actors.add(root["actor"])
    if actors:
        lineage = org_roster.active_lineages(db,actors)
        scope = org_peer_access.Scope(db,0,None,owner=True,_lineage=lineage.values())
        for circle,root in teams:
            targets.update(actor for actor,seat in circle.items() if scope.current(actor,seat))
            if root and scope.current(root["actor"],root["seat"]):
                targets.update(scope.supervisors(root["actor"]))
    return targets

def _lineage(graph,actor):
    path=set()
    while actor in graph and actor not in path:
        path.add(actor)
        actor=graph[actor]
    return path


def _arrival_rows(db, keys):
    """Read each changed application's final state once for both kinds of hint."""
    if not keys:
        return {}
    return {row["id"]:row for row in db.execute(
        "SELECT id,member,state FROM org_arrivals WHERE id=ANY(%s)", (sorted(keys),))}


def _contact_changes(db, changed, placed, arrivals):
    """Compare only current placed readers of the exact old/new signed directory."""
    from . import org_arrival_mail as mail, org_coord_events, org_founder, cloud_assembly
    if not org_founder.independent(db):
        return
    roster,readers,siblings,head=mail._contact_roster(db)
    scope=org_peer_access.Scope(db,0,None,owner=True)
    grants={actor:scope.seat(actor).grant for actor in org_coord_events.placements(db,roster,scope,capture=True)}
    old={key:row for key,row in roster.items() if key not in changed}
    seen=set()
    for actor,prior in db.execute("""SELECT ref,prior FROM pg_temp.studio_changes
            WHERE source='members' ORDER BY seq"""):
        if actor in seen:
            continue
        seen.add(actor)
        if prior:
            parent,active,name,role,rank,sector=json.loads(prior)
            if active:
                old[actor]=dict(id=actor,parent_id=parent,name=name,role=role,rank=rank,sector=sector)
    old_head=next((key for key,row in old.items() if row["rank"]=="coordinator"),None)
    if old_head is None:
        return
    old_siblings=set(siblings)
    old_grants={key:grant for key,grant in grants.items() if key in old}
    # Restore the original placement of a retiring member from its exact
    # watched arrival transition. A new placement cannot enter the old view.
    team=cloud_assembly.current(db)
    seen=set()
    for key,prior in db.execute("""SELECT ref,prior FROM pg_temp.studio_changes
            WHERE source='arrivals' ORDER BY seq"""):
        if key in seen:
            continue
        seen.add(key)
        row=arrivals.get(key)
        if row and row["member"] not in old:
            old_siblings.discard(row["member"])
        if prior:
            member,state,sponsor,batch,identity=json.loads(prior)
            if member in old and state=="placed" and not sponsor and identity and team and batch==team["batch"]:
                old_siblings.add(member)
                if member not in readers:
                    old_grants.setdefault(member,"prior placement")
    # Actual seat pins change through the same ancestry already checked by
    # reporting invalidation. Use a distinct old marker only for affected
    # contacts; unchanged descriptors retain their exact current pin.
    old_parent={key:row["parent_id"] for key,row in old.items()}
    parent={key:row["parent_id"] for key,row in roster.items()}
    for key in old_grants:
        if _lineage(old_parent,key)&changed or _lineage(parent,key)&changed:
            old_grants[key]="prior placement"
    old_snapshot=(old,readers,old_siblings,old_head)
    current=(roster,readers,siblings,head)
    recipients=placed.keys() & grants.keys() & old_grants.keys()
    # Independent colleagues all see the same eligible directory except
    # themselves. When topology and membership are unchanged, relation and
    # manager projections are identical for each reader. Only descriptors
    # and seat pins can differ; compare those once instead of rebuilding
    # two complete directories for every reader.
    if (old.keys()==roster.keys() and old_head==head and old_siblings==siblings
            and old_grants.keys()==grants.keys()
            and all(row["parent_id"]!=key and
                    all(row[field]==old[key][field] for field in ("parent_id","rank","sector"))
                    for key,row in roster.items())):
        different={key for key in grants.keys() & siblings - readers
                   if (old_grants[key]!=grants[key] or
                       mail._contact_descriptor(old[key])!=mail._contact_descriptor(roster[key]))}
        if len(different)>1:
            yield from recipients
        elif different:
            yield from recipients-different
        return
    # Every eligible placed colleague is in every other independent reader's
    # directory, whatever their current relationship. A changed descriptor,
    # seat or eligible set proves those readers changed without projecting
    # their whole directories. Only the changed reader itself (or a
    # relationship-only change) still needs the existing exact comparison.
    old_keys=old_grants.keys() & old_siblings - readers
    new_keys=grants.keys() & siblings - readers
    different=old_keys ^ new_keys
    different.update(key for key in old_keys & new_keys if
                     old_grants[key]!=grants[key] or
                     mail._contact_descriptor(old[key])!=mail._contact_descriptor(roster[key]))
    if len(different)>1:
        yield from recipients
        return
    if different:
        yield from recipients-different
        recipients &= different
    for actor in recipients:
        old_items=mail._eligible_contacts(mail._contact_view(old_snapshot,actor),old_grants,actor)
        new_items=mail._eligible_contacts(mail._contact_view(current,actor),grants,actor)
        if old_items!=new_items:
            yield actor


def _reporting_changes(db, changed, placed):
    """Current reporting-line readers whose exact seat or reports changed."""
    if not changed:
        return
    current = dict(db.execute("SELECT id,parent_id FROM org_members WHERE active=1"))
    before = {key:parent for key,parent in current.items() if key not in changed}
    seen = set()
    for actor, prior in db.execute("""SELECT ref,prior FROM pg_temp.studio_changes
            WHERE source='members' ORDER BY seq"""):
        # The first committed change supplies the original edge even when a
        # member was moved multiple times in this transaction. New seats
        # have no old edge; an intermediate manager is not a recipient.
        if actor in seen:
            continue
        seen.add(actor)
        if prior:
            parent, active, *_ = json.loads(prior)
            if active:
                before[actor] = parent

    managers = set()
    for actor in changed:
        managers.update(_lineage(before,actor) | _lineage(current,actor))
    # Every descendant's seat includes the entire ancestry. A role change
    # invalidates those exact existing grants, even if their own row didn't
    # change. Hints expose no records and are limited to current placements.
    for actor in placed:
        if actor in managers or _lineage(current,actor)&changed:
            yield actor


def _permission_changes(db, now, changes, placed):
    """A changed approval is a refresh hint for its original current seat."""
    if keys := changes.get("grants"):
        from . import org_coord_events, org_peer_services
        rows = db.execute("""SELECT g.actor,p.seat,p.deployment FROM org_grants g
            JOIN org_peer_service_grants p ON p.grant_id=g.id
            WHERE g.id=ANY(%s)""",(sorted(keys),)).fetchall()
        scope = org_peer_access.Scope(db,now,None,owner=True)
        current = org_coord_events.placements(db,{r["actor"] for r in rows},scope)
        for row in rows:
            actor = row["actor"]
            if (actor in current and placed.get(actor)==current[actor]["id"]
                    and row["seat"]==org_peer_services.binding(scope,row["deployment"],actor=actor)):
                yield actor
    cpu = set()
    if keys := changes.get("peer_cpu_grants"):
        cpu.update(map(tuple,db.execute("""SELECT actor,binding FROM org_peer_cpu_grants
                WHERE id=ANY(%s) AND expires>%s""",(sorted(keys),now))))
    if keys := changes.get("peer_cpu_jobs"):
        # Terminal receipts outlive a grant for the owner's audit. They do
        # not notify a new seat which cannot read the original job.
        cpu.update(map(tuple,db.execute("""SELECT g.actor,g.binding FROM org_peer_cpu_jobs j
            JOIN org_peer_cpu_grants g ON g.id=j.grant_id
            WHERE j.id=ANY(%s) AND j.state NOT IN ('queued','claimed','running')""",
            (sorted(keys),))))
    if cpu:
        from . import org_peer_compute
        view = org_peer_compute._View(db,now)
        for actor,binding in cpu:
            if actor in placed and (member:=view.members.get(actor)) and member[1]==binding:
                yield actor


def _service_results(db, keys):
    if (keys and org_peer_access.installed(db, "org_peer_service_jobs")
            and org_peer_access.installed(db, "org_peer_service_grants")):
        return db.execute("""SELECT DISTINCT r.actor,p.deployment FROM org_service_requests r
            JOIN org_peer_service_jobs j ON j.id=r.id
            JOIN org_peer_service_grants p ON p.grant_id=j.grant_id
            WHERE r.id=ANY(%s)
            AND r.state NOT IN ('queued','dispatch')""", (sorted(keys),)).fetchall()
    return ()


def collect(db, watched):
    """Resolve recipient IDs from the final image, after per-action rollback."""
    changes = _changed(db, watched)
    # Capture the original meaningful journal classes before the existing
    # defaultdict reads insert empty categories or group markers are filtered.
    chat_only = changes.keys() <= {"chat_log","people_channels","coord_audience"}
    # These producers can resolve exact current recipients before seeking
    # placements. Other producers may require a whole-roster projection.
    scoped = changes.keys() <= {"chat_log","people_channels","coord_audience","work","service_requests",
                                "peer_entries","peer_task_events","peer_claims"}
    # Administrative channel state is visible to current members. Private
    # supervisor check markers are not a group refresh (nor a new message).
    if keys := changes.get("group_actions"):
        rooms = {r[0] for r in db.execute("""SELECT DISTINCT room FROM org_group_actions
            WHERE id=ANY(%s)
            AND action IN ('archived','restored','agreed','concluded')""", (sorted(keys),))}
        if rooms:
            changes["group_actions"] = rooms
        else:
            del changes["group_actions"]
    if not changes:
        return "", {}
    owner = ("chat" if changes.keys() <= _CHAT else
             "all" if changes.keys() & _CHAT else "work")
    now = int(time.time())
    if changes.keys()=={"coord_audience"}:
        from . import org_coord_events
        if not any(org_coord_events.owner_visible(db,event) for event in changes["coord_audience"]):
            owner=""
    # Human listeners get refresh hints exclusively for their own channels.
    # These stay live even while autonomous work is stopped.
    members = {}
    if org_peer_access.installed(db, "org_people_channels"):
        for person in changes["people_channels"]:
            members[person] = "chat"
        rooms = changes["chat_groups"] | changes["group_actions"]
        cards = None
        for key in changes["chat_log"]:
            row = db.execute("""SELECT l.thread,e.reply_to FROM org_chat_log l
                JOIN org_events e ON e.id=l.event_id WHERE l.event_id=%s AND starts_with(l.thread,'group:')""", (key,)).fetchone()
            if row:
                group = int(row[0][6:])
                if cards is None:
                    cards = org_peer_access.installed(db, "org_app_cards")
                if cards and (card := db.execute("SELECT root FROM org_app_cards WHERE event=%s", (key,)).fetchone()):
                    # A reply in a pre-join thread is invisible even if posted today.
                    for person, in db.execute("""SELECT person FROM org_people_channels
                            WHERE group_id=%s AND joined_after<%s""", (group, card[0] or key)):
                        members[person] = "chat"
                else:
                    from . import org_agent_chat
                    if org_agent_chat.native(db,group):
                        recipients = db.execute("""SELECT person,joined_after FROM org_people_channels
                            WHERE group_id=%s AND joined_after<%s""", (group,key))
                        for person in _visible_stays(db,now,group,row[1],recipients):
                            members[person] = "chat"
                    else:
                        rooms.add(group)
        for group in rooms:
            for person, in db.execute("SELECT person FROM org_people_channels WHERE group_id=%s", (group,)):
                members[person] = "chat"
    sharing = org_shared_work.access(db)
    chat = _chat_targets(db,now,changes["chat_log"],sharing) if scoped else None
    audience = _coord_targets(db) if changes["coord_audience"] else ()
    service_rows = _service_results(db,changes["service_requests"]) if sharing["enabled"] else ()
    entries = changes["peer_entries"] | changes["peer_task_events"] | changes["peer_claims"]
    board = _board(db,entries) if scoped and entries and sharing["enabled"] else ()
    # Callback candidates only bound the placement seek. Broadcasts and
    # unrelated producers retain the original full-placement projection.
    candidates = (tuple(dict.fromkeys((*chat,*audience,*board,*(row["actor"] for row in service_rows))))
                  if chat is not None and audience is not None and board is not None else None)
    placed = _placed(db,actors=candidates) if candidates is not None else _placed(db)
    if not placed:
        return owner, members

    def add(actor, area="work"):
        if actor in placed:
            members[actor] = area if members.get(actor, area)==area else "all"

    # Conversation hints are transport, not approval to execute work.
    if sharing["explicit"] or sharing["enabled"]:
        if chat is None:
            for key in changes["chat_log"]:
                for actor in _chat(db, now, key):
                    add(actor, "chat")
        else:
            for actor in chat:
                add(actor, "chat")
        if changes["group_actions"]:
            for actor in _group_state(db,now,changes["group_actions"],placed):
                add(actor,"chat")
        if changes["coord_audience"]:
            from . import org_coord_events
            # The final audience journal narrows only coordination hints, not
            # the other current recipients of a mixed Work transaction.
            current = placed if audience is None else {actor:placed[actor] for actor in audience if actor in placed}
            for event in changes["coord_audience"]:
                for actor in org_coord_events.recipients(db,now,event,current):
                    add(actor,"chat")
    if chat_only:
        return owner, members
    if not sharing["enabled"]:
        # Explicitly placed colleagues can still converse while shared work
        # is paused. Refresh the same current contact directory without
        # scheduling a work-capable turn or authorizing any new operation.
        if sharing["explicit"] and changes["members"]:
            arrivals = _arrival_rows(db, changes["arrivals"])
            for actor in _contact_changes(db,changes["members"],placed,arrivals):
                add(actor,"chat")
        return owner, members

    if "shared_work" in changes:
        return owner, {**members, **dict.fromkeys(placed, "all")}
    arrivals = _arrival_rows(db, changes["arrivals"])
    applicants = [row["member"] for row in arrivals.values()
                  if row["state"] in ("submitted", "placed", "left", "declined")]
    if applicants or changes["members"] or "staffing" in changes["control"]:
        add(org_roster.coordinator(db))
    for actor in applicants:
        add(actor)
    if changes["members"]:
        for actor in _reporting_changes(db,changes["members"],placed):
            add(actor)
        for actor in _contact_changes(db,changes["members"],placed,arrivals):
            add(actor)
    for actor in changes["peer_limits"]:
        add(actor)
    for actor in _permission_changes(db,now,changes,placed):
        add(actor)
    if changes["peer_host_jobs"]:
        from . import org_peer_hosts, org_store as store
        for key in changes["peer_host_jobs"]:
            job=db.execute("""SELECT id,provider,host,applicant,actor,permission,operation,method,state,outcome
                FROM org_peer_host_jobs WHERE id=%s""", (key,)).fetchone()
            if not job:
                continue
            if job["state"]=="queued":
                for member, arrival in placed.items():
                    if arrival==job["provider"]:
                        add(member)
            elif placed.get(job["actor"])==job["applicant"]:
                # A checked effect may settle after revocation. Its audit
                # survives, but only the exact current requester can read it.
                try:
                    org_peer_hosts._requester(db,now,org_peer_hosts._authorized(db,now,job["host"]),job)
                except store.Conflict:
                    continue
                add(job["actor"])
    if service_rows:
        # A service receipt can retain its audit metadata after a role move.
        # Unlike dispatched host content, reading that state only requires
        # the current service category token, not the original seat binding.
        from . import org_coord_events, org_peer_services
        actors = {row["actor"] for row in service_rows} & placed.keys()
        if actors:
            lineage = org_roster.active_lineages(db,actors)
            scope = org_peer_access.Scope(db,now,None,owner=True,_lineage=lineage.values())
            current = org_coord_events.placements(db,actors,scope)
            for row in service_rows:
                actor = row["actor"]
                if (actor in current and placed[actor]==current[actor]["id"]
                        and org_peer_services.binding(scope,row["deployment"],actor=actor)):
                    add(actor)
    if entries:
        if not scoped:
            board = _board(db,entries)
        for actor in placed if board is None else board:
            add(actor)
    return owner, members
