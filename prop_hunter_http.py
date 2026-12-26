#!/usr/bin/env python3
"""Lightweight HTTP helper for PROP HUNTER.

Order:
1) requests for normal public APIs/pages
2) optional curl_cffi transport fallback only when no HTTP response exists
   due to a genuine connection or timeout error

This helper never retries an HTTP response through browser impersonation and
is not a CAPTCHA/login/geo-bypass mechanism. Playwright remains a source-local
last fallback where the existing collector already supports it.
"""
from __future__ import annotations

import atexit
import json
from threading import Lock
from typing import Any, Dict, Optional

import requests as _requests

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


HARD_DENIAL_STATUSES = frozenset({401, 402, 403, 406, 429})

# Fixed-size process-local counters only. Neither request arguments, source
# URLs, headers nor response bodies are recorded. A 2xx is a transport result,
# not evidence of a usable record, verified quote or completed import.
_COUNTER_KEYS = ("attempts", "http_2xx", "http_refused", "http_other",
                 "unknown_status", "exceptions", "exceptions_without_response")
_TRANSPORT_COUNTS = {
    name: dict.fromkeys(_COUNTER_KEYS, 0) for name in ("requests", "curl_cffi")
}
_COUNTER_LOCK = Lock()


def _record_transport(transport, response, *, raised=False):
    try:
        status = getattr(response, "status_code", None)
    except Exception:
        status = None
    with _COUNTER_LOCK:
        counters = _TRANSPORT_COUNTS[transport]
        counters["attempts"] += 1
        if raised:
            counters["exceptions"] += 1
            if response is None:
                counters["exceptions_without_response"] += 1
                return
        if type(status) is not int or not 100 <= status <= 599:
            counters["unknown_status"] += 1
        elif status in HARD_DENIAL_STATUSES:
            counters["http_refused"] += 1
        elif 200 <= status < 300:
            counters["http_2xx"] += 1
        else:
            counters["http_other"] += 1


def _transport_call(transport, request, *args, **kwargs):
    """Observe precisely one existing transport invocation, unchanged."""
    try:
        response = request(*args, **kwargs)
    except Exception as exc:
        try:
            attached = getattr(exc, "response", None)
        except Exception:
            attached = None
        _record_transport(transport, attached, raised=True)
        raise
    _record_transport(transport, response)
    return response


def _transport_summary():
    with _COUNTER_LOCK:
        counts = {name: dict(values) for name, values in _TRANSPORT_COUNTS.items()}
    return {"scope": "shared_http_helper_only", "parsed_rows": "unknown",
            "transports": counts}


def _emit_transport_summary():
    summary = _transport_summary()
    if not any(row["attempts"] for row in summary["transports"].values()):
        return
    try:
        print("PH_HTTP_TRANSPORT_SUMMARY " + json.dumps(summary, sort_keys=True), flush=True)
    except Exception:
        # A closed log stream must not affect the collector's exit status.
        pass


# One aggregate per normal process exit (no extra request, DB or file write).
atexit.register(_emit_transport_summary)


def get(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 25,
    allow_curl_fallback: bool = True,
):
    """GET a public resource, falling back to curl_cffi only after a transport failure.

    Every HTTP response is returned unchanged, including hard denials. A
    server response must never be bypassed with a different fingerprint.
    """
    hdr = dict(DEFAULT_HEADERS)
    if headers:
        hdr.update(headers)
    first_exc = None
    try:
        resp = _transport_call("requests", _requests.get, url, params=params, headers=hdr, timeout=timeout)
        try:
            setattr(resp, "_ph_transport", "requests")
        except Exception:
            pass
        return resp
    except (_requests.exceptions.ConnectionError, _requests.exceptions.Timeout) as exc:
        # An exception carrying an HTTP response is not a transport-only error.
        if getattr(exc, "response", None) is not None:
            return exc.response
        if isinstance(exc, (_requests.exceptions.SSLError, _requests.exceptions.ProxyError)):
            raise
        first_exc = exc
        if not allow_curl_fallback:
            raise

    try:
        from curl_cffi import requests as curl_requests
        resp = _transport_call(
            "curl_cffi", curl_requests.get, url,
            params=params,
            headers=hdr,
            timeout=timeout,
            impersonate="chrome",
        )
        try:
            setattr(resp, "_ph_transport", "curl_cffi:chrome")
        except Exception:
            pass
        return resp
    except Exception:
        if first_exc is not None:
            raise first_exc
        raise


def get_json(url: str, **kwargs):
    resp = get(url, **kwargs)
    if getattr(resp, "status_code", 0) != 200:
        return None
    try:
        return resp.json()
    except Exception:
        return None


__all__ = ["get", "get_json", "DEFAULT_HEADERS", "HARD_DENIAL_STATUSES"]
