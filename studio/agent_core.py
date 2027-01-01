"""One resumable turn loop. A driver owns the transaction, policy and provider.

Every non-terminal step has a distinct durable key. Keep receipts live until
the checkpoint transaction has charged that step and reserved its successor.
An adapter can stop at *any* such boundary, including before invoking a tool.
"""
from dataclasses import dataclass


# A worker yields at this boundary without renewing the goal or its funding.
POLL_STEPS = 16


@dataclass(frozen=True, slots=True)
class Step:
    key: str | int
    kind: str = "model"
    action: object = None
    observation: object = None


@dataclass(frozen=True, slots=True)
class Finished:
    """An explicitly selected terminal operation whose receipt is committed."""
    value: object


class Turn:
    """The caller can inspect key, usage and continued even on interruption."""

    def __init__(self, first):
        self.step = first
        self.usage = None
        self.continued = first.action is not None

    @property
    def key(self):
        return self.step.key

    def run(self, driver, *, limit=None):
        """Run a primary request, optional operations and the continuation.

        A helper or tool observation is data for the originating request. It
        cannot replace the primary reply or gain permission from its output.
        finish() validates the final answer. advance() must fence the original
        identity, persist a checkpoint and return the new Step atomically.
        A driver may explicitly finish a verified terminal tool receipt.
        """
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("Choose a positive number of steps.")
        seen = set()
        while True:
            step = self.step
            seen.add(step.key)
            if step.kind == "model":
                result, self.usage = driver.infer(step)
                action = driver.operation(step, result)
                if action is None:
                    return driver.finish(step, result, self.usage)
                observation = None
            elif step.kind in ("helper", "tool") and step.action is not None:
                action = step.action
                observation, self.usage = driver.observe(step)
            else:
                raise ValueError("Unknown agent checkpoint.")
            self.continued = True
            following = driver.advance(step, action, self.usage, observation)
            if isinstance(following, Finished) and step.kind == "tool":
                return following.value
            if not isinstance(following, Step) or following.key in seen:
                raise ValueError("A continuation must reserve a fresh step.")
            self.step, self.usage = following, None
            if limit is not None and len(seen) == limit:
                return driver.pending(following)
