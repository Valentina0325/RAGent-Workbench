# -*- coding: utf-8 -*-
"""用户注册登录（用户名 + 手机号 + 密码）与多用户数据隔离测试。"""
import random
import secrets

import pytest
from fastapi.testclient import TestClient

import database as db
import main


def random_phone() -> str:
    """生成符合规则的测试手机号：1 + [3-9] + 9 位数字。"""
    return "1" + random.choice("3456789") + "".join(random.choices("0123456789", k=9))


@pytest.fixture
def two_users():
    """创建两个互不相关的用户，返回客户端、凭据、用户、令牌头；结束后清理测试数据。"""
    suffix = secrets.token_hex(4)
    credentials = [
        (f"auth_a_{suffix}", random_phone(), "Passw0rd!"),
        (f"auth_b_{suffix}", random_phone(), "Passw0rd!"),
    ]
    users = [db.create_user(name, phone, password) for name, phone, password in credentials]
    tokens = [db.create_token(user["id"]) for user in users]
    headers = [{"Authorization": f"Bearer {token}"} for token in tokens]
    client = TestClient(main.app)
    yield client, credentials, users, headers

    for user in users:
        for session in db.list_sessions(user["id"]):
            db.delete_session(session["id"], user["id"])
        for file in db.list_csv_files(user["id"]):
            db.delete_csv_file(file["id"], user["id"])
        for kb in db.list_kb_meta(user["id"]):
            try:
                main.chroma_client.delete_collection(kb["name"])
            except Exception:
                pass
            db.delete_kb(kb["name"], user["id"])
        with db._connect() as conn:
            conn.execute("DELETE FROM users WHERE id=?", (user["id"],))


def test_register_login_logout_and_relogin(two_users):
    client, credentials, _, _ = two_users
    username, phone, password = credentials[0]

    # 未注册账号提示先注册；密码错误与手机号不匹配分别提示
    unregistered = client.post("/auth/login", json={
        "username": f"not_exist_{secrets.token_hex(3)}", "phone": random_phone(), "password": "wrong",
    })
    assert unregistered.status_code == 404
    assert "注册" in unregistered.json()["detail"]

    wrong_pwd = client.post("/auth/login", json={"username": username, "phone": phone, "password": "wrong"})
    assert wrong_pwd.status_code == 401
    assert "密码" in wrong_pwd.json()["detail"]

    wrong_phone = client.post("/auth/login", json={
        "username": username, "phone": random_phone(), "password": password,
    })
    assert wrong_phone.status_code == 401
    assert "手机号" in wrong_phone.json()["detail"]

    # 重复用户名不能注册
    assert client.post("/auth/register", json={
        "username": username, "phone": random_phone(), "password": password,
    }).status_code == 400

    first = client.post("/auth/login", json={"username": username, "phone": phone, "password": password})
    assert first.status_code == 200
    token1 = first.json()["token"]
    h1 = {"Authorization": f"Bearer {token1}"}
    me = client.get("/auth/me", headers=h1).json()["user"]
    assert me["username"] == username and me["phone"] == phone

    # 退出后旧令牌失效，再次登录获得新令牌
    assert client.post("/auth/logout", headers=h1).status_code == 200
    assert client.get("/auth/me", headers=h1).status_code == 401
    second = client.post("/auth/login", json={"username": username, "phone": phone, "password": password})
    assert second.status_code == 200
    assert second.json()["token"] != token1


def test_phone_format_and_uniqueness(two_users):
    client, credentials, _, _ = two_users
    _, used_phone, password = credentials[0]

    # 位数不足 / 非法号段 / 缺少字段都要被拒绝
    for bad in ("1380013800", "12345678901", "1380013800a", ""):
        resp = client.post("/auth/register", json={
            "username": f"bad_{secrets.token_hex(3)}", "phone": bad, "password": password,
        })
        assert resp.status_code == 400
        assert "手机号" in resp.json()["detail"]

    missing = client.post("/auth/register", json={
        "username": f"bad_{secrets.token_hex(3)}", "password": password,
    })
    assert missing.status_code == 422

    duplicate = client.post("/auth/register", json={
        "username": f"dup_{secrets.token_hex(3)}", "phone": used_phone, "password": password,
    })
    assert duplicate.status_code == 400
    assert "已被注册" in duplicate.json()["detail"]

    assert db.normalize_phone(" 13900139000 ") == "13900139000"


def test_bind_phone_for_legacy_account(two_users):
    client, credentials, users, _ = two_users
    username, bound_phone, password = credentials[0]

    # 模拟升级前创建的老账号：有用户名密码但没有手机号
    legacy_name = f"legacy_{secrets.token_hex(3)}"
    legacy = db.create_user(legacy_name, random_phone(), password)
    with db._connect() as conn:
        conn.execute("UPDATE users SET phone='' WHERE id=?", (legacy["id"],))
    users.append(legacy)  # 加入 fixture 清理列表

    payload = {"username": legacy_name, "phone": random_phone(), "password": password}
    before = client.post("/auth/login", json=payload)
    assert before.status_code == 409
    assert "绑定" in before.json()["detail"]

    invalid = client.post("/auth/bind-phone", json={**payload, "phone": "12345"})
    assert invalid.status_code == 400
    duplicate = client.post("/auth/bind-phone", json={**payload, "phone": bound_phone})
    assert duplicate.status_code == 400
    assert "已被注册" in duplicate.json()["detail"]

    new_phone = random_phone()
    bound = client.post("/auth/bind-phone", json={**payload, "phone": new_phone})
    assert bound.status_code == 200
    assert bound.json()["user"]["phone"] == new_phone
    assert client.post("/auth/login", json={
        "username": legacy_name, "phone": new_phone, "password": password,
    }).status_code == 200


def test_unauthorized_access_denied(two_users):
    client, _, _, _ = two_users
    assert client.get("/db/sessions").status_code == 401
    assert client.get("/db/sessions", headers={"Authorization": "Bearer invalid-token"}).status_code == 401
    assert client.get("/kb/list").status_code == 401
    assert client.get("/auth/me").status_code == 401


def test_session_data_isolated_and_survives_relogin(two_users):
    client, credentials, _, headers = two_users
    ha, hb = headers
    session_id = f"s-iso-{secrets.token_hex(4)}"

    assert client.post("/db/sessions", json={"id": session_id, "title": "甲的私密会话"},
                       headers=ha).status_code == 200
    client.post(f"/db/sessions/{session_id}/messages", json={
        "id": "m-iso-1", "role": "user", "content": "只有甲能看到", "type": "text",
    }, headers=ha)

    # 乙看不到甲的会话，也读不到消息
    assert all(s["id"] != session_id for s in client.get("/db/sessions", headers=hb).json()["sessions"])
    assert client.get(f"/db/sessions/{session_id}/messages", headers=hb).json()["messages"] == []

    # 甲重新登录（新令牌）后历史数据仍在
    username, phone, password = credentials[0]
    token = client.post("/auth/login", json={
        "username": username, "phone": phone, "password": password,
    }).json()["token"]
    h_new = {"Authorization": f"Bearer {token}"}
    restored = client.get(f"/db/sessions/{session_id}/messages", headers=h_new).json()["messages"]
    assert len(restored) == 1 and restored[0]["content"] == "只有甲能看到"


def test_csv_and_report_isolated(two_users):
    client, _, _, headers = two_users
    ha, hb = headers
    file_id = f"f-iso-{secrets.token_hex(4)}"

    client.post("/db/csv-files", json={
        "id": file_id, "name": "甲的数据.csv", "headers": ["x"], "rows": [{"x": 1}],
    }, headers=ha)
    client.post(f"/db/reports/{file_id}", json={"content": "甲的专属报告"}, headers=ha)

    assert any(f["id"] == file_id for f in client.get("/db/csv-files", headers=ha).json()["files"])
    assert not any(f["id"] == file_id for f in client.get("/db/csv-files", headers=hb).json()["files"])
    assert client.get(f"/db/reports/{file_id}", headers=hb).json()["content"] is None
    assert client.get(f"/db/reports/{file_id}", headers=ha).json()["content"] == "甲的专属报告"


def test_knowledge_base_isolated(two_users):
    client, _, _, headers = two_users
    ha, hb = headers
    kb_name = f"隔离测试库_{secrets.token_hex(3)}"

    assert client.post("/kb/create", json={"name": kb_name}, headers=ha).status_code == 200
    names_a = [kb["name"] for kb in client.get("/kb/list", headers=ha).json()["kbs"]]
    names_b = [kb["name"] for kb in client.get("/kb/list", headers=hb).json()["kbs"]]
    assert kb_name in names_a and kb_name not in names_b

    # 同一名称在不同用户下对应不同的 ChromaDB 集合
    user_a_id = db.get_user_by_token(ha["Authorization"].replace("Bearer ", "", 1))["id"]
    user_b_id = db.get_user_by_token(hb["Authorization"].replace("Bearer ", "", 1))["id"]
    assert main.KBManager._safe_name(kb_name, user_a_id) != main.KBManager._safe_name(kb_name, user_b_id)
