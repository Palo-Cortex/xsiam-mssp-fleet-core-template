"""Drift with a READ-ONLY key per tenant: no approval wait, deploy keys untouched.

Drift reads every tenant's installed packs. With the deploy key that ran in the
ring's Environment, so prod drift waited for a fleet-prod approval on every run
(seen on fleet-test-dqp) and a schedule could never run unattended. A tenant
with `drift_credentials: readonly` now reads with <REF>_RO_CREDS in the
fleet-readonly Environment (no reviewers, main only)."""
import json
import uuid
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from fleet_setup import config
from fleet_setup.checks import FAIL, INFO, OK, Doctor
from fleet_setup.wizard import Abort
from setup_fakes import CATALOG, FakeGH, git, scratch_fleet
from test_setup_wizard_e2e import _answers, _wizard

RO_KEY = f"ro-{uuid.uuid4().hex}"      # made at runtime: the scratch fleet copies this file

DRIFT = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "drift.yml"


def _plan_script():
    step = next(s for s in yaml.safe_load(DRIFT.read_text())["jobs"]["plan"]["steps"]
                if s.get("id") == "plan")
    return re.search(r"<<'PY'[^\n]*\n(.*?)\n\s*PY\s*$", step["run"], re.S).group(1)


def _run_plan(root):
    import textwrap
    out = subprocess.run([sys.executable, "-c", textwrap.dedent(_plan_script())],
                         capture_output=True, text=True, cwd=root, check=True).stdout
    return {t["tenant"]: t for t in json.loads(out.split("=", 1)[1])}


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("WIZ_TEST_KEY", "k")
    monkeypatch.setenv("WIZ_RO_KEY", RO_KEY)
    root = scratch_fleet(tmp_path)
    gh = FakeGH()
    _wizard(root, _answers("qa-prod", ["qa", "prod"]), gh)[0].run()
    return root, gh


def _ro_answers(**over):
    a = {"drift": {"tenant": "acme-prod", "api_url": "https://api-acmecorp.xdr.eu.paloaltonetworks.com",
                   "api_key_id": "42", "api_key_env": "WIZ_RO_KEY"},
         "publish": {"confirm": True}}
    a["drift"].update(over)
    return a


def _doctor(root, gh):
    return {x.title: x for _s, res in Doctor(root, gh=gh, catalog_loader=lambda: CATALOG).run()
            for x in res}


def test_workflow_and_config_agree_on_the_environment_name():
    assert f'"{config.ENV_READONLY}"' in DRIFT.read_text()
    assert config.drift_secret("ACME") == "ACME_RO_CREDS"


def test_drift_key_flow_stores_a_readonly_secret_and_marks_the_tenant(tmp_path, monkeypatch):
    root, gh = _setup(tmp_path, monkeypatch)
    before = _doctor(root, gh)
    assert before["drift for acme-prod waits for a fleet-prod approval"].status == INFO
    plan = _run_plan(root)
    assert plan["acme-prod"] == {"tenant": "acme-prod", "secret_ref": "ACME_PROD",
                                 "environment": "fleet-prod"}

    deploy_key = gh.secrets[("fleet-prod", "ACME_PROD_CREDS")]
    _wizard(root, _ro_answers(), gh)[0].drift_key_flow()

    ro = json.loads(gh.secrets[("fleet-readonly", "ACME_PROD_RO_CREDS")])
    assert ro == {"base_url": "https://api-acmecorp.xdr.eu.paloaltonetworks.com",
                  "api_key": RO_KEY, "auth_id": "42"}
    assert gh.secrets[("fleet-prod", "ACME_PROD_CREDS")] == deploy_key, "deploy key untouched"
    assert gh.envs["fleet-readonly"] == {"reviewers": [], "main_only": True}
    assert gh.prs, "main is protected, so the tenant change goes through a PR"
    assert RO_KEY not in git(root, "log", "-p", "--all")
    work = git(root, "branch", "--list", "setup/*", "--format=%(refname:short)").split()[-1]
    git(root, "checkout", "-q", work)           # as if the PR had merged
    assert config.tenants(root)["acme-prod"]["drift_credentials"] == "readonly"

    plan = _run_plan(root)
    assert plan["acme-prod"]["environment"] == "fleet-readonly"
    assert plan["acme-prod"]["secret_ref"] == "ACME_PROD_RO"
    assert plan["acme-qa"]["environment"] == "fleet-nonprod"     # others unchanged

    after = _doctor(root, gh)
    assert after["read-only drift key for acme-prod"].status == OK
    assert after["fleet-readonly has no required reviewers"].status == OK
    assert "drift for acme-prod waits for a fleet-prod approval" not in after


def test_wrong_tenant_url_stores_nothing(tmp_path, monkeypatch):
    root, gh = _setup(tmp_path, monkeypatch)
    wiz, _ = _wizard(root, _ro_answers(api_url="https://api-other.xdr.us.paloaltonetworks.com"), gh)
    with pytest.raises(Abort, match="host guard"):
        wiz.drift_key_flow()
    assert ("fleet-readonly", "ACME_PROD_RO_CREDS") not in gh.secrets
    assert "drift_credentials" not in config.tenants(root)["acme-prod"]


def test_doctor_fails_a_marked_tenant_without_its_secret(tmp_path, monkeypatch):
    root, gh = _setup(tmp_path, monkeypatch)
    config.set_drift_readonly(root, "acme-prod")
    gh.ensure_environment("fleet-readonly", main_only=True)
    assert _doctor(root, gh)["read-only drift key for acme-prod"].status == FAIL


def test_set_drift_readonly_is_idempotent_and_keeps_the_file(tmp_path):
    d = tmp_path / "fleet" / "tenants"
    d.mkdir(parents=True)
    orig = "# hand-edited\ntenant: beta\nring: prod\ncredentials_ref: BETA   # note\nextras: []\n"
    (d / "beta.yml").write_text(orig)
    for _ in range(2):
        config.set_drift_readonly(tmp_path, "beta")
    text = (d / "beta.yml").read_text()
    assert text.count("drift_credentials:") == 1
    assert text.replace(config.DRIFT_LINE.format(ref="BETA") + "\n", "") == orig
    assert yaml.safe_load(text)["drift_credentials"] == "readonly"


def test_add_tenant_offers_the_key_and_a_failure_doesnt_strand_the_tenant(tmp_path, monkeypatch):
    root, gh = _setup(tmp_path, monkeypatch)
    more = {"tenant": {"api_url": "https://api-beta.xdr.us.paloaltonetworks.com",
                       "api_key_id": "9", "api_key_env": "WIZ_TEST_KEY", "name": "beta",
                       "ring": "prod", "drift_key": True},
            # the read-only key's URL is another tenant's -> refused by the host guard
            "drift": {"api_url": "https://api-gamma.xdr.us.paloaltonetworks.com",
                      "api_key_id": "10", "api_key_env": "WIZ_RO_KEY"},
            "verify": {"lock": False}, "publish": {"confirm": True}}
    wiz, out = _wizard(root, more, gh)
    wiz.add_tenant_flow()
    assert "read-only key not added" in out.getvalue()
    assert ("fleet-prod", "BETA_CREDS") in gh.secrets and gh.prs, "the tenant still went out"
    assert ("fleet-readonly", "BETA_RO_CREDS") not in gh.secrets

    more["tenant"]["name"] = "beta2"
    more["tenant"]["api_url"] = "https://api-beta2.xdr.us.paloaltonetworks.com"
    more["drift"]["api_url"] = "https://api-beta2.xdr.us.paloaltonetworks.com"
    _wizard(root, more, gh)[0].add_tenant_flow()
    assert ("fleet-readonly", "BETA2_RO_CREDS") in gh.secrets
