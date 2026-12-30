"""anchor lane: admin panel + member proofs over the anchoring service."""
from __future__ import annotations

from balm.anchor.service import MIGRATIONS
from balm.core.lanes import Lane, Route

from . import routes


def _routes():
    return [Route(method, path, handler, role=role)
            for method, path, handler, role in routes.ROUTES]


LANE = Lane(
    id="anchor",
    title="Audit Anchoring",
    card=None,  # §8: no card for members; admin panel + member proofs
    routes=_routes(),
    migrations=MIGRATIONS,
)
