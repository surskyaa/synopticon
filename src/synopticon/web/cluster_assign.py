"""Cluster-to-person assignment: preview and queue a whole cluster safely.

This feature deliberately queues normal assign/reassign review rows;
the existing Apply controls remain the only path that writes to Synology.
"""
from __future__ import annotations

import json
from typing import Any

from .. import audit
from ..db import Connection, store
from ..review import queries


def _cluster_rows(conn: Connection, space: str, run_id: int, cluster_id: int):
    cluster = conn.execute(
        "SELECT run_id, cluster_id, size, mapped_person_id, map_space, "
        "vote_fraction, labeled_count, cohesion FROM clusters "
        "WHERE run_id = ? AND cluster_id = ?",
        (run_id, cluster_id),
    ).fetchone()
    if cluster is None:
        return None, []
    rows = conn.execute(
        "SELECT f.face_id, f.photo_id, f.x, f.y, f.w, f.h, "
        "p.width, p.height, p.filename, p.time "
        "FROM cluster_members cm "
        "JOIN faces f ON f.face_id = cm.face_id "
        "JOIN photos p ON p.space = f.space AND p.id = f.photo_id "
        "WHERE cm.run_id = ? AND cm.cluster_id = ? AND f.space = ? "
        "AND p.deleted = 0 ORDER BY f.photo_id, f.face_id",
        (run_id, cluster_id, space),
    ).fetchall()
    return cluster, rows


def _plan(conn: Connection, space: str, run_id: int, cluster_id: int, person_id: int):
    target = conn.execute(
        "SELECT id, name, deleted FROM persons WHERE space = ? AND id = ?",
        (space, person_id),
    ).fetchone()
    if target is None or target["deleted"]:
        raise LookupError(f"person {person_id} is not present in the {space} space")
    cluster, rows = _cluster_rows(conn, space, run_id, cluster_id)
    if cluster is None:
        raise LookupError(f"cluster {cluster_id} in run {run_id} was not found")
    if not rows:
        raise ValueError("cluster has no live faces in the selected space")

    # Approved single-face decisions are human choices; do not silently overwrite
    # a conflicting one or create a duplicate if the user repeats the action.
    approved = {}
    for queued in conn.execute(
        "SELECT kind, payload_json FROM review_queue "
        "WHERE status = 'approved' AND kind IN ('assign','low_confidence','reassign')"
    ):
        try:
            payload = json.loads(queued["payload_json"])
            fid = int(payload["face_id"])
            approved[fid] = payload
        except (TypeError, ValueError, KeyError):
            continue

    by_photo = {}
    target_syno_faces = {}
    for photo_id in sorted({int(r["photo_id"]) for r in rows}):
        by_photo[photo_id] = queries.photo_syno_match(conn, space, photo_id)
        target_syno_faces[photo_id] = {
            int(sf["syno_face_id"]) for sf in conn.execute(
                "SELECT syno_face_id FROM syno_faces WHERE space = ? AND photo_id = ? AND person_id = ?",
                (space, photo_id, person_id),
            ).fetchall()
        }

    plan = []
    for row in rows:
        fid, photo_id = int(row["face_id"]), int(row["photo_id"])
        width, height = row["width"], row["height"]
        queued = approved.get(fid)
        if queued is not None:
            action = "already_queued" if (
                queued.get("space") == space and queued.get("person_id") == person_id
            ) else "queued_conflict"
            match, bbox = None, None
        elif not width or not height:
            action, match, bbox = "blocked", None, None
        else:
            match = by_photo[photo_id].get(fid)
            bbox = [
                float(row["x"]) / float(width),
                float(row["y"]) / float(height),
                (float(row["x"]) + float(row["w"])) / float(width),
                (float(row["y"]) + float(row["h"])) / float(height),
            ]
            matched_syno_id = match.get("syno_face_id") if match is not None else None
            target_on_other_face = any(
                syno_id != matched_syno_id for syno_id in target_syno_faces[photo_id]
            )
            if match is not None and match["person_id"] == person_id:
                action = "already_target"
            elif target_on_other_face:
                # Synology cannot safely hold the same person twice on one photo.
                action = "duplicate_target_on_photo"
            elif match is not None and match["person_id"] is not None:
                action = "reassign"
            else:
                action = "assign"
        plan.append({
            "face_id": fid, "photo_id": photo_id, "filename": row["filename"],
            "time": row["time"], "action": action, "bbox_normalized": bbox,
            "match": match,
        })
    return target, cluster, plan


def preview_cluster_assignment(conn: Connection, space: str, run_id: int, cluster_id: int, person_id: int) -> dict[str, Any]:
    target, cluster, plan = _plan(conn, space, run_id, cluster_id, person_id)
    counts = {key: sum(1 for item in plan if item["action"] == key)
              for key in ("assign", "reassign", "already_target", "already_queued", "queued_conflict", "duplicate_target_on_photo", "blocked")}
    return {
        "space": space, "run_id": run_id, "cluster_id": cluster_id,
        "cluster_size": int(cluster["size"]), "person_id": int(target["id"]),
        "person_name": target["name"] or "", "counts": counts,
        "total_live_faces": len(plan),
        "items": [{k: v for k, v in item.items() if k not in ("bbox_normalized", "match")} for item in plan[:100]],
    }


def queue_cluster_assignment(conn: Connection, space: str, run_id: int, cluster_id: int, person_id: int) -> dict[str, Any]:
    """Atomically queue every safe face; never duplicate an already-target face."""
    target, cluster, plan = _plan(conn, space, run_id, cluster_id, person_id)
    blocked = [item for item in plan if item["action"] in ("blocked", "queued_conflict", "duplicate_target_on_photo")]
    if blocked:
        no_geometry = sum(1 for item in blocked if item["action"] == "blocked")
        conflicts = sum(1 for item in blocked if item["action"] == "queued_conflict")
        duplicate_photo = sum(1 for item in blocked if item["action"] == "duplicate_target_on_photo")
        reasons = []
        if no_geometry:
            reasons.append(f"{no_geometry} face(s) have no photo dimensions")
        if conflicts:
            reasons.append(f"{conflicts} face(s) have approved assignments to another person")
        if duplicate_photo:
            reasons.append(f"{duplicate_photo} face(s) would duplicate the target person on the same photo")
        raise ValueError("; ".join(reasons) + "; resolve these before queuing")

    now = store.now()
    created = {"assign": 0, "reassign": 0}
    skipped = 0
    for item in plan:
        action = item["action"]
        if action in ("already_target", "already_queued"):
            skipped += 1
            continue
        payload = {
            "face_id": item["face_id"], "photo_id": item["photo_id"],
            "space": space, "person_id": person_id,
            "person_name": target["name"] or None,
            "bbox_normalized": item["bbox_normalized"],
            "confidence": None, "manual_target": True,
            "source": "cluster-assign", "run_id": run_id, "cluster_id": cluster_id,
        }
        kind = "assign"
        match = item["match"]
        if action == "reassign":
            kind = "reassign"
            payload.update({
                "syno_face_id": match["syno_face_id"],
                "from_person_id": match["person_id"],
                "from_person_name": match["name"],
            })
        cur = conn.execute(
            "INSERT INTO review_queue (run_id, kind, payload_json, confidence, "
            "status, decided_at, decided_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (run_id, kind, json.dumps(payload), None, "approved", now, "cluster-assign", now),
        )
        created[kind] += 1
        queries._supersede_face_rows(conn, item["face_id"], int(cur.lastrowid))

    audit.record(
        conn,
        action="cluster-assign.queue",
        params={
            "space": space, "run_id": run_id, "cluster_id": cluster_id,
            "person_id": person_id, "created": created, "already_target": skipped,
        },
        response={"queued": created["assign"] + created["reassign"]},
        success=True,
    )
    return {
        "ok": True, "space": space, "run_id": run_id, "cluster_id": cluster_id,
        "person_id": person_id, "person_name": target["name"] or "",
        "created": created, "already_target": skipped,
        "queued": created["assign"] + created["reassign"],
    }
