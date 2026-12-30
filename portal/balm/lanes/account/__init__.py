"""balm.lanes.account — General Account card + admin console backend.

Auth stays CORE's (CONTRACT §5); this lane adds the account view models:
who-touched-my-data history, anchor-proof links, consent screen texts,
export status, and the account card summary. Pages: static/lanes/account/.
"""
from __future__ import annotations

from balm.core.lanes import CardSpec, Lane

from . import routes


def _build() -> Lane:
    return Lane(
        id="account",
        title="General Account",
        card=CardSpec(kind="account", title="Account",
                      summary=routes.card_summary),
        routes=routes.build_routes(),
        migrations=[],
        jobs={},
        on_startup=None,
        export=routes.lane_export,  # ERRATA E1
    )


LANE = _build()
