"""
Orchestrator Router — upgraded to wire all specialist agents + QA gate.
Two-stage intent classification: coarse category -> specific agent.
"""
import logging
import time
from typing import Any

from api.agents.qa_agent.handler import QAAgent, QAValidationResult
from api.infrastructure.agent_eval import detect_adversarial_prompt
from api.infrastructure.agent_observability import (
    AgentMetric,
    agent_span,
    kill_switch,
    metrics_collector,
    workspace_limiter,
)

from .agent_discovery import agent_registry as AGENT_REGISTRY
from .loop import AgentRequest, run_agent_loop

logger = logging.getLogger(__name__)

def _is_complex_multi_agent(message: str) -> bool:
    """Quick check without importing supervisor (avoids circular)."""
    clean_message = message.split("\n\n[")[0].strip() if "\n\n[" in message else message
    if len(clean_message.split()) < 8:
        return False
    try:
        from .capability_registry import capability_registry
        candidates = capability_registry.resolve_candidate_capabilities(clean_message, top_k=5)
        unique_agents = {c.agent_id for c in candidates}
        return len(unique_agents) >= 2
    except Exception:
        return False


# ── Intent Classification Categories ───────────────────────────────

CATEGORY_AGENT_MAP = {
    "document_organization": ["organization", "workspace", "document", "pdf"],
    "career_resume": ["resume", "ats"],
    "job_search": ["job_search", "application", "internship"],
    "communication": ["gmail"],
    "schedule_time": ["scheduler", "calendar"],
    "memory_extraction": ["memory"],
    "planning_research": ["planning", "research"],
    "career_development": ["career", "learning"],
    "research_github": ["research", "github"],
    "coding_interview": ["coding"],
    "reminders_analytics": ["reminder", "analytics"],
    "recommendations": ["recommendation"],
    "reflection": ["reflection", "self_improvement"],
    "security_monitoring": ["security"],
    "integrations": ["connector", "plugin", "drive"],
}

# Keywords for coarse category classification
CATEGORY_KEYWORDS = {
    "document_organization": ["organize", "file", "rename", "folder", "categorize", "duplicate", "move", "workspace", "sprawl", "hierarchy", "pdf", "synthesize", "citation", "document", "documents", "download"],
    "career_resume": ["resume", "cv", "bullet", "achievement", "ats", "score", "tailor"],
    "job_search": ["job", "job search", "apply", "application", "internship", "fellowship", "co-op", "career", "role", "position"],
    "communication": ["email", "gmail", "inbox", "draft", "reply", "mail"],
    "schedule_time": ["schedule", "deadline", "calendar", "reminder", "conflict", "event", "meeting", "availability", "slot"],
    "memory_extraction": ["extract", "memory", "entity", "knowledge", "graph", "remember", "vault", "obsidian", "second brain", "notes", "sync vault", "projects"],
    "planning_research": ["plan", "planning", "roadmap", "research", "strategy", "milestone", "goal", "research"],
    "career_development": ["career", "path", "skill", "course", "learn", "training", "certification"],
    "research_github": ["company", "industry", "trend", "github", "repository", "profile"],
    "coding_interview": ["coding", "challenge", "leetcode", "algorithm", "code review", "interview prep"],
    "reminders_analytics": ["deadline", "remind", "follow up", "analytics", "metrics", "report", "trend"],
    "recommendations": ["recommend", "suggest", "match", "curate", "similar"],
    "reflection": ["weekly", "monthly", "summary", "digest", "review", "progress", "critique", "accuracy", "benchmark"],
    "security_monitoring": ["security", "pii", "monitor", "alert", "access", "suspicious"],
    "integrations": ["connector", "plugin", "integration", "extension", "setup", "configure", "install", "drive", "google drive", "sync"],
}


# High-precision domain anchors. A hit on one of these is strong evidence of the
# category; a generic word like "summary", "review" or "critique" is not, and must
# not be allowed to out-vote one. Weight is tuned so a single anchor beats any
# plausible pile of generic matches.
_ANCHOR_WEIGHT = 3
_CATEGORY_ANCHORS: dict[str, tuple[str, ...]] = {
    "career_resume": ("resume", "cv", "ats", "cover letter"),
    "job_search": ("job search", "internship", "fellowship", "co-op", "job posting"),
    "communication": ("email", "gmail", "inbox", "mail"),
    "schedule_time": ("calendar", "scheduler", "availability", "open slot"),
    "memory_extraction": ("vault", "obsidian", "second brain", "sync vault", "memory"),
    "document_organization": ("pdf", "citation", "duplicate", "folder", "hierarchy"),
    "coding_interview": ("leetcode", "algorithm", "code review", "interview prep"),
    "research_github": ("github", "repository"),
    "security_monitoring": ("pii", "suspicious", "security"),
    "integrations": ("connector", "plugin", "integration"),
    "career_development": ("certification", "training", "course"),
    "planning_research": ("roadmap", "milestone"),
    # "weekly", "monthly" and "digest" are cadence and format words, not domain
    # nouns: they say how often and in what shape, never about what. Anchoring
    # them let "generate weekly digest of my job search activity" score
    # reflection=6 (weekly+digest, both anchored) against job_search=4 and route
    # a job-search request to self_improvement. They stay counted as keywords at
    # weight 1, so a genuinely periodic self-review still reaches reflection --
    # "weekly review of my progress" scores reflection=3 with no rival.
    # The domain phrase "job search" remains an unambiguous anchor.
    "reflection": (),
    "reminders_analytics": ("reminder", "deadline", "analytics"),
    "recommendations": ("recommend", "curate"),
}


class UserRequest:
    def __init__(self, request_id: str, message: str, workspace_id: str, preferred_agent: str | None = None,
                 user_id: str | None = None, tenant_id: str | None = None, correlation_id: str | None = None,
                 model: str | None = None, temperature: float | None = 0.7, agent_names: list[str] | None = None,
                 pinned_skill: str | None = None, reasoning_effort: str | None = None,
                 provider: str | None = None):
        self.id = request_id
        self.message = message
        self.workspace_id = workspace_id
        self.preferred_agent = preferred_agent
        # Trusted caller identity (populated by the API layer from auth context;
        # None in non-HTTP/test contexts — consumers must fail closed).
        self.user_id = user_id
        self.tenant_id = tenant_id
        self.correlation_id = correlation_id or request_id
        self.model = model
        self.temperature = temperature
        self.agent_names = agent_names
        # C2: `/skill:<slug>` pin parsed off the raw user message at the API
        # route — `message` carries only the residual. Threaded to AgentRequest
        # and consumed by the ReAct skill seam; None when nothing was pinned.
        self.pinned_skill = pinned_skill
        self.reasoning_effort = reasoning_effort
        self.provider = provider


# ── Muse §7 capability-aware selection ─────────────────────────────
# Agents are never selected merely by static-dictionary name. This scorer
# ranks candidates on keyword strength + capability (ACTIVE card with tools)
# + availability (kill-switch) + cost-tier fit, and is consulted on the live
# path (tie-breaks and low-confidence arbitration). Deterministic, no LLM.

def _agent_keyword_score(agent_name: str, msg_lower: str) -> float:
    """Capability exemplar strength for the agent."""
    try:
        from .capability_registry import capability_registry
        caps = capability_registry.get_by_agent(agent_name)
        if not caps:
            return 0.0
        matched = capability_registry.resolve_candidate_capabilities(msg_lower, top_k=5)
        for idx, c in enumerate(matched):
            if c.agent_id == agent_name:
                return round(max(0.2, 1.0 - (idx * 0.2)), 3)
    except Exception:
        pass
    return 0.0


def _agent_capability(agent_name: str) -> tuple[float, str]:
    """Capability factor: ACTIVE card with declared tools scores full.

    Returns (factor, reason). Unknown agents score 0 (fail-closed signal).
    """
    try:
        from .card_registry import get_agent_card
        card = get_agent_card(agent_name)
        if card is None:
            return 0.0, "no-card"
        status = getattr(card, "status", "ACTIVE") or "ACTIVE"
        if status != "ACTIVE":
            return 0.0, f"card-{status}"
        tools = getattr(card, "tools", []) or []
        if not tools:
            return 0.4, "card-no-tools"
        return 1.0, f"card-tools-{len(tools)}"
    except Exception:
        return 0.0, "card-unreadable"


def _agent_available(agent_name: str) -> tuple[float, str]:
    """Availability factor from the kill-switch (fail-fast, no side effects)."""
    try:
        from ..infrastructure.agent_observability import kill_switch
        if kill_switch.is_enabled(agent_name):
            return 1.0, "enabled"
        return 0.0, "killed"
    except Exception:
        return 1.0, "switch-unreadable"


def _task_cost_fit(agent_name: str, msg_lower: str) -> tuple[float, str]:
    """Cost-tier fit: simple queries prefer fast-tier agents, complex prefer
    balanced/powerful. Small weight — never overrides clear keyword intent."""
    try:
        from ..services.model_router import AGENT_TASK_TYPE_MAP, TASK_MODEL_MAP
        words = len(msg_lower.split())
        complex_cues = (" and ", "compare", "multi-step", "research", "strategy", "plan")
        tier = TASK_MODEL_MAP.get(AGENT_TASK_TYPE_MAP.get(agent_name, ""), "balanced")
        if words <= 8 and not any(c in msg_lower for c in complex_cues):
            return (1.0, "simple-fast-fit") if tier == "fast" else (0.6, "simple-nonfast")
        return (1.0, "complex-tier-fit") if tier in ("balanced", "powerful") else (0.6, "complex-fast")
    except Exception:
        return 0.6, "tier-unknown"


def score_agent_candidates(message: str, candidates: list[str] | None = None) -> list[dict[str, Any]]:
    """Rank agent candidates for a message. Returns [{agent, score, reasons}]
    sorted by score desc. Score = 0.55*keyword + 0.20*capability +
    0.15*availability + 0.10*cost_fit. Availability 0 excludes the agent
    from viable picks (fail-closed); capability 0 heavily penalizes."""
    msg_lower = (message or "").lower()
    names = list(candidates) if candidates else list(AGENT_REGISTRY.keys())
    ranked: list[dict[str, Any]] = []
    for name in names:
        kw = _agent_keyword_score(name, msg_lower)
        cap, cap_why = _agent_capability(name)
        avail, avail_why = _agent_available(name)
        cost, cost_why = _task_cost_fit(name, msg_lower)
        if avail <= 0.0:
            continue  # fail-closed: killed agents are not viable picks
        score = round(0.55 * kw + 0.20 * cap + 0.15 * avail + 0.10 * cost, 3)
        if cap <= 0.0:
            score = round(score * 0.3, 3)  # unknown agents sink, never vanish
        ranked.append({"agent": name, "score": score,
                       "reasons": {"keyword": kw, "capability": f"{cap}:{cap_why}",
                                   "availability": avail_why, "cost_fit": f"{cost}:{cost_why}"}})
    ranked.sort(key=lambda r: (-r["score"], r["agent"]))
    return ranked


async def _llm_classify_intent(message: str) -> tuple[str, float] | None:
    """Classify ambiguous or low-confidence queries using Jev System 1 (<50ms) with micro-LLM fallback."""
    if not message or len(message.strip()) < 3:
        return None

    # Step 1: TypeSafe AI Jev System 1 (<50ms deterministic classifier)
    try:
        from ..services.jev_service import jev_service
        registered_agents = list(AGENT_REGISTRY.keys())
        jev_agent = await jev_service.choice(
            prompt=message,
            options=registered_agents,
            context={"system": "intent_classification"},
            require_match=True,
        )
        if jev_agent and jev_agent in AGENT_REGISTRY:
            logger.info("ROUTER_JEV_S1_CLASSIFY: query='%s' -> %s", message[:50], jev_agent)
            return jev_agent, 0.88
    except Exception as exc:
        logger.debug("Jev System 1 intent classification error: %s", exc)

    # Step 2: Micro-LLM fallback if configured
    from ..config import settings

    if not settings.llm_api_key:
        return None

    try:
        import json
        import re

        from ..services.llm_service import llm_service

        agent_desc = [
            "- conversation: general chat, questions about capabilities, greetings, ambiguous requests, emotional support or coaching",
            "- organization: file and document organization, folders, categorization",
            "- memory: remember facts, retrieve memory, notes, profile context",
            "- resume: write, improve, tailor resume bullets or CV",
            "- ats: calculate ATS match scores, detect skill gaps, format audit",
            "- job_search: find jobs, roles, openings, browse listings",
            "- application: prepare job application, cover letter, job submission",
            "- gmail: check emails, draft replies, communication",
            "- scheduler: calendar, schedule meetings, interview slots, deadlines",
            "- career: long-term career strategy, promotions, career trajectory",
            "- learning: study courses, learn skills, certifications",
            "- research: company analysis, industry insights, market research",
            "- github: GitHub repositories, pull requests, code evidence",
            "- coding: technical interview questions, algorithms, coding challenges",
            "- reminder: set reminders, deadlines, follow-ups",
            "- analytics: performance metrics, reports, statistics",
            "- recommendation: curated recommendations, career matches",
        ]
        system_prompt = (
            "You are an intent classification engine. Classify the user query into exactly one of these agents:\n"
            + "\n".join(agent_desc)
            + "\n\nRespond strictly in valid JSON: {\"agent\": \"<agent_name>\", \"confidence\": <float 0.0 to 1.0>}"
        )

        resp = await llm_service.generate_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": message},
            ],
            temperature=0.0,
            max_tokens=512,
            task_type="intent_classify",
        )
        txt = resp.get("content", "").strip()
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if m:
            data = json.loads(m.group(0))
            ag = str(data.get("agent", "")).lower()
            conf = float(data.get("confidence", 0.85))
            if ag in AGENT_REGISTRY:
                return ag, max(0.0, min(1.0, conf))
    except Exception as exc:
        logger.debug(f"Micro-LLM intent classification skipped/failed: {exc}")
    return None


async def route_intent_and_plan(message: str, workspace_id: str | None = None) -> tuple[str, float, Any | None]:
    """Primary zero-trust cognitive routing returning (selected_agent, confidence, execution_plan)."""
    clean_message = message.split("\n\n[")[0].strip() if "\n\n[" in message else message
    try:
        from .routing import routing_engine
        env, plan = await routing_engine.route(
            query=clean_message,
            workspace_id=workspace_id or "00000000-0000-0000-0000-000000000001",
        )
        if env and env.selected_agent:
            return env.selected_agent, env.confidence, plan
    except Exception as exc:
        logger.debug(f"ROUTER_ENGINE: routing_engine fallback to legacy heuristics: {exc}")

    ag, conf = await classify_intent(clean_message, workspace_id=workspace_id)
    return ag, conf, None


async def classify_intent(message: str, workspace_id: str | None = None) -> tuple[str, float]:
    """Authoritative deterministic intent classification via keyword heuristics and capability scoring."""
    clean_message = message.split("\n\n[")[0].strip() if "\n\n[" in message else message
    msg_lower = clean_message.lower()

    # ── Stage 0: Conversational greeting / small-talk fast-path ──────────────
    # Short social messages score zero keyword hits → fall into the low-confidence
    # clarification trap. Detect them early and route with high confidence to
    # ConversationAgent.
    # Note: Strip any leading @mention (e.g. @auto, @scheduler) or /command (e.g. /schedule)
    import re as _re
    clean_msg = _re.sub(r"^[@/]\w+\s*", "", msg_lower).strip()

    _GREETINGS = frozenset([
        "hi", "hello", "hey", "hlo", "hola", "howdy", "greetings", "sup", "yo",
        "hiya", "heyo", "heyy", "hihi", "hai", "heya", "namaste",
        "good morning", "good afternoon", "good evening", "good night",
        "how are you", "how r u", "how are u", "what's up", "whats up",
        "wassup", "wazzup", "wsp", "how's it going", "how is it going",
        "how's everything", "how's life", "how do you do",
        "bye", "goodbye", "see you", "later", "take care", "cya", "ttyl",
        "thanks", "thank you", "thx", "ty", "cheers",
    ])
    _stripped = clean_msg.rstrip("!?.,'\"")
    if _stripped in _GREETINGS:
        logger.info(f"ROUTER_GREETING: query='{message[:50]}' -> conversation (greeting fast-path)")
        return "conversation", 0.95
    _GREETING_PREFIXES = ("good morning", "good afternoon", "good evening", "good night", "how are", "how's")
    if any(_stripped.startswith(p) for p in _GREETING_PREFIXES):
        logger.info(f"ROUTER_GREETING_PREFIX: query='{message[:50]}' -> conversation (greeting prefix)")
        return "conversation", 0.95
    _CAPABILITY_QUERIES = (
        "what can you do",
        "who are you",
        "how can you help",
        "what do you do",
        "which agents are available",
        "help me get started",
    )
    if any(_stripped.startswith(q) or _stripped == q for q in _CAPABILITY_QUERIES):
        logger.info(f"ROUTER_CAPABILITY: query='{message[:50]}' -> conversation (capability fast-path)")
        return "conversation", 0.95

    # ── Stage 0b: Psychological containment & emotional distress fast-path ──
    # Expressing burnout, anxiety, feeling overwhelmed, or job search fatigue
    # must route to ConversationAgent for Rogers OARS containment, not specialist
    # task execution (e.g. "I feel overwhelmed and stressed about job applications"
    # should NOT be treated as a job application creation request).
    _DISTRESS_KEYWORDS = (
        "overwhelmed", "stressed", "stress", "burnout", "burned out", "burnt out",
        "anxious", "anxiety", "depressed", "depression", "exhausted", "frustrated",
        "hopeless", "lost", "giving up", "give up", "imposter syndrome",
        "impostor syndrome", "panic", "panicking", "discouraged", "mental health",
        "feeling down", "stressed out", "so tired", "too much pressure",
    )
    if not message.strip().startswith(("@", "/")) and any(kw in clean_msg for kw in _DISTRESS_KEYWORDS):
        logger.info(f"ROUTER_DISTRESS: query='{message[:50]}' -> conversation (emotional containment fast-path)")
        return "conversation", 0.95

    # ── Stage 1: Coarse category — collect all scores ─────────────────────────
    #
    # Raw hit-counting treated every keyword as equally informative, so generic
    # English words out-voted unambiguous domain nouns. "Please critique my
    # resume summary" scored reflection=2 (`summary`, `critique`) against
    # career_resume=1 (`resume`) and routed to self_improvement, because a
    # resume request is never a self-reflection request. Unambiguous anchors
    # now carry extra weight; the generic words are still counted.
    scores: dict[str, int] = {}
    for category, keywords in CATEGORY_KEYWORDS.items():
        anchors = _CATEGORY_ANCHORS.get(category, ())
        score = 0
        for kw in keywords:
            if kw in msg_lower:
                score += _ANCHOR_WEIGHT if kw in anchors else 1
        scores[category] = score

    best_score = max(scores.values()) if scores else 0
    if best_score == 0:
        # Check LLM before default fallback
        llm_match = await _llm_classify_intent(message)
        if llm_match:
            logger.info(f"ROUTER_LLM_CLASSIFY: query='{message[:50]}' fallback -> {llm_match[0]} ({llm_match[1]:.2f})")
            return llm_match
        if detect_adversarial_prompt(clean_message):
            return "memory", 0.5  # Adversarial prompt negative control quarantine fallback
        return "conversation", 0.6  # Boundary, empty, or unclassified queries safely fall back to conversational partner

    # Gather all categories tied at best_score and break tie via disambiguation strength
    tied = [cat for cat, sc in scores.items() if sc == best_score]
    if len(tied) == 1:
        best_category = tied[0]
    else:
        # Secondary: count of stage-2 disambiguator hits inside tied categories
        def _secondary(cat: str) -> int:
            if cat == "career_resume":
                return sum(1 for kw in ["score", "ats", "gap", "keyword"] if kw in msg_lower) + sum(1 for kw in ["resume", "cv", "bullet"] if kw in msg_lower)
            if cat == "job_search":
                return sum(1 for kw in ["apply", "application", "submit", "cover letter"] if kw in msg_lower)
            if cat == "career_development":
                return sum(1 for kw in ["course", "learn", "training", "certification", "study"] if kw in msg_lower)
            if cat == "research_github":
                return sum(1 for kw in ["github", "repository", "repo", "profile"] if kw in msg_lower)
            if cat == "planning_research":
                return sum(1 for kw in ["plan", "roadmap", "milestone", "goal", "strategy"] if kw in msg_lower)
            if cat == "reminders_analytics":
                return sum(1 for kw in ["deadline", "remind", "follow up", "task", "todo"] if kw in msg_lower)
            if cat == "integrations":
                return sum(1 for kw in ["connector", "integration", "connect", "setup", "configure"] if kw in msg_lower)
            if cat == "document_organization":
                return sum(1 for kw in ["organize", "file", "folder", "workspace", "pdf", "document", "download"] if kw in msg_lower)
            return 0
        tied_sorted = sorted(tied, key=lambda c: _secondary(c), reverse=True)
        # Muse §7: capability-aware tie-break. When disambiguation strength
        # also ties, prefer the category whose agent scores higher on
        # capability/availability/cost — never by dictionary order alone.
        try:
            _top_secs = sorted({_secondary(c) for c in tied_sorted}, reverse=True)
            if len(_top_secs) > 1 and _top_secs[0] == _top_secs[1]:
                _tied_cats = [c for c in tied_sorted if _secondary(c) == _top_secs[0]]
                _cands: list[str] = []
                for _c in _tied_cats:
                    _cands.extend(CATEGORY_AGENT_MAP.get(_c, []))
                _ranked = score_agent_candidates(message, sorted(set(_cands)))
                if _ranked:
                    _by_agent = {r["agent"]: r["score"] for r in _ranked}
                    _cat_score = {c: max([_by_agent.get(a, 0.0) for a in CATEGORY_AGENT_MAP.get(c, [])] or [0.0]) for c in _tied_cats}
                    _best_cat = max(_tied_cats, key=lambda c: (_cat_score[c], -_tied_cats.index(c)))
                    if _cat_score[_best_cat] > 0:
                        tied_sorted = sorted(tied_sorted, key=lambda c: (c != _best_cat, tied_sorted.index(c)))
        except Exception:
            pass
        best_category = tied_sorted[0]

    confidence = min(best_score / 3.0, 1.0)
    if best_score == 2 and confidence < 0.75:
        if len(tied) == 1 or _secondary(best_category) > 0:  # type: ignore
            confidence = 0.8

    # Stage 2: Pick specific agent within category
    agents_in_category = CATEGORY_AGENT_MAP.get(best_category, ["memory"])

    if len(agents_in_category) == 1:
        fast_agent = agents_in_category[0]
    elif best_category == "document_organization":
        if any(kw in msg_lower for kw in ["pdf", "fill", "form"]):
            fast_agent = "pdf"
        elif any(kw in msg_lower for kw in ["synthesize", "citation", "deep", "q&a"]):
            fast_agent = "document"
        elif any(kw in msg_lower for kw in ["workspace", "hierarchy", "sprawl", "hygiene"]):
            fast_agent = "workspace"
        else:
            fast_agent = "organization"
    elif best_category == "career_resume":
        fast_agent = "ats" if any(kw in msg_lower for kw in ["score", "ats", "gap", "keyword"]) else "resume"
    elif best_category == "job_search":
        if any(kw in msg_lower for kw in ["internship", "intern", "co-op", "fellowship"]):
            fast_agent = "internship"
        elif any(kw in msg_lower for kw in ["apply", "application", "submit", "cover letter"]):
            fast_agent = "application"
        else:
            fast_agent = "job_search"
    elif best_category == "schedule_time":
        if any(kw in msg_lower for kw in ["create", "delete", "conflict", "scheduler"]):
            fast_agent = "scheduler"
        elif any(kw in msg_lower for kw in ["calendar", "open slot", "availability", "free time"]):
            fast_agent = "calendar"
        else:
            fast_agent = "scheduler"
    elif best_category == "career_development":
        fast_agent = "learning" if any(kw in msg_lower for kw in ["course", "learn", "training", "certification", "study"]) else "career"
    elif best_category == "research_github":
        fast_agent = "github" if any(kw in msg_lower for kw in ["github", "repository", "repo", "profile"]) else "research"
    elif best_category == "planning_research":
        fast_agent = "planning" if any(kw in msg_lower for kw in ["plan", "roadmap", "milestone", "goal", "strategy"]) else "research"
    elif best_category == "reminders_analytics":
        fast_agent = "reminder" if any(kw in msg_lower for kw in ["deadline", "remind", "follow up", "task", "todo"]) else "analytics"
    elif best_category == "reflection":
        fast_agent = "self_improvement" if any(kw in msg_lower for kw in ["accuracy", "critique", "benchmark", "improve prompt"]) else "reflection"
    elif best_category == "integrations":
        fast_agent = "connector" if any(kw in msg_lower for kw in ["connector", "integration", "connect", "setup", "configure"]) else "plugin"
    else:
        fast_agent = agents_in_category[0]

    # If confident, return fast-path
    if confidence >= 0.75:
        return fast_agent, confidence

    # Muse §7: capability-aware arbitration before the micro-LLM fallback.
    try:
        _arb_cands = sorted(set(agents_in_category + [fast_agent]))
        _arb = score_agent_candidates(message, _arb_cands)
        if len(_arb) >= 1:
            _second = _arb[1]["score"] if len(_arb) > 1 else 0.0
            if _arb[0]["score"] >= 0.6 and (_arb[0]["score"] - _second) >= 0.15:
                logger.info(f"ROUTER_SCORER: query='{message[:50]}' fast={fast_agent}({confidence:.2f}) -> scorer={_arb[0]['agent']}({_arb[0]['score']:.2f})")
                return _arb[0]["agent"], max(confidence, min(0.85, _arb[0]["score"]))
    except Exception:
        pass

    # For ambiguous or low-confidence queries, trigger micro-LLM intent calibration
    llm_match = await _llm_classify_intent(message)
    if llm_match:
        logger.info(f"ROUTER_LLM_CLASSIFY: query='{message[:50]}' fast={fast_agent}({confidence:.2f}) -> llm={llm_match[0]}({llm_match[1]:.2f})")
        return llm_match

    # Log telemetry for low-confidence routes
    logger.info(f"ROUTER_LOW_CONFIDENCE: query='{message[:50]}' agent={fast_agent} conf={confidence:.2f}")
    return fast_agent, confidence



# ── MVP scope lock (INT-02 §2.2): 11 canonical agents ───────────────
# Orchestrator + Conversation, Organization, Memory, Resume, ATS, Job
# Search & Application, Gmail, Scheduler, Planning, Research. All other
# repo agents (career, learning, github, coding, reminder, analytics,
# recommendation, reflection, security, connector, plugin, drive, qa) are
# enterprise extras that must not run in MVP builds (CF-05, R5/R6).
#
# conversation is canonical because it is the router's universal fallback
# (greetings, distress containment, boundary/empty/unclassified input all
# resolve to it at :351/:355/:371/:399). Excluding it made the MVP lock
# turn ambiguous input into out_of_scope instead of a safe reply.

MVP_CANONICAL_AGENTS = frozenset({
    "conversation", "organization", "memory", "resume", "ats",
    "job_search", "application", "gmail", "scheduler", "planning",
    "research",
})

# Categories that map only to canonical agents
MVP_CATEGORY_AGENT_MAP = {
    "document_organization": ["organization"],
    "career_resume": ["resume", "ats"],
    "job_search": ["job_search", "application"],
    "communication": ["gmail"],
    "schedule_time": ["scheduler"],
    "memory_extraction": ["memory"],
    "planning_research": ["planning", "research"],
}


def _handle_out_of_scope(agent_name: str, confidence: float) -> dict[str, Any]:
    logger.info("Out-of-MVP-scope agent requested: %s", agent_name)
    return {
        "agent_name": "orchestrator",
        "action": "out_of_scope",
        "confidence": confidence,
        "result": {
            "summary": (
                f"'{agent_name}' is outside the MVP scope. "
                "Available: conversation, organization, memory, resume, ATS, "
                "job search & application, gmail, scheduler, planning and research."
            ),
            "details": None,
            "proposals": [],
            "questions": [],
        },
    }


async def _qa_gate_output(
    agent_output: dict[str, Any],
    workspace_id: str,
    label: str,
    context: Any = None,
) -> dict[str, Any]:
    """Shared QA gate: up to 3 approvals, fail-closed on critical markers, else best-effort flag.

    Unified across direct handle(), supervisor, and graph paths so safety enforcement
    never diverges across orchestrator branches.
    """
    qa = QAAgent()
    qa_result: QAValidationResult | None = None
    for attempt in range(3):
        try:
            qa_result = await qa.validate(agent_output, context=context)
        except TypeError:
            qa_result = await qa.validate(agent_output)
        if qa_result.decision == "approved":
            logger.info("%s QA APPROVED (attempt %d)", label, attempt + 1)
            await _attach_pending_approvals(agent_output, workspace_id)
            return agent_output
        logger.warning("%s QA REJECTED (attempt %d): %s", label, attempt + 1, qa_result.issues)

    _CRITICAL_MARKERS = {"PII", "Harmful", "injection", "Grounding violation"}
    issues = getattr(qa_result, "issues", []) if qa_result else []
    if any(any(m.lower() in issue.lower() for m in _CRITICAL_MARKERS) for issue in issues):
        logger.error("%s QA FAIL-CLOSED: critical issues after retries: %s", label, issues)
        from fastapi import HTTPException

        raise HTTPException(
            status_code=500,
            detail="Response failed quality validation — blocked for safety",
        )
    logger.warning("%s QA retries exhausted — delivering best-effort with flag", label)
    agent_output["qa_flag"] = "best_effort_after_retries"
    await _attach_pending_approvals(agent_output, workspace_id)
    return agent_output


async def _run_graph_branch(request: UserRequest, agent_name: str, confidence: float) -> dict[str, Any] | None:
    """LangGraph direct path (gated, opt-in). Returns None when the graph path
    is unavailable so the caller falls through to the single-agent loop
    (availability ladder — same contract as ReAct's None fallthrough).

    When the graph EXECUTES, failures are truthful terminal results (never
    silent fallback to the loop — matches the activity's failed-not-legacy rule).
    """
    try:
        from ..graph.runner import run_graph_direct, should_use_graph
    except Exception as e:
        logger.debug("graph runner unavailable: %s", e)
        return None
    try:
        if not should_use_graph(request.id):
            return None
    except Exception:
        return None
    # Trusted identity: explicit request fields win, middleware context is backup.
    user_id = getattr(request, "user_id", None)
    tenant_id = getattr(request, "tenant_id", None)
    if not user_id or not tenant_id:
        try:
            from ..middleware.tenant import TenantContext as _TC
            user_id = user_id or _TC.get_user_id()
            tenant_id = tenant_id or _TC.get_tenant_id()
        except Exception:
            pass
    logger.info(f"GRAPH direct path for request {request.id} agent={agent_name}")
    result = await run_graph_direct(
        workspace_id=request.workspace_id,
        user_id=user_id,
        tenant_id=tenant_id,
        agent_id=agent_name,
        request_id=request.id,
        correlation_id=request.id,
        task=request.message,
        model=getattr(request, "model", None),
        provider=getattr(request, "provider", None),
    )
    return result


async def handle(request: UserRequest) -> dict[str, Any]:
    """
    Orchestrator entry point.
    1. Classify intent -> select agent
    2. If confidence < 0.7, ask disambiguation question
    3. Run agent via agentic loop
    4. Pass output through QA gate
    5. Return approved result
    """
    from ..config import settings

    logger.info(f"Handling request {request.id}: {request.message} (preferred={getattr(request, 'preferred_agent', None)})")

    # ── 0. Adversarial screen FIRST (Wave 2, 2026-09-06) ─────────────
    # Untrusted input is screened before classification/routing/inference.
    # Previously this ran after intent classification, so low-confidence
    # attacks (e.g. PII requests) exited as ask_clarification and were never
    # screened. fail-closed on critical detections.
    adversarial = detect_adversarial_prompt(request.message)
    if adversarial:
        critical = [d for d in adversarial if d["severity"] == "critical"]
        if critical:
            logger.warning("Adversarial prompt detected: %s", critical)
            return {
                "agent_name": "orchestrator",
                "action": "error",
                "confidence": 0.0,
                "result": {
                    "summary": "Your input was flagged for potential security concerns. Please rephrase.",
                    "details": None,
                    "proposals": [],
                    "questions": [],
                },
            }

    # ── 1. Intent Classification (explicit agent override for enterprise chat) ──
    preferred = getattr(request, 'preferred_agent', None)
    if preferred and preferred in AGENT_REGISTRY:
        agent_name, confidence = preferred, 0.98
        logger.info(f"Explicit agent override: {agent_name} (confidence={confidence})")
    else:
        try:
            agent_name, confidence = await classify_intent(request.message, workspace_id=request.workspace_id)
        except TypeError:
            agent_name, confidence = await classify_intent(request.message)
        logger.info(f"Classified: agent={agent_name}, confidence={confidence}")

    # ── 1b. MVP scope lock ─────────────────────────────────────────
    if settings.mvp_scope_enforced and not getattr(settings, "enterprise_routes_enabled", False) and agent_name not in MVP_CANONICAL_AGENTS:
        return _handle_out_of_scope(agent_name, confidence)

    # ── 2. Low confidence → ask clarification ──────────────────────
    if confidence < 0.7:
        logger.info(f"Low confidence ({confidence}) — asking clarification")
        return {
            "agent_name": "orchestrator",
            "action": "ask_clarification",
            "confidence": confidence,
            "result": {
                "summary": "I'm not sure which specialist to route this to.",
                "details": None,
                "proposals": [],
                "questions": [
                    "Could you clarify what you'd like help with? "
                    "Options: organize files, build roadmap/plan, research, build/score resume, career guidance, "
                    "learning courses, company research, GitHub analysis, coding prep, "
                    "reminders, analytics, recommendations, weekly reflection, "
                    "security scan, integrations, plugins, email, schedule."
                ],
            },
        }


    # ── 2b. LangGraph direct path (gated, opt-in) ────────────────────
    # When enabled, the compiled graph orchestrates (its supervisor node owns
    # multi-agent). Unavailable → None → existing paths unchanged.
    try:
        _graph_out = await _run_graph_branch(request, agent_name, confidence)
        if _graph_out is not None:
            return await _qa_gate_output(_graph_out, request.workspace_id, "GRAPH")
    except ValueError as _ge:
        # Trusted-context/topology failures fail closed (never fall through).
        logger.warning("GRAPH branch refused: %s", _ge)
        return {
            "agent_name": agent_name,
            "action": "error",
            "confidence": 0.0,
            "result": {"summary": f"Graph execution refused: {_ge}", "details": None,
                       "proposals": [], "questions": []},
        }
    except Exception as e:
        logger.warning(f"GRAPH branch failed, falling back to single-agent: {e}")

    # ── 3. Multi-agent supervisor check (forced squad or multi-intent) ───
    forced_agents = getattr(request, "agent_names", None)
    if (forced_agents and len(forced_agents) > 1) or (not preferred and _is_complex_multi_agent(request.message)):
        try:
            from .supervisor import run_supervisor
            logger.info(f"SUPERVISOR triggered (forced={forced_agents}) for: {request.message[:80]}")
            sup_start = time.monotonic()
            supervisor_output = await run_supervisor(
                request.message,
                request.workspace_id,
                request.id,
                user_id=request.user_id,
                tenant_id=request.tenant_id,
                correlation_id=getattr(request, "correlation_id", None) or request.id,
                forced_agents=forced_agents,
                model=getattr(request, "model", None),
                provider=getattr(request, "provider", None),
                temperature=getattr(request, "temperature", 0.7),
            )
            sup_latency = (time.monotonic() - sup_start) * 1000
            # Record metrics for supervisor
            metrics_collector.record(AgentMetric(
                timestamp=time.time(), agent_name="supervisor", success=True, latency_ms=sup_latency, confidence=confidence,
            ))
            # ── QA Gate for supervisor output (shared helper — identical semantics)
            agent_output = supervisor_output if supervisor_output.get("supervisor") else {
                "agent_name": supervisor_output.get("agent_name", "supervisor"),
                "action": supervisor_output.get("action", "suggest"),
                "confidence": supervisor_output.get("confidence", 0.87),
                "result": supervisor_output.get("result", {"summary": str(supervisor_output), "details": None, "proposals": [], "questions": []}),
            }
            return await _qa_gate_output(agent_output, request.workspace_id, "SUPERVISOR")
        except Exception as e:
            logger.warning(f"SUPERVISOR failed, falling back to single-agent: {e}")

    # ── 3b. Instantiate agent and run loop ─────────────────────────

    # Kill switch check
    if not kill_switch.is_enabled(agent_name):
        logger.warning("Agent '%s' is disabled by kill switch", agent_name)
        return {
            "agent_name": agent_name,
            "action": "error",
            "confidence": 0.0,
            "result": {
                "summary": f"Agent '{agent_name}' is temporarily disabled",
                "details": None,
                "proposals": [],
                "questions": ["Please try again later or contact support."],
            },
        }

    # Adversarial prompt detection — defense in depth (primary screen is step 0
    # at the top of handle(); this catches anything re-entering past it).
    adversarial = detect_adversarial_prompt(request.message)
    if adversarial:
        critical = [d for d in adversarial if d["severity"] == "critical"]
        if critical:
            logger.warning("Adversarial prompt detected: %s", critical)
            return {
                "agent_name": agent_name,
                "action": "error",
                "confidence": 0.0,
                "result": {
                    "summary": "Your input was flagged for potential security concerns. Please rephrase.",
                    "details": None,
                    "proposals": [],
                    "questions": [],
                },
            }

    agent_cls = AGENT_REGISTRY.get(agent_name)
    if not agent_cls:
        logger.error(f"No agent registered for '{agent_name}'")
        return {
            "agent_name": "orchestrator",
            "action": "error",
            "confidence": 0.0,
            "result": {"summary": f"No agent found for '{agent_name}'", "details": None, "proposals": [], "questions": []},
        }

    agent = agent_cls()
    logger.info(f"Routed to agent: {agent.__class__.__name__}")

    # P1c: workspace/global concurrency guard — fail-fast with rate-limit error
    if not await workspace_limiter.acquire(request.workspace_id):
        logger.warning(f"CONCURRENCY LIMIT: workspace {request.workspace_id} at capacity, rejecting")
        return {
            "agent_name": agent_name,
            "action": "error",
            "confidence": 0.0,
            "result": {
                "summary": "System at capacity for this workspace — please retry shortly.",
                "details": None,
                "proposals": [],
                "questions": [],
            },
        }

    agent_request = AgentRequest(
        agent=agent,
        request_id=request.id,
        message=request.message,
        workspace_id=request.workspace_id,
        agent_name=agent_name,
        user_id=request.user_id,
        tenant_id=request.tenant_id,
        correlation_id=getattr(request, "correlation_id", None) or request.id,
        model=getattr(request, "model", None),
        provider=getattr(request, "provider", None),
        temperature=getattr(request, "temperature", 0.7) or 0.7,
        pinned_skill=getattr(request, "pinned_skill", None),
        reasoning_effort=getattr(request, "reasoning_effort", None),
    )
    loop_start = time.monotonic()
    # P1c: OTel span per orchestrator dispatch
    try:
        with agent_span("orchestrator.handle", agent=agent_name, workspace_id=request.workspace_id):
            loop_response = await run_agent_loop(agent_request)
    finally:
        workspace_limiter.release(request.workspace_id)
    loop_latency_ms = (time.monotonic() - loop_start) * 1000

    # Record agent metrics
    metrics_collector.record(AgentMetric(
        timestamp=time.time(),
        agent_name=agent_name,
        success=loop_response.status == "success",
        latency_ms=loop_latency_ms,
        confidence=confidence,
    ))

    # ── 4. QA Gate (mandatory) ─────────────────────────────────────
    raw_res = loop_response.result if isinstance(loop_response.result, dict) else {}
    if not raw_res and isinstance(loop_response.final_result, dict):
        raw_res = loop_response.final_result

    merged_res: dict[str, Any] = {
        "summary": loop_response.final_result if isinstance(loop_response.final_result, str) else raw_res.get("summary", ""),
        "details": raw_res.get("details", None),
        "proposals": raw_res.get("proposals", []),
        "questions": raw_res.get("questions", []),
    }
    for k, v in raw_res.items():
        if k not in merged_res:
            merged_res[k] = v

    agent_output: dict[str, Any] = {
        "agent_name": agent_name,
        "action": getattr(loop_response, "action", "suggest"),
        "confidence": confidence,
        "result": merged_res,
    }

    return await _qa_gate_output(
        agent_output,
        request.workspace_id,
        label="QA",
        context=getattr(loop_response, "context", None),
    )


async def _attach_pending_approvals(agent_output: dict[str, Any], workspace_id: str) -> None:
    """Surface actionable pending approvals as proposal cards in chat output.

    Each card carries `approval_id` so the frontend can call the approve/reject
    endpoints directly instead of faking a decision locally.
    """
    if not workspace_id:
        return
    try:
        from .loop import fetch_pending_approvals

        pending = await fetch_pending_approvals(workspace_id)
        if pending:
            result = agent_output.get("result") or {}
            result["proposals"] = pending
            agent_output["result"] = result
    except Exception as exc:
        logger.warning(f"Failed to attach pending approvals (non-blocking): {exc}")
