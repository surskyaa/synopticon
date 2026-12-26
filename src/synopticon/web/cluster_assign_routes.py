"""HTTP API for previewing and queueing whole-cluster person assignments."""
from __future__ import annotations

from typing import Callable

from ..db import Connection
from .cluster_assign import preview_cluster_assignment, queue_cluster_assignment


def register_cluster_assign_routes(app, conn: Callable[[], Connection]) -> None:
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool

    def _args(body):
        space = str(body.get("space") or "").strip()
        if space not in ("personal", "shared"):
            raise ValueError("space must be personal or shared")
        values = (body.get("run_id"), body.get("cluster_id"), body.get("person_id"))
        if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in values):
            raise ValueError("run_id, cluster_id and person_id must be positive integers")
        return space, *values

    async def _run(body, fn):
        try:
            args = _args(body)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)

        def work():
            c = conn()
            try:
                return fn(c, *args)
            finally:
                c.close()

        try:
            return await run_in_threadpool(work)
        except LookupError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)

    @app.post("/api/cluster-assign/preview")
    async def api_cluster_assign_preview(request: Request):
        return await _run(await request.json(), preview_cluster_assignment)

    @app.post("/api/cluster-assign/queue")
    async def api_cluster_assign_queue(request: Request):
        body = await request.json()
        if body.get("confirm") is not True:
            return JSONResponse({"error": "Explicit confirmation required", "requirement": "confirm"}, status_code=428)
        return await _run(body, queue_cluster_assignment)
    @app.get("/api/cluster-assign/options")
    def api_cluster_assign_options(space: str = "shared"):
        if space not in ("personal", "shared"):
            return JSONResponse({"error": "space must be personal or shared"}, status_code=422)
        c = conn()
        try:
            run = c.execute(
                "SELECT MAX(cm.run_id) AS run_id FROM cluster_members cm "
                "JOIN faces f ON f.face_id = cm.face_id WHERE f.space = ?",
                (space,),
            ).fetchone()
            run_id = int(run["run_id"]) if run and run["run_id"] is not None else None
            clusters = []
            if run_id is not None:
                clusters = [
                    dict(row) for row in c.execute(
                        "SELECT cluster_id, size, mapped_person_id, map_space, "
                        "vote_fraction, labeled_count, cohesion FROM clusters c "
                        "WHERE run_id = ? AND EXISTS ("
                        "SELECT 1 FROM cluster_members cm JOIN faces f ON f.face_id = cm.face_id "
                        "WHERE cm.run_id = c.run_id AND cm.cluster_id = c.cluster_id AND f.space = ?"
                        ") ORDER BY size DESC",
                        (run_id, space),
                    ).fetchall()
                ]
            people = [
                dict(row) for row in c.execute(
                    "SELECT id, name, item_count FROM persons "
                    "WHERE space = ? AND deleted = 0 ORDER BY name, item_count DESC",
                    (space,),
                ).fetchall()
            ]
            return {"space": space, "run_id": run_id, "clusters": clusters, "persons": people}
        finally:
            c.close()
