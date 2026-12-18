"""API Project Timeline (project/task di luar CR iTop)."""
from collections.abc import Callable
from typing import TypeVar

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.schemas import ErrorResponse, ProjectIn, ProjectPatch, ReplanReason, TaskIn, TaskMove, TaskPatch
from app.services import projects as svc

router = APIRouter(prefix="/api", tags=["projects"])

ERRORS = {404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}
T = TypeVar("T")


def _run(fn: Callable[[], T]) -> T:
    try:
        return fn()
    except (svc.ProjectNotFound, svc.TaskNotFound, svc.ReplanNotFound) as exc:
        raise HTTPException(404, str(exc)) from exc
    except svc.ProjectError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/projects")
def list_projects(db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_projects(db)


@router.post("/projects", status_code=201, responses=ERRORS)
def create_project(body: ProjectIn, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.create_project(db, body))


@router.get("/projects/{pid}", responses=ERRORS)
def get_project(pid: int, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.get_project(db, pid))


@router.patch("/projects/{pid}", responses=ERRORS)
def update_project(pid: int, body: ProjectPatch, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.update_project(db, pid, body))


@router.delete("/projects/{pid}", status_code=204, responses=ERRORS)
def delete_project(pid: int, db: Session = Depends(get_db)) -> Response:
    _run(lambda: svc.delete_project(db, pid))
    return Response(status_code=204)


@router.post("/projects/{pid}/baseline", responses=ERRORS)
def set_baseline(pid: int, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.set_baseline(db, pid))


@router.post("/projects/{pid}/tasks", status_code=201, responses=ERRORS)
def create_task(pid: int, body: TaskIn, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.create_task(db, pid, body))


@router.patch("/project-tasks/{tid}", responses=ERRORS)
def update_task(tid: int, body: TaskPatch, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.update_task(db, tid, body))


@router.delete("/project-tasks/{tid}", responses=ERRORS)
def delete_task(tid: int, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.delete_task(db, tid))


@router.post("/project-tasks/{tid}/move", responses=ERRORS)
def move_task(tid: int, body: TaskMove, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.move_task(db, tid, body.direction))


@router.patch("/task-replans/{rid}", responses=ERRORS)
def update_replan(rid: int, body: ReplanReason, db: Session = Depends(get_db)) -> dict:
    return _run(lambda: svc.update_replan_reason(db, rid, body.reason))
