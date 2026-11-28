"""The docs page can send the gateway login. The API contract does not grow one."""

from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_the_docs_page_offers_the_gateway_login_and_does_not_store_it():
    response = client.get("/docs")
    html = response.text

    assert response.status_code == 200
    assert "window.docstoreApplyLogin" in html
    assert "requestInterceptor: window.docstoreApplyLogin" in html
    assert 'type="password"' in html
    assert "sessionStorage" not in html
    assert "localStorage" not in html
    assert "not part of the API" in html
    # A password typed into the page is not part of the page we serve.
    assert "synthetic-password" not in html


def test_the_openapi_document_does_not_require_a_login():
    spec = app.openapi()

    assert "security" not in spec
    assert "securitySchemes" not in spec.get("components", {})
    for methods in spec["paths"].values():
        for operation in methods.values():
            if isinstance(operation, dict):
                assert "security" not in operation
