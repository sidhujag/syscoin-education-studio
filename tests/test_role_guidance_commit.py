"""Role guidance follows one current ordinary owner and one signed appointment."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from types import SimpleNamespace

from studio import agent_peers, cloud, cloud_identity, org_role_briefs
from tests.peer_workspace import peer_workspace
from tests.native_pg_fixture import reopen_workspace


class RoleGuidanceCommit(TestCase):
    def exercise(self, postgres, revoked, *, late=False):
        with peer_workspace() as w:
            if not postgres:
                previous=w.workspace
                w.workspace=w.service.swarm.db_path=reopen_workspace(self,previous)
                w.service.pool=w.workspace.pool
                previous.pool.close()
            service=w.service
            target=w.members[0]
            # A normal current owner need not recently confirm this guidance.
            # Model only the ordinary session predicate, with no auth records.
            owner=cloud_identity.Principal("owner@example.invalid","owner",w.now+3600,w.now-1)
            rotated=cloud_identity.Principal(owner.email,"owner",w.now+7200,owner.fresh_until)
            viewer=cloud_identity.Principal("viewer@example.invalid","viewer",w.now+3600,w.now-1)
            current=owner
            checks=[]
            def validate(token, fresh=False):
                self.assertFalse(fresh)
                return current if token=="owner" else viewer

            late_change=None
            def commit(token,expected,pg,*,fresh=True):
                nonlocal current
                from psycopg.pq import TransactionStatus
                self.assertIs(service.pool.local.connection,pg)
                self.assertFalse(pg.autocommit)
                self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                self.assertFalse(fresh)
                checks.append(expected)
                if late_change is not None:
                    # The actual role row has been written and its inner
                    # savepoint released; owner confirmation still precedes
                    # the outer database commit. Revision publishes only
                    # on outer commit, so read the exact staged role here.
                    staged.append(pg.execute("SELECT revision,body FROM org_role_briefs WHERE actor=%s",(target,)).fetchone())
                    current=late_change[0]
                return token=="owner" and current==expected

            service.identity=SimpleNamespace(validate=validate,confirm_owner_commit=commit)

            def profile():
                with w.db() as db:
                    return org_role_briefs.profile(db,target)

            def post(request,token="owner"):
                return cloud.Service._authorized(service,"role-brief",request,token,"")

            def signed():
                current_agent=agent_peers.Client(w.reopen(0),w.transport)
                return current_agent.sync().get("role_brief")

            request=dict(profile(),text="Check ordinary release notes.")
            self.assertEqual(post(request,"viewer").status_code,403)
            self.assertEqual(post(request).status_code,200)
            self.assertEqual(signed(),request["text"])
            prior=profile()
            request=dict(prior,text="Review the current examples.")
            revision=w.workspace.revision()
            checks.clear()
            later=None if revoked else rotated
            staged=[]
            if late:
                late_change=(later,)
                denied=post(request)
                late_change=None
            else:
                save=org_role_briefs.save
                def after_save(*args,**kwargs):
                    nonlocal current
                    result=save(*args,**kwargs)
                    current=later
                    return result
                with patch.object(org_role_briefs,"save",side_effect=after_save):
                    denied=post(request)
            self.assertEqual(denied.status_code,401)
            self.assertEqual(w.workspace.revision(),revision)
            if late:
                self.assertEqual(staged,[(prior["revision"]+1,request["text"])])
                self.assertEqual(checks,[owner])
                previous=w.workspace
                w.workspace=service.swarm.db_path=reopen_workspace(self,previous)
                service.pool=w.workspace.pool
                previous.pool.close()
            else:
                self.assertEqual(checks,[])
            self.assertEqual(profile(),prior)
            self.assertEqual(signed(),prior["text"])
            # Only an explicit ordinary authorized save may change the
            # original revision. No fresh confirmation or new model is needed.
            current=owner
            checks.clear()
            self.assertEqual(post(request).status_code,200)
            self.assertEqual(profile(),dict(request,revision=prior["revision"]+1))
            self.assertEqual(signed(),request["text"])
            self.assertEqual(checks,[owner])

    def test_cold_native_logout(self): self.exercise(False,True)
    def test_cold_native_rotation(self): self.exercise(False,False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_logout(self): self.exercise(True,True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_rotation(self): self.exercise(True,False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_late_logout(self): self.exercise(True,True,late=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_late_rotation(self): self.exercise(True,False,late=True)
