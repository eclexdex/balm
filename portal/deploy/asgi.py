"""Canonical production ASGI entry; Settings validation runs before DB open."""
from starlette.routing import Route

from balm.core.logs import configure_request_logging
from balm.core.web import create_app, err
from deploy.validate import validate

configure_request_logging()
app = create_app(validate())


def _edge_rate_limit(_request):
    # nginx internally redirects 429s here. Passing through the SAME app
    # middleware keeps security headers canonical and present exactly once.
    return err("rate_limited", 429)


app.router.routes.append(Route("/_balm/edge-rate-limit", _edge_rate_limit,
                               methods=["GET", "HEAD"]))
