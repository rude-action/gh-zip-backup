"""Test doubles for the requests layer and tarball fixtures."""

from __future__ import annotations

import io
import json
import tarfile


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, content=b"", headers=None):
        self.status_code = status_code
        self._json = json_data
        if json_data is not None and not content:
            content = json.dumps(json_data).encode()
        self.content = content if isinstance(content, bytes) else content.encode()
        self.headers = headers or {}

    @property
    def ok(self):
        return self.status_code < 400

    @property
    def text(self):
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        if self._json is None:
            raise ValueError("no json body")
        return self._json

    def iter_content(self, chunk_size=8192):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start:start + chunk_size]

    def close(self):
        pass


class FakeSession:
    """Routes URLs to canned responses.

    A route value may be:
    - a callable: called with the request kwargs, returns a FakeResponse
      (raising from the callable simulates network errors)
    - a list of FakeResponse: consumed in order; the last one repeats forever
    - a single FakeResponse: returned for every call

    Unrouted URLs return HTTP 404.
    """

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.headers = {}
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append(dict(kwargs, method=method, url=url))
        handler = self.routes.get(url)
        if handler is None:
            return FakeResponse(status_code=404, json_data={"message": "Not Found"})
        if callable(handler):
            return handler(**kwargs)
        if isinstance(handler, list):
            return handler.pop(0) if len(handler) > 1 else handler[0]
        return handler


def make_tar_gz(prefix, files):
    """Build an in-memory GitHub-style tarball.

    `files` maps relative paths to (data_bytes, unix_mode), placed under a
    single top-level `prefix/` directory like real GitHub tarballs.
    """
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for path, (data, mode) in files.items():
            info = tarfile.TarInfo(f"{prefix}/{path}")
            info.size = len(data)
            info.mode = mode
            info.mtime = 1600000000
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()
