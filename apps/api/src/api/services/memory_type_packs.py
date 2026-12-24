"""Memory-type domain packs: the registry that replaces the frozen taxonomy.

Migration ``0027`` froze the taxonomy into a CHECK constraint on ``memories`` and
migration ``0068`` created ``memory_type_packs`` to hold it as data. This module
is the only sanctioned reader of that table.

Two contracts matter to callers
-------------------------------
``validate_memory_type`` returns a :class:`PackMatch`, not a string. A caller that
wants to know which pack legalised a type -- to stamp ``type_pack_slug`` and
``type_pack_version`` on the row it is about to write -- must not have to
re-derive it from a hard-coded slug. Callers therefore write
``match.slug``/``match.version`` and never the literal ``"career"``.

The match also carries the vocabulary it was accepted from, so the same call
settles the expand-contract stamp: ``value in match.enterprise_types`` is the
question "is this type part of the additive remainder *of the pack that took
it*", answered from the live registry row. Deriving that answer from a module
constant instead -- as ``schemas.memory.ENTERPRISE_MEMORY_TYPES`` does, from the
built-in fallback vocabulary -- labels every type a second domain contributes as
legacy-canonical the moment it validates, because it is in neither the canonical
6 nor the career remainder. Two sources, two answers, and no test fails.

Availability is a first-class case
----------------------------------
This registry is read on the write path. A database that predates 0068, or one
whose pack table has been emptied, must not turn into an outage on memory
creation, so an *unreadable* registry degrades to the built-in career pack and
logs at debug. An *empty* one does not: if the table is readable and holds no
active pack, that is an operator decision (every pack deactivated) and is
honoured, because silently resurrecting a deactivated taxonomy would make
``is_active`` a lie. The distinction is why the loader returns ``None`` for
"unavailable" and ``[]`` for "nothing active" -- collapsing them, which is what the
brief's single-return-value signature would force, would make test 7
(``test_inactive_pack_types_are_not_valid``) unpassable.

The probe runs inside a SAVEPOINT
---------------------------------
On PostgreSQL any error aborts the enclosing transaction until it is rolled back,
so a bare ``except`` around the SELECT would hand the caller a session that can no
longer commit -- the opposite of "must never break memory creation". The read is
therefore wrapped in ``db.begin_nested()``, the session-level analogue of the
savepoint helper every migration in this chain uses (``_safe`` in 0062/0067): a
failed probe rolls back to its own savepoint and leaves the caller's work intact.
"""

import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.schema import MemoryTypePack

logger = logging.getLogger(__name__)

CAREER_PACK_SLUG = "career"

# The revision of the built-in ``career`` pack this module's vocabulary
# describes. 0068 seeded revision 1 (24 types); migration 0079 extends it to
# revision 2 (33 types); migration 0080 extends it to revision 3 (36 types).
# The number is not decoration: it is stamped on every row as
# ``type_pack_version``, so it is the answer to "which revision of which pack
# legalised this row". The built-in fallback carries the current revision, so a
# row written while the registry was unreadable claims the revision the code
# knows about rather than an arbitrary one.
CAREER_PACK_VERSION = 3

# The vocabulary of the built-in ``career`` pack: 36 types.
#
# Order is part of the contract: migration 0068 seeds the database from this
# list and ``scripts/gen_memory_type_union.py`` generates the frontend union
# from it, so a reordering is a visible change rather than a silent one.
#
# The first 24 are the types the pack shipped with. The next 9 were added on
# 2026-12-07 (audit finding P0-1) because production code had been writing them
# to ``memories.type`` for months without declaring them: eighteen direct ORM
# constructors in ``profile_service.py`` (the profile sub-domains, the vault,
# agent-directive and screening records) and ``person`` from the memory agent's
# own ``_MEMORY_TYPE_MAP``. They were real, in-use vocabulary that no pack
# declared -- so the registry's guarantee was false for every one of them, and
# the guard that was supposed to reject them could not have been trusted.
#
# The last 3 were added on 2026-12-08, for the same reason and found by a
# stricter scan: the first pass matched the *callee name* ``Memory``, which
# misses a constructor reached through an aliased import. Three writers do
# that -- the ingestion pipeline and the Temporal activity both import the
# model under a local name -- and two of them build rows the registry would
# have refused.
#
# They are appended rather than interleaved so that every existing type keeps
# its position: the seeded pack, the generated union and the
# ``type_pack_version`` stamped on rows all refer to positions.
CAREER_TYPES: tuple[str, ...] = (
    "profile", "document", "career", "episodic", "preference", "working", "note", "fact",
    "project", "skill", "organization", "relationship", "event", "insight", "goal", "feedback",
    "decision", "knowledge", "reference", "contact", "financial", "health", "learning", "workflow",
    # The profile sub-domains.
    "education", "skill_profile", "career_history", "social_links",
    # The vault, agent-directive and screening records.
    "eeo_vault", "agent_directives", "company_blacklist", "screening_questions",
    # The memory agent's own entity type.
    "person",
    # The ingestion pipeline's chunk rows and the entity kinds the knowledge
    # graph contributes that are not already members.
    "document_chunk", "tool", "language",
)


class MemoryTypeRejected(ValueError):
    """A memory type that no active pack legalises.

    A ``ValueError`` subclass so that the rejection stays the value error every
    caller already handles, while an HTTP layer can still single *this* out as a
    client input error. Nothing else on the write path raises it, which is what
    makes ``except MemoryTypeRejected -> 422`` honest rather than a catch-all
    that would relabel any internal ``ValueError`` as a 4xx.
    """


@dataclass(frozen=True)
class PackMatch:
    """The pack that legalised a memory type, as persisted on the memory row.

    ``slug`` and ``version`` are the pack's identity and take part in equality;
    ``types`` is that revision's vocabulary and is excluded from it. A match
    built without a vocabulary therefore still equals the real thing, so a test
    can write ``PackMatch("career", 3)`` instead of restating 36 literals --
    without that, every assertion in the suite that compares a match against a
    hand-built literal would be restated too.
    Every match ``validate_memory_type`` returns carries the vocabulary of the
    pack that actually matched. That is the point of keeping it here: the caller
    stamps provenance *and* its expand-contract version from the pack it was
    accepted by, so a type contributed by a second domain cannot be labelled by
    the built-in career vocabulary that merely happens to be imported nearby.
    """

    slug: str
    version: int
    types: frozenset[str] = field(default=frozenset(), compare=False)

    @property
    def enterprise_types(self) -> frozenset[str]:
        """This revision's additive remainder (0027): everything outside the canonical 6.

        Callers ask ``value in match.enterprise_types`` to derive
        ``taxonomy_version``. The partition helper lives in ``schemas.memory``
        and is imported lazily because that module imports ``CAREER_TYPES`` from
        here.
        """
        from ..schemas.memory import enterprise_types_for

        return frozenset(enterprise_types_for(set(self.types)))


def _invalid(value: str, slugs: tuple[str, ...]) -> MemoryTypeRejected:
    """Build the single rejection error, naming the value and the pack(s).

    Naming the packs is the point: the caller's fix is "use a type from one of
    these", which is only actionable if it knows what "these" are.
    """
    named = ", ".join(slugs) if slugs else "none (no active memory type pack is configured)"
    return MemoryTypeRejected(
        f"Invalid memory type {value!r}; valid types come from pack(s): {named}"
    )


async def _active_packs_or_none(db: AsyncSession) -> list[MemoryTypePack] | None:
    """Active packs, or ``None`` when the registry could not be read at all.

    ``None`` and ``[]`` are deliberately different answers; see the module
    docstring. ``ORDER BY slug`` makes "the first active pack containing the
    value" deterministic once a second pack exists -- without it the winner would
    depend on the planner.

    Implemented as ``async`` rather than the ``def`` the interface list spells:
    it issues a query on an ``AsyncSession``, which has no synchronous execute
    path. A synchronous wrapper could only return an awaitable, which every
    caller would have to remember to await -- the opposite of the signature's
    intent.
    """
    try:
        async with db.begin_nested():
            result = await db.execute(
                select(MemoryTypePack)
                .where(MemoryTypePack.is_active.is_(True))
                .order_by(MemoryTypePack.slug)
            )
            # Materialising the rows belongs inside the guard, not after it. A
            # driver that returns something without `.scalars()` -- which is what
            # every hand-written session double in the suite looks like -- used
            # to raise AttributeError straight out of here, which is the exact
            # outage this function exists to prevent: it is an unreadable
            # registry, and that case has to degrade like every other one.
            packs = list(result.scalars().all())
    except Exception:
        # Pre-migration database, a failed probe, a locked table. Debug, not
        # warning: the fallback below is the designed behaviour for this input,
        # so raising the log level on every call would turn a normal condition
        # into an alert that can never clear.
        logger.debug(
            "memory type pack registry unavailable; falling back to the built-in "
            "%r pack",
            CAREER_PACK_SLUG,
            exc_info=True,
        )
        return None
    if not packs:
        # Readable, but nothing active. This is the one condition that is an
        # operator mistake rather than routine degradation, and it is the
        # expensive one: with no active pack, `valid_types` is empty and
        # `validate_memory_type` rejects every value, so every memory write in
        # every workspace fails. It used to be entirely silent -- the warning
        # above is for a registry that could not be *read* (pre-migration
        # database, probe failure), which degrades to the built-in pack and is
        # logged at debug because it is the designed behaviour. Logged at
        # warning, not error: nothing here raises, and a crash-loop alert would
        # misdescribe an operator decision. Deliberately emitted once, here, so
        # every caller (load_active_packs, valid_types, validate_memory_type)
        # surfaces it rather than three of them each duplicating the message.
        logger.warning(
            "no active memory type pack is configured: every memory type is "
            "invalid and every memory write will be rejected until a pack is set "
            "is_active=true. (An unreadable registry falls back to the built-in "
            "%r pack instead and is logged at debug.)",
            CAREER_PACK_SLUG,
        )
    return packs


async def load_active_packs(db: AsyncSession) -> list[MemoryTypePack]:
    """Every active pack, ordered by slug. Empty when none are, and empty on failure."""
    packs = await _active_packs_or_none(db)
    return packs if packs is not None else []


async def valid_types(db: AsyncSession) -> set[str]:
    """Union of the active packs' types; the built-in career set if unreadable."""
    packs = await _active_packs_or_none(db)
    if packs is None:
        return set(CAREER_TYPES)
    return {t for pack in packs for t in (pack.types or ())}


async def validate_memory_type(db: AsyncSession, value: str) -> PackMatch:
    """Return the pack that legalises ``value``, or raise ``ValueError``.

    Callers persist ``match.slug`` / ``match.version`` on the memory row so the
    row stays attributable to the pack revision it was written under.
    """
    packs = await _active_packs_or_none(db)
    if packs is None:
        if value in CAREER_TYPES:
            return PackMatch(
                CAREER_PACK_SLUG, CAREER_PACK_VERSION, frozenset(CAREER_TYPES)
            )
        raise _invalid(value, (CAREER_PACK_SLUG,))

    for pack in packs:
        if value in (pack.types or ()):
            return PackMatch(pack.slug, pack.version, frozenset(pack.types or ()))

    raise _invalid(value, tuple(pack.slug for pack in packs))
