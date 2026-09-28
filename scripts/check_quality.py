"""Run the repository's complete local quality gate."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def quality_commands(python_executable: str) -> tuple[tuple[str, ...], ...]:
    """Return quality commands in their fail-fast execution order."""
    return (
        (
            python_executable,
            "-m",
            "pytest",
            "-q",
            "--basetemp=reports/.pytest-tmp",
            "-o",
            "cache_dir=reports/.pytest-cache",
        ),
        (python_executable, "-m", "ruff", "check", "."),
        (python_executable, "-m", "ruff", "format", "--check", "."),
        (python_executable, "-m", "mypy"),
        ("git", "diff", "--check", "HEAD"),
    )


def main() -> int:
    """Run every check and stop at the first failure."""
    for command in quality_commands(sys.executable):
        print(f"\n> {' '.join(command)}", flush=True)
        result = subprocess.run(command, cwd=PROJECT_ROOT, check=False)
        if result.returncode != 0:
            return result.returncode
    print("\nAll quality checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
