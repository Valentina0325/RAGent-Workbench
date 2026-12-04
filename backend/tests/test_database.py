"""
数据库持久化层测试
覆盖：建表、会话/消息、CSV、AI 报告、知识库元数据的增删改查，以及 REST 接口连通性。
使用独立临时数据库，不污染实际业务数据。
"""
import os
import tempfile

import pytest


@pytest.fixture(scope="module", autouse=True)
def isolated_db():
    """把 database.DB_PATH 指向临时文件，测试结束删除。"""
    import database as db
    original = db.DB_PATH
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.remove(path)
    db.DB_PATH = path
    db.init_db()
    yield path
    db.DB_PATH = original
    if os.path.exists(path):
        os.remove(path)


class TestSessionPersistence:
    def test_create_and_list(self):
        import database as db
        db.create_session("s-test-1", "测试会话", created_at=1000)
        sessions = db.list_sessions()
        assert any(s["id"] == "s-test-1" and s["title"] == "测试会话" for s in sessions)

    def test_rename_and_touch(self):
        import database as db
        db.rename_session("s-test-1", "改名后", updated_at=2000)
        s = db.get_session("s-test-1")
        assert s["title"] == "改名后"
        assert s["updated_at"] == 2000
        db.touch_session("s-test-1", updated_at=3000)
        assert db.get_session("s-test-1")["updated_at"] == 3000

    def test_messages_roundtrip(self):
        import database as db
        db.insert_message("s-test-1", {
            "id": "m-1", "role": "user", "content": "问题", "type": "text",
            "timestamp": 1234, "sources": [{"title": "文档A"}], "intent": "rag",
        })
        msgs = db.list_messages("s-test-1")
        assert len(msgs) == 1
        assert msgs[0]["content"] == "问题"
        assert msgs[0]["meta"]["sources"][0]["title"] == "文档A"
        assert msgs[0]["meta"]["intent"] == "rag"

    def test_replace_messages(self):
        import database as db
        db.replace_messages("s-test-1", [
            {"id": "m-2", "role": "user", "content": "新1", "timestamp": 1},
            {"id": "m-3", "role": "assistant", "content": "新2", "timestamp": 2},
        ])
        msgs = db.list_messages("s-test-1")
        assert [m["content"] for m in msgs] == ["新1", "新2"]

    def test_cascade_delete(self):
        import database as db
        db.delete_session("s-test-1")
        assert db.get_session("s-test-1") is None
        assert db.list_messages("s-test-1") == []


class TestCSVAndReport:
    def test_csv_upsert_and_list(self):
        import database as db
        db.upsert_csv_file("f-t1", "数据.csv", ["姓名", "年龄"], [{"姓名": "张三", "年龄": 20}])
        files = db.list_csv_files()
        f = next(x for x in files if x["id"] == "f-t1")
        assert f["name"] == "数据.csv"
        assert f["headers"] == ["姓名", "年龄"]
        assert f["rows"][0]["年龄"] == 20

    def test_report_save_get_delete(self):
        import database as db
        db.save_report("f-t1", "这是分析报告")
        assert db.get_report("f-t1") == "这是分析报告"
        assert any(r["file_id"] == "f-t1" for r in db.list_reports())
        db.delete_report("f-t1")
        assert db.get_report("f-t1") is None

    def test_report_cascade(self):
        import database as db
        db.save_report("f-t1", "级联测试")
        db.delete_csv_file("f-t1")
        assert db.get_report("f-t1") is None


class TestKBMeta:
    def test_kb_and_document(self):
        import database as db
        db.upsert_kb("kbt", "测试库", 5)
        assert any(k["name"] == "kbt" and k["chunk_count"] == 5 for k in db.list_kb_meta())
        db.upsert_kb_document("doc-t1", "kbt", "a.pdf", 5)
        docs = db.list_kb_documents("kbt")
        assert len(docs) == 1 and docs[0]["source"] == "a.pdf"
        db.delete_kb("kbt")
        assert db.list_kb_documents("kbt") == []


class TestDBRestAPI:
    @classmethod
    def setup_class(cls):
        from fastapi.testclient import TestClient
        import main
        cls.client = TestClient(main.app)

    def test_db_session_endpoints(self, auth_headers):
        c = self.client
        assert c.post("/db/sessions", json={"id": "api-s1", "title": "接口测试"},
                      headers=auth_headers).status_code == 200
        assert any(s["id"] == "api-s1" for s in
                   c.get("/db/sessions", headers=auth_headers).json()["sessions"])
        c.post("/db/sessions/api-s1/messages", json={
            "id": "api-m1", "role": "user", "content": "你好", "type": "text",
            "timestamp": 1, "extra": {"intent": "chat"},
        }, headers=auth_headers)
        msgs = c.get("/db/sessions/api-s1/messages", headers=auth_headers).json()["messages"]
        assert msgs[0]["meta"]["intent"] == "chat"
        assert c.delete("/db/sessions/api-s1", headers=auth_headers).status_code == 200

    def test_db_csv_and_report_endpoints(self, auth_headers):
        c = self.client
        c.post("/db/csv-files", json={
            "id": "api-f1", "name": "api.csv", "headers": ["x"], "rows": [{"x": 1}],
        }, headers=auth_headers)
        assert any(f["id"] == "api-f1" for f in
                   c.get("/db/csv-files", headers=auth_headers).json()["files"])
        c.post("/db/reports/api-f1", json={"content": "接口报告"}, headers=auth_headers)
        assert c.get("/db/reports/api-f1", headers=auth_headers).json()["content"] == "接口报告"
        c.delete("/db/reports/api-f1", headers=auth_headers)
        c.delete("/db/csv-files/api-f1", headers=auth_headers)

    def test_health_reports_sqlite(self):
        assert self.client.get("/").json()["database"] == "sqlite"
