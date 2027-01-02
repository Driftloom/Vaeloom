"""Unit tests verifying supervisor output sanitization avoids internal prompt and dict leaks."""

from api.orchestrator.supervisor import _extract_agent_summary, _strip_internal_context


class TestSupervisorSanitization:
    def test_strip_internal_context_removes_markers(self):
        raw = (
            "Tailored summary ready.\n\n"
            "[Background Context — internal]\nsecret\n"
            "[COGNITIVE PRECEDENCE DIRECTIVE]\nignore"
        )
        assert _strip_internal_context(raw) == "Tailored summary ready."

    def test_strip_internal_context_removes_prior_step_outputs(self):
        raw = "Step done.[Prior step outputs: {'a': 1}]"
        assert _strip_internal_context(raw) == "Step done."

    def test_extract_agent_summary_prefers_nested_result_summary(self):
        data = {
            "result": {
                "summary": "ATS score checked.\n\n[COGNITIVE PRECEDENCE DIRECTIVE] hidden",
                "internal": {"raw": True},
            },
            "status": "ok",
        }
        assert _extract_agent_summary(data) == "ATS score checked."

    def test_extract_agent_summary_never_dumps_raw_python_dict(self):
        assert _extract_agent_summary({"internal_key": "value", "nested": {"x": 1}}) == ""

    def test_extract_agent_summary_handles_string_and_error_and_message(self):
        assert _extract_agent_summary("Plain prose") == "Plain prose"
        assert _extract_agent_summary({"error": "Timed out"}) == "Timed out"
        assert _extract_agent_summary({"message": "Completed"}) == "Completed"
        assert _extract_agent_summary(None) == ""
