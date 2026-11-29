from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ValidationError

from campusfest.metrics import get_snapshot
from campusfest.web_session import csrf_token, require_csrf, session_scenario
from campusfest.workspace import (
    CAMPAIGN_STATES, TASK_STATES, CampaignEdit, ConflictError, SpendEdit, TargetEdit, TaskCreate, TaskEdit,
    create_task, edit_campaign, edit_task, post_spend, revise_targets, workspace_records,
)


def posted_fields(model: type[BaseModel]):
    async def read(request: Request):
        async with request.form(max_files=0, max_fields=24, max_part_size=8192) as form:
            require_csrf(request, str(form.get("csrf_token", "")))
            try:
                return model.model_validate(form)
            except ValidationError as error:
                item = error.errors()[0]
                field = str(item["loc"][0]).replace("_", " ")
                raise HTTPException(422, f"Check {field}: {item['msg']}.") from error
    return Depends(read)


def write_response(request: Request, action: Callable, message: str, fragment: str):
    wants_json = "application/json" in request.headers.get("accept", "")
    destination = request.url_for("workspace")
    try:
        record_id = action()
    except (ValueError, LookupError) as error:
        if wants_json:
            status = 409 if isinstance(error, ConflictError) else 404 if isinstance(error, LookupError) else 422
            raise HTTPException(status, str(error)) from error
        return RedirectResponse(str(destination.include_query_params(error=str(error))) + f"#{fragment}", status_code=303)
    if wants_json:
        return JSONResponse({"id": record_id, "message": message, "url": str(destination) + f"#{fragment}"})
    return RedirectResponse(str(destination.include_query_params(saved=message)) + f"#{fragment}", status_code=303)


def workspace_router(db: Path, templates, provider) -> APIRouter:
    router = APIRouter()

    @router.get("/campaigns", response_class=HTMLResponse)
    def workspace(request: Request, saved: str = "", error: str = ""):
        scenario_id = session_scenario(request)
        snapshot = get_snapshot(db, scenario_id=scenario_id)
        records = workspace_records(db, scenario_id)
        return templates.TemplateResponse(request, "workspace.html", {
            "snapshot": snapshot,
            **records,
            "csrf": csrf_token(request),
            "campaign_states": CAMPAIGN_STATES,
            "task_states": TASK_STATES,
            "new_key": lambda: uuid4().hex,
            "open_tasks": sum(task["status"] != "done" for task in records["tasks"]),
            "provider_name": provider.name if provider else None,
            "saved": saved[:180],
            "error": error[:180],
        })

    @router.post("/campaigns/{campaign_id}/settings")
    def update_campaign(request: Request, campaign_id: str, fields: CampaignEdit = posted_fields(CampaignEdit)):
        return write_response(request, lambda: edit_campaign(db, session_scenario(request), campaign_id, fields),
                              "Campaign saved.", "campaign-directory")

    @router.post("/campaigns/tasks")
    def add_task(request: Request, fields: TaskCreate = posted_fields(TaskCreate)):
        return write_response(request, lambda: create_task(db, session_scenario(request), fields),
                              "Task saved.", "task-board")

    @router.post("/campaigns/tasks/{task_id}")
    def update_task(request: Request, task_id: int, fields: TaskEdit = posted_fields(TaskEdit)):
        return write_response(request, lambda: edit_task(db, session_scenario(request), task_id, fields),
                              "Task updated.", "task-board")

    @router.post("/campaigns/spend")
    def add_spend(request: Request, fields: SpendEdit = posted_fields(SpendEdit)):
        return write_response(request, lambda: post_spend(db, session_scenario(request), fields),
                              "Spend posted to this scenario.", "spend")

    @router.post("/campaigns/targets")
    def change_targets(request: Request, fields: TargetEdit = posted_fields(TargetEdit)):
        return write_response(request, lambda: revise_targets(db, session_scenario(request), fields),
                              "Target revision saved.", "targets")

    return router
