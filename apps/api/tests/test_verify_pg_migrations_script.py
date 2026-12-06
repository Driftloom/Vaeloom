"""Safety guards and step sequencer for ``scripts/verify_pg_migrations.py``.

This script provisions PostgreSQL roles and runs destructive migrations against a
database URL a developer can paste from anywhere -- CI exports one, and the local
wrapper builds one. So "refuses before touching the database" is the product here,
not the sequencer: a run against the wrong database is unrecoverable, and the
failure mode this file exists to prevent is a guard that passes because it was
never exercised rather than because it held.

The module is loaded by path -- ``scripts/`` is not an importable package. This
follows ``tests/test_ranking_weights_rls.py:236-250``.
"""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys

import pytest

SAFE_URL = "postgresql://postgres:vaeloom_verify_pw@127.0.0.1:5433/vaeloom_test"
UNSAFE_URL = "postgresql://postgres:pw@127.0.0.1:5432/vaeloom_prod"
# A second disposable database, so a test can make VAELOOM_TARGET_URL disagree
# with --pg-url and observe which one actually reaches the subprocesses.
OTHER_SAFE_URL = "postgresql://postgres:vaeloom_verify_pw@127.0.0.1:5433/vaeloom_rls_proof"

# The suites hand VAELOOM_TEST_PG_URL straight to `create_async_engine`, which
# resolves a bare `postgresql://` to the sync psycopg2 dialect. Exporting the
# flag verbatim failed all fourteen with `No module named 'psycopg2'`.
OTHER_SAFE_ASYNC_URL = OTHER_SAFE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
SAFE_ASYNC_URL = SAFE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)


def _load_script():
    """Import scripts/verify_pg_migrations.py as a module so its guards can be called."""
    path = (
        pathlib.Path(__file__).resolve().parents[3] / "scripts" / "verify_pg_migrations.py"
    )
    assert path.exists(), f"verification script not found at {path}"
    spec = importlib.util.spec_from_file_location("verify_pg_migrations_under_test", path)
    module = importlib.util.module_from_spec(spec)
    # The sys.modules entry is required before exec_module, not decoration after.
    # The script declares a @dataclasses.dataclass, and dataclasses._is_type
    # resolves string annotations through sys.modules[cls.__module__]; with the
    # module unregistered that lookup is None and the decorator raises
    # AttributeError: 'NoneType' object has no attribute '__dict__'. This is the
    # documented importlib recipe, and the fix belongs here rather than in the
    # script -- dropping the dataclass would constrain what the script may
    # contain in order to accommodate a loader that was skipping a step.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _load_script()


def _repo_with_alembic(tmp_path: pathlib.Path) -> pathlib.Path:
    """A throwaway repo root whose apps/api holds an alembic.ini."""
    api = tmp_path / "apps" / "api"
    api.mkdir(parents=True)
    (api / "alembic.ini").write_text("[alembic]\n", encoding="utf-8")
    return tmp_path


def _fake_alembic(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A real program that appends to a log every time it is invoked.

    Returns ``(script_path, log_path)``. This is a ``.py`` file run through
    ``sys.executable``, not a shell or batch script: CI collects this suite on
    ``ubuntu-latest`` (``ci-backend.yml:10``), where a shebangless ``.cmd`` with
    ``0o644`` is not executable at all. One form for both platforms means the
    control below is exercised locally by the same code CI runs.
    """
    log = tmp_path / "alembic-invocations.log"
    script = tmp_path / "fake_alembic.py"
    script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        f"LOG = Path({str(log)!r})\n"
        'with LOG.open("a", encoding="utf-8") as _handle:\n'
        '    _handle.write(" ".join(sys.argv[1:]) + "\\n")\n',
        encoding="utf-8",
    )
    return script, log


def _run_fake_alembic(script: pathlib.Path, *args: str) -> None:
    """The single way the fake is ever invoked, on every platform."""
    subprocess.run([sys.executable, str(script), *args], check=True)


def _forbid_subprocess(monkeypatch, module) -> list:
    """Record -- and loudly fail on -- any subprocess spawned by the script."""
    calls: list = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        raise AssertionError(f"the script shelled out via subprocess.run({cmd!r})")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    return calls


# --------------------------------------------------------------------------
# guard_target_database
# --------------------------------------------------------------------------


def test_guard_accepts_proof_database():
    assert script.guard_target_database("vaeloom_rls_proof") is None


def test_guard_accepts_test_database():
    assert script.guard_target_database("vaeloom_test") is None


def test_guard_rejects_production_database():
    with pytest.raises(script.UnsafeTargetError) as exc:
        script.guard_target_database("vaeloom_prod")
    assert "vaeloom_prod" in str(exc.value), (
        "the refusal must name the offending database -- a developer who pastes a "
        "production URL needs to know which database was refused"
    )


def test_guard_rejects_bare_name():
    with pytest.raises(script.UnsafeTargetError) as exc:
        script.guard_target_database("postgres")
    assert "postgres" in str(exc.value)


def test_database_name_from_url_ignores_query():
    url = f"{SAFE_URL}?ssl=require&application_name=verify_pg_migrations"
    assert script.database_name_from_url(url) == "vaeloom_test"


def test_database_name_from_url_ignores_trailing_slash():
    url = f"{SAFE_URL}/?ssl=require"
    assert script.database_name_from_url(url) == "vaeloom_test"


# --------------------------------------------------------------------------
# Guard ordering: nothing runs before the target is proven safe
# --------------------------------------------------------------------------


def test_main_rejects_unsafe_database_before_touching_alembic(monkeypatch, tmp_path, capsys):
    fake_alembic, invocation_log = _fake_alembic(tmp_path)
    repo_root = _repo_with_alembic(tmp_path / "repo")
    calls = _forbid_subprocess(monkeypatch, script)

    returncode = script.main(
        [
            "--pg-url",
            UNSAFE_URL,
            "--repo-root",
            str(repo_root),
            "--alembic",
            str(fake_alembic),
        ]
    )

    assert returncode == 2
    assert calls == [], f"the guard rejected the target but still shelled out: {calls}"
    assert not invocation_log.exists(), "the fake alembic ran; the guard did not hold first"
    stderr = capsys.readouterr().err
    assert "vaeloom_prod" in stderr, f"the refusal must name the database it refused: {stderr!r}"


def test_negative_control_the_fake_alembic_would_have_recorded(tmp_path):
    """Keeps the assertion above from passing vacuously.

    ``not invocation_log.exists()`` only means "the fake was never run" if the
    fake does record being run, with the migration arguments it was handed. If
    it stopped recording, the guard test would keep passing while proving
    nothing -- which is the green-by-absence failure this suite exists to
    eliminate, so the control is itself load-bearing and is not skipped on
    platforms where it is inconvenient.
    """
    fake_alembic, invocation_log = _fake_alembic(tmp_path)
    assert not invocation_log.exists()

    _run_fake_alembic(fake_alembic, "upgrade", "head")

    assert invocation_log.exists(), (
        "the fake alembic did not record its own execution, so its absence proves "
        "nothing about the guard test"
    )
    assert "upgrade head" in invocation_log.read_text(encoding="utf-8"), (
        "the fake ran without receiving the migration arguments, so the control "
        "proves only that some process started"
    )


def test_main_rejects_a_malformed_url_with_exit_2(monkeypatch, tmp_path, capsys):
    """A typo'd URL is a refusal, not a failed verification step.

    ``urlparse`` raises ``ValueError`` on a malformed URL. Uncaught, that escapes
    ``main`` as a traceback with exit code 1 -- which this script's own contract
    defines as "a verification step failed", so the operator reads a broken
    migration chain when the real cause is a bad paste.
    """
    repo_root = _repo_with_alembic(tmp_path / "repo")
    calls = _forbid_subprocess(monkeypatch, script)

    returncode = script.main(
        ["--pg-url", "postgresql://u:p@[::1/db", "--repo-root", str(repo_root)]
    )

    assert returncode == 2, "a malformed URL is a guard rejection, not a step failure"
    assert calls == [], "the malformed URL escaped before the guard could refuse it"
    stderr = capsys.readouterr().err
    assert "Traceback" not in stderr, f"a bad paste must not produce a traceback: {stderr!r}"
    assert "--pg-url" in stderr and "VAELOOM_TEST_PG_URL" in stderr, (
        f"the operator must be told both ways to supply a URL: {stderr!r}"
    )


def test_main_returns_2_when_alembic_ini_is_missing(tmp_path, capsys):
    repo_root = tmp_path / "repo"
    (repo_root / "apps" / "api").mkdir(parents=True)

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 2
    stderr = capsys.readouterr().err
    assert "apps/api" in stderr, (
        f"a missing alembic.ini must name the required working directory: {stderr!r}"
    )


def test_resolve_alembic_cwd_missing_ini(tmp_path):
    (tmp_path / "apps" / "api").mkdir(parents=True)
    with pytest.raises(RuntimeError) as exc:
        script.resolve_alembic_cwd(tmp_path)
    assert "apps/api" in str(exc.value)


# --------------------------------------------------------------------------
# URL sourcing: CI runs the script with no arguments at all
# --------------------------------------------------------------------------


def test_parse_args_defaults_pg_url_from_the_environment(monkeypatch):
    monkeypatch.setenv("VAELOOM_TEST_PG_URL", SAFE_URL)
    assert script.parse_args([]).pg_url == SAFE_URL

    monkeypatch.setenv("VAELOOM_TEST_PG_URL", "postgresql://other/elsewhere")
    assert script.parse_args(["--pg-url", SAFE_URL]).pg_url == SAFE_URL


def test_main_without_a_url_from_either_source_exits_2_naming_both(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("VAELOOM_TEST_PG_URL", raising=False)
    repo_root = _repo_with_alembic(tmp_path / "repo")

    returncode = script.main(["--repo-root", str(repo_root)])

    assert returncode == 2
    stderr = capsys.readouterr().err
    assert "--pg-url" in stderr and "VAELOOM_TEST_PG_URL" in stderr, (
        f"the operator must be told both ways to supply a URL: {stderr!r}"
    )


# --------------------------------------------------------------------------
# The sequencer
# --------------------------------------------------------------------------


def test_every_declared_step_name_resolves_to_a_callable():
    for name in script.VERIFICATION_STEPS:
        assert callable(getattr(script, name, None)), (
            f"VERIFICATION_STEPS declares {name!r} but the module defines no callable "
            "of that name; the sequencer would skip a step rather than fail"
        )


def test_main_walks_every_declared_step_in_declared_order(monkeypatch, tmp_path):
    repo_root = _repo_with_alembic(tmp_path / "repo")
    walked: list = []
    for name in script.VERIFICATION_STEPS:
        monkeypatch.setattr(script, name, lambda n=name: walked.append(n))

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 0
    assert walked == list(script.VERIFICATION_STEPS), "a declared step was never invoked"
    assert "step_1_upgrade_head" in script.VERIFICATION_STEPS
    assert "step_8_reassert_invariants" in script.VERIFICATION_STEPS


def test_main_returns_1_and_names_the_first_failing_step(monkeypatch, tmp_path, capsys):
    repo_root = _repo_with_alembic(tmp_path / "repo")
    names = list(script.VERIFICATION_STEPS)
    failing = names[2]

    def boom():
        raise RuntimeError("alembic downgrade -1 exited 0")

    for index, name in enumerate(names):
        if name == failing:
            monkeypatch.setattr(script, name, boom)
        elif index > names.index(failing):
            monkeypatch.setattr(
                script, name, lambda n=name: pytest.fail(f"{n} ran after the failing step")
            )
        else:
            monkeypatch.setattr(script, name, lambda: None)

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 1
    stderr = capsys.readouterr().err
    assert failing in stderr, f"the failure must name the step that failed: {stderr!r}"
    assert "alembic downgrade -1 exited 0" in stderr


def test_module_constants_match_the_migration_chain():
    """These are consumed by Task 2's role preflight and by Task 4's CI job."""
    assert script.APP_ROLE == "vaeloom_app"
    assert script.APP_PASSWORD == "vaeloom_app_proof_pw"
    assert script.NONLOGIN_ROLES == ("service_role", "authenticated")


# --------------------------------------------------------------------------
# assert_downgrade_failed_as_expected
#
# This is the crux of the whole verification. 0068's downgrade re-adds
# ck_memories_type_valid, which PostgreSQL validates against every existing row,
# so a memory written under a second domain pack must make it refuse. Today CI
# rehearses that downgrade against an EMPTY memories table, where the check has
# nothing to object to and the step cannot fail.
#
# The proof only counts if the refusal is the right refusal. A downgrade that
# died because of a typo, a missing role or an unrelated permission error is
# equally non-zero, and accepting it would turn a red run into a green one -- so
# the assertion demands the constraint name AND the offending value, and an empty
# output raises rather than passing.
# --------------------------------------------------------------------------


def _expected_refusal_output() -> str:
    """What a real `alembic downgrade -1` prints when the CHECK refuses the probe row.

    Shaped from PostgreSQL's actual message, which carries the failing row in the
    DETAIL line -- that is the only place the offending value appears.
    """
    _, probe_type, check_name = script.rollback_probe_literals()
    return (
        "INFO  [alembic.runtime.migration] Running downgrade 0068 -> 0067\n"
        "FAILED: 0068_memory_type_packs.py -> 0067\n"
        "sqlalchemy.exc.DBAPIError: (asyncpg) ERROR:  check constraint "
        f'"{check_name}" of relation "memories" is violated by some row\n'
        f"DETAIL:  Failing row contains (... 'note', ..., '{probe_type}', ...).\n"
    )


def test_assert_downgrade_rejects_zero_exitcode():
    """A downgrade that SUCCEEDED proves the opposite of what this step claims.

    Reaching 0067 with the probe row intact means the restored CHECK accepted a
    type 0027 does not list, so the safety boundary is gone and the run must fail.
    """
    with pytest.raises(RuntimeError):
        script.assert_downgrade_failed_as_expected(0, _expected_refusal_output())


def test_assert_downgrade_rejects_unrelated_failure():
    """Non-zero is not enough: a permission error is a different failure entirely."""
    with pytest.raises(RuntimeError) as exc:
        script.assert_downgrade_failed_as_expected(
            1, "ERROR:  permission denied for schema public"
        )
    assert "ck_memories_type_valid" in str(exc.value), (
        "the refusal must say which expected token was missing -- otherwise the "
        "operator cannot tell a permission problem from the proof working"
    )


def test_assert_downgrade_rejects_missing_value():
    """The constraint is named but the offending value is not: not the proof."""
    _, probe_type, check_name = script.rollback_probe_literals()
    output = (
        f'ERROR:  check constraint "{check_name}" of relation "memories" '
        "is violated by some row\nDETAIL:  Failing row contains (uuid, document).\n"
    )
    assert probe_type not in output, "this control must not accidentally name the value"
    with pytest.raises(RuntimeError):
        script.assert_downgrade_failed_as_expected(1, output)


def test_assert_downgrade_rejects_missing_constraint():
    """The value is named but not the constraint: also not the proof."""
    _, probe_type, check_name = script.rollback_probe_literals()
    output = (
        "ERROR:  new row violates check constraint on relation \"memories\"\n"
        f"DETAIL:  Failing row contains (... '{probe_type}' ...).\n"
    )
    assert check_name not in output, "this control must not accidentally name the constraint"
    with pytest.raises(RuntimeError):
        script.assert_downgrade_failed_as_expected(1, output)


def test_assert_downgrade_accepts_expected_failure():
    """The one shape that passes: non-zero, naming the constraint and the value."""
    assert (
        script.assert_downgrade_failed_as_expected(1, _expected_refusal_output()) is None
    )


def test_assert_downgrade_rejects_empty_output():
    """Green by emptiness, explicitly.

    Output is captured from a subprocess, so an empty string is a real outcome (a
    crash before any flush, a redirected stream). A substring test on "" is False
    for both tokens, so the strict form raises; an `if constraint in output and
    value in output` gate written as a bare conditional, or an `all(...)` over an
    empty list of lines, would pass here and report a proof that never happened.
    """
    with pytest.raises(RuntimeError) as exc:
        script.assert_downgrade_failed_as_expected(1, "")
    message = str(exc.value)
    _, probe_type, check_name = script.rollback_probe_literals()
    assert check_name in message and probe_type in message, (
        f"an empty output must be reported as missing BOTH expected tokens: {message!r}"
    )


def test_rollback_probe_literals_are_stable():
    """The three literals are the contract between the seed, the assertion and CI.

    Tests above read them through this function rather than retyping them, so a
    rename cannot pass CI's psql assertions while breaking the Python side. This
    is the one place they are spelled out.
    """
    assert script.rollback_probe_literals() == (
        "rollback_probe",
        "job_posting",
        "ck_memories_type_valid",
    )


# --------------------------------------------------------------------------
# Step wiring: what each step actually executes
#
# alembic and pytest are recorded rather than executed (Ruling C -- `--alembic`
# may hold a non-executable path, so a test must never hand it one and expect a
# process). The database work is stubbed for the same reason; the SQL itself is
# Task 5's real run.
# --------------------------------------------------------------------------

EXPECTED_LIVE_PG_SUITES = (
    "tests/test_migration_chain_pg.py",
    "tests/test_migration_0057_pg.py",
    "tests/test_rls_live_pg.py",
    "tests/test_rls_scoped_app_role_live_pg.py",
    "tests/test_saml_tenant_lookup_live_pg.py",
    "tests/test_ranking_weights_rls.py",
)


def _live_pg_output(outcome: str = "PASSED") -> str:
    lines = [f"{path}::test_example {outcome}" for path in EXPECTED_LIVE_PG_SUITES]
    if outcome == "PASSED":
        lines.append("6 passed in 3.10s")
    else:
        lines.append("1 passed, 5 skipped in 3.10s")
    return "\n".join(lines) + "\n"


def _completed(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _record_subprocess(monkeypatch, module, results: list) -> list:
    """Record subprocess.run calls and hand back canned results in order."""
    calls: list = []
    queue = list(results)

    def fake_run(cmd, *args, **kwargs):
        calls.append({"cmd": list(cmd), "kwargs": kwargs})
        if not queue:
            raise AssertionError(f"unexpected extra subprocess call: {cmd!r}")
        return queue.pop(0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    return calls


def _stub_database_work(monkeypatch, module) -> list:
    """Replace the three database-touching helpers, recording what they were given."""
    calls: list = []
    monkeypatch.setattr(
        module, "ensure_roles", lambda pg_url: calls.append(("ensure_roles", pg_url))
    )
    monkeypatch.setattr(
        module, "seed_rollback_probe", lambda pg_url: calls.append(("seed", pg_url))
    )
    monkeypatch.setattr(
        module, "_remove_rollback_probe", lambda pg_url: calls.append(("remove", pg_url))
    )
    # Step 1 now reads the applied head back out of the database and compares it
    # with the head the local migration graph resolves to. The walk tests stage a
    # stub alembic.ini with no real version scripts, so both sides are stubbed
    # here; head resolution itself is pinned against the real repo graph by
    # test_alembic_head_revision_reads_the_real_repo_graph.
    monkeypatch.setattr(module, "_alembic_head_revision", lambda cwd: "0068_head")
    monkeypatch.setattr(module, "_recorded_alembic_head", lambda url: "0068_head")
    # Step 4 checks the rollback target against the real migration graph before
    # it runs, so a CHECK that moved to another revision cannot silently stop
    # the proof. The walk tests stage a stub alembic.ini with no real version
    # scripts, so that check is stubbed here for the same reason; the real graph
    # is pinned by test_the_rollback_boundary_is_checked_against_the_real_graph.
    monkeypatch.setattr(module, "_assert_rollback_probe_boundary", lambda cwd: None)
    return calls


def _stub_run_env(monkeypatch):
    """Ignore a developer's exported VAELOOM_TARGET_URL so the walk is deterministic."""
    monkeypatch.delenv(script.TARGET_URL_ENV_VAR, raising=False)
    monkeypatch.delenv("VAELOOM_TEST_PG_URL", raising=False)


def _passing_run_results() -> list:
    """Subprocess results for a run where the probe behaves exactly as designed."""
    return [
        _completed(0),                                # step 1: alembic upgrade head
        _completed(0, stdout=_live_pg_output()),      # step 2: live-PG suite
        _completed(1, stdout=_expected_refusal_output()),  # step 4: downgrade must fail
        _completed(0),                                # step 6: downgrade must succeed
        _completed(0),                                # step 7: alembic upgrade head
        _completed(0, stdout=_live_pg_output()),      # step 8: live-PG suite again
    ]


def test_role_preflight_is_the_first_declared_step():
    """The migrations GRANT to, and CREATE POLICY for, roles that must already exist."""
    assert script.VERIFICATION_STEPS[0] == "step_0_ensure_roles", (
        "ensure_roles must be walked before step 1, or `upgrade head` fails on the "
        "first GRANT to a role that does not exist yet"
    )
    assert len(script.VERIFICATION_STEPS) == 9, (
        "eight numbered checks plus the role preflight; a shorter tuple means a "
        "declared verification was dropped"
    )
    assert script.VERIFICATION_STEPS[1:] == (
        "step_1_upgrade_head",
        "step_2_run_live_pg_suite",
        "step_3_seed_rollback_probe",
        "step_4_downgrade_must_fail",
        "step_5_assert_downgrade_failure_shape",
        "step_6_remove_probe_and_downgrade",
        "step_7_upgrade_head_again",
        "step_8_reassert_invariants",
    ), "the canonical step names are ratified; they are not ours to renumber"


def test_main_drives_every_step_in_order_with_stubbed_effects(monkeypatch, tmp_path):
    """One full pass over the sequencer, pinning what each step actually executes.

    This is where the argv is checked rather than assumed: the working directory
    must be apps/api (alembic.ini only resolves there), the live suite must be
    invoked through the caller's own interpreter under `-v`, and the two
    downgrades must bracket the refusal.

    The alembic argv is spelled out as the resolved project executable rather
    than the bare name ``alembic``. That is a deliberate change to this
    expectation, not a loosening of it: the bare name was a PATH lookup, and
    PATH is ambient -- it could resolve to another interpreter's alembic, or to
    a shim whose Python had been uninstalled, and the chain then failed with a
    bare "exited 1" that read like a broken migration. The command must name
    the alembic this project actually owns.
    """
    _stub_run_env(monkeypatch)
    repo_root = _repo_with_alembic(tmp_path / "repo")
    api_dir = repo_root / "apps" / "api"
    db_calls = _stub_database_work(monkeypatch, script)
    calls = _record_subprocess(monkeypatch, script, _passing_run_results())

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 0, "a correctly staged run must pass every step"
    assert db_calls == [("ensure_roles", SAFE_URL), ("seed", SAFE_URL), ("remove", SAFE_URL)], (
        f"the role preflight, the seed and the teardown are each called once, in "
        f"that order: {db_calls!r}"
    )
    alembic_cmd = [
        script._resolve_alembic_executable(repo_root),
        *(),
    ]
    target = script.ROLLBACK_PROBE_TARGET_REVISION
    assert [call["cmd"] for call in calls] == [
        [*alembic_cmd, "upgrade", "head"],
        [sys.executable, "-m", "pytest", *EXPECTED_LIVE_PG_SUITES, "-v", "-o", "addopts="],
        [*alembic_cmd, "downgrade", target],
        [*alembic_cmd, "downgrade", target],
        [*alembic_cmd, "upgrade", "head"],
        [sys.executable, "-m", "pytest", *EXPECTED_LIVE_PG_SUITES, "-v", "-o", "addopts="],
    ], f"the executed commands drifted: {[call['cmd'] for call in calls]!r}"
    assert calls[0]["cmd"][0] != "alembic", (
        "the alembic command must name the project executable, not a PATH lookup"
    )
    assert all(
        "-2" not in call["cmd"] for call in calls
    ), "the rollback target must be a named revision, not a count of revisions"
    for call in calls:
        assert call["kwargs"]["cwd"] == api_dir, (
            f"alembic/pytest must run from {api_dir}, not {call['kwargs']['cwd']}"
        )
        assert call["kwargs"]["capture_output"] is True
        assert call["kwargs"]["text"] is True
    pytest_env = calls[1]["kwargs"]["env"]
    assert pytest_env["VAELOOM_TEST_PG_URL"] == SAFE_ASYNC_URL, (
        "without this the live-PG suites skip themselves and the run proves nothing"
    )


def test_main_fails_when_the_live_pg_suite_skips(monkeypatch, tmp_path, capsys):
    """A skip is not a pass: pytest exits 0 for an all-skipped run (Ruling D)."""
    _stub_run_env(monkeypatch)
    repo_root = _repo_with_alembic(tmp_path / "repo")
    _stub_database_work(monkeypatch, script)
    results = _passing_run_results()
    results[1] = _completed(0, stdout=_live_pg_output("SKIPPED"))
    _record_subprocess(monkeypatch, script, results)

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 1
    skipped_line = f"{EXPECTED_LIVE_PG_SUITES[0]}::test_example SKIPPED"
    stderr = capsys.readouterr().err
    assert "step_2_run_live_pg_suite" in stderr, (
        f"the failure must name the step that rejected the suite: {stderr!r}"
    )
    assert skipped_line in stderr, (
        f"the operator must be shown WHICH tests skipped, not just that some did: {stderr!r}"
    )


def test_main_fails_at_step_5_when_the_downgrade_refused_for_another_reason(
    monkeypatch, tmp_path, capsys
):
    """The refusal has to be the constraint's, or a typo reads as a passing proof."""
    _stub_run_env(monkeypatch)
    repo_root = _repo_with_alembic(tmp_path / "repo")
    _stub_database_work(monkeypatch, script)
    results = _passing_run_results()
    results[2] = _completed(1, stdout="ERROR:  permission denied for schema public")
    _record_subprocess(monkeypatch, script, results)

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 1
    stderr = capsys.readouterr().err
    assert "step_5_assert_downgrade_failure_shape" in stderr, (
        f"the operator must be told which step rejected the downgrade: {stderr!r}"
    )


def test_main_fails_at_step_6_when_the_second_downgrade_also_fails(
    monkeypatch, tmp_path, capsys
):
    """Removing the probe and then failing to roll back is a failure, not a retry."""
    _stub_run_env(monkeypatch)
    repo_root = _repo_with_alembic(tmp_path / "repo")
    _stub_database_work(monkeypatch, script)
    results = _passing_run_results()
    results[3] = _completed(1, stdout="ERROR:  relation \"memory_taxonomy_ledger\" does not exist")
    _record_subprocess(monkeypatch, script, results)

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 1
    stderr = capsys.readouterr().err
    assert "step_6_remove_probe_and_downgrade" in stderr, (
        f"the teardown's own downgrade failure must be surfaced: {stderr!r}"
    )


def _record_statements(monkeypatch, module) -> list:
    """Capture the SQL each database helper hands to _execute, without running it.

    Returns one ``{"target": ..., "statements": [...]}`` record per call. The
    stand-in row counts are one per statement, which is what both callers expect:
    the seed ignores the return, and the teardown unpacks the last two.
    """
    calls: list = []

    def fake_execute(target_url, statements):
        calls.append({"target": target_url, "statements": list(statements)})
        return [1] * len(statements)

    monkeypatch.setattr(module, "_execute", fake_execute)
    return calls


def _rls_scope_statements(statements) -> list:
    """The `set_config` statements in a statement list, in order."""
    return [(sql, params) for sql, params in statements if "set_config" in sql]


def test_seed_and_teardown_delete_under_the_same_rls_scope(monkeypatch):
    """A teardown that cannot see the probe's rows blames the probe for it.

    At head `memories` carries only the workspace-scoped `p_memories_workspace`
    (`0014_memories_rls_workspace_only.py:35-38`) -- no `USING (true)` service
    policy exists for it, though `memory_type_packs` has one (0068:176-177). So a
    teardown that deletes without setting `app.workspace_id` matches zero rows
    under any non-superuser connecting role, and then raises "the probe was never
    seeded" -- a false red whose diagnosis points at the seed instead of itself.
    """
    calls = _record_statements(monkeypatch, script)
    _stub_run_env(monkeypatch)

    script.seed_rollback_probe(SAFE_URL)
    seed_scope = _rls_scope_statements(calls.pop()["statements"])

    script._remove_rollback_probe(SAFE_URL)
    teardown_scope = _rls_scope_statements(calls.pop()["statements"])

    assert seed_scope, "the seed must set the RLS scope before it writes"
    assert teardown_scope, (
        "the teardown must set the RLS scope before it deletes, for the same "
        "reason the seed sets it"
    )
    assert [sql for sql, _ in seed_scope] == [
        "SELECT set_config('app.user_id', :user_id, true)",
        "SELECT set_config('app.workspace_id', :workspace_id, true)",
    ], "the scope statements are the contract; pinning the SQL keeps a rename visible"
    assert teardown_scope == seed_scope, (
        "the teardown must delete under the scope the seed wrote under -- the same "
        f"statements and the same values, got {teardown_scope!r} vs {seed_scope!r}"
    )


def test_probe_scope_names_the_probe_workspace_and_is_derived_from_the_target(monkeypatch):
    """Equal is not enough: the scope has to be the probe's own workspace.

    If the teardown set some other UUID the two halves would still agree with each
    other and the DELETE would still match nothing. Deriving both from the target
    database name is what makes the agreement mean something, so it is asserted
    rather than assumed.
    """
    calls = _record_statements(monkeypatch, script)
    _stub_run_env(monkeypatch)
    probe_ids = script._ProbeIds.for_target(SAFE_URL)

    script.seed_rollback_probe(SAFE_URL)
    _, workspace_statement = _rls_scope_statements(calls.pop()["statements"])[1]

    assert workspace_statement == {"workspace_id": str(probe_ids.workspace_id)}, (
        "the seed must scope to the probe's own workspace"
    )
    assert probe_ids == script._ProbeIds.for_target(SAFE_URL), (
        "the identifiers must be derived, not drawn at random: the teardown "
        "recomputes them and a random id it cannot reproduce strands it"
    )
    assert script._ProbeIds.for_target(OTHER_SAFE_URL) != probe_ids, (
        "two disposable targets must not share a probe identity"
    )


def test_live_pg_suite_runs_against_the_effective_target_not_the_flag(monkeypatch, tmp_path):
    """The suites must be pointed at the database alembic actually migrated.

    Alembic (inheriting the ambient environment), `ensure_roles`, the seed and the
    teardown all resolve through `_effective_target_url`, so an exported
    `VAELOOM_TARGET_URL` moves all four. Exporting the raw `--pg-url` flag to the
    pytest child instead would leave steps 2 and 8 certifying a second database --
    possibly empty or unmigrated -- and reporting green.
    """
    monkeypatch.delenv("VAELOOM_TEST_PG_URL", raising=False)
    monkeypatch.setenv(script.TARGET_URL_ENV_VAR, OTHER_SAFE_URL)
    repo_root = _repo_with_alembic(tmp_path / "repo")
    _stub_database_work(monkeypatch, script)
    calls = _record_subprocess(monkeypatch, script, _passing_run_results())

    returncode = script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)])

    assert returncode == 0
    pytest_environments = [
        call["kwargs"]["env"] for call in calls if call["cmd"][1:3] == ["-m", "pytest"]
    ]
    assert len(pytest_environments) == 2, (
        f"both live-PG runs (steps 2 and 8) must be checked, saw {len(pytest_environments)}"
    )
    for environment in pytest_environments:
        assert environment[script.PG_URL_ENV_VAR] == OTHER_SAFE_ASYNC_URL, (
            "the suites must follow VAELOOM_TARGET_URL, the database every other "
            "consumer acts on, not the --pg-url flag"
        )


def test_main_clears_the_run_context_so_a_second_run_inherits_nothing(
    monkeypatch, tmp_path
):
    """A finished run must leave nothing a later run can mistake for its own evidence.

    ``step_5`` reads the downgrade result ``step_4`` recorded on the shared
    context. If ``main`` left that context populated, a second ``main()`` in the
    same interpreter could reach step 5 holding the *previous* run's recorded
    refusal -- and report a proof it never performed. So both a passing run and
    a failing one must clear it, and a step reached outside a run must say so
    rather than judge stale output.
    """
    _stub_run_env(monkeypatch)
    repo_root = _repo_with_alembic(tmp_path / "repo")
    _stub_database_work(monkeypatch, script)
    _record_subprocess(monkeypatch, script, _passing_run_results())

    assert script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)]) == 0
    assert script._CONTEXT is None, "a successful run left its context populated"

    # A second run that dies at the preflight never reaches step 4, so it cannot
    # have recorded a downgrade result of its own.
    def boom():
        raise RuntimeError("refused at the role preflight")

    monkeypatch.setattr(script, "step_0_ensure_roles", boom)
    assert script.main(["--pg-url", SAFE_URL, "--repo-root", str(repo_root)]) == 1
    assert script._CONTEXT is None, "a failed run left its context populated"

    with pytest.raises(RuntimeError, match="no verification run is in progress"):
        script.step_5_assert_downgrade_failure_shape()


def test_role_bootstrap_repairs_a_preexisting_nologin_app_role():
    """CI creates vaeloom_app as NOLOGIN; a skip-if-exists guard strands it there.

    `tests/test_rls_live_pg.py` then declines to create it, the role can never log
    in, and `test_pg_live_password_login_succeeds_as_vaeloom_app` is unreachable --
    which is why that file was never added to CI. The ELSE branch is the fix, so
    it is asserted here rather than left to the first real run.
    """
    sql = script._role_bootstrap_sql(script.APP_ROLE, login=True)
    assert f"CREATE ROLE {script.APP_ROLE} LOGIN" in sql
    assert f"ALTER ROLE {script.APP_ROLE} LOGIN PASSWORD" in sql, (
        "an existing role must be ALTERed, not left as whatever CI made it"
    )
    assert script.APP_PASSWORD in sql
    assert "IF NOT EXISTS (SELECT FROM pg_roles" in sql
    assert sql.index("CREATE ROLE") < sql.index("ELSE") < sql.index("ALTER ROLE")

    nonlogin = script._role_bootstrap_sql("service_role", login=False)
    assert f"CREATE ROLE service_role NOLOGIN" in nonlogin
    assert f"ALTER ROLE service_role NOLOGIN" in nonlogin


# ---------------------------------------------------------------------------
# The misdirection guard.
#
# On the first real run, `alembic upgrade head` exited 0 having migrated a remote
# Supabase project named in apps/api/.env, while the guarded container sat empty.
# alembic resolves its own target from the environment; nothing told it otherwise.
# These tests pin the two things that make that impossible to repeat silently.
# ---------------------------------------------------------------------------


def test_alembic_environment_pins_the_guarded_target(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://someone:else@remote.example/db")
    monkeypatch.setenv("DATABASE__URL", "postgresql://someone:else@remote.example/db")
    monkeypatch.delenv(script.TARGET_URL_ENV_VAR, raising=False)

    context = script._RunContext(pg_url=SAFE_URL, alembic_cwd=pathlib.Path("x"), alembic="alembic")
    env = script._alembic_environment(context)

    assert env[script.TARGET_URL_ENV_VAR] == SAFE_URL, (
        "alembic must be pointed explicitly at the database the guards approved"
    )


@pytest.mark.parametrize("name", ["DATABASE_URL", "DATABASE__URL", "DATABASE_MIGRATION__URL"])
def test_alembic_environment_drops_ambient_database_urls(monkeypatch, name):
    # These are read by apps/api/alembic/env.py ahead of alembic.ini, and are
    # populated from the checked-out .env. Inheriting them means migrations can
    # land on a shared instance while this process believes it is disposable.
    monkeypatch.setenv(name, "postgresql://someone:else@remote.example/db")
    monkeypatch.delenv(script.TARGET_URL_ENV_VAR, raising=False)

    context = script._RunContext(pg_url=SAFE_URL, alembic_cwd=pathlib.Path("x"), alembic="alembic")
    assert name not in script._alembic_environment(context)


def test_alembic_is_never_run_without_an_explicit_environment(monkeypatch):
    _stub_run_env(monkeypatch)
    seen = {}

    def fake_run(command, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(script.subprocess, "run", fake_run)
    context = script._RunContext(pg_url=SAFE_URL, alembic_cwd=pathlib.Path("x"), alembic="alembic")
    script._alembic(context, "upgrade", "head")

    assert "env" in seen, "`alembic` must never inherit the ambient environment"
    assert seen["env"][script.TARGET_URL_ENV_VAR] == SAFE_URL


def _context_for(safe_url: str = SAFE_URL) -> "script._RunContext":
    """A run context wired into the module, as `main` would leave it.

    ``alembic_cwd`` is absolute: step 4 now checks the rollback target against
    the real migration graph before it runs, and a relative path would resolve
    against whatever directory the test happened to be invoked from.
    """
    context = script._RunContext(
        pg_url=safe_url,
        alembic_cwd=pathlib.Path(__file__).resolve().parents[1],
        alembic="alembic",
    )
    script._CONTEXT = context
    return context


def test_step_1_rejects_a_database_that_is_not_at_the_expected_head(monkeypatch):
    # The regression this pins: alembic exits 0 having migrated somewhere else,
    # so the container under test still has no tables. Exit code alone missed it.
    _stub_run_env(monkeypatch)
    monkeypatch.setattr(script, "_alembic", lambda context, *args: None)
    monkeypatch.setattr(script, "_alembic_head_revision", lambda cwd: "0068_memory_type_packs")
    monkeypatch.setattr(script, "_recorded_alembic_head", lambda url: "0063_some_older_revision")
    _context_for()

    with pytest.raises(RuntimeError, match="reported success but the target database"):
        script.step_1_upgrade_head()


def test_step_1_accepts_a_database_at_the_expected_head(monkeypatch):
    _stub_run_env(monkeypatch)
    monkeypatch.setattr(script, "_alembic", lambda context, *args: None)
    monkeypatch.setattr(script, "_alembic_head_revision", lambda cwd: "0068_memory_type_packs")
    monkeypatch.setattr(script, "_recorded_alembic_head", lambda url: "0068_memory_type_packs")
    _context_for()

    script.step_1_upgrade_head()  # must not raise


def test_alembic_head_revision_rejects_a_branching_migration_graph(monkeypatch):
    # `upgrade head` is ambiguous with two heads, so "applied the whole chain"
    # would be an unverifiable claim.
    from alembic.script import ScriptDirectory

    api_dir = pathlib.Path(__file__).resolve().parents[1]
    monkeypatch.setattr(ScriptDirectory, "get_heads", lambda self: ["0067_a", "0068_b"])
    with pytest.raises(RuntimeError, match="exactly one migration head"):
        script._alembic_head_revision(api_dir)


def test_alembic_head_revision_reads_the_real_repo_graph():
    # Not a stub: the repo's actual migration graph must resolve to one head,
    # or step 1 could never pass. Cheap, and it fails loudly on a bad merge.
    api_dir = pathlib.Path(__file__).resolve().parents[1]
    head = script._alembic_head_revision(api_dir)
    assert head, "the repository's migration graph must resolve to a head"
    versions = sorted((api_dir / "alembic" / "versions").glob("*.py"))
    assert head.startswith(str(max(int(v.name[:4]) for v in versions)).zfill(4)), (
        f"alembic head {head} does not match the highest-numbered migration file"
    )


def test_every_subprocess_call_in_the_script_passes_an_explicit_env():
    # Structural, not behavioural: this is the bug that bit three times. A review
    # found the pytest child inheriting .env; then `upgrade head` did; then
    # `downgrade -1` -- the one command here that destroys schema -- still did,
    # because it bypassed the raising wrapper. A new call site that forgets `env`
    # would put a developer's or a hosted project's database back in reach.
    import ast

    source = pathlib.Path(script.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    offenders = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "run" or not isinstance(node.func.value, ast.Attribute):
            continue
        if node.func.value.attr != "subprocess":
            continue
        keywords = {kw.arg for kw in node.keywords}
        if "env" not in keywords:
            offenders.append(node.lineno)

    assert not offenders, (
        f"subprocess.run at line(s) {offenders} does not pass an explicit env; "
        "every database-touching child must be pointed deliberately"
    )


def test_alembic_has_a_single_invocation_path():
    # `_alembic` is the raising wrapper and `_alembic_run` the primitive. Nothing
    # else may build an alembic command, or the env guarantee fragments again.
    import ast

    source = pathlib.Path(script.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    builders = []
    for node in ast.walk(tree):
        # `[context.alembic, *arguments]` -- a list literal whose head reads
        # `.alembic`. Anything else that builds an alembic argv is a second site.
        if (
            isinstance(node, ast.List)
            and node.elts
            and isinstance(node.elts[0], ast.Attribute)
            and node.elts[0].attr == "alembic"
        ):
            builders.append(node.lineno)

    assert len(builders) == 1, (
        f"alembic command built at lines {builders}; there must be exactly one "
        f"construction site (expected only inside _alembic_run)"
    )


# --------------------------------------------------------------------------
# Which alembic gets invoked
#
# The bare name `alembic` resolves through PATH, and PATH is ambient. CI is
# safe only because `uv run` puts the project venv first; the local
# PowerShell wrapper invokes the venv's python directly and therefore
# inherits whatever PATH the shell had. On a machine where PATH held another
# interpreter's alembic -- or a shim whose Python had been uninstalled -- the
# chain failed with a bare "exited 1" that read like a broken migration.
#
# So the executable must come from an environment the script controls, and
# the absence of one must be an actionable error rather than a silent
# fallback to something that might be the wrong interpreter.
# --------------------------------------------------------------------------


def test_alembic_is_resolved_from_the_running_interpreter(monkeypatch, tmp_path):
    """The interpreter's own directory wins, and PATH is never consulted."""
    interpreter_dir = tmp_path / "venv" / "Scripts"
    interpreter_dir.mkdir(parents=True)
    alembic = interpreter_dir / "alembic.exe"
    alembic.write_text("", encoding="utf-8")

    # A venv alembic exists too, but the running interpreter's own must win.
    project_venv = tmp_path / "repo" / "apps" / "api" / ".venv" / "Scripts"
    project_venv.mkdir(parents=True)
    (project_venv / "alembic.exe").write_text("", encoding="utf-8")

    monkeypatch.setattr(script.sys, "executable", str(interpreter_dir / "python.exe"))

    resolved = script._resolve_alembic_executable(tmp_path / "repo")
    assert resolved == str(alembic)


def test_alembic_falls_back_to_the_project_venv(monkeypatch, tmp_path):
    """Run from outside the venv, the project venv on disk is used."""
    interpreter_dir = tmp_path / "elsewhere"
    interpreter_dir.mkdir(parents=True)

    project_venv = tmp_path / "repo" / "apps" / "api" / ".venv" / "Scripts"
    project_venv.mkdir(parents=True)
    alembic = project_venv / "alembic.exe"
    alembic.write_text("", encoding="utf-8")

    monkeypatch.setattr(script.sys, "executable", str(interpreter_dir / "python.exe"))

    resolved = script._resolve_alembic_executable(tmp_path / "repo")
    assert resolved == str(alembic)


def test_alembic_resolution_refuses_to_fall_back_to_path(monkeypatch, tmp_path):
    """No alembic anywhere: an actionable error, not a silent PATH lookup."""
    interpreter_dir = tmp_path / "elsewhere"
    interpreter_dir.mkdir(parents=True)
    monkeypatch.setattr(script.sys, "executable", str(interpreter_dir / "python.exe"))

    with pytest.raises(RuntimeError, match="uv sync --project apps/api"):
        script._resolve_alembic_executable(tmp_path / "repo")


def test_the_default_alembic_is_never_a_bare_path_lookup(monkeypatch, tmp_path):
    """``--alembic`` left unset must not resolve to the ambient PATH name."""
    args = script.parse_args(["--pg-url", SAFE_URL, "--repo-root", str(tmp_path)])
    assert args.alembic is None, (
        "the default must be 'resolve from the project environment', not the "
        "bare name 'alembic', which is a PATH lookup"
    )


def test_an_explicit_alembic_flag_is_still_honoured(monkeypatch, tmp_path):
    """The override keeps working -- the test suite depends on it."""
    repo_root = _repo_with_alembic(tmp_path / "repo")
    fake = tmp_path / "fake_alembic.py"
    fake.write_text("", encoding="utf-8")

    args = script.parse_args(
        ["--pg-url", SAFE_URL, "--repo-root", str(repo_root), "--alembic", str(fake)]
    )
    assert args.alembic == str(fake)


def test_step_4_downgrade_uses_the_guarded_invocation_path(monkeypatch):
    # Step 4 is the destructive one and it cannot use the raising wrapper, so it
    # is exactly where an unguarded subprocess would creep back in.
    _stub_run_env(monkeypatch)
    seen = {}

    def fake_run(context, *arguments):
        seen["arguments"] = arguments
        return subprocess.CompletedProcess(["alembic"], 1, "out", "err")

    monkeypatch.setattr(script, "_alembic_run", fake_run)
    _context_for()
    script.step_4_downgrade_must_fail()

    # A named revision, not a count. `-2` reached the constraint boundary only
    # while the head was 0070; every migration added since moved the proof two
    # revisions short, and the downgrade then exited 0 with the probe row intact.
    assert seen["arguments"] == ("downgrade", script.ROLLBACK_PROBE_TARGET_REVISION)


def test_the_rollback_target_is_a_named_revision_not_a_count():
    """The count form is exactly what silently stopped testing anything."""
    assert not script.ROLLBACK_PROBE_TARGET_REVISION.startswith("-")
    assert script.ROLLBACK_PROBE_TARGET_REVISION in {
        "0068",
        "0069",
    }, (
        "the target names the revision the proof must reach; if the constraint "
        "moves, update it deliberately rather than letting the count drift"
    )


def test_the_rollback_boundary_is_checked_against_the_real_graph():
    """The named target must still sit below the revision that restores a CHECK."""
    api_dir = pathlib.Path(__file__).resolve().parents[1]
    # Raises if the graph drifted away from the assumption.
    script._assert_rollback_probe_boundary(api_dir)


def test_the_boundary_check_rejects_a_target_that_restores_nothing(monkeypatch):
    """A target with no constraint-restoring successor is a broken proof.

    Without this, a future edit that moved the CHECK to another revision would
    leave the named target pointing at a boundary that restores no frozen
    vocabulary -- and the downgrade would succeed for the wrong reason, which
    is the failure this whole harness exists to catch.
    """
    api_dir = pathlib.Path(__file__).resolve().parents[1]
    monkeypatch.setattr(script, "ROLLBACK_PROBE_TARGET_REVISION", "0001")

    with pytest.raises(RuntimeError, match="no longer mentions any of"):
        script._assert_rollback_probe_boundary(api_dir)


def test_alembic_run_aborts_if_connecting_to_remote_host(monkeypatch):
    _stub_run_env(monkeypatch)
    context = script._RunContext(pg_url=SAFE_URL, alembic_cwd=pathlib.Path("x"), alembic="alembic")

    def fake_subprocess_run(command, **kwargs):
        output = (
            "ALEMBIC CONNECTING TO: postgresql+asyncpg://postgres:pw@mock-remote-db.pooler.supabase.com:6543/postgres?ssl=require\n"
        )
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

    monkeypatch.setattr(script.subprocess, "run", fake_subprocess_run)
    with pytest.raises(RuntimeError, match="Alembic connected to non-local host"):
        script._alembic_run(context, "upgrade", "head")


def test_alembic_run_aborts_if_connecting_to_unsafe_database(monkeypatch):
    _stub_run_env(monkeypatch)
    context = script._RunContext(pg_url=SAFE_URL, alembic_cwd=pathlib.Path("x"), alembic="alembic")

    def fake_subprocess_run(command, **kwargs):
        output = "ALEMBIC CONNECTING TO: postgresql://postgres:pw@127.0.0.1:5433/vaeloom_prod\n"
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

    monkeypatch.setattr(script.subprocess, "run", fake_subprocess_run)
    with pytest.raises(RuntimeError, match="Alembic connected to unsafe database"):
        script._alembic_run(context, "upgrade", "head")


def test_alembic_env_verification_mode_refuses_remote_host(monkeypatch):
    import importlib.util

    env_path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("alembic_env_test", env_path)
    alembic_env = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = alembic_env
    spec.loader.exec_module(alembic_env)

    monkeypatch.setenv("VAELOOM_VERIFY_ACTIVE", "1")
    monkeypatch.setenv(
        "VAELOOM_TARGET_URL",
        "postgresql://postgres:pw@mock-remote-db.pooler.supabase.com:6543/postgres?ssl=require",
    )
    with pytest.raises(RuntimeError, match="REFUSED BY ALEMBIC"):
        alembic_env.get_database_url()


def test_alembic_env_blocks_remote_ddl_without_allow_flag(monkeypatch):
    import importlib.util

    env_path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("alembic_env_test_block", env_path)
    alembic_env = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = alembic_env
    spec.loader.exec_module(alembic_env)

    monkeypatch.delenv("VAELOOM_VERIFY_ACTIVE", raising=False)
    monkeypatch.delenv("ALLOW_REMOTE_DDL", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv(
        "VAELOOM_TARGET_URL",
        "postgresql://postgres:pw@mock-remote-db.pooler.supabase.com:6543/postgres?ssl=require",
    )
    with pytest.raises(RuntimeError, match="REFUSED BY ALEMBIC: Target database URL points to remote host"):
        alembic_env.get_database_url()


def test_alembic_env_permits_remote_ddl_with_allow_flag(monkeypatch):
    import importlib.util

    env_path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("alembic_env_test_allow", env_path)
    alembic_env = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = alembic_env
    spec.loader.exec_module(alembic_env)

    monkeypatch.delenv("VAELOOM_VERIFY_ACTIVE", raising=False)
    monkeypatch.setenv("ALLOW_REMOTE_DDL", "1")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv(
        "VAELOOM_TARGET_URL",
        "postgresql://postgres:pw@mock-remote-db.pooler.supabase.com:6543/postgres?ssl=require",
    )
    url = alembic_env.get_database_url()
    assert "mock-remote-db.pooler.supabase.com" in url


def test_alembic_env_permits_remote_ddl_in_ci(monkeypatch):
    import importlib.util

    env_path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("alembic_env_test_ci", env_path)
    alembic_env = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = alembic_env
    spec.loader.exec_module(alembic_env)

    monkeypatch.delenv("VAELOOM_VERIFY_ACTIVE", raising=False)
    monkeypatch.delenv("ALLOW_REMOTE_DDL", raising=False)
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv(
        "VAELOOM_TARGET_URL",
        "postgresql://postgres:pw@mock-remote-db.pooler.supabase.com:6543/postgres?ssl=require",
    )
    url = alembic_env.get_database_url()
    assert "mock-remote-db.pooler.supabase.com" in url


