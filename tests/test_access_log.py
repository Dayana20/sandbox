"""The access line must be useful and must not contain the document.

Uvicorn's own access log prints the raw URL, query string included. The app
disables that logger and writes one line of its own: method, route template,
status, duration, request id.
"""

import logging
import re

from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)
SECRET = "quarterly-secret.pdf"


def access_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "app.access"]


def _server_log(caplog) -> str:
    # httpx logs the URL too, but that is the test client, not the server.
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith(("app.", "uvicorn"))
    )


def test_uvicorn_does_not_log_the_url(caplog):
    with TestClient(app):
        assert logging.getLogger("uvicorn.access").disabled

    with caplog.at_level(logging.INFO):
        client.get(f"/files/download?path=/meetings/{SECRET}")

    assert [r.getMessage() for r in caplog.records if r.name == "uvicorn.access"] == []
    assert SECRET not in _server_log(caplog)


def test_the_access_line_names_the_route_and_not_the_document(caplog):
    token = "super-secret-token"
    with caplog.at_level(logging.INFO, logger="app.access"):
        response = client.get(
            f"/files/download?path=/meetings/{SECRET}&token={token}",
            headers={"Authorization": f"Bearer {token}", "X-Request-ID": "trace-1"},
        )

    [line] = access_lines(caplog)
    assert SECRET not in line
    assert token not in line
    assert "path=" not in line
    assert "Bearer" not in line
    assert "method=GET" in line
    assert "route=/files/download" in line
    assert f"status={response.status_code}" in line
    assert "duration_ms=" in line
    assert "request_id=trace-1" in line
    assert response.headers["X-Request-ID"] == "trace-1"


def test_an_unknown_url_is_logged_without_its_path(caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        response = client.get(f"/meetings/{SECRET}")

    [line] = access_lines(caplog)
    assert response.status_code == 404
    assert SECRET not in line
    assert "route=unmatched" in line
    assert "method=GET" in line


def test_a_request_id_carrying_a_path_is_replaced(caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        response = client.get("/health", headers={"X-Request-ID": f"/meetings/{SECRET}"})

    [line] = access_lines(caplog)
    assert SECRET not in line
    assert response.headers["X-Request-ID"] != f"/meetings/{SECRET}"
    assert re.fullmatch(r"[a-f0-9]{32}", response.headers["X-Request-ID"])
    assert f"request_id={response.headers['X-Request-ID']}" in line


def test_head_on_the_health_endpoints_does_not_call_a_provider():
    for path in ("/health", "/"):
        response = client.head(path)
        assert response.status_code == 200
        assert response.content == b""


def test_head_on_the_provider_check_does_not_run_it():
    # No HEAD route, so this is 405 before the provider dependency runs.
    from app.dependencies import get_document_storage

    def forbidden():
        raise AssertionError("HEAD /health/provider must not call storage")

    app.dependency_overrides[get_document_storage] = forbidden
    try:
        response = client.head("/health/provider")
    finally:
        app.dependency_overrides.pop(get_document_storage, None)

    assert response.status_code == 405
