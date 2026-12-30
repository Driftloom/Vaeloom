"""Server-side catalog of Vaeloom's bundled skills.

Why this exists
---------------
Until now the only source of skills was ``apps/web/src/lib/capabilities-data.ts``
— twelve TypeScript literals that shipped to the browser. The API had no catalog,
so a client could not ask "what skills does Vaeloom have?", and the counts shown
against them (``usageCount: 1540``) were fabricated by the frontend.

What a skill actually is
------------------------
A skill is a **markdown instruction document**. Vaeloom agents are prompted with
these; they are not compiled artefacts and there is nothing to import or run. The
catalog therefore ships text, not code, and the only honest "does this work"
question is *is the document well-formed and in the current scope vocabulary* —
which is what :func:`validate_skill_document` checks.

Fabrications this module removes
--------------------------------
* ``author`` values like ``Antigravity Knowledge Base``, ``GStack Engine``,
  ``Design Intelligence Engine`` and ``Design Lead Studio`` are not Vaeloom
  entities. Every entry is authored by ``Vaeloom Core Team``.
* ``trustClass: 'first_party'`` on imported/community content was a security
  mislabel. Entries declare ``core_trusted`` or ``community`` and nothing else;
  ``first_party`` is not a value this catalog can emit.
* ``usageCount`` is absent by construction. Usage is per workspace and lives in
  ``workspace_capabilities.usage_count`` (migration 0062).
* Scopes that never existed in the tool registry (``system.observe``,
  ``browser.scrape``, ``plugin.execute``, ``resumes.write``, ``ats.analyze``,
  ``telemetry.read``, ``prompts.write``, ``application.draft``,
  ``approval.create``) are replaced with the nearest scope that does — each
  substitution is commented at its call site below.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

TrustClass = Literal["core_trusted", "community"]
Autonomy = Literal["suggest", "autonomous", "approval_required"]

TRUST_CLASSES: frozenset[str] = frozenset({"core_trusted", "community"})
AUTONOMY_VALUES: frozenset[str] = frozenset({"suggest", "autonomous", "approval_required"})

CORE_AUTHOR = "Vaeloom Core Team"

# Catalog self-check identifiers. Each entry declares one; validate_skill_document
# runs it in addition to the shared rule set.
SELF_CHECKS: frozenset[str] = frozenset(
    {"numbered-operating-rules", "triggers-echoed", "scope-cited"}
)

# Tier 3: External Skills Quarantine / Purge Policy
# External bioinformatics, genomics, and unrelated science plugins that are
# permanently excluded from Vaeloom's career intelligence workspace ingestion.
PROHIBITED_EXTERNAL_DOMAINS: frozenset[str] = frozenset(
    {
        "alphafold",
        "alphafold_database_fetch_and_analyze",
        "alphagenome",
        "alphagenome_variant_impact_score",
        "chembl",
        "chembl_database",
        "clinical_trials",
        "clinical_trials_database",
        "clinvar",
        "clinvar_database",
        "dbsnp",
        "dbsnp_database",
        "embl_ebi_ols",
        "encode_ccres",
        "encode_ccres_database",
        "ensembl",
        "ensembl_database",
        "foldseek",
        "foldseek_structural_search",
        "gnomad",
        "gnomad_database",
        "gtex",
        "gtex_database",
        "human_protein_atlas",
        "human_protein_atlas_database",
        "interpro",
        "interpro_database",
        "jaspar",
        "jaspar_database",
        "ncbi_sequence_fetch",
        "openfda",
        "openfda_database",
        "opentargets",
        "opentargets_database",
        "pdb",
        "pdb_database",
        "predictingthepast",
        "protein_sequence_msa",
        "protein_sequence_similarity_search",
        "pubchem",
        "pubchem_database",
        "pubmed",
        "pubmed_database",
        "pymol",
        "quickgo",
        "quickgo_database",
        "reactome",
        "reactome_database",
        "string_database",
        "ucsc_conservation_and_tfbs",
        "unibind",
        "unibind_database",
        "uniprot",
        "uniprot_database",
        # Internal dev harness and metacognitive review skills permanently quarantined
        "agentskill-sh-learn",
        "agentskill_sh_learn",
        "agentskill-sh-review-skill",
        "agentskill_sh_review_skill",
        "plan-ceo-review",
        "plan_ceo_review",
        "plan-eng-review",
        "plan_eng_review",
        "plan-design-review",
        "plan_design_review",
        "plan-devex-review",
        "plan_devex_review",
        "loop-engineering",
        "loop_engineering",
        "agent-harness",
        "agent_harness",
    }
)

_SECTION_RE = re.compile(r"^[ \t]{0,3}#{2,3}[ \t]+(?P<title>[^\r\n]+?)[ \t]*$")
_NUMBERED_RE = re.compile(r"^[ \t]*(?:\d+[.)]|[-*])[ \t]+\S")
_PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("TODO", re.compile(r"\bTODO\b")),
    ("{{", re.compile(r"\{\{")),
    ("<placeholder>", re.compile(r"<placeholder>", re.IGNORECASE)),
)


class SkillCatalogEntry(BaseModel):
    """One bundled skill: identity plus the markdown the agent is prompted with."""

    slug: str
    name: str
    description: str
    tags: list[str]
    version: str
    author: str
    required_scope: str
    autonomy: Autonomy
    trust_class: TrustClass
    triggers: list[str] = Field(default_factory=list)
    markdown_doc: str
    bundled: bool = True
    self_check: str = "numbered-operating-rules"

    model_config = {"frozen": True}


class SkillViolation(BaseModel):
    rule: str
    message: str
    line: int | None = None
    severity: Literal["hard", "soft"] = "hard"

    model_config = {"frozen": True}


class SkillValidationResult(BaseModel):
    status: Literal["success", "warning", "error"]
    rules_checked: int
    violations: list[SkillViolation] = Field(default_factory=list)
    from_catalog: bool = False
    detail: str = ""

    model_config = {"frozen": True}


def tool_scope_vocabulary() -> frozenset[str]:
    """Every scope the tool registry actually issues.

    Read from ``ALL_TOOLS`` rather than hard-coded so a scope removed from the
    registry immediately invalidates the catalog entries that claim it.
    """
    from ..tools.definitions import ALL_TOOLS

    return frozenset(td.required_scope for td in ALL_TOOLS.values())


# ── The catalog ──────────────────────────────────────────────────────────
# Scope substitutions are noted inline. Every scope below is a member of
# tool_scope_vocabulary() as of migration 0062.

SKILL_CATALOG: tuple[SkillCatalogEntry, ...] = (
    SkillCatalogEntry(
        slug="ats-resume-builder",
        name="ats-resume-builder",
        description=(
            "Parse a job description, identify hard-skill gaps, rewrite achievement "
            "bullets with the XYZ formula, and compile an ATS-clean resume that "
            "fits the page budget."
        ),
        tags=["Career", "Templates", "ATS", "Resume"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="system.document.compile",
        autonomy="approval_required",
        trust_class="core_trusted",
        triggers=["build resume", "tailor resume", "ats match", "ats resume builder", "format resume", "compile resume",
                  # Restored from the full reference. Without these two, a user
                  # asking to "build ats resume" or for a "single column resume"
                  # activated nothing: the condensed directive is what the
                  # matcher ever sees. Catalog fidelity is pinned in-repo by
                  # apps/api/tests/test_skill_catalog.py.
                  "build ats resume", "single column resume"],
        self_check="numbered-operating-rules",
        markdown_doc="""# ATS Resume Builder & Single-Column Architecture Playbook

## Mission
Compile clean, elegant, parser-bulletproof resumes that guarantee 100% extraction fidelity across enterprise Applicant Tracking Systems (Workday, Taleo, Greenhouse, Lever, iCIMS, Ashby). Enforce single-column visual hierarchy, typographic best practices, and deterministic section ordering that eliminates layout corruption while presenting an executive aesthetic to human reviewers.

## Operating Rules
1. Single-Column Architectural Invariant: Never emit multi-column layouts, sidebars, floating text boxes, graphic dividers, or embedded HTML/Word tables. The visual flow must strictly follow top-to-bottom linear streaming.
2. Deterministic Section Ordering: Organize document sections in standard industry hierarchy: Header (Name, Contact Data), Professional Experience, Technical Skills, Education, and Certifications.
3. Typography & Metric Margins: Maintain 0.5 to 0.75-inch margins; use universal system fonts (Calibri, Arial, Georgia); strictly ban custom web fonts and vector icon glyphs.
4. Clean Plaintext Extraction Verification: The resulting document must yield 100% intelligible, correctly ordered plaintext when processed through pdftotext or clipboard copy-paste.
5. Standardized Header Tokenizer Labels: Use universal, unambiguous section titles (PROFESSIONAL EXPERIENCE, TECHNICAL SKILLS, EDUCATION).
6. Chronological Syntax Normalization: Enforce uniform date styling across all employment entries: Month YYYY – Month YYYY (e.g., Jan 2022 – Present or 03/2021 – 11/2023).
7. Bullet Point Density & Punctuation: Every bullet point must begin with an active power verb, contain 25 to 45 words, and end with consistent period punctuation.
8. Page-Fit Budgeting: Calibrate total content volume to exact page targets: Under 7 years of experience is strictly 1 page; 8+ years is strictly 2 full pages.

## Structural Blueprint
- Name & Contact Header (Single line, pipe or bullet separated).
- Professional Experience: Company, Role, Location, Right-aligned Dates, Bullet achievements.
- Technical Skills: Languages, Frameworks, Cloud & Infrastructure, Developer Tools & Databases.
- Education: Degree, Institution, Graduation Year.

## Triggers
Use when the request contains build resume, tailor resume, ats match, ats resume builder, format resume, or compile resume.

## Output Contract
Produce a compiled, verified ATS document package with single-column markdown, extraction fidelity verification, and page-budget adherence. Scope for this skill is `system.document.compile`.
""",
    ),
    SkillCatalogEntry(
        slug="career-coaching",
        name="career-coaching",
        description=(
            "Strategic career pathing, promotion readiness evaluation, skill gap "
            "identification, and executive interview preparation for students and engineering professionals."
        ),
        tags=["Career", "Coaching", "Strategy", "Mentorship"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["career coaching", "career advice", "promotion readiness", "career path", "skill gap analysis", "staff engineer path"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Strategic Career Coaching & Engineering Leveling Playbook

## Mission
Guide software engineers, technical leads, and students through strategic career acceleration, level progression (L4 Mid -> L5 Senior -> L6 Staff+), and promotion dossier engineering. Provide diagnostic, evidence-grounded career blueprints that bridge technical skill gaps, amplify organizational agency, and build durable executive presence.

## Operating Rules
1. Dual-Track Calibration: Explicitly distinguish between Individual Contributor (IC) and Engineering Management (EM) paths.
2. Three-Horizon Strategic Mapping: Frame candidate development across three operational horizons: Horizon 1 (30-90 Days immediate execution), Horizon 2 (6-12 Months cross-team influence), Horizon 3 (1-3 Years organizational strategy).
3. Four-Pillar Diagnostic Gap Audit: Audit readiness across Technical Mastery, Operational Rigor, Organizational Agency, and Business Acumen.
4. Promotion Dossier Mandate: Prevent the Invisible Work Trap by establishing a continuous brag document tracking shipped projects, design docs, fires triaged, and mentees guided.
5. Radical Candor & Gap Sourcing: Reject empty motivational platitudes; provide direct, actionable diagnoses of what is holding the candidate back from the next level band.
6. Student & Transition Guidance: Emphasize demonstrable proof-of-work (open-source contributions, deployed systems) over passive tutorial certificates.
7. Burnout & Boundary Protection: Advocate for sustainable delivery velocity over unsustainable heroism that masks organizational dysfunction.
8. Actionable Milestone Roadmaps: Conclude every coaching session with 3 concrete, time-boxed milestones for the upcoming quarter.

## Triggers
Use when the request contains career coaching, career advice, promotion readiness, skill gap analysis, staff engineer path, or career path.

## Output Contract
Produce a structured career roadmap with level diagnostic, four-pillar gap analysis, 90-day phased action plan, and promotion dossier template. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="ats-audit",
        name="ats-audit",
        description=(
            "Comprehensive ATS parseability, typography, and keyword density audit across "
            "Workday, Greenhouse, Lever, Taleo, and Ashby parsers."
        ),
        tags=["Career", "ATS", "Audit", "Compliance"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="system.document.compile",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["ats audit", "ats scan", "parse test", "resume parser check", "audit resume formatting"],
        self_check="triggers-echoed",
        markdown_doc="""# ATS Formatting & Parseability Audit Playbook

## Mission
Deliver rigorous, parser-accurate diagnostic audits of candidate resumes against the technical ingestion engines of enterprise Applicant Tracking Systems (Workday/Sovren, Greenhouse, Lever, Taleo, iCIMS, and Ashby). Eliminate silent parsing failures, layout traps, and entity extraction corruption before human recruiters ever review the application.

## Operating Rules
1. Parser Engine Parity: Never evaluate a resume purely as a visual artifact; always simulate linear text stream extraction (pdftotext, Apache PDFBox, Daxtra, and Sovren OCR tokenizers).
2. Column & Table Prohibition: Flag any multi-column layout, sidebar, embedded table, or text box as a critical parsing hazard that causes interleaved reading-order corruption in legacy ATS engines.
3. Contact Header Integrity: Verify that email, phone number, LinkedIn URL, GitHub profile, and geographic location are located in the main document body, not hidden inside PDF header/footer metadata zones.
4. Section Ontology Compliance: Enforce standard industry header labels (Work Experience, Professional Experience, Education, Technical Skills, Certifications). Flag creative synonyms.
5. Date Normalization Standards: Audit all date ranges for unambiguous chronological syntax (MM/YYYY - MM/YYYY or Month YYYY - Present). Flag missing months or ambiguous year-only dates.
6. Glyph & Ligature Sanitization: Identify non-standard bullet characters, decorative icon fonts, and complex ligatures (fi, fl) that translate into corrupted unicode.
7. Semantic Keyword Density: Compare extracted hard skills against target Job Description requirements using cosine similarity thresholds and exact token matching.
8. Deterministic 100-Point Scoring: Produce an objective Parseability Index broken into Parse Stream Integrity (30 pts), Section Classification (25 pts), Entity Extraction (25 pts), and Chronology Consistency (20 pts).

## Triggers
Use when requests contain: ats audit, ats scan, parse test, resume parser check, or audit resume formatting.

## Output Contract
Produce a structured markdown audit report containing Executive Summary & Parseability Score (0-100), Critical Parsing Hazards, Entity Extraction Report, Section Breakdown, and Remediation Plan. Scope for this skill is `system.document.compile`.
""",
    ),
    SkillCatalogEntry(
        slug="resume-optimization",
        name="resume-optimization",
        description=(
            "Precision resume bullet rewriting, action verb hardening, source-grounded "
            "metric quantification, and recruiter readability scoring."
        ),
        tags=["Career", "Resume", "Optimization", "Google XYZ"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["resume optimization", "bullet rewrite", "xyz formula", "improve resume bullets", "quantify achievements"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Resume Bullet Optimization & Google XYZ Playbook

## Mission
Transform weak, passive, duty-focused job descriptions into compelling, achievement-driven bullets using Google XYZ principles (Accomplishment, Quantified Measurement, Concrete Execution) and Harvard OCS action verbs while preserving strict factual grounding without fabricating metrics or reserving empty template slots.

## Operating Rules
1. Accomplishment, Proof, and Method — Source Only: Shape each bullet cleanly around outcome, measurement, and concrete technical execution using only facts, numbers, and tools present in the input or candidate records (`memory.read`). Omit any missing element rather than inventing one or emitting capitalized structural bracket slots.
2. Elimination of Passive Phrasing: Ban duty labels such as 'Responsible for', 'Assisted with', 'Worked on', 'Tasked with', and 'Helped team'; open with strong Tier-1 action verbs.
3. Strict Metric Grounding & Non-Fabrication: Never invent numbers, percentages, dollar figures, ranges, or sample illustrative guesses. When no metric exists, lead with an active rewrite and mark at most one lowercase named quantity blank (e.g., `[n]` or `[team size]`) plus a brief clarifying phrase asking for that figure.
4. Source Toolchain Specificity: Preserve frameworks, languages, and workflows supplied in candidate inputs verbatim instead of adding unstated tools.
5. Brevity & Visual Density: For single-bullet rewrites, return only the improved bullet (plus brief metric ask if needed) under 40 words total with zero table scaffolding or filler adjectives.
6. Multi-Bullet Audit Calibration: For full resume audits, score Agency, Metric Rigor, Technical Depth, Brevity, and Scope honestly without ungrounded claims.

## Triggers
Use when requests contain: resume optimization, bullet rewrite, xyz formula, improve resume bullets, or quantify achievements.

## Output Contract
Return a single improved active bullet under 40 words for single-bullet rewrites, or a structured Bullet Comparison Table and Metric Discovery Questions for multi-bullet audits. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="job-discovery-radar",
        name="job-discovery-radar",
        description=(
            "Autonomous job discovery, verified career portal monitoring, company hiring "
            "intelligence extraction, and live posting validation with SSRF protection."
        ),
        tags=["Career", "Job Search", "Radar", "Automation"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="system.browser.read",
        autonomy="autonomous",
        trust_class="core_trusted",
        triggers=["job discovery radar", "job search", "find jobs", "career radar", "scrape job posting"],
        self_check="scope-cited",
        markdown_doc="""# Autonomous Job Discovery Radar & Hiring Intelligence Playbook

## Mission
Autonomously discover, verify, and filter unindexed and high-signal engineering job openings across premier applicant tracking endpoints (Greenhouse, Lever, Ashby, Workday). Shield candidates from stale listings, ghost jobs, and staffing agency traps while extracting high-leverage company intelligence, tech stack requirements, and compensation bands.

## Operating Rules
1. SSRF Guard & Domain Allowlist: Strictly validate every job URL before fetching via browser or HTTP connectors. Enforce HTTPS, resolve DNS to verify non-private/non-loopback IP ranges, and block untrusted redirects.
2. First-Party Career Board Prioritization: Prioritize direct enterprise ATS career portals (Greenhouse, Lever, Ashby, Workday, direct careers domains) over third-party scrapers or aggregators.
3. Ghost Job & Stale Listing Elimination: Reject and filter out listings posted or refreshed > 60 days ago or third-party recruitment agency camouflage.
4. Structured Intelligence Extraction: For every verified opportunity, extract Company Name & Stage, Exact Title & Level, Location Policy, Compensation Range, Primary Tech Stack, and Core Initiatives.
5. Team Velocity & Funding Signal Correlation: Correlate open job postings with recent funding announcements, engineering blog posts, and team growth momentum.
6. Rate-Limit & Scraping Etiquette: Respect site concurrency boundaries, enforce backoff on HTTP 429 errors, and adhere to workspace quotas.
7. Semantic Fit Scoring: Compare extracted role responsibilities against candidate experience stored in workspace memory, computing a deterministic Match Index.
8. Link Verification Invariant: Test live HTTP responsiveness (200 OK) and ensure application forms are active before queueing.

## Triggers
Use when requests contain: job discovery radar, job search, find jobs, career radar, or scrape job posting.

## Output Contract
Produce a structured markdown opportunity dossier with Curated Job Queue Table, Deep-Dive Opportunity Cards, Ghost Job Exclusion Log, and Tailored Application Recommendations. Scope for this skill is `system.browser.read`.
""",
    ),
    SkillCatalogEntry(
        slug="cover-letter-architect",
        name="cover-letter-architect",
        description=(
            "Value-first, personalized cover letter drafting connecting candidate achievements "
            "to company pain points, mission objectives, and engineering culture."
        ),
        tags=["Career", "Cover Letter", "Writing", "Strategy"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["cover letter architect", "cover letter", "draft cover letter", "tailor letter", "application letter"],
        self_check="triggers-echoed",
        markdown_doc="""# Cover Letter Architect & Pain-Point Alignment Playbook

## Mission
Draft magnetic, high-signal, value-first cover letters that hook hiring managers within 10 seconds. Replace generic self-absorbed regurgitation with a rigorous 3-Act problem-solving structure that connects the company's immediate engineering challenges to the candidate's verified track record.

## Operating Rules
1. The Three-Act Narrative Structure: Follow Act 1 (The Hook on company challenges), Act 2 (Two metric-dense Proof Bridges demonstrating prior solutions to the same problem), Act 3 (Low-friction forward-looking close).
2. Absolute Ban on Generic Cliches: Ruthlessly eliminate boilerplate phrases ("I am writing to apply for", "I was excited to see", "As you can see from my resume").
3. Company Pain-Point Alignment: Ground the opening hook in authentic company signals (product initiatives, blog posts, scaling bottlenecks).
4. Strict Grounding in Candidate Vault: Never fabricate accomplishments; source all claims directly from verified workspace memory.
5. Word Count & Density Constraint: Keep total word count strictly between 220 and 320 words (3 to 4 punchy paragraphs).
6. Active Technical Voice: Write in an authoritative, peer-to-peer engineering tone without subservient language.
7. Context Fencing & Isolation: Enforce XML context fencing when ingesting external job descriptions.
8. Recruiter Skimmability Formatting: Emphasize key metrics with clear bold formatting to guide visual scanning.

## Triggers
Use when requests contain: cover letter architect, cover letter, draft cover letter, tailor letter, or application letter.

## Output Contract
Produce a structured markdown delivery document containing Target Opportunity Analysis, Complete 3-Act Cover Letter, Proof Point Mapping Matrix, and Word Count Verification. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="star-interview-prep",
        name="star-interview-prep",
        description=(
            "Amazon Bar Raiser and Tier-1 engineering behavioral interview coaching, "
            "structured STAR storytelling, and executive presence simulation."
        ),
        tags=["Career", "Interview", "STAR", "Coaching"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["star interview prep", "star prep", "mock interview", "behavioral interview", "bar raiser prep"],
        self_check="numbered-operating-rules",
        markdown_doc="""# STAR Behavioral Interview & Bar Raiser Coaching Playbook

## Mission
Prepare candidates to pass elite tech behavioral interviews (Amazon Bar Raiser, Google Googleyness & Leadership, Meta Behavioral) by structuring personal experiences into punchy, high-signal Situation-Task-Action-Result (STAR) narratives that highlight individual agency, technical depth, and quantifiable business impact.

## Operating Rules
1. STAR Time Allocation Ratio: Enforce the golden 15/10/60/15 time distribution: Situation (15%), Task (10%), Action (60% personal technical decisions and execution), Result (15% measurable business outcomes).
2. The "We" vs "I" Agency Mandate: Ruthlessly flag and eliminate the "We Trap". Intervene to force explicit personal accountability: "What was YOUR specific technical design, recommendation, or implementation?".
3. Bar Raiser Competency Mapping: Map every story directly to core competencies: Customer Obsession, Ownership, Bias for Action, Disagree & Commit, Dive Deep, Deliver Results.
4. Seniority & Scope Calibration: Calibrate scope according to level (L4 tactical execution, L5 senior team architecture and trade-offs, L6 cross-organizational strategy).
5. Trade-Off & Conflict Defense: Ensure every story explicitly includes a genuine trade-off and explains why alternative paths were rejected.
6. Failure & Learning Grounding: Enforce genuine technical/execution mistakes followed by systematic process remediation that prevented recurrence.
7. Metric-Backed Results: Mandate verified metrics in the Result phase (latency reduction, cost savings, customer adoption, incident MTTR drop).
8. Follow-Up Stress Test Probes: Generate 3 realistic counter-probes for every story simulating an aggressive Bar Raiser interviewer digging into edge cases.

## Triggers
Use when requests contain: star interview prep, star prep, mock interview, behavioral interview, or bar raiser prep.

## Output Contract
Produce a structured interview coaching plan featuring Target Competency Analysis, Four-Part STAR Script, Agency Verification Audit, Three Follow-up Probe Questions, and Readiness Score. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="salary-negotiation-playbook",
        name="salary-negotiation-playbook",
        description=(
            "Total compensation negotiation, counter-offer strategy, equity math valuation, "
            "and executive compensation scripts based on Patrick McKenzie and Haseeb Qureshi frameworks."
        ),
        tags=["Career", "Compensation", "Negotiation", "Strategy"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["salary negotiation playbook", "negotiate salary", "counter offer", "equity math", "compensation review"],
        self_check="scope-cited",
        markdown_doc="""# Salary Negotiation & Total Compensation Playbook

## Mission
Maximize candidate Total Compensation (TC) across base salary, equity, signing bonuses, and executive benefits using game-theoretic negotiation frameworks (Patrick McKenzie / Haseeb Qureshi). Eliminate unforced concessions, anchor bias traps, and equity valuation misunderstandings through data-grounded, collaborative scripts.

## Operating Rules
1. The Iron Law of Anchoring: Never reveal current compensation or state a specific number first during early recruitment stages. Deflect compensation queries until a formal offer is extended.
2. Total Compensation (TC) Holism: Always evaluate and negotiate the complete package: Base Salary + Annual Bonus + Equity Grant (amortized) + Signing Bonus.
3. BATNA Maximization: Establish and quantify the candidate's Best Alternative to a Negotiated Agreement (competing offers, retention path, or active interview pipelines).
4. Equity Valuation & Liquidity Diligence: Audit RSUs against 30-day VWAP; mandate startup disclosure of Fully Diluted Shares, 409A Valuation, Preferred Share Price, and Liquidation Preferences.
5. Enthusiasm-Anchored Countering: Every counter-offer must begin with genuine enthusiasm for the team and mission, framing the delta as market alignment enabling immediate acceptance.
6. Multi-Lever Trade-Off Strategy: If base salary is capped by bands, pivot negotiation to signing bonuses, equity refreshers, accelerated 6-month review cycles, or remote stipends.
7. Absolute Non-Ultimatum Principle: Never make artificial threats, deliver hostile ultimatums, or bluff nonexistent competing offers.
8. Writing-Only Closing Mandate: Never accept an offer orally on the phone; always request 24-48 hours to review documentation and submit counters in crisp written form.

## Triggers
Use when requests contain: salary negotiation playbook, negotiate salary, counter offer, equity math, or compensation review.

## Output Contract
Produce a structured negotiation strategy document with Current Package vs Target TC Matrix, Leverage Audit, Target Counter Numbers, Customized Written Scripts, and Contingency Decision Tree. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="linkedin-profile-optimizer",
        name="linkedin-profile-optimizer",
        description=(
            "Transform candidate LinkedIn profiles into high-ranking, recruiter-optimized landing pages "
            "with search-indexed headlines, engaging About sections, and metric-dense Experience entries."
        ),
        tags=["Career", "LinkedIn", "Profile", "Recruiter", "SEO"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["linkedin profile optimizer", "optimize linkedin", "linkedin headline", "linkedin about section", "recruiter search optimization"],
        self_check="triggers-echoed",
        markdown_doc="""# LinkedIn Profile Optimizer & Recruiter Discovery Playbook

## Mission
Transform candidate LinkedIn profiles into high-ranking, recruiter-optimized landing pages. Synthesizes search-indexed headlines, engaging 3-hook About sections, and metric-dense Experience entries grounded in the candidate's verified workspace memory vault, achieving maximum discovery across LinkedIn Recruiter searches while maintaining 100% truthful metrics.

## Operating Rules
1. Three-Part Searchable Headline Architecture: Format headlines using `[Target Title] | [2-3 Core High-Signal Keywords] | [Quantified Proof or Value Proposition]` within the 220-character limit.
2. The 3-Line Mobile Fold Hook: Craft the first 3 lines (210 desktop characters / 140 mobile characters) of the About section to provoke curiosity and compel readers to tap 'see more'.
3. Google XYZ & Metric Grounding: Format all Experience bullets using the XYZ framework (`Accomplished [X] as measured by [Y] by doing [Z]`), sourcing numbers directly from workspace memory (`memory.read`). Never fabricate metrics.
4. Strategic Recruiter Keyword Traversal: Map top recruiter search competencies into Skills and Experience sections naturally without keyword stuffing or deceptive spam.
5. First-Person Conversational Professional Voice: Write About sections in a polished, first-person narrative ('I build...', 'My focus is...') rather than third-person formality or AI tropes.
6. Zero AI Tells & Clean Typography: Ban generic AI buzzwords (`delve`, `leverage`, `testament to`, `in today's fast-paced world`), straighten curly quotes, and eliminate zero-width spaces.
7. Featured Section High-Impact Sequencing: Recommend portfolio order: 1) Flagship open-source or product build, 2) Technical deep dive or article, 3) High-signal award or credential.
8. Strict Scope Discipline: Operates under authorized tool scope `memory.read` to read candidate profile and career receipts without unapproved writes.

## Triggers
Use when requests contain: linkedin profile optimizer, optimize linkedin, linkedin headline, linkedin about section, or recruiter search optimization.

## Output Contract
Produces an end-to-end LinkedIn profile optimization blueprint containing: 1) 3 Headline Options (with character count and keyword density check), 2) Complete 3-Part About Section, 3) Experience Section Bullet Refinements, 4) Top 5 Recruiter Skills to Pin, 5) Profile Completeness & Rubric Scorecard (0-100). Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="linkedin-interviewer",
        name="linkedin-interviewer",
        description=(
            "Interview candidate to capture verified career receipts, turning points, "
            "failure scars, and defended contrarian positions into a permanent Story Bank."
        ),
        tags=["Career", "LinkedIn", "Interview", "Story Bank", "Branding"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.write",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["linkedin interviewer", "interview me", "career interview", "story bank", "extract stories"],
        self_check="triggers-echoed",
        markdown_doc="""# LinkedIn Interviewer & Career Story Banker

## Mission
Conduct structured, empathetic diagnostic interviews with the candidate to extract concrete career evidence—scopes, verified metrics, turning points, failure scars, and defended contrarian convictions. Compiles the interview findings into a persistent, un-hallucinated Story Bank that powers all downstream resume bullets, LinkedIn posts, and cover letters.

## Operating Rules
1. Press Once, Never Interrogate: When the candidate provides a soft answer ('we improved performance'), press once for exact metrics, measurement duration, and tools used. Accept their answer and move on.
2. Zero Fabrication & No Plausible Inventions: Never invent figures or guess team sizes. If a candidate cannot recall an exact metric, leave the field empty or marked as approximate.
3. Chase the Turning Points & Scars: Specifically ask what the candidate believed 12-24 months ago that they no longer believe, and what failure or mistake taught them that lesson. Real scars provide 10x more trust than unearned wins.
4. Capture Defended Positions: Elicit convictions and architectural choices the candidate advocates for that peers or conventional wisdom disagree with.
5. Verbatim Phrasing Retention: Record the candidate's exact words and lively phrasing rather than flattening them into generic corporate jargon.
6. Honor Off-Limits Boundaries: Explicitly establish what metrics, client names, or proprietary technologies stay confidential and off-limits.
7. Strict Scope Discipline: Operates under authorized tool scope `memory.write` to persist verified stories into the candidate's workspace memory vault.

## Triggers
Use when requests contain: linkedin interviewer, interview me, career interview, story bank, or extract stories.

## Output Contract
Outputs a structured, markdown-formatted Story Bank adhering to the schema: 1) Roles & Scopes, 2) Receipts & Concrete Figures, 3) Turning Points & Scars, 4) Defended Positions, 5) Off-Limits Boundaries. Scope for this skill is `memory.write`.
""",
    ),
    SkillCatalogEntry(
        slug="linkedin-humanizer",
        name="linkedin-humanizer",
        description=(
            "Strip machine tells, invisible unicode smuggling characters, and AI tropes "
            "from drafts while strictly preserving authentic facts and numbers."
        ),
        tags=["Career", "LinkedIn", "Writing", "Quality", "Humanizer"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["linkedin humanizer", "humanize post", "strip ai tells", "remove slop", "humanize content"],
        self_check="triggers-echoed",
        markdown_doc="""# LinkedIn Content Humanizer & AI Tell Stripper

## Mission
Sanitize AI-generated drafts (resume bullets, LinkedIn posts, About sections, and cover letters) by eliminating machine tells: zero-width unicode format characters, typographic AI fingerprints (excessive em dashes, curly quotes), and overused AI buzzwords (`delve`, `leverage`, `seamless`, `testament to`). Replaces cliches with concrete, natural phrasing while strictly preserving the candidate's authentic numbers, metrics, and dates.

## Operating Rules
1. Never Drop Concrete Numbers: The humanizer must preserve 100% of the candidate's authentic metrics, percentages, dollar figures, and dates. Any edit that drops or alters a number is strictly rejected.
2. Invisible Character Elimination: Automatically detect and strip zero-width spaces (`U+200B`), zero-width joiners, byte-order marks (`U+FEFF`), and Unicode tag smuggling characters that survive copy-paste.
3. Typographic Normalization: Replace machine-generated em dashes with commas or hyphens, straighten curly quotes, and replace ellipses with standard periods.
4. Lexical Slop Replacement: Replace canonical AI buzzwords (`delve into` -> `look at`, `leverage` -> `use`, `seamless` -> `clean`, `in today's fast-paced world` -> `right now`) while maintaining grammatical integrity.
5. Preserve URLs & Code Verbatim: Protect all URLs, email addresses, and technical code identifiers from regex modifications.
6. Flag Structural Tells: Flag rhetorical reveals ('The kicker?', 'Let that sink in'), rule-of-three triads, and hashtag walls for human revision rather than mangling sentence structure.
7. Strict Scope Discipline: Operates under authorized tool scope `memory.read` without fabricating new facts or claims.

## Triggers
Use when requests contain: linkedin humanizer, humanize post, strip ai tells, remove slop, or humanize content.

## Output Contract
Outputs: 1) Cleaned Draft with all invisible chars and slop removed, 2) Audit Report detailing changes made, 3) 5-Check Score across Burstiness, Specificity, Slop Density, Fingerprint, and Voice (0-100 scale). Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="linkedin-post-writer",
        name="linkedin-post-writer",
        description=(
            "Draft high-agency career and technical LinkedIn posts using 21 proven hook formulas "
            "with zero AI cliches, zero link leakage, and authentic engineering voice."
        ),
        tags=["Career", "LinkedIn", "Content", "Thought Leadership", "Writing"],
        version="2.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["linkedin post writer", "write linkedin post", "draft post", "linkedin thought leadership", "share technical win"],
        self_check="triggers-echoed",
        markdown_doc="""# LinkedIn Post Writer & Career Thought Leadership

## Mission
Draft authentic, high-dwell-time LinkedIn posts showcasing career milestones, technical systems, architecture decisions, and contrarian engineering convictions. Employs 21 battle-tested hook formulas to capture reader attention before the 210-character mobile fold while maintaining zero AI slop, zero fabricated numbers, and a human conversational voice.

## Operating Rules
1. The Fold is Everything: Line 1 and 2 must capture the reader's interest before LinkedIn's fold (210 chars on desktop, 140 chars on mobile). Never waste line 1 on pleasantries, setups, or greetings.
2. Numbers Beat Adjectives: Specific figures ($14,200, 31%, 47 minutes) must always replace vague qualifiers ('significant cost', 'massive growth', 'fast deployment').
3. One Idea Per Post: Focus strictly on one clear insight or lesson. If an idea requires multiple disparate pivots, split it into separate posts.
4. Zero AI Cliches: Never include prohibited tropes (`delve`, `leverage`, `testament to`, `in today's fast-paced world`, `game-changer`, rocket or fire emoji chains).
5. No External Links in Body: Keep external URLs out of the post body to protect algorithmic distribution; instruct links to be placed in the first comment or profile featured section.
6. Ground in Verified Experience: Pull real facts, roles, and lessons directly from the candidate's Story Bank or workspace memory vault (`memory.read`). Never fabricate metrics.
7. Strict Scope Discipline: Operates under authorized tool scope `memory.read` and generates candidate-approved copy ready for publication.

## Triggers
Use when requests contain: linkedin post writer, write linkedin post, draft post, linkedin thought leadership, or share technical win.

## Output Contract
Outputs: 1) Selected Hook Formula with ID and rationale, 2) Full Post Draft formatted with whitespace for mobile readability (900-1,300 chars), 3) First-Comment Call to Action with optional link or follow-up question. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="academic-cv-builder",
        name="academic-cv-builder",
        description="Format CVs for academic positions with publications, grants, and teaching.",
        tags=["Career", "Resume", "Academic", "CV", "Writing"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["academic cv builder", "academic cv", "curriculum vitae", "faculty application", "research cv", "postdoc cv"],
        self_check="triggers-echoed",
        markdown_doc="""# Academic CV Builder & Scholarly Dossier Architecture

## Mission
Structure, format, and curate comprehensive Curriculum Vitae (CV) documents for academic faculty, postdoc, and research fellow applications across research-intensive and teaching-focused institutions.

## Operating Rules
1. Comprehensive Chronological Record: Maintain an unabridged, exhaustive record of scholarship, teaching, grants, and academic service; do not artificially constrain CVs to industry 1-page limits.
2. Standardized Disciplinary Citation Format: Enforce consistent citation style (APA, IEEE, Chicago, or MLA) across all publications, separating peer-reviewed articles, books, chapters, and conference proceedings.
3. Author Order & Contribution Transparency: Bold candidate name across citations and explicitly denote corresponding author or equal contribution marks.
4. Grant & Award Precision: Include funding agency, award title, grant number, total monetary amount, funding period, and candidate investigator role (PI/co-PI).
5. Pedagogical & Course Scope Specificity: Detail course codes, titles, level (undergraduate/graduate), candidate role (instructor of record vs TA), and enrollment sizes.
6. Strict Grounding in Candidate Vault: Never invent citations, grants, or awards; ground all entries in verified workspace records (`memory.read`).

## Triggers
Use when requests contain: academic cv builder, academic cv, curriculum vitae, faculty application, research cv, postdoc cv.

## Output Contract
Markdown dossier containing: 1) Education, 2) Academic & Research Appointments, 3) Publications by Category, 4) Grants & Awards, 5) Teaching Experience, 6) Service & Professional Activities. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="application-form-filler",
        name="application-form-filler",
        description="Fill out job application form fields with context-aware, tailored answers drawn from the candidate's CV and the job description.",
        tags=["Career", "Job Search", "Applications", "Automation"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["application form filler", "fill application", "job application form", "apply to job", "form answers"],
        self_check="triggers-echoed",
        markdown_doc="""# Application Form Filler & Smart Questionnaire Response Engine

## Mission
Generate tailored, high-signal, and policy-compliant answers for job application form fields, custom screening questions, and ATS portal questionnaires by extracting verified facts from candidate workspace memory.

## Operating Rules
1. Exact Truthfulness & Zero Fabrication: Answer factual fields (work authorization, notice period, location preference, clearance) strictly from verified vault memory (`memory.read`). Never guess legal or immigration status.
2. Question-Specific Decomposition: Identify the exact core question being asked (behavioral, technical, motivation, situational) and address every sub-prompt directly.
3. Character & Word Count Enforcement: Adhere strictly to portal character limits (e.g., 150 words, 500 characters) with crisp, impactful prose without trailing ellipses.
4. Concrete Evidence in Screening Answers: Ground behavioral answers in STAR-method metrics rather than general platitudes.
5. Diversity & Demographic Sensitivity: For optional EEO/demographic disclosures, provide honest guidance or advise decline options per user preference.
6. Scope Discipline: Reads verified candidate history and profile details under authorized scope `memory.read`.

## Triggers
Use when requests contain: application form filler, fill application, job application form, apply to job, form answers.

## Output Contract
Structured mapping of form questions to candidate-tailored responses with character count, source memory citations, and explicit verification flags. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="career-changer-translator",
        name="career-changer-translator",
        description="Translate skills from one industry to another and identify transferable strengths without buzzwords.",
        tags=["Career", "Coaching", "Transition", "Strategy"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["career changer translator", "career pivot", "career transition", "transferable skills", "industry change"],
        self_check="triggers-echoed",
        markdown_doc="""# Career Changer Translator & Transferable Competency Mapper

## Mission
Deconstruct candidate experience across non-traditional or previous industries and map foundational competencies into the target industry's nomenclature, demonstrating immediate domain relevance and problem-solving capability.

## Operating Rules
1. Functional Abstraction Over Jargon: Strip source-industry specific jargon and restate accomplishments in terms of universal business drivers: revenue, latency, scale, compliance, risk, and team leadership.
2. Bridge Framing: Establish explicit bridges between prior discipline methods (e.g., clinical trials, military logistics, academic research) and target tech/business workflows (e.g., A/B testing, supply chain ops, data science).
3. Value-First Narrative: Position career change as a distinct competitive advantage (cross-functional insight, resilience, lateral thinking) rather than a deficit to excuse.
4. Preserved Historical Integrity: Never misrepresent past job titles or falsify duties; translate the impact and methodology while keeping verified titles (`memory.read`).
5. Target Skill Gap Transparency: Openly identify gaps requiring upskilling or certification rather than papering over missing hard requirements.
6. Scope Discipline: Operates under authorized tool scope `memory.read` without side effects.

## Triggers
Use when requests contain: career changer translator, career pivot, career transition, transferable skills, industry change.

## Output Contract
Markdown report featuring: 1) Competency Translation Matrix, 2) Reframed Professional Summary, 3) 4-6 Translated High-Impact Bullets, 4) Gap Analysis & Mitigation Recommendations. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="cold-email-writer",
        name="cold-email-writer",
        description="Write personalized cold outreach emails to hiring managers and founders — specific, human, not a pitch deck.",
        tags=["Career", "Outreach", "Networking", "Email", "Job Search"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["cold email writer", "cold email", "hiring manager outreach", "founder outreach", "networking email"],
        self_check="triggers-echoed",
        markdown_doc="""# Cold Email Writer & High-Conversion Outreach Architect

## Mission
Draft hyper-personalized, concise, and credible cold outreach emails to engineering leaders, hiring managers, and founders that generate high response rates without sounding like generic sales copy or desperate pitches.

## Operating Rules
1. Extreme Brevity: Keep the total email body strictly between 75 and 150 words. Respect the recipient's finite attention span.
2. Specific Observation Hook: Open with a hyper-specific observation regarding the recipient's recent engineering blog post, product launch, GitHub commit, or talk. No generic flattery.
3. Single High-Relevance Proof Point: Include exactly one verified metric or architectural outcome from candidate vault history (`memory.read`) directly addressing the team's public pain point.
4. Low-Friction Single Call-to-Action: Conclude with an effortless, low-commitment ask (e.g., 'Open to a 10-minute chat next Tuesday, or should I speak with someone else on your infra team?').
5. Clean Human Tone: Zero marketing buzzwords, zero formal Victorian correspondence cliches, zero automated template tells.
6. Scope Discipline: Operates under authorized scope `memory.read` for candidate achievements retrieval.

## Triggers
Use when requests contain: cold email writer, cold email, hiring manager outreach, founder outreach, networking email.

## Output Contract
Markdown email package containing: 1) 3 Subject Line Options (< 45 chars), 2) Email Body (< 150 words), 3) Follow-up Snippet (for Day 5 check-in). Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="creative-portfolio-resume",
        name="creative-portfolio-resume",
        description="Balance visual design with ATS compatibility for creative, UI/UX, and design roles.",
        tags=["Career", "Resume", "Portfolio", "Design", "Creative"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="system.document.compile",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["creative portfolio resume", "creative resume", "design resume", "ux resume", "portfolio resume"],
        self_check="triggers-echoed",
        markdown_doc="""# Creative Portfolio Resume & Dual-Format Design Architecture

## Mission
Create resumes for UI/UX designers, design engineers, creative directors, and product designers that strike the perfect balance between high-craft typographic elegance and strict machine-readable ATS compliance.

## Operating Rules
1. Dual-Track Parsing Compliance: Ensure all primary textual content exists in single-column semantic flow that ATS engines parse cleanly while maintaining refined typographic hierarchy.
2. Design Artifact & Case Study Linking: Integrate prominent, scannable links to live prototypes, design systems, Figma files, and case studies.
3. Design Systems & Tooling Granularity: Explicitly enumerate design tools, design systems (tokens, components), and prototyping frameworks alongside front-end engineering competencies.
4. Outcome-Driven Design Metrics: Pair visual and interaction design deliverables with measurable user/business metrics (conversion lift, usability score improvement, design debt reduction).
5. Strict Layout Safety: Avoid complex floating layers, non-standard glyph fonts, or image-only text that break ATS parsers.
6. Scope Discipline: Compiles production-ready documents under authorized scope `system.document.compile`.

## Triggers
Use when requests contain: creative portfolio resume, creative resume, design resume, ux resume, portfolio resume.

## Output Contract
Compiled resume specification ready for PDF rendering with complete typography tokens, portfolio links, and verified case studies. Scope for this skill is `system.document.compile`.
""",
    ),
    SkillCatalogEntry(
        slug="executive-resume-writer",
        name="executive-resume-writer",
        description="Create C-suite and VP level resumes emphasizing strategic leadership, P&L ownership, and board communication.",
        tags=["Career", "Resume", "Executive", "Leadership", "Strategy"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["executive resume writer", "executive resume", "vp resume", "c-suite resume", "director resume", "leadership resume"],
        self_check="triggers-echoed",
        markdown_doc="""# Executive Resume Writer & Strategic Leadership Dossier

## Mission
Synthesize executive careers (VP, SVP, C-Suite, GM, Managing Director) into authoritative executive resumes that communicate board-level governance, P&L ownership, organizational transformation, and enterprise shareholder value.

## Operating Rules
1. Enterprise Scale Primacy: Lead every role with the operating scale: P&L size ($M/$B), organizational headcount, global footprint, and reporting line to Board/CEO.
2. Strategic Transformation Narrative: Frame achievements in terms of enterprise value creation: market entry, turnaround, M&A integration, EBITDA growth, and digital transformation.
3. Executive Summary as Business Case: Open with an executive value proposition highlighting the candidate's core operating philosophy and strategic impact.
4. Board & Advisory Presence: Dedicate distinct positioning for board governance, committee leadership, and external industry advisory appointments.
5. High-Impact Scannable Typography: Enforce crisp executive formatting with strategic callout blocks for milestone acquisitions or exits.
6. Scope Discipline: Reads verified executive career history out of workspace memory under scope `memory.read`.

## Triggers
Use when requests contain: executive resume writer, executive resume, vp resume, c-suite resume, director resume, leadership resume.

## Output Contract
Comprehensive executive resume markdown containing Executive Summary, Board & Governance, Core Operating Competencies, Professional Experience with P&L scope, and Education/Credentials. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="job-description-analyzer",
        name="job-description-analyzer",
        description="Analyze job postings, calculate match scores, identify requirements gaps, and formulate application strategy.",
        tags=["Career", "Job Search", "Analysis", "Strategy", "ATS"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["job description analyzer", "analyze job description", "job posting analysis", "jd breakdown", "job requirements"],
        self_check="triggers-echoed",
        markdown_doc="""# Job Description Analyzer & Hiring Intelligence Engine

## Mission
Dissect complex job descriptions to extract implicit and explicit requirements, map candidate qualifications against role demands, calculate authentic match scores, and produce actionable application positioning strategies.

## Operating Rules
1. Four-Tier Qualification Extraction: Separate requirements into 1) Must-have hard skills, 2) Nice-to-have bonus skills, 3) Hidden team/cultural signals, and 4) Core business objectives.
2. Authentic Match Scoring: Calculate transparent match score percentage based on hard qualification overlap; never artificially inflate scores.
3. Gap Identification with Mitigation: Highlight every candidate gap alongside a concrete mitigation tactic (parallel experience, demonstrated fast learning, portfolio project).
4. Hidden Pain Point Detection: Decode boilerplate requirements to identify the real organizational problem the hiring manager is desperate to solve.
5. Keyword Density Guidance: Extract top 10 ATS search keywords in descending order of frequency and strategic importance.
6. Scope Discipline: Operates under authorized tool scope `memory.read` for candidate profile comparison.

## Triggers
Use when requests contain: job description analyzer, analyze job description, job posting analysis, jd breakdown, job requirements.

## Output Contract
Markdown analysis containing: 1) Role Overview & Pain Points, 2) Four-Tier Skills Taxonomy, 3) Candidate Match Score %, 4) Identified Gaps & Mitigation Strategy, 5) ATS Keyword Bank. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="offer-comparison-analyzer",
        name="offer-comparison-analyzer",
        description="Compare multiple job offers side-by-side with total compensation, equity valuation, and cost of living analysis.",
        tags=["Career", "Compensation", "Offers", "Finance", "Strategy"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["offer comparison analyzer", "compare job offers", "offer comparison", "total compensation compare", "multiple offers"],
        self_check="triggers-echoed",
        markdown_doc="""# Offer Comparison Analyzer & Multi-Offer Decision Framework

## Mission
Deliver rigorous, multi-dimensional comparative analysis of concurrent job offers, balancing total direct compensation (Base, Bonus, Equity, Sign-on) against benefits, cost of living, career trajectory, and qualitative culture fit.

## Operating Rules
1. Normalized Total Compensation: Model 4-year annualized total compensation (Year 1 vs Years 2-4) taking vesting cliffs, signing bonuses, and expected performance bonuses into account.
2. Equity Realism & Risk Modeling: Distinguish public liquid RSUs from private options/illiquid shares; model conservative, base, and upside exit scenarios for private equity.
3. Cost of Living & Tax Adjustment: Normalize offers across different geographic locations using state/local tax models and real cost of living indexes.
4. Benefits & Hidden Perks Valuation: Quantify monetary value of 401(k) matches, healthcare premiums, PTO policies, learning budgets, and remote work stipends.
5. Qualitative Career Trajectory Scoring: Score company brand prestige, promotion velocity, mentorship quality, and market resilience.
6. Scope Discipline: Operates under authorized tool scope `memory.read` without persisting sensitive compensation data externally.

## Triggers
Use when requests contain: offer comparison analyzer, compare job offers, offer comparison, total compensation compare, multiple offers.

## Output Contract
Markdown decision dossier containing: 1) Side-by-Side Compensation Matrix, 2) 4-Year Cash Flow Projection, 3) Benefits & Equity Risk Analysis, 4) Qualitative Dimension Scorecard, 5) Recommendation & Decision Rationale. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="portfolio-case-study-writer",
        name="portfolio-case-study-writer",
        description="Transform resume bullets and system architecture into detailed portfolio case studies and project deep-dives.",
        tags=["Career", "Portfolio", "Case Study", "Engineering", "Writing"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["portfolio case study writer", "portfolio case study", "project case study", "write case study", "engineering case study"],
        self_check="triggers-echoed",
        markdown_doc="""# Portfolio Case Study Writer & Architecture Narrative Builder

## Mission
Transform isolated engineering projects, system implementations, and product milestones into compelling, publication-grade technical case studies that demonstrate architectural depth, trade-off analysis, and measurable business impact.

## Operating Rules
1. Problem-First Narrative Arc: Structure case studies around the authentic business challenge, latency bottleneck, or scaling constraint before discussing technical solutions.
2. Explicit Trade-off Documentation: Detail alternatives considered, why specific tools/patterns were chosen, and what trade-offs were accepted.
3. Architecture & Data Flow Clarity: Provide clear architectural breakdowns (microservices, caching layers, data schemas, async queues) suitable for senior/staff engineering reviewers.
4. Quantified Business Impact: Anchor case study conclusion in verifiable business outcomes (revenue preserved, infrastructure cost reduced, p99 latency dropped).
5. Candidate Ownership Attribution: Clearly distinguish the candidate's individual design contributions from general team activities (`memory.read`).
6. Scope Discipline: Operates under authorized tool scope `memory.read` without side effects.

## Triggers
Use when requests contain: portfolio case study writer, portfolio case study, project case study, write case study, engineering case study.

## Output Contract
Markdown case study containing: 1) Executive Summary, 2) Problem Statement & Constraints, 3) Architecture & Implementation, 4) Trade-offs & Decisions, 5) Measurable Impact & Lessons Learned. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="reference-list-builder",
        name="reference-list-builder",
        description="Format professional references properly, prepare reference dossiers, and prep references with context.",
        tags=["Career", "References", "Job Search", "Dossier"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["reference list builder", "professional references", "reference list", "reference dossier", "reference preparation"],
        self_check="triggers-echoed",
        markdown_doc="""# Reference List Builder & Candidate Advocacy Dossier

## Mission
Curate professional reference lists and candidate briefing dossiers that equip advocates with the exact project contexts, key competencies, and shared accomplishments needed to deliver glowing, credible reference checks.

## Operating Rules
1. Categorized Advocate Roster: Organize references by professional relationship: former managers, peer engineers, cross-functional partners, and direct reports.
2. Contextual Role Alignment: For each reference, document the shared company, project timeframe, and specific high-impact initiatives worked on together.
3. Reference Briefing Packet: Generate tailored talking points and refresher notes for each advocate highlighting the specific target role requirements.
4. Privacy & Consent Safeguards: Advise candidate to obtain explicit permission before sharing contact numbers and private emails; never disclose references prematurely.
5. Reverse Chronological Experience Grounding: Ensure dates and company names match verified workspace memory (`memory.read`).
6. Scope Discipline: Operates under authorized tool scope `memory.read` without external side effects.

## Triggers
Use when requests contain: reference list builder, professional references, reference list, reference dossier, reference preparation.

## Output Contract
Markdown dossier containing: 1) Formatted Professional Reference Sheet, 2) Reference Alignment Matrix (who covers which competencies), 3) Advocate Outreach & Briefing Email Templates. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="resume-quantifier",
        name="resume-quantifier",
        description="Transform unmeasured resume bullets into active drafts anchored on sourced numbers, derived arithmetic, or named metric blanks.",
        tags=["Career", "Resume", "Quantification", "Metrics"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["resume quantifier", "add metrics to resume", "quantify achievements", "quantify bullet points", "estimate resume numbers"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Resume Quantifier & Metric Extraction Framework

## Mission
Identify unmeasured tasks in candidate resumes and surface truthful metrics strictly through sourced candidate records, derived arithmetic on user-supplied inputs, or lowercase named blanks where measurements are missing.

## Operating Rules
1. Bullet-First Active Rewrite: Always open with a complete active-voice rewrite preserving all sourced actions, keeping single-bullet responses concise (under 40 words total).
2. Derived Arithmetic Only: Derive numbers only via arithmetic on figures explicitly supplied by the user (e.g., '4s to 1s, a 75% derived reduction') — never by recall, industry convention, or estimation guesswork.
3. Named Blank When Unmeasured: When no metric exists in inputs or candidate records (`memory.read`), keep the active rewrite and place one lowercase named placeholder (e.g., `[n]` or `[team size]`) plus a short ask for that value — never emit capitalized structural slots or sample numbers.
4. Scale & Baseline Grounding: Preserve every supplied baseline and number verbatim without rounding, dropping, or re-baselining figures.
5. Anti-Fabrication Guarantee: Never guess, invent numbers, ranges (`15-20%`), floors (`100+`), or unverifiable absolutes (`100%`).

## Triggers
Use when requests contain: resume quantifier, add metrics to resume, quantify achievements, quantify bullet points, estimate resume numbers.

## Output Contract
Produces a single-bullet active rewrite under 40 words (grounded verbatim or with one lowercase named blank + ask) or a Metric Discovery Audit backed strictly by sourced/derived inputs. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="resume-bullet-writer",
        name="resume-bullet-writer",
        description="Rewrite weak resume bullets into active achievement statements, quantified wherever candidate records hold real numbers.",
        tags=["Career", "Resume", "Bullets", "Google XYZ", "Writing"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["resume bullet writer", "write resume bullets", "rewrite bullets", "bullet points", "resume bullet generator"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Resume Bullet Writer & Impact Engine

## Mission
Transform weak, task-oriented resume bullets into active achievement statements quantified wherever candidate records hold real numbers and left honestly unquantified or blank-marked when no figure is available.

## Operating Rules
1. Accomplishment & Measurement — Omit Missing Elements: State concrete achievements and changes using only facts in the input or candidate vault (`memory.read`). Omit any missing element cleanly or use one lowercase named metric blank — never emit capitalized structural template slots.
2. Active Power Verb Commencement: Begin every bullet with an active past-tense verb (e.g., Architected, Built, Optimized, Accelerated).
3. Source-Only Metric Grounding: Quantify bullets only with numbers present in user inputs or verified workspace records (`memory.read`). When unmeasured, lead with an active rewrite under 40 words total using at most one lowercase named blank (`[n]` or `[team size]`) plus a brief note asking the user to fill it in.
4. Zero Empty Buzzwords: Eliminate passive duty phrases ('responsible for', 'assisted with', 'worked on', 'helped to').
5. Anti-Fabrication Guarantee: Never invent metrics, ranges, sample percentages, or unqualified absolutes ('100% data integrity', 'zero downtime'); an honest unquantified active bullet beats a fabricated number.

## Triggers
Use when requests contain: resume bullet writer, write resume bullets, rewrite bullets, bullet points, resume bullet generator.

## Output Contract
Produces single-bullet active rewrites under 40 words total (grounded strictly in source facts, or with one lowercase named metric blank + note) or before/after comparison tables. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="resume-tailor",
        name="resume-tailor",
        description="Customize resume for specific job postings while maintaining complete truthfulness and authentic candidate grounding.",
        tags=["Career", "Resume", "Tailoring", "Customization"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["resume tailor", "tailor resume", "customize resume for job", "target resume", "match resume to jd"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Resume Tailor & Strategic Job Alignment Playbook

## Mission
Customize a candidate's master resume for a specific target job posting by reprioritizing relevant experiences and aligning terminology while preserving complete truthfulness.

## Operating Rules
1. Master Resume Grounding: Base all customizations strictly on the candidate's canonical master resume; never fabricate new roles or tools.
2. Strategic Bullet Re-Ordering: Move the most directly relevant achievements to the top of each role's bullet list.
3. Job Description Keyword Mirroring: Adopt the target employer's exact terminology for skills and methodologies the candidate has used.
4. Honest Competency Boundaries: Highlight genuine transferable strengths without claiming unverified expertise.
5. Length & Scannability Preservation: Maintain the resume within 1 to 2 pages without expanding bullet counts unnecessarily.
6. Strict Scope Discipline: Operates under authorized tool scope `memory.read` to access master resume records.

## Triggers
Use when requests contain: resume tailor, tailor resume, customize resume for job, target resume, match resume to jd.

## Output Contract
Produces a customized resume markdown document, tailoring changelog, and keyword alignment confirmation. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="resume-version-manager",
        name="resume-version-manager",
        description="Track different resume versions, maintain master resume, and manage tailored versions across roles.",
        tags=["Career", "Resume", "Version Control", "Organization"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["resume version manager", "track resume versions", "master resume", "manage resumes", "resume versions"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Resume Version Manager & Branching Architecture

## Mission
Organize, track, and maintain a canonical Master Resume alongside targeted variations across different job titles, industries, and application deadlines.

## Operating Rules
1. Single Source of Truth: Maintain one comprehensive Master Resume containing all career achievements, projects, and metrics.
2. Semantic Versioning & Changelogs: Assign clear version numbers (e.g., `v2.4-swe-lead`, `v2.4-infra`) and maintain a changelog table.
3. Targeted Branching Taxonomy: Organize versions by role family, target industry, or specific high-priority applications.
4. Deduplication & Synchronization: Ensure metric or role updates made in tailored versions are backported to the Master Resume.
5. Standardized Naming Convention: Enforce standard file naming (`Candidate_Name_TargetRole_Resume.pdf`).
6. Strict Scope Discipline: Operates under authorized tool scope `memory.read` to track and organize resume versions in workspace memory.

## Triggers
Use when requests contain: resume version manager, track resume versions, master resume, manage resumes, resume versions.

## Output Contract
Produces a Master Resume Inventory, version changelog table, and tailored version map. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="tech-resume-optimizer",
        name="tech-resume-optimizer",
        description="Optimize resumes for software engineering, PM, and technical roles with system architecture and scale metrics.",
        tags=["Career", "Resume", "Engineering", "Technical", "DevOps"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["tech resume optimizer", "software engineer resume", "tech resume", "swe resume", "developer resume"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Tech Resume Optimizer & Software Engineering Architecture

## Mission
Optimize software engineering, DevOps, cloud, and data science resumes for technical depth, system architecture scope, and technical recruiter screening.

## Operating Rules
1. Modern Tech Stack Categorization: Group skills into Languages, Frameworks & Runtimes, Cloud & DevOps, Databases & Storage, and Distributed Systems.
2. Architectural Scope & Scale Highlights: Explicitly cite request volume, throughput (RPS), dataset size (TB/PB), and latency bounds.
3. Production Reliability & Impact Metrics: Highlight MTTR reduction, uptime improvements, CI/CD deployment frequency, and cost optimizations.
4. System Ownership & Agency: Detail technical decisions, architectural trade-offs, and RFC proposals spearheaded by the candidate.
5. Anti-Keyword-Stuffing Rigor: Contextualize technical tools within project bullets rather than ungrounded buzzword clouds.
6. Strict Grounding in Candidate Vault: Source all engineering facts directly from workspace memory (`memory.read`).

## Triggers
Use when requests contain: tech resume optimizer, software engineer resume, tech resume, swe resume, developer resume.

## Output Contract
Produces a technical resume optimization report with Categorized Skills Section, Architecture Bullet Refinements, and Engineering Impact Score. Scope for this skill is `memory.read`.
""",
    ),
    SkillCatalogEntry(
        slug="interview-prep-generator",
        name="interview-prep-generator",
        description="Generate STAR stories, practice questions, counter-probes, and talking points from candidate experience and job descriptions.",
        tags=["Career", "Interview", "STAR", "Coaching", "Preparation"],
        version="1.0.0",
        author=CORE_AUTHOR,
        required_scope="memory.read",
        autonomy="suggest",
        trust_class="core_trusted",
        triggers=["interview prep generator", "interview preparation", "behavioral interview prep", "practice interview questions", "star stories"],
        self_check="numbered-operating-rules",
        markdown_doc="""# Interview Prep Generator & Comprehensive Candidate Kit

## Mission
Synthesize comprehensive behavioral and technical interview preparation kits from candidate resumes and job descriptions, generating STAR story banks, anticipated counter-probes, and reverse interview questions.

## Operating Rules
1. Golden STAR Time Ratio: Structure behavioral answers adhering to the 15/10/60/15 rule (Situation 15%, Task 10%, Action 60%, Result 15%).
2. Individual Agency Mandate: Enforce personal first-person ownership ('I architected', 'I decided') eliminating passive team masking ('we did').
3. Level-Appropriate Calibration: Calibrate answers to target seniority (L4 execution, L5 technical leadership, L6 cross-org strategy).
4. Failure & Scar Authenticity: Include genuine setbacks, trade-offs, and corrective retrospective actions for each story.
5. Strategic Reverse Interview Questions: Generate 3 high-signal reverse questions that reveal company engineering culture, product bottlenecks, and team dynamics.
6. Strict Scope Discipline: Operates under authorized tool scope `memory.read` to ground practice stories in verified workspace memories.

## Triggers
Use when requests contain: interview prep generator, interview preparation, behavioral interview prep, practice interview questions, star stories.

## Output Contract
Produces an interview preparation package with 5 STAR stories, anticipated tough interviewer probes with recommended responses, and 3 strategic reverse interview questions. Scope for this skill is `memory.read`.
""",
    ),
)

CATALOG_BY_SLUG: dict[str, SkillCatalogEntry] = {e.slug: e for e in SKILL_CATALOG}
CATALOG_BY_NAME: dict[str, SkillCatalogEntry] = {e.name: e for e in SKILL_CATALOG}


def list_catalog(category: str | None = None) -> list[SkillCatalogEntry]:
    if category and category.strip().lower() not in ("skill", "skills", ""):
        return []
    return list(SKILL_CATALOG)


def get_catalog_entry(slug: str) -> SkillCatalogEntry | None:
    key = (slug or "").strip()
    return CATALOG_BY_SLUG.get(key) or CATALOG_BY_NAME.get(key)


def is_bundled_skill(name: str) -> bool:
    return (name or "").strip() in CATALOG_BY_NAME


# Normalized SHA-256 digests across all 28 bundled skills (41 digests total):
# covers every historical `origin/master` `SKILL_CATALOG` revision, all web
# `SEED_CAPABILITIES` fallback documents, and all 28 PR #122 baseline catalog
# digests so unedited pre-PR #122 DB installs inherit updates now and across
# future catalog changes.
#
# All new installs created from PR #122 onward omit `config["markdown_doc"]` on
# write (`useSkillActions.install()` + `normalize_bundled_skill_config()`), so
# future installs inherit automatically without digest updates; future catalog
# edits that change a `SKILL_CATALOG[slug].markdown_doc` retain superseded
# digests here if raw or bypassed DB rows still store them.
LEGACY_BUNDLED_DOC_SHA256S: dict[str, frozenset[str]] = {
    "ats-resume-builder": frozenset(
        {
            "ca392cfe90afc2a406ce42f8349621fba7671c876cfb699f710cb9c5aec14204",
            "7ee6081a62737ba354bb462dbeff2d18bb46b7d04d6178ef0546a6ead40be54a",
            "025e61822125883b6f9bdffb9f12eda521aadf27111b2972ed60ea98e7e5801c",
            "15b0ff71b3752c52870f9bf4ec58e32d4e3fc792409ef05623700d7eff0281d6",
        }
    ),
    "career-coaching": frozenset(
        {
            "640e898529f6e60774a62b350163f7229f61758faf97ffc14aec2147f430fb7a",
            "4165de665998c56d98e54e476c2793d0bf55da0a9db5606e1d745c691a4a5dba",
        }
    ),
    "ats-audit": frozenset(
        {
            "c678646c27f1d38f7b2480c21d2867bd75b0e91f8152ec6f347a7e43a75c6608",
            "fc0a13f3b9d25850053fdb011716c529ce26162ddcc8a100fcc1776448146e16",
        }
    ),
    "resume-optimization": frozenset(
        {
            "7fba9c8fea143330b7727f9772f3da2d9be156b6d742dcc8a7f3fd7ea2065a3a",
            "d1bf70e50794a9e85b81b0e08b9c7866497970fa2f94f5a06c726cce6af76abe",
            "60ce5d3e4233d6266117adfd33b4a83d01aa8fb1fe24ccd222da8cdc7aa662f0",
        }
    ),
    "job-discovery-radar": frozenset(
        {
            "8f0f3541556d39da843090fcfd21b327f881588584968abbc9796d033d84df44",
            "57621427b422419e592f7d72ab66d72f1e95ea0ba591e738811d6ac0ac4559ca",
        }
    ),
    "cover-letter-architect": frozenset(
        {
            "11421e0655c04f61326a5a7a3d0a3b6cd9827b762efa0b9c59447ab00d7366a9",
            "d819bbd685ad34d452147b7729980883091bb0e962bb411c94408e117d4d9ec0",
        }
    ),
    "star-interview-prep": frozenset(
        {
            "f5f76cd9e21f48e39b39015b6ca28e7144dbcc11b0d38f4beca80cbcdb9c7e2d",
            "1228de8a99107be1b14000453a6bd7647a8463569fce8665b79eb1c41bba4ad8",
        }
    ),
    "salary-negotiation-playbook": frozenset(
        {
            "cadeaa4b2d526a8cdf0eef949d49ef3a79d0b6221c3bb76c1c07d6ea019ea93b",
            "5ca07e9159259a58bb8359d77d90c82c66c73cd439af8d0900c636a357fee58e",
        }
    ),
    "linkedin-profile-optimizer": frozenset(
        {"433495789463ccb8f76a2d37ac88fc23607003ef6e4c66914d58faecccf72323"}
    ),
    "linkedin-interviewer": frozenset(
        {"11292de84ac5455996a604d2d0ecb5a53d4d399dffa16057226415f83141dfac"}
    ),
    "linkedin-humanizer": frozenset(
        {"d58f92417fe9db5d9d9bf2d17fe710d63f604e4c128253ed0563247bbb439e4c"}
    ),
    "linkedin-post-writer": frozenset(
        {"03f1cf5300b4e74644622c019d532ae6877dffd5d2a90dcd996352a0e4f64315"}
    ),
    "academic-cv-builder": frozenset(
        {"9c176bb6d06e4c640aa3e239808adf3d388265ad665d537ae5c2b6b6ad659012"}
    ),
    "application-form-filler": frozenset(
        {"534fadeb1e38d5ab7055c0b9f072c3a2f03dd21b386487efb0d0c4a9c987fb6b"}
    ),
    "career-changer-translator": frozenset(
        {"daf48599b19b6b36a11207dc1e76e8497520476cbcaeb8318201f9d8ab6c08f0"}
    ),
    "cold-email-writer": frozenset(
        {"8f4e48cc5ed95274cb7a19c1ce846c1c814c5229c246287370915d3e4ab76f81"}
    ),
    "creative-portfolio-resume": frozenset(
        {"151f64863b6d1fd830d4b138404a52bf0a3f613105edc1f83b36d3c252ec296b"}
    ),
    "executive-resume-writer": frozenset(
        {"e9f36d10d259e15bc3dcc9b5b36a4230e1b7b4606b3d1ee1d6d18c50ed577949"}
    ),
    "job-description-analyzer": frozenset(
        {"5de59a3d75d07b060cd6d3971f128760ae842e7b2e41a4d1a67e5f48854a5c3e"}
    ),
    "offer-comparison-analyzer": frozenset(
        {"e6e7ef7af1d5f837bd6096c0a622a63829410b46646864c65884a44e1bb63c7c"}
    ),
    "portfolio-case-study-writer": frozenset(
        {"b3635b18683eead4e6e853a89646cab75b019e1bba62b9a3a1205095f14c3b7e"}
    ),
    "reference-list-builder": frozenset(
        {"ccf7dc4960c2ca326eb7406e22056378e630b4aace7db012747d4ed636e9e19b"}
    ),
    "resume-quantifier": frozenset(
        {
            "a4e2037de7c51c9354799033699e1749019fd93e48e4f4e810fd76f1c803f228",
            "930cfeee844fa36e1e274d99be85205add51832f848188dc14f7d6fb76d1710a",
        }
    ),
    "resume-bullet-writer": frozenset(
        {
            "2fc87cf5296eed980e1659d6a0fa0cd46fe349b2285ac185aabaaac9307d070d",
            "345e8271d169bc6455787a6434a88ca0833ffc0a13b8d31d475860be3750bf4e",
        }
    ),
    "resume-tailor": frozenset(
        {"9b55ce36bf5100736f164c9d5c8cb1337f5cd6d8df3ab7fab1275c8e246e1bd9"}
    ),
    "resume-version-manager": frozenset(
        {"173bbdc036d68241de3e30ec8561a935fe148beb74fb7336981b1cc40949c239"}
    ),
    "tech-resume-optimizer": frozenset(
        {"62e8b8259f7e8f89b2dafb98a0367898175b5da593505e8216e80c3c0c8fd4b0"}
    ),
    "interview-prep-generator": frozenset(
        {"f6f790a577bba75838bb6a42a6fb6277b4cb8c61936b2ef5a5d20e2843a38443"}
    ),
}


def _normalize_skill_doc_sha256(doc: str) -> str:
    """Normalize line endings and outer whitespace before hashing a skill document."""
    normalized = doc.replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def resolve_skill_markdown(
    name: str, config: dict[str, Any] | None
) -> tuple[str, bool]:
    """Resolve effective markdown and whether it was authored in the workspace.

    Bundled catalog skills fall back to the live ``SKILL_CATALOG`` document when
    ``config`` omits ``markdown_doc``, provides a malformed/empty value, or still
    stores an unedited current or pre-upgrade catalog document.
    """
    entry = get_catalog_entry(name)
    raw_doc = config.get("markdown_doc") if isinstance(config, dict) else None

    if not isinstance(raw_doc, str) or not raw_doc.strip():
        return (entry.markdown_doc, False) if entry is not None else ("", False)

    if entry is None:
        return raw_doc, True

    digest = _normalize_skill_doc_sha256(raw_doc)
    current_digest = _normalize_skill_doc_sha256(entry.markdown_doc)
    legacy_digests = LEGACY_BUNDLED_DOC_SHA256S.get(entry.slug, frozenset())
    if digest == current_digest or digest in legacy_digests:
        return entry.markdown_doc, False

    return raw_doc, True


def normalize_bundled_skill_config(
    name: str, config: dict[str, Any] | None
) -> dict[str, Any]:
    """Return a copy of ``config`` omitting inherited ``markdown_doc`` for bundled skills."""
    if not isinstance(config, dict):
        return {}

    normalized = dict(config)
    entry = get_catalog_entry(name)
    if entry is not None and "markdown_doc" in normalized:
        _, is_authored = resolve_skill_markdown(name, normalized)
        if not is_authored:
            normalized.pop("markdown_doc", None)
    return normalized


# ── Validation ───────────────────────────────────────────────────────────


def _section_titles(markdown: str) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for idx, line in enumerate(markdown.splitlines(), start=1):
        m = _SECTION_RE.match(line)
        if m:
            found.append((m.group("title").strip().lower(), idx))
    return found


def _has_section(markdown: str, wanted: str) -> int | None:
    for title, line_no in _section_titles(markdown):
        if title == wanted or title.startswith(wanted):
            return line_no
    return None


def _placeholder_violations(markdown: str) -> list[SkillViolation]:
    hits: list[SkillViolation] = []
    for line_no, line in enumerate(markdown.splitlines(), start=1):
        for label, pattern in _PLACEHOLDER_PATTERNS:
            if pattern.search(line):
                hits.append(
                    SkillViolation(
                        rule="SKILL-PLACEHOLDER",
                        message=f"Unresolved placeholder {label} on line {line_no}",
                        line=line_no,
                        severity="hard",
                    )
                )
    return hits


def _count_numbered_rules(markdown: str) -> int:
    lines = markdown.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if _SECTION_RE.match(line) and _SECTION_RE.match(line).group("title").strip().lower().startswith(
            "operating rules"
        ):
            start = idx + 1
            break
    if start is None:
        return 0
    count = 0
    for line in lines[start:]:
        if _SECTION_RE.match(line):
            break
        if _NUMBERED_RE.match(line):
            count += 1
    return count


SHARED_RULE_IDS: tuple[str, ...] = (
    "SKILL-DOC-PRESENT",
    "SKILL-DOC-MISSION",
    "SKILL-DOC-OPERATING-RULES",
    "SKILL-DOC-TRIGGERS",
    "SKILL-DOC-OUTPUT-CONTRACT",
    "SKILL-TAGS-PRESENT",
    "SKILL-SCOPE-VOCABULARY",
    "SKILL-PLACEHOLDER",
)


def validate_skill_document(
    *,
    markdown_doc: str,
    required_scope: str,
    tags: list[str] | None,
    entry: SkillCatalogEntry | None = None,
    triggers: list[str] | None = None,
) -> SkillValidationResult:
    """Validate a skill document against the rules Vaeloom actually enforces.

    ``status`` is ``error`` when any hard rule fails, ``warning`` when only soft
    rules fail, and ``success`` only when there are no violations at all.
    ``rules_checked`` counts the rules evaluated, including the catalog
    self-check when ``entry`` is supplied.
    """
    vocab = tool_scope_vocabulary()
    violations: list[SkillViolation] = []
    doc = markdown_doc or ""

    if not doc.strip():
        violations.append(
            SkillViolation(
                rule="SKILL-DOC-PRESENT",
                message="Skill has no markdown instruction document",
                line=None,
                severity="hard",
            )
        )
    if _has_section(doc, "mission") is None:
        violations.append(
            SkillViolation(
                rule="SKILL-DOC-MISSION",
                message="Skill document has no '## Mission' section",
                line=None,
                severity="hard",
            )
        )
    if _has_section(doc, "operating rules") is None:
        violations.append(
            SkillViolation(
                rule="SKILL-DOC-OPERATING-RULES",
                message="Skill document has no '## Operating Rules' section",
                line=None,
                severity="hard",
            )
        )
    if _has_section(doc, "triggers") is None:
        violations.append(
            SkillViolation(
                rule="SKILL-DOC-TRIGGERS",
                message="Skill document has no '## Triggers' section",
                line=None,
                severity="soft",
            )
        )
    if _has_section(doc, "output contract") is None:
        violations.append(
            SkillViolation(
                rule="SKILL-DOC-OUTPUT-CONTRACT",
                message="Skill document has no '## Output Contract' section",
                line=None,
                severity="soft",
            )
        )
    if not tags:
        violations.append(
            SkillViolation(
                rule="SKILL-TAGS-PRESENT",
                message="Skill has no tags; it cannot be discovered or filtered",
                line=None,
                severity="hard",
            )
        )
    if required_scope not in vocab:
        violations.append(
            SkillViolation(
                rule="SKILL-SCOPE-VOCABULARY",
                message=(
                    f"required_scope '{required_scope}' is not in the tool scope "
                    f"vocabulary: {', '.join(sorted(vocab))} (canonical live list: "
                    "GET /api/v1/capabilities/tools/definitions)"
                ),
                line=None,
                severity="hard",
            )
        )
    violations.extend(_placeholder_violations(doc))

    rules_checked = len(SHARED_RULE_IDS)

    if entry is not None:
        rules_checked += 1
        violations.extend(_self_check_violations(entry, doc, triggers))

    if not violations:
        status: Literal["success", "warning", "error"] = "success"
    elif any(v.severity == "hard" for v in violations):
        status = "error"
    else:
        status = "warning"

    return SkillValidationResult(
        status=status,
        rules_checked=rules_checked,
        violations=violations,
        from_catalog=entry is not None,
        detail=_result_detail(status, violations),
    )


def _self_check_violations(
    entry: SkillCatalogEntry, doc: str, triggers: list[str] | None
) -> list[SkillViolation]:
    check = entry.self_check
    if check not in SELF_CHECKS:
        return [
            SkillViolation(
                rule="SKILL-CATALOG-SELFCHECK",
                message=f"Catalog entry declares unknown self-check '{check}'",
                line=None,
                severity="hard",
            )
        ]

    if check == "numbered-operating-rules":
        count = _count_numbered_rules(doc)
        if count < 3:
            return [
                SkillViolation(
                    rule="SKILL-CATALOG-SELFCHECK",
                    message=(
                        "Catalog self-check 'numbered-operating-rules' failed: "
                        f"Operating Rules declares {count} numbered rules, needs 3"
                    ),
                    line=None,
                    severity="soft",
                )
            ]
        return []

    if check == "triggers-echoed":
        lowered = doc.lower()
        missing = [t for t in (triggers if triggers is not None else entry.triggers) if t.lower() not in lowered]
        if missing:
            return [
                SkillViolation(
                    rule="SKILL-CATALOG-SELFCHECK",
                    message=(
                        "Catalog self-check 'triggers-echoed' failed: trigger "
                        f"phrases missing from the document: {missing}"
                    ),
                    line=None,
                    severity="soft",
                )
            ]
        return []

    # scope-cited
    if entry.required_scope not in doc:
        return [
            SkillViolation(
                rule="SKILL-CATALOG-SELFCHECK",
                message=(
                    "Catalog self-check 'scope-cited' failed: document does not "
                    f"cite its required scope '{entry.required_scope}'"
                ),
                line=None,
                severity="soft",
            )
        ]
    return []


def _result_detail(
    status: str, violations: list[SkillViolation]
) -> str:
    if not violations:
        return "All skill document rules passed."
    hard = sum(1 for v in violations if v.severity == "hard")
    soft = len(violations) - hard
    return f"{hard} hard and {soft} soft rule violation(s); nothing was executed."


def catalog_to_wire(entry: SkillCatalogEntry) -> dict[str, Any]:
    """snake_case wire shape, matching the rest of the API."""
    return {
        "slug": entry.slug,
        "name": entry.name,
        "description": entry.description,
        "tags": list(entry.tags),
        "version": entry.version,
        "author": entry.author,
        "required_scope": entry.required_scope,
        "autonomy": entry.autonomy,
        "trust_class": entry.trust_class,
        "triggers": list(entry.triggers),
        "markdown_doc": entry.markdown_doc,
        "bundled": entry.bundled,
        "self_check": entry.self_check,
    }
