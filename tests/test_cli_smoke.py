from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
)
CLI_SCRIPTS = (
    "prepare_scan.py",
    "inspect_scan.py",
    "build_epub.py",
    "review_visuals.py",
    "review_server.py",
    "validate_epub.py",
)


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _failure_message(
    command: list[str],
    result: subprocess.CompletedProcess[str] | None = None,
    error: OSError | None = None,
) -> str:
    stdout = "" if result is None else result.stdout
    if error is not None:
        stderr = str(error)
    elif result is None:
        stderr = ""
    else:
        stderr = result.stderr
    return (
        f"command failed: {subprocess.list2cmdline(command)}\n"
        f"return code: {None if result is None else result.returncode}\n"
        f"--- stdout ---\n{stdout}\n"
        f"--- stderr ---\n{stderr}"
    )


@pytest.mark.parametrize("script_name", CLI_SCRIPTS)
def test_cli_help_runs_and_prints_usage(script_name: str) -> None:
    script = SCRIPTS_DIR / script_name
    command = [_runtime_python(), str(script), "--help"]
    try:
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            text=True,
        )
    except OSError as error:
        pytest.fail(_failure_message(command, error=error))

    assert result.returncode == 0, _failure_message(command, result)
    assert "usage:" in result.stdout.lower(), _failure_message(command, result)
