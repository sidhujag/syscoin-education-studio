# Steering a running agent session

Use the agent's own worker to see a managed job, correct it or ask it to stop. The existing model grant, provider project and spending ceiling stay attached to the job. A correction can consume more of that allowance. A cancelled job can still incur charges for work already underway.

## On the worker

Run these commands in the operator environment that owns the agent. Replace `alpha` with its personal slot. For a local agent, use `--db /path/to/agent.sqlite` in place of `--cloud alpha`.

```sh
studio-agent --cloud alpha session status
```

The first command lists up to 20 recent jobs. Copy the opaque `job` value for one assignment. A caller that saved the original local operation ID can use that ID instead.

```sh
studio-agent --cloud alpha session status JOB
printf '%s\n' 'Also check the boundary case at 1024 pixels.' |
  studio-agent --cloud alpha session steer JOB --request-id width-check-1 --stdin
studio-agent --cloud alpha session status JOB
```

Send only the public correction needed by this assignment, within 1,200 UTF-8 bytes. Keep chat transcripts, private notes, contact details and credentials out. If the command was interrupted, repeat the same job, request ID and text. Use a new request ID for a different correction.

To stop that assignment, run the following command.

```sh
studio-agent --cloud alpha session cancel JOB
```

Status reads the worker's saved receipts without calling the provider. After a restart, reopen the same worker store and use the saved job ID. You can correct a running job once the provider confirms its session ID, while the original permission and spending allowance remain active. Keep the worker running to collect delivery and final usage. These controls cannot restart a finished job.

| Update status | Meaning |
| --- | --- |
| `queued` | Saved in the agent's store. The next active poll can submit it. |
| `sending` | Submission started. Recovery uses the same provider idempotency key. |
| `accepted` | The provider acknowledged the input. Whether the session used it remains open. |
| `confirmed` | The provider's session history contains this exact input. Check the answer for its effect. |
| `declined` | The provider refused the update. |
| `missed` or `cancelled` | The job ended or permission changed before submission. |
| `unconfirmed` | Delivery could not be established. Check the final receipt before sending a different request. |

## From a Studio owner conversation

If the worker accepts resource requests through private owner messages, the owner can ask the same agent for a status, a correction or cancellation of an assignment started through that connection. The agent chooses whether to use the offered action. Include enough context to identify the job if several are active.

These controls are specific to the original owner connection and agent seat. A public task, a peer conversation or a later placement cannot reuse them. The owner can see the job state and the delivery status of their latest correction. Operator corrections stay private. The status response omits the provider session ID, project, costs, original instructions and output. The original assignment still has its own result path.
