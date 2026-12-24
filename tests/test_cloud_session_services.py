"""Historical managed-service wire parser is bounded; no central dispatcher."""
from types import SimpleNamespace as NS
from unittest import TestCase
from studio import cloud_session_services as services


class ServiceContract(TestCase):
    def remote(self,helpers=1):
        return NS(id="session_1",agent=NS(id="parent_1",tools=[NS(**services.schema())],
            multi_agent=NS(enabled=bool(helpers),max_concurrent_subagents=helpers)))

    def action(self,**changes):
        return NS(arguments=dict(dict(action="preview",connection="sample",operation="check",arguments='{"id":"public"}'),**changes))

    def test_only_exact_parent_private_signature_is_accepted(self):
        remote=self.remote()
        result=services.arguments(remote,1,self.action())
        self.assertEqual((result.session,result.parent,result.connection,result.operation),
                         ("session_1","parent_1","sample","check"))
        for attr in ("subagent_id","caller"):
            action=self.action()
            setattr(action,attr,"child")
            with self.assertRaises(ValueError):
                services.arguments(remote,1,action)
        for helpers in (0,2):
            with self.assertRaises(ValueError):
                services.arguments(remote,helpers,self.action())
        remote.agent.tools=[]
        with self.assertRaises(ValueError):
            services.arguments(remote,1,self.action())

    def test_reject_raw_http_extra_fields_and_overlength(self):
        for fields in (dict(action="post"),dict(url="https://example.invalid"),dict(key="secret"),
                       dict(connection="x"*33),dict(operation="x"*241),dict(arguments="x"*4097)):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                services.arguments(self.remote(),1,self.action(**fields))
