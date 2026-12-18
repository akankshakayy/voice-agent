"""A scratch copy of the database with four test users (admin, second admin, ops, rm) and their sessions."""
import os
import pathlib
import shutil
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]


def setup(src: str, dest: str) -> dict:
    shutil.copy(src, dest)
    os.environ["EKO_DB_PATH"] = dest
    from app import auth, db
    db.reset_connection(dest)
    rm = db.q("""SELECT r.id FROM rms r WHERE EXISTS(SELECT 1 FROM tickets t WHERE t.rm_id=r.id)
               AND EXISTS(SELECT 1 FROM recordings x WHERE x.rm_id=r.id) ORDER BY r.id LIMIT 1""", one=True) \
        or db.q("SELECT id FROM rms ORDER BY id LIMIT 1", one=True)
    # The laptop copy is thin: give the test RM (and one other RM) recordings with a summary, in this scratch copy only
    other = db.q("SELECT id FROM rms WHERE id!=? ORDER BY id LIMIT 1", (rm["id"],), one=True)
    for owner, n in ((rm["id"], 3), ((other or rm)["id"], 2)):
        if db.q("SELECT COUNT(*) AS n FROM recordings WHERE rm_id=?", (owner,), one=True)["n"] < n:
            for r in db.q("SELECT id FROM recordings WHERE rm_id IS NULL AND status='done' ORDER BY id DESC LIMIT ?", (n,)):
                db.x("UPDATE recordings SET rm_id=?, is_csp_call=1, summary=COALESCE(NULLIF(summary,''), ?) WHERE id=?",
                     (owner, "CSP said the wallet top-up of 2000 did not reach; RM will raise a ticket.", r["id"]))
    if other and not db.q("SELECT id FROM tickets WHERE rm_id!=?", (rm["id"],), one=True):
        t = db.q("SELECT id FROM tickets WHERE rm_id=? ORDER BY id LIMIT 1", (rm["id"],), one=True)
        if t and db.q("SELECT COUNT(*) AS n FROM tickets WHERE rm_id=?", (rm["id"],), one=True)["n"] > 1:
            db.x("UPDATE tickets SET rm_id=? WHERE id=?", (other["id"], t["id"]))
    users = {}
    for key, role in (("admin", "admin"), ("admin2", "admin"), ("ops", "ops"), ("rm", "rm"), ("pending", "pending")):
        email = f"assistant-test-{key}@example.invalid"
        u = db.q("SELECT id FROM users WHERE email=?", (email,), one=True)
        uid = u["id"] if u else db.x("INSERT INTO users(email,name,role,rm_id,created_at,email_verified_at) VALUES(?,?,?,?,?,?)",
                                     (email, f"Test {key}", role, rm["id"] if role == "rm" else None, time.time(), time.time()))
        users[key] = {"id": uid, "role": role, "token": auth.create_session(uid)}
    return users
