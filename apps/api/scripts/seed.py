"""
Database seed script for the local demo and manual QA.

Creates a demo account with its own tenant and workspace, then fills the
workspace with sample documents, memory records, memories, agents,
knowledge-graph nodes and edges, resumes, applications, schedule events, and
agent actions. The account is created through the same provisioning path as a
real signup, so it can log in and the dashboard lists its workspace.

Every table the UI actually reads is populated: the dashboard lists
``agents`` + ``memories``, the memory pages read ``memories``, the graph page
reads ``knowledge_nodes`` / ``knowledge_edges``, and the resume builder reads
``resumes``. ``memory_records`` / ``entities`` / ``relationships`` are seeded
alongside because the extraction pipeline writes them.

Usage (from the repository root):

    uv run --project apps/api python apps/api/scripts/seed.py

`pnpm demo` runs this and then starts both servers.

Requires: DATABASE__URL env var (defaults to sqlite+aiosqlite:///./dev.db)
"""

import asyncio
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone

import bcrypt
from sqlalchemy import delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker


def _env_required_nonblank(name: str, default: str) -> str:
    """Use the default only when unset; fail fast on an explicitly blank value.

    CI secrets commonly expand an unset secret to an empty string. Falling back
    to the published default would then seed a known credential into a database
    that ``ALLOW_REMOTE_SEED`` opened, and accepting a blank value would seed an
    empty email or password.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    if not raw.strip():
        raise SystemExit(f"{name} is set but blank; unset it or provide a value.")
    return raw


DEMO_EMAIL = _env_required_nonblank("DEMO_EMAIL", "demo@vaeloom.app").strip().lower()
# Local default, overridable per environment. The account only ever exists in a
# database this script seeds; see the non-local guard in seed().
DEMO_PASSWORD = _env_required_nonblank("DEMO_PASSWORD", "demo1234")
# bcrypt is what AuthService.verify_password calls. A SHA-256 digest here (the
# previous value) could never be verified by the login path, so the documented
# demo credential was unusable on a seed.py-created database.
DEMO_PASSWORD_HASH = bcrypt.hashpw(DEMO_PASSWORD.encode(), bcrypt.gensalt()).decode()

DEMO_TENANT_SLUG = "demo-vaeloom"
DEMO_WORKSPACE_NAME = "Demo Workspace"
DEMO_WORKSPACE_DESCRIPTION = "A sample workspace for the local demo"


LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_local_endpoint(h: str) -> bool:
    """Helper to check if a single host endpoint is local (loopback or unix socket)."""
    h = h.strip().lower()
    if not h:
        return False
    if h.startswith("/"):
        return True
    if h.startswith("[") and "]" in h:
        h = h[1 : h.index("]")]
    elif h.count(":") > 1:
        pass  # Bare IPv6 literal
    elif ":" in h:
        h = h.split(":", 1)[0]
    return h in LOCAL_HOSTS


def _query_values(query_dict: dict, key: str) -> list[str]:
    """Helper to read single- or multi-valued entries from SQLAlchemy URL.query."""
    val = query_dict.get(key)
    if val is None:
        return []
    if isinstance(val, (list, tuple)):
        return [str(v) for v in val]
    return [str(val)]


def get_non_local_endpoint(url: str, _depth: int = 0) -> str | None:
    """Returns None if local, or a safe description of the non-local target."""
    if _depth > 2:
        return "excessive dsn recursion"
    if not url or url.startswith("sqlite"):
        return None

    try:
        sa_url = make_url(url)
        if sa_url.get_backend_name() == "sqlite":
            return None
        authority_host = (sa_url.host or "").lower()
    except Exception:
        return "unparseable database url"

    if authority_host and authority_host not in LOCAL_HOSTS:
        return f"authority host '{authority_host}'"

    # Evaluate query parameters using SQLAlchemy URL.query (matching engine semantics)
    for dsn_val in _query_values(sa_url.query, "dsn"):
        nested = get_non_local_endpoint(dsn_val, _depth + 1)
        if nested:
            return f"dsn parameter ({nested})"

    query_hosts = []
    for host_val in _query_values(sa_url.query, "host"):
        for part in host_val.split(","):
            part = part.strip().lower()
            if part:
                query_hosts.append(part)

    for h in query_hosts:
        if not _is_local_endpoint(h):
            return f"query host '{h}'"

    if not authority_host and not query_hosts:
        pghost = os.environ.get("PGHOST", "").strip()
        if pghost:
            for part in pghost.split(","):
                if not _is_local_endpoint(part):
                    return f"PGHOST '{part.strip().lower()}'"

    return None


def is_local_database(url: str, _depth: int = 0) -> bool:
    """True for SQLite and loopback database targets.

    Mirrors the Alembic remote-DDL guard (`apps/api/alembic/env.py`): a seed run
    must not create a known-password demo account on a shared or cloud database.
    Evaluates the authority host, query host parameters, nested dsn parameters,
    and the PGHOST fallback.
    """
    return get_non_local_endpoint(url, _depth) is None


def _stable_id(workspace_id: uuid.UUID | str, key: str) -> uuid.UUID:
    """A content id that is stable for (workspace, key).

    Re-running the seed must update the demo data, not append a second copy of
    it. UUID5 keeps the ids deterministic without storing a lookup table.
    """
    return uuid.uuid5(uuid.UUID(str(workspace_id)), key)


def _deterministic_demo_embedding(seed_text: str, dim: int = 1536) -> list[float]:
    """Deterministic normalized 1536-dim vector for offline seeded retrieval."""
    vals: list[float] = []
    counter = 0
    while len(vals) < dim:
        digest = hashlib.sha256(f"{seed_text}:{counter}".encode()).digest()
        for idx in range(0, len(digest), 4):
            if len(vals) >= dim:
                break
            word = int.from_bytes(digest[idx : idx + 4], "big", signed=False)
            vals.append((word / 0xFFFFFFFF) * 2.0 - 1.0)
        counter += 1
    norm = sum(v * v for v in vals) ** 0.5 or 1.0
    return [round(v / norm, 6) for v in vals]


async def _ensure_identity(db: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    """Find or create the demo user, its tenant, workspace and owner membership.

    A fresh account goes through `TenantProvisioner.provision_for_signup`, the
    same path signup uses, so the demo cannot drift from a real account. An
    account created by an older seed (tenant_id NULL, no membership) is
    repaired in place rather than replaced.
    """
    from api.models.schema import OnboardingState, Tenant, User, Workspace, WorkspaceUser
    from api.services.tenant_provisioning import TenantProvisioner

    provisioner = TenantProvisioner()
    user = (
        await db.execute(select(User).where(User.email == DEMO_EMAIL))
    ).scalar_one_or_none()

    if user is None:
        provisioning = await provisioner.provision_for_signup(
            db,
            email=DEMO_EMAIL,
            password_hash=DEMO_PASSWORD_HASH,
            display_name="Demo User",
        )
        user = provisioning.user
        tenant = provisioning.tenant
        workspace = provisioning.workspace
        print(f"  Created user: {DEMO_EMAIL} ({user.id})")
        print(f"  Created tenant: {tenant.slug} ({tenant.id})")
    else:
        print(f"  User already exists: {DEMO_EMAIL} ({user.id})")
        if user.tenant_id is None:
            tenant = await _create_demo_tenant(db)
            user.tenant_id = tenant.id
            await db.flush()
            print(f"  Attached existing user to tenant: {tenant.slug} ({tenant.id})")
        else:
            tenant = await db.get(Tenant, user.tenant_id)
            if tenant is None:
                raise SystemExit(
                    f"REFUSED: {DEMO_EMAIL} points at tenant {user.tenant_id}, "
                    "which does not exist."
                )

        workspace = (
            await db.execute(
                select(Workspace)
                .where(Workspace.user_id == user.id)
                .order_by(Workspace.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if workspace is None:
            workspace = Workspace(user_id=user.id, name=DEMO_WORKSPACE_NAME)
            db.add(workspace)
            await db.flush()
            print(f"  Created workspace: {DEMO_WORKSPACE_NAME} ({workspace.id})")

        membership = (
            await db.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == workspace.id,
                    WorkspaceUser.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if membership is None:
            db.add(
                WorkspaceUser(
                    workspace_id=workspace.id, user_id=user.id, role="owner"
                )
            )
            await db.flush()
            print("  Added workspace membership: owner")
        elif (membership.role or "").lower() != "owner":
            previous_role = membership.role
            membership.role = "owner"
            await db.flush()
            print(f"  Promoted workspace membership to owner (was {previous_role})")

        # Databases seeded before the bcrypt fix still hold a SHA-256 digest
        # that bcrypt.checkpw cannot parse; heal them on the next seed run,
        # but only for email-authenticated accounts (avoid attaching passwords
        # to SAML/OAuth users).
        if (user.auth_provider or "email") == "email" and not str(
            user.password_hash or ""
        ).startswith("$2"):
            user.password_hash = DEMO_PASSWORD_HASH
            await db.flush()
            print(f"  Repaired legacy password hash for {DEMO_EMAIL}")

    if (tenant.status or "ACTIVE").upper() != "ACTIVE":
        tenant.status = "ACTIVE"
    if (user.status or "ACTIVE").upper() != "ACTIVE":
        user.status = "ACTIVE"
    workspace.name = DEMO_WORKSPACE_NAME
    workspace.description = DEMO_WORKSPACE_DESCRIPTION
    # Demo login should enter the seeded workspace directly instead of the onboarding wizard.
    await db.execute(delete(OnboardingState).where(OnboardingState.user_id == user.id))
    await db.flush()

    return user.id, workspace.id, tenant.id


async def _create_demo_tenant(db: AsyncSession):
    """Create the demo tenant, retrying the slug if it is already taken."""
    import secrets

    from api.models.schema import Tenant

    for _ in range(3):
        slug = DEMO_TENANT_SLUG
        existing = (
            await db.execute(select(Tenant.id).where(Tenant.slug == slug))
        ).scalar_one_or_none()
        if existing is None:
            tenant = Tenant(
                name="Demo User",
                slug=slug,
                kind="personal",
                status="ACTIVE",
                plan="free",
                settings={},
            )
            db.add(tenant)
            await db.flush()
            return tenant
        slug = f"{DEMO_TENANT_SLUG}-{secrets.token_hex(3)}"
    raise SystemExit("REFUSED: could not allocate a unique demo tenant slug.")


async def seed() -> None:
    db_url = (
        os.environ.get("DATABASE__URL")
        or os.environ.get("DATABASE_URL")
        or "sqlite+aiosqlite:///./dev.db"
    )
    non_local = get_non_local_endpoint(db_url)
    if non_local and os.environ.get("ALLOW_REMOTE_SEED", "").lower() not in (
        "1",
        "true",
        "yes",
    ):
        raise SystemExit(
            "REFUSED: seed.py creates the demo account with a documented default password. "
            f"Target database has non-local {non_local}. "
            "Point DATABASE__URL at SQLite/localhost, or set ALLOW_REMOTE_SEED=1 for a "
            "disposable environment and DEMO_PASSWORD=<unique value>."
        )

    is_sqlite = db_url.startswith("sqlite")
    if is_sqlite:
        # Model columns capture PostgreSQL dialect types at class-definition
        # time; install the SQLite shims before importing them.
        from api.sqlite_compat import install_sqlite_type_shims

        install_sqlite_type_shims()

    # Imported after the shims: api.models registers the ORM columns.
    from api.models.schema import Base

    engine = create_async_engine(db_url, echo=False)
    if is_sqlite:
        from api.sqlite_compat import install_sqlite_function_shims
        from api.sqlite_schema import ensure_sqlite_tables

        install_sqlite_function_shims(engine)

    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    if is_sqlite:
        # Fourteen tables exist only in the Alembic chain, not in
        # Base.metadata; the runtime bootstraps them at startup.
        await ensure_sqlite_tables(engine)

    print("Seeding Vaeloom database...")
    print(f"  Database: {db_url}")

    async with async_session() as db:
        user_id, workspace_id, tenant_id = await _ensure_identity(db)
        wid = str(workspace_id)
        tid = str(tenant_id)

        doc_id = _stable_id(workspace_id, "document:resume-v1")

        # ─── Sample Document ───
        await db.execute(
            text(
                "INSERT INTO documents "
                "(id, workspace_id, path, type, raw_storage_key, summary, retention_policy, metadata) "
                "VALUES (:id, :wid, :path, :type, :key, :summary, :retention, :metadata) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": str(doc_id),
                "wid": wid,
                "path": "/uploads/resume-v1.pdf",
                "type": "pdf",
                "key": "local/demo/resume-v1.pdf",
                "summary": "Software engineer resume with 3 years of experience in TypeScript, Python, and cloud infrastructure.",
                "retention": "user_driven",
                "metadata": "{}",
            },
        )
        print("  Created document: /uploads/resume-v1.pdf")

        # ─── Document Version ───
        await db.execute(
            text(
                "INSERT INTO document_versions "
                "(id, document_id, version_number, storage_key, size_bytes, checksum) "
                "VALUES (:id, :doc_id, :ver, :key, :size, :checksum) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": str(_stable_id(workspace_id, "document-version:resume-v1")),
                "doc_id": str(doc_id),
                "ver": 1,
                "key": "local/demo/resume-v1.pdf",
                "size": 245000,
                "checksum": "sha256:demo-checksum-placeholder",
            },
        )
        print("  Created document version: v1")

        # ─── Memory Records (6 MVP types) ───
        memory_records = [
            ("profile", {"name": "Demo User", "email": DEMO_EMAIL, "title": "Software Engineer", "location": "San Francisco, CA", "skills": ["TypeScript", "Python", "PostgreSQL", "Docker", "AWS"], "yearsExperience": 3}, 0.95, 1.0),
            ("career", {"company": "TechCorp Inc.", "role": "Software Engineer", "startDate": "2023-06-01", "achievements": ["Led migration from monolith to microservices", "Reduced API latency by 40%", "Mentored 2 junior engineers"]}, 0.9, 0.8),
            ("document", {"documentId": str(doc_id), "extractedText": "Software Engineer with 3 years experience...", "sections": ["education", "experience", "skills", "projects"]}, 1.0, 0.7),
            ("episodic", {"event": "Applied to Senior Engineer position at StartupXYZ", "date": "2026-07-15", "outcome": "pending", "sentiment": "hopeful"}, 1.0, 0.6),
            ("preference", {"jobTypes": ["full-time", "remote"], "salaryRange": {"min": 120000, "max": 180000, "currency": "USD"}, "preferredIndustries": ["tech", "fintech", "healthtech"], "dealbreakers": ["no-remote", "relocation-required"]}, 0.85, 0.9),
            ("working", {"currentTask": "Preparing for TechCorp Q3 review", "context": "Need to compile performance metrics", "deadline": "2026-07-20"}, 1.0, 0.5),
        ]

        for mem_type, content, confidence, importance in memory_records:
            await db.execute(
                text(
                    "INSERT INTO memory_records (id, workspace_id, type, content, confidence, importance) "
                    "VALUES (:id, :wid, :type, :content, :conf, :imp) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": str(_stable_id(workspace_id, f"memory:{mem_type}")),
                    "wid": wid,
                    "type": mem_type,
                    "content": json.dumps(content),
                    "conf": confidence,
                    "imp": importance,
                },
            )
        print(f"  Created memory records: {len(memory_records)} (all 6 MVP types)")

        # ─── Memories (the table the memory UI actually reads) ───
        # The memory pages, dashboard count, and hybrid search all query
        # `memories`, not `memory_records`. ORM inserts (not raw SQL) so the
        # ARRAY/JSON shims and EncryptedString handle both dialects, and
        # db.merge() keeps a re-run an update rather than a duplicate.
        from api.models.schema import Agent, DocumentChunk, Embedding, Memory, Resume
        from api.services.memory_type_packs import CAREER_PACK_VERSION

        # ─── Document Chunks & Linked Embeddings for /uploads/resume-v1.pdf ───
        doc_version_id = _stable_id(workspace_id, "document-version:resume-v1")
        demo_chunks = [
            (
                0,
                0,
                114,
                "Demo User - Software Engineer in San Francisco, CA. 3 years experience with TypeScript, Python, PostgreSQL, Docker, AWS.",
            ),
            (
                1,
                115,
                252,
                "TechCorp Inc. (2023-06 - Present): Led monolith-to-microservices migration, reduced API latency by 40%, mentored 2 junior engineers.",
            ),
        ]
        for chunk_idx, start_off, end_off, chunk_text in demo_chunks:
            chunk_id = _stable_id(workspace_id, f"document-chunk:resume-v1:{chunk_idx}")
            chunk_emb_id = _stable_id(workspace_id, f"embedding:chunk:resume-v1:{chunk_idx}")
            chunk_vec = _deterministic_demo_embedding(chunk_text)
            await db.merge(
                Embedding(
                    id=chunk_emb_id,
                    workspace_id=workspace_id,
                    source_type="document_chunk",
                    source_id=chunk_id,
                    vector=chunk_vec,
                    model_version="demo-deterministic-1536",
                    dimensions=1536,
                    source_table="document_chunks",
                )
            )
            await db.flush()
            await db.merge(
                DocumentChunk(
                    id=chunk_id,
                    workspace_id=workspace_id,
                    document_id=doc_id,
                    document_version_id=doc_version_id,
                    chunk_index=chunk_idx,
                    content=chunk_text,
                    start_offset=start_off,
                    end_offset=end_off,
                    token_count=max(1, len(chunk_text) // 4),
                    embedding_id=chunk_emb_id,
                    content_hash=hashlib.sha256(chunk_text.encode()).hexdigest(),
                    metadata_={"source": "demo_seed", "filename": "/uploads/resume-v1.pdf"},
                )
            )
        await db.flush()
        print(f"  Created document chunks + embeddings: {len(demo_chunks)}")

        memories = [
            (
                "profile",
                "Demo User - Software Engineer profile",
                "Canonical profile for the demo account.",
                "Demo User, Software Engineer in San Francisco, CA. 3 years of "
                "experience. Skills: TypeScript, Python, PostgreSQL, Docker, AWS.",
                ["demo", "profile"],
            ),
            (
                "career",
                "Work history - TechCorp Inc.",
                "Current role and achievements at TechCorp.",
                "Software Engineer at TechCorp Inc. since June 2023. Led the "
                "migration from a monolith to microservices, cut API latency by "
                "40%, and mentored two junior engineers.",
                ["demo", "career"],
            ),
            (
                "document",
                "Resume v1 - extracted sections",
                "Sections parsed from the uploaded resume.",
                "Parsed from /uploads/resume-v1.pdf. Sections: education, "
                "experience, skills, projects.",
                ["demo", "document"],
            ),
            (
                "episodic",
                "Applied to Senior Engineer at StartupXYZ",
                "Application event with a pending outcome.",
                "Applied on 2026-07-15 via LinkedIn. Outcome pending; sentiment "
                "hopeful.",
                ["demo", "episodic"],
            ),
            (
                "preference",
                "Job preferences",
                "What the demo account wants from a next role.",
                "Looking for full-time remote roles in tech, fintech, or "
                "healthtech. Target salary 120000-180000 USD. Dealbreakers: "
                "no-remote offers and relocation-required roles.",
                ["demo", "preference"],
            ),
            (
                "working",
                "Current focus - TechCorp Q3 review",
                "What the demo account is working on right now.",
                "Preparing for the TechCorp Q3 review; compiling performance "
                "metrics. Deadline 2026-07-20.",
                ["demo", "working"],
            ),
        ]

        for mem_type, title, summary, content, tags in memories:
            mem_id = _stable_id(workspace_id, f"ui-memory:{mem_type}")
            mem_vec = _deterministic_demo_embedding(f"{title}\n{content}")
            await db.merge(
                Embedding(
                    id=_stable_id(workspace_id, f"embedding:memory:{mem_type}"),
                    workspace_id=workspace_id,
                    source_type="memory",
                    source_id=mem_id,
                    vector=mem_vec,
                    model_version="demo-deterministic-1536",
                    dimensions=1536,
                    source_table="memories",
                )
            )
            await db.merge(
                Memory(
                    id=mem_id,
                    type=mem_type,
                    domain="career",
                    # "active", not the ingestion vocabulary "READY": memory
                    # search (vector + keyword) filters active/superseded only,
                    # while the list defaults admit both -- "active" is the
                    # status visible to every seeded surface.
                    status="active",
                    title=title,
                    summary=summary,
                    content=content,
                    content_hash=hashlib.sha256(content.encode()).hexdigest(),
                    size=len(content),
                    embedding=mem_vec,
                    vector_id=str(mem_id),
                    metadata_={"source": "demo_seed"},
                    tags=tags,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    source_type="demo_seed",
                    source_label="pnpm demo",
                    type_pack_slug="career",
                    type_pack_version=CAREER_PACK_VERSION,
                )
            )
        await db.flush()
        print(f"  Created memories: {len(memories)} (visible in the memory UI)")

        # ─── Entities (Knowledge Graph nodes) ───
        entities_data = [
            ("person", "Demo User", ["demo@vaeloom.app"]),
            ("company", "TechCorp Inc.", ["TechCorp", "TC"]),
            ("skill", "TypeScript", ["TS", "typescript"]),
            ("skill", "Python", ["python3", "py"]),
            ("company", "StartupXYZ", ["SXYZ"]),
        ]

        entity_ids = []
        for etype, name, aliases in entities_data:
            eid = _stable_id(workspace_id, f"entity:{etype}:{name}")
            entity_ids.append(eid)
            await db.execute(
                text(
                    "INSERT INTO entities "
                    "(id, workspace_id, type, canonical_name, aliases, metadata) "
                    "VALUES (:id, :wid, :type, :name, :aliases, :metadata) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": str(eid),
                    "wid": wid,
                    "type": etype,
                    "name": name,
                    "aliases": json.dumps(aliases),
                    "metadata": "{}",
                },
            )
        print(f"  Created entities: {len(entities_data)}")

        # ─── Relationships (Knowledge Graph edges) ───
        person, techcorp, typescript, python, startupxyz = entity_ids
        relationships = [
            (person, techcorp, "works_at", 0.95),
            (person, typescript, "has_skill", 0.9),
            (person, python, "has_skill", 0.85),
            (person, startupxyz, "applied_to", 1.0),
        ]

        for from_id, to_id, rel_type, conf in relationships:
            await db.execute(
                text(
                    "INSERT INTO relationships "
                    "(id, workspace_id, from_entity_id, to_entity_id, relation_type, confidence, metadata) "
                    "VALUES (:id, :wid, :from_id, :to_id, :rel_type, :conf, :metadata) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": str(
                        _stable_id(
                            workspace_id,
                            f"relationship:{from_id}:{rel_type}:{to_id}",
                        )
                    ),
                    "wid": wid,
                    "from_id": str(from_id),
                    "to_id": str(to_id),
                    "rel_type": rel_type,
                    "conf": conf,
                    "metadata": "{}",
                },
            )
        print(f"  Created relationships: {len(relationships)}")

        # ─── Knowledge Graph nodes + edges (the graph page's source) ───
        # GraphViewer reads /knowledge-graph/nodes, which queries
        # knowledge_nodes / knowledge_edges — not `entities` / `relationships`.
        kg_nodes = [
            ("person", "Demo User", "The demo account owner."),
            ("company", "TechCorp Inc.", "Current employer of Demo User."),
            ("skill", "TypeScript", "Primary frontend and backend language."),
            ("skill", "Python", "Primary backend and data language."),
            ("company", "StartupXYZ", "Company Demo User applied to."),
        ]
        kg_ids: dict[str, uuid.UUID] = {}
        for ntype, label, description in kg_nodes:
            nid = _stable_id(workspace_id, f"kg:{ntype}:{label}")
            kg_ids[label] = nid
            await db.execute(
                text(
                    "INSERT INTO knowledge_nodes "
                    "(id, label, type, description, importance, properties, tenant_id, workspace_id) "
                    "VALUES (:id, :label, :type, :description, :importance, :properties, :tenant_id, :workspace_id) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": str(nid),
                    "label": label,
                    "type": ntype,
                    "description": description,
                    "importance": 0.8,
                    "properties": "{}",
                    "tenant_id": tid,
                    "workspace_id": wid,
                },
            )
        print(f"  Created knowledge graph nodes: {len(kg_nodes)}")

        kg_edges = [
            ("Demo User", "TechCorp Inc.", "works_at", 0.95),
            ("Demo User", "TypeScript", "has_skill", 0.9),
            ("Demo User", "Python", "has_skill", 0.85),
            ("Demo User", "StartupXYZ", "applied_to", 1.0),
        ]
        for src_label, tgt_label, relation, weight in kg_edges:
            await db.execute(
                text(
                    "INSERT INTO knowledge_edges "
                    "(id, source_id, target_id, relationship, weight, properties, workspace_id) "
                    "VALUES (:id, :source_id, :target_id, :relationship, :weight, :properties, :workspace_id) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": str(
                        _stable_id(
                            workspace_id,
                            f"kg-edge:{src_label}:{relation}:{tgt_label}",
                        )
                    ),
                    "source_id": str(kg_ids[src_label]),
                    "target_id": str(kg_ids[tgt_label]),
                    "relationship": relation,
                    "weight": weight,
                    "properties": "{}",
                    "workspace_id": wid,
                },
            )
        print(f"  Created knowledge graph edges: {len(kg_edges)}")

        # ─── Sample Application ───
        await db.execute(
            text(
                "INSERT INTO applications "
                "(id, workspace_id, job_external_id, platform, status, cover_letter, submitted_at, metadata) "
                "VALUES (:id, :wid, :job_id, :platform, :status, :letter, :submitted, :metadata) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": str(_stable_id(workspace_id, "application:linkedin-12345")),
                "wid": wid,
                "job_id": "linkedin-12345",
                "platform": "linkedin",
                "status": "SUBMITTED",
                "letter": "Dear Hiring Manager, I am excited to apply for the Senior Engineer position...",
                "submitted": datetime(2026, 7, 15, tzinfo=timezone.utc).isoformat(),
                # The board card titles itself from metadata.title/company.
                "metadata": json.dumps(
                    {"title": "Senior Engineer", "company": "StartupXYZ"}
                ),
            },
        )
        print("  Created application: 1")

        # ─── Sample Schedule Event ───
        await db.execute(
            text(
                "INSERT INTO schedule_events "
                "(id, workspace_id, source, title, date, type, conflict_flag, metadata) "
                "VALUES (:id, :wid, :source, :title, :date, :type, :conflict, :metadata) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": str(_stable_id(workspace_id, "schedule:follow-up-startupxyz")),
                "wid": wid,
                "source": "agent_generated",
                "title": "Follow up on StartupXYZ application",
                "date": datetime(2026, 7, 22, tzinfo=timezone.utc).isoformat(),
                "type": "reminder",
                "conflict": 0,
                "metadata": "{}",
            },
        )
        print("  Created schedule event: 1")

        # ─── Sample Agent Action (audit log entry) ───
        await db.execute(
            text(
                "INSERT INTO agent_actions (id, workspace_id, agent_name, action_type, input_ref, output_ref, status, duration_ms, tokens_used, cost) "
                "VALUES (:id, :wid, :agent, :action, :input_ref, :output_ref, :status, :duration, :tokens, :cost) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": str(_stable_id(workspace_id, "agent-action:generate-resume")),
                "wid": wid,
                "agent": "resume_agent",
                "action": "generate_resume",
                "input_ref": f"document:{doc_id}",
                "output_ref": "resume:demo-v1",
                "status": "COMPLETED",
                "duration": 2340,
                "tokens": 1500,
                "cost": 0.003,
            },
        )
        print("  Created agent action (audit): 1")

        # ─── Agents (the dashboard's agent cards) ───
        agents = [
            (
                "Resume Agent",
                "Drafts and tailors resume variants from the vault master resume.",
                "resume",
                ["resume.generate", "resume.tailor", "resume.compile"],
            ),
            (
                "Application Tracker",
                "Detects submitted applications and follows up on deadlines.",
                "applications",
                ["applications.detect", "applications.followup"],
            ),
            (
                "Memory Curator",
                "Supersedes stale memories and keeps the workspace graph clean.",
                "memory",
                ["memory.supersede", "memory.tag"],
            ),
        ]
        for name, description, category, capabilities in agents:
            await db.merge(
                Agent(
                    id=_stable_id(workspace_id, f"agent:{category}"),
                    name=name,
                    description=description,
                    category=category,
                    status="IDLE",
                    version="0.2.0",
                    config={},
                    capabilities=capabilities,
                    permissions={},
                    workspace_id=workspace_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                )
            )
        await db.flush()
        print(f"  Created agents: {len(agents)}")

        # ─── Resumes (the resume builder reads `resumes`) ───
        master_content = {
            "name": "Demo User",
            "title": "Software Engineer",
            "email": DEMO_EMAIL,
            "location": "San Francisco, CA",
            "summary": (
                "Software engineer with 3 years of experience building and "
                "operating TypeScript and Python services on PostgreSQL and AWS."
            ),
            "experience": [
                {
                    "company": "TechCorp Inc.",
                    "role": "Software Engineer",
                    "start": "2023-06",
                    "highlights": [
                        "Led migration from monolith to microservices",
                        "Reduced API latency by 40%",
                        "Mentored 2 junior engineers",
                    ],
                }
            ],
            "education": [
                {
                    "school": "State University",
                    "degree": "B.S. Computer Science",
                    "year": "2022",
                }
            ],
            "skills": ["TypeScript", "Python", "PostgreSQL", "Docker", "AWS"],
        }
        tailored_content = dict(master_content)
        tailored_content["targetRole"] = "Senior Engineer at StartupXYZ"
        for variant, content in (("master", master_content), ("tailored", tailored_content)):
            await db.merge(
                Resume(
                    id=_stable_id(workspace_id, f"resume:{variant}"),
                    workspace_id=workspace_id,
                    variant_type=variant,
                    content=content,
                    version=1,
                    generated_from_snapshot="demo-seed",
                )
            )
        await db.flush()
        print("  Created resumes: 2 (master + tailored variant)")

        await db.commit()

    await engine.dispose()
    print("\nSeed complete!")
    pw_display = "(from DEMO_PASSWORD env)" if os.environ.get("DEMO_PASSWORD") else "(local demo default)"
    print(f"  Sign in at http://localhost:3000/login with {DEMO_EMAIL} {pw_display}")


if __name__ == "__main__":
    asyncio.run(seed())
