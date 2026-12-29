"""需要 Django 配置和隔离的 PostgreSQL 测试库。"""
import unittest

from django.apps import apps

if not apps.ready:
    raise unittest.SkipTest("请使用 python manage.py test tests.integration 运行。")
