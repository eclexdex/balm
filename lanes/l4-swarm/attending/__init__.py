"""BALM Stage-1 S4-L4: Attending phase-FSM scaffold (PROJECT-BALM v0.1 section 4).

Hub-and-spoke: the Attending owns the case + phase FSM, never raw analysis.
Every event goes to an Ezra-format hash chain. Synthetic data only.
"""
from .chain import EzraChain
from .fsm import GATES, TRANSITIONS, WHEN, Phase, Transition
from .config import SwarmConfig
from .attending import (AWAITING_HUMAN, ESCALATED, HALTED_FLAGGED,
                        Attending, AttendingError, RunResult)
from .workers import default_stub_workers, BalmCoreP3Worker, LitSearchP4Worker

__all__ = ["EzraChain", "GATES", "TRANSITIONS", "WHEN", "Phase", "Transition",
           "SwarmConfig", "Attending", "AttendingError", "RunResult",
           "AWAITING_HUMAN", "ESCALATED", "HALTED_FLAGGED",
           "default_stub_workers", "BalmCoreP3Worker", "LitSearchP4Worker"]
