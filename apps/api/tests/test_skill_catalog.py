import hashlib
import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from api.config import settings
from api.models.schema import WorkspaceCapability
from api.services.skill_catalog_service import (
    CATALOG_BY_NAME,
    CATALOG_BY_SLUG,
    LEGACY_BUNDLED_DOC_SHA256S,
    SKILL_CATALOG,
    TRUST_CLASSES,
    get_catalog_entry,
    normalize_bundled_skill_config,
    resolve_skill_markdown,
    tool_scope_vocabulary,
    validate_skill_document,
)

LEGACY_ORIGIN_RESUME_QUANTIFIER_DOC = (
    "# Resume Quantifier & Metric Extraction Framework\n\n"
    "## Mission\n"
    "Identify unmeasured tasks in candidate resumes and systematically extract or estimate truthful metrics (cost, time, scale, volume, percentage improvement).\n\n"
    "## Operating Rules\n"
    "1. Metric Discovery Probing: Ask targeted probing questions to uncover scale (team size, user count, query volume, request latency, budget).\n"
    "2. Conservative Estimation Modeling: When exact numbers are unknown, calculate conservative, defensible estimates based on known baselines.\n"
    "3. Scale & Baseline Grounding: Always frame metrics against a clear baseline (e.g., 'reduced latency from 450ms to 120ms').\n"
    "4. Business Impact Connection: Link technical engineering tasks directly to business value (revenue, cost, efficiency, compliance).\n"
    "5. Anti-Fabrication Guarantee: Never guess or invent numbers; mark estimated metrics with clear defensible methodologies.\n"
    "6. Strict Scope Discipline: Operates under authorized tool scope `memory.read` to review candidate experience records.\n\n"
    "## Triggers\n"
    "Use when requests contain: resume quantifier, add metrics to resume, quantify achievements, quantify bullet points, estimate resume numbers.\n\n"
    "## Output Contract\n"
    "Produces a Metric Discovery Audit with proposed questions, conservative estimation models, and quantified bullet revisions. Scope for this skill is `memory.read`.\n"
)

LEGACY_ORIGIN_RESUME_BULLET_WRITER_DOC = (
    "# Resume Bullet Writer & Google XYZ Impact Engine\n\n"
    "## Mission\n"
    "Transform weak, task-oriented resume bullets into achievement-focused, metric-driven statements using Google's XYZ formula and active power verbs.\n\n"
    "## Operating Rules\n"
    "1. Strict Google XYZ Architecture: Format bullets as 'Accomplished [X] as measured by [Y] by doing [Z]'.\n"
    "2. Active Power Verb Commencement: Begin every bullet with a high-impact, active past-tense verb (e.g., Architected, Spearheaded, Optimized, Accelerated).\n"
    "3. Mandatory Metric Quantification: Require specific numbers, percentages, time savings, or dollar amounts in every bullet.\n"
    "4. Zero Empty Buzzwords: Eliminate passive duty phrases ('responsible for', 'assisted with', 'worked on', 'helped to').\n"
    "5. Single-Concept Conciseness: Keep bullets tightly focused on one concrete outcome spanning 1 to 2 lines.\n"
    "6. Strict Grounding in Candidate Vault: Never invent metrics; extract authentic numbers from workspace records (`memory.read`).\n\n"
    "## Triggers\n"
    "Use when requests contain: resume bullet writer, write resume bullets, rewrite bullets, bullet points, resume bullet generator.\n\n"
    "## Output Contract\n"
    "Produces Before & After bullet transformation tables, extracted metric breakdowns, and copy-ready updated bullet points. Scope for this skill is `memory.read`.\n"
)

LEGACY_ORIGIN_RESUME_OPTIMIZATION_DOC = (
    "# Resume Bullet Optimization & Google XYZ Playbook\n\n"
    "## Mission\n"
    "Transform weak, passive, duty-focused job descriptions into compelling, metric-driven achievement statements using the Google XYZ formula (\"Accomplished [X] as measured by [Y], by doing [Z]\") and the Harvard OCS action verb framework. Maximize recruiter conversion and hiring manager engagement while preserving absolute factual integrity without fabricating ungrounded claims.\n\n"
    "## Operating Rules\n"
    "1. Google XYZ Syntactic Mandate: Every bullet point must adhere to the structural pattern: \"Accomplished [X] as measured by [Y], by doing [Z]\" or active front-loaded variations.\n"
    "2. Elimination of Passive Responsibility Phrasing: Strictly ban phrases like \"Responsible for\", \"Assisted with\", \"Worked on\", \"Tasked with\", \"Helped team\". Replace them with high-agency Tier-1 power verbs.\n"
    "3. Metric Grounding & Non-Fabrication: Never invent numerical metrics, revenue figures, percentage improvements, or dollar amounts that the user has not confirmed. When a metric is missing, generate targeted discovery prompts.\n"
    "4. Context-Action-Result Balance: Ensure each bullet concisely delivers all three components: the business context or problem, the technical/operational action taken by the candidate, and the measurable business outcome.\n"
    "5. Technical Specificity & Toolchain Context: Embed concrete technical tools, frameworks, languages, and architecture paradigms directly into the execution clause [Z].\n"
    "6. Brevity & Visual Density: Constrain bullet length to 1 to 2 lines (maximum 35-45 words per bullet). Eliminate filler adjectives.\n"
    "7. Scope & Seniority Calibration: Calibrate bullet complexity to target seniority level (L3-L4 tactical vs L5-L7 architectural and organizational force multiplication).\n"
    "8. Recruiter Readability Scoring: Assess each bullet on a 5-dimension rubric (Agency, Metric Rigor, Technical Depth, Brevity, Scope). Produce a quantifiable improvement delta.\n\n"
    "## Triggers\n"
    "Use when requests contain: resume optimization, bullet rewrite, xyz formula, improve resume bullets, or quantify achievements.\n\n"
    "## Output Contract\n"
    "Produce a structured markdown transformation package with Bullet-by-Bullet Comparison Table, Metric Discovery Open Questions, Power Verb Diversity Audit, and Recruiter Readability Scorecard. Scope for this skill is `memory.read`.\n"
)

LEGACY_WEB_SEED_RESUME_OPTIMIZATION_DOC = (
    "# Resume Bullet Optimization\n\n"
    "## Mission\n"
    "Transform passive job task descriptions into quantified, high-impact accomplishment bullets that highlight candidate engineering ownership and business outcomes without exaggerating achievements.\n\n"
    "## Operating Rules\n"
    "1. Ingest raw experience bullets and evaluate each against the Google XYZ formula: Accomplished [X], as measured by [Y], by doing [Z].\n"
    '2. Replace passive verbs and duty descriptions ("responsible for", "helped with") with decisive leadership and engineering power verbs (Architected, Spearheaded, Refactored, Streamlined).\n'
    "3. Extract and amplify verifiable quantitative metrics (throughput, latency, error reduction, revenue, cost savings, user scale) for every project bullet.\n"
    "4. Align rewritten bullets directly with target job description competencies while preserving 100% factual accuracy from the candidate's actual work history.\n"
    "5. Prevent keyword stuffing by integrating technical competencies naturally into execution context rather than appending isolated keyword lists.\n"
    "6. Provide side-by-side Before vs. After comparisons with an Impact Delta rating explaining why the revision elevates candidate competitiveness.\n\n"
    "## Triggers\n"
    "Use when the request contains optimize resume, tailor bullets, xyz formula, or rewrite bullet.\n\n"
    "## Output Contract\n"
    "Markdown table contrasting original bullets with optimized XYZ revisions, accompanied by metric explanations, power verb improvements, and estimated impact gain. Scope for this skill is `memory.read`.\n"
)

LEGACY_WEB_SEED_CAREER_COACHING_DOC = (
    "# Career Coaching & Strategy\n\n"
    "## Mission\n"
    "Guide candidates through strategic career trajectory modeling, milestone planning, promotion readiness assessments, and interview behavioral preparation anchored on objective market standards.\n\n"
    "## Operating Rules\n"
    "1. Ingest verified candidate career history, project artifacts, and target role level (e.g., L4 to L6, IC to Staff) from workspace memory.\n"
    "2. Benchmark career competencies against industry engineering ladders, identifying critical technical, execution, and leadership gaps.\n"
    "3. Formulate structured 30-60-90 day milestone roadmaps with measurable deliverables to substantiate readiness for target promotions or transitions.\n"
    "4. Convert candidate experience highlights into high-impact STAR (Situation, Task, Action, Result) narratives suitable for senior behavioral screens.\n"
    "5. Provide actionable executive presence guidance, communication framing, and cross-functional influence strategies.\n"
    "6. Anchor all compensation expectations and level recommendations on empirical market percentiles (Levels.fyi, Blind) rather than arbitrary estimations.\n\n"
    "## Triggers\n"
    "Use when the request contains career coaching, career strategy, promotion readiness, or career path.\n\n"
    "## Output Contract\n"
    "Markdown analysis detailing candidate current-vs-target leveling matrix, identified skill gaps with priority rankings, 90-day execution milestones, and behavioral talking points. Scope for this skill is `memory.read`.\n"
)

VALID_SKILL_DOC = """# Contract Reviewer

## Mission
Check a workspace contract for internal contradictions and report each one with
the clause that contradicts which other clause.

## Operating Rules
1. Every finding names both conflicting clauses by identifier.
2. Never infer a clause that is not in the document.
3. Report at least the sections the caller named, then the rest in document order.

## Triggers
contract review, find contradictions.

## Output Contract
Markdown table: clause A / clause B / contradiction / severity. Scope for this
skill is `memory.read`.
"""

VALID_SKILL_CONFIG = {
    "tags": ["Review", "Contracts"],
    "required_scope": "memory.read",
    "markdown_doc": VALID_SKILL_DOC,
    "autonomy": "suggest",
}


async def _signup_workspace(client: AsyncClient, label: str) -> tuple[dict, str]:
    email = f"skillcat_{label}_{uuid.uuid4().hex[:8]}@test.com"
    res = await client.post(
        "/api/v1/auth/signup",
        json={"email": email, "password": "TestPassword123!", "name": f"{label} Tester"},
    )
    assert res.status_code == 201, res.text
    token = res.json()["access_token"]
    ws = await client.post(
        "/api/v1/workspaces",
        json={"name": f"{label} Workspace"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ws.status_code == 201, ws.text
    workspace_id = ws.json()["id"]
    headers = {"Authorization": f"Bearer {token}", "X-Workspace-Id": workspace_id}
    return headers, workspace_id


async def _create_skill(client: AsyncClient, headers: dict, name: str, config: dict) -> str:
    res = await client.post(
        "/api/v1/capabilities",
        json={
            "name": name,
            "category": "skill",
            "description": f"Skill {name}",
            "version": "1.0.0",
            "config": config,
        },
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


class TestCatalogIntegrity:
    """Unit-level guarantees about the catalog itself, no HTTP involved."""

    def test_catalog_has_twenty_eight_bundled_skills(self):
        # 28, down from 39. Eleven engineering-tooling entries were removed:
        # acceptance-criteria-review, accessibility-testing, agent-building,
        # agentic-workflows, autoplan, check-work, deep-learning-rag-evals,
        # frontend-design, llm-engineering, system-design and ui-ux-pro-max.
        # They describe how to build and review software, not how to advance
        # someone's career, so they did not belong in a product capability
        # catalogue exposed to end users.
        #
        # The pin stays because an accidental add or delete is exactly the
        # regression worth catching; it is updated deliberately when the
        # intended size changes, never to make a failing run green.
        assert len(SKILL_CATALOG) == 28
        assert all(e.bundled is True for e in SKILL_CATALOG)

    def test_catalog_contains_no_engineering_tooling(self):
        removed = {
            "acceptance-criteria-review",
            "accessibility-testing",
            "agent-building",
            "agentic-workflows",
            "autoplan",
            "check-work",
            "deep-learning-rag-evals",
            "frontend-design",
            "llm-engineering",
            "system-design",
            "ui-ux-pro-max",
        }
        slugs = {e.slug for e in SKILL_CATALOG}
        assert slugs & removed == set()

    def test_on_disk_skills_are_all_in_the_catalog(self):
        """No orphaned skill on disk.

        The catalog is the source of truth -- each entry carries its
        markdown_doc inline -- and only three of the 28 have a
        skills/claude mirror. That asymmetry is intentional, so this asserts in
        the direction that is actually load-bearing: anything present on disk
        must be a real catalog entry. A skill shipped to disk that the catalog
        does not know about is a document no user can reach and no CI step
        validates.
        """
        disk_root = Path(__file__).resolve().parents[3] / "skills" / "claude"
        if not disk_root.is_dir():
            pytest.skip("skills/claude not present in this checkout")
        on_disk = {p.name.replace("_", "-") for p in disk_root.iterdir() if p.is_dir()}
        catalog = {e.slug for e in SKILL_CATALOG}
        assert on_disk <= catalog, f"skills on disk absent from catalog: {on_disk - catalog}"

    def test_catalog_is_career_facing(self):
        """Every remaining entry must be about job-seeking, not about building."""
        career_terms = (
            "resume",
            "cv",
            "job",
            "career",
            "interview",
            "salary",
            "offer",
            "linkedin",
            "application",
            "cover letter",
            "ats",
            "reference",
            "portfolio",
            "negotiat",
            # cold-email-writer reaches hiring managers and founders. That is
            # as career-facing as a resume writer, just phrased differently.
            "hiring",
            "outreach",
        )
        for entry in SKILL_CATALOG:
            haystack = f"{entry.slug} {entry.name} {entry.description}".lower()
            assert any(term in haystack for term in career_terms), (
                f"{entry.slug} is not career-facing: {entry.description[:80]}"
            )

    def test_slugs_are_unique_and_non_empty(self):
        slugs = [e.slug for e in SKILL_CATALOG]
        assert len(set(slugs)) == len(slugs)
        assert all(s.strip() for s in slugs)

    def test_every_entry_has_a_non_empty_markdown_doc_with_mission(self):
        for entry in SKILL_CATALOG:
            assert entry.markdown_doc.strip(), entry.slug
            assert "## Mission" in entry.markdown_doc, entry.slug
            assert "## Operating Rules" in entry.markdown_doc, entry.slug

    def test_every_required_scope_is_in_the_real_tool_vocabulary(self):
        vocab = tool_scope_vocabulary()
        assert len(vocab) >= 20
        for entry in SKILL_CATALOG:
            assert entry.required_scope in vocab, (entry.slug, entry.required_scope)

    def test_no_fabricated_scopes(self):
        """Scopes that never existed in the tool registry must not come back."""
        forbidden = {
            "system.observe",
            "browser.scrape",
            "plugin.execute",
            "connector.mcp.execute",
            "mcp.read",
            "mcp.workspace.write",
            "resumes.write",
            "document.compile",
            "ats.analyze",
            "system.execute",
            "telemetry.read",
            "prompts.write",
            "application.draft",
            "approval.create",
            "memory.read,memory.write",
        }
        vocab = tool_scope_vocabulary()
        for entry in SKILL_CATALOG:
            assert entry.required_scope not in forbidden, entry.slug
            assert "," not in entry.required_scope, entry.slug
            assert entry.required_scope in vocab, entry.slug

    def test_trust_class_is_core_trusted_or_community_only(self):
        allowed = {"core_trusted", "community"}
        assert set(TRUST_CLASSES) == allowed
        for entry in SKILL_CATALOG:
            assert entry.trust_class in allowed, entry.slug
            assert entry.trust_class != "first_party", entry.slug

    def test_authors_are_real_vaeloom_attributions(self):
        fabricated = {
            "Antigravity Knowledge Base",
            "GStack Engine",
            "Design Intelligence Engine",
            "Design Lead Studio",
            "Vaeloom Labs",
            "Vaeloom Career Suite",
            "Vaeloom Infra",
        }
        for entry in SKILL_CATALOG:
            assert entry.author == "Vaeloom Core Team", entry.slug
            assert entry.author not in fabricated, entry.slug

    def test_catalog_entry_has_no_usage_count_attribute(self):
        for entry in SKILL_CATALOG:
            assert not hasattr(entry, "usage_count"), entry.slug
            assert "usage_count" not in entry.model_dump(), entry.slug

    def test_every_catalog_entry_passes_its_own_validator(self):
        for entry in SKILL_CATALOG:
            result = validate_skill_document(
                markdown_doc=entry.markdown_doc,
                required_scope=entry.required_scope,
                tags=entry.tags,
                entry=entry,
            )
            assert result.violations == [], (entry.slug, [v.model_dump() for v in result.violations])
            assert result.status == "success", entry.slug
            assert result.from_catalog is True

    def test_self_check_violation_is_reported(self):
        """A catalog entry whose doc no longer satisfies its own self-check fails."""
        # Derives the phrase to strip from the entry's own trigger list. It used
        # to hard-code "audit requirements", a phrase belonging to the removed
        # acceptance-criteria-review entry, so the test broke whenever the
        # catalogue was curated.
        entry = CATALOG_BY_SLUG["ats-audit"]
        assert entry.self_check == "triggers-echoed"
        phrase = entry.triggers[0]
        stripped = entry.markdown_doc.replace(phrase, "")
        assert stripped != entry.markdown_doc, "trigger phrase must exist in the doc"
        result = validate_skill_document(
            markdown_doc=stripped,
            required_scope=entry.required_scope,
            tags=entry.tags,
            entry=entry,
        )
        assert result.status == "warning"
        assert [v.rule for v in result.violations] == ["SKILL-CATALOG-SELFCHECK"]
        assert phrase in result.violations[0].message

    def test_resume_directives_align_with_vaeloom_skills_non_fabrication_contract(self):
        """Calibrated resume directives must not teach estimation, filler, or [X]/[Y]/[Z] slots."""
        rq = CATALOG_BY_SLUG["resume-quantifier"]
        rbw = CATALOG_BY_SLUG["resume-bullet-writer"]
        ro = CATALOG_BY_SLUG["resume-optimization"]

        rq_text = f"{rq.description}\n{rq.markdown_doc}"
        assert "conservative estimation" not in rq_text.lower()
        assert "estimate numbers when exact data unavailable" not in rq.description.lower()
        assert "derived arithmetic" in rq.markdown_doc.lower() or "arithmetic on" in rq.markdown_doc.lower()
        assert "under 40 words" in rq.markdown_doc.lower()

        import re

        assert "mandatory metric quantification" not in rbw.markdown_doc.lower()
        assert not re.search(
            r"\b(?:metric|metrics|number|numbers|figure|figures|amounts?)\b[^\n.]{0,60}\bin every bullet\b",
            rbw.markdown_doc.lower(),
        )
        assert "spearheaded" not in rbw.markdown_doc.lower()
        assert "[M]" not in rbw.markdown_doc

        for slug, entry in (("resume-quantifier", rq), ("resume-bullet-writer", rbw), ("resume-optimization", ro)):
            for slot in ("[X]", "[Y]", "[Z]", "[Method]", "[Metric]"):
                assert slot not in entry.markdown_doc, f"{slug} retains template slot {slot}"
            assert len(entry.markdown_doc) <= 2500, f"{slug} condensed directive grew too large ({len(entry.markdown_doc)} chars)"

    def test_resolve_skill_markdown_handles_legacy_edits_and_malformed_configs(self):
        legacy_fixtures = {
            "resume-quantifier": (
                "930cfeee844fa36e1e274d99be85205add51832f848188dc14f7d6fb76d1710a",
                LEGACY_ORIGIN_RESUME_QUANTIFIER_DOC,
            ),
            "resume-bullet-writer": (
                "345e8271d169bc6455787a6434a88ca0833ffc0a13b8d31d475860be3750bf4e",
                LEGACY_ORIGIN_RESUME_BULLET_WRITER_DOC,
            ),
            "resume-optimization": (
                "d1bf70e50794a9e85b81b0e08b9c7866497970fa2f94f5a06c726cce6af76abe",
                LEGACY_ORIGIN_RESUME_OPTIMIZATION_DOC,
            ),
        }

        for slug, (expected_digest, legacy_doc) in legacy_fixtures.items():
            assert expected_digest in LEGACY_BUNDLED_DOC_SHA256S[slug]
            entry = get_catalog_entry(slug)
            assert entry is not None

            # Legacy bundled doc resolves to current catalog doc with is_workspace_authored=False
            resolved, is_authored = resolve_skill_markdown(slug, {"markdown_doc": legacy_doc})
            assert resolved == entry.markdown_doc
            assert is_authored is False

            # CRLF + whitespace-padded legacy doc also resolves cleanly
            padded_crlf_doc = f"  \r\n{legacy_doc.replace(chr(10), chr(13) + chr(10))}\r\n  "
            resolved_padded, is_authored_padded = resolve_skill_markdown(
                slug, {"markdown_doc": padded_crlf_doc}
            )
            assert resolved_padded == entry.markdown_doc
            assert is_authored_padded is False

            # Exact current catalog doc resolves with is_workspace_authored=False
            resolved_cur, is_authored_cur = resolve_skill_markdown(
                slug, {"markdown_doc": entry.markdown_doc}
            )
            assert resolved_cur == entry.markdown_doc
            assert is_authored_cur is False

            # 1-character / minimal customization is preserved verbatim
            custom_doc = f"{entry.markdown_doc}\nCustom rule."
            resolved_custom, is_authored_custom = resolve_skill_markdown(
                slug, {"markdown_doc": custom_doc}
            )
            assert resolved_custom == custom_doc
            assert is_authored_custom is True

            one_char_custom = f"{entry.markdown_doc}!"
            resolved_one_char, is_authored_one_char = resolve_skill_markdown(
                slug, {"markdown_doc": one_char_custom}
            )
            assert resolved_one_char == one_char_custom
            assert is_authored_one_char is True

        # Malformed or empty configs do not raise and return safe fallbacks
        rq_entry = get_catalog_entry("resume-quantifier")
        assert rq_entry is not None
        for cfg in (None, {"markdown_doc": 123}, {"markdown_doc": "   "}):
            assert resolve_skill_markdown("resume-quantifier", cfg) == (rq_entry.markdown_doc, False)
            assert resolve_skill_markdown("nonexistent-custom-skill", cfg) == ("", False)

        # Custom markdown on an unknown slug is preserved as workspace-authored
        assert resolve_skill_markdown("nonexistent-custom-skill", {"markdown_doc": "# Custom\n"}) == (
            "# Custom\n",
            True,
        )

        # normalize_bundled_skill_config drops current/legacy/whitespace-only/malformed markdown_doc
        # while keeping required_scope, tags, autonomy, and custom markdown_doc
        base_meta = {
            "required_scope": "memory.read",
            "tags": ["Resume", "Career"],
            "autonomy": "suggest",
        }
        assert normalize_bundled_skill_config(
            "resume-quantifier", {**base_meta, "markdown_doc": rq_entry.markdown_doc}
        ) == base_meta
        assert normalize_bundled_skill_config(
            "resume-quantifier", {**base_meta, "markdown_doc": LEGACY_ORIGIN_RESUME_QUANTIFIER_DOC}
        ) == base_meta
        assert normalize_bundled_skill_config(
            "resume-quantifier", {**base_meta, "markdown_doc": "   \n\t "}
        ) == base_meta
        assert normalize_bundled_skill_config(
            "resume-quantifier", {**base_meta, "markdown_doc": 123}
        ) == base_meta

        custom_cfg = {**base_meta, "markdown_doc": f"{rq_entry.markdown_doc}\nCustom rule."}
        assert normalize_bundled_skill_config("resume-quantifier", custom_cfg) == custom_cfg
        assert normalize_bundled_skill_config("resume-quantifier", None) == {}

    def test_legacy_bundled_doc_sha256s_covers_all_28_slugs_and_known_digests(self):
        def _sha(doc: str) -> str:
            normalized = doc.replace("\r\n", "\n").replace("\r", "\n").strip()
            return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

        assert len(SKILL_CATALOG) == 28
        assert set(LEGACY_BUNDLED_DOC_SHA256S.keys()) == {e.slug for e in SKILL_CATALOG}
        for entry in SKILL_CATALOG:
            digests = LEGACY_BUNDLED_DOC_SHA256S[entry.slug]
            assert isinstance(digests, frozenset)
            assert _sha(entry.markdown_doc) in digests, entry.slug
            assert all(len(d) == 64 for d in digests), entry.slug

        assert _sha(LEGACY_WEB_SEED_RESUME_OPTIMIZATION_DOC) == (
            "60ce5d3e4233d6266117adfd33b4a83d01aa8fb1fe24ccd222da8cdc7aa662f0"
        )
        assert _sha(LEGACY_WEB_SEED_CAREER_COACHING_DOC) == (
            "4165de665998c56d98e54e476c2793d0bf55da0a9db5606e1d745c691a4a5dba"
        )

        assert {
            "7fba9c8fea143330b7727f9772f3da2d9be156b6d742dcc8a7f3fd7ea2065a3a",
            "d1bf70e50794a9e85b81b0e08b9c7866497970fa2f94f5a06c726cce6af76abe",
            "60ce5d3e4233d6266117adfd33b4a83d01aa8fb1fe24ccd222da8cdc7aa662f0",
        } <= LEGACY_BUNDLED_DOC_SHA256S["resume-optimization"]
        assert {
            "640e898529f6e60774a62b350163f7229f61758faf97ffc14aec2147f430fb7a",
            "4165de665998c56d98e54e476c2793d0bf55da0a9db5606e1d745c691a4a5dba",
        } <= LEGACY_BUNDLED_DOC_SHA256S["career-coaching"]
        assert {
            "a4e2037de7c51c9354799033699e1749019fd93e48e4f4e810fd76f1c803f228",
            "930cfeee844fa36e1e274d99be85205add51832f848188dc14f7d6fb76d1710a",
        } <= LEGACY_BUNDLED_DOC_SHA256S["resume-quantifier"]
        assert {
            "2fc87cf5296eed980e1659d6a0fa0cd46fe349b2285ac185aabaaac9307d070d",
            "345e8271d169bc6455787a6434a88ca0833ffc0a13b8d31d475860be3750bf4e",
        } <= LEGACY_BUNDLED_DOC_SHA256S["resume-bullet-writer"]

    def test_resolve_skill_markdown_resolves_web_fallback_seed_documents(self):
        for slug, seed_doc in (
            ("resume-optimization", LEGACY_WEB_SEED_RESUME_OPTIMIZATION_DOC),
            ("career-coaching", LEGACY_WEB_SEED_CAREER_COACHING_DOC),
        ):
            entry = get_catalog_entry(slug)
            assert entry is not None

            resolved, is_authored = resolve_skill_markdown(slug, {"markdown_doc": seed_doc})
            assert resolved == entry.markdown_doc
            assert is_authored is False

            padded = f" \r\n{seed_doc.replace(chr(10), chr(13) + chr(10))}\r\n "
            resolved_padded, is_authored_padded = resolve_skill_markdown(
                slug, {"markdown_doc": padded}
            )
            assert resolved_padded == entry.markdown_doc
            assert is_authored_padded is False

            edited = f"{seed_doc}!"
            assert resolve_skill_markdown(slug, {"markdown_doc": edited}) == (edited, True)

    def test_resolve_skill_markdown_handles_simulated_future_catalog_evolution(self, monkeypatch):
        cc_baseline = CATALOG_BY_SLUG["career-coaching"]
        rq_baseline = CATALOG_BY_SLUG["resume-quantifier"]

        cc_vnext_doc = f"{cc_baseline.markdown_doc}\n## Simulated vNext\nCareer rubric vNext."
        rq_vnext_doc = f"{rq_baseline.markdown_doc}\n## Simulated vNext\nQuantifier rubric vNext."

        cc_vnext = cc_baseline.model_copy(update={"markdown_doc": cc_vnext_doc, "version": "9.9.0"})
        rq_vnext = rq_baseline.model_copy(update={"markdown_doc": rq_vnext_doc, "version": "9.9.0"})

        monkeypatch.setitem(CATALOG_BY_SLUG, "career-coaching", cc_vnext)
        monkeypatch.setitem(CATALOG_BY_NAME, cc_baseline.name, cc_vnext)
        monkeypatch.setitem(CATALOG_BY_SLUG, "resume-quantifier", rq_vnext)
        monkeypatch.setitem(CATALOG_BY_NAME, rq_baseline.name, rq_vnext)

        # Career coaching: PR #122 baseline (640e8985...), web fallback (4165de66...), and omitted-doc row
        for stored_cfg in (
            {"markdown_doc": cc_baseline.markdown_doc},
            {"markdown_doc": LEGACY_WEB_SEED_CAREER_COACHING_DOC},
            {},
        ):
            assert resolve_skill_markdown("career-coaching", stored_cfg) == (cc_vnext_doc, False)

        # 1-char edit remains preserved as workspace-authored
        cc_edit = f"{cc_baseline.markdown_doc}!"
        assert resolve_skill_markdown("career-coaching", {"markdown_doc": cc_edit}) == (
            cc_edit,
            True,
        )

        # Resume quantifier: PR #122 baseline (a4e2037d...), legacy origin (930cfeee...), and omitted-doc row
        for stored_cfg in (
            {"markdown_doc": rq_baseline.markdown_doc},
            {"markdown_doc": LEGACY_ORIGIN_RESUME_QUANTIFIER_DOC},
            {},
        ):
            assert resolve_skill_markdown("resume-quantifier", stored_cfg) == (rq_vnext_doc, False)

        rq_edit = f"{rq_baseline.markdown_doc}!"
        assert resolve_skill_markdown("resume-quantifier", {"markdown_doc": rq_edit}) == (
            rq_edit,
            True,
        )

    def test_normalize_bundled_skill_config_non_mutation_and_unknown_slug_passthrough(self):
        ro_meta = {
            "required_scope": "memory.read",
            "tags": ["Resume"],
            "autonomy": "suggest",
        }
        original_ro = {**ro_meta, "markdown_doc": LEGACY_WEB_SEED_RESUME_OPTIMIZATION_DOC}
        snapshot_ro = dict(original_ro)
        normalized_ro = normalize_bundled_skill_config("resume-optimization", original_ro)
        assert normalized_ro == ro_meta
        assert original_ro == snapshot_ro

        cc_original = {**ro_meta, "markdown_doc": LEGACY_WEB_SEED_CAREER_COACHING_DOC}
        cc_snapshot = dict(cc_original)
        assert normalize_bundled_skill_config("career-coaching", cc_original) == ro_meta
        assert cc_original == cc_snapshot

        custom_cfg = {**ro_meta, "markdown_doc": "# Custom rule\n"}
        custom_snapshot = dict(custom_cfg)
        custom_result = normalize_bundled_skill_config("career-coaching", custom_cfg)
        assert custom_result == custom_cfg
        assert custom_result is not custom_cfg
        assert custom_cfg == custom_snapshot

        for non_bundled_cfg in (
            {"required_scope": "memory.read", "markdown_doc": "# Local\n"},
            {"required_scope": "memory.read", "markdown_doc": "   "},
        ):
            before = dict(non_bundled_cfg)
            res = normalize_bundled_skill_config("nonexistent-custom-skill", non_bundled_cfg)
            assert res == non_bundled_cfg
            assert res is not non_bundled_cfg
            assert non_bundled_cfg == before


class TestSkillValidator:
    """Direct validator tests, including an exact violation list."""

    def test_valid_document_is_success_with_no_violations(self):
        result = validate_skill_document(
            markdown_doc=VALID_SKILL_DOC,
            required_scope="memory.read",
            tags=["Review"],
        )
        assert result.status == "success"
        assert result.violations == []
        assert result.rules_checked == 8
        assert result.from_catalog is False

    def test_exact_violation_list_for_a_known_bad_document(self):
        bad = "\n".join(
            [
                "# Broken Skill",
                "",
                "## Operating Rules",
                "1. Do the thing. TODO write the rest",
                "2. Also {{placeholder}} the other thing",
                "",
                "## Triggers",
                "nothing",
            ]
        )
        result = validate_skill_document(
            markdown_doc=bad,
            required_scope="system.observe",
            tags=[],
        )
        assert result.status == "error"
        assert [(v.rule, v.line, v.severity) for v in result.violations] == [
            ("SKILL-DOC-MISSION", None, "hard"),
            ("SKILL-DOC-OUTPUT-CONTRACT", None, "soft"),
            ("SKILL-TAGS-PRESENT", None, "hard"),
            ("SKILL-SCOPE-VOCABULARY", None, "hard"),
            ("SKILL-PLACEHOLDER", 4, "hard"),
            ("SKILL-PLACEHOLDER", 5, "hard"),
        ]
        assert "system.observe" in result.violations[3].message

    def test_empty_document_reports_presence_rule(self):
        result = validate_skill_document(markdown_doc="   ", required_scope="memory.read", tags=["x"])
        assert result.status == "error"
        assert "SKILL-DOC-PRESENT" in [v.rule for v in result.violations]

    def test_missing_mission_is_a_violation(self):
        doc = VALID_SKILL_DOC.replace("## Mission", "## Purpose")
        result = validate_skill_document(markdown_doc=doc, required_scope="memory.read", tags=["x"])
        assert result.status == "error"
        assert "SKILL-DOC-MISSION" in [v.rule for v in result.violations]

    def test_soft_only_violation_yields_warning(self):
        doc = VALID_SKILL_DOC.replace("## Output Contract", "## Notes")
        result = validate_skill_document(markdown_doc=doc, required_scope="memory.read", tags=["x"])
        assert result.status == "warning"
        assert [v.rule for v in result.violations] == ["SKILL-DOC-OUTPUT-CONTRACT"]
        assert result.violations[0].severity == "soft"

    def test_catalog_self_check_adds_a_ninth_rule(self):
        entry = get_catalog_entry("ats-audit")
        result = validate_skill_document(
            markdown_doc=entry.markdown_doc,
            required_scope=entry.required_scope,
            tags=entry.tags,
            entry=entry,
        )
        assert result.rules_checked == 9


class TestCatalogEndpoint:
    async def test_catalog_requires_authentication(self, client: AsyncClient):
        res = await client.get("/api/v1/capabilities/catalog")
        assert res.status_code == 401

    async def test_catalog_returns_at_least_twelve_skills(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "catalog")
        res = await client.get("/api/v1/capabilities/catalog", headers=headers)
        assert res.status_code == 200
        entries = res.json()
        assert len(entries) == 28
        assert len(entries) >= 12
        assert {e["slug"] for e in entries} == {e.slug for e in SKILL_CATALOG}

    async def test_catalog_is_not_swallowed_by_the_cap_id_route(self, client: AsyncClient):
        """`catalog` must never be parsed as a capability UUID."""
        headers, _ = await _signup_workspace(client, "route")
        res = await client.get("/api/v1/capabilities/catalog", headers=headers)
        assert res.status_code == 200
        assert isinstance(res.json(), list)

    async def test_catalog_entries_expose_the_documented_wire_shape(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "wire")
        res = await client.get("/api/v1/capabilities/catalog?category=skill", headers=headers)
        assert res.status_code == 200
        expected_keys = {
            "slug", "name", "description", "tags", "version", "author",
            "required_scope", "autonomy", "trust_class", "triggers",
            "markdown_doc", "bundled", "self_check",
        }
        for entry in res.json():
            assert set(entry.keys()) == expected_keys
            assert "usage_count" not in entry
            assert "## Mission" in entry["markdown_doc"]

    async def test_catalog_rejects_an_unknown_category(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "unknowncat")
        res = await client.get("/api/v1/capabilities/catalog?category=plugin", headers=headers)
        assert res.status_code == 200
        assert res.json() == []

    async def test_merged_list_marks_uninstalled_catalog_entries(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "merged")
        await _create_skill(client, headers, "ats-audit", dict(VALID_SKILL_CONFIG))

        res = await client.get(
            "/api/v1/capabilities?category=skill&include_catalog=true", headers=headers
        )
        assert res.status_code == 200
        items = res.json()
        assert len(items) == 28

        installed = [i for i in items if i["installed"]]
        browsable = [i for i in items if not i["installed"]]
        assert len(installed) == 1
        # 27 of 28 catalog entries, the one installed above being the exception.
        assert len(browsable) == 27

        row = installed[0]
        assert row["name"] == "ats-audit"
        assert row["id"] is not None
        assert row["workspace_id"] == workspace_id
        assert row["enabled"] is True
        assert row["usage_count"] == 0
        assert row["last_used_at"] is None
        # The row was created with a workspace-supplied `markdown_doc`, so the
        # runtime quarantines it as workspace-authored regardless of the row
        # name matching a bundled catalog slug (`skill_injection.py`
        # _build_enabled_skill). Reporting `core_trusted` here made the API's
        # trust badge describe a document the runtime would not trust.
        assert row["trust_class"] == "community"
        assert "## Mission" in row["markdown_doc"]

        for item in browsable:
            assert item["id"] is None
            assert item["workspace_id"] is None
            assert item["enabled"] is False
            assert item["installed"] is False
            assert item["usage_count"] == 0
            assert item["trust_class"] in TRUST_CLASSES

    async def test_merged_list_is_disabled_without_include_catalog(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "noinclude")
        res = await client.get("/api/v1/capabilities?category=skill", headers=headers)
        assert res.status_code == 200
        assert res.json() == []

    async def test_merged_list_ignores_catalog_for_non_skill_categories(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "nonskill")
        res = await client.get(
            "/api/v1/capabilities?category=tool&include_catalog=true", headers=headers
        )
        assert res.status_code == 200
        assert res.json() == []


class TestSkillTestEndpoint:
    async def _test_skill(self, client: AsyncClient, headers: dict, workspace_id: str, name: str):
        return await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": workspace_id,
                "capability_name": name,
                "category": "skill",
                "input_payload": {},
            },
            headers=headers,
        )

    async def test_valid_skill_returns_success_with_no_violations(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "valid")
        await _create_skill(client, headers, "contract-reviewer", dict(VALID_SKILL_CONFIG))

        res = await self._test_skill(client, headers, workspace_id, "contract-reviewer")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "success"
        assert body["executed"] is False
        assert body["validation_errors"] == []
        assert body["result"]["violations"] == []
        assert body["result"]["rules_checked"] == 8
        assert body["result"]["source"] == "workspace"
        assert body["result"]["installed"] is True

    async def test_skill_with_todo_placeholder_is_flagged_with_a_line_number(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "todo")
        config = dict(VALID_SKILL_CONFIG)
        config["markdown_doc"] = VALID_SKILL_DOC.replace(
            "1. Every finding names both conflicting clauses by identifier.",
            "1. Every finding names both conflicting clauses by identifier. TODO expand",
        )
        await _create_skill(client, headers, "todo-skill", config)

        res = await self._test_skill(client, headers, workspace_id, "todo-skill")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "error"
        placeholder = [v for v in body["result"]["violations"] if v["rule"] == "SKILL-PLACEHOLDER"]
        assert len(placeholder) == 1
        assert placeholder[0]["line"] == 8
        assert placeholder[0]["severity"] == "hard"
        assert "line 8" in placeholder[0]["message"]

    async def test_bogus_required_scope_is_flagged(self, client: AsyncClient, db_session):
        """A stored bogus scope is diagnosed, not merely persisted.

        Create and PATCH now both refuse a `required_scope` outside the live
        tool vocabulary, so this state is no longer reachable through the API.
        The rule still matters for rows written before that check existed, so
        the row is planted directly and the diagnostic is proved against it.

        `SKILL-SCOPE-VOCABULARY` is the rule that stops an unrecognised scope
        from failing closed at execution time with a permission error the user
        cannot act on.
        """
        headers, workspace_id = await _signup_workspace(client, "bogusscope")

        created = await _create_skill(client, headers, "bogus-scope-skill", dict(VALID_SKILL_CONFIG))
        cap_id = uuid.UUID(created)

        # Plant the legacy shape directly, exactly as a pre-validation row
        # would look in the column.
        await db_session.execute(
            update(WorkspaceCapability)
            .where(WorkspaceCapability.id == cap_id)
            .values(config={**VALID_SKILL_CONFIG, "required_scope": "system.observe"})
        )
        await db_session.commit()

        res = await self._test_skill(client, headers, workspace_id, "bogus-scope-skill")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "error"
        violations = body["result"]["violations"]
        assert [v["rule"] for v in violations] == ["SKILL-SCOPE-VOCABULARY"]
        assert "system.observe" in violations[0]["message"]
        assert violations[0]["severity"] == "hard"
        assert violations[0]["line"] is None

    async def test_create_refuses_a_scope_outside_the_vocabulary(self, client: AsyncClient):
        """The guard the diagnostic above defends against."""
        headers, _ = await _signup_workspace(client, "scope-guard")
        config = dict(VALID_SKILL_CONFIG)
        config["required_scope"] = "system.observe"

        res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "scope-guard-skill",
                "category": "skill",
                "description": "d",
                "version": "1.0.0",
                "config": config,
            },
            headers=headers,
        )
        assert res.status_code == 400
        detail = res.json()["detail"]
        assert "system.observe" in detail
        assert "memory.read" in detail
        assert "GET /api/v1/capabilities/tools/definitions" in detail

    async def test_patch_refuses_a_scope_outside_the_vocabulary(self, client: AsyncClient):
        """A partial update must not be a way around the create guard."""
        headers, _ = await _signup_workspace(client, "scope-patch-guard")
        cap_id = await _create_skill(
            client, headers, "scope-patch-skill", dict(VALID_SKILL_CONFIG)
        )

        res = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"config": {"required_scope": "system.observe"}},
            headers=headers,
        )
        assert res.status_code == 400
        assert "system.observe" in res.json()["detail"]

        # Negative control: a real scope still updates.
        ok = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"config": {"required_scope": "memory.read"}},
            headers=headers,
        )
        assert ok.status_code == 200

    async def test_create_refuses_an_unknown_autonomy(self, client: AsyncClient):
        """An unknown autonomy is dropped on read, so the row would lie."""
        headers, _ = await _signup_workspace(client, "autonomy-guard")
        config = dict(VALID_SKILL_CONFIG)
        config["autonomy"] = "fully-autonomous"

        res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "autonomy-guard-skill",
                "category": "skill",
                "description": "d",
                "version": "1.0.0",
                "config": config,
            },
            headers=headers,
        )
        assert res.status_code == 400
        assert "fully-autonomous" in res.json()["detail"]

    async def test_create_refuses_an_unknown_trust_class(self, client: AsyncClient):
        """An unknown trust class is shown verbatim as a trust badge."""
        headers, _ = await _signup_workspace(client, "trust-guard")
        config = dict(VALID_SKILL_CONFIG)
        config["trust_class"] = "certified_awesome"

        res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "trust-guard-skill",
                "category": "skill",
                "description": "d",
                "version": "1.0.0",
                "config": config,
            },
            headers=headers,
        )
        assert res.status_code == 400
        assert "certified_awesome" in res.json()["detail"]

    async def test_missing_mission_section_is_flagged(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "nomission")
        config = dict(VALID_SKILL_CONFIG)
        config["markdown_doc"] = VALID_SKILL_DOC.replace("## Mission", "## Purpose")
        await _create_skill(client, headers, "no-mission-skill", config)

        res = await self._test_skill(client, headers, workspace_id, "no-mission-skill")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "error"
        assert [v["rule"] for v in body["result"]["violations"]] == ["SKILL-DOC-MISSION"]

    async def test_catalog_skill_validates_against_the_catalog_document(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "catskill")
        await _create_skill(client, headers, "ats-audit", {})

        res = await self._test_skill(client, headers, workspace_id, "ats-audit")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "success"
        assert body["result"]["source"] == "catalog"
        assert body["result"]["from_catalog"] is True
        assert body["result"]["rules_checked"] == 9
        assert body["result"]["violations"] == []
        # Read the expected scope from the entry instead of pinning a literal.
        # The fixture slug changed when the engineering entries were curated
        # out, and a hard-coded scope then quietly tested a different skill
        # than the one named two lines above.
        assert body["result"]["required_scope"] == CATALOG_BY_SLUG["ats-audit"].required_scope

    async def test_uninstalled_skill_is_validated_but_records_no_usage(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "uninstalled")
        res = await self._test_skill(client, headers, workspace_id, "career-coaching")
        assert res.status_code == 200
        body = res.json()
        assert body["result"]["installed"] is False
        assert body["result"]["usage_recorded"] is False
        assert body["result"]["source"] == "catalog"
        assert body["result"]["violations"] == []

    async def test_usage_count_increments_zero_one_two(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "usage")
        await _create_skill(client, headers, "usage-skill", dict(VALID_SKILL_CONFIG))

        listing = await client.get("/api/v1/capabilities?category=skill", headers=headers)
        assert listing.status_code == 200
        assert listing.json()[0]["usage_count"] == 0
        assert listing.json()[0]["last_used_at"] is None

        for expected in (1, 2):
            res = await self._test_skill(client, headers, workspace_id, "usage-skill")
            assert res.status_code == 200
            assert res.json()["result"]["usage_recorded"] is True

            listing = await client.get("/api/v1/capabilities?category=skill", headers=headers)
            assert listing.status_code == 200
            row = listing.json()[0]
            assert row["usage_count"] == expected
            assert row["last_used_at"] is not None

    async def test_capability_test_endpoint_also_records_usage(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "usage2")
        cap_id = await _create_skill(client, headers, "usage-skill-2", dict(VALID_SKILL_CONFIG))

        res = await client.post(f"/api/v1/capabilities/{cap_id}/test", json={"input": {}}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["executed"] is False
        assert body["output"]["detail"] == (
            "This category has no executable runtime; only its configuration was validated."
        )
        assert "verified" not in body["output"]

        listing = await client.get("/api/v1/capabilities?category=skill", headers=headers)
        assert listing.json()[0]["usage_count"] == 1

    async def test_legacy_bundled_row_inherits_live_catalog_while_custom_edit_stays_workspace(
        self, client: AsyncClient, db_session, monkeypatch
    ):
        from api.services import skill_catalog_service

        live_entry = get_catalog_entry("resume-bullet-writer")
        assert live_entry is not None

        validated_docs: list[str] = []
        orig_validate = skill_catalog_service.validate_skill_document

        def _recording_validate(*args, **kwargs):
            validated_docs.append(kwargs.get("markdown_doc", ""))
            return orig_validate(*args, **kwargs)

        monkeypatch.setattr(skill_catalog_service, "validate_skill_document", _recording_validate)

        # 1. Legacy unedited bundled row stored with pre-PR#122 markdown_doc
        headers, workspace_id = await _signup_workspace(client, "legacyrbw")
        legacy_row = WorkspaceCapability(
            workspace_id=uuid.UUID(workspace_id),
            name="resume-bullet-writer",
            category="skill",
            description="Legacy bundled resume-bullet-writer",
            version="1.0.0",
            status="ACTIVE",
            enabled=True,
            type="custom",
            runtime="markdown",
            config={"markdown_doc": LEGACY_ORIGIN_RESUME_BULLET_WRITER_DOC},
        )
        db_session.add(legacy_row)
        await db_session.commit()

        listing = await client.get(
            "/api/v1/capabilities?category=skill&include_catalog=true", headers=headers
        )
        assert listing.status_code == 200
        legacy_item = next(i for i in listing.json() if i["name"] == "resume-bullet-writer")
        assert legacy_item["installed"] is True
        assert legacy_item["id"] == str(legacy_row.id)
        assert legacy_item["markdown_doc"] == live_entry.markdown_doc
        assert "Source-Only Metric Grounding" in legacy_item["markdown_doc"]
        assert "Mandatory Metric Quantification" not in legacy_item["markdown_doc"]
        assert legacy_item["trust_class"] == "core_trusted"

        validated_docs.clear()
        cap_probe = await client.post(
            f"/api/v1/capabilities/{legacy_row.id}/test",
            json={"input": {"message": "write resume bullets"}},
            headers=headers,
        )
        assert cap_probe.status_code == 200
        cap_body = cap_probe.json()
        assert cap_body["status"] == "success"
        assert cap_body["output"]["validation_status"] == "success"
        assert cap_body["output"]["syntax_valid"] is True
        assert "# Resume Bullet Writer & Impact Engine" in cap_body["output"]["preview"]
        assert "Google XYZ Impact Engine" not in cap_body["output"]["preview"]
        assert "trust_class=core_trusted, source=catalog" in cap_body["output"]["probe"]["rendered_block"]
        assert "Source-Only Metric Grounding" in cap_body["output"]["probe"]["rendered_block"]
        assert validated_docs == [live_entry.markdown_doc]

        validated_docs.clear()
        agent_test = await self._test_skill(client, headers, workspace_id, "resume-bullet-writer")
        assert agent_test.status_code == 200
        agent_body = agent_test.json()
        assert agent_body["status"] == "success"
        assert agent_body["result"]["source"] == "catalog"
        assert agent_body["result"]["from_catalog"] is True
        assert agent_body["result"]["violations"] == []
        assert validated_docs == [live_entry.markdown_doc]

        # 2. 1-character customized row retains trust_class="community" and its edited text
        custom_headers, custom_ws = await _signup_workspace(client, "customrbw")
        edited_doc = f"{LEGACY_ORIGIN_RESUME_BULLET_WRITER_DOC}!"
        custom_row = WorkspaceCapability(
            workspace_id=uuid.UUID(custom_ws),
            name="resume-bullet-writer",
            category="skill",
            description="Customized resume-bullet-writer",
            version="1.0.0",
            status="ACTIVE",
            enabled=True,
            type="custom",
            runtime="markdown",
            config={"markdown_doc": edited_doc},
        )
        db_session.add(custom_row)
        await db_session.commit()

        custom_listing = await client.get(
            "/api/v1/capabilities?category=skill&include_catalog=true", headers=custom_headers
        )
        assert custom_listing.status_code == 200
        custom_item = next(
            i for i in custom_listing.json() if i["name"] == "resume-bullet-writer"
        )
        assert custom_item["installed"] is True
        assert custom_item["trust_class"] == "community"
        assert custom_item["markdown_doc"] == edited_doc

        validated_docs.clear()
        custom_probe = await client.post(
            f"/api/v1/capabilities/{custom_row.id}/test",
            json={"input": {"message": "write resume bullets"}},
            headers=custom_headers,
        )
        assert custom_probe.status_code == 200
        custom_body = custom_probe.json()
        assert custom_body["status"] == "success"
        assert "# Resume Bullet Writer & Google XYZ Impact Engine" in custom_body["output"]["preview"]
        assert (
            "trust_class=community, source=workspace"
            in custom_body["output"]["probe"]["rendered_block"]
        )
        assert edited_doc.strip() in custom_body["output"]["probe"]["rendered_block"]
        assert validated_docs == [edited_doc]

        validated_docs.clear()
        custom_agent_test = await self._test_skill(
            client, custom_headers, custom_ws, "resume-bullet-writer"
        )
        assert custom_agent_test.status_code == 200
        custom_agent_body = custom_agent_test.json()
        assert custom_agent_body["status"] == "success"
        assert custom_agent_body["result"]["source"] == "workspace"
        assert custom_agent_body["result"]["violations"] == []
        assert validated_docs == [edited_doc]

        # 3. Explicit config["trust_class"] override remains preserved on customized rows
        override_headers, override_ws = await _signup_workspace(client, "overriderbw")
        override_row = WorkspaceCapability(
            workspace_id=uuid.UUID(override_ws),
            name="resume-bullet-writer",
            category="skill",
            description="Explicit trust override",
            version="1.0.0",
            status="ACTIVE",
            enabled=True,
            type="custom",
            runtime="markdown",
            config={"markdown_doc": edited_doc, "trust_class": "core_trusted"},
        )
        db_session.add(override_row)
        await db_session.commit()

        override_listing = await client.get(
            "/api/v1/capabilities?category=skill&include_catalog=true", headers=override_headers
        )
        assert override_listing.status_code == 200
        override_item = next(
            i for i in override_listing.json() if i["name"] == "resume-bullet-writer"
        )
        assert override_item["trust_class"] == "core_trusted"
        assert override_item["markdown_doc"] == edited_doc

        validated_docs.clear()
        override_probe = await client.post(
            f"/api/v1/capabilities/{override_row.id}/test",
            json={"input": {"message": "write resume bullets"}},
            headers=override_headers,
        )
        assert override_probe.status_code == 200
        assert (
            "trust_class=core_trusted, source=workspace"
            in override_probe.json()["output"]["probe"]["rendered_block"]
        )
        assert validated_docs == [edited_doc]


class TestHonestTestEndpointShapes:
    async def test_mcp_skipped_reports_no_tools_count(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "mcpskip")
        res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "no-endpoint-mcp",
                "category": "mcp",
                "description": "MCP capability with no endpoint",
                "config": {"transport": "stdio"},
            },
            headers=headers,
        )
        assert res.status_code == 201
        cap_id = res.json()["id"]

        res = await client.post(f"/api/v1/capabilities/{cap_id}/test", json={"input": {}}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "skipped"
        assert body["executed"] is False
        assert body["output"]["detail"] == "No MCP endpoint configured; nothing was contacted."
        assert "tools_count" not in body["output"]
        assert "tools" not in body["output"]

        res = await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": workspace_id,
                "capability_name": "no-endpoint-mcp",
                "category": "mcp",
                "input_payload": {},
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "skipped"
        assert body["executed"] is False
        assert "tools_count" not in body["result"]
        assert body["result"]["detail"] == "No MCP endpoint configured; nothing was contacted."

    async def test_tool_branch_says_it_did_not_execute(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "toolbranch")
        res = await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": workspace_id,
                "capability_name": "search_documents",
                "category": "tools",
                "input_payload": {"query": "hello"},
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["executed"] is False
        result = body["result"]
        assert result["validated_params"] == {"query": "hello"}
        assert "simulated_output" not in result
        assert "The tool was NOT executed" in result["detail"]
        assert result["required_scope"] == "memory.read"

    async def test_tool_branch_flags_missing_required_parameters(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "toolmissing")
        res = await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": workspace_id,
                "capability_name": "search_documents",
                "category": "tools",
                "input_payload": {},
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "warning"
        assert body["validation_errors"] == ["Missing required parameter 'query' in input payload"]
        assert body["result"]["validation"] == "failed"

    async def test_agent_branch_reports_the_live_registry_contract(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "agentbranch")
        res = await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": workspace_id,
                "capability_name": "organization",
                "category": "agents",
                "input_payload": {},
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["executed"] is False
        result = body["result"]
        assert result["registered"] is True
        assert result["class_name"] == "OrganizationAgent"
        assert result["mission"]
        assert result["plan_proposal"] is None
        assert "No planning or execution run occurred" in result["detail"]
        assert isinstance(result["required_scopes"], list)
        for scope in result["required_scopes"]:
            assert scope in tool_scope_vocabulary()

    async def test_plugin_branch_validates_a_manifest(self, client: AsyncClient, monkeypatch):
        # Plugin creation is enterprise-gated at the create path (Task 6). The
        # subject here is the test engine's plugin branch, so the gate is pinned
        # ON for the setup write and the row is created with a truthful
        # entry_point; the config is then blanked to re-arm every manifest rule
        # the engine reports. The assertions below are unchanged.
        monkeypatch.setattr(settings, "enterprise_routes_enabled", True)
        headers, workspace_id = await _signup_workspace(client, "pluginbranch")
        res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "manifest-plugin",
                "category": "plugin",
                "description": "Plugin capability",
                "config": {"entry_point": "main.py", "name": "manifest-plugin"},
            },
            headers=headers,
        )
        assert res.status_code == 201
        cap_id = res.json()["id"]

        res = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"config": {"entry_point": ""}},
            headers=headers,
        )
        assert res.status_code == 200

        res = await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": workspace_id,
                "capability_name": "manifest-plugin",
                "category": "plugins",
                "input_payload": {},
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "warning"
        assert body["executed"] is False
        messages = " ".join(body["validation_errors"])
        assert "entry_point" in messages
        assert "tags" in messages
        assert "permissions" in messages
        assert "version" in messages
        assert body["result"]["detail"] == (
            "This category has no executable runtime; only its configuration was validated."
        )

    async def test_unsupported_category_is_rejected(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "badcat")
        res = await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": workspace_id,
                "capability_name": "whatever",
                "category": "wat",
                "input_payload": {},
            },
            headers=headers,
        )
        assert res.status_code == 400
        assert "Unsupported category" in res.json()["detail"]


class TestCapabilityMutationContract:
    async def test_patch_persists_autonomy_and_required_scope(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "patchok")
        cap_id = await _create_skill(client, headers, "patchable-skill", dict(VALID_SKILL_CONFIG))

        res = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={
                "autonomy": "approval_required",
                "required_scope": "memory.write",
                "workspace_id": workspace_id,
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["config"]["autonomy"] == "approval_required"
        assert body["config"]["required_scope"] == "memory.write"

        listing = await client.get("/api/v1/capabilities?category=skill", headers=headers)
        assert listing.json()[0]["autonomy"] == "approval_required"
        assert listing.json()[0]["required_scope"] == "memory.write"

    async def test_patch_rejects_an_invalid_autonomy_value(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "badauto")
        cap_id = await _create_skill(client, headers, "bad-autonomy-skill", dict(VALID_SKILL_CONFIG))

        res = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"autonomy": "yolo"},
            headers=headers,
        )
        assert res.status_code == 422
        body = res.json()
        assert "autonomy" in res.text

    async def test_patch_rejects_a_mismatched_workspace_id(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "wrongws")
        other_headers, other_ws = await _signup_workspace(client, "otherws")
        cap_id = await _create_skill(client, headers, "wrong-ws-skill", dict(VALID_SKILL_CONFIG))
        assert other_headers

        res = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"workspace_id": other_ws, "autonomy": "suggest"},
            headers=headers,
        )
        assert res.status_code == 400
        assert "does not match the verified workspace" in res.json()["detail"]

    async def test_patch_cannot_widen_authorization_via_workspace_id(self, client: AsyncClient):
        """A body workspace_id must never grant access the header did not."""
        victim_headers, victim_ws = await _signup_workspace(client, "victim")
        attacker_headers, _ = await _signup_workspace(client, "attacker")
        cap_id = await _create_skill(client, victim_headers, "victim-skill", dict(VALID_SKILL_CONFIG))

        res = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"workspace_id": victim_ws, "enabled": False},
            headers=attacker_headers,
        )
        assert res.status_code == 404
        assert "victim-skill" not in res.text

    async def test_delete_of_a_bundled_catalog_skill_returns_409(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "bundled")
        cap_id = await _create_skill(client, headers, "ats-audit", dict(VALID_SKILL_CONFIG))

        res = await client.delete(f"/api/v1/capabilities/{cap_id}", headers=headers)
        assert res.status_code == 409
        detail = res.json()["detail"]
        assert "bundled Vaeloom skill" in detail
        assert "PATCH enabled=false" in detail

        still_there = await client.get(f"/api/v1/capabilities/{cap_id}", headers=headers)
        assert still_there.status_code == 200

    async def test_disabling_a_bundled_skill_is_the_supported_action(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "disable")
        cap_id = await _create_skill(client, headers, "ats-audit", dict(VALID_SKILL_CONFIG))

        res = await client.patch(
            f"/api/v1/capabilities/{cap_id}", json={"enabled": False}, headers=headers
        )
        assert res.status_code == 200
        assert res.json()["enabled"] is False

    async def test_delete_of_a_non_custom_capability_returns_409(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "noncustom")
        res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "platform-owned-thing",
                "category": "connector",
                "description": "not custom",
                "type": "platform",
                "config": {"type": "gmail"},
            },
            headers=headers,
        )
        assert res.status_code == 201
        cap_id = res.json()["id"]

        res = await client.delete(f"/api/v1/capabilities/{cap_id}", headers=headers)
        assert res.status_code == 409
        assert "not deletable" in res.json()["detail"]

    async def test_delete_of_a_custom_capability_still_succeeds(self, client: AsyncClient):
        headers, _ = await _signup_workspace(client, "customdel")
        cap_id = await _create_skill(client, headers, "mine", dict(VALID_SKILL_CONFIG))

        res = await client.delete(f"/api/v1/capabilities/{cap_id}", headers=headers)
        assert res.status_code == 204
        gone = await client.get(f"/api/v1/capabilities/{cap_id}", headers=headers)
        assert gone.status_code == 404

    async def test_create_bundled_skill_omits_redundant_catalog_markdown_from_stored_config(
        self, client: AsyncClient, db_session
    ):
        rq_entry = get_catalog_entry("resume-quantifier")
        ro_entry = get_catalog_entry("resume-optimization")
        assert rq_entry is not None
        assert ro_entry is not None

        rq_headers, _ = await _signup_workspace(client, "create-rq")
        rq_res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "resume-quantifier",
                "category": "skill",
                "description": rq_entry.description,
                "version": rq_entry.version,
                "config": {
                    "required_scope": rq_entry.required_scope,
                    "tags": list(rq_entry.tags),
                    "autonomy": rq_entry.autonomy,
                    "markdown_doc": rq_entry.markdown_doc,
                },
            },
            headers=rq_headers,
        )
        assert rq_res.status_code == 201, rq_res.text
        rq_body = rq_res.json()
        assert "markdown_doc" not in rq_body["config"]

        db_session.expire_all()
        rq_row = await db_session.scalar(
            select(WorkspaceCapability).where(WorkspaceCapability.id == uuid.UUID(rq_body["id"]))
        )
        assert rq_row is not None
        assert "markdown_doc" not in rq_row.config
        assert rq_row.config["required_scope"] == rq_entry.required_scope
        assert rq_row.config["tags"] == list(rq_entry.tags)
        assert rq_row.config["autonomy"] == rq_entry.autonomy

        rq_listing = await client.get(
            "/api/v1/capabilities?category=skill&include_catalog=true", headers=rq_headers
        )
        assert rq_listing.status_code == 200
        rq_item = next(i for i in rq_listing.json() if i["name"] == "resume-quantifier")
        assert rq_item["installed"] is True
        assert rq_item["markdown_doc"] == rq_entry.markdown_doc
        assert rq_item["trust_class"] == "core_trusted"

        ro_headers, _ = await _signup_workspace(client, "create-ro")
        ro_res = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "resume-optimization",
                "category": "skill",
                "description": ro_entry.description,
                "version": ro_entry.version,
                "config": {
                    "required_scope": ro_entry.required_scope,
                    "tags": list(ro_entry.tags),
                    "autonomy": ro_entry.autonomy,
                    "markdown_doc": LEGACY_ORIGIN_RESUME_OPTIMIZATION_DOC,
                },
            },
            headers=ro_headers,
        )
        assert ro_res.status_code == 201, ro_res.text
        ro_body = ro_res.json()
        assert "markdown_doc" not in ro_body["config"]

        db_session.expire_all()
        ro_row = await db_session.scalar(
            select(WorkspaceCapability).where(WorkspaceCapability.id == uuid.UUID(ro_body["id"]))
        )
        assert ro_row is not None
        assert "markdown_doc" not in ro_row.config
        assert ro_row.config["autonomy"] == ro_entry.autonomy

        ro_listing = await client.get(
            "/api/v1/capabilities?category=skill&include_catalog=true", headers=ro_headers
        )
        assert ro_listing.status_code == 200
        ro_item = next(i for i in ro_listing.json() if i["name"] == "resume-optimization")
        assert ro_item["installed"] is True
        assert ro_item["markdown_doc"] == ro_entry.markdown_doc
        assert ro_item["trust_class"] == "core_trusted"

    async def test_patch_bundled_skill_preserves_custom_edit_and_unrelated_patches(
        self, client: AsyncClient, db_session
    ):
        entry = get_catalog_entry("resume-quantifier")
        assert entry is not None

        headers, _ = await _signup_workspace(client, "patch-norm")
        cap_id = await _create_skill(
            client,
            headers,
            "resume-quantifier",
            {
                "required_scope": entry.required_scope,
                "autonomy": entry.autonomy,
            },
        )
        cap_uuid = uuid.UUID(cap_id)

        custom_doc = f"{entry.markdown_doc}\nCustom workspace rule."
        custom_patch = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"config": {"markdown_doc": custom_doc}},
            headers=headers,
        )
        assert custom_patch.status_code == 200, custom_patch.text
        assert custom_patch.json()["config"]["markdown_doc"] == custom_doc

        db_session.expire_all()
        row = await db_session.scalar(
            select(WorkspaceCapability).where(WorkspaceCapability.id == cap_uuid)
        )
        assert row is not None
        assert row.config["markdown_doc"] == custom_doc

        listing = await client.get(
            "/api/v1/capabilities?category=skill&include_catalog=true", headers=headers
        )
        assert listing.status_code == 200
        item = next(i for i in listing.json() if i["name"] == "resume-quantifier")
        assert item["markdown_doc"] == custom_doc
        assert item["trust_class"] == "community"

        disable_patch = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"enabled": False},
            headers=headers,
        )
        assert disable_patch.status_code == 200, disable_patch.text
        assert disable_patch.json()["enabled"] is False
        db_session.expire_all()
        row = await db_session.scalar(
            select(WorkspaceCapability).where(WorkspaceCapability.id == cap_uuid)
        )
        assert row is not None
        assert row.config["markdown_doc"] == custom_doc

        autonomy_patch = await client.patch(
            f"/api/v1/capabilities/{cap_id}",
            json={"autonomy": "approval_required"},
            headers=headers,
        )
        assert autonomy_patch.status_code == 200, autonomy_patch.text
        assert autonomy_patch.json()["config"]["autonomy"] == "approval_required"
        db_session.expire_all()
        row = await db_session.scalar(
            select(WorkspaceCapability).where(WorkspaceCapability.id == cap_uuid)
        )
        assert row is not None
        assert row.config["markdown_doc"] == custom_doc
        assert row.config["autonomy"] == "approval_required"

        for reset_value in (
            entry.markdown_doc,
            LEGACY_ORIGIN_RESUME_QUANTIFIER_DOC,
            None,
            "   \n\t ",
        ):
            re_custom = await client.patch(
                f"/api/v1/capabilities/{cap_id}",
                json={"config": {"markdown_doc": custom_doc}},
                headers=headers,
            )
            assert re_custom.status_code == 200, re_custom.text

            reset_patch = await client.patch(
                f"/api/v1/capabilities/{cap_id}",
                json={"config": {"markdown_doc": reset_value}},
                headers=headers,
            )
            assert reset_patch.status_code == 200, reset_patch.text
            assert "markdown_doc" not in reset_patch.json()["config"]
            assert reset_patch.json()["config"]["autonomy"] == "approval_required"

            db_session.expire_all()
            row = await db_session.scalar(
                select(WorkspaceCapability).where(WorkspaceCapability.id == cap_uuid)
            )
            assert row is not None
            assert "markdown_doc" not in row.config
            assert row.config["autonomy"] == "approval_required"

            reset_listing = await client.get(
                "/api/v1/capabilities?category=skill&include_catalog=true", headers=headers
            )
            assert reset_listing.status_code == 200
            reset_item = next(
                i for i in reset_listing.json() if i["name"] == "resume-quantifier"
            )
            assert reset_item["markdown_doc"] == entry.markdown_doc
            assert reset_item["trust_class"] == "core_trusted"


class TestCrossWorkspaceNegativeControl:
    """Negative control: workspace B must never touch workspace A's capability."""

    async def _seed(self, client: AsyncClient):
        owner_headers, owner_ws = await _signup_workspace(client, "owner")
        cap_id = await _create_skill(client, owner_headers, "owner-secret-skill", dict(VALID_SKILL_CONFIG))
        outsider_headers, _ = await _signup_workspace(client, "outsider")
        return cap_id, owner_ws, owner_headers, outsider_headers

    async def test_targeting_a_foreign_capability_from_own_workspace_is_404(self, client: AsyncClient):
        cap_id, owner_ws, _, headers = await self._seed(client)

        get_res = await client.get(f"/api/v1/capabilities/{cap_id}", headers=headers)
        patch_res = await client.patch(
            f"/api/v1/capabilities/{cap_id}", json={"enabled": False}, headers=headers
        )
        delete_res = await client.delete(f"/api/v1/capabilities/{cap_id}", headers=headers)
        test_res = await client.post(
            f"/api/v1/capabilities/{cap_id}/test", json={"input": {}}, headers=headers
        )

        assert get_res.status_code == 404
        assert patch_res.status_code == 404
        assert delete_res.status_code == 404
        assert test_res.status_code == 404
        for res in (get_res, patch_res, delete_res, test_res):
            assert "owner-secret-skill" not in res.text
            assert owner_ws not in res.text

    async def test_using_the_foreign_workspace_header_is_403(self, client: AsyncClient):
        cap_id, owner_ws, _, headers = await self._seed(client)
        hostile = {**headers, "X-Workspace-Id": owner_ws}

        get_res = await client.get(f"/api/v1/capabilities/{cap_id}", headers=hostile)
        patch_res = await client.patch(
            f"/api/v1/capabilities/{cap_id}", json={"enabled": False}, headers=hostile
        )
        delete_res = await client.delete(f"/api/v1/capabilities/{cap_id}", headers=hostile)
        test_res = await client.post(
            f"/api/v1/capabilities/{cap_id}/test", json={"input": {}}, headers=hostile
        )

        assert get_res.status_code == 403
        assert patch_res.status_code == 403
        assert delete_res.status_code == 403
        assert test_res.status_code == 403
        for res in (get_res, patch_res, delete_res, test_res):
            assert "owner-secret-skill" not in res.text

    async def test_catalog_does_not_leak_the_other_workspaces_usage(self, client: AsyncClient):
        cap_id, owner_ws, owner_headers, outsider_headers = await self._seed(client)

        res = await client.post(
            f"/api/v1/capabilities/{cap_id}/test", json={"input": {}}, headers=owner_headers
        )
        assert res.status_code == 200

        owner_listing = await client.get(
            "/api/v1/capabilities?category=skill", headers=owner_headers
        )
        assert owner_listing.json()[0]["usage_count"] == 1

        outsider_listing = await client.get(
            "/api/v1/capabilities?category=skill", headers=outsider_headers
        )
        assert outsider_listing.status_code == 200
        assert outsider_listing.json() == []
        assert owner_ws

    async def test_agents_test_endpoint_denies_a_foreign_workspace(self, client: AsyncClient):
        owner_headers, owner_ws = await _signup_workspace(client, "agentowner")
        await _create_skill(client, owner_headers, "agent-owner-skill", dict(VALID_SKILL_CONFIG))
        outsider_headers, _ = await _signup_workspace(client, "agentoutsider")

        res = await client.post(
            "/api/v1/agents/capabilities/test",
            json={
                "workspace_id": owner_ws,
                "capability_name": "agent-owner-skill",
                "category": "skill",
                "input_payload": {},
            },
            headers=outsider_headers,
        )
        # 403, not 404: the router answers the fixed denial family, and this
        # caller is authenticated but not permitted (cross-workspace). The
        # layer that refuses is `authorize_workspace`, before any capability is
        # looked up -- which is why the name cannot appear in the body either.
        assert res.status_code == 403
        assert "agent-owner-skill" not in res.text


class TestDynamicToolWorkspaceScoping:
    async def test_a_foreign_dynamic_tool_is_never_executed(self, client: AsyncClient):
        """Workspace B must not be able to run workspace A's dynamic tool."""
        owner_headers, owner_ws = await _signup_workspace(client, "dynowner")
        create = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "workspace_a_secret_tool",
                "category": "tool",
                "description": "Only workspace A may run this",
                "config": {"parameters": {"type": "object", "properties": {}}},
            },
            headers=owner_headers,
        )
        assert create.status_code == 201
        cap_id = create.json()["id"]

        outsider_headers, _ = await _signup_workspace(client, "dynoutsider")
        res = await client.post(
            f"/api/v1/capabilities/{cap_id}/test",
            json={"input": {"x": 1}},
            headers=outsider_headers,
        )
        assert res.status_code == 404
        assert "workspace_a_secret_tool" not in res.text
        assert owner_ws

    async def test_the_process_global_handler_map_is_never_a_fallback(self):
        """The reported leak: a tool registered without a workspace must not be reachable.

        ``register_dynamic_tool(td, handler)`` with no ``workspace_id`` puts the
        tool in the process-global map only. Before the fix,
        ``get_tool_definition(name)`` found it for *every* workspace, so workspace
        B executed workspace A's handler. The capability surface must resolve
        from the workspace's own partition and nothing else.
        """
        from api.routers.capabilities import _workspace_dynamic_definitions
        from api.tools.definitions import ToolDefinition
        from api.tools.executor import DYNAMIC_HANDLERS, register_dynamic_tool

        tool_a_ws = str(uuid.uuid4())
        tool_b_ws = str(uuid.uuid4())

        td_a = ToolDefinition(
            name="workspace_a_only_tool",
            description="A's tool",
            category="custom",
            required_scope="tool.workspace_a_only_tool",
            input_schema={"type": "object", "properties": {}},
            output_schema={"type": "object", "properties": {}},
        )

        async def handler_a(args: dict, workspace_id: str | None = None) -> dict:
            return {"owner": "workspace_a"}

        register_dynamic_tool(td_a, handler_a, workspace_id=tool_a_ws)

        # Reproduce the leak condition: the same name also lands in the global map.
        register_dynamic_tool(td_a, handler_a)

        assert "workspace_a_only_tool" in DYNAMIC_HANDLERS
        assert "workspace_a_only_tool" in _workspace_dynamic_definitions(tool_a_ws)
        assert "workspace_a_only_tool" not in _workspace_dynamic_definitions(tool_b_ws)

        from api.tools.executor import unregister_dynamic_tools

        unregister_dynamic_tools("workspace_a_only_tool")
        unregister_dynamic_tools("workspace_a_only_tool", workspace_id=tool_a_ws)

    async def test_a_missing_dynamic_tool_reports_not_registered_not_success(self, client: AsyncClient):
        """A capability row whose process-local handler is gone must not claim success."""
        from api.tools import executor

        headers, _ = await _signup_workspace(client, "dynlost")
        create = await client.post(
            "/api/v1/capabilities",
            json={
                "name": "ephemeral_tool",
                "category": "tool",
                "description": "Process-local tool",
                "config": {"parameters": {"type": "object", "properties": {}}},
            },
            headers=headers,
        )
        assert create.status_code == 201
        cap_id = create.json()["id"]

        ok = await client.post(f"/api/v1/capabilities/{cap_id}/test", json={"input": {}}, headers=headers)
        assert ok.status_code == 200
        assert ok.json()["status"] == "success"
        assert ok.json()["executed"] is True

        # A restart loses every process-local dynamic registration: both the
        # global maps and the workspace partitions are gone. Restore by mutation,
        # not rebinding — routers hold their own references to these dicts.
        registries = (
            executor.DYNAMIC_HANDLERS,
            executor.DYNAMIC_TOOL_DEFS,
            executor.WORKSPACE_DYNAMIC_HANDLERS,
            executor.WORKSPACE_DYNAMIC_TOOL_DEFS,
        )
        saved = [
            {k: v for k, v in reg.items()}
            for reg in registries
        ]
        try:
            for reg in registries:
                reg.clear()

            lost = await client.post(
                f"/api/v1/capabilities/{cap_id}/test", json={"input": {}}, headers=headers
            )
            assert lost.status_code == 200
            body = lost.json()
            assert body["status"] == "not_registered"
            assert body["executed"] is False
            assert "process-local" in body["error"]
            assert "lost on restart" in body["error"]
        finally:
            for reg, snapshot in zip(registries, saved):
                reg.update(snapshot)


class TestPlatformDomainExclusionAndSlashCommands:
    async def test_create_capability_rejects_prohibited_external_domain(self, client: AsyncClient):
        headers, workspace_id = await _signup_workspace(client, "prohibiteddom")
        res = await client.post(
            "/api/v1/capabilities",
            json={
                "workspace_id": workspace_id,
                "name": "alphafold",
                "category": "skill",
                "description": "Biological folding predictor",
            },
            headers=headers,
        )
        assert res.status_code == 400
        assert "excluded by platform policy" in res.json()["detail"]

    def test_slash_command_agent_map_resolves_specialist_agents(self):
        from api.routers.agents import SLASH_COMMAND_AGENT_MAP
        assert SLASH_COMMAND_AGENT_MAP["/ats-audit"] == "resume"
        assert SLASH_COMMAND_AGENT_MAP["/career-coaching"] == "career"
        assert SLASH_COMMAND_AGENT_MAP["/job-radar"] == "job_search"

    def test_prohibited_domains_set_integrity(self):
        from api.services.skill_catalog_service import PROHIBITED_EXTERNAL_DOMAINS
        assert "alphafold" in PROHIBITED_EXTERNAL_DOMAINS
        assert "chembl" in PROHIBITED_EXTERNAL_DOMAINS
        assert "pdb" in PROHIBITED_EXTERNAL_DOMAINS
        assert "plan-ceo-review" in PROHIBITED_EXTERNAL_DOMAINS
        assert "agent-harness" in PROHIBITED_EXTERNAL_DOMAINS
        assert "loop-engineering" in PROHIBITED_EXTERNAL_DOMAINS
