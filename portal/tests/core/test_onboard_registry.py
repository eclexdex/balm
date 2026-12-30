"""Real production registry startup and onboarding availability; synthetic only."""
from typing import cast

from starlette.applications import Starlette

from balm import lanes
from balm.core import db
from balm.testing import make_harness

EXPECTED = ['account', 'imaging', 'labs', 'genomics', 'swarm', 'ask', 'timeline', 'anchor',
            'meds', 'library', 'case', 'visit', 'interview', 'records', 'trials',
            'watch', 'proof', 'insights', 'careteam', 'advocacy', 'helper']


def test_registry_enables_verified_lanes_without_dropping_or_missing(capsys):
    loaded = lanes.load_lanes()
    assert [lane.id for lane in loaded] == EXPECTED
    assert lanes.ENABLED == EXPECTED
    assert len({lane.id for lane in loaded}) == len(loaded)
    h = make_harness(lanes=loaded)
    app = cast(Starlette, h.app)
    try:
        assert [lane.id for lane in app.state.lanes] == EXPECTED
        prefixes = {row[0] for row in db.get_db().execute('SELECT DISTINCT prefix FROM schema_migrations')}
        assert all(lane.id in prefixes for lane in loaded if lane.migrations)
        member = h.login()
        response = member.get('/api/home/catalog')
        assert response.status_code == 200
        response = member.get('/api/watch/items')
        assert response.status_code == 200 and response.json()['data']['items'] == []
        paths = {getattr(route, 'path', '') for route in app.routes}
        assert '/api/lit/team-chat' in paths and '/api/onboard/turn' in paths
    finally:
        h.close()
    output = capsys.readouterr()
    assert 'DROPPING' not in output.err and 'skipping missing lane' not in output.err
