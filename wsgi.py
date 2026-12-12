"""Production entry point for Render / Gunicorn.

The local app still runs with ``python app.py``.  Gunicorn imports ``app``
below, so startup work (stale-build recovery and the optional GitHub restore)
must happen here as well.
"""
from __future__ import annotations

from app import app, initialise

initialise()

__all__ = ["app"]
