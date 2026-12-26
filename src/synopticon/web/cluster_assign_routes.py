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