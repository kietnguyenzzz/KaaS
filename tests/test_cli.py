import json
import subprocess

import pytest

from kaytiee.cli import main as cli
from kaytiee.services.environment import CheckResult, CheckStatus


def fake_results(status: CheckStatus):
    return lambda settings, gpu_test=True: [CheckResult("python", status, "3.14")]


@pytest.mark.parametrize(
    ("status", "code"), [(CheckStatus.OK, 0), (CheckStatus.WARN, 0), (CheckStatus.FAIL, 1)]
)
def test_healthcheck_exit_code(monkeypatch, capsys, status, code):
    monkeypatch.setattr(cli, "run_healthcheck", fake_results(status))
    assert cli.main(["healthcheck"]) == code
    assert "python" in capsys.readouterr().out


def test_healthcheck_json(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_healthcheck", fake_results(CheckStatus.OK))
    assert cli.main(["healthcheck", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {"name": "python", "status": "ok", "detail": "3.14"}
    ]


def test_invalid_config_returns_2(monkeypatch, capsys):
    monkeypatch.setenv("KAYTIEE_VIDEO_ENCODER", "bogus")
    assert cli.main(["healthcheck"]) == 2
    assert "Configuration error" in capsys.readouterr().err


def test_log_file_released_after_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("KAYTIEE_HOME", str(tmp_path))
    monkeypatch.setattr(cli, "run_healthcheck", fake_results(CheckStatus.OK))
    cli.main(["healthcheck"])
    log_file = tmp_path / "storage" / "logs" / "kaytiee.log"
    assert log_file.is_file()
    log_file.unlink()  # WinError 32 here would mean a leaked handle


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert "kaytiee" in capsys.readouterr().out


def test_module_entrypoint_runs():
    """`python -m kaytiee --version` works as a real subprocess (no console-script .exe)."""
    import sys

    proc = subprocess.run(
        [sys.executable, "-m", "kaytiee", "--version"], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("kaytiee ")
