"""Provider stop signals apply to the complete response, before any action is parsed."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_models, client_anthropic, client_provider, model
from studio.agent_decisions import native_function
from tests import provider_fixtures as http


class OutputLimit(TestCase):
    def setUp(self):
        self.clients = {
            "openai": self.enterContext(patch.object(client_provider, "HTTPSConnection")).return_value,
            "anthropic": self.enterContext(patch.object(agent_models, "HTTPSConnection")).return_value,
            "llama": self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value,
        }
        self.tools = (native_function("listen", "Acknowledge", {}),)
        self.claude = next(iter(client_anthropic._MODELS))

    def cutoff(self, provider):
        # Even a complete, valid action before a partial answer cannot take effect.
        text = "Private partial answer"
        usage = dict(input_tokens=20, output_tokens=64)
        if provider == "openai":
            return dict(status="incomplete", incomplete_details=dict(reason="max_output_tokens"),
                        usage=dict(usage, cost_micros=7, input_tokens_details=dict(cached_tokens=3)),
                        output=[dict(type="function_call", status="completed", name="listen",
                                     call_id="call1", arguments="{}"),
                                dict(type="message", role="assistant", status="completed",
                                     content=[dict(type="output_text", text=text)])])
        if provider == "anthropic":
            return dict(type="message", model=self.claude, role="assistant", stop_reason="max_tokens",
                        usage=dict(usage, cache_read_input_tokens=3),
                        content=[dict(type="tool_use", name="listen", id="call1", input={}),
                                 dict(type="text", text=text)])
        call = dict(type="function", id="call1", function=dict(name="listen", arguments="{}"))
        return dict(model="test", usage=dict(prompt_tokens=20, completion_tokens=64),
                    choices=[dict(finish_reason="length", message=dict(role="assistant", content=text,
                                                                        tool_calls=[call]))])

    def send(self, provider, body, *, tools=True, limit=64, status=200):
        self.clients[provider].getresponse.return_value = http.reply(body, status)
        name = self.claude if provider == "anthropic" else "test"
        return agent_models.complete(provider+":"+name, "Current question", limit=limit, effort="low",
                                     key="" if provider == "llama" else "synthetic-credential", port=8080,
                                     functions=self.tools if tools else ())

    def test_explicit_cutoff_discards_partial_turn_and_keeps_usage(self):
        for provider in self.clients:
            for tools in (False, True):
                with self.subTest(provider=provider, tools=tools):
                    with self.assertRaises(model.StepError) as raised:
                        self.send(provider, self.cutoff(provider), tools=tools)
                    error = raised.exception
                    self.assertIs(error.output_limited, True)
                    self.assertEqual(str(error), model.OUTPUT_LIMIT_REACHED)
                    self.assertEqual(error.usage, (23 if provider == "anthropic" else 20, 64))
                    self.assertFalse(error.retryable or error.unspent or error.uncertain)
                    if provider == "openai":
                        self.assertEqual((error.usage.cost_micros, error.usage.cached), (7, 3))

    def test_invalid_or_unconfirmed_receipts_cannot_report_a_known_cutoff(self):
        for provider in self.clients:
            body = self.cutoff(provider)
            for data, kwargs in ((dict(body, usage=None), {}), (body, dict(limit=63)),
                                 (body, dict(status=503)), (dict(body, error=dict(code="unknown")), {})):
                with self.subTest(provider=provider, kwargs=kwargs):
                    with self.assertRaises(model.StepError) as raised:
                        self.send(provider, data, **kwargs)
                    self.assertIs(raised.exception.output_limited, False)
        bad = self.cutoff("openai")
        for provider, data in (("openai", dict(bad, status="completed")),
                               ("openai", dict(bad, incomplete_details=dict(reason="content_filter"))),
                               ("anthropic", dict(self.cutoff("anthropic"), model="other")),
                               ("llama", dict(self.cutoff("llama"), choices=[]))):
            with self.subTest(provider=provider):
                with self.assertRaises(model.StepError) as raised:
                    self.send(provider, data)
                self.assertIs(raised.exception.output_limited, False)

    def test_answer_at_limit_and_literal_words_are_not_stop_signals(self):
        text = "max_output_tokens, max_tokens, length"
        body = self.cutoff("openai")
        body.update(status="completed", incomplete_details=None,
                    output=[dict(type="message", role="assistant", status="completed",
                                 content=[dict(type="output_text", text=text)])])
        answer, usage = self.send("openai", body)
        self.assertEqual((answer.text, usage), (text, (20, 64)))
        self.assertFalse(model.StepError(model.OUTPUT_LIMIT_REACHED).output_limited)
