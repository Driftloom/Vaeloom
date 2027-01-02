"""Dynamic Agent Commands & Slash Shortcuts API Router.

Exposes dynamically discovered agent slash commands, badges, icons, and trigger keywords
for consumption by frontend ChatWindow and command palettes.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query

from ..dependencies import get_current_user
from ..orchestrator.agent_discovery import dynamic_agent_registry
from ..orchestrator.card_registry import get_agent_card

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/commands", tags=["agents"])

# Layer 2 semantic domain token palette mapping per agent (decoupled from status colors).
AGENT_COLOR_PALETTE: dict[str, str] = {
    "organization": "bg-domain-docs",
    "memory": "bg-domain-memory",
    "resume": "bg-domain-career",
    "ats": "bg-domain-career",
    "job_search": "bg-domain-career",
    "application": "bg-domain-career",
    "gmail": "bg-domain-tools",
    "scheduler": "bg-domain-ops",
    "research": "bg-domain-docs",
    "career": "bg-domain-career",
    "learning": "bg-domain-memory",
    "github": "bg-domain-tools",
    "coding": "bg-domain-tools",
    "reminder": "bg-domain-ops",
    "analytics": "bg-domain-ops",
    "recommendation": "bg-domain-memory",
    "reflection": "bg-domain-memory",
    "security": "bg-domain-system",
    "calendar": "bg-domain-ops",
    "internship": "bg-domain-career",
    "document": "bg-domain-docs",
    "pdf": "bg-domain-docs",
    "conversation": "bg-domain-chat",
    "self_improvement": "bg-domain-agents",
    "qa": "bg-domain-agents",
    "slack": "bg-domain-tools",
    "planning": "bg-domain-ops",
    "workspace": "bg-domain-system",
    "connector": "bg-domain-tools",
    "plugin": "bg-domain-tools",
}

# Default trigger aliases for core agents
CUSTOM_TRIGGERS: dict[str, str] = {
    "organization": "/organize",
    "memory": "/remember",
    "job_search": "/jobs",
    "application": "/apply",
    "gmail": "/email",
    "scheduler": "/schedule",
    "career": "/career",
    "learning": "/learn",
    "research": "/research",
    "analytics": "/analytics",
    "coding": "/code",
    "planning": "/autoplan",
    "slack": "/slack",
    "ats": "/ats",
    "calendar": "/calendar",
    "workspace": "/workspace",
    "pdf": "/pdf",
    "document": "/document",
    "internship": "/internship",
    "security": "/security",
    "self_improvement": "/self-improvement",
}


@router.get("", response_model=dict[str, Any])
async def get_agent_commands(
    workspace_id: str | None = Query(None, description="Optional workspace ID"),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Return dynamically discovered slash commands and UI metadata for all active agents."""
    commands = []

    for agent_name in sorted(dynamic_agent_registry.keys()):
        # Retrieve declarative AgentCard for description
        card = get_agent_card(agent_name)
        desc = card.description if card else f"Interact with the {agent_name} agent"
        # Truncate long descriptions for UI slash popup
        short_desc = desc.split(".")[0] if "." in desc else desc
        if len(short_desc) > 60:
            short_desc = short_desc[:57] + "..."

        trigger = CUSTOM_TRIGGERS.get(agent_name, f"/{agent_name}")
        color = AGENT_COLOR_PALETTE.get(agent_name, "bg-primary")

        commands.append({
            "trigger": trigger,
            "agent": agent_name,
            "desc": short_desc,
            "color": color,
            "status": card.status if card else "ACTIVE",
            "tools_count": len(card.tools) if card else 0,
        })

    return {
        "workspace_id": workspace_id,
        "count": len(commands),
        "commands": commands,
    }
