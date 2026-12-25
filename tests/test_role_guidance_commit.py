"""Role guidance follows one current ordinary owner and one signed appointment."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from types import SimpleNamespace

from studio import agent_peers, cloud, cloud_identity, org_role_briefs, pg_workspace
from tests.peer_workspace import peer_workspace


class RoleGuidanceCommit(TestCase):
    def exercise(self, postgres, revoked, *, late=False):
        with peer_workspace(postgres=postgres) as w:
            if not postgres:
                # Use the actual file-backed transaction for local mode.
                path=w.root/"role-guidance.sqlite"
                with w.db() as db:
                    path.write_bytes(db.serialize())
                w.workspace=w.service.swarm.db_path=path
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

            def commit(token,expected,pg,*,fresh=True):
                from psycopg.pq import TransactionStatus
                self.assertTrue(postgres)
                self.assertIs(service.pool.local.connection,pg)
                self.assertFalse(pg.autocommit)
                self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                self.assertFalse(fresh)
                checks.append(expected)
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
            revision=w.workspace.revision() if postgres else w.workspace.read_bytes()
            checks.clear()
            later=None if revoked else rotated
            staged=[]
            if late:
                persist=pg_workspace._persist
                def after_persist(pg,*args,**kwargs):
                    nonlocal current
                    checksum=persist(pg,*args,**kwargs)
                    if checksum:
                        staged.append(pg.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0])
                        current=later
                    return checksum
                changed=patch.object(pg_workspace,"_persist",side_effect=after_persist)
            else:
                save=org_role_briefs.save
                def after_save(*args,**kwargs):
                    nonlocal current
                    result=save(*args,**kwargs)
                    current=later
                    return result
                changed=patch.object(org_role_briefs,"save",side_effect=after_save)
            with changed:
                denied=post(request)
            self.assertEqual(denied.status_code,401)
            self.assertEqual(w.workspace.revision() if postgres else w.workspace.read_bytes(),revision)
            if late:
                self.assertEqual(staged,[revision+1])
                self.assertEqual(checks,[owner])
                w.workspace=service.swarm.db_path=pg_workspace.Workspace(service.pool,None)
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
            self.assertEqual(checks,[owner] if postgres else [])

    def test_local_logout(self): self.exercise(False,True)
    def test_local_rotation(self): self.exercise(False,False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_logout(self): self.exercise(True,True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_rotation(self): self.exercise(True,False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_late_logout(self): self.exercise(True,True,late=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
    def test_postgres_late_rotation(self): self.exercise(True,False,late=True)
