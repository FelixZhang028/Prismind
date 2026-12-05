"""预设头像校验、持久化、限频、迁移与数据导出测试。"""

import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import database
from app.quant import accounts, avatars, rate_limit
from app.routes import auth


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "app.db"))
    database.init_db()
    app = FastAPI()
    app.include_router(auth.router)
    with database.get_conn() as conn:
        for uid, name, admin_flag in ((1, "小明", 0), (9, "管理员", 1)):
            conn.execute(
                "INSERT INTO users (id, name, email, password_hash, salt, created_at, is_admin) VALUES (?, ?, ?, 'h', 's', 'now', ?)",
                (uid, name, f"u{uid}@example.test", admin_flag),
            )
    current = {"user": None}

    def as_user(uid):
        with database.get_conn() as conn:
            row = conn.execute(
                "SELECT id, name, email, avatar, created_at, is_admin FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
        current["user"] = auth._user_to_out(row)

    app.dependency_overrides[auth.get_current_user] = lambda: current["user"]
    return TestClient(app), as_user


def avatar_of(uid):
    with database.get_conn() as conn:
        return conn.execute("SELECT avatar FROM users WHERE id = ?", (uid,)).fetchone()["avatar"]


def test_normalize_accepts_valid_presets_and_rejects_arbitrary_values():
    assert avatars.normalize(None) == ""
    assert avatars.normalize("") == ""
    assert avatars.normalize("  ") == ""
    assert avatars.normalize("initial:indigo") == ""
    assert avatars.normalize(" INITIAL : INDIGO ") == ""
    assert avatars.normalize("PRISM:EMERALD") == "prism:emerald"
    assert avatars.normalize("owl:rose") == "owl:rose"

    for bad in (
        "prism",
        "prism:emerald:extra",
        "unknown:indigo",
        "prism:neon",
        "https://example.com/a.png",
        "<svg><script>alert(1)</script></svg>",
        "data:image/png;base64,AAA",
    ):
        with pytest.raises(avatars.AvatarError, match="头像样式和配色"):
            avatars.normalize(bad)


def test_user_can_change_and_reset_avatar_and_invalid_is_rejected(site):
    client, as_user = site
    as_user(1)

    updated = client.post("/api/v1/auth/avatar", json={"avatar": "PRISM:EMERALD"})
    assert updated.status_code == 200
    assert updated.json()["avatar"] == "prism:emerald"
    assert avatar_of(1) == "prism:emerald"

    as_user(1)
    assert client.get("/api/v1/auth/me").json()["avatar"] == "prism:emerald"

    rejected = client.post("/api/v1/auth/avatar", json={"avatar": "bad:value"})
    assert rejected.status_code == 400
    assert "头像样式和配色" in rejected.json()["detail"]
    assert avatar_of(1) == "prism:emerald"

    reset = client.post("/api/v1/auth/avatar", json={"avatar": "initial:indigo"})
    assert reset.status_code == 200 and reset.json()["avatar"] == "" and avatar_of(1) == ""

    client.post("/api/v1/auth/avatar", json={"avatar": "whale:ocean"})
    assert avatar_of(1) == "whale:ocean"
    cleared = client.post("/api/v1/auth/avatar", json={"avatar": ""})
    assert cleared.status_code == 200 and cleared.json()["avatar"] == "" and avatar_of(1) == ""


def test_avatar_changes_are_rate_limited_for_regular_users_only(site, monkeypatch):
    client, as_user = site
    monkeypatch.setenv("FELLOWQUANT_RATE_LIMITS", "on")
    rate_limit.reset()
    pairs = [f"{icon}:{color}" for icon in avatars.ICONS[1:] for color in avatars.COLORS]
    as_user(1)
    for preset in pairs[:20]:
        assert client.post("/api/v1/auth/avatar", json={"avatar": preset}).status_code == 200
        as_user(1)
    # 改成相同的头像不消耗次数
    assert client.post("/api/v1/auth/avatar", json={"avatar": pairs[19]}).status_code == 200
    refused = client.post("/api/v1/auth/avatar", json={"avatar": pairs[20]})
    assert refused.status_code == 429 and "用完" in refused.json()["detail"]

    as_user(9)
    for preset in pairs[:22]:
        assert client.post("/api/v1/auth/avatar", json={"avatar": preset}).status_code == 200
        as_user(9)
    rate_limit.reset()


def test_register_login_and_export_include_avatar(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("FELLOWQUANT_SIGNUP_EMAIL_CODE", "off")
    database.init_db()
    app = FastAPI()
    app.include_router(auth.router)
    client = TestClient(app)

    reg = client.post(
        "/api/v1/auth/register",
        json={"name": "新同学", "email": "new@example.test", "password": "initial-password"},
    )
    assert reg.status_code == 201 and reg.json()["avatar"] == ""

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "new@example.test", "password": "initial-password"},
    )
    assert login.status_code == 200 and login.json()["user"]["avatar"] == ""
    token = login.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    changed = client.post("/api/v1/auth/avatar", json={"avatar": "bull:amber"}, headers=headers)
    assert changed.status_code == 200 and changed.json()["avatar"] == "bull:amber"

    relogin = client.post(
        "/api/v1/auth/login",
        json={"email": "new@example.test", "password": "initial-password"},
    )
    assert relogin.status_code == 200 and relogin.json()["user"]["avatar"] == "bull:amber"

    exported = accounts.export_account(reg.json()["id"])
    assert exported["account"]["avatar"] == "bull:amber"


def test_init_db_migrates_legacy_users_table_with_avatar_column(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            created_at TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            is_admin INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        "INSERT INTO users (name, email, password_hash, salt, created_at) VALUES ('old', 'old@example.test', 'h', 's', 'now')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(database, "DB_PATH", str(db_file))
    database.init_db()

    with database.get_conn() as migrated:
        cols = {row["name"] for row in migrated.execute("PRAGMA table_info(users)")}
        assert "avatar" in cols
        row = migrated.execute("SELECT avatar FROM users WHERE email = 'old@example.test'").fetchone()
        assert row["avatar"] == ""
