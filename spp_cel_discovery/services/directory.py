# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Anonymous public metadata reads for administrator configuration only."""

import json
import re
import ssl
import time
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode, urlsplit

_MAX_BYTES = 4 * 1024 * 1024
_TIMEOUT = 5


class DirectoryError(Exception):
    """Safe to report without revealing the configured URL or response."""


def _parse_base(url):
    if not isinstance(url, str) or not url.isascii():
        raise DirectoryError("Configure an HTTPS Discovery URL.")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise DirectoryError("Invalid Discovery host or port.") from None

    # Rebuilding the URL also rejects empty delimiters and characters urlsplit strips.
    authority = f"[{host}]" if ":" in host else host
    if port:
        authority += f":{port}"
    if (
        url != f"https://{authority}{parts.path}"
        or not re.fullmatch(r"[a-z0-9.:-]+", host)
        or not all(host.split("."))
        or not re.fullmatch(r"(/[\w.~-]+)*/?", parts.path)
        or {".", ".."}.intersection(parts.path.split("/"))
    ):
        raise DirectoryError("Configure a plain HTTPS URL without credentials, query or fragment.")
    return host, port or 443, parts.path.rstrip("/")


def validate_base_url(url):
    """Validate a public metadata URL without changing it or connecting to it."""
    _parse_base(url)
    return url


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DirectoryError("Discovery returned duplicate JSON fields.")
    return result


def _invalid_constant(_value):
    raise DirectoryError("Discovery returned a non-JSON number.")


def _read(response, deadline):
    if response.status != 200:
        raise DirectoryError("Discovery did not return a successful result.")
    media_type = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
    if media_type != "application/json" or response.getheader("Content-Encoding", "identity").lower() != "identity":
        raise DirectoryError("Discovery must return uncompressed JSON.")
    size = response.getheader("Content-Length")
    if size is not None and (not size.isdecimal() or int(size) > _MAX_BYTES):
        raise DirectoryError("Invalid Discovery response size.")

    body = bytearray()
    while chunk := response.read1(min(65536, _MAX_BYTES + 1 - len(body))):
        if time.monotonic() > deadline:
            raise DirectoryError("Discovery timed out.")
        body.extend(chunk)
        if len(body) > _MAX_BYTES:
            raise DirectoryError("Discovery response exceeds 4 MiB. Narrow the search by origin.")
    if size is not None and len(body) != int(size):
        raise DirectoryError("Discovery returned an incomplete response.")
    data = json.loads(body.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid_constant)
    if not isinstance(data, dict):
        raise DirectoryError("Discovery must return a JSON object.")
    return data


class Directory:
    """Read only from the operator's fixed directory, never from links in its listings."""

    def __init__(self, base_url):
        self._host, self._port, self._prefix = _parse_base(base_url)

    def catalog(self, origin_id=None, record_id=None):
        params = {"serviceKind": "data-service"}
        if origin_id is not None:
            params["originId"] = origin_id
        if record_id is not None:
            params["recordId"] = record_id
        return self._get("catalog", params)

    def operations(self, record_id):
        return self._get("operations", {"recordId": record_id})

    def _get(self, route, params):
        for value in params.values():
            if (
                not isinstance(value, str)
                or not 1 <= len(value) <= 4096
                or value != value.strip()
                or re.search(r"[\x00-\x1f\x7f]", value)
            ):
                raise DirectoryError("Invalid Discovery filter.")
        try:
            path = f"{self._prefix}/v1/{route}?{urlencode(params)}"
            # A fresh direct connection has no proxy, cookie jar, netrc or redirect handler.
            deadline = time.monotonic() + _TIMEOUT
            with closing(
                HTTPSConnection(self._host, self._port, timeout=_TIMEOUT, context=ssl.create_default_context())
            ) as conn:
                conn.request("GET", path, headers={"Accept": "application/json"})
                with conn.getresponse() as response:
                    return _read(response, deadline)
        except (HTTPException, OSError, ValueError, RecursionError):
            raise DirectoryError("Discovery is unavailable or returned invalid JSON.") from None
