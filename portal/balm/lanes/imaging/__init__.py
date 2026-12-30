"""BALM imaging lane (CONTRACT §8): LANE object wiring engine + routes + jobs."""
from __future__ import annotations

from balm.core.lanes import CardSpec, Lane
from balm.lanes.lifecycle import user_delete_hook

from .engine import store
from .jobs import JOBS
from .routes import ROUTES

LANE = Lane(
    id="imaging",
    title="Imaging Review",
    card=CardSpec(kind="imaging", title="Imaging Review",
                  summary=store.card_summary),
    routes=ROUTES,
    migrations=store.MIGRATIONS,
    jobs=JOBS,
    # seals what rows stored before the UIDs, dates and body part were sealed
    # still hold in plain columns (H5), then removes the stored files nothing
    # points at; runs before any request or job
    on_startup=store.startup,
    export=store.lane_export,  # ERRATA E1
    on_user_delete=user_delete_hook("imaging_frames", "imaging_instances", "imaging_series",
                                    "imaging_notes", "imaging_drafts", "imaging_concordance",
                                    "imaging_studies", "imaging_secrets"),
)
