"""balm.core.lanes — Lane / Route / CardSpec (CONTRACT §4 + ERRATA E1)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class CardSpec:
    kind: str  # <lane-id>
    title: str
    summary: Callable[[object], dict]


@dataclass
class Route:
    method: str
    path: str
    handler: Callable
    role: str = "member"  # minimum role: member < clinician < admin
    upload: bool = False
    auth: bool = True  # False for pre-auth endpoints (login, invite accept, ...)


@dataclass
class Lane:
    id: str
    title: str
    card: CardSpec | None
    routes: list[Route]
    migrations: list[tuple[int, str]] = field(default_factory=list)
    jobs: dict = field(default_factory=dict)
    on_startup: Callable | None = None
    export: Callable[[object], dict] | None = None  # ERRATA E1
    # QC-10 (CORE-FIX): optional hook called from the account-delete path
    # BEFORE the user's UDK is shredded, so a lane can clear its own
    # plaintext residue (or decrypt-then-delete). Signature: (user_id) -> None.
    on_user_delete: Callable[[str], None] | None = None


ROLE_ORDER = {"member": 0, "clinician": 1, "admin": 2}


def role_at_least(have: str, need: str) -> bool:
    return ROLE_ORDER.get(have, -1) >= ROLE_ORDER.get(need, 0)
