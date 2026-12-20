from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from services.andrea_sync.semantic_answer_engine import (
    _build_turn_contract,
    _score_breakdown,
    _score_candidate,
    brevity_profile_for_answer_mode,
    choose_semantic_state_reply,
)
from services.andrea_sync.turn_intelligence import (
    TurnPlan,
    build_turn_plan,
    openclaw_role_relevance_for_turn,
    resolve_answer_family_profile,
)


class SemanticAnswerEngineTests(unittest.TestCase):
    def test_golden_source_selection(self) -> None:
        # Score before source filtering so cross-domain distractors compete.
        # main (ddfa276) got 11/20. Require every case, including all baseline wins.
        path = Path(__file__).parent / "fixtures" / "semantic_answer_golden.json"
        cases = json.loads(path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cases), 20)
        for case in cases:
            turn = case["turn"]
            with self.subTest(seed=case["seed"], turn=turn):
                plan = build_turn_plan(
                    turn, scenario_id="statusFollowupContinue", projection_has_continuity_state=True
                )
                profile = resolve_answer_family_profile(turn, plan)
                scores = {}
                for source, text in case["candidates"].items():
                    contract = _build_turn_contract(
                        family=profile.family,
                        allowed_sources=profile.allowed_sources,
                        source=source,
                        candidate_text=text,
                        min_score=profile.min_score,
                    )
                    contract = replace(contract, primary_finding=case.get("primary_finding", ""))
                    scores[source] = _score_breakdown(
                        source, text, contract=contract, profile=profile
                    )["total"]
                winner = case["expected_source"]
                self.assertGreater(scores[winner], max(v for k, v in scores.items() if k != winner), scores)

    def test_agenda_beats_padded_multiline_goal_status(self) -> None:
        turn = "What's on my schedule today?"
        plan = build_turn_plan(
            turn, scenario_id="statusFollowupContinue", projection_has_continuity_state=True
        )
        self.assertEqual(plan.domain, "personal_agenda")
        profile = resolve_answer_family_profile(turn, plan)

        def score(source: str, text: str) -> dict[str, int]:
            contract = _build_turn_contract(
                family=profile.family,
                allowed_sources=profile.allowed_sources,
                source=source,
                candidate_text=text,
                min_score=profile.min_score,
                conn=object(),
                task_id="agenda",
                user_text=turn,
            )
            return _score_breakdown(source, text, contract=contract, profile=profile)

        agenda = score("agenda_state", "Review the deploy checklist.")
        goal = score("goal_status", "Next step: Continue tracking the deploy until it finishes.\n" * 12)
        self.assertEqual(agenda["anchor_hits"], 1)
        self.assertEqual((agenda["domain_fit"], goal["domain_fit"]), (10, -10))
        self.assertEqual(goal["evidence_strength"], 3)
        self.assertEqual(goal["length"], 2)
        self.assertGreater(agenda["total"], goal["total"])

    def test_surface_formatting_cannot_supply_evidence(self) -> None:
        score = _score_candidate("goal_status", "Review the checklist.")
        for text in ("Review\nthe checklist.", "Cursor recap: Review the checklist.", "Next step: Review it."):
            self.assertEqual(_score_candidate("goal_status", text), score)
        self.assertEqual(_score_candidate("goal_status", "padding " * 100), score + 2)

    def test_thin_cursor_recap_loses_despite_length(self) -> None:
        source = "cursor_continuity_recall"
        rich = "Cursor verified the API cleanup and regressions."
        thin = "I'm not finding a recent clean Cursor result to recap.\n" + "Please retry. " * 50
        self.assertEqual(_score_candidate(source, rich) - _score_candidate(source, thin), 8 - 2)

    def test_equal_evidence_favors_narrative_over_metadata(self) -> None:
        source = "goal_status"
        narrative = "Deploy verification awaits staging credentials."
        contract = _build_turn_contract(
            family="general_status", allowed_sources=(source,), source=source,
            candidate_text=narrative, min_score=70,
        )
        contract = replace(contract, primary_finding=narrative)
        plain = _score_breakdown(source, narrative, contract=contract)
        metadata = _score_breakdown(source, "Task status: " + narrative, contract=contract)
        self.assertEqual(plain["anchor_hits"], 1)
        self.assertEqual(metadata["anchor_hits"], 1)
        self.assertEqual(plain["total"] - metadata["total"], 6)

    def test_scoring_requires_actual_markers_and_admissible_anchors(self) -> None:
        source = "cursor_continuity_recall"
        contract = _build_turn_contract(
            family="cursor_recall", allowed_sources=(source,), source=source,
            candidate_text="Cursor recap: Staging credentials unlocked deploy verification.", min_score=72,
        )
        text = "Cursor verified staging credentials."
        empty = _score_breakdown(source, text, contract=replace(contract, primary_finding="Cursor"))
        missed = _score_breakdown(source, text, contract=replace(contract, primary_finding="Payment retry"))
        hit = _score_breakdown(source, text, contract=replace(contract, primary_finding="Staging credentials"))
        self.assertEqual(empty["anchor_hits"], 1)
        self.assertEqual(missed["total"], empty["total"])
        self.assertEqual(hit["total"], 96 + 3 * contract.evidence_strength + 4 * 2)
        rejected = _score_breakdown(source, "Staging credentials verified.", contract=contract)
        self.assertFalse(rejected["admissible"])
        self.assertEqual(rejected["total"], 0)

    @mock.patch("services.andrea_sync.semantic_answer_engine.maybe_realize_stateful_reply", return_value=None)
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    def test_stronger_contract_can_outweigh_source_prior(
        self, continuity: mock.MagicMock, status: mock.MagicMock, _realize: mock.MagicMock
    ) -> None:
        status.return_value = "The goal is open."
        continuity.return_value = (
            "OpenClaw completed config audit and dependency checks.\n"
            "Deploy verification is waiting on staging credentials."
        )
        result = choose_semantic_state_reply(
            object(), "goal", user_text="Where do we stand?",
            turn_plan=self._turn_plan(focus="none"), scenario_id="statusFollowupContinue",
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.source, "goal_continuity")
        self.assertEqual(result.to_metadata()["score_breakdown"]["evidence_strength"], 2)

    def _turn_plan(self, *, focus: str) -> TurnPlan:
        return TurnPlan(
            domain="project_status",
            context_boundary="project_continuity_state",
            prefer_state_reply=True,
            force_delegate=False,
            should_repair_generic=True,
            allow_goal_continuity_repair=True,
            inject_durable_memory=False,
            continuity_focus=focus,
        )

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch(
        "services.andrea_sync.semantic_answer_engine.build_recent_outcome_history_reply_from_state"
    )
    @mock.patch("services.andrea_sync.semantic_answer_engine.maybe_realize_stateful_reply")
    def test_explicit_cursor_recall_does_not_lose_to_goal_continuity(
        self,
        mock_realize: mock.MagicMock,
        mock_recent: mock.MagicMock,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_realize.return_value = None
        mock_recent.return_value = (
            "Cursor recap: Added retries and fixed timeout handling."
        )
        mock_goal_status.return_value = None
        mock_goal_cont.return_value = (
            "Goal `g1` is still running with a long status narrative that used to outrank recap."
        )

        for text in (
            "What did Cursor say?",
            "What happened to the Cursor thread?",
            "What happened with Cursor?",
        ):
            result = choose_semantic_state_reply(
                conn=object(),
                task_id="t1",
                user_text=text,
                turn_plan=self._turn_plan(focus="recent_outcome_history"),
                scenario_id="statusFollowupContinue",
            )

            self.assertIsNotNone(result, msg=text)
            assert result is not None
            self.assertEqual(result.source, "cursor_continuity_recall", msg=text)
            self.assertIn("Cursor recap:", result.reply_text)
            self.assertGreaterEqual(result.score, 70)

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch(
        "services.andrea_sync.semantic_answer_engine.build_recent_outcome_history_reply_from_state"
    )
    @mock.patch("services.andrea_sync.semantic_answer_engine.maybe_realize_stateful_reply")
    def test_stateful_realization_can_replace_surface_text(
        self,
        mock_realize: mock.MagicMock,
        mock_recent: mock.MagicMock,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_recent.return_value = "Cursor recap: Added retries and fixed timeout handling."
        mock_goal_status.return_value = None
        mock_goal_cont.return_value = None
        mock_realize.return_value = "Cursor finished retries and tightened timeout handling."

        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-realized",
            user_text="What did Cursor say?",
            turn_plan=self._turn_plan(focus="recent_outcome_history"),
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertIn("tightened timeout", result.reply_text)
        meta = result.to_metadata()
        self.assertIn("turn_contract", meta)
        breakdown = meta["score_breakdown"]
        self.assertEqual(breakdown["total"], result.score)
        self.assertEqual(breakdown["domain_fit"], 10)
        self.assertEqual(breakdown["evidence_strength"], meta["turn_contract"]["evidence_strength"])
        contract = meta.get("turn_contract")
        self.assertIsInstance(contract, dict)
        assert isinstance(contract, dict)
        self.assertEqual(contract.get("family"), "cursor_recall")
        self.assertEqual(contract.get("source"), "cursor_continuity_recall")
        self.assertIn("cursor", contract.get("required_anchors") or [])
        self.assertEqual(contract.get("guidance_class"), "thread_task_binding")
        self.assertIn(contract.get("answer_mode") or "", ("strong_evidence_answer", "partial_evidence_helpful_answer"))
        self.assertIsInstance(contract.get("next_step_options"), list)

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.build_stateful_summary_bundle")
    @mock.patch("services.andrea_sync.semantic_answer_engine.gather_cursor_recall_evidence_pack")
    @mock.patch(
        "services.andrea_sync.semantic_answer_engine.build_recent_outcome_history_reply_from_state"
    )
    @mock.patch("services.andrea_sync.semantic_answer_engine.maybe_realize_stateful_reply")
    def test_cursor_recall_contract_uses_richer_recall_evidence_lines(
        self,
        mock_realize: mock.MagicMock,
        mock_recent: mock.MagicMock,
        mock_pack: mock.MagicMock,
        mock_bundle: mock.MagicMock,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_realize.return_value = None
        mock_recent.return_value = "Cursor recap: Fixed retries."
        mock_goal_status.return_value = None
        mock_goal_cont.return_value = None
        mock_bundle.return_value = mock.Mock(
            primary_finding="Cursor finalized retries with bounded backoff.",
            secondary_evidence_lines=("Recent receipt excerpt: retries were validated in staging.",),
            uncertainty_boundary="",
            evidence_lines=("Cursor finalized retries with bounded backoff.",),
            evidence_strength=6,
        )
        mock_pack.return_value = mock.Mock(
            source_truth_narrative_lines=("Latest useful result: SOURCE_TRUTH_DETAIL_A.",),
            source_truth_receipt_lines=("Recent receipt: SOURCE_TRUTH_DETAIL_B.",),
            outcome_phase_summary="SOURCE_TRUTH_PHASE_C",
            outcome_blocked_reason="",
        )

        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-rich-contract",
            user_text="What happened in the Cursor thread?",
            turn_plan=self._turn_plan(focus="recent_outcome_history"),
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNotNone(result)
        assert result is not None
        contract = result.to_metadata().get("turn_contract") or {}
        lines = [str(x) for x in (contract.get("evidence_lines") or [])]
        self.assertTrue(any("SOURCE_TRUTH_DETAIL_A" in ln for ln in lines))
        self.assertTrue(any("SOURCE_TRUTH_DETAIL_B" in ln for ln in lines))
        self.assertIn("Cursor finalized retries", str(contract.get("primary_finding") or ""))
        self.assertIsInstance(contract.get("supporting_evidence_lines"), list)

    def test_returns_none_for_non_stateful_domain(self) -> None:
        turn_plan = TurnPlan(
            domain="external_information",
            context_boundary="external_world_only",
            prefer_state_reply=False,
            force_delegate=False,
            should_repair_generic=True,
            allow_goal_continuity_repair=False,
            inject_durable_memory=False,
            continuity_focus="none",
        )
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t2",
            user_text="What happened there?",
            turn_plan=turn_plan,
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNone(result)

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    def test_identity_question_bypasses_semantic_state_selection(
        self,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_goal_status.return_value = "Goal `g1` status: running."
        mock_goal_cont.return_value = "Tracked task `t1` status: running."
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t3",
            user_text="Is this OpenClaw?",
            turn_plan=self._turn_plan(focus="none"),
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNone(result)

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.build_blocked_state_reply_from_state")
    def test_casual_greeting_does_not_surface_blocked_state(
        self,
        mock_blocked: mock.MagicMock,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_blocked.return_value = (
            "The main blocker right now is: I hit an internal collaboration limitation while trying to pass work between reasoning lanes."
        )
        mock_goal_status.return_value = "Goal `g1` status: running."
        mock_goal_cont.return_value = "Tracked task `t1` status: running."
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-greet",
            user_text="Hi",
            turn_plan=self._turn_plan(focus="blocked_state"),
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNone(result)

    def test_openclaw_blocker_role_is_allowed_for_explicit_collaboration_ask(self) -> None:
        decision = openclaw_role_relevance_for_turn(
            source="blocked_state_reply",
            candidate_text=(
                "The main blocker right now is: I hit an internal collaboration limitation while trying to pass work between reasoning lanes."
            ),
            user_text="Why was OpenClaw blocked?",
            turn_plan=self._turn_plan(focus="blocked_state"),
        )
        self.assertEqual(decision, "allow")

    def test_openclaw_blocker_role_is_excluded_on_cursor_continue_focus(self) -> None:
        decision = openclaw_role_relevance_for_turn(
            source="blocked_state_reply",
            candidate_text="The main blocker right now is: cross-model handoff stalled.",
            user_text="continue that Cursor task",
            turn_plan=self._turn_plan(focus="cursor_followup_heavy_lift"),
        )
        self.assertEqual(decision, "exclude")

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.build_blocked_state_reply_from_state")
    @mock.patch("services.andrea_sync.semantic_answer_engine.maybe_realize_stateful_reply")
    def test_blocked_state_admissibility_accepts_blocker_wording(
        self,
        mock_realize: mock.MagicMock,
        mock_blocked: mock.MagicMock,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_realize.return_value = None
        mock_blocked.return_value = "The main blocker right now is: staging credentials are missing."
        mock_goal_status.return_value = None
        mock_goal_cont.return_value = None

        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-blocker-admissibility",
            user_text="What is OpenClaw blocked on?",
            turn_plan=self._turn_plan(focus="blocked_state"),
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.source, "blocked_state_reply")
        self.assertIn("blocker", result.reply_text.lower())

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch(
        "services.andrea_sync.semantic_answer_engine.cursor_followup_context_reply_with_fallback"
    )
    @mock.patch("services.andrea_sync.semantic_answer_engine.maybe_realize_stateful_reply")
    def test_anaphoric_continue_prefers_cursor_heavy_lane_over_blocked_copy(
        self,
        mock_realize: mock.MagicMock,
        mock_heavy: mock.MagicMock,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_realize.return_value = None
        mock_heavy.return_value = "I'm keeping this on the current heavy-lift workstream."
        mock_goal_status.return_value = "The main blocker right now is: cross-model handoff stalled."
        mock_goal_cont.return_value = "Goal `g1` status: running."
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-continue",
            user_text="continue that Cursor task",
            turn_plan=self._turn_plan(focus="cursor_followup_heavy_lift"),
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.source, "cursor_heavy_lift_context")
        self.assertIn("heavy-lift", result.reply_text.lower())

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    def test_approval_family_excludes_goal_continuity_source(
        self,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        approval_turn_plan = TurnPlan(
            domain="approval_state",
            context_boundary="approval_and_plan_state",
            prefer_state_reply=True,
            force_delegate=False,
            should_repair_generic=True,
            allow_goal_continuity_repair=True,
            inject_durable_memory=False,
            continuity_focus="none",
        )
        mock_goal_status.return_value = "Pending approvals for tracked task `t1`: **2**."
        mock_goal_cont.return_value = "Goal `g1` — tracked task `t1` status: running."
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-approval",
            user_text="What still needs approval?",
            turn_plan=approval_turn_plan,
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.source, "goal_status")
        self.assertEqual(result.family, "approval_state")

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    def test_approval_contract_carries_required_anchor(
        self,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        approval_turn_plan = TurnPlan(
            domain="approval_state",
            context_boundary="approval_and_plan_state",
            prefer_state_reply=True,
            force_delegate=False,
            should_repair_generic=True,
            allow_goal_continuity_repair=True,
            inject_durable_memory=False,
            continuity_focus="none",
        )
        mock_goal_status.return_value = (
            "Pending approvals for tracked task `t1`: 2.\n"
            "Top pending item is awaiting final signoff from release owner."
        )
        mock_goal_cont.return_value = None
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-approval-anchor",
            user_text="What still needs approval?",
            turn_plan=approval_turn_plan,
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNotNone(result)
        assert result is not None
        contract = result.to_metadata().get("turn_contract") or {}
        self.assertIn("approval", contract.get("required_anchors") or [])

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    def test_non_stateful_text_guard_blocks_stateful_hijack(
        self,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_goal_status.return_value = "Goal `g1` status: running."
        mock_goal_cont.return_value = "Tracked task `t1` status: running."
        forced_status_plan = TurnPlan(
            domain="project_status",
            context_boundary="project_continuity_state",
            prefer_state_reply=True,
            force_delegate=False,
            should_repair_generic=True,
            allow_goal_continuity_repair=True,
            inject_durable_memory=False,
            continuity_focus="recent_outcome_history",
        )
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-agenda",
            user_text="What's on the agenda today?",
            turn_plan=forced_status_plan,
            scenario_id="statusFollowupContinue",
        )
        self.assertIsNone(result)

    @mock.patch("services.andrea_sync.semantic_answer_engine.build_goal_continuity_reply")
    @mock.patch("services.andrea_sync.semantic_answer_engine.try_goal_status_nl_reply")
    @mock.patch(
        "services.andrea_sync.semantic_answer_engine.build_recent_outcome_history_reply_from_state"
    )
    def test_family_override_and_allowed_sources_bind_anaphoric_selection(
        self,
        mock_recent: mock.MagicMock,
        mock_goal_status: mock.MagicMock,
        mock_goal_cont: mock.MagicMock,
    ) -> None:
        mock_recent.return_value = "Cursor recap: changed the migration ordering and fixed retries."
        mock_goal_status.return_value = "Goal `g1` status: running."
        mock_goal_cont.return_value = "Goal continuity details."
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-anaphor",
            user_text="What happened there?",
            turn_plan=self._turn_plan(focus="recent_outcome_history"),
            scenario_id="statusFollowupContinue",
            family_override="cursor_recall",
            allowed_sources_override=("cursor_continuity_recall",),
            binding_reason="anaphoric_outcome_same_chat",
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.source, "cursor_continuity_recall")
        contract = result.to_metadata().get("turn_contract") or {}
        self.assertEqual(contract.get("family"), "cursor_recall")
        self.assertEqual(contract.get("allowed_sources"), ["cursor_continuity_recall"])
        self.assertEqual(contract.get("binding_reason"), "anaphoric_outcome_same_chat")

    def test_stateful_allowed_false_abstains_even_with_stateful_turn_plan(self) -> None:
        result = choose_semantic_state_reply(
            conn=object(),
            task_id="t-veto",
            user_text="What do you think about that?",
            turn_plan=self._turn_plan(focus="recent_outcome_history"),
            scenario_id="statusFollowupContinue",
            stateful_allowed=False,
            binding_reason="non_stateful_turn:opinion_reflection",
        )
        self.assertIsNone(result)

    def test_brevity_profile_for_answer_mode(self) -> None:
        g, n = brevity_profile_for_answer_mode("strong_evidence_answer")
        self.assertEqual(g, "concise_grounded_summary")
        self.assertEqual(n, 115)
        g2, n2 = brevity_profile_for_answer_mode("partial_evidence_helpful_answer")
        self.assertEqual(g2, "partial_helpful_brevity")
        self.assertEqual(n2, 185)
        g3, n3 = brevity_profile_for_answer_mode("truthful_fallback_with_next_steps")
        self.assertEqual(g3, "truthful_next_steps_brevity")
        self.assertEqual(n3, 260)
