"""A dry-run converge (FLEET_LIVE not 'true') reads no secrets and writes
nothing, so it must not run in the ring's Environment: otherwise a new fleet's
first converge waits for the prod approvers, and every dry-run pings them
(found in a real setup: a QA→Prod fleet's first dry-run sat on fleet-prod).
Live runs must still use the Environment (secrets + required reviewers)."""
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "converge-tenant.yml"


def _job():
    return yaml.safe_load(WF.read_text())["jobs"]["converge"]


def test_environment_only_for_live_runs():
    env = _job()["environment"].replace(" ", "")
    assert env == "${{vars.FLEET_LIVE=='true'&&inputs.environment||''}}", env


def test_secrets_only_loaded_on_the_live_path():
    """The dry-run branch must not need the Environment's secrets."""
    run = next(s["run"] for s in _job()["steps"] if s.get("name", "").startswith("Converge"))
    live, _, dry = run.partition("else")
    assert "load_creds.py" in live and "--apply" in live
    assert "load_creds.py" not in dry and "--apply" not in dry
