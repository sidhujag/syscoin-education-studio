"""Adapter for an existing reserved Studio pod. No scheduler or credential changes."""
from dataclasses import dataclass

from . import cloud_provider, cloud_tools
from .agent_core import Step


@dataclass(slots=True)
class Hosted:
    pod: object
    before_send: object
    checkpoint: object
    context: dict
    schema: dict
    instructions: str
    effort: str
    images: object
    recording: object
    routes: object
    lookup: bool
    exchange: bool = False
    another_batch: bool = False

    def infer(self, step):
        options = dict(output_tokens=3400, timeout=230, effort=self.effort,
                       before_send=self.before_send)
        request = self.pod.request(step.key)
        if self.exchange:
            return request("organization_turn", self.pod.model, self.context, self.schema, self.instructions,
                           output_tokens=900, timeout=230, effort=self.effort, before_send=self.before_send)
        if self.images:
            options["images"] = self.images
        if self.routes:
            options["routes"] = self.routes
        if step.action is None:
            if self.recording:
                options["recording"] = self.recording
            if self.lookup:
                options.update(lookup=True, infer=True)
        else:
            options["continuation"] = (step.action, step.observation)
        return request("organization_turn", self.pod.model,
                self.context, self.schema, self.instructions, **options)

    def operation(self, step, result):
        if not self.exchange and self.lookup and isinstance(result, (cloud_tools.Search, cloud_tools.SkillCalls, cloud_tools.Inference)):
            return result

    def observe(self, step):
        return self.pod.request(step.key).infer(step.action, **step.observation,
                before_send=lambda: self.before_send(step.observation["model"]))

    def advance(self, step, action, usage, observation):
        self.another_batch = isinstance(action, cloud_tools.SkillCalls) and action.another_batch
        key, evidence = self.checkpoint(step.key, action, usage, observation)
        child = isinstance(action, cloud_tools.Inference) and step.kind != "helper"
        return Step(key, "helper" if child else "model", action, evidence)

    def finish(self, step, result, usage):
        if not cloud_provider.matches_reply(result, self.schema):
            if self.exchange:
                raise ValueError("The exchange response was incomplete.")
            raise ValueError("The turn did not match the member's role.")
        return result
