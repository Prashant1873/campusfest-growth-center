import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from campusfest.copilot import chat_router
from campusfest.db import PACKAGE_ROOT, PROJECT_ROOT, database_path, prepare_workspace
from campusfest.metrics import Snapshot, get_snapshot, ratio
from campusfest.providers import configured_provider
from campusfest.web_session import csrf_token, session_scenario
from campusfest.workspace_routes import workspace_router

AUTO_PROVIDER = object()


class Filters(BaseModel):
    as_of: date | None = None
    campaign_id: str = Field(default="", max_length=80)
    mode: Literal["replay", "scenario"] = "replay"
    show_up_percent: float = Field(default=77, ge=0, le=100, allow_inf_nan=False)
    walk_ins: int = Field(default=100, ge=0, le=100_000)


def number(value: int | float | None, digits: int = 0) -> str:
    return f"{value:,.{digits}f}" if value is not None else "—"


def money(value: int | float | None, digits: int = 0) -> str:
    if value is None:
        return "—"
    return f"{'−' if value < 0 else ''}₹{number(abs(value), digits)}"


def percent(value: float | None) -> str:
    return f"{value:.1%}" if value is not None else "—"


def display_day(value: date) -> str:
    return f"{value.day} {value:%b %Y}"


def dashboard_context(snapshot: Snapshot) -> dict:
    funnel = snapshot.funnel
    stages = [
        ("Campaign-identified people", funnel.campaign_identified),
        ("Identified form starters", funnel.form_starters),
        ("External registrants", funnel.registrants),
        ("Registered visitors", funnel.registered_visitors),
    ]
    maximum = max(value for _, value in stages) or 1
    comparison = [item for item in snapshot.campaigns if item.show_up_rate is not None]
    strongest = max(comparison, key=lambda item: (item.show_up_rate, item.funnel.registrants), default=None)
    weakest = min(comparison, key=lambda item: (item.show_up_rate, -item.funnel.registrants), default=None)
    target = snapshot.target if snapshot.selected_campaign is None else None
    attainment = ratio(funnel.visitors, target.visitors) if target else None
    return {
        "snapshot": snapshot,
        "funnel_stages": [(label, value, round(value / maximum * 100, 2)) for label, value in stages],
        "strongest": strongest,
        "weakest": weakest,
        "attainment": attainment,
        "progress": min(attainment or 0, 1) * 100,
        "goal_gap": max(0, target.visitors - funnel.visitors) if target else None,
        "show_up_rate": ratio(funnel.registered_visitors, funnel.registrants),
        "day_presets": [
            ("Pre-festival", snapshot.event_start - timedelta(days=1)),
            ("Day 1", snapshot.event_start),
            ("Festival close", snapshot.event_end),
            ("Final snapshot", snapshot.history_end),
        ],
    }


def create_app(database: Path | None = None, *, provider=AUTO_PROVIDER) -> FastAPI:
    db = database if database is not None else database_path()
    if provider is AUTO_PROVIDER:
        provider = configured_provider()
    app = FastAPI(title="CampusFest Growth Center", version="0.2.0")
    app.add_middleware(SessionMiddleware, secret_key=prepare_workspace(db),
                       session_cookie="campusfest_workspace", https_only=os.environ.get("COOKIE_SECURE") == "1")
    templates = Jinja2Templates(directory=PACKAGE_ROOT / "templates")
    templates.env.filters.update(number=number, money=money, percent=percent, display_day=display_day)
    app.mount("/static", StaticFiles(directory=PACKAGE_ROOT / "static"), name="static")
    app.mount("/theme", StaticFiles(directory=PROJECT_ROOT / "design"), name="theme")

    def load(request: Request, filters: Filters) -> Snapshot:
        try:
            return get_snapshot(db, filters.as_of, filters.campaign_id or None,
                                show_up=filters.show_up_percent / 100, walk_ins=filters.walk_ins,
                                scenario_id=session_scenario(request) if filters.mode == "scenario" else None)
        except (LookupError, sqlite3.OperationalError) as error:
            raise HTTPException(503, "The attendee replay is unavailable. Check the database or run the seed command.") from error

    @app.get("/", response_class=HTMLResponse)
    def performance(request: Request, filters: Annotated[Filters, Query()]):
        shared = {"csrf": csrf_token(request), "provider_name": provider.name if provider else None}
        try:
            context = dashboard_context(load(request, filters))
        except ValueError as error:
            filters = Filters(mode=filters.mode)
            context = dashboard_context(load(request, filters))
            return templates.TemplateResponse(request, "performance.html", {**shared, **context, "filters": filters,
                                               "filter_error": str(error)}, status_code=422)
        return templates.TemplateResponse(request, "performance.html", {**shared, **context, "filters": filters})

    @app.get("/api/metrics")
    def metrics(request: Request, filters: Annotated[Filters, Query()]) -> Snapshot:
        try:
            return load(request, filters)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    app.include_router(workspace_router(db, templates, provider))
    app.include_router(chat_router(db, provider))
    return app
