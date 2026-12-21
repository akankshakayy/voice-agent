"""Routes for the insights agent's weekly reports (app/insights.py, docs/INSIGHTS_AGENT.md).

Read: admin and ops. Generate, approve, reject, send: the product owner only (an admin whose email is in
PRODUCT_OWNER_EMAILS, else the first of ADMIN_EMAILS). Sending refuses anything not approved."""
import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import insights

router = APIRouter()
STATIC = os.path.join(os.path.dirname(__file__), "..", "static")
STAFF = ("admin", "ops")


def _user(request: Request, roles=STAFF) -> dict:
    u = getattr(request.state, "user", None) or {}
    if u.get("role") not in roles:
        raise HTTPException(403, "You don't have access to this")
    return u


def _run(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except insights.InsightsError as e:
        raise HTTPException(e.status, str(e)) from None


@router.get("/insights")
def insights_page(request: Request):
    _user(request)
    return FileResponse(os.path.join(STATIC, "insights.html"))


@router.get("/api/insights/reports")
def list_reports(request: Request, limit: int = 52):
    u = _user(request)
    return {"reports": insights.reports(min(max(limit, 1), 200)), "is_product_owner": insights.is_product_owner(u),
            "enabled": insights.enabled(), "writer": [f"{p}:{m}" for p, m in insights.writer_chain()] or ["template"],
            "manager_set": bool(insights.manager_emails()), "skill_version": insights.SKILL.get("skill_version")}


@router.get("/api/insights/reports/{rid}")
def get_report(rid: int, request: Request):
    _user(request)
    r = insights.get(rid)
    if not r:
        raise HTTPException(404, "report not found")
    return r


class GenerateBody(BaseModel):
    week_start: str | None = None      # a Monday, YYYY-MM-DD; default: the last full week


@router.post("/api/insights/reports/generate")
def generate_report(body: GenerateBody, request: Request):
    u = _user(request, ("admin",))
    if not insights.is_product_owner(u):
        raise HTTPException(403, "Only the product owner can do this (PRODUCT_OWNER_EMAILS)")
    try:
        return _run(insights.generate, body.week_start, by=u.get("email") or "admin")
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@router.post("/api/insights/reports/{rid}/approve")
def approve_report(rid: int, request: Request):
    return _run(insights.approve, rid, _user(request, ("admin",)))


class RejectBody(BaseModel):
    note: str = ""


@router.post("/api/insights/reports/{rid}/reject")
def reject_report(rid: int, body: RejectBody, request: Request):
    return _run(insights.reject, rid, _user(request, ("admin",)), body.note)


@router.post("/api/insights/reports/{rid}/send")
def send_report(rid: int, request: Request):
    return _run(insights.send, rid, _user(request, ("admin",)))
