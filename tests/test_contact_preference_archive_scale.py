"""Current signed contact preferences seek exact identities, not retired pairs."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_store
from studio.agent_store import digest
from studio.pg_org import Database
from tests.borrowed_fixture import setup_fixture
from tests.independent_fixtures import place
from tests import test_native_contact_scale as fixture
from tests.native_pg_metrics import plan_blocks

OLD="sender IN (SELECT value FROM jsonb_array_elements_text(%s::jsonb))"
NEW="sender=ANY(%s::text[])"


def nodes(plan):
    out=[]
    if plan.get("Relation Name")=="org_contact_preferences":
        out.append(dict(node=plan.get("Node Type"),index=plan.get("Index Name"),
                        rows=plan.get("Actual Rows"),loops=plan.get("Actual Loops"),
                        rejected=plan.get("Rows Removed by Filter",0),blocks=plan_blocks(plan)))
    for child in plan.get("Plans",[]):
        out.extend(nodes(child))
    return out


class ContactPreferenceArchiveScale(TestCase):
    def test_exact_signed_current_dictionary_with_retired_preference_pairs(self):
        f=setup_fixture(self,fixture.ContactScale())
        p=f.p
        lead,actor,other=[f.submit(name) for name in ("Build lead","Build peer","Outside peer")]
        def chart(packet):
            refs={r["name"]:r["application"] for r in packet["applications"]}
            return dict(placements=[
                place(refs["Build lead"],sector="engineering",rank="manager",role="Build manager"),
                place(refs["Build peer"],refs["Build lead"],"engineering",role="Build investigator"),
                place(refs["Outside peer"],role="Independent reader")])
        self.assertEqual(p.call(p.decision("preference-chart",chart))["placed"],3)
        actor_id,lead_id,other_id=(client.status()["member"] for client in (actor,lead,other))
        contact,=actor.chat.contacts(query="Outside peer")["items"]
        self.assertEqual(contact["id"],other_id)
        event=other.post(actor_id,"Current exact earlier contact message.",operation="before-mute")["result"]["event"]
        self.assertEqual(actor.chat.preference(contact,"muted",operation="mute-current"),
                         dict(member=other_id,preference="muted"))
        original=Database.execute
        calls=(
            ("search",lambda:actor.chat.contacts(query="Outside peer")),
            ("exact",lambda:actor.chat.contacts(ids=[other_id])),
            ("directory",lambda:actor.chat.contacts()),
            ("other_actor",lambda:lead.chat.contacts(query="Outside peer")),
        )
        def inspect(label,*,original_query=False,bounded=False):
            values,report={},{}
            for name,call in calls:
                plans,states=[],[]
                def observe(db,query,params=None):
                    if isinstance(query,str) and "FROM org_contact_preferences WHERE recipient=%s AND "+NEW in query:
                        self.assertIsInstance(params[1],list)
                        if original_query:
                            query=query.replace(NEW,OLD)
                            params=(params[0],org_store.compact(params[1]))
                        plan=original(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
                        rows=original(db,query,params).fetchall()
                        states.extend(tuple(row) for row in rows)
                        plans.append(dict(blocks=plan_blocks(plan),nodes=nodes(plan)))
                        return rows
                    return original(db,query,params)
                with patch.object(Database,"execute",observe):
                    result=call()
                self.assertTrue(plans,(label,name))
                if bounded:
                    self.assertLessEqual(sum(item["blocks"] for item in plans),32,(name,plans))
                values[name]=result,sorted(states)
                report[name]=plans
            print("CONTACT_PREFERENCE_ARCHIVE",label,json.dumps(report,sort_keys=True),flush=True)
            return values,{name:sum(item["blocks"] for item in plans) for name,plans in report.items()}
        expected,_=inspect("small_current",bounded=True)
        self.assertEqual(inspect("small_original",original_query=True)[0],expected)
        self.assertEqual(expected["search"][0]["items"][0]["preference"],"muted")
        self.assertEqual(expected["search"][1][0][1:],("muted",event))
        self.assertEqual(expected["other_actor"][1],[])
        with p.db() as db:
            ids=dict(db.execute("SELECT member,identity FROM org_arrivals WHERE member=ANY(%s::text[]) AND state='placed'",
                                ([actor_id,lead_id,other_id],)))
            # Each current recipient retains 6k historical contact preferences;
            # none of those old identities is currently placed or discoverable.
            # Existing preference table intentionally has no FK to old arrivals.
            db.executemany("""INSERT INTO org_contact_preferences(recipient,sender,mode,quiet_through)
                VALUES(%s,%s,%s,%s)""",
                ((ids[actor_id if i%2==0 else lead_id],digest(["former-contact",i]),
                  ("muted","blocked","normal")[i%3],event) for i in range(12000)))
            db.execute("ANALYZE org_contact_preferences")
        native,blocks=inspect("large_current",bounded=True)
        old,old_blocks=inspect("large_original",original_query=True)
        self.assertEqual(native,expected)
        self.assertEqual(old,expected)
        for name in blocks:
            self.assertGreater(old_blocks[name],4*blocks[name],(name,old_blocks,blocks))
        # A genuine current preference change is still on this exact pair,
        # retaining its quiet-through boundary rather than reviving old wakes.
        self.assertEqual(actor.chat.preference(contact,"normal",operation="unmute-current"),
                         dict(member=other_id,preference="normal"))
        changed,_=inspect("normal_current",bounded=True)
        self.assertEqual(inspect("normal_original",original_query=True)[0],changed)
        self.assertNotIn("preference",changed["search"][0]["items"][0])
        self.assertEqual(changed["search"][1][0][1:],("normal",event))
