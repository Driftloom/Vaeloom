"""Guard: the logging middleware the app runs is the one the tests exercise.

`apps/api/src/api/infrastructure/log.py` was a byte-for-byte twin of
`infrastructure/logging.py`. Production wired the second one (`main.py`), while
`apps/api/tests/test_logging.py` imported the first — so the whole logging
suite passed against middleware the app never ran, and the duplication stayed
invisible.

These assertions fail if the twin comes back, or if a future refactor wires a
third module while the tests keep exercising the old one.
"""

from __future__ import annotations

import ast
import importlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from api.infrastructure.logging import (
    CorrelationIDMiddleware as WiredCorrelationIDMiddleware,
)
from api.infrastructure.logging import (
    RequestLoggingMiddleware as WiredRequestLoggingMiddleware,
)

# apps/api/tests/test_logging_wiring.py -> parents[3] is the repo root
# (parents[0]=tests, parents[1]=api, parents[2]=apps, parents[3]=repo root).
REPO_ROOT = Path(__file__).resolve().parents[3]
API_SRC = REPO_ROOT / "apps" / "api" / "src" / "api"
INFRASTRUCTURE = API_SRC / "infrastructure"


class TestTheTwinIsGone:
    def test_the_duplicate_module_no_longer_exists(self):
        # The file itself is the defect: a second definition of the same two
        # middleware classes. Deleting it is the fix; this asserts the deletion.
        assert not (INFRASTRUCTURE / "log.py").exists(), (
            "apps/api/src/api/infrastructure/log.py is a duplicate of "
            "infrastructure/logging.py — delete it, do not wire it."
        )

    def test_the_duplicate_module_cannot_be_imported(self):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("api.infrastructure.log")


class TestTheAppRunsTheModuleTheTestsExercise:
    def test_main_wires_the_wired_middleware_classes(self):
        # Identity, not equality: `api.main` must register the exact class the
        # test suite imports. A copy with identical bodies still fails this.
        from api import main

        assert main.CorrelationIDMiddleware is WiredCorrelationIDMiddleware
        assert main.RequestLoggingMiddleware is WiredRequestLoggingMiddleware

    def test_main_does_not_import_the_infrastructure_log_module(self):
        source = (API_SRC / "main.py").read_text(encoding="utf-8")
        # `infrastructure.logging` is fine; `infrastructure.log` is not.
        assert "from .infrastructure.log import" not in source
        assert "from .infrastructure.logging import" in source


class TestTheImportOrderDoesNotMatter:
    """The original defect only showed up under one import order.

    `api.logging` and `api.infrastructure.logging` imported each other, and the
    shim's `except Exception: pass` swallowed the resulting ImportError. So
    `from api.logging import StructuredJsonFormatter` worked or failed depending
    on which module happened to be imported first — in-process, that depends on
    pytest's collection order. These tests run a fresh interpreter with a
    pinned import order so the result is deterministic.
    """

    @staticmethod
    def _run(code: str) -> subprocess.CompletedProcess[str]:
        # Point the child interpreter at the exact `src` root this process
        # imported `api` from, so the check exercises the code under test even
        # when the package is also installed into the venv.
        import api

        src_root = Path(api.__file__).resolve().parents[1]
        env = dict(os.environ)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{src_root}{os.pathsep}{existing}" if existing else str(src_root)
        )
        return subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
            env=env,
        )

    def test_canonical_module_imported_first_does_not_break_the_legacy_path(self):
        proc = self._run(
            "import api.infrastructure.logging as canonical; "
            "import api.logging as legacy; "
            "assert legacy.StructuredJsonFormatter is canonical.StructuredJsonFormatter; "
            "assert legacy.PrettyFormatter is canonical.PrettyFormatter; "
            "assert legacy.correlation_id_var is canonical.correlation_id_var; "
            "assert legacy.tenant_id_var is canonical.tenant_id_var; "
            "assert legacy.user_id_var is canonical.user_id_var; "
            "assert legacy._redact is canonical._redact"
        )
        assert proc.returncode == 0, (
            "importing api.infrastructure.logging before api.logging must not break "
            f"the legacy path.\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
        )

    def test_legacy_module_imported_first_does_not_break_the_canonical_path(self):
        proc = self._run(
            "import api.logging as legacy; "
            "import api.infrastructure.logging as canonical; "
            "assert legacy.StructuredJsonFormatter is canonical.StructuredJsonFormatter; "
            "assert legacy._redact is canonical._redact"
        )
        assert proc.returncode == 0, (
            "importing api.logging before api.infrastructure.logging must not break "
            f"the canonical path.\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
        )

    def test_a_broken_legacy_import_is_not_swallowed(self):
        # The shim used to wrap its import in `except Exception: pass`, which
        # turned a loud ImportError into a silently missing attribute. If that
        # guard ever comes back, a failed import must be able to fail loudly.
        # Checked via the AST, not the source text — the module's docstring
        # legitimately mentions the old construct by name.
        source = (API_SRC / "logging.py").read_text(encoding="utf-8")
        tree = ast.parse(source)

        swallowing_handlers: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            catches_exception = node.type is None or (
                isinstance(node.type, ast.Name)
                and node.type.id in {"Exception", "BaseException"}
            )
            if catches_exception:
                swallowing_handlers.append(f"line {node.lineno}")

        assert not swallowing_handlers, (
            "api/logging.py must not catch Exception around its re-export — a "
            "broken import has to surface as an error, not as a missing "
            f"attribute. Found handlers at: {', '.join(swallowing_handlers)}"
        )


class TestNoSourceFileImportsTheTwin:
    def _tracked_python_sources(self) -> list[Path]:
        sources: list[Path] = []
        this_file = Path(__file__).resolve()
        for path in (REPO_ROOT / "apps" / "api").rglob("*.py"):
            if "__pycache__" in path.parts or ".venv" in path.parts:
                continue
            # This guard names the deleted module in its own assertion strings;
            # scanning itself would always report a false positive.
            if path.resolve() == this_file:
                continue
            sources.append(path)
        return sources

    def test_no_python_file_imports_api_infrastructure_log(self):
        offenders: list[str] = []
        pattern = re.compile(r"\b(?:from|import)\s+.*\binfrastructure\.log\b(?!ging)")

        for path in self._tracked_python_sources():
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for number, line in enumerate(source.splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}: {line.strip()}")

        assert not offenders, "importers of the deleted twin:\n" + "\n".join(offenders)

    def test_the_two_middleware_classes_are_defined_exactly_once(self):
        # A class re-declared under a different filename is the same defect with
        # a different name. Count the definitions across the whole API source.
        definitions: list[str] = []
        for path in self._tracked_python_sources():
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, SyntaxError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name in {
                    "CorrelationIDMiddleware",
                    "RequestLoggingMiddleware",
                }:
                    definitions.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} {node.name}")

        assert len(definitions) == 2, (
            "each middleware must be defined exactly once, found:\n"
            + "\n".join(definitions)
        )
