"""A river is "high" from 80 % of its bank, as the published text and road_service say; over 100 % it overflows."""
import pytest

from backend.water import water_service


@pytest.mark.parametrize("pct, level", [(79.9, "normal"), (80.0, "high"), (89.0, "high"), (99.9, "high"), (100.0, "overflow")])
def test_river_level_bands(pct, level):
    assert water_service._river_level(None, pct, None) == level
