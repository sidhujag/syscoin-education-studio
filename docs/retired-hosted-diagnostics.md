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

A few mixed modules retain the current assertions but remove only calls to the old clean-start/hosted executor, e.g. `test_studio_apps`, `test_app_native`, `test_org_people`, `test_org_portraits`, the former `test_agent_postgres` and `test_peer_participation`. The replacement signed founder, SDK, app receipt, owner scope, payment, history, and local storage tests must pass in the current implementation. The original checks remain exactly in the earlier revision.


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
- `test_team_pilot.py`, `test_team_measurement.py`, `test_team_postgres.py`: removed old fixed demonstration scripts. Current checks cover agent-owned costs, signed cooperation and ambiguous receipts in `test_agent_mission`, `test_agent_cooperation` and `test_agent_cooperation_delivery`. See `test_agent_slots` for personal SQLite recovery.

- `test_org_pods`: explicitly archived central hosted-only method(s): `test_worker_reuses_the_executor_without_reusing_another_members_context`. Pure current/old receipt readers and signed placement tests remain.

- `test_org_recall`: explicitly archived central hosted-only method(s): `test_dormant_memory_keeps_source_and_regains_detail_on_a_match`, `test_new_group_question_retrieves_team_lesson_without_replaying_own_or_read_posts`, `test_old_private_reflection_survives_crowded_shared_results_and_recall_rolls_back`, `test_persisted_vectors_recover_an_older_outlook_without_sharing_it_as_a_profile`, `test_reader_memory_requires_own_authorship_and_neutral_content`, `test_reader_reflection_tracks_one_visible_project_without_guessing_between_two`, `test_reflection_uses_committed_project_and_avoids_guessing_between_cards`, `test_revisions_and_inflight_withdrawal_remove_old_recall_after_restart`. Pure current/old receipt readers and signed placement tests remain.

- `test_peer_dialogue`: explicitly archived central hosted-only method(s): `test_correction_is_checked_again_on_commit_even_if_message_text_is_unchanged`, `test_private_answer_is_not_forwarded_or_recalled_automatically`, `test_provider_receives_only_explicit_results_and_no_other_owner_dm`, `test_removal_after_lookup_interrupts_before_sending`, `test_removal_in_flight_blocks_reply`, `test_subsequent_withdrawal_holds_the_answer_too`, `test_unrelated_room_cleanup_does_not_interrupt_selected_pair`, `test_voluntary_private_recommendation_on_scheduled_check`, `test_withdrawn_group_heading_is_not_read_from_an_unrelated_post`. Pure current/old receipt readers and signed placement tests remain.

- `test_placement_departments`: explicitly archived central hosted-only method(s): `test_hosted_formation_starts_fresh_and_reopens_with_its_chosen_departments`, `test_hosted_review_can_rename_an_existing_department_and_place_a_new_applicant`, `test_unfilled_plan_survives_hosted_activation_without_creating_a_role`. Pure current/old receipt readers and signed placement tests remain.

- `test_org_runtime.py` (all 39 methods), `test_org_personality.py`, `test_org_candidates.py`, `test_org_assembly_review.py`, `test_assembly_journey.py`, `test_cloud_arrival_host.py`, `test_cloud_assembly.py`, `test_cloud_slots.py`, `test_hosted_enrollment.py`, `test_peer_turns.py`, `test_peer_turns_formed.py`, `test_org_checkins.py`, `test_org_tag_recovery.py`, `test_cohort_successor.py`: former central dispatcher, automatic intake/provisioning, paid model-driven placement/formation, global managed keys/roster, central agent personality/scheduler, legacy tag redispatch and fixed community program. New signed founder/placement/independent first claim, agent-local personality/evaluation/recall, shared evidence and role/status, durable exact budget/receipt, and explicit signed message replay/response tests remain.
- Further disconnected code removed: hosted check-in scheduler (`org_checkins`), central private model-context projection and remote-store detachment (`cloud_memory`), and the unused local RPC subprocess adapter (`cloud_rpc_runner`). Their retired scheduler/adapter-only assertions were removed from `test_peer_oversight`, `test_member_schedule` and `test_rpc_runbook`; central-model-only assertions were removed from `test_org_role_briefs` and `test_org_result_visibility`. Current signed-member activity, guidance/voice privacy, evidence withdrawal and independent typed runbook validation remain checked, as does underlying lineage focus invalidation.

- `test_org_formation.Formation.test_planned_chart_survives_clean_image_with_simulated_readers`: old destructive clean-image simulation. Signed current department plan/reorganization survives durable actual placements (see `test_placement_departments`).

- `test_org_public`: archived former centrally dispatched public provider/hosted cognition: `test_last_paid_write_retains_receipt_and_independent_correction`, `test_old_unfunded_queue_releases_reads_after_restart`, `test_daily_wait_keeps_review_and_funded_reads_until_capacity_returns`, `test_disabled_then_permission_and_identity_checks`, `test_correct_only_the_verified_tag_of_a_sent_release`, `test_older_queue_cannot_send_a_mismatched_release_version`, `test_unchanged_release_survives_refresh_and_ordinary_review`, `test_missing_release_between_identity_read_and_write_cancels_send`, `test_happy_path_and_linked_correction`, `test_timeout_never_reposts_owner_reconciles_exact_native_copy`, `test_stale_worker_after_an_interrupted_send_is_unknown`, `test_stop_or_revoke_at_identity_boundary`, `test_rate_refusal_not_replayed`, `test_reddit_with_public_recheck_and_custodian_evidence`, `test_one_requester_confirmation_per_native_id_across_restarts`, `test_no_post_is_also_a_support_answer_or_feedback_in_either_order`, `test_reddit_lost_receipt_stays_bound_to_approved_subreddit`, `test_daily_original_and_correction_each_have_one_slot_in_either_order`, `test_private_or_repeated_x_content_cannot_start_a_send`, `test_grant_revision_and_snapshot_changes_invalidate_review`, `test_key_denial_stops_read_traffic`, `test_same_provider_lease_prevents_nested_dispatch`, `test_resource_sealing_with_in_memory_row_no_key_reveal_or_provider_access`, `test_private_subreddit_or_wrong_project_prevents_reddit_dispatch`, `test_reddit_observation_requires_original_author_exact_post_and_title`, `test_cancel_preflight_cannot_begin_a_send`. Former central owner reads and manual actions are also retired; current generic source and case checks remain.

- `test_org_public_support`: archived former centrally dispatched public provider/hosted cognition: `test_x_real_turn_zero_writes_and_owner_followup`, `test_reddit_checked_top_level_comment_spanish`, `test_autonomous_private_safe_offer_and_authority_recheck`, `test_auto_draft_needs_no_owner_intervention`, `test_exact_hosted_wire_schema_and_local_receipt`. Former central owner reads and manual actions are also retired; current generic source and case checks remain.

- `test_org_public_safeguards`: archived former centrally dispatched public provider/hosted cognition: `test_held_copy_keeps_independent_private_reply_and_no_post`. Former central owner reads and manual actions are also retired; current generic source and case checks remain.

- `test_org_public_references`: archived former centrally dispatched public provider/hosted cognition: `test_member_selects_a_different_source_in_one_hosted_turn`. Former central owner reads and manual actions are also retired; current generic source and case checks remain.

- `test_org_support_history`: archived former centrally dispatched public provider/hosted cognition: `test_final_daily_read_can_produce_one_local_draft`, `test_exact_spend_cap_preserves_the_read_but_revocation_invalidates_it`. Former central owner reads and manual actions are also retired; current generic source and case checks remain.

- `test_public_cooldown.py` and prior paid/auto-retry cases in `test_public_measurements.py`: central paid provider posting, timing/backoff and scheduled observations retired. Actual prior unresolved claims remain accounted in `test_service_plane_receipts`; the former central measurement reader is retired; passive distribution receipts retain their recorded counters without promising a retry. Local agent-owned provider budget, cooldown, uncertainty and restart tests remain separate.
- `test_cloud_understand.py`: old central original-recording provider analysis/upload/cleanup retired. Active signed independent media grant/recipient, per-item exact source, cut-off/revocation, no unknown request replay and historic read-only receipt tests remain in `test_agent_channel_media`, `test_agent_mail_media`, `test_arrival_media`, and `test_thread_files`.

- `test_cloud_perspective.py`: retired centrally hosted mood, step, perspective and reflective turns. Agent-local reflection, private memory and explicit status tests remain in the independent worker suite. Current receipt-bound delivery and performance ordering, invalid optional choices and expiry remain in `test_agent_memory_mail`. Current private-focus absence and exact note dependency withdrawal remain in `test_org_private_focus` and `test_org_review_memory`. The unshipped hosted perspective projection, including its historic owner-display adapter, is removed; the fresh-schema assertion remains in `test_historical_perspective_read`.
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

The isolated central Git patch planner (`studio/org_patch.py`) and the local checkout/edit helpers in `studio/org_engineering.py` had no remaining runtime or CLI callers. Its 12 planner-specific diagnostics in `tests/test_org_patch.py` (literal source, isolated configuration, rejected edits, path/link guards, alternate commit hashes) remain reproducible from `b482d59704cc0cf276379cc832e11e6dc6c304f9`. The separate real Git bundle verification in `tests/test_git_artifacts.py` still requires the original regression to fail, the exact new commit to pass, and the same parent, patch bytes, blob digest and passing source recovered after deleting the original stores. It operates on trusted local synthetic fixture files only. Historical engineering receipt parsing, pinned repository authorization, exact tested-head evidence and retained owner read paths are unchanged.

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

The uncalled central model-input media projection (`cloud_media.window`,
`_addressed` and `previews`) and its hosted-only test
`test_agent_channel_media.Channel.test_hosted_unread_context_requires_tag_even_without_explicit_db`
are retired. Current signed worker preview requests continue through
`org_arrival_media.Previews`; participant preview admission, owner uploads,
exact attachment removal, storage limits and native media fences remain
unchanged. No persisted media or schema is removed.

The hosted placement planning turn (`org_assembly_review.py`) and its only
remaining caller, the uncalled central invitation proposal generator
(`cloud_email_invites.offer/propose`), are removed. Signed independent founder
placement and recruitment continue to use the same current graph, permission
and receipt validators. The former suggestion picker, dismissal action and
proposal table are retired with their producer. Owners can still enter a
recipient and optional note in [Invite by email](email-delivery.md).

The centrally hosted model-driven private account and note offer/commit
handlers (`org_personal.offer/apply/private_reply` and
`org_private_notes.offer/apply`) are removed. Their former mutation-only tests
lived in `test_org_personal` (malformed hosted mutation, duplicate/rollback
hosted commit, and foreign edit) and `test_org_private_notes` (mixed hosted
mutation and hosted model output projection). The disconnected historical account and note cognition readers (including
private-note lookup and English identifier-request parsing) are also removed.
Current private dialogue admission, signed voice isolation, encrypted credential
operations, existing stored records and generic shared source lineage remain
unchanged; independent workers keep their own private notes and accounts.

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

The native prelaunch workspace no longer opens central project-account
publication, manual support, or measurement actions. Fresh `org_store.install`
does not install the old central account, post, sample, or linked support
tables, and no current SDK or worker creates them. The former publication route is no longer registered. Fresh Resources
reports omit the central publication shell, and the obsolete distribution
receipt projector is removed. No database rows are migrated or deleted. The current generic
Community manual case and source guards, personal account metadata, explicit
scope checks, storyboard review, agent-owned social tools, and existing
unknown receipt accounting remain separate and are not changed.

The following 34 tests exclusively established a former central account,
publication, support or scheduled-measurement record that a fresh native
workspace cannot produce. They are retired with that route, not ported into
a new legacy writer. Current equivalent controls listed below remain
discovered; their behavior is not a claim that the old central ledger is
compatible with PostgreSQL.

### Central approval and source proof (5)

- `test_org_public.test_exhausted_historical_review_cannot_authorize_a_write`,
  `test_historical_authorization_validates_disclosure_source_and_current_account`,
  `test_read_only_connection_cannot_authorize_historical_write`: central
  account/grant approval is obsolete. Current `test_agent_social` covers
  `test_bot_and_profile_disclosure_mandatory`, `test_expiry_pause_and_resume_require_new_grant`,
  `test_revoke_during_verify`, `test_no_takeover`; `test_agent_actions.test_expired_paused_stale_or_missing_tool_permission`
  and `test_decline_publication_by_choosing_review` retain explicit current
  permission and agent choice.
- `test_release_historical_digest_needs_current_published_source_and_stable_publication`,
  `test_release_links_in_historical_guide_preserve_exact_version_and_publication`:
  the special central publication digest/release whitelist is obsolete.
  `test_storyboard.Board.test_source_stage_and_translation`,
  `test_testnet_and_activation_are_distinct_from_release` and
  `test_licensed_or_released_requires_owner` retain current source-stage
  distinctions; `test_agent_social.test_correction_rechecks_source_and_revision_but_allows_new_counts`
  retains current correction proof. The three `test_org_public_evidence`
  exact visible source/excerpt/withdrawal tests remain unchanged except for
  moving their literal fixture string out of the retired test module.

### Central custodian media handoff (14)

- `test_org_public_media.test_handoff_rechecks_every_release_in_the_storyboard`,
  `test_historical_reviewed_captioned_custodian_handoff`,
  `test_media_render_needs_exact_author_and_review_no_new_central_authoring`:
  the old central account binding/export packet is obsolete.
  `test_storyboard.Board.test_subtitle_and_svg_are_text`,
  `test_manager_requires_actual_current_direct_report_and_separate_scope`,
  `test_licensed_or_released_requires_owner`; `test_agent_actions.test_clip_requires_exact_input_permission_and_rights`
  retain current review, language, rights and exact input.
- `test_review_lost_when_held_cleared_or_reapproved_with_identical_pin`,
  `test_revision_change_during_encoding_or_before_confirmation`,
  `test_stop_and_changed_grants_do_not_revive_export`,
  `test_missing_caption_evidence_or_revocation_prevents_historical_authorization`:
  central media approval/account epochs are obsolete.
  `test_storyboard.Board.test_hold_follows_work_and_release_requires_a_new_review_in_each_project`,
  `test_review_packet_predating_hold_cannot_sign_off_after_clearance`,
  `test_new_revision_retires_old_even_before_attachment`,
  `test_corrupt_receipt_or_invalid_track_fails_closed` and
  `test_agent_social.test_revoke_during_verify` retain actual current
  revocation and snapshot checks.
- `test_licensed_reddit_and_unverified_webm_receipt`,
  `test_media_attestation_and_support_never_claim_the_same_native_post`,
  `test_lost_receipts_withdrawal_and_independent_correction`,
  `test_historical_media_only_correction_preserves_copy_and_exact_changed_panels`:
  the old custodian-attested central native-ID ledger is obsolete.
  `test_agent_social.test_upload_and_resume_same_draft_one_post_and_correction`,
  `test_lost_correction_receipt_stays_fenced`,
  `test_duplicate_native_submit_id_keeps_second_receipt_unknown`,
  `test_correction_rechecks_source_and_revision_but_allows_new_counts`;
  `test_agent_actions.test_correction_requires_permission_and_current_verified_parent`
  retain actual exact native receipt, correction and no duplicate write.
- `test_file_and_review_tampering_are_held`,
  `test_two_tabs_do_not_change_the_selected_file_by_replaying_an_old_response`:
  retired specific WebM/SVG file selection CAS on the central media ledger.
  `test_agent_social.test_local_captioned_artifact_tampering_and_archive`,
  `test_only_current_unsent_revision_may_change`, `test_racing_editors_only_one_successor`;
  `test_agent_actions.test_missing_read_grant_or_mismatched_file_never_verifies`,
  `test_video_readback_checks_description_and_attachment` retain current
  artifact and selected revision verification.
- `test_daily_slots_include_custodian_files_and_expire_reviews`:
  retired central account/custodian slot; current
  `test_agent_social.test_one_daily_original` and
  `test_expiry_pause_and_resume_require_new_grant` retain actor-owned
  limits.

### Central support page and correction workflow (12)

- `test_org_public_support.test_current_revision_in_place_edit_and_new_feedback_required`:
  special central requester-confirmation counters are obsolete; current
  `test_org_cases.test_reconcile_exact_reply_per_thread_reopen_and_retain_history`
  retains exact thread/reply source identity and revision/reopen history.
- `test_delayed_requester_confirmation_survives_newer_questions_on_the_same_account`,
  `test_pre_upgrade_feedback_cannot_be_reused_after_a_correction`:
  old per-account support counters/history and pre-upgrade trigger repair
  are obsolete. The latter explicitly drops a predecessor table to test
  upgrading an old deployment, which has no prelaunch requirement.
- `test_org_public_refresh.test_held_correction_survives_restart`,
  `test_unresolved_correction_and_verification_survive_full_newer_page`,
  `test_another_uncertain_reply_does_not_displace_earlier_checks`;
  `test_org_support_history.test_older_local_draft_is_still_reviewable`,
  `test_confirmed_question_can_be_corrected_from_history`;
  `test_org_question_versions.test_new_arrival_shifts_a_confirmed_question_even_with_three_pages`,
  `test_same_second_edit_changes_version_only_for_its_provider`:
  old provider-specific manual support pages, pending reply and
  confirmation counters/versioning have no current producer. Generic
  `test_org_cases.test_handoff_owner_decision_overdue_restart_and_stale_update`,
  `test_reconcile_exact_reply_per_thread_reopen_and_retain_history`,
  `test_unanswered_cases_rotate_behind_urgent_decisions` preserve current
  case decision, priority, exact source and revision; no old provider page
  compatibility is implied.
- `test_org_public_safeguards.test_historical_held_draft_cannot_be_verified`:
  retired central support draft. Current generic case permission and held
  source guards remain, including
  `test_org_cases.test_private_inputs_invalid_plans_and_simulated_leads_do_not_create_cases`.
- `test_org_public_references.test_original_card_only_brief_is_still_reviewable`:
  obsolete predecessor card-only central support brief; no replacement
  historical writer. Current exact source evidence tests remain.

### Central scheduled public measurement (3)

- `test_public_measurements.test_earlier_next_at_is_not_an_active_schedule`,
  `test_empty_observation_is_not_a_zero_measurement`,
  `test_exact_two_verified_samples_and_zero_counter`: old central
  two-observation schedule and counters no longer form a supported reader.
  Current `test_agent_social.test_local_agent_result_correct_and_measure`,
  `test_agent_actions.test_choose_second_then_measure_and_correct`,
  `test_only_the_selected_text_is_sent_and_measured` retain actor-owned
  measurements. `test_project_distribution.test_empty_projection_has_no_creation`,
  `test_unresolved_historical_receipts_keep_original_author_and_priority`
  retain current passive distribution and exact prior attribution.

The new `test_retired_public_actions.test_central_public_actions_never_open_a_workspace_or_vault`
checks all former action shapes against a fresh native workspace, explicit
rejection before either store opens, and the unchanged empty account/post/
question shell and schema. Existing service-plane tests still check no
central schedule, unknown reservation accounting and denied setup/paid
verification. All current actor-local provider budget, cooldown, uncertainty,
restart and receipt controls stay separate. No provider is called by these
fixtures.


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

## Retired central publication portal browser inventory

At this earlier source base (public/index/resource/test blobs from f8a5e),
`studio.org_public.view` emitted empty accounts/posts/questions plus a
read-only `org_distribution.view`, and `cloud_public.edit` rejected old
central actions. Those projections and the route are now removed; this
historical inventory records the earlier retirement step. No provider
credentials, actual publication or archive ledger deletion occurred.

Native browser registration inventory, with hooks and bodies inert:
4,668 before, 4,581 after; 121 old title strings disappear and 34 renamed
current equivalents appear, a net 87 exclusively retired cases. These are registration counts, not executed passes or skips.

### Retired-only browser cases (87)

- 1 old Public answer citation prompt: action `draft_answer` unavailable.
  Current Community human questions/citation validation remain independently
  tested by surrounding Community source/citation tests.
- 4 Pass21 archived public account totals controls: old central
  account outcomes absent. Current receipt counters, passive textual
  selection and changed/missing receipt are retained in Public receipts,
  Pass166 and Pass26, and Owner surface · separate project channel receipts.
- 2 Owner surface · uncertain account disconnect: old provider mutation
  `remove` no longer reachable.
- 14 old post/answer cases: 2 unconfirmed Reddit post, 2 historical X
  observations, 1 old account receipt, 1 background poll vs unconfirmed
  central reply, 1 held public question, 1 public answer comparison, 6
  Resources cannot replace checked reply with draft. All test impossible
  central post/question payload or old public operation. Current exact
  distribution uncertainty, hold, source ID, and no-POST behavior retained.
- 3 central Custodian handoff cases: 2 exact captions/animation/reported
  ID and 1 changed permission during old handoff. Actual current Storyboard
  has separate existing `Storyboard captions, review, revising and stale
  approvals`, `Storyboard export expires on navigation even if Work is
  reopened`, `Storyboard hold clearance and reassigned correction`, and
  `tests/storyboard_caption_static.cjs` / `tests/storyboard_video.cjs`.
  Current owner receipt observer stays read-only; no retired handoff
  imitation or browser-generated provider proof.
- 60 old central public-question pagination cases: 2 older original reply,
  2 shifted pagination restart, 16 keyboard pager ownership, 12 deliberate
  status focus, 28 reader context. Removed action `questions` and never
  returned old payload mean no current pagination surface. Existing current
  Work/Chats/Knowledge/Resources pager and native reader tests remain.
- 1 independent grant label test actually only central Reddit disconnection;
  actual current generic grant revoke is retained (below).
- 2 delayed central disconnect/reopen cases, old `public/remove` only.

### Retained current mixed/ported controls

- Existing 2 Pass166 same-label exact revision receipt expansion and text
  selection, 2 Pass26 unrelated update selection now vary actual shared
  server report, instead of impossible central account totals.
- Existing 2 Public receipts changed source/labels/revision tests now use
  exact current held distribution receipt as final state, then empty view.
- 2 old Prior public account fixture cases retained as Independent
  distribution receipts appear without account setup: empty -> exact
  current Mastodon held receipt, no provider controls, no POST.
- 2 Owner surface prior social permission review/revoke preserved via
  direct current Agent permissions section, exact grant id/revision
  and no publication.
- 3 Settings ordering modes preserve inventory-first/read count, actual
  current receipt presence/absence and native 44px disclosure controls.
- 2 Owner surface separate project channel receipts retain all four
  existing rows' provider/ID/state/custodian/counters and no POST, add
  current heading, no old selector/action/form.
- 48 Pass22 exact identity/focus and actual reader motion cases retained
  1:1, old X post/Reddit question synthetic fixture replaced by current
  folder/Mastodon exact account+revision+job receipt identities. Existing
  movement, focus/hit, no automatic reveal, before/after and exact reads/
  no writes preserved. Unchanged payload now explicitly proves intact
  existing DOM (rather than forced rebuild of old action-bearing rows).

No actor-local application, media, SDK, provider, current Storyboard,
Team/Work, or current Community source/auth semantics changed. Current
receipt tests run in synthetic offline Chromium; backend native
`tests/test_project_distribution.py` remains untouched.

### Retired hosted compute admission and setup lookup

The old central model compute offer, prompt and admission helpers are removed.
Existing compute records, evidence and exact worker completion/expiry remain
readable and settle through the original receipt paths. Independent workers
continue to select the shared peer compute API with current authorization.
The disconnected central `@setup` model lookup and its recipient pin state are
also removed; current placement-bound reply contacts and onboarding health
checks are unchanged.

The unscheduled retired `cloud_operations` rollout lane is also removed; the current daemon queue test still checks exact signed service admission, absence of the retired adapter, and unknown receipt accounting.

The unreachable hosted perspective reader and implicit note-result linker are removed. Reviewed-result extraction remains unchanged in `org_review_links`; historical lookup tests seed explicit source dependencies using the current review-link and knowledge functions. No stored records, current source readers, shared authority or independent-agent memory change.

## Private call and Meet history

The shared PostgreSQL schema has no transcript archive. The participant retains speech in its own memory. Studio keeps call admission, usage, explicit typed messages and tool receipts.

The previous central voice window, speaker-note joins and keyword-based episode lenses are retired. The old tests created those rows with a test-only transcript writer. Current coverage follows the available sources.

- `test_meet_text` and `test_meet_receipts` exercise the live caption stream, corrections, split speakers, joined amounts, expiry and isolation between visits.
- `test_org_voice_window` checks group and direct source labels in a private call and Meet. After thirteen DMs, the latest reply appears on the first read. Two reads together return each message once. Withdrawing the grant stops further updates.
- `test_agent_speech_history`, `test_agent_call`, `test_meet_dialogue` and `test_actor_local_voice` exercise worker memory, forgetting, interruption and signed text during a call. `test_app_meet_worker` checks that visit details expose attendance without a speech history.
- `test_native_pg_workspace` checks fresh creation, restart and refusal of unsupported formats without rewriting the database.
