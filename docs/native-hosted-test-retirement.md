# Native hosted-test retirement map (source 3596577)

This is a test-only candidate, not evidence of an actual PostgreSQL pass. Shared
Studio is not in legacy migration; the former hosted model start, capacity,
scheduler, session admission, automatic promotion and provider evaluation
routes cannot start new work. The current owner API rejects hosted Start
(`organization._modify`), and `org_research.owner` and `preview` reject new
hosted assignments. Native bootstrap excludes the hosted session/quality/review
tables. The obsolete setup invokes `org_capacity.start` / `org_reviews.install`
/ `org_quality.install`, which require the former SQLite schema. Recreating
those routes to satisfy tests would violate the current system.

Current actual signed counterparts (names retained; runtime qualification
required on integrated candidate):
- T: `tests.test_peer_tasks.Tasks.test_offer_accept_submit_changes_then_exact_fresh_manager_review`,
  `test_unrelated_manager_staff_and_author_cannot_exercise_review`,
  `test_duplicate_suspends_approval_without_destroying_opportunity`,
  `test_contested_submission_stops_showing_approval`, `test_closed_review_never_outlives_withdrawn_output`,
  `test_seat_changes_invalidate_offers_and_reviews_even_after_return`,
  `test_lost_acknowledgment_resume_replay_and_shared_access_fence`.
- P: `tests.test_peer_participation` exact methods
  `test_private_revision_survives_repeated_progress`, `test_public_revision_survives_repeated_progress`,
  `test_concurrent_team_commitments_do_not_lose_assignment_or_revision`,
  `test_automatic_team_work_requires_the_original_participation_approval`,
  `test_two_audiences_cannot_exceed_one_call_approval`,
  `test_reconcile_private_receipt_before_acting_on_public_offer`.
- A: `tests.test_agent_initiative` exact methods
  `test_withdrawn_private_source_fences_completed_unsubmitted_choice`,
  `test_withdrawal_after_signed_board_commit_reconciles_without_resending`,
  `test_paid_permission_requires_both_approvals_and_stand_down_during_send_blocks_post`,
  `test_reassignment_mid_decision_requires_fresh_placement_consent`.
- N: `tests.test_native_source_current.test_withdrawn_native_result_never_reenters_ordinary_model`;
  `tests.test_org_knowledge.test_retries_cannot_change_audience_or_revive_superseded_or_withdrawn_notes`.
- O: new `test_org_research_scope.CurrentScopeControls.test_owner_cannot_start_hosted_scope_and_can_only_amend_exact_retained_version`.
- R: new `test_org_result_visibility.Results.test_retained_result_withdrawal_hides_only_dependent_notes_and_keeps_audit` actual retained current readers, synthetic unscored archived source, no replay/hosted provider.
- K: four original literal/source-key tests moved unchanged to `test_org_research_routes.SourceKeys`, no retired setup.

These are current invariant counterparts, not claims that former hosted
provider credit semantics are still supported. All explicit old-only coverage
removed is listed below. Helpers of Quality and Reviews remain temporarily only
because other existing test files import them; remaining callers must be
migrated/retired before the final combined gate, then dead helpers removed.

## Quality
- `test_unscored_old_and_new_helper_work_remains_available_without_credit`: former hosted unscored helper credit; current counterpart T,P.
- `test_each_model_and_manager_can_submit_public_tests_and_earn_independent_credit`: per-hosted-model/helper provider scoring and promotion; current counterpart T.
- `test_plan_validation_and_single_member_scoring_are_independent_of_effort`: hosted task schema/effort selection and scored provider runs; current counterpart T,P.
- `test_one_client_and_misassigned_or_unconfirmed_excerpts_do_not_satisfy_the_brief`: hosted four-client provider quality vote; owner scope remains exact but no built-in model grading; current counterpart T,O.
- `test_missing_unbound_and_incomplete_provider_checks_cannot_be_approved`: hosted response evaluations, no current provider-verified automatic grade; current counterpart T.
- `test_unknown_mismatch_conflicting_duplicate_and_insufficient_helpers`: hosted provider helper minimums, conflicting quote evaluation; current counterpart T.
- `test_current_supervisor_only_and_no_self_awards`: old central reviewer award, current supervisor/no self review; current counterpart T.
- `test_retry_retains_public_contract_and_withdrawal_hides_both_results`: old hosted retry and paired task result, current revision/source withdrawal; current counterpart T,A,N.
- `test_source_withdrawn_after_offer_and_after_promotion_is_rechecked_on_restart`: old automatic historical promotion credit, current exact source/withdrawal; current counterpart T,A,N.

## research_routes
- `test_restyled_reviews_do_not_raise_experience_level_or_effort`: hosted experience/credit dedup and presentation; current counterpart K,T.
- `test_citation_labels_preserve_distinct_inline_versions_and_paths`: hosted credit on citation labels; literal citation distinction retained; current counterpart K.
- `test_unordered_lists_are_the_same_owner_contract`: hosted alternate task kind circumvent scope, fresh host assignment closed; current counterpart O,K.
- `test_numbered_subgroups_cannot_replace_the_four_subject_assignment`: hosted numbered subgroup bypass, owner required subjects preserved; current counterpart O,K.
- `test_numbered_copy_before_a_quantity_still_needs_the_owner_scope`: hosted numbered quantity bypass; current counterpart O,K.
- `test_detached_citations_are_a_set_but_linked_findings_and_editions_matter`: hosted repeated citation credit; current counterpart K,T.
- `test_citation_blocks_are_independent_of_caption_order_and_grouping`: hosted citation presentation award; current counterpart K.
- `test_mixed_reference_groups_in_full_width_punctuation`: hosted full-width repeated citation credit; current counterpart K.
- `test_v4_partial_copy_loses_its_award_and_keeps_the_original_vote`: v4 legacy partial copy award migration; current counterpart K,O.
- `test_v3_group_and_partial_scope_are_held_without_rewriting_receipts`: v3 legacy groups/partial scope migration; current counterpart K,O.
- `test_v2_citation_replay_retires_only_the_extra_award`: v2 duplicate citation award migration; current counterpart K.
- `test_restyling_the_contract_cannot_shorten_an_owner_assignment`: hosted alternate kind to evade reviewed owner scope; current counterpart K,O.
- `test_existing_styled_awards_are_reindexed_once_without_rewriting_history`: legacy styled award reindex migration; current counterpart K.
- `test_completed_scope_cannot_be_reused_as_private_review`: old completed hosted scope reused as private review; current counterpart O,T.
- `test_active_scope_preserves_unrelated_review_and_unscored_work`: old active hosted scope with unrelated unscored work; current counterpart O,P.
- `test_review_punctuation_and_format_do_not_destroy_meaningful_numbers`: old hosted punctuation award; current counterpart K.
- `test_url_aliases_and_subject_wrappers_preserve_distinct_versions`: old public source alias/edition award; current counterpart K.
- `test_underscore_emphasis_is_not_a_new_observation_even_after_upgrade`: legacy underscore observation credit migration; literal keys independent; current counterpart K.
- `test_changed_task_metadata_still_cannot_recredit_the_same_findings`: old cross-hosted-task duplicate findings credit; current counterpart K,T.
- `test_reworded_public_excerpt_in_a_local_review_needs_an_independent_source`: old hosted private review source observation credit; current counterpart K,T.
- `test_prior_private_and_encoded_receipts_remain_effective_after_upgrade`: legacy prior encoded credit migration; current counterpart K.
- `test_earlier_unsupported_review_is_auditable_but_cannot_support_promotion`: legacy unsupported review/promotion audit; current counterpart K,O,R.

## research_scope
- `test_author_cannot_omit_required_subjects_even_before_a_mistaken_pass`: hosted launch requires four subjects and provider grade; exact owner terms remain; current counterpart O,T.
- `test_full_scope_and_sourced_negative_survive_review_and_restart`: hosted sourced negative auto credit/promotion; current counterpart O,R,T.
- `test_explicit_narrowing_is_a_new_version_before_execution`: hosted launch pin after amendment; current owner exact revision; current counterpart O,T.
- `test_author_can_add_a_test_but_extra_rows_cannot_earn_duplicate_credit`: hosted extra target rows credit; current counterpart T.
- `test_unsourced_unknown_duplicate_or_crossed_finding_cannot_advance`: hosted automated evaluation/uncertain findings; current counterpart T,A,N.
- `test_retry_inherits_original_pin_and_cannot_change_subjects`: hosted retry pins; current typed revision/receipt; current counterpart O,T.
- `test_legacy_milestone_and_promotion_need_new_evidence_after_upgrade`: legacy milestone/promotion migration; current counterpart O,R.
- `test_reviewer_rechecks_pinned_scope_at_commit_and_after_promotion`: hosted evaluator review pin and promotion; current counterpart T,A,N.
- `test_identical_rephrased_and_reordered_reports_do_not_multiply_credit`: hosted finding credit across reports; current counterpart K,T.
- `test_inverting_the_question_does_not_create_an_observation`: hosted inverted question credit; current counterpart K,T.
- `test_multiple_opened_sources_have_order_independent_identity`: hosted multiple opened source credit; current counterpart K.

## result_visibility
- `test_cold_execution_correction_retires_task_and_descendants_but_keeps_audit`: old numeric hosted task provider correction; current retained reader withdrawn dependency and audit, current signed source fencing; current counterpart R,N,A.
- `test_changing_an_alias_does_not_retire_a_separate_reference_to_the_original`: changing predecessor hosted alias output without retiring separate task: no current hosted launch, archived compute receipt alias reader independently retained when enabled.
- `test_old_invalidation_is_filtered_on_read_then_migrated_once`: old on-read filtering then one-time legacy trigger migration not launched; current counterpart R.
- `test_changed_command_receipt_after_acceptance_requires_a_new_verification`: old command-provider check receipt and automatic grade/promotion; current counterpart T,N.
- `test_practice_rechecks_grade_even_if_completed_session_still_visible`: old managed practice grade held while completed source remains visible; current counterpart R,N.
- `test_hidden_milestone_is_not_a_dependency_of_unrelated_work`: old hosted practice milestone scoping; current unrelated note unaffected; current counterpart R,N.

## reviews
- `test_unrelated_turn_does_not_advance_cycle_or_hide_it_from_aster`: old periodic hosted review clock/manager escalation not current; current counterpart P,T.
- `test_manager_replacement_preserves_overdue_review_for_all_reports`: old periodic due clock after manager replacement; current counterpart T,P.
- `test_failed_turn_leaves_the_original_due_time`: old failed hosted turn deferral schedule; current counterpart P.
- `test_assessment_is_bound_to_person_and_observed_work`: old central assessment person and current observation binding; current counterpart T.
- `test_distinct_performance_evidence_carries_across_restart_without_self_awards`: old automatic promotion milestone floor/award, current explicit signed review credit distinct; current counterpart T.
- `test_no_progress_rotates_long_teams_without_penalizing_them`: old review rotation/no-progress coaching; current counterpart P,T.
