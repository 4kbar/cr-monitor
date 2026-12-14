"""Incident and Request monitoring dari snapshot tiket hasil Sync iTop (tanpa query live)."""
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SyncMeta, TicketSnapshot
from app.services.exporter import load_staff_map, load_staff_users

MONITORED_STATUSES = {"assigned", "pending"}


class MonitoringError(Exception):
    pass


def monitoring_data(db: Session) -> dict:
    staff = load_staff_map()
    staff_users = load_staff_users()
    if not staff or not staff_users:
        raise MonitoringError("File pemetaan Subordinate MDS Support Team.xlsm tidak ditemukan/kosong")

    allowed = set(staff)
    meta = db.get(SyncMeta, "tickets")
    today = date.today()
    tickets = []
    agent_workload = {
        key: {"agent": name, "team": staff[key][0], "assigned": 0, "pending": 0, "total": 0}
        for key, name in staff_users.items() if key in staff
    }
    for row in db.scalars(select(TicketSnapshot)).all():
        agent = (row.agent or "").strip()
        if agent.lower() not in allowed:
            continue
        status = (row.status or "").strip().lower()
        if status not in MONITORED_STATUSES:
            continue
        workload = agent_workload.get(agent.lower())
        if workload is None:
            continue
        delay_time = (today - row.assignment_date).days if row.assignment_date else None
        workload[status] += 1
        workload["total"] += 1
        tickets.append({
            "ref": row.ref,
            "title": row.title or "",
            "organization": row.organization or "",
            "agent": agent,
            "team": staff[agent.lower()][0],
            "type": row.type,
            "status": row.status or "",
            "is_closed": False,
            "start_date": row.start_date.isoformat() if row.start_date else "",
            "assignment_date": row.assignment_date.isoformat() if row.assignment_date else "",
            "delay_time": delay_time,
            "ttr_deadline": row.ttr_deadline.isoformat() if row.ttr_deadline else "",
            "priority": row.priority or "",
            "sla_ttr_passed": row.sla_ttr_passed,
            "problem_ref": row.problem_ref or "",
        })
    tickets.sort(key=lambda t: (t["delay_time"] is not None, t["delay_time"] or -1, t["ref"]), reverse=True)
    agents = sorted(agent_workload.values(), key=lambda a: (a["team"].lower(), a["agent"].lower()))
    team_totals: dict[str, dict] = {}
    for agent in agents:
        team = agent["team"] or "Tanpa team"
        aggregate = team_totals.setdefault(team, {"team": team, "agent_count": 0, "assigned": 0, "pending": 0, "total": 0})
        aggregate["agent_count"] += 1
        for key in ("assigned", "pending", "total"):
            aggregate[key] += agent[key]
    return {
        "total": len(tickets),
        "incident_count": sum(t["type"] == "Incident" for t in tickets),
        "request_count": sum(t["type"] == "Request" for t in tickets),
        "assigned": sum(t["status"].strip().lower() == "assigned" for t in tickets),
        "pending": sum(t["status"].strip().lower() == "pending" for t in tickets),
        "sla_ttr_passed": sum(t["sla_ttr_passed"] is True for t in tickets),
        "teams": sorted(team_totals.values(), key=lambda t: (-t["total"], t["team"].lower())),
        "agents": agents,
        "tickets": tickets,
        "synced_at": meta.synced_at.isoformat(timespec="seconds") if meta else None,
    }
