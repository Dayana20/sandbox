"""Verified TLS to a disposable host's gateway, against the one certificate the host published.

The gateway of a disposable host has a test certificate that no public authority signed, so the
operating system's trust store cannot vouch for it. It is verified against that certificate and
nothing else: its signature, its validity period, and that it names the address being connected
to (the address is in the certificate). TLS 1.2 or newer. Never `verify=False`, never the
operating system's store, which on Windows holds an expired intermediate that rejects valid chains
(disposable_checks.health_over_tls uses curl for the public production address for that reason).

Used by disposable_checks.py for `verify-host --state deployed`. Every request is a read; the
upload probe announces a body and sends none of it.
"""

from __future__ import annotations

import base64
import http.client
import socket
import ssl

OVERSIZE = 151 * 1024 * 1024 + 1  # one byte over the gateway's client_max_body_size of 151m


def pinned_tls(pem_b64: str) -> ssl.SSLContext | None:
    """A context that trusts the one certificate given (base64 of its PEM), or None if it is not one."""
    try:
        pem = base64.b64decode(pem_b64, validate=True).decode("ascii")
        # Python treats an empty cadata as "none given" and then loads the operating system's certificates. So
        # something that is not a certificate must be refused here, before a context exists.
        if "BEGIN CERTIFICATE" not in pem:
            return None
        # With cadata given, only that certificate is trusted: the default store is not loaded.
        context = ssl.create_default_context(cadata=pem)
    except (ValueError, ssl.SSLError):
        return None
    if context.cert_store_stats().get("x509", 0) != pem.count("BEGIN CERTIFICATE"):
        return None
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def get(address: str, context: ssl.SSLContext, path: str, port: int = 443) -> tuple[int | None, str]:
    """GET over verified TLS. Returns the status (None: no answer) and a detail that holds no address."""
    connection = http.client.HTTPSConnection(address, port, timeout=15, context=context)
    try:
        connection.request("GET", path, headers={"User-Agent": "disposable-verify"})
        version = connection.sock.version() if connection.sock else "?"  # the handshake is done; the server may close after replying
        response = connection.getresponse()
        body = response.read(200)
        return response.status, f"{version}, {body.decode('utf-8', errors='replace')}"
    except ssl.SSLCertVerificationError as exc:
        return None, f"certificate not verified: {exc.verify_message}"
    except (OSError, http.client.HTTPException) as exc:
        return None, type(exc).__name__
    finally:
        connection.close()


def announced_oversize(address: str, context: ssl.SSLContext, port: int = 443) -> str:
    """Announce a body one byte over the gateway's limit and send none of it; return the status line."""
    request = (f"POST /files HTTP/1.1\r\nHost: {address}\r\nContent-Length: {OVERSIZE}\r\n"
               "Connection: close\r\n\r\n").encode("ascii")
    try:
        with socket.create_connection((address, port), 15) as raw, context.wrap_socket(raw, server_hostname=address) as tls:
            tls.sendall(request)
            return tls.recv(200).split(b"\r\n")[0].decode("ascii", errors="replace")
    except (OSError, ssl.SSLError) as exc:
        return type(exc).__name__


def redirects_to_https(address: str, port: int = 80) -> tuple[bool, str]:
    """Does plain http answer 301 with a Location on https? The status is returned; the Location is not."""
    connection = http.client.HTTPConnection(address, port, timeout=15)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        return response.status == 301 and response.getheader("Location", "").startswith("https://"), str(response.status)
    except (OSError, http.client.HTTPException) as exc:
        return False, type(exc).__name__
    finally:
        connection.close()
