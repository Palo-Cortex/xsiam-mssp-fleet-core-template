"""doctor: tenants sharing one XSIAM host (same host guard token).

Found on fleet-test-dqp: prod-tenant and prod-tenant-2 pointed at the same
XSIAM with different compositions, so a prod-tenant-2 converge planned
`DELETE soc-crowdstrike-falcon` (prod-tenant's pack); only FLEET_ALLOW_DELETE
being off stopped it."""
from fleet_setup.checks import INFO, OK, WARN, shared_host_checks


def _t(name, host, base=(), extras=()):
    return {"tenant": name, "ring": "prod", "host_token": host,
            "base": [{"id": i, "version": v} for i, v in base],
            "extras": [{"id": i, "version": v} for i, v in extras]}


BASE = [("soc-base", "1.0.0")]


def test_separate_hosts_are_ok():
    res = shared_host_checks([_t("a", "acme", BASE), _t("b", "globex", BASE)])
    assert [(x.status, x.title) for x in res] == [(OK, "each tenant has its own XSIAM host")]


def test_shared_host_with_different_compositions_warns():
    res = shared_host_checks([
        _t("prod-tenant", "lab", BASE, [("crowdstrike", "2.2.9")]),
        _t("prod-tenant-2", "lab", BASE),
    ])
    assert len(res) == 1 and res[0].status == WARN
    assert "'lab'" in res[0].title
    assert "crowdstrike" in res[0].detail and "FLEET_ALLOW_DELETE" in res[0].detail
    assert "prod-tenant, prod-tenant-2" in res[0].detail


def test_shared_host_with_only_version_differences_is_info():
    res = shared_host_checks([
        _t("dev", "lab", [("soc-base", "1.1.0")]),
        _t("qa", "lab", [("soc-base", "1.0.0")]),
    ])
    assert [x.status for x in res] == [INFO]
    assert "different versions" in res[0].detail


def test_shared_host_identical_is_info():
    res = shared_host_checks([_t("a", "lab", BASE), _t("b", "lab", BASE)])
    assert [x.status for x in res] == [INFO]
    assert "same packs and versions" in res[0].detail


def test_only_shared_groups_are_reported():
    res = shared_host_checks([_t("a", "lab", BASE), _t("b", "lab", BASE),
                              _t("c", "acme", BASE)])
    assert [x.title for x in res] == ["tenants share XSIAM host 'lab'"]


def test_nothing_resolved_reports_nothing():
    assert shared_host_checks([]) == []
