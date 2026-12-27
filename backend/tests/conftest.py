"""Shared test setup.

The unit tests never connect to PostgreSQL or Redis. app.main reads its
settings when imported, so these give it harmless values when there is no
.env (a fresh clone, CI). Real environment variables and .env still win.
"""
import os

os.environ.setdefault("DB_NAME", "unit_tests")
os.environ.setdefault("DB_USER", "unit_tests")
