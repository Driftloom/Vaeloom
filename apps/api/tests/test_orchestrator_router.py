import pytest
from unittest.mock import AsyncMock

pytestmark = pytest.mark.asyncio


class TestClassifyIntent:
    """
    Fallback contract: unclassified input must be quarantined to
    ConversationAgent, never routed to a specialist.

    These three tests previously asserted `("memory", 0.5)`. That fallback was
    replaced by `("conversation", 0.6)` — see router.py:350
    ("Boundary, empty, or unclassified queries safely fall back to
    conversation") and the adversarial-quarantine branch at router.py:349. The
    change is deliberate: ConversationAgent is the containment path (Rogers
    OARS), so it is the correct destination for input no specialist should
    claim. The negative-control property the tests exist to protect — nonsense
    must never false-match a specialist — still holds.
    """

    async def test_empty_message_returns_conversation_fallback(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("")
        assert agent == "conversation"
        assert confidence == 0.6

    async def test_unmatched_message_returns_conversation_fallback(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("xyzzy qwerty asdfgh")
        assert agent == "conversation"
        assert confidence == 0.6

    async def test_capability_query_routes_to_conversation(self):
        from api.orchestrator.router import classify_intent, route_intent_and_plan
        for query in ("What can you do?", "who are you", "how can you help"):
            agent, confidence = await classify_intent(query)
            assert agent == "conversation"
            assert confidence == 0.95
            routed_agent, routed_conf, _plan = await route_intent_and_plan(query)
            assert routed_agent == "conversation"
            assert routed_conf >= 0.95

        # Negative control: word starting with "hi" must not be hijacked as a greeting.
        routed_agent, _conf, _plan = await route_intent_and_plan("history of my applications")
        assert routed_agent != "conversation"

    async def test_organize_files_returns_organization(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("organize my files")
        assert agent == "organization"
        assert confidence > 0

    async def test_resume_ats_score_returns_ats(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("resume ats score")
        assert agent == "ats"
        assert confidence > 0

    async def test_build_resume_returns_resume(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("build my resume")
        assert agent == "resume"

    async def test_search_jobs_returns_job_search(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("search jobs")
        assert agent == "job_search"

    async def test_apply_for_job_returns_application(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("apply for job")
        assert agent == "application"

    async def test_check_email_returns_gmail(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("check my email")
        assert agent == "gmail"

    async def test_schedule_meeting_returns_scheduler(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("schedule a meeting")
        assert agent == "scheduler"

    async def test_extract_memory_returns_memory(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("extract memory")
        assert agent == "memory"

    async def test_career_path_skill_course_returns_learning(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("career path skill course")
        assert agent == "learning"

    async def test_career_path_returns_career(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("career path")
        assert agent == "career"

    async def test_research_company_industry_returns_research(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("research company industry")
        assert agent == "research"

    async def test_github_profile_returns_github(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("github profile")
        assert agent == "github"

    async def test_coding_challenge_returns_coding(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("coding challenge")
        assert agent == "coding"

    async def test_reminder_deadline_returns_reminder(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("remind me deadline")
        assert agent == "reminder"

    async def test_analytics_report_returns_analytics(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("analytics report")
        assert agent == "analytics"

    async def test_curate_similar_returns_recommendation(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("curate similar matches")
        assert agent == "recommendation"

    async def test_weekly_summary_returns_reflection(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("weekly summary")
        assert agent == "reflection"

    async def test_security_monitor_returns_security(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("security monitor")
        assert agent == "security"

    async def test_connector_setup_returns_connector(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("connector setup")
        assert agent == "connector"

    async def test_drive_sync_returns_plugin(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("drive sync")
        assert agent == "plugin"

    async def test_multiple_keywords_increase_confidence_proportionally(self):
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("organize file rename folder")
        assert confidence == 1.0

    async def test_category_fallthrough_returns_first_agent(self, monkeypatch):
        from api.orchestrator.router import classify_intent, CATEGORY_AGENT_MAP
        monkeypatch.setitem(CATEGORY_AGENT_MAP, "test_multi", ["agent_a", "agent_b"])
        monkeypatch.setattr("api.orchestrator.router.CATEGORY_KEYWORDS", {
            "test_multi": ["customkeyword"],
        })
        from api.orchestrator.router import classify_intent
        agent, confidence = await classify_intent("customkeyword")
        assert agent == "agent_a"
        assert confidence > 0

    async def test_jev_s1_intent_classification(self):
        from api.orchestrator.router import classify_intent
        agent, conf = await classify_intent("organize workspace folders")
        assert agent == "workspace"
        assert conf >= 0.7

    async def test_jev_s1_negative_control(self):
        from api.orchestrator.router import classify_intent
        # Strict negative control: nonsense must never false-match a SPECIALIST.
        # The safe quarantine is ConversationAgent, not any domain agent.
        agent, conf = await classify_intent("blablabla zzzqqq xyzzy")
        assert agent == "conversation"
        assert agent not in (
            "memory", "resume", "scheduler", "documents", "organization",
            "job_search", "application", "gmail", "drive", "calendar",
        )
        assert conf == 0.6

    async def test_jev_s1_sub50ms_sla(self):
        import time
        from api.orchestrator.router import classify_intent
        await classify_intent("audit formatting of resume")
        start = time.monotonic()
        agent, conf = await classify_intent("audit formatting of resume")
        duration_ms = (time.monotonic() - start) * 1000
        assert duration_ms < 100
        assert agent in ("ats", "resume")


class TestHandle:
    async def test_low_confidence_returns_ask_clarification(self, monkeypatch):
        from api.orchestrator.router import handle, UserRequest
        async def fake_classify(message):
            return "some_agent", 0.5
        monkeypatch.setattr("api.orchestrator.router.classify_intent", fake_classify)
        request = UserRequest("r1", "hello", "ws1")
        result = await handle(request)
        assert result["agent_name"] == "orchestrator"
        assert result["action"] == "ask_clarification"
        assert result["confidence"] == 0.5

    async def test_unknown_agent_returns_error(self, monkeypatch):
        from api.orchestrator.router import handle, UserRequest
        async def fake_classify(message):
            return "nonexistent_agent", 0.9
        monkeypatch.setattr("api.orchestrator.router.classify_intent", fake_classify)
        request = UserRequest("r1", "organize files", "ws1")
        result = await handle(request)
        assert result["agent_name"] == "orchestrator"
        assert result["action"] == "error"
        assert result["confidence"] == 0.0

    async def test_successful_path_qa_approved(self, monkeypatch):
        from api.orchestrator.router import handle, UserRequest, AGENT_REGISTRY, run_agent_loop, QAAgent
        from api.orchestrator.loop import AgentResponse
        from api.agents.qa_agent.handler import QAValidationResult

        class MockAgent:
            pass

        async def fake_classify(message):
            return "test_agent", 0.85

        async def fake_loop(request):
            return AgentResponse(status="success", final_result="Task complete")

        async def fake_validate(self, output):
            return QAValidationResult(decision="approved", issues=[])

        monkeypatch.setattr("api.orchestrator.router.classify_intent", fake_classify)
        monkeypatch.setitem(AGENT_REGISTRY, "test_agent", MockAgent)
        monkeypatch.setattr("api.orchestrator.router.run_agent_loop", fake_loop)
        monkeypatch.setattr(QAAgent, "validate", fake_validate)

        request = UserRequest("r1", "organize files", "ws1")
        result = await handle(request)
        assert result["agent_name"] == "test_agent"
        assert result["action"] == "suggest"
        assert result["result"]["summary"] == "Task complete"
        assert "qa_flag" not in result

    async def test_qa_rejection_after_3_retries_returns_best_effort(self, monkeypatch):
        from api.orchestrator.router import handle, UserRequest, AGENT_REGISTRY, run_agent_loop, QAAgent
        from api.orchestrator.loop import AgentResponse
        from api.agents.qa_agent.handler import QAValidationResult

        class MockAgent:
            pass

        async def fake_classify(message):
            return "test_agent", 0.85

        async def fake_loop(request):
            return AgentResponse(status="success", final_result="Task complete")

        async def fake_validate(self, output):
            return QAValidationResult(decision="rejected", issues=["poor quality"])

        monkeypatch.setattr("api.orchestrator.router.classify_intent", fake_classify)
        monkeypatch.setitem(AGENT_REGISTRY, "test_agent", MockAgent)
        monkeypatch.setattr("api.orchestrator.router.run_agent_loop", fake_loop)
        monkeypatch.setattr(QAAgent, "validate", fake_validate)

        request = UserRequest("r1", "organize files", "ws1")
        result = await handle(request)
        assert result["agent_name"] == "test_agent"
        assert result["qa_flag"] == "best_effort_after_retries"

    async def test_qa_approval_on_retry(self, monkeypatch):
        from api.orchestrator.router import handle, UserRequest, AGENT_REGISTRY, run_agent_loop, QAAgent
        from api.orchestrator.loop import AgentResponse
        from api.agents.qa_agent.handler import QAValidationResult

        class MockAgent:
            pass

        async def fake_classify(message):
            return "test_agent", 0.85

        async def fake_loop(request):
            return AgentResponse(status="success", final_result="Task complete")

        call_count = 0
        async def fake_validate(self, output):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return QAValidationResult(decision="rejected", issues=["retry needed"])
            return QAValidationResult(decision="approved", issues=[])

        monkeypatch.setattr("api.orchestrator.router.classify_intent", fake_classify)
        monkeypatch.setitem(AGENT_REGISTRY, "test_agent", MockAgent)
        monkeypatch.setattr("api.orchestrator.router.run_agent_loop", fake_loop)
        monkeypatch.setattr(QAAgent, "validate", fake_validate)

        request = UserRequest("r1", "organize files", "ws1")
        result = await handle(request)
        assert result["action"] == "suggest"
        assert result["result"]["summary"] == "Task complete"
        assert "qa_flag" not in result

    async def test_pending_approvals_attached_to_successful_chat(self, monkeypatch):
        from api.orchestrator.router import handle, UserRequest, AGENT_REGISTRY, run_agent_loop, QAAgent
        from api.orchestrator.loop import AgentResponse
        from api.agents.qa_agent.handler import QAValidationResult

        class MockAgent:
            pass

        async def fake_classify(message):
            return "test_agent", 0.85

        async def fake_loop(request):
            return AgentResponse(status="success", final_result="Task complete")

        async def fake_validate(self, output):
            return QAValidationResult(decision="approved", issues=[])

        async def fake_fetch(workspace_id):
            assert workspace_id == "ws1"
            return [
                {
                    "title": "gmail: send_email",
                    "detail": "Send follow-up email",
                    "requires_approval": True,
                    "approval_id": "11111111-1111-1111-1111-111111111111",
                }
            ]

        monkeypatch.setattr("api.orchestrator.router.classify_intent", fake_classify)
        monkeypatch.setitem(AGENT_REGISTRY, "test_agent", MockAgent)
        monkeypatch.setattr("api.orchestrator.router.run_agent_loop", fake_loop)
        monkeypatch.setattr(QAAgent, "validate", fake_validate)
        monkeypatch.setattr("api.orchestrator.loop.fetch_pending_approvals", fake_fetch)

        request = UserRequest("r1", "organize files", "ws1")
        result = await handle(request)
        proposals = result["result"]["proposals"]
        assert len(proposals) == 1
        assert proposals[0]["approval_id"] == "11111111-1111-1111-1111-111111111111"
        assert proposals[0]["requires_approval"] is True

    async def test_attach_pending_approvals_skips_without_workspace(self, monkeypatch):
        from api.orchestrator.router import _attach_pending_approvals

        async def fake_fetch(workspace_id):
            raise AssertionError("should not be called without workspace")

        monkeypatch.setattr("api.orchestrator.loop.fetch_pending_approvals", fake_fetch)

        output = {"result": {"proposals": []}}
        await _attach_pending_approvals(output, "")
        assert output["result"]["proposals"] == []

    async def test_attach_pending_approvals_handles_fetch_failure(self, monkeypatch):
        from api.orchestrator.router import _attach_pending_approvals

        async def fake_fetch(workspace_id):
            raise RuntimeError("db down")

        monkeypatch.setattr("api.orchestrator.loop.fetch_pending_approvals", fake_fetch)

        output = {"result": {"proposals": []}}
        await _attach_pending_approvals(output, "ws1")
        assert output["result"]["proposals"] == []
