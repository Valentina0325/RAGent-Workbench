# -*- coding: utf-8 -*-
"""pytest 公共配置：把 backend 目录加入 import 路径"""
import os
import random
import sys

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)
os.chdir(BACKEND_DIR)

import pytest


@pytest.fixture
def auth_headers():
    """提供一个已注册测试用户的 Bearer 令牌，供需要鉴权的接口使用。

    使用 function 作用域：部分旧测试会重建数据库文件，会话级令牌会随之失效。
    """
    import database as db

    username = "__pytest_user__"
    user = db.get_user_by_username(username)
    if not user:
        try:
            phone = "1" + random.choice("3456789") + "".join(random.choices("0123456789", k=9))
            user = db.create_user(username, phone, "pytest-pass-123")
        except ValueError:
            user = db.get_user_by_username(username)
    token = db.create_token(user["id"])
    return {"Authorization": f"Bearer {token}"}
