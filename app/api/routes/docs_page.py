"""Swagger UI, with a place to type the gateway login.

The login belongs to Nginx, not to the API. Nothing here is added to the
OpenAPI document: locally the fields stay blank and Try it out works as
before, and against the deployed gateway the same page can send the Basic
header Swagger otherwise has no way to attach. The password is kept in a
variable on the page, not in the document, a cookie or the address bar.
"""

from fastapi import APIRouter
from fastapi.openapi.docs import get_swagger_ui_html
from starlette.responses import HTMLResponse

from app.core.config import settings


router = APIRouter(tags=["health"])

_PANEL = """
<div style="font-family: sans-serif; padding: 12px 16px; background: #fafafa; border-bottom: 1px solid #ddd;">
  <strong>Gateway login</strong>
  <p style="margin: 6px 0;">
    The deployed service asks for a login before Try it out can call a
    protected route. This is not part of the API: the OpenAPI document does
    not require it, and a local server works with the fields left blank.
    The password stays in this page only. It is not saved.
  </p>
  <label>Login <input id="docstore-user" autocomplete="username"></label>
  <label>Password <input id="docstore-password" type="password" autocomplete="current-password"></label>
  <button type="button" id="docstore-use">Use for Try it out</button>
  <button type="button" id="docstore-clear">Clear</button>
  <span id="docstore-state"></span>
</div>
<script>
window.docstoreGateway = {user: "", password: ""};
window.docstoreApplyLogin = function (req) {
  req.headers = req.headers || {};
  if (window.docstoreGateway.user) {
    var raw = window.docstoreGateway.user + ":" + window.docstoreGateway.password;
    req.headers["Authorization"] = "Basic " + btoa(unescape(encodeURIComponent(raw)));
  }
  return req;
};
document.getElementById("docstore-use").addEventListener("click", function () {
  window.docstoreGateway.user = document.getElementById("docstore-user").value;
  window.docstoreGateway.password = document.getElementById("docstore-password").value;
  document.getElementById("docstore-password").value = "";
  document.getElementById("docstore-state").textContent = window.docstoreGateway.user
    ? "Login set for this page."
    : "Cleared.";
});
document.getElementById("docstore-clear").addEventListener("click", function () {
  window.docstoreGateway = {user: "", password: ""};
  document.getElementById("docstore-user").value = "";
  document.getElementById("docstore-password").value = "";
  document.getElementById("docstore-state").textContent = "Cleared.";
});
</script>
"""


def gateway_swagger_ui() -> HTMLResponse:
    page = get_swagger_ui_html(openapi_url="/openapi.json", title=settings.app_name)
    # Response.body is bytes or a memoryview; bytes() accepts both.
    html = bytes(page.body).decode()
    if '<div id="swagger-ui">' not in html or "presets: [" not in html:
        raise RuntimeError("FastAPI's Swagger page no longer has the markers this gateway login hooks into")
    html = html.replace('<div id="swagger-ui">', _PANEL + '<div id="swagger-ui">', 1)
    html = html.replace(
        "presets: [",
        "requestInterceptor: window.docstoreApplyLogin,\n        presets: [",
        1,
    )
    return HTMLResponse(html)


@router.get("/docs", include_in_schema=False)
def swagger_ui() -> HTMLResponse:
    return gateway_swagger_ui()
