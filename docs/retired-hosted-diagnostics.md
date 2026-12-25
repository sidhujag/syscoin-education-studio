# Retired hosted prototype diagnostics

The initial coordination-only release removes centrally hosted model execution, managed-session execution, provider tool dispatch, automated team formation and import of an old hosted worker into a personal slot. Their earlier diagnostics are reproducible from immutable revision `b949c378b9b1ed57fa40874834427c67d76d21ba`. Do not restore those executors or their authentication shims to make tests pass. New paid actions must be authorized on an independent agent's own worker or on an explicitly paired service capability.

The following tests covered only retired execution/admission paths. Exact historical records and source validation remain in separate active tests where relevant; this list does not exempt shared coordination, personal SDK, data integrity, scope/revocation, or receipt tests from passing.

| Retired diagnostics | Removed behavior |
| --- | --- |
| `test_cloud_background.py`, `test_cloud_events.py`, `test_cloud_pin_restart.py`, `test_cloud_step_diagnostic.py`, `test_cloud_provider.py` | Centrally scheduled model calls, model-route pins, provider event hints, step recovery and hosted HTTP dispatch. Independent model receipt and route tests use the worker's actual adapters. |
| `test_cloud_sessions.py`, `test_cloud_session_outcomes.py`, `test_cloud_member_sessions.py` | Centrally funded managed sessions, browser authentication and hosted model evaluation. Actor-local session and paired-service permission/receipt tests remain. |
| `test_cloud_personal_slots.py` | Central preparation of personal worker images. Personal encrypted-store integrity and independent signer onboarding tests remain. |
| `test_cloud_profiles.py` | Hosted engineering build executor and profile selection. Historical source and explicit resource permission checks remain separate. |
| `test_org_primary_attempts.py`, `test_org_primary_context.py`, `test_org_primary_receipts.py` | Hosted model route switching, hosted prompt construction and hosted attempt accounting. Agent-owned route/payer/receipt, shared audience/history, and historical read-only receipt coverage remain. |
| `test_org_clean_start.py` | Destructive hosted roster reset and special prototype clean-start migration. Existing independent workspaces never recreate identity or silently reset state. |

| `test_peer_standing.py` | Centrally scheduled standing/credit decisions; signed independent standing tested explicitly in `test_independent_standing.py` and `test_peer_standing_roles.py`. |
| `test_agent_migration.py`, `test_agent_recall.test_transfer_only_explicitly_migrated_self_authored_notes` | Copying older Studio-hosted minds into independent personal slots; personal source selection, encrypted storage, recall and disclosure tests remain. |
| `test_agent_relay.Hosted` | Hosted model worker messaging and continuation; the actual independently signed relay tests in the same module remain. |

The uncalled hosted-return routing writers, inferred hosted check-answer
helpers and hosted brief re-wake scheduler are removed. The portable relay
send/read/acknowledgment, shared explicit routes, and old receipt/source
checks are unchanged.

A few mixed modules retain the current assertions but remove only calls to the old clean-start/hosted executor, e.g. `test_studio_apps`, `test_app_native`, `test_org_people`, `test_org_portraits`, `test_agent_postgres`, and `test_peer_participation`. The replacement signed founder, SDK, app receipt, owner scope, payment, history, and local storage tests must pass in the current implementation. The original checks remain exactly in the earlier revision.


`test_org_readers.ReaderTests`: archived old centrally scheduled simulated reader turn, continuation and recall tests: `test_blind_reading_is_one_task_and_retains_its_label`, `test_every_member_has_ordinary_context_and_can_request_tools`, `test_invited_reader_can_inspect_story_update_or_return_responsibility`, `test_passing_on_a_split_review_stops_continuation_until_new_owner_mail`, `test_runtime_recall_acknowledgement_and_disengagement_through_restart`. Pure reaction claims, fictional labeling, historical reader result summaries, project and attachment ACL checks remain.

The following former hosted-response cases have been archived; current shared chat membership/owner receipts, post scope and rejoin limits, explicit signed read/reply and stale receipt checks remain in these modules and `test_arrival_mail`, `test_agent_messages`, `test_agent_channel_media`, `test_agent_event_replay`, `test_org_dialogue`, `test_thread_files`. No new automatic survey, model-selected group broadcast or cognition is introduced.

- `test_org_chat`: `test_agent_opens_group_and_returns_checked_answer_to_the_owners_question`, `test_blocked_copy_gets_a_private_engineering_answer_via_its_manager`, `test_community_member_can_reply_without_disclosing_private_context`, `test_cross_team_staff_exchange_stays_in_group_and_private_messages_stay_private`, `test_group_and_private_drafts_stay_on_the_latest_visible_answer_only`, `test_group_invitation_allows_a_deliberate_read_and_a_later_reply`, `test_manager_creates_group_and_another_manager_enlarges_and_replies`, `test_old_report_is_labeled_as_activity_without_guessing_a_reply_id`, `test_owner_group_tag_targets_staff_and_uses_a_separate_public_answer`, `test_remove_during_preparation_and_in_flight`, `test_reply_ids_and_conversation_survive_concurrent_mail_retry_and_restart`, `test_second_group_and_a_dm_back_to_the_asker_do_not_lose_the_owners_answer`, `test_staff_cannot_edit_membership_or_reply_after_leaving`, `test_staff_relay_only_to_manager_and_next_turn_keeps_both_sides`, `test_undelivered_handoff_corrects_group_answer_and_drops_its_proposed_memory`.
- `test_org_chat_cleanup`: `test_count_and_translated_assignment_in_an_existing_room`, `test_empty_message_slot_preserves_a_direct_count_answer`, `test_independent_assignment_without_sentence_punctuation`, `test_interrupted_provisioning_is_not_a_request_for_help`, `test_local_count_cannot_open_a_poll_or_swallow_an_unrelated_assignment`, `test_local_count_uses_the_question_language_when_a_poll_is_refused`, `test_mixed_request_delivers_an_independent_build_check_and_returns_to_the_owner`, `test_owner_asks_for_counts_and_tagged_survey_never_wakes_the_leads`, `test_owner_setup_request_stays_quiet_until_access_changes_without_swallowing_real_work`, `test_provider_state_is_not_a_request_for_a_new_survey`, `test_shared_conversational_phrase_is_not_a_request_for_a_group`, `test_simple_confirmation_is_not_a_second_task`, `test_single_dm_with_two_requests_keeps_the_count_and_the_technical_handoff`, `test_translated_assignment_can_name_the_requested_recipients_without_repeating_the_question`.
- `test_org_groups`: `test_private_check_keeps_the_room_open_without_exposing_or_dispatching_the_child`, `test_related_notices_share_one_thread_only_with_an_unchanged_audience`, `test_stale_reply_can_be_checked_on_an_ordinary_manager_turn`.
- `test_org_agenda`: `test_scheduled_reader_wakes_after_early_mail_then_passes`.
- `test_org_inboxes`: `test_delivery_during_turn_keeps_wake_and_new_unread_identity`, `test_new_invitation_precedes_ordinary_backlog`.

`test_group_vote_batch.py` covered an automatic hosted provider reply with grouped message actions. Current explicit app vote and owner group agreement receipts remain separately tested.

- `test_agent_tool_regressions.HostedReplacement`: scripted central demonstration retired, actual local Wasm replacement/evaluation, source contracts, limits, signed review and restart tests remain in `Replacement`.
- `test_adaptive_developer_pilot.py`, `test_developer_fortnight.py`, `test_developer_outcomes.Cohorts.test_aster_adopts_then_rejects_a_failed_independent_repeat`: removed preset centrally scheduled curriculum/demonstration. The actual local signed sample artifact, consent, receipt verification, denominator, withdrawal and study approval tests remain in `test_developer_outcomes`.
- `test_team_pilot.py`, `test_team_measurement.py`, `test_team_postgres.py`: removed old fixed demonstration scripts. The actual agent-owned mission/cost, signed cooperation, durable receipt, no retry on ambiguity, and encrypted personal store remain tested in `test_agent_mission`, `test_agent_cooperation`, `test_agent_cooperation_delivery`, and `test_agent_postgres`.

- `test_org_pods`: explicitly archived central hosted-only method(s): `test_worker_reuses_the_executor_without_reusing_another_members_context`. Pure current/old receipt readers and signed placement tests remain.

- `test_org_recall`: explicitly archived central hosted-only method(s): `test_dormant_memory_keeps_source_and_regains_detail_on_a_match`, `test_new_group_question_retrieves_team_lesson_without_replaying_own_or_read_posts`, `test_old_private_reflection_survives_crowded_shared_results_and_recall_rolls_back`, `test_persisted_vectors_recover_an_older_outlook_without_sharing_it_as_a_profile`, `test_reader_memory_requires_own_authorship_and_neutral_content`, `test_reader_reflection_tracks_one_visible_project_without_guessing_between_two`, `test_reflection_uses_committed_project_and_avoids_guessing_between_cards`, `test_revisions_and_inflight_withdrawal_remove_old_recall_after_restart`. Pure current/old receipt readers and signed placement tests remain.

- `test_peer_dialogue`: explicitly archived central hosted-only method(s): `test_correction_is_checked_again_on_commit_even_if_message_text_is_unchanged`, `test_private_answer_is_not_forwarded_or_recalled_automatically`, `test_provider_receives_only_explicit_results_and_no_other_owner_dm`, `test_removal_after_lookup_interrupts_before_sending`, `test_removal_in_flight_blocks_reply`, `test_subsequent_withdrawal_holds_the_answer_too`, `test_unrelated_room_cleanup_does_not_interrupt_selected_pair`, `test_voluntary_private_recommendation_on_scheduled_check`, `test_withdrawn_group_heading_is_not_read_from_an_unrelated_post`. Pure current/old receipt readers and signed placement tests remain.

- `test_placement_departments`: explicitly archived central hosted-only method(s): `test_hosted_formation_starts_fresh_and_reopens_with_its_chosen_departments`, `test_hosted_review_can_rename_an_existing_department_and_place_a_new_applicant`, `test_unfilled_plan_survives_hosted_activation_without_creating_a_role`. Pure current/old receipt readers and signed placement tests remain.

- `test_org_runtime.py` (all 39 methods), `test_org_personality.py`, `test_org_candidates.py`, `test_org_assembly_review.py`, `test_assembly_journey.py`, `test_cloud_arrival_host.py`, `test_cloud_assembly.py`, `test_cloud_slots.py`, `test_hosted_enrollment.py`, `test_peer_turns.py`, `test_peer_turns_formed.py`, `test_org_checkins.py`, `test_org_tag_recovery.py`, `test_cohort_successor.py`: former central dispatcher, automatic intake/provisioning, paid model-driven placement/formation, global managed keys/roster, central agent personality/scheduler, legacy tag redispatch and fixed community program. New signed founder/placement/independent first claim, agent-local personality/evaluation/recall, shared evidence and role/status, durable exact budget/receipt, and explicit signed message replay/response tests remain.
- Further disconnected code removed: hosted check-in scheduler (`org_checkins`), central private model-context projection and remote-store detachment (`cloud_memory`), and the unused local RPC subprocess adapter (`cloud_rpc_runner`). Their retired scheduler/adapter-only assertions were removed from `test_peer_oversight`, `test_member_schedule` and `test_rpc_runbook`; central-model-only assertions were removed from `test_org_role_briefs` and `test_org_result_visibility`. Current signed-member activity, guidance/voice privacy, evidence withdrawal and independent typed runbook validation remain checked, as does underlying lineage focus invalidation.

- `test_org_formation.Formation.test_planned_chart_survives_clean_image_with_simulated_readers`: old destructive clean-image simulation. Signed current department plan/reorganization survives durable actual placements (see `test_placement_departments`).

- `test_org_public`: archived former centrally dispatched public provider/hosted cognition: `test_last_paid_write_retains_receipt_and_independent_correction`, `test_old_unfunded_queue_releases_reads_after_restart`, `test_daily_wait_keeps_review_and_funded_reads_until_capacity_returns`, `test_disabled_then_permission_and_identity_checks`, `test_correct_only_the_verified_tag_of_a_sent_release`, `test_older_queue_cannot_send_a_mismatched_release_version`, `test_unchanged_release_survives_refresh_and_ordinary_review`, `test_missing_release_between_identity_read_and_write_cancels_send`, `test_happy_path_and_linked_correction`, `test_timeout_never_reposts_owner_reconciles_exact_native_copy`, `test_stale_worker_after_an_interrupted_send_is_unknown`, `test_stop_or_revoke_at_identity_boundary`, `test_rate_refusal_not_replayed`, `test_reddit_with_public_recheck_and_custodian_evidence`, `test_one_requester_confirmation_per_native_id_across_restarts`, `test_no_post_is_also_a_support_answer_or_feedback_in_either_order`, `test_reddit_lost_receipt_stays_bound_to_approved_subreddit`, `test_daily_original_and_correction_each_have_one_slot_in_either_order`, `test_private_or_repeated_x_content_cannot_start_a_send`, `test_grant_revision_and_snapshot_changes_invalidate_review`, `test_key_denial_stops_read_traffic`, `test_same_provider_lease_prevents_nested_dispatch`, `test_resource_sealing_with_in_memory_row_no_key_reveal_or_provider_access`, `test_private_subreddit_or_wrong_project_prevents_reddit_dispatch`, `test_reddit_observation_requires_original_author_exact_post_and_title`, `test_cancel_preflight_cannot_begin_a_send`. Retained pure historical scope/source/owner read and manual review paths remain.

- `test_org_public_support`: archived former centrally dispatched public provider/hosted cognition: `test_x_real_turn_zero_writes_and_owner_followup`, `test_reddit_checked_top_level_comment_spanish`, `test_autonomous_private_safe_offer_and_authority_recheck`, `test_auto_draft_needs_no_owner_intervention`, `test_exact_hosted_wire_schema_and_local_receipt`. Retained pure historical scope/source/owner read and manual review paths remain.

- `test_org_public_safeguards`: archived former centrally dispatched public provider/hosted cognition: `test_held_copy_keeps_independent_private_reply_and_no_post`. Retained pure historical scope/source/owner read and manual review paths remain.

- `test_org_public_references`: archived former centrally dispatched public provider/hosted cognition: `test_member_selects_a_different_source_in_one_hosted_turn`. Retained pure historical scope/source/owner read and manual review paths remain.

- `test_org_support_history`: archived former centrally dispatched public provider/hosted cognition: `test_final_daily_read_can_produce_one_local_draft`, `test_exact_spend_cap_preserves_the_read_but_revocation_invalidates_it`. Retained pure historical scope/source/owner read and manual review paths remain.

- `test_public_cooldown.py` and prior paid/auto-retry cases in `test_public_measurements.py`: central paid provider posting, timing/backoff and scheduled observations retired. Actual prior unresolved claims remain accounted in `test_service_plane_receipts`; historical public measurement projection preserves exact counters and unknown/missing observations without promising a retry. Local agent-owned provider budget, cooldown, uncertainty and restart tests remain separate.
- `test_cloud_understand.py`: old central original-recording provider analysis/upload/cleanup retired. Active signed independent media grant/recipient, per-item exact source, cut-off/revocation, no unknown request replay and historic read-only receipt tests remain in `test_agent_channel_media`, `test_agent_mail_media`, `test_arrival_media`, and `test_thread_files`.

- `test_cloud_perspective.py`: retired centrally hosted mood, step, perspective and reflective turns. Agent-local reflection, private memory and explicit status tests remain in the independent worker suite. The unused central affect and influence writers are removed; no archived rows are dropped. `test_org_voice_window` now checks retained raw delivery/performance and exact historical voice receipts without exposing private mood in current status or renderer choices. Current receipt-bound delivery/performance ordering, invalid optional choices and expiry remain in `test_agent_memory_mail`; historical owner attribution and withdrawal remain in `test_historical_perspective_read` and `test_org_private_focus`.
- `test_org_contributor.Exchanges` former hosted query opening, moderated followup dispatch and automatic scheduling cases: retired creation and checking→new response. Current normal contributor/owner messages and exact old review/confirm/withdraw, private draft, stale binding and no provider dispatch are tested explicitly.
- See [retired portal diagnostics](retired-portal-diagnostics.md) for equivalent current signed owner HTTP/auth/receipt and historical reader coverage.

- `test_org_management`: central provider staffing and automatic retirement methods archived: `test_managers_can_expand_their_own_teams_without_creating_activity`, `test_a_manager_can_delegate_staffing_to_a_new_manager_on_the_next_turn`, `test_duplicate_roles_compare_the_saved_spelling_and_inherited_region`, `test_owner_controls_staffing_while_managers_can_still_coach_direct_reports`, `test_exit_requires_direct_oversight_a_read_check_in_and_a_day_to_respond`, `test_owner_retirement_in_flight_discards_output_and_preserves_usage`, `test_an_unrelated_turn_does_not_count_as_a_reply_to_coaching`, `test_invalid_management_proposal_replaces_the_manager_report`. Retain exact historical group shelf custody, privacy, original author, successor and withdrawal readers; modern signed role movement/placement and review separately tested.
- Additional detailed [retired scheduler/service test inventory](retired-scheduler-service-test-inventory.md) identifies exact prior method names and current retained evidence.
- `test_org_retirement` central provider session/call/compute revocation, old hosted auto succession and live dispatch tests retired. Current paired/signed lease/receipt/revocation suite remains. Explicit historical prior actor/store/result/credit custody retained in Retirement.test_historical_replacement_inherits_neither_history_nor_reputation.

### Historical correspondence diagnostics

All ordinary central mailbox provision, poll, read, reply and dispatch paths are retired. Their dedicated tests (test_app_worker_mail, test_app_mail_actions/read/scale, test_cloud_mail/claims, test_org_correspondence/sources, and test_app_mail) are removed with the implementation, not skipped. The previous revision preserves those tests. Current test_mail_retirement covers no new central provider admission, exact historical revocation, cancellation, unknown accounting, late receipt preservation and owner-only history. Reusable outbound/provider parsing and consent recognition remain in test_org_outbound and test_org_consent, and transactional invitation authentication and Calendar/Meet are independent.

### Retired fixed RPC rollout demonstration

`scripts/ops_pilot.py`, `scripts/ops_auto.py`, `scripts/ops_node.py`, and `scripts/ops_probe.py` were an isolated prototype with two synthetic RPC processes but required the removed automatic hosted Start, preselected rollout mandates and `cloud_operations` executor. `tests.test_ops_pilot.LocalMaintenance` (fresh isolated workspace, incident restart, two fixed claims, wrong-hash canary, and scripted indexed retry) remains available in the previous revision. Current retained `tests.test_rpc_runbook` checks the standalone typed receipt/rollback/authority protocol; signed resource and historical accounting tests independently cover current server monitor and old receipt settlement. No new central rollout authority is offered.

- See [additional retired service fixture inventory](retired-service-fixtures-final.md).

### Fixed media/distribution prototype

`scripts/media_pilot.py` and `scripts/media_guidance.py` drove a fixed network-specific campaign and central owner Start; no current provider/SDK path calls them. Archived former `test_project_distribution.LocalFeed` (13), `ProjectBot` (20), and `PilotEvidence` (3) central scenarios remain in the previous revision. Current agent-owned media, exact permission/identity, revision, source, replay and provider-unknown receipts are qualified in `tests.test_agent_social`, `tests.test_agent_actions` and explicit historical projection tests. The independent standalone encoder remains; it has no authority to distribute.

- [Retired central browser controls](retired-central-browser-diagnostics.md) enumerate former centrally paid model/start/resume/key screens and current independent guard tests.
- [Historical operation receipts](retired-operations-inventory.md) and [historical expense/source receipts](retired-expense-source-inventory.md) retain their exact prior method lists.
- Former central speech-to-work and speech-to-resource auto-referral in `test_voice_followup` are retired: no complete, split, delayed, retransmitted, cancelled or forged owner speech creates a shared Studio message, note or job. New typed explicit owner requests, cold signed result replay, same-call typed context, isolated private resource replies, and signed resource/placement receipts are separately qualified. Existing old speech referral records retain source withdrawal/correction authorization (`test_agent_speech_history`, `test_voice_reminder_reply`).

- [Static old Python test identifier inventory](retired-python-methods.md) enumerates every removed or renamed previous Python test method; actual current collected test results and precise retirement rationale govern qualification.

The separate Phase 1 cleanup removes the unreachable central hosted voice profile, response/task dispatch and remote notebook synchronization adapters. `tests.test_cloud_skill_tools.CloudSkillTools` retired methods (4): `test_native_deferred_search_only_when_supported_and_authorized`, `test_direct_call_preserves_exact_output_and_call_identity`, `test_reject_unknown_version_missing_inventory_unexpected_arguments_or_caller`, `test_program_continuation_depth_and_receipt_identity_remain_bounded`. These tested the retired central provider adapter; the signed SDK, approved skill calculation/receipt checks and provider-neutral validation remain. Prior private dialogue, notes, source attribution, corrections, withdrawal and evaluation receipts remain available on their authorized historical readers; current signed voice calls never load those central private records or record new speech. Actual paired Meet admission and metering remain unchanged.

Phase 2 removes the unreachable central speech-to-work/referral writers, old central Live reminder replay, and unused hosted notebook/task tool definitions. Existing historical referral rows are untouched; exact source withdrawal still hides their linked messages, and signed resource replies can still settle old referrals. Current private call updates use only authorized shared typed DMs, established roster/knowledge, and actual call/attendance/presentation receipts. The worker's private background and signed dispatch checks remain independent of Studio history.

### Hosted proposal generator and evaluation polling cleanup

`studio/org_coder.py` generated proposals from centrally supplied model responses; after the hosted executor was retired, its sole production reference was the archived engineering draft reader's text screening predicate. That reader now applies the same three shared text rules directly. `tests/test_org_coder.py` (18 proposal-only tests) remains reproducible from `5a419080e590631be0dea66f1075d2b86d77bc47`. Historical tested patch/receipt projection and draft screening remain in `tests/test_cloud_engineering.py`; the current agent uses its own tools.

The provider snapshot, evaluation listing and usage extraction helpers in `cloud_session_outcomes` had no remaining call sites. The exact historical criteria and linked turn/receipt validation remain available; no saved assessment, expense, session, authorization, or workspace schema changes.

`org_initiative` no longer contains the unreachable central proposal or review admission bodies. `targets` returns no offers; `offer` explicitly returns nothing and `authorize` rejects. Prior grant/source checks used for outstanding coding settlement, immutable private case provenance, review/decline lineage and historical permissions are unchanged and tested in `tests/test_org_initiative`, `tests/test_org_ci_followup`, and `tests/test_service_plane_receipts`.


### Central semantic correction removal

The old `org_continuity` and `org_dialogue_index` prototype derived a mutable fact set from word patterns in chat/transcripts. Both modules, their unused lineage/index hooks, and signed-history semantic inference have been removed. Chat now retains raw messages and explicit, same-author signed correction/source links rather than guessing authority from wording. Historical conversation does not automatically establish a shared current claim. Source/evidence withdrawal, private lookup isolation, exact signed receipt revalidation, group membership boundaries, and actor-local voice privacy remain tested.

Retired central-fact diagnostics: `test_org_continuity`, `test_org_dialogue_index`, `test_org_active_history`, `test_org_private_history`, `test_org_pod_recall`; semantic-only cases in `test_org_agent_history`, `test_arrival_earlier`, `test_org_episodes`, `test_org_private_clock`, and `test_agent_speech_history` tested guessed correction rules rather than explicit authority. Current raw conversation, correction/quote distinction, same-author/audience validation, stale signed delivery, exact source metadata, and raw audit retention are tested in `test_chat_corrections`, `test_agent_chat`, and the updated signed history/recall suites. No schema migration or legacy correction mode is introduced.

The unused keyword-driven central inbox setup, survey dispatch and account registration model workflows are also removed. The historical fixture no longer creates central email-related model inputs. Tests of the old inbox survey audience parser were retired with that parser; signed group/DM authorization and historical mailbox receipt/cleanup tests remain. Setup status tests now deny a fresh mailbox offer even when old provider grants exist.

Private browser/provider direct HTTP creation, reflected sideband attach and
their old HTTP response-body/header-specific test cases are retired with
that transport. Actor-owned private audio now uses one primary worker
PCM WebSocket and the signed TURN relay. Current tests cover the official
native SDK session, exact private context acknowledgments, terminal and
rate-limit uncertainty, signed opening/revocation races, no duplicate paid
start, browser control isolation, and actual loopback two-way actor audio.
This does not remove ordinary Meet usage, authorization or callback tests.

The former hosted owner-update writer, text-based permission classifier,
central direct-decision and fixed-track brief creation, and simulated reader
turn/registration writers are not production paths. Historical read tests seed
explicit archived receipts in `tests/historical_hosted_receipts.py` and a
fixture-only reader projection; no hosted model is called. Their old
creation/coalescing/keyword behavior tests are retired. Current owner history,
attachment visibility and source withdrawal, signed shared task/brief reads,
reader provenance and archived decision/brief receipts remain covered.

The hosted placement planning turn (`org_assembly_review.py`) and its only
remaining caller, the uncalled central invitation proposal generator
(`cloud_email_invites.offer/propose`), are removed. Signed independent founder
placement and recruitment continue to use the same current graph, permission
and receipt validators. Owner-authorized SMTP invitations and existing exact
invitation proposal inspection/dismissal remain available; no stored records,
schema or live invitation settings are changed.

The centrally hosted model-driven private account and note offer/commit
handlers (`org_personal.offer/apply/private_reply` and
`org_private_notes.offer/apply`) are removed. Their former mutation-only tests
lived in `test_org_personal` (malformed hosted mutation, duplicate/rollback
hosted commit, and foreign edit) and `test_org_private_notes` (mixed hosted
mutation and hosted model output projection). The remaining historical read,
exact source/revision, private call/DM scope, key/actor isolation, encrypted
record, and credential boundary tests seed synthetic historical records
directly and retain their reader checks. No stored data, schema, record
cryptography, or current signed replay/lineage checks are changed. Current
agent-owned private memory and account handling remain separate.

### Retired central study offer scheduler

`org_experiments` no longer installs, offers, dispatches, reopens or consumes hosted turns, applies model output, or parses conversation text to select a study. The only retained production consumers are `org_learning`'s current adoption-lineage and historical unassigned-review readers (`_retired`, `_active`, `_people`, `_candidates`, `_route`). The historical `org_study_offers` state remains readable; no persisted data or schema is removed. Explicit Learning actions, scoped comparison aggregates and evidence receipt history remain unchanged. Agents with their own runtime choose what to study, rather than a centrally chosen sector objective, keyword or automatic offer.

Regression inventory for this retirement (all fixtures are offline):

| Module | Retained/current contract and retired test surface |
|---|---|
| `test_org_experiments` | Replace the old 26 hosted tasks/prompts with six direct tests of no central scheduling, exact ID/revision/actor authority, historical declined reviewer routing, independently verified negative findings, stale/reassigned reviewer and explicit share. Other direct cases (all roles, competing proposals, malicious fields, simulation, budget, comparison arithmetic, re-review) remain in `test_org_learning`. Retired only the hosted prompt's number/topic disambiguation, mixed-language request routing, subjective sector objectives, auto wake/defer/decline/offer budgets and model-supplied basis-point checks. |
| `test_org_cohorts` | Retain 14 tests: explicit exact cohort registration, consent/attempt/question boundaries, descriptive late registration, evidence and cost receipt races, withdrawal, negative/zero-budget/no synthetic prices. Drop only the old automatic offered-list size/order and model-packet expiry; the actual measurement start/predeclared boundary is checked. |
| `test_org_study_resume` | Retain five tests: retired resume rejected; direct exact review receipt after cold reopen, stale stop/reassignment, reader rejection. No hosted offer recreation. |
| `test_org_study_team` | Direct current role/identity validation, collaborators challenge/stop without starting or verifying, exact stale action, explicit solo and team method identity, changed vs exact repeated method, cold read/lineage. Remove the old round-robin prompt teammate selector, not the signed current contact directory. |
| `test_org_outcome_costs` | Retain all 11 tests; compare actual per-objective verified costs, independent receipt changes, held/no-spend and withdrawn evidence directly rather than the retired English/Spanish cost-question parser. |
| `test_developer_outcomes` | Retain all 17 tests; exact known result/revision rejects adoption after withdrawal, independent build/retention source and receipt unchanged. |
| `test_org_guide_source_trials` | Retain both actual source-withdrawal and revision/rollback checks; use Learning installation only. |
| `test_org_study_evidence` | Retain all 12 cases: descriptive controls, artifact lineage/hold, exact reuse and method receipts across cold reopen, challenge, private negative/withdrawal, supersession, source visibility. Use current exact studies, controls and recommendations rather than retired offered model packets. |
| `test_org_subject_learning` | Retain seven cases: exact older findings, distinct current evidence read without work, private lessons, retirement/reuse and current reader boundaries, independent controls. Retire forced subject-selection/ranking and private conversation steering. |
| `test_org_exposure` | Retain six cases: aggregate consent/reader/measure counts, replacement, successor exact reuse and withdrawal. |
| `test_org_measure_review` | Retain seven cases of direct scoped report/comparison and owner projection, independent reviewer counts and private source exclusion, withdrawn/short/missing aggregates and comparable costs. Remove obsolete hosted Meet/voice/message request routing. |
| `test_org_guide_audience` | Retain eight cases of current guide/study audience, reader denial, historical unassigned reviewer choice and withdrawal, recommendation/controls and scoped negative. |
| `test_org_guide_methods` | Retain all 11 cases of voluntary trial documents, current approvals, independent sources, revision/withdrawal, reputation and current lineage; no hosted offers required. |
| `test_org_learning` | Unchanged current direct lifecycle suite, including all members' proposals, competing proposals, exact outcome arithmetic, evidence/permission checks, shared/private lessons, simulation and independent reviews. |

The separate owner conversation organizer no longer interprets message text as
an old central inbox-setup poll. The retired `org_inboxes.survey` keyword
classifier and matching reminder/reflection/focus/wake mutation branch of
`org_chat_cleanup.move` were its last production consumers; the API no longer
offers poll candidates or accepts their old selection payload. The owner UI
continues to show generic quiet channels, exact empty archives, and existing
Trash batches. Restore still uses the original archived records and never
queues work. No existing message, archive, reminder, or historical record is
purged or migrated. Current shared DMs/groups, signed event replay, generic
archive selection and restore remain covered. The old keyword and staged
poll-deletion tests now check non-selection, no cue change, exact historical
restore, and the actual authenticated owner route and browser controls.

The uncalled centrally generated publication and support-classification turns
(`org_public.offer/apply/collect`, `org_public_support` generation and topic
matching, `org_support_references`, and distribution/media authoring helpers)
are retired. No current signed SDK, HTTP route, worker export, or scheduler
calls those writers. Historical publication authorization, source/version and
measurement reads, owner media export/withdrawal, manual Community reply
identity/confirmation, account disconnect, and reconciliation of existing
unknown delivery receipts remain.

`test_org_public`, `test_org_public_evidence`, and `test_org_public_media`
retain their 27 former test cases as explicit archived receipts and actual
current authorization, render, source withdrawal, correction and budget
checks; obsolete prompt-selection assertions no longer exercise nonexistent
central authoring. `test_org_public_support`, `test_org_support_history`,
`test_org_public_references`, `test_org_public_refresh`,
`test_org_public_safeguards`, and `test_org_question_versions` preserve 12
current manual/history cases (exact native reply and feedback, held records,
account revisions, paging and old card references). The other 24 former
support tests, including `test_org_support_language`, exercised the retired
central keyword classifier, provider polling, offered copy, or generation
of a new central brief. No stored records or database schemas are removed.
Current actor-local external tools and signed Community remain independent;
no provider is called by the historical test fixtures.


The central private reminder writer and hosted revisit scheduler
(`org_agenda.schema/describe/apply`) are retired; the original historical
reminder table and index remain unchanged. Historical Trash restore, exact
stored reminder rows and their source lineage are still tested via explicit
archived fixtures in `test_org_chat_cleanup`, `test_empty_archives`,
`test_org_agenda` and `test_org_skill_discovery`. No actor-local scheduler,
goal/attention timing, or signed event wake behavior is changed. The nine
retired `AgendaTests` methods listed in `retired-python-methods.md` tested
the old hosted revisit delay/schema, reminder create/move/clear/complete
and recurrence/overdue scheduling, hosted stale response and reader passing,
not a current SDK or HTTP operation. The scoped historical packet case and
withdrawal/source check are retained.
