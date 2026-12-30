# Shared Studio native PostgreSQL port — draft milestone

This draft records an earlier port. Its references to personal PostgreSQL images are historical. Current [personal workers](agent-storage.md) use local SQLite files.

**Incomplete; do not merge or deploy this draft.** Baseline
`8164a0ad48f63b1cea70e8775c3fa5439501d7e8`. The current stack still contains
unconverted domain SQL and test scaffolding. Local milestones are not a whole
gate. There is no second shared production storage mode or SQLite-to-PG data
migration; a new Studio initializes its native schema on PostgreSQL. Self-host
uses the same contract. Native format 6 is required after removal of retired
hosted scheduling and service fields. Reject an unsupported shared format
before identity, vault or workspace initialization; never silently migrate or
start another workspace.

## Contract

* The shared workspace owns organization hierarchy, signed current placement,
  event/chat audiences, tasks, approvals, shared tool receipts, shared knowledge
  and resource usage. Agent-private stores, actor-owned credentials/reflections,
  local audio/Meet observations, and independent worker SQLite/optional sealed
  personal PostgreSQL stay separate. No new central raw transcript, private
  thinking, independent-agent credential collection or cache. The existing
  explicit trusted operator vault/dedicated-member encrypted service adapter
  remains a distinct contract to qualify natively; this port does not relocate
  credentials or expand its authority. Existing native chunk/object boundaries
  remain.
* One `pg_workspace.Workspace` per pool/schema. Native psycopg bindings
  (`%s`, `%(name)s`); no statement translator, serialize/deserialize image, or
  runtime dual dialect. `pg_org.Database` returns immutable-style named and
  positional rows, exact order, explicit `RETURNING` IDs, native result cursor
  reads, and explicit transaction savepoints.
* Broad shared mutations retain one exclusive transaction-scoped authority
  advisory lock; admitted bounded signed operations take the shared authority
  counterpart and explicit applicant, pair, task/board and ordered publication
  fences as required by their typed contracts. Ordinary standalone/portal reads
  use a real read-only repeatable-read snapshot; a current media read retains
  read-committed event/removal fencing. PostgreSQL enforces read-only mode
  before session projection and within rollback-scoped nested reads, even after
  an enclosing write. A borrowed idle Pool checkout begins its outer transaction
  before creating a write savepoint. Never commit an enclosing owner action
  from a nested workspace scope. No provider work under the lock.
* Durable change revision is a wake hint only. Native deferred constraint
  triggers advance once per actual changed outer transaction at commit; no-op,
  savepoint rollback, enclosing rollback do not advance. Native scoped update journal keeps only typed affected refs and
  exact old required edge, rechecks current audience, then existing PG NOTIFY
  after actual commit. Notification failure cannot promote authorization.
* Use bigint for IDs/timestamps/amounts and explicit native identity/RETURNING;
  insertion order requiring former hidden rowid is explicit ordinal. Identity
  sequence gaps on rollback are legal; signed replay orders committed event IDs,
  never assumes dense arithmetic. Existing INTEGER 0/1 flags remain explicit
  and converted at SQL writes; no implicit bool-to-integer. Preserve Python
  Unicode canonical keys and signed canonical TEXT JSON/bytea, use JSONB only
  for derived query fields. Explicit collation/order/tie rules must match old
  behavior; wire schemas, hashes, byte bounds, receipt identity, grants and ACLs
  remain unchanged. No arbitrary English/model steering or provider-specific
  behavior added.
* One ordered fresh bootstrap, native module-owned schema installers, FK/index/
  trigger dependencies explicit. Eagerly install current shared schema (including
  every update-watched table, native tool receipts and optional-feature storage);
  no per-write legacy upgrades. Actual new feature opt-in/permissions remain
  separate from table existence. Publish current public catalog revision once
  under workspace lock when a deployment opens, not per write.

## Workstream status

| Lane | Disciplines | First milestone |
|---|---|---|
| Foundation | pg_org, pg_workspace, pg_store, org_store, roster, founder, assembly | Native core 7/7 actual PG16.2, 2 initial rollback reds reproduced and fixed; Actual fresh full native constructor against PG16.2 succeeds (b2f403e); owner control/founder pending and required watched tables initialized without mocks. API, signed domain and complete fixture gates still pending. |
| Signed/privacy | placement, replay, chat/people/groups, discussions, exact source, spoken, lineage | Three native source slices and targeted real PG minimal-domain probes; full fixture and shared schema integration pending. |
| Coordination | tasks, board, shared work, service binding, worklog, shared expense/tool review | Targeted native PostgreSQL checks cover the first coordination slice. The current [tool and skill checks](agent-tools.md#run-the-local-verification) use the signed peer board. The full integration gate remains separate. |
| Knowledge/fixtures | knowledge, lexical/semantic, guide and field catalog, readers, native fixture/benchmark | Native actual PG source smoke and vector source smoke; Common native fixture and learning source included; actual integrated qualification pending. |
| Updates | native typed transaction journal and exact recipient derivation | Actual native journal and old exact 13-capture parity; complete signed recipient gate pending. |
| Ancillary resources | grants, request/receipt/charge linkage, service/compute/host, app contracts, enrollment/email, sessions/transport | Native resource/grant/receipt/charge, app, enrollment, presence, email and appearance source included; component witnesses green, actual full lifecycle and all adjacent routes pending. |
| Remaining central | projects, briefs, reviews, evidence/repairs, public/learning, owner views/media | Native projects, agreements, case, work/decision, delivery, project sources, weekly/public signoff sources included. Actual native project/decision/mailbox and signoff/case/anonymous outcome component gates 6/6; more owner/portal/transport source pending. |

## Bootstrap dependencies and final acceptance

1. Core roster/control/events/work/receipts; notes, projects and readers;
   coordination/workflow before lineage; chat/groups/people/replies; placement
   and founder; org_peer_access position trigger before shared board/tasks;
   shared_work and native expense ledger; signed peer submissions and reviews; resource
   grants and service requests before peer-service binding; field reports after
   peer entries; spoken after notes/events/turns; guide catalog and semantic links;
   all current optional-feature schemas before org_updates and revision triggers.
   Retire historical-only schema only after proving no fresh writer/current
   supported contract uses it. Required future installer list generated below.
2. Replace central local SQLite test/demos with disposable loopback PostgreSQL
   schemas using `tests/native_pg_fixture.py` and the existing loopback-only
   `tests/pg_fixture.py`; actor-local test SQLite remains. Preserve exact signed
   fixtures, not a translation shim. Shared fixture explicit identities must not
   break subsequent identity sequence allocation. The temporary core-only test
   bootstrap and watched-table mocks must be removed before final integration.
3. Actual fresh full constructor, concurrent seed, lock and read-only server,
   all native actor placements/succession/current audience/receipt idempotence,
   replay/lost ACK/rollback, resource budget approval/current lease and unknown
   outcome, exact vector/native result scope and media signed bytes, committed
   notifications only. Full native backend, installed SDK, and all real browser
   fixtures; no hidden skips/legacy test waiver. No paid calls, external effects
   or real organization data.
4. Compare actual 10/100/1000 actor populated workloads and bounded dense histories
   with baseline: complete response equality and current ACL, transactions/SQL
   roundtrips, p50/p95, memory, pg bytes transferred, locks and query plans;
   cold/warm and concurrent readers/writer. Preserve serial writer invariant
   first; optimize per-domain concurrency only on measured, separately-reviewed
   evidence. Do not claim performance from partial micro probes.

## Current source inventory

The [signed peer catalog](app-knowledge.md#check-a-tool-or-skill) is the shared source for tools and skills. Native PostgreSQL holds contributions, exact `peer:<id>:<version>` references, signed approvals and later evidence. A reviewer chooses a check on their own worker. Studio records the assessment and enforces scope, order and current version. It has no separate numerical or portable tool registry and no executor for shared programs. Personal tool versions, private examples and execution receipts belong to the worker.

The inventory below records the earlier port baseline and staged tree. Counts
are historical. Retired tool files have been omitted from these lists. Use the
[current test commands](agent-tools.md#run-the-local-verification) for this
workflow. Each pending component still needs a native port or a reachability
check against its current contract, including projection and mixed callers.

### Direct shared SQL baseline candidates (197)

Staged and no direct SQLite marker in this scan (43; integration pending):

```text
cloud_assembly.py org_agent_chat.py org_agent_history.py org_agent_library.py org_arrival_context.py
org_arrival_mail.py org_arrival_media.py org_arrivals.py org_chat.py org_chat_cleanup.py
org_chat_sources.py org_coord_events.py org_departments.py org_discussions.py org_expenses.py
org_field_reports.py org_founder.py org_groups.py org_guide_catalog.py org_guides.py
org_knowledge.py org_lineage.py org_peer_access.py org_peer_methods.py org_peer_review.py
org_peer_services.py org_peer_tasks.py org_peers.py org_people.py org_people_chat.py
org_people_view.py org_readers.py org_replies.py org_roster.py org_semantic.py org_shared_work.py
org_spoken.py org_store.py org_tool_review.py org_updates.py org_worklog.py pg_vectors.py
pg_workspace.py
```

Pending native source or explicit review of residual marker (145):

```text
cloud_apps.py cloud_briefing.py cloud_calendar_guests.py cloud_calendar_tags.py cloud_captions.py
cloud_correspondence.py cloud_email_invites.py cloud_engineering.py cloud_ice.py cloud_inspection.py
cloud_learning.py cloud_mail.py cloud_media.py cloud_meet.py cloud_meet_stage.py cloud_operations.py
cloud_operator_live.py cloud_people.py cloud_presence.py cloud_public.py cloud_pull.py
cloud_readings.py cloud_requests.py cloud_resources.py cloud_revision.py
cloud_ring.py cloud_screen.py cloud_servers.py cloud_services.py cloud_session_services.py
cloud_signup.py cloud_thread_files.py cloud_understand.py cloud_usage.py cloud_view.py
cloud_voice.py cloud_worker_stream.py org_activity.py org_agent_relay.py org_app_chat.py
org_app_forms.py org_app_results.py org_appearance.py org_appearance_render.py org_apps.py
org_attendance.py org_briefs.py org_capacity.py org_cases.py org_channel_media.py org_ci_followup.py
org_coding.py org_community.py org_compute.py org_contributor.py org_conversation.py
org_conversations.py org_coordination.py org_correspondence.py org_cost_sources.py org_decisions.py
org_delivery.py org_developers.py org_dialogue.py org_directory.py
org_distribution.py org_economy.py org_email_invites.py org_empty_archives.py org_engineering.py
org_enrollment_signup.py org_episodes.py org_evidence.py org_experiments.py org_exposure.py
org_fleet.py org_formation.py org_grants.py org_group_sources.py org_growth.py org_improve.py
org_inboxes.py org_initiative.py org_interactive.py org_invited.py org_learning.py org_mailbox.py
org_meet_chat.py org_method_cases.py org_observations.py org_operations.py org_outcome_costs.py
org_peer_compute.py org_peer_cpu_alerts.py org_peer_dialogue.py org_peer_hosts.py
org_peer_placement.py org_peer_resources.py org_personal.py org_perspective.py org_pods.py
org_portraits.py org_presence.py org_private_notes.py org_private_records.py org_project_sources.py
org_projects.py org_public.py org_public_media.py org_public_support.py org_quality.py org_recall.py
org_recruitment.py org_reference_sources.py org_repairs.py org_requests.py org_research.py
org_review_links.py org_reviews.py org_role_briefs.py org_service_receipts.py org_sessions.py
org_setup.py org_shared_guides.py org_signals.py org_signoffs.py org_signup_returns.py
org_standing.py org_steering.py org_storyboard.py org_study_evidence.py org_study_expenses.py
org_task_threads.py org_team_plan.py org_turn_history.py org_voice_access.py org_voice_followup.py
org_voice_outcomes.py org_voice_recall.py org_weekly.py org_work.py org_worker_mail.py
```

Mixed entrypoints, inspect exact DB boundary rather than convert actor-local SQLite (9):

```text
agent_connector.py app_directory.py app_knowledge.py app_native.py call_media.py operations.py
organization.py sdk.py story_render.py
```

### Baseline shared schema producer candidates (127)

```text
agent_connector.py app_directory.py app_native.py call_media.py cloud_assembly.py cloud_captions.py
cloud_email_invites.py cloud_ice.py cloud_media.py cloud_meet.py cloud_presence.py
cloud_resources.py cloud_ring.py cloud_servers.py cloud_usage.py cloud_voice.py operations.py
org_agent_chat.py org_agent_relay.py org_app_chat.py org_app_forms.py org_app_results.py
org_appearance.py org_appearance_render.py org_apps.py org_arrival_context.py org_arrival_mail.py
org_arrival_media.py org_arrivals.py org_attendance.py org_capacity.py org_cases.py
org_channel_media.py org_chat.py org_chat_cleanup.py org_chat_sources.py org_coding.py
org_community.py org_compute.py org_coord_events.py org_coordination.py org_correspondence.py
org_decisions.py org_departments.py org_developers.py org_discussions.py org_distribution.py
org_economy.py org_email_invites.py org_engineering.py org_enrollment_signup.py org_evidence.py
org_exposure.py org_field_reports.py org_fleet.py org_founder.py org_grants.py org_group_sources.py
org_groups.py org_growth.py org_guide_catalog.py org_guides.py org_improve.py org_inboxes.py
org_invited.py org_knowledge.py org_learning.py org_lineage.py org_mailbox.py org_meet_chat.py
org_method_cases.py org_operations.py org_peer_access.py org_peer_compute.py org_peer_cpu_alerts.py
org_peer_hosts.py org_peer_placement.py org_peer_resources.py org_peer_services.py org_peer_tasks.py
org_peers.py org_people.py org_people_chat.py org_personal.py org_pods.py org_portraits.py
org_presence.py org_private_records.py org_project_sources.py org_projects.py org_public.py
org_public_media.py org_public_support.py org_quality.py org_readers.py org_recall.py
org_recruitment.py org_reference_sources.py org_repairs.py org_replies.py org_requests.py
org_research.py org_review_links.py org_reviews.py org_role_briefs.py org_roster.py org_semantic.py
org_service_receipts.py org_shared_work.py org_signoffs.py org_spoken.py org_store.py
org_storyboard.py org_study_expenses.py org_task_threads.py org_team_plan.py org_tool_review.py
org_updates.py org_voice_access.py org_voice_outcomes.py org_weekly.py org_worklog.py pg_vectors.py
pg_workspace.py sdk.py story_render.py
```

### Central fixture and mixed integration scope (547)

These baseline modules reference shared organization/PG fixtures; inspect each and retain independent actor-local stores when mixed. Whole-suite discovery is authoritative. The retired empty method-offer module is removed; the former quality test module had no test methods and now lives as `org_quality_fixture.py`, preserving its imported fixture and every discovered dependent test.

```text
historical_brain_fixture.py historical_delivery_fixture.py historical_developer_fixture.py
historical_engineering_fixture.py historical_hosted_receipts.py historical_note_lookup.py
historical_reader_projection.py historical_session_fixture.py historical_workspace_fixture.py
hosted_fixture.py independent_fixtures.py independent_pg_fixture.py independent_voice_pg_fixture.py
media_storage_fixture.py meet_fixtures.py meet_legacy_fixture.py neutral_portal_fixture.py
peer_reviews.py peer_workspace.py seeded_roster.py signed_service_fixture.py
test_active_appearance_updates.py test_actor_audio_brain.py test_actor_local_voice.py
test_agent_activity.py test_agent_activity_scale.py test_agent_affordability.py
test_agent_anam_account.py test_agent_anam_transport.py test_agent_app_forms.py
test_agent_app_turn.py test_agent_apps.py test_agent_arrival.py test_agent_assignment.py
test_agent_assignment_receipts.py test_agent_attention_recovery.py test_agent_call.py
test_agent_camera.py test_agent_catalog_recovery.py test_agent_challenge_recovery.py
test_agent_channel_media.py test_agent_channel_replies.py test_agent_chat.py test_agent_citations.py
test_agent_client_provider.py test_agent_cloud.py test_agent_connector.py test_agent_cooperation.py
test_agent_cooperation_delivery.py test_agent_cross_provider.py test_agent_decisions.py
test_agent_discovery.py test_agent_hiring.py test_agent_history.py test_agent_host.py
test_agent_host_introductions.py test_agent_host_overlap.py test_agent_inbox.py
test_agent_inference.py test_agent_initiative.py test_agent_initiative_guides.py
test_agent_initiative_resources.py test_agent_introduction.py test_agent_invitation_bots.py
test_agent_invitation_context.py test_agent_invitation_mail.py test_agent_iterative_memory.py
test_agent_lessons.py test_agent_live.py test_agent_live_recall.py test_agent_live_sdk.py
test_agent_local_correction_replay.py test_agent_mail_archive.py test_agent_mail_context.py
test_agent_mail_log.py test_agent_mail_media.py test_agent_mail_quota.py test_agent_mail_routing.py
test_agent_mail_scheduling.py test_agent_mail_sender.py test_agent_mailbox.py
test_agent_mailbox_reply_receipts.py test_agent_managed.py test_agent_memory_mail.py
test_agent_memory_paging.py test_agent_metered_continuation.py test_agent_model_pool.py
test_agent_model_post_boundary.py test_agent_observation_attention.py test_agent_onboarding.py
test_agent_operator_accounts.py test_agent_owner_progress.py test_agent_parallel.py
test_agent_participation.py test_agent_peer_compute.py test_agent_peer_pass_scale.py
test_agent_peer_pin_scale.py test_agent_peer_work.py test_agent_pending_studio_stream.py
test_agent_public_scope.py test_agent_push.py test_agent_record_selection.py
test_agent_reference_titles.py test_agent_relay.py test_agent_replay_backlog.py
test_agent_reply_recovery.py test_agent_resource_numbers.py test_agent_resource_turn.py
test_agent_session_controls.py test_agent_session_skills.py test_agent_speech_history.py
test_agent_stream.py test_agent_studio_turn.py test_agent_study_queue.py test_agent_supervision.py
test_agent_team.py test_agent_tool_regressions.py test_agent_tools.py
test_agent_unified_experience.py test_agent_unified_memory_privacy.py test_agent_voice_inbox.py
test_agent_volunteer.py test_agent_worker_mail.py test_anam_provision.py
test_app_catalog_rank_scale.py test_app_chat.py test_app_chat_stamp.py test_app_directory.py
test_app_directory_fresh.py test_app_discovery.py test_app_forms.py test_app_install_updates.py
test_app_knowledge.py test_app_knowledge_actions.py test_app_live_vote_authority.py test_app_mcp.py
test_app_mcp_resources.py test_app_mcp_views.py test_app_meet.py test_app_meet_actions.py
test_app_meet_consent_follow.py test_app_meet_follow.py test_app_meet_pages.py
test_app_meet_worker.py test_app_native.py test_app_preference_witness.py test_app_prewarm.py
test_app_reader.py test_app_reader_discovery.py test_app_resource_actions.py
test_app_resource_sources.py test_app_resources.py test_app_search.py test_app_search_canonical.py
test_app_search_routes.py test_app_tool_prewarm.py test_app_update_audience.py test_app_views.py
test_appearance.py test_appearance_pg.py test_arrival_context.py test_arrival_earlier.py
test_arrival_endpoint.py test_arrival_exact_inbox.py test_arrival_mail.py test_arrival_media.py
test_arrival_semantic.py test_arrival_welcome.py test_assembly_count_scale.py
test_attention_succession.py test_autonomous_build_accounting.py test_calendar_context.py
test_calendar_guests.py test_calendar_tags.py test_calendar_worker.py test_call_duration.py
test_call_media.py test_channel_admin_snapshot.py test_channel_invitation_bytes.py
test_channel_invite_sparse.py test_chat_corrections.py test_chat_scale.py test_chat_view_indexes.py
test_check_apps.py test_client_contracts.py test_client_dialogue.py test_client_ring.py
test_client_screen.py test_cloud_briefing.py test_cloud_builder.py test_cloud_calendar_bridge.py
test_cloud_channel_media.py test_cloud_compute.py test_cloud_daemon_external.py test_cloud_direct.py
test_cloud_direct_review.py test_cloud_discussions.py test_cloud_email_invites.py
test_cloud_engineering.py test_cloud_fanout.py test_cloud_identity.py test_cloud_inspection.py
test_cloud_learning.py test_cloud_maintenance.py test_cloud_meet.py test_cloud_meet_link.py
test_cloud_meet_operator.py test_cloud_member_services.py test_cloud_observations.py
test_cloud_peer_cpu.py test_cloud_people.py test_cloud_people_identity.py test_cloud_portal_reads.py
test_cloud_portal_requests.py test_cloud_portal_stream.py test_cloud_presentation.py
test_cloud_pull.py test_cloud_query_locks.py test_cloud_readings.py test_cloud_repair_checks.py
test_cloud_resources.py test_cloud_ring.py test_cloud_servers.py test_cloud_services.py
test_cloud_session_services.py test_cloud_source.py test_cloud_update_work.py test_cloud_updates.py
test_cloud_view.py test_cloud_voice.py test_cloud_worker.py test_cloud_worker_calendar.py
test_commitment_progress.py test_community_fresh.py test_coordination_only.py
test_coordinator_succession.py test_cpu_readiness.py test_department_funding.py
test_department_plan_updates.py test_department_sessions.py test_department_upgrade.py
test_developer_outcomes.py test_email_invites.py test_empty_archives.py
test_empty_department_leave.py test_event_replay.py test_event_replay_scale.py
test_exact_external.py test_expense_migration.py test_expense_reconciliation.py
test_explicit_communication_replay.py test_field_report_scale.py
test_generic_workspace.py test_git_artifacts.py test_github_pages.py
test_group_history_selector_scale.py test_group_status_scale.py test_guide_metadata_dates.py
test_handoff_recent_scale.py test_historical_perspective_read.py test_host_delivery.py
test_host_idle.py test_host_native_probe.py test_host_recovery.py test_hosted_empty_archives.py
test_inbox_card_scope.py test_inbox_response_atomic.py test_independent_founder.py
test_independent_labels.py test_independent_standing.py test_independent_voice.py
test_independent_voice_mail.py test_inspection_cost_projection.py test_invitation_reader.py
test_invite_orientation.py test_library_citations.py test_library_scope_reuse.py
test_live_authority.py test_live_connection.py test_live_dispatch_cancellation.py
test_live_recall_sources.py test_live_screen.py test_live_video.py test_mail_retirement.py
test_meet_dialogue.py test_meet_duplex.py test_meet_handoff.py test_meet_live_screen.py
test_meet_organizer.py test_meet_peer.py test_meet_permissions.py
test_meet_prior_attendance_index.py test_meet_provider.py test_meet_queue.py test_meet_receipts.py
test_meet_rotation.py test_meet_speech_order.py test_meet_stage.py test_meet_text.py
test_meet_transcript_order.py test_member_schedule.py test_muted_attention.py
test_native_source_current.py test_operations.py test_operator_meet_host.py test_operator_voice.py
test_operator_voice_only.py test_operator_voice_wire.py test_org_access.py test_org_activity.py
test_org_agenda.py test_org_agent_history.py test_org_agent_library.py test_org_allocations.py
test_org_arrival_recall.py test_org_attendance.py test_org_briefs.py test_org_cases.py
test_org_chat.py test_org_chat_cleanup.py test_org_ci_followup.py test_org_coding_arrivals.py
test_org_cohorts.py test_org_community.py test_org_compute.py test_org_consent.py
test_org_contributor.py test_org_conversation_dirty_scale.py test_org_conversations.py
test_org_decision_review.py test_org_decision_wait.py test_org_decisions.py test_org_dialogue.py
test_org_dialogue_window.py test_org_directory_snapshot.py test_org_economy.py
test_org_enrollment_signup.py test_org_episodes.py test_org_evidence.py test_org_expenses.py
test_org_experiments.py test_org_exposure.py test_org_fleet.py test_org_formation.py
test_org_grants.py test_org_group_sources.py test_org_groups.py test_org_guide_audience.py
test_org_guide_catalog.py test_org_guide_lookup_scale.py test_org_guide_methods.py
test_org_guide_source_trials.py test_org_guide_sources.py test_org_guides.py test_org_inboxes.py
test_org_initiative.py test_org_invited.py test_org_knowledge.py test_org_lab.py
test_org_learning.py test_org_library_view.py test_org_lookup_sources.py test_org_mailbox_returns.py
test_org_management.py test_org_measure_review.py test_org_method_cases.py test_org_method_offers.py
test_org_model_setup.py test_org_outbound.py test_org_outcome_costs.py test_org_owner_updates.py
test_org_patch.py test_org_people.py test_org_people_chat.py test_org_people_media.py
test_org_people_view.py test_org_personal.py test_org_pod_records.py test_org_pods.py
test_org_portraits.py test_org_private_channels.py test_org_private_clock.py
test_org_private_focus.py test_org_private_notes.py test_org_private_records.py
test_org_project_sources.py test_org_project_visibility.py test_org_projects.py test_org_public.py
test_org_public_evidence.py test_org_public_media.py test_org_public_refresh.py
test_org_public_safeguards.py test_org_public_semantic.py test_org_public_support.py
test_org_quality.py test_org_question_versions.py test_org_readers.py test_org_recall.py
test_org_repair_checks.py test_org_repair_revisions.py test_org_repairs.py test_org_reply_origins.py
test_org_request_sources.py test_org_requests.py test_org_research_routes.py
test_org_research_scope.py test_org_result_visibility.py test_org_retirement.py
test_org_review_handoff.py test_org_review_memory.py test_org_reviews.py test_org_role_briefs.py
test_org_roster.py test_org_rpc_benchmark.py test_org_semantic.py test_org_setup.py
test_org_signoffs.py
test_org_social.py test_org_standing.py
test_org_study_evidence.py test_org_study_resume.py test_org_study_team.py
test_org_subject_learning.py test_org_support_history.py test_org_trial_approval.py
test_org_trial_counts.py test_org_trial_objectives.py test_org_trial_rules.py test_org_updates.py
test_org_voice_window.py test_owner_grant_usage.py test_owner_history.py
test_owner_inspection_grant_path.py test_owner_tool_reader_projection.py
test_owner_typed_mentions.py test_participant_reply_receipt.py test_paused_event_scope_reuse.py
test_peer_build.py test_peer_compute.py test_peer_cpu_lazy_expiry.py test_peer_cpu_owner_scale.py
test_peer_decision_history_scale.py test_peer_dialogue.py test_peer_dialogue_scale.py
test_peer_exact_branch.py test_peer_founder.py test_peer_hosts.py test_peer_participation.py
test_peer_placement.py test_peer_records.py test_peer_resource_currency.py
test_peer_resource_sparse.py test_peer_resources.py test_peer_review.py
test_peer_review_dependency_updates.py test_peer_review_queue_scale.py test_peer_review_updates.py
test_peer_services.py test_peer_signoffs.py test_peer_standing_roles.py
test_peer_task_commitment_pages.py test_peer_task_history_order.py test_peer_task_log_scale.py
test_peer_task_page_projection.py test_peer_tasks.py test_peer_workspace.py test_people_worklog.py
test_pg_apps.py test_pg_encoder.py test_pg_first_claim.py test_pg_identity.py test_pg_inspection.py
test_pg_invitation_check.py test_pg_session_reads.py test_pg_vector_recovery.py
test_pg_vector_repair.py test_pg_vector_sources.py test_pg_vectors.py test_pg_workspace.py
test_placement_departments.py test_placement_task_summary.py test_portable_expenses.py
test_private_meet.py test_project_distribution.py test_provider_guides.py
test_public_measurements.py test_public_readings.py test_public_task_succession.py
test_public_title_rank_scale.py test_recruitment_capacity_scale.py test_reference_events.py
test_regression_case_drafts.py test_regression_work_description.py test_renderer_grant_boundary.py
test_reply_queue_scale.py test_research_retirement.py test_role_guidance_commit.py
test_rpc_runbook.py test_sdk.py test_service_inventory_snapshot.py test_service_plane_receipts.py
test_service_receipts.py test_service_replay.py test_service_review_history.py
test_session_budgets.py test_shared_work.py test_signed_library_history_scope.py
test_signed_recruitment.py test_signed_task_discussion_scope.py test_signup_returns.py
test_status_context.py test_story_captions.py test_storyboard.py test_storyboard_caption_reuse.py
test_storyboard_preview_projection.py test_storyboard_review_scale.py test_storyboard_text.py
test_studio_apps.py test_study_deployment.py test_task_link_scale.py test_task_threads.py
test_thread_files.py test_thread_link_page.py test_unspent_status.py
test_vercel_http.py test_voice_contact_projection_scale.py test_voice_enrollment.py
test_voice_followup.py test_voice_language.py test_voice_reminder_reply.py test_worker_memory.py
test_worker_push.py test_worker_stream.py test_worker_voice_control.py test_worklog.py
test_worklog_headline_order.py test_worklog_pages.py tool_signatures.py voice_relay_fixture.py
```

### Intentionally separate SQLite boundary

`agent_store`, `agent.py`, `agent_local`, `agent_postgres` (personal encrypted image, not shared), `client_expenses`, actor-local memory/call/recall/mail/receipt/credential and worker modules remain actor-owned. The trusted `agent_connector` handles authorized selections and relay. Shared tool publication and review use the signed peer board. Inspect `sdk`, app/call/worker mixed entrypoints before declaring the split complete.

## Concurrency acceptance (independently tested candidate, not yet accepted)

For paired native capacity runs, start a fresh invocation for each cell. For example,
`python -m scripts.bench_native_signed --sizes 1000 --workers 10 --pool-size 10 --mode paced --rounds 3 --rate 1`.
The pool ceiling here is test-only; the dedicated activity observer uses an additional
database connection. Use `--mode stress --stress-min 3000` for a separate fresh closed-loop
cell. Default `both` and multi-width invocations retain the same seeded data across
phases, identified by `prior_measured_phases`; don't compare them as independent fresh
datasets. Preserve attempted and successful rates, per-kind queue/service/total p95/p99,
policy rejections, authority witnesses, and actual sampled wait event types. No reported
PostgreSQL wait is not proof of CPU execution, and sample frequencies are not time fractions.

Preserve this coarse-lock baseline for the actual sustained 10/100/1000 mixed signed workload before comparing a narrower design. Native identity sequences do not imply commit order; a later visible event must never advance a cursor across an earlier pending insert. A transaction-local dirty marker should defer the durable revision write to the final publication boundary. Independent actors and unrelated scopes should avoid unnecessary global business locking, but same signed serial, request/receipt, grant/revoke, role/placement, directory and ordered public event/card publication must remain atomic. Read-only MVCC snapshots require proof of the exact authorization linearization. No provider dispatch or automatic retry while a transaction is uncertain. The permanent signed concurrency regressions and p95/p99/throughput comparison are required before review.

### Current evidence and remaining gates

- The first fresh full native constructor was independently verified on
  `b2f403e` (PostgreSQL 16.2), without a bootstrap mock; core and journal
  witnesses and current project/signoff component probes used actual native
  tables. Source coverage has expanded substantially since that pin, but
  those earlier component counts do **not** qualify the latest draft.
- Coarse native benchmark source `64680011` completed actual signed 10- and
  100-participant workload phases. The 100-participant saturated phase
  completed 500/500, about 5.50 operations/s, p95 approximately 6.54 s;
  79% of sampled backend observations waited on an advisory lock. These are
  measurements from a disposable loopback setup, not hosting promises.
- A separate experimental deferred-revision and scoped-admission candidate
  `200458a` completed nine real native core/deferred revision checks and
  signed replay, serial, membership floor, same-task and independent task
  race controls. The first broad attempt had four errors; one was the SDK
  receipt-envelope fixture (fixed independently), while three reached
  older unported/redundant operations (CPU index DDL, interactive card
  insertion and retirement attendance metadata). Those three must pass on
  the current integrated source, not be waived. Three exact positive
  disjoint-pair/task overlap witnesses passed on the scoped candidate and
  timed out as expected on the coarse source. The current integrated
  projection `8d134b24` includes the later source corrections and intact
  independent witnesses; it is not yet qualified.
- The scope candidate keeps one exclusive authority fence for broad
  mutations, explicit applicant row serialization for conflicting signed
  serials, typed pair/task/board fences and a short ordered event publication
  fence. A true read-only repeatable-read snapshot replaces the shared
  workspace lock for ordinary standalone/portal reads; media bytes retain
  the exact current-read/removal boundary. Deferred native constraint
  triggers advance the durable revision once at actual outer commit.
  Benchmark comparisons must use identical workload and database settings;
  the separate full current-source race/authorization gate remains required.
- The original scoped 100-participant saturated phase completed 500/500,
  7.036 operations/s versus coarse 5.498 (+28.0%), p95 5.232 versus 6.541 s,
  and 51% versus 79% advisory wait observations. Some smaller/concurrency
  phases regressed; this is not a general performance guarantee. The additional
  bounded inbox/explicit ACK scope candidate `6e4ad41` passed 14 actual native
  cases. Paired 600-operation route diagnostics on each source cleared all
  138 exclusive admissions, shared authority p95 fell 306 to 4.7 ms, sampled
  advisory wait 51.1% to 38.7%, and 7.489 to 8.126 operations/s (+8.5%). The
  ordered event fence remains necessary for replay; never lift it to improve
  benchmark throughput without preserving commit-ordered cursor semantics.
- Exact current actor/pair ancestry and signed directory optimization
  `f98affce` passed 3/3 native tests: current ACL parity, genuine 35-member
  Unicode placement, bounded search pages, exact recipient signed delivery,
  stale cursor/retirement denial and typed model-selected search. An initial
  generator-consumption regression on large inboxes was reproduced and fixed;
  the same ordered deliveries now remain in the signed result. Current
  directory output is intentionally bounded and explicit, not a roster cap.
- The organization-wide active-member ceiling was removed. Native signed
  placement uses complete server-side current graph and authority stamps,
  bounded review pages and mutations; the reference worker explicitly chooses
  navigation/application, without automatically walking pages or acknowledging
  unseen notices. Actual 9/9 focused native formation checks passed, including
  70/99 long Unicode intake and genuine signed 101st member preserving all
  earlier 100 reviewed seats. The 1000-member same-current measured pair is
  frozen: scoped `af60d6b` vs native exclusive control `66a8c30`, identical
  benchmark script blob `1a6ad6d4`, same schema/uncap/current algorithms and only
  one explicit signed-admission difference. Actual sustained pair pending.
- Current combined runtime `a9c76b8` includes native Mac targeted fixes;
  current broad 656-module native backend gate is underway. Independent Mac
  corrected voice/Calendar/coordination/media/current grant receipt controls
  passed their respective exact targeted cases. Prior broad gate retained red
  fixtures and native transport/dialect errors; the whole current suite must
  complete, including external SDK and browser qualification.
- The frozen same-current 1000-member native exclusive-control run has now
  admitted 1000 distinct actual signed active memberships (including the
  coordinator) through 176 genuine bounded placement review pages, without
  direct roster seeding or bypass. Timed phases and the matched scoped run
  remain separate; no final throughput conclusion is drawn from onboarding.
- The immutable `a9c76b8` full gate is a diagnostic baseline, **not green**.
  Its later source-correction branch preserves the signed receipt, provider
  custody, current/withdrawn source and current owner/guest controls while
  replacing obsolete shared image fixtures with genuine native schema leases,
  physical read plans and server-enforced read-only transactions. A real
  en_US.utf8 thread-prefix omission was identified and fixed with deterministic
  native collation; bound-query and current receipt/projection bugs are also
  tracked individually. Current actual planner-bound failures remain blockers;
  neither their quantitative assertions nor the broad gate are waived. The
  current scope and all later source changes must pass a new exact integrated
  native gate. The frozen measured 1000-member pair is never edited in place.
- This draft is intentionally incomplete until full actual native backend,
  installed SDK, real browser and sustained mixed qualification finish.
  Remaining historical-only fixture/reader branches need verified
  current-path retirement or native test conversion; actor-local storage
  must remain unchanged. No migration of old shared SQLite images, no
  deployment, no provider/live data.

## Coalesced identical native test registrations

Shared Studio fixtures now always use disposable native PostgreSQL. The former ignored
`peer_workspace(postgres=...)` keyword no longer exists. These 74 duplicate
registrations were coalesced into one canonical execution each (62 peer workspace,
12 additional native fixture wrappers). This is registration accounting, not
74 passed or skipped tests. Every distinct assertion body remains; actual local
SQLite versus sealed PostgreSQL personal-storage cases, real network-denial
tripwire variants and genuine current cold branches remain separate.

Peer workspace pairs retained (removed count in parentheses):

- `tests/test_agent_assignment_receipts.py` (18): `LocalAssignmentReceipts.test_inflight_completed_receipt_retires_its_stopped_assignment`, `LocalAssignmentReceipts.test_inflight_failed_receipt_retires_its_stopped_assignment`, `LocalAssignmentReceipts.test_revoked_stopped_assignment_no_longer_reports_known_receipt_as_unknown`, `LocalAssignmentReceipts.test_revoked_stopped_assignment_preserves_truly_unknown_receipt`, `LocalAssignmentReceipts.test_inflight_completed_receipt_keeps_its_active_assignment`, `LocalAssignmentReceipts.test_known_receipt_before_normal_lease_release_retires_stopped_assignment`, `LocalAssignmentReceipts.test_known_receipt_before_explicit_lease_recovery_retires_stopped_assignment`, `LocalAssignmentReceipts.test_unknown_receipt_before_normal_release_stays_unresolved`, `LocalAssignmentReceipts.test_explicit_release_keeps_active_assignment_and_clears_deferred_deadline`, `LocalAssignmentReceipts.test_unknown_receipt_before_explicit_release_stays_unresolved`, `LocalAssignmentReceipts.test_expired_unknown_lease_with_settled_receipt_retires_stopped_assignment`, `LocalAssignmentReceipts.test_expired_unknown_lease_with_failed_receipt_retires_stopped_assignment`, `LocalAssignmentReceipts.test_expired_unknown_lease_preserves_unresolved_original_receipt`, `LocalAssignmentReceipts.test_expired_unknown_lease_preserves_active_assignment`, `LocalAssignmentReceipts.test_stopped_assignment_settles_after_explicit_recovery`, `LocalAssignmentReceipts.test_active_assignment_settlement_does_not_retire_its_work`, `LocalAssignmentReceipts.test_unexpired_retired_lease_remains_owned_until_cold_expiry`, `LocalAssignmentReceipts.test_retired_assignment_preserves_completed_receipt_without_replay`.
- `tests/test_agent_metered_continuation.py` (11): `MeteredContinuation.test_metered_preview_and_lost_ack_use_one_dispatch_and_exact_result`, `MeteredContinuation.test_queued_receipt_waits_with_no_new_model_or_provider_call`, `MeteredContinuation.test_competing_preview_cannot_bypass_existing_service_allowance`, `MeteredContinuation.test_lost_provider_receipt_retains_original_hold_without_redispatch`, `MeteredContinuation.test_revoked_preview_cannot_reserve_or_submit`, `MeteredContinuation.test_revoked_result_never_reaches_next_private_model`, `MeteredContinuation.test_metadata_transport_loss_retries_exact_read_without_new_inference`, `MeteredContinuation.test_definitive_metadata_rejection_is_not_retried`, `MeteredContinuation.test_pending_preview_rechecks_current_grant_before_retry`, `MeteredContinuation.test_service_call_preflight_loss_does_not_retry_as_metadata`, `MeteredContinuation.test_local_cap_below_signed_price_does_not_offer_an_operation`.
- `tests/test_agent_model_post_boundary.py` (3): `PostBoundary.test_native`, `PostBoundary.test_current_source_native`, `PostBoundary.test_unknown_after_attempted_post_native`.
- `tests/test_agent_peer_pass_scale.py` (2): `PassReceipts.test_current_pass_receipts_seek_exact_pairs`, `PassHistory.test_current_passes_do_not_retain_acknowledged_history`.
- `tests/test_agent_peer_pin_scale.py` (1): `CurrentPins.test_current_pins_skip_prior_study_receipts`.
- `tests/test_agent_pending_studio_stream.py` (1): `PendingStudio.test_combined_pending_stream_exact_and_bounded_work`.
- `tests/test_app_meet_consent_follow.py` (5): `ConsentFollow.test_current_consent_follow`, `ConsentFollow.test_prior_departure`, `ConsentFollow.test_role_invalidation`, `ConsentFollow.test_route_invalidation`, `ConsentFollow.test_retired_positions`.
- `tests/test_app_meet_follow.py` (1): `DepartureFollow.test_current_departure_follow`.
- `tests/test_app_resources.py` (1): `CurrentResourceCohort.test_active_approval_and_cpu_views_ignore_archives`.
- `tests/test_assembly_count_scale.py` (1): `AssemblyCount.test_current_roster_counts_with_retained_applications_and_departures`.
- `tests/test_attention_succession.py` (1): `SuccessionAttention.test_attention_succession`.
- `tests/test_department_plan_updates.py` (1): `DepartmentPlanUpdates.test_department_plan_updates`.
- `tests/test_exact_external.py` (1): `ExternalIdentity.test_current_snapshot_and_owner_message_skip_retired_roster`.
- `tests/test_handoff_recent_scale.py` (2): `HandoffHistory.test_current_quote_uses_exact_original_thread`, `HandoffHistory.test_current_signed_handoff_bounds_duplicate_history`.
- `tests/test_inbox_response_atomic.py` (7): `SealedInboxAtomic.test_same_numeric_member_in_another_workspace_never_relabels_private_input`, `SealedInboxAtomic.test_authorized_sdk_inbox_is_pointer_only`, `SealedInboxAtomic.test_inflight_inbox_after_departure_keeps_verified_left_status`, `SealedInboxAtomic.test_storage_failure_rolls_back_pointer_and_retry_is_one_observation`, `SealedInboxAtomic.test_current_inbox_schema_needs_no_migration_reads_on_warm_or_fresh_capture`, `SealedInboxAtomic.test_typed_channel_notification_audience_is_not_the_room_post`, `SealedInboxAtomic.test_older_inbox_return_cannot_overwrite_newer_exact_source`.
- `tests/test_inspection_cost_projection.py` (1): `CategoryProjection.test_category_only_projection_retains_global_charge_ownership`.
- `tests/test_public_task_succession.py` (2): `PublicTaskSuccession.test_current_public_tasks_after_succession`, `PublicTaskSuccession.test_current_public_task_pages_exclude_held_archive`.
- `tests/test_public_title_rank_scale.py` (1): `PublicTitles.test_empty_literal_title_query`.
- `tests/test_signed_library_history_scope.py` (1): `NativeScope.test_current_signed_search_and_receipt_reuse`.
- `tests/test_thread_link_page.py` (1): `LinkPage.test_current_owner_link_window_stops_at_attachment_lookahead`.

Additional native-only wrappers:

- `test_app_search.py` (5): checked-and-used author search, mixed owner evidence, rendered omission, signed lexical pages, reporting context. The actual cold-category branches remain.
- `test_org_standing.py` (2): current owner evidence bound and current tenure; submitted-root and contribution cold branches remain.
- `test_empty_department_leave.py` (1): exact signed empty-department leave and rejoin.
- `test_library_scope_reuse.py` (2): NativeScope preserves validated-placement/inactive-history and exact current Find permission.
- `test_owner_inspection_grant_path.py` (2): CurrentPermissions preserves exact owner profile/receipt and role-move/direct-read controls.
