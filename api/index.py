"""Vercel entrypoint.

Vercel's Python runtime imports this file and looks for a WSGI callable
named ``app``. We just re-export the Flask app from the project root.

Keep this file tiny — anything heavy (DB connections, seeding) belongs
behind the INIT_DB guard in app.py, not at import time.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import app  # noqa: E402,F401
