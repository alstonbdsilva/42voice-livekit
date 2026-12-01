from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from api.services.dashboard.overview import build_overview, parse_appointment_time

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)


def _row(run_id, hours_ago, *, user=10, org=1, workflow=100, **overrides):
    row = {
        "id": run_id,
        "name": f"WR-{run_id}",
        "workflow_id": workflow,
        "created_at": NOW - timedelta(hours=hours_ago),
        "call_type": "outbound",
        "mode": "twilio",
        "state": "completed",
        "is_completed": True,
        "duration": 120.0,
        "charge_usd": None,
        "disposition": "QUALIFIED",
        "phone_number": "+911234567890",
        "owner_user_id": user,
        "owner_org_id": org,
    }
    row.update(overrides)
    return row


def _apt(apt_id, date, time, status="confirmed", **kw):
    return SimpleNamespace(
        id=apt_id,
        date=date,
        time=time,
        status=status,
        title=kw.get("title", "Demo"),
        caller_name=kw.get("caller_name", "Ravi"),
        caller_phone="+91 90000 00000",
        duration=30,
        agent_name="Voice Agent",
        source="Voice Agent",
    )


BASE = dict(
    workflows=[],
    clients=[],
    partners=[],
    appointments=[],
    days=7,
    now=NOW,
)


def test_parse_appointment_time_handles_common_formats():
    assert parse_appointment_time("11:00 AM") == ("11:00", 660)
    assert parse_appointment_time("3 pm") == ("15:00", 900)
    assert parse_appointment_time("12:30 AM") == ("00:30", 30)
    assert parse_appointment_time("12:00 PM") == ("12:00", 720)
    assert parse_appointment_time("15:45") == ("15:45", 945)
    assert parse_appointment_time("soon") == ("soon", None)
    assert parse_appointment_time("25:00") == ("25:00", None)
    assert parse_appointment_time(None) == ("", None)


def test_client_overview_lists_own_agents_with_live_status():
    workflows = [
        {"id": 100, "name": "Sales Bot", "status": "active", "user_id": 10, "organization_id": 1},
        {"id": 101, "name": "Old Bot", "status": "archived", "user_id": 10, "organization_id": 1},
        {"id": 102, "name": "Idle Bot", "status": "active", "user_id": 10, "organization_id": 1},
    ]
    rows = [
        _row(1, 1, workflow=100, state="running", duration=None, is_completed=False),
        _row(2, 2, workflow=100),
        _row(3, 3, workflow=100, is_completed=False, duration=0),
    ]
    out = build_overview(role="client", rows=rows, **{**BASE, "workflows": workflows})

    assert out["leaders_kind"] == "agent"
    assert out["counts"] == {"agents": 2}
    by_name = {l["name"]: l for l in out["leaders"]}
    assert by_name["Sales Bot"]["status"] == "live"
    assert by_name["Sales Bot"]["calls"] == 3
    assert by_name["Old Bot"]["status"] == "paused"
    assert by_name["Idle Bot"]["status"] == "idle"
    assert out["kpis"]["active_now"] == 1
    # Without a limiter count the live number falls back to running calls.
    assert out["active_calls"]["current"] == 1


def test_stale_running_calls_are_not_counted_as_live():
    rows = [_row(1, 3, state="running", duration=None, is_completed=False)]
    out = build_overview(role="client", rows=rows, **BASE)
    assert out["kpis"]["active_now"] == 0
    assert out["active_calls"]["current"] == 0


def test_partner_overview_groups_calls_per_client():
    clients = [
        {"id": 10, "email": "a@x.com", "name": "Alice", "organization_id": 1, "created_at": NOW - timedelta(days=2)},
        {"id": 11, "email": "b@x.com", "name": "Bob", "organization_id": 1, "created_at": NOW - timedelta(days=60)},
    ]
    workflows = [
        {"id": 100, "name": "A1", "status": "active", "user_id": 10, "organization_id": 1},
        {"id": 101, "name": "A2", "status": "active", "user_id": 10, "organization_id": 1},
        {"id": 200, "name": "B1", "status": "active", "user_id": 11, "organization_id": 1},
    ]
    rows = [_row(1, 1, user=10), _row(2, 2, user=10), _row(3, 3, user=11, workflow=200)]
    out = build_overview(
        role="partner", rows=rows, **{**BASE, "clients": clients, "workflows": workflows}
    )

    assert out["leaders_kind"] == "client"
    assert [l["name"] for l in out["leaders"]] == ["Alice", "Bob"]
    assert out["leaders"][0]["calls"] == 2 and out["leaders"][0]["agents"] == 2
    assert out["leaders"][1]["calls"] == 1
    assert out["counts"] == {"clients": 2, "new_clients_30d": 1}


def test_superadmin_overview_groups_by_partner_and_counts_accounts():
    partners = [
        {"id": 1, "name": "Casa", "email": "c@x.com", "created_at": NOW - timedelta(days=90)},
        {"id": 2, "name": "Nova", "email": "n@x.com", "created_at": NOW - timedelta(days=3)},
    ]
    clients = [
        {"id": 10, "email": "a@x.com", "name": "Alice", "organization_id": 1, "created_at": NOW - timedelta(days=5)},
        {"id": 11, "email": "b@x.com", "name": "Bob", "organization_id": 2, "created_at": NOW - timedelta(days=40)},
    ]
    rows = [_row(1, 1, org=1), _row(2, 2, org=1), _row(3, 3, org=2, user=11)]
    out = build_overview(
        role="superadmin", rows=rows, **{**BASE, "partners": partners, "clients": clients}
    )

    assert out["leaders_kind"] == "partner"
    assert [(l["name"], l["calls"], l["clients"]) for l in out["leaders"]] == [
        ("Casa", 2, 1),
        ("Nova", 1, 1),
    ]
    assert out["counts"]["partners"] == 2
    assert out["counts"]["new_partners_30d"] == 1
    assert out["counts"]["new_clients_30d"] == 1


def test_agenda_filters_today_sorts_by_time_and_skips_cancelled():
    appointments = [
        _apt(1, "2026-10-06", "3:00 PM", title="Afternoon"),
        _apt(2, "2026-10-06", "09:30", title="Morning"),
        _apt(3, "2026-10-06", "11:00 AM", status="cancelled"),
        _apt(4, "2026-10-08", "10:00 AM"),
    ]
    out = build_overview(role="client", rows=[], **{**BASE, "appointments": appointments})

    today = out["agenda"]["today"]
    assert [m["title"] for m in today] == ["Morning", "Afternoon"]
    assert [m["time"] for m in today] == ["09:30", "15:00"]
    week = {d["date"]: d["count"] for d in out["agenda"]["week"]}
    assert week["2026-10-06"] == 2 and week["2026-10-08"] == 1
    assert len(out["agenda"]["week"]) == 7


def test_hourly_today_respects_viewer_timezone():
    # 23:30 UTC the previous day is 05:00 today in IST (+330).
    rows = [
        _row(1, 12.5, created_at=datetime(2026, 10, 5, 23, 30, tzinfo=timezone.utc)),
        _row(2, 1),
    ]
    out = build_overview(
        role="client", rows=rows, **{**BASE, "now": NOW, "tz_offset_minutes": 330}
    )
    hourly = {h["hour"]: h["calls"] for h in out["hourly_today"]}
    assert hourly["05:00"] == 1
    assert hourly["16:00"] == 1  # 11:00 UTC is 16:30 IST
    # The bucket for "now" in IST (17:30) is the last one shown.
    assert out["hourly_today"][-1]["hour"] == "17:00"


def test_plan_and_empty_scope_are_safe():
    plan = {
        "plan_name": "growth",
        "status": "active",
        "included_minutes": 1000,
        "period_start": None,
        "period_end": None,
    }
    out = build_overview(
        role="partner", rows=[], plan=plan, plan_used_minutes=250.5, **BASE
    )
    assert out["plan"]["used_minutes"] == 250.5
    assert out["plan"]["included_minutes"] == 1000
    assert out["kpis"]["total_calls"] == 0
    assert out["leaders"] == [] and out["activity"] == []
    assert len(out["daily"]) == 7


# --- the three logins ------------------------------------------------------


def _user(**kw):
    base = {"id": 1, "role": "normal_user", "is_superuser": False, "selected_organization_id": 7}
    base.update(kw)
    return SimpleNamespace(**base)


def test_each_login_gets_its_own_scope():
    from api.services.dashboard.scope import resolve_dashboard_scope

    admin = resolve_dashboard_scope(_user(id=1, role="superadmin", is_superuser=True))
    assert tuple(admin) == ("superadmin", None, None)

    # role string alone is enough too
    assert resolve_dashboard_scope(_user(role="superadmin")).role == "superadmin"

    partner = resolve_dashboard_scope(_user(id=2, role="partner_admin", selected_organization_id=7))
    assert tuple(partner) == ("partner", 7, None)

    client = resolve_dashboard_scope(_user(id=3, role="normal_user", selected_organization_id=7))
    assert tuple(client) == ("client", 7, 3)


def test_unknown_or_missing_role_is_treated_as_client_never_admin():
    from api.services.dashboard.scope import resolve_dashboard_scope

    for role in (None, "", "something_else"):
        scope = resolve_dashboard_scope(_user(id=9, role=role))
        assert scope.role == "client" and scope.user_id == 9


def test_partner_without_organization_is_rejected():
    from api.services.dashboard.scope import DashboardScopeError, resolve_dashboard_scope

    try:
        resolve_dashboard_scope(_user(role="partner_admin", selected_organization_id=None))
    except DashboardScopeError:
        return
    raise AssertionError("a partner admin without an organization must be rejected")
