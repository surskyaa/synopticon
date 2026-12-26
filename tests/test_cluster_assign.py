import json

from synopticon.db import store
from synopticon.web.cluster_assign import preview_cluster_assignment, queue_cluster_assignment


def _db(path, *, syno_person_id=None, width=100):
    conn = store.connect(path)
    now = store.now()
    conn.execute("INSERT INTO cluster_runs (run_id, params_json, created_at) VALUES (1, '{}', ?)", (now,))
    conn.execute(
        "INSERT INTO persons (id, space, name, item_count, show, cover, synced_at, deleted) "
        "VALUES (7, 'shared', 'Настя', 1, 1, NULL, ?, 0)", (now,)
    )
    conn.execute(
        "INSERT INTO photos (id, space, filename, width, height, synced_at, deleted) "
        "VALUES (10, 'shared', 'face.jpg', ?, 100, ?, 0)", (width, now)
    )
    conn.execute(
        "INSERT INTO faces (face_id, space, photo_id, detector, x, y, w, h, pipeline_version, created_at) "
        "VALUES (100, 'shared', 10, 'merged', 10, 10, 20, 20, 'test', ?)", (now,)
    )
    conn.execute("INSERT INTO clusters (run_id, cluster_id, size, mapped_person_id, map_space, vote_fraction, labeled_count, cohesion) VALUES (1, 1716, 1, NULL, NULL, 0.4, 0, 0.4)")
    conn.execute("INSERT INTO cluster_members (run_id, cluster_id, face_id) VALUES (1, 1716, 100)")
    if syno_person_id is not None:
        conn.execute(
            "INSERT INTO syno_faces (space, syno_face_id, photo_id, person_id, name, x1, y1, x2, y2, synced_at) "
            "VALUES ('shared', 900, 10, ?, NULL, 0.1, 0.1, 0.3, 0.3, ?)",
            (syno_person_id, now),
        )
    conn.commit()
    return conn


def test_preview_and_queue_adds_unlabelled_face_once(tmp_path):
    conn = _db(tmp_path / "test.db")
    try:
        preview = preview_cluster_assignment(conn, "shared", 1, 1716, 7)
        assert preview["counts"]["assign"] == 1
        queued = queue_cluster_assignment(conn, "shared", 1, 1716, 7)
        assert queued["created"] == {"assign": 1, "reassign": 0}
        again = preview_cluster_assignment(conn, "shared", 1, 1716, 7)
        assert again["counts"]["already_queued"] == 1
        assert conn.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0] == 1
        assert conn.execute("SELECT action FROM audit_log").fetchone()[0] == "cluster-assign.queue"
    finally:
        conn.close()


def test_existing_other_person_is_queued_as_reassign(tmp_path):
    conn = _db(tmp_path / "test.db", syno_person_id=8)
    try:
        preview = preview_cluster_assignment(conn, "shared", 1, 1716, 7)
        assert preview["counts"]["reassign"] == 1
        queued = queue_cluster_assignment(conn, "shared", 1, 1716, 7)
        assert queued["created"] == {"assign": 0, "reassign": 1}
        row = conn.execute("SELECT kind, payload_json FROM review_queue").fetchone()
        payload = json.loads(row["payload_json"])
        assert row["kind"] == "reassign"
        assert payload["syno_face_id"] == 900
        assert payload["from_person_id"] == 8
    finally:
        conn.close()


def test_missing_photo_dimensions_block_whole_cluster(tmp_path):
    conn = _db(tmp_path / "test.db", width=None)
    try:
        preview = preview_cluster_assignment(conn, "shared", 1, 1716, 7)
        assert preview["counts"]["blocked"] == 1
        try:
            queue_cluster_assignment(conn, "shared", 1, 1716, 7)
        except ValueError as exc:
            assert "no photo dimensions" in str(exc)
        else:
            raise AssertionError("queue should reject a cluster with missing geometry")
        assert conn.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0] == 0
    finally:
        conn.close()


def test_target_already_on_another_face_of_photo_blocks_add(tmp_path):
    conn = _db(tmp_path / "test.db")
    now = store.now()
    try:
        conn.execute(
            "INSERT INTO faces (face_id, space, photo_id, detector, x, y, w, h, pipeline_version, created_at) "
            "VALUES (101, 'shared', 10, 'merged', 50, 10, 20, 20, 'test', ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO syno_faces (space, syno_face_id, photo_id, person_id, name, x1, y1, x2, y2, synced_at) "
            "VALUES ('shared', 901, 10, 7, 'Настя', 0.5, 0.1, 0.7, 0.3, ?)",
            (now,),
        )
        conn.commit()
        preview = preview_cluster_assignment(conn, "shared", 1, 1716, 7)
        assert preview["counts"]["duplicate_target_on_photo"] == 1
        try:
            queue_cluster_assignment(conn, "shared", 1, 1716, 7)
        except ValueError as exc:
            assert "same photo" in str(exc)
        else:
            raise AssertionError("queue should block a duplicate person on the same photo")
        assert conn.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0] == 0
    finally:
        conn.close()
