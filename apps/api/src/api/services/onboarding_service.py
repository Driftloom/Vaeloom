import logging
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.schema import OnboardingState, User, Workspace
from ..schemas.onboarding import (
    REQUIRED_ONBOARDING_STEPS,
    VALID_ONBOARDING_STEPS,
    OnboardingStateResponse,
    ResumeScan,
)
from ..utils.sanitize import sanitize_text
from .workspace_service import workspace_service

logger = logging.getLogger(__name__)


class OnboardingService:
    async def get_or_create_state(
        self,
        user_id: uuid.UUID,
        tenant_id: uuid.UUID | None = None,
        workspace_id: uuid.UUID | None = None,
        db: AsyncSession | None = None,
    ) -> OnboardingStateResponse:
        if db is None:
            raise HTTPException(status_code=500, detail="Database session required")

        result = await db.execute(
            select(OnboardingState).where(OnboardingState.user_id == user_id)
        )
        state = result.scalar_one_or_none()
        if not state:
            # If workspace_id not provided, try to find default workspace (owned or invited membership)
            if not workspace_id:
                ws_result = await db.execute(
                    select(Workspace.id).where(Workspace.user_id == user_id).limit(1)
                )
                workspace_id = ws_result.scalar_one_or_none()

            if not workspace_id:
                from ..models.schema import WorkspaceUser
                wu_result = await db.execute(
                    select(WorkspaceUser.workspace_id).where(WorkspaceUser.user_id == user_id).limit(1)
                )
                workspace_id = wu_result.scalar_one_or_none()

            completed = ["WORKSPACE"] if workspace_id else []
            step = "RESUME" if workspace_id else "PROFILE"

            state = OnboardingState(
                user_id=user_id,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                current_step=step,
                completed_steps=completed,
                is_completed=False,
                step_data={"invited_workspace": str(workspace_id)} if workspace_id else {},
            )
            db.add(state)
            await db.commit()
            await db.refresh(state)
        else:
            # If user has an invited workspace membership (role='member') and onboarding is not completed
            if not state.is_completed:
                from ..models.schema import WorkspaceUser
                mem_res = await db.execute(
                    select(WorkspaceUser.workspace_id)
                    .where(WorkspaceUser.user_id == user_id, WorkspaceUser.role == "member")
                    .limit(1)
                )
                invited_ws = mem_res.scalar_one_or_none()
                if invited_ws:
                    changed = False
                    if state.workspace_id != invited_ws:
                        state.workspace_id = invited_ws
                        changed = True
                    # The workspace step is complete once the user belongs to
                    # a workspace -- and the invitation path creates the
                    # onboarding state already pointing at the invited
                    # workspace. Comparing the two before recording the step
                    # skipped it for exactly the users the invitation was
                    # made for.
                    completed = set(state.completed_steps or [])
                    if "WORKSPACE" not in completed:
                        completed.add("WORKSPACE")
                        state.completed_steps = list(completed)
                        changed = True
                    if state.current_step in ("PROFILE", "WORKSPACE"):
                        state.current_step = "RESUME"
                        changed = True
                    if changed:
                        await db.commit()
                        await db.refresh(state)

        return OnboardingStateResponse.from_state(state)

    async def update_step(
        self,
        user_id: uuid.UUID,
        step: str,
        step_data: dict[str, Any],
        db: AsyncSession,
        skip: bool = False,
    ) -> OnboardingStateResponse:
        if step not in VALID_ONBOARDING_STEPS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid onboarding step: '{step}'. Valid steps are: {VALID_ONBOARDING_STEPS}",
            )

        result = await db.execute(
            select(OnboardingState).where(OnboardingState.user_id == user_id)
        )
        state = result.scalar_one_or_none()
        if not state:
            await self.get_or_create_state(user_id=user_id, db=db)
            result = await db.execute(
                select(OnboardingState).where(OnboardingState.user_id == user_id)
            )
            state = result.scalar_one_or_none()

        # Zero-Trust Immutability Guard (GAP-ONB-02)
        if state and state.is_completed:
            raise HTTPException(
                status_code=400,
                detail="Onboarding has already been completed and cannot be modified. Use /reset to restart.",
            )

        # Zero-Trust Strict Step Prerequisites (GAP-ONB-01)
        STEP_SEQUENCE = ["PROFILE", "WORKSPACE", "RESUME", "CONNECTORS", "COMPLETED"]
        completed_set = set(state.completed_steps or []) if state else set()
        if state and state.workspace_id:
            completed_set.add("WORKSPACE")
            completed_set.add("PROFILE")

        target_idx = STEP_SEQUENCE.index(step)
        current_step = state.current_step if state is not None else None
        current_in_sequence = current_step in STEP_SEQUENCE
        current_idx = STEP_SEQUENCE.index(current_step) if current_in_sequence else 0
        moving_forward = current_in_sequence and target_idx > current_idx

        if target_idx > current_idx + 1:
            # Attempting to skip ahead by more than 1 step: verify all preceding steps are completed
            for i in range(target_idx):
                prereq = STEP_SEQUENCE[i]
                if prereq not in completed_set:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Cannot proceed to step '{step}': prerequisite step '{prereq}' has not been completed.",
                    )
        elif target_idx == current_idx + 1:
            # Moving to the immediate next step: verify all steps up to current_idx are completed
            for i in range(current_idx):
                prereq = STEP_SEQUENCE[i]
                if prereq not in completed_set:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Cannot proceed to step '{step}': prerequisite step '{prereq}' has not been completed.",
                    )

        # Persist what the user just typed before the state row advances. The
        # payload belongs to the step being left, not the step being entered.
        # Runs only after the transition is proven legal, so a rejected jump
        # cannot leave a renamed workspace behind it.
        if state is not None and moving_forward and not skip:
            await self._apply_step_side_effects(state, step_data or {}, db)

        if not state:
            state = OnboardingState(
                user_id=user_id,
                current_step=step,
                completed_steps=[],
                is_completed=(step == "COMPLETED"),
                step_data=step_data or {},
            )
            db.add(state)
        else:
            existing_data = dict(state.step_data or {})
            completed_steps = list(state.completed_steps or [])
            skipped = [s for s in existing_data.get("skipped_steps", []) if isinstance(s, str)]

            if current_step and current_step != step:
                if skip:
                    # A deferred step is recorded as skipped, never completed.
                    if current_step not in skipped:
                        skipped.append(current_step)
                    if current_step in completed_steps:
                        completed_steps.remove(current_step)
                elif moving_forward:
                    if current_step in skipped:
                        skipped.remove(current_step)
                    if current_step not in completed_steps:
                        completed_steps.append(current_step)

            state.completed_steps = completed_steps
            state.current_step = step

            if skipped:
                existing_data["skipped_steps"] = skipped
            else:
                existing_data.pop("skipped_steps", None)
            if step_data:
                merged = {key: value for key, value in step_data.items() if key != "skipped_steps"}
                existing_data[step.lower()] = merged
                existing_data.update(merged)
            state.step_data = existing_data

            if step == "COMPLETED":
                state.is_completed = True

        await db.commit()
        await db.refresh(state)
        return OnboardingStateResponse.from_state(state)

    async def _apply_step_side_effects(
        self,
        state: OnboardingState,
        step_data: dict[str, Any],
        db: AsyncSession,
    ) -> None:
        """Persist what the user typed outside the onboarding row.

        Without this the user can finish onboarding and still see their
        signup-time name in the product, and the workspace they "named" keeps
        the generated default. Both writes are scoped to the caller's own row.
        """
        current = (state.current_step or "").upper()

        def pick(*keys: str) -> str | None:
            """Accept both wire casings.

            The browser sends camelCase; the API's own test fixtures send
            snake_case. Both describe the same field, and silently ignoring one
            is how a rename step becomes a no-op.
            """
            for key in keys:
                value = step_data.get(key)
                if isinstance(value, str) and value.strip():
                    return value
            return None

        if current == "PROFILE":
            user = await db.get(User, state.user_id)
            if user is None:
                return
            display_name = pick("displayName", "display_name")
            job_title = pick("jobTitle", "job_title")
            if display_name:
                user.display_name = sanitize_text(display_name.strip())[:120]
            if job_title:
                user.job_title = sanitize_text(job_title.strip())[:160]

        elif current == "WORKSPACE":
            workspace_name = pick("workspaceName", "workspace_name")
            if workspace_name and state.workspace_id is not None:
                await workspace_service.update(
                    str(state.workspace_id),
                    str(state.user_id),
                    {"name": workspace_name.strip()},
                    db=db,
                )

    def _build_resume_scan(self, text: str, skills: list[str]) -> ResumeScan:
        """Structural scan of the uploaded resume.

        Narrower than ``profile_service.calculate_ats_readiness`` on purpose:
        that score needs a saved profile, and onboarding has not saved one yet.
        This reports the four things a reader checks first, plus the catalog
        skills that matched.
        """
        import re

        from ..schemas.onboarding import ResumeScanCheck

        lowered = text.lower()
        checks = (
            ("contact", "Contact details", bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text))),
            (
                "experience",
                "Work experience",
                any(
                    keyword in lowered
                    for keyword in ("experience", "employment", "worked at", "professional history")
                ),
            ),
            (
                "education",
                "Education",
                any(
                    keyword in lowered
                    for keyword in (
                        "education",
                        "university",
                        "college",
                        "bachelor",
                        "master",
                        "phd",
                        "degree",
                    )
                ),
            ),
            ("skills", "Skills", len(skills) >= 3 or "skill" in lowered),
        )
        passed = sum(1 for _, _, ok in checks if ok)
        return ResumeScan(
            score=round(100 * passed / len(checks)),
            checks=[
                ResumeScanCheck(id=check_id, label=label, passed=ok)
                for check_id, label, ok in checks
            ],
            matched_keywords=skills,
            word_count=len(text.split()),
        )

    async def complete(
        self,
        user_id: uuid.UUID,
        final_data: dict[str, Any],
        db: AsyncSession,
        skip: bool = False,
    ) -> OnboardingStateResponse:
        """Close the enrollment, recording the last step honestly.

        The previous implementation force-added every step id to
        ``completed_steps``, so a user who clicked "Not now" on the final step
        was recorded as having finished it - and the progress bar rewarded a
        deferral with 100%. Only the step actually being left is settled here,
        and ``skip`` decides whether that is a completion or a deferral.
        """
        result = await db.execute(
            select(OnboardingState).where(OnboardingState.user_id == user_id)
        )
        state = result.scalar_one_or_none()
        if not state:
            # No enrollment row means the account predates onboarding. Calling
            # /complete is an explicit statement that setup is done, so the
            # required steps are recorded as done. The optional step is not -
            # there is no evidence it was ever offered.
            state = OnboardingState(
                user_id=user_id,
                current_step="COMPLETED",
                completed_steps=list(REQUIRED_ONBOARDING_STEPS),
                is_completed=True,
                step_data={
                    key: value
                    for key, value in (final_data or {}).items()
                    if key != "skipped_steps"
                },
            )
            db.add(state)
        else:
            existing_data = dict(state.step_data or {})
            completed_steps = list(state.completed_steps or [])
            skipped = [
                step for step in existing_data.get("skipped_steps", []) if isinstance(step, str)
            ]
            current = state.current_step

            if current and current != "COMPLETED":
                if skip:
                    if current not in skipped:
                        skipped.append(current)
                    if current in completed_steps:
                        completed_steps.remove(current)
                else:
                    if current in skipped:
                        skipped.remove(current)
                    if current not in completed_steps:
                        completed_steps.append(current)

            state.completed_steps = completed_steps
            state.current_step = "COMPLETED"
            state.is_completed = True

            if skipped:
                existing_data["skipped_steps"] = skipped
            else:
                existing_data.pop("skipped_steps", None)
            if final_data:
                existing_data.update(
                    {
                        key: value
                        for key, value in final_data.items()
                        if key != "skipped_steps"
                    }
                )
            state.step_data = existing_data

        await db.commit()
        await db.refresh(state)
        return OnboardingStateResponse.from_state(state)

    async def reset(
        self,
        user_id: uuid.UUID,
        db: AsyncSession,
    ) -> OnboardingStateResponse:
        result = await db.execute(
            select(OnboardingState).where(OnboardingState.user_id == user_id)
        )
        state = result.scalar_one_or_none()
        if not state:
            # Reset is an explicit request to start over, so it must not return
            # the resume point get_or_create_state computes for grandfathered
            # and invited accounts (WORKSPACE done, RESUME next). Reuse that
            # resolution for the tenancy links, then apply the reset contract.
            await self.get_or_create_state(user_id=user_id, db=db)
            result = await db.execute(
                select(OnboardingState).where(OnboardingState.user_id == user_id)
            )
            state = result.scalar_one()

        state.current_step = "PROFILE"
        state.completed_steps = []
        state.is_completed = False
        state.step_data = {}
        await db.commit()
        await db.refresh(state)
        return OnboardingStateResponse.from_state(state)

    async def process_resume_upload(
        self,
        user_id: uuid.UUID,
        file: Any,
        db: AsyncSession,
    ) -> dict[str, Any]:
        import io
        import re
        from datetime import UTC, datetime

        filename = getattr(file, "filename", "resume.txt") or "resume.txt"
        ext = filename.split(".")[-1].lower() if "." in filename else ""
        allowed_exts = {"pdf", "docx", "txt", "md", "json"}
        if ext not in allowed_exts:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type: .{ext}. Allowed formats: {', '.join(sorted(allowed_exts))}",
            )

        content_bytes = await file.read()
        max_bytes = 10 * 1024 * 1024  # 10 MB
        if len(content_bytes) > max_bytes:
            raise HTTPException(status_code=413, detail="File too large — max 10MB")

        # Zero-Trust Magic Byte & Content Verification (GAP-ONB-03)
        if ext == "pdf":
            if not content_bytes.startswith(b"%PDF-"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid PDF file: missing %PDF- header magic bytes (spoofed or corrupted format)",
                )
        elif ext == "docx":
            if not content_bytes.startswith(b"PK\x03\x04"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid DOCX file: missing PK zip header magic bytes (spoofed or corrupted format)",
                )
        elif ext in ("txt", "md", "json"):
            if content_bytes.startswith(b"MZ") or content_bytes.startswith(b"\x7fELF"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid text file: binary executable payload rejected",
                )
            try:
                content_bytes.decode("utf-8")
            except UnicodeDecodeError:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid text file: non-UTF-8 binary content rejected",
                )

        extracted_text = ""
        if ext in ("txt", "md", "json"):
            extracted_text = content_bytes.decode("utf-8", errors="ignore")
        elif ext == "pdf":
            try:
                import fitz
                doc = fitz.open(stream=content_bytes, filetype="pdf")
                for page in doc:
                    extracted_text += page.get_text() + "\n"
            except Exception as e:
                logger.warning(f"Failed to parse PDF with fitz: {e}")
                extracted_text = content_bytes.decode("utf-8", errors="ignore")
        elif ext == "docx":
            try:
                import docx
                doc = docx.Document(io.BytesIO(content_bytes))
                extracted_text = "\n".join(p.text for p in doc.paragraphs)
            except Exception as e:
                logger.warning(f"Failed to parse DOCX: {e}")
                extracted_text = content_bytes.decode("utf-8", errors="ignore")

        # Skill catalog matching
        skill_catalog = [
            "Python", "TypeScript", "JavaScript", "React", "Next.js", "Node.js",
            "FastAPI", "SQL", "PostgreSQL", "SQLite", "Redis", "Docker", "Kubernetes",
            "AWS", "GCP", "Azure", "GraphQL", "REST", "Git", "CI/CD", "Rust", "Go",
            "Java", "C++", "Tailwind", "PyTorch", "TensorFlow", "Scikit-Learn",
            "LangChain", "OpenAI", "Anthropic", "Playwright", "Jest", "Pytest"
        ]
        found_skills = []
        for s in skill_catalog:
            if re.search(r"\b" + re.escape(s) + r"\b", extracted_text, re.IGNORECASE):
                found_skills.append(s)

        scan = self._build_resume_scan(extracted_text, found_skills)

        # Get or create state
        result = await db.execute(
            select(OnboardingState).where(OnboardingState.user_id == user_id)
        )
        state = result.scalar_one_or_none()
        if not state:
            state = OnboardingState(
                user_id=user_id,
                current_step="RESUME",
                completed_steps=[],
                is_completed=False,
                step_data={},
            )
            db.add(state)

        existing_data = dict(state.step_data or {})
        existing_data["resume"] = {
            "filename": filename,
            "extracted_skills": found_skills,
            "summary_snippet": extracted_text[:400].strip(),
            "uploaded_at": datetime.now(UTC).isoformat(),
        }

        # Merge extracted skills into existing skills string
        prev_skills = existing_data.get("skills", "")
        existing_skills_list = [s.strip() for s in prev_skills.split(",") if s.strip()] if prev_skills else []
        combined_skills = sorted(set(existing_skills_list + found_skills))
        existing_data["skills"] = ", ".join(combined_skills)
        state.step_data = existing_data

        completed = list(state.completed_steps or [])
        if "RESUME" not in completed:
            completed.append("RESUME")
        state.completed_steps = completed

        await db.commit()
        await db.refresh(state)

        return {
            "filename": filename,
            "extracted_skills": found_skills,
            "skills_count": len(found_skills),
            "scan": scan,
            "state": OnboardingStateResponse.from_state(state),
        }

    async def join_workspace(
        self,
        user_id: uuid.UUID,
        workspace_id: uuid.UUID,
        db: AsyncSession,
    ) -> OnboardingStateResponse:
        from ..models.schema import Workspace, WorkspaceUser

        # Verify workspace exists
        ws_res = await db.execute(select(Workspace).where(Workspace.id == workspace_id))
        ws = ws_res.scalar_one_or_none()
        if not ws:
            raise HTTPException(status_code=404, detail=f"Workspace '{workspace_id}' not found")

        # Check membership
        mem_res = await db.execute(
            select(WorkspaceUser).where(
                WorkspaceUser.workspace_id == workspace_id,
                WorkspaceUser.user_id == user_id,
            )
        )
        membership = mem_res.scalar_one_or_none()
        is_owner = (ws.user_id == user_id)
        if not is_owner and not membership:
            # Zero-Trust Authorization Guard (GAP-TEN-02):
            # Caller must either already be invited/member or be the workspace owner.
            raise HTTPException(
                status_code=403,
                detail="Forbidden: You have not been invited to join this workspace",
            )

        # Update onboarding state
        result = await db.execute(
            select(OnboardingState).where(OnboardingState.user_id == user_id)
        )
        state = result.scalar_one_or_none()
        if not state:
            state = OnboardingState(
                user_id=user_id,
                workspace_id=workspace_id,
                current_step="RESUME",
                completed_steps=["PROFILE", "WORKSPACE"],
                is_completed=False,
                step_data={"joined_workspace": str(workspace_id)},
            )
            db.add(state)
        else:
            state.workspace_id = workspace_id
            completed = set(state.completed_steps or [])
            completed.add("WORKSPACE")
            state.completed_steps = list(completed)
            if state.current_step in ("PROFILE", "WORKSPACE"):
                state.current_step = "RESUME"
            step_data = dict(state.step_data or {})
            step_data["joined_workspace"] = str(workspace_id)
            state.step_data = step_data

        await db.commit()
        await db.refresh(state)
        return OnboardingStateResponse.from_state(state)


onboarding_service = OnboardingService()

