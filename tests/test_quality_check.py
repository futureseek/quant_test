from __future__ import annotations

import subprocess

from scripts import check_quality


def test_quality_commands_cover_the_complete_gate() -> None:
    assert check_quality.quality_commands("python") == (
        (
            "python",
            "-m",
            "pytest",
            "-q",
            "--basetemp=reports/.pytest-tmp",
            "-o",
            "cache_dir=reports/.pytest-cache",
        ),
        ("python", "-m", "ruff", "check", "."),
        ("python", "-m", "ruff", "format", "--check", "."),
        ("python", "-m", "mypy"),
        ("git", "diff", "--check", "HEAD"),
    )


def test_quality_gate_stops_at_first_failure(monkeypatch) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 7)

    monkeypatch.setattr(check_quality.subprocess, "run", fake_run)

    assert check_quality.main() == 7
    assert calls == [check_quality.quality_commands(check_quality.sys.executable)[0]]
