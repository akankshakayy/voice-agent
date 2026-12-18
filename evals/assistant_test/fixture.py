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
    rm = db.q("SELECT id FROM rms ORDER BY id LIMIT 1", one=True)
    users = {}
    for key, role in (("admin", "admin"), ("admin2", "admin"), ("ops", "ops"), ("rm", "rm"), ("pending", "pending")):
        email = f"assistant-test-{key}@example.invalid"
        u = db.q("SELECT id FROM users WHERE email=?", (email,), one=True)
        uid = u["id"] if u else db.x("INSERT INTO users(email,name,role,rm_id,created_at,email_verified_at) VALUES(?,?,?,?,?,?)",
                                     (email, f"Test {key}", role, rm["id"] if role == "rm" else None, time.time(), time.time()))
        users[key] = {"id": uid, "role": role, "token": auth.create_session(uid)}
    return users
