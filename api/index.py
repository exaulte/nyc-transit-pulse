"""Vercel serverless entrypoint: exposes the Flask app as `app`."""

import os
import sys
from urllib.parse import parse_qsl, urlencode

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from transit_pulse.app import app  # noqa: E402,F401


class _StripEntrypointPrefix:
    """Let Flask see the original path when Vercel rewrites to this file.

    Depending on the runtime, PATH_INFO can arrive as /api/index.py or
    /api/index/<original path>; strip that prefix so Flask routes match.
    """

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        # The vercel.json rewrite carries the original path in __path,
        # because the rewrite itself replaces PATH_INFO with this file.
        query = parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        carried = [value for key, value in query if key == "__path"]
        if carried:
            environ["PATH_INFO"] = "/" + carried[0].lstrip("/")
            environ["QUERY_STRING"] = urlencode(
                [(key, value) for key, value in query if key != "__path"]
            )
            return self.wsgi_app(environ, start_response)
        path = environ.get("PATH_INFO", "")
        for prefix in ("/api/index.py", "/api/index"):
            if path == prefix:
                environ["PATH_INFO"] = "/"
                break
            if path.startswith(prefix + "/"):
                environ["PATH_INFO"] = path[len(prefix):]
                break
        return self.wsgi_app(environ, start_response)


app.wsgi_app = _StripEntrypointPrefix(app.wsgi_app)
