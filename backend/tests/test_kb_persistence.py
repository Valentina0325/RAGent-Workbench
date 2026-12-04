# -*- coding: utf-8 -*-
"""知识库归属持久化回归测试：重启/迁移不得覆盖已归属用户的知识库。"""
import re
import database as db
import main


class TestKBNameCodecWithUser:
    def test_user_prefix_roundtrip(self):
        uid = "u_e48c630a80c59dcb"
        for name in ["RAG", "我的知识库", "test-kb_1"]:
            safe = main.KBManager._safe_name(name, uid)
            assert main.KBManager._display_name(safe, uid) == name

    def test_legacy_does_not_claim_user_collection(self):
        """legacy 用户不能把带真实用户前缀的集合认成自己的旧集合。"""
        uid = "u_e48c630a80c59dcb"
        safe = main.KBManager._safe_name("RAG", uid)
        assert main.KBManager._display_name(safe, db.LEGACY_USER_ID) is None

    def test_wrong_user_cannot_claim_collection(self):
        uid = "u_e48c630a80c59dcb"
        other = "u_d5f5d648b5e4603b"
        safe = main.KBManager._safe_name("RAG", uid)
        assert main.KBManager._display_name(safe, other) is None


class TestInsertIfMissing:
    def test_insert_if_missing_does_not_overwrite_owner(self, tmp_path, monkeypatch):
        """孤儿登记函数遇到已存在集合时必须跳过，不得改写 user_id。"""
        monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kb.db"))
        db.init_db()
        name = "u-u_e48c630a80c59dcb-RAG"
        db.insert_kb_if_missing(name, "RAG", 11, "u_e48c630a80c59dcb")

        # 再次以 legacy 身份登记（模拟旧迁移逻辑的调用）
        inserted = db.insert_kb_if_missing(name, "RAG", 99, db.LEGACY_USER_ID)
        assert inserted is False
        rows = db.list_kb_meta("u_e48c630a80c59dcb")
        assert any(r["name"] == name and r["chunk_count"] == 11 for r in rows)
        assert not any(r["name"] == name for r in db.list_kb_meta(db.LEGACY_USER_ID))

    def test_upsert_still_updates_same_user(self, tmp_path, monkeypatch):
        """同一用户重复上传仍走 upsert，正常更新分片数。"""
        monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kb.db"))
        db.init_db()
        name = "u-u_e48c630a80c59dcb-RAG"
        db.upsert_kb(name, "RAG", 11, "u_e48c630a80c59dcb")
        db.upsert_kb(name, "RAG", 15, "u_e48c630a80c59dcb")
        rows = db.list_kb_meta("u_e48c630a80c59dcb")
        assert len(rows) == 1 and rows[0]["chunk_count"] == 15
