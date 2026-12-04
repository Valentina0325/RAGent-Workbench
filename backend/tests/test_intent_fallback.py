# -*- coding: utf-8 -*-
"""意图兜底判定测试：验证非数据问题不会被误判为 CSV 数据分析。"""
import os
import sys

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import main


class TestAnalyzeCsvFallback:
    def test_calendar_and_weather_questions_not_forced(self):
        """日期/农历/天气/常识问题即使含'多少'也不得触发图表。"""
        for msg in [
            '农历是多少',
            '今天农历是多少号',
            '今天天气怎么样',
            '现在几点',
            '今天星期几',
            '你是谁',
            '番茄可以生吃吗',
        ]:
            assert main._should_force_analyze_csv(msg) is False, msg

    def test_data_queries_are_forced(self):
        """明确的数据统计与画图请求必须触发图表。"""
        for msg in [
            '年龄最大的是谁',
            '平均年龄是多少',
            '这份数据里有多少行',
            '画个柱状图',
            '画一张饼图看看分布',
            '统计一下各城市的数量',
        ]:
            assert main._should_force_analyze_csv(msg) is True, msg

    def test_vague_short_followup(self):
        """针对上一轮数据结论的短追问继承数据分析意图。"""
        assert main._should_force_analyze_csv('直接告诉我') is True
        assert main._should_force_analyze_csv('到底是多少') is True

    def test_empty_message(self):
        assert main._should_force_analyze_csv('') is False
