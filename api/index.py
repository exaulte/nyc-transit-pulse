"""Vercel serverless entrypoint: exposes the Flask app as `app`."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from transit_pulse.app import app  # noqa: E402,F401
