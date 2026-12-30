import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from attending import Attending, SwarmConfig  # noqa: E402


@pytest.fixture
def attend(tmp_path):
    def make(workers=None, cfg=None, case="s4l4-test", log="fsm.jsonl"):
        return Attending(case, workers=workers, cfg=cfg or SwarmConfig(),
                         log_path=tmp_path / "logs" / log)
    return make
