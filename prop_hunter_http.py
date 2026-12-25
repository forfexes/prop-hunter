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

from typing import Any, Dict, Optional

import requests as _requests

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


HARD_DENIAL_STATUSES = frozenset({401, 402, 403, 406, 429})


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
        resp = _requests.get(url, params=params, headers=hdr, timeout=timeout)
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
        resp = curl_requests.get(
            url,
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
