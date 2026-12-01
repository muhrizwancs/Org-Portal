"""Production entry point:  gunicorn -w 2 -b 0.0.0.0:8000 wsgi:app

`python app.py` connects to MongoDB and seeds data in its __main__ block, which gunicorn never runs.
This module does the same start-up work (including refusing to start with an unsafe config), then
exposes the Flask `app`.
"""
import sys

import app as portal

_errors, _warnings = portal.check_config()
for _w in _warnings:
    print(f"[!] {_w}", file=sys.stderr)
if _errors:
    for _e in _errors:
        print(f"[x] {_e}", file=sys.stderr)
    raise SystemExit(1)

portal.init_db()
app = portal.app
