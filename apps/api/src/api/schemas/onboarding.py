import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

VALID_ONBOARDING_STEPS = ["PROFILE", "WORKSPACE", "RESUME", "CONNECTORS", "COMPLETED"]


class OnboardingStepDefinition(BaseModel):
    """One step in the server-owned onboarding registry.

    The weight is the denominator of the progress calculation. It is a property
    of the registry, never of the steps a caller happens to have completed, so
    skipping a step can never raise the headline percentage.
    """

    id: str
    title: str
    description: str
    required: bool
    weight: int


ONBOARDING_STEPS: tuple[OnboardingStepDefinition, ...] = (
    OnboardingStepDefinition(
        id="PROFILE",
        title="Profile",
        description="Tell us who you are and the role you are aiming for.",
        required=True,
        weight=25,
    ),
    OnboardingStepDefinition(
        id="WORKSPACE",
        title="Workspace",
        description="Name the workspace your documents and agents will live in.",
        required=True,
        weight=20,
    ),
    OnboardingStepDefinition(
        id="RESUME",
        title="Resume & Skills",
        description="Upload a resume or list your skills - this powers matching.",
        required=True,
        weight=35,
    ),
    OnboardingStepDefinition(
        id="CONNECTORS",
        title="Integrations",
        description="Pick the tools you plan to connect later. Optional.",
        required=False,
        weight=20,
    ),
)

TOTAL_ONBOARDING_WEIGHT = sum(step.weight for step in ONBOARDING_STEPS)
REQUIRED_ONBOARDING_STEPS = tuple(step.id for step in ONBOARDING_STEPS if step.required)


class OnboardingProgress(BaseModel):
    """Server-computed progress. Clients render these values, never recompute them."""

    earned_pct: int = 0
    market_ready: bool = False
    total_weight: int = TOTAL_ONBOARDING_WEIGHT
    completed_weight: int = 0
    required_remaining: list[str] = Field(default_factory=list)
    skipped_steps: list[str] = Field(default_factory=list)


def compute_onboarding_progress(
    completed_steps: list[str] | None = None,
    step_data: dict[str, Any] | None = None,
) -> OnboardingProgress:
    completed = {str(step).upper() for step in (completed_steps or [])}
    step_data = step_data or {}

    completed_weight = sum(step.weight for step in ONBOARDING_STEPS if step.id in completed)

    raw_skipped = step_data.get("skipped_steps")
    known_ids = {step.id for step in ONBOARDING_STEPS}
    skipped = (
        [str(step).upper() for step in raw_skipped if isinstance(step, str) and str(step).upper() in known_ids]
        if isinstance(raw_skipped, list)
        else []
    )

    return OnboardingProgress(
        # Integer floor: rounding must never display 100% before the last
        # weighted step is actually complete.
        earned_pct=(completed_weight * 100) // TOTAL_ONBOARDING_WEIGHT if TOTAL_ONBOARDING_WEIGHT else 0,
        # Market-Ready is a predicate over the required steps, not a percentage
        # threshold a template could block.
        market_ready=all(step in completed for step in REQUIRED_ONBOARDING_STEPS),
        completed_weight=completed_weight,
        required_remaining=[step for step in REQUIRED_ONBOARDING_STEPS if step not in completed],
        skipped_steps=skipped,
    )


class OnboardingStateResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    workspace_id: uuid.UUID | None = None
    current_step: str = "PROFILE"
    completed_steps: list[str] = Field(default_factory=list)
    is_completed: bool = False
    step_data: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
    steps: list[OnboardingStepDefinition] = Field(default_factory=lambda: list(ONBOARDING_STEPS))
    progress: OnboardingProgress = Field(default_factory=compute_onboarding_progress)

    model_config = {"from_attributes": True}

    @classmethod
    def from_state(cls, state: Any) -> "OnboardingStateResponse":
        """Attach the registry and the derived progress to an ORM row."""
        response = cls.model_validate(state)
        response.steps = list(ONBOARDING_STEPS)
        response.progress = compute_onboarding_progress(
            getattr(state, "completed_steps", None),
            getattr(state, "step_data", None),
        )
        return response


class UpdateOnboardingStepRequest(BaseModel):
    step: str = Field(..., description="The onboarding step being transitioned to")
    step_data: dict[str, Any] = Field(default_factory=dict, description="Payload for the step being completed")
    #: True when the caller is deferring the step being left. A skipped step is
    #: recorded as skipped, never as completed, so progress cannot be inflated.
    skip: bool = False


class CompleteOnboardingRequest(BaseModel):
    final_data: dict[str, Any] = Field(default_factory=dict, description="Optional completion payload")
    #: True when the caller is deferring the final step. The step is recorded
    #: as skipped, so completing onboarding early cannot inflate progress.
    skip: bool = False


class ResumeScanCheck(BaseModel):
    id: str
    label: str
    passed: bool


class ResumeScan(BaseModel):
    """Structural scan of an uploaded resume.

    This is deliberately narrower than the profile ATS readiness score in
    ``profile_service.calculate_ats_readiness`` (which needs a saved profile).
    It checks the four things a reader looks for first and reports the skills
    the catalog matched, nothing more.
    """

    score: int = 0
    checks: list[ResumeScanCheck] = Field(default_factory=list)
    matched_keywords: list[str] = Field(default_factory=list)
    word_count: int = 0


class ResumeUploadResponse(BaseModel):
    filename: str
    extracted_skills: list[str] = Field(default_factory=list)
    skills_count: int = 0
    scan: ResumeScan | None = None
    state: OnboardingStateResponse


class JoinWorkspaceRequest(BaseModel):
    workspace_id: uuid.UUID
