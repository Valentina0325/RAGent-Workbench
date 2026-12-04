# -*- coding: utf-8 -*-
"""相对日期确定性计算测试（避免 LLM 自行加减天数算错星期）。"""
import datetime

import main

NOW = datetime.datetime(2026, 12, 4, 14, 7, 49)


def test_relative_date_mapping():
    assert main._relative_date_text("大后天是几号？", NOW) == ("大后天", "12月6日，星期日")
    assert main._relative_date_text("后天天气怎么样", NOW) == ("后天", "12月6日，星期日")
    assert main._relative_date_text("明天星期几", NOW) == ("明天", "12月5日，星期六")
    assert main._relative_date_text("今天星期几", NOW)[1] == "12月4日，星期五"
    assert main._relative_date_text("外后天", NOW) == ("外后天", "12月7日，星期一")
    assert main._relative_date_text("番茄可以生吃吗", NOW) == (None, None)


def test_current_time_includes_relative_dates():
    text = main.get_current_time()
    assert "2026年12月04日 星期五" in text
    assert "相对日期" in text and "禁止自行推算" in text
    assert "大后天=" in text and "12月6日 星期日" in text
