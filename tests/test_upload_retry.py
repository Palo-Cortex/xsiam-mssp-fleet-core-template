"""deploy_tenant.run_upload: transient gateway/server errors from XSIAM are
retried; anything else fails at once (found live: two "Bad Gateway" uploads in
one day each failed a whole tenant converge)."""
import subprocess

import pytest

import deploy_tenant

CMD = ["demisto-sdk", "upload", "-i", "Packs/P", "--xsiam", "--zip"]
BAD_GATEWAY = "UPLOAD SUMMARY:\nFAILED UPLOADS:\n│ P │ Pack │ Bad Gateway │\n"


def _seq(monkeypatch, results):
    """Fake subprocess.run returning (returncode, stdout) in order; records calls."""
    calls, sleeps = [], []

    def run(cmd, **kwargs):
        calls.append(kwargs)
        rc, out = results[len(calls) - 1]
        return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="")

    monkeypatch.setattr(deploy_tenant.subprocess, "run", run)
    monkeypatch.setattr(deploy_tenant.time, "sleep", sleeps.append)
    return calls, sleeps


def test_success_first_time_runs_once(monkeypatch):
    calls, sleeps = _seq(monkeypatch, [(0, "uploaded")])
    deploy_tenant.run_upload(CMD, cwd="/x", env={})
    assert len(calls) == 1 and sleeps == []


def test_bad_gateway_is_retried_then_succeeds(monkeypatch, capsys):
    calls, sleeps = _seq(monkeypatch, [(1, BAD_GATEWAY), (0, "uploaded")])
    deploy_tenant.run_upload(CMD, cwd="/x", env={})
    assert len(calls) == 2
    assert sleeps == [deploy_tenant.UPLOAD_RETRY_DELAYS[0]]
    out = capsys.readouterr().out
    assert "Bad Gateway" in out and "attempt 1/3" in out


def test_gives_up_after_the_last_attempt(monkeypatch):
    calls, sleeps = _seq(monkeypatch, [(1, BAD_GATEWAY)] * 3)
    with pytest.raises(subprocess.CalledProcessError):
        deploy_tenant.run_upload(CMD, cwd="/x", env={})
    assert len(calls) == deploy_tenant.UPLOAD_ATTEMPTS == 3
    assert sleeps == list(deploy_tenant.UPLOAD_RETRY_DELAYS)


@pytest.mark.parametrize("out", ["│ P │ Pack │ Unauthorized │", "validation failed", ""])
def test_non_transient_failure_is_not_retried(monkeypatch, out):
    calls, sleeps = _seq(monkeypatch, [(1, out)])
    with pytest.raises(subprocess.CalledProcessError):
        deploy_tenant.run_upload(CMD, cwd="/x", env={})
    assert len(calls) == 1 and sleeps == []


def test_output_is_echoed_for_ci_logs(monkeypatch, capsys):
    _seq(monkeypatch, [(0, "UPLOAD SUMMARY: ok\n")])
    deploy_tenant.run_upload(CMD, cwd="/x", env={})
    assert "UPLOAD SUMMARY: ok" in capsys.readouterr().out
