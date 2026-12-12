"""Small BNB Chain JSON-RPC transport; shared by reads and the optional live runner."""
import json
import os
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = build_opener(_NoRedirect())


def rpc_request(payload):
    url = os.environ.get("PERPBNB_RPC_URL", "https://bsc-rpc.publicnode.com")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise RuntimeError("PERPBNB_RPC_URL must be an HTTPS endpoint without URL userinfo")
    req = Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    try:
        with _opener.open(req, timeout=10) as response:
            body = json.load(response)
    except (OSError, ValueError):
        raise RuntimeError("BNB Chain RPC request failed") from None
    if not isinstance(body, dict) or ("error" not in body and "result" not in body):
        raise RuntimeError("Unexpected BNB Chain RPC response")
    return body


def rpc(method, *params):
    body = rpc_request(dict(jsonrpc="2.0", id=1, method=method, params=params))
    if "error" in body:
        raise RuntimeError(f"BNB Chain RPC rejected {method}")
    return body["result"]
