"""The live road roll-up adds up only the cameras whose counts are live."""
import csv
import time

from backend.bma.bma_archive import CycleArchiver
from backend.bma.bma_db import BmaDatabase


def test_road_totals_skip_cameras_that_are_not_counted(tmp_path):
    db = BmaDatabase(db_path=str(tmp_path / "bma.db"))
    archiver = CycleArchiver(db, data_dir=str(tmp_path / "data"), cycle_minutes=60)
    cams = [
        {"camid": "live", "road": "Road A", "status": "online", "total": 10, "cars": 10, "ts": time.time()},
        {"camid": "gone", "road": "Road A", "status": "offline", "total": 99, "cars": 99, "ts": 0},
        {"camid": "old", "road": "Road B", "status": "offline", "total": 50, "cars": 50, "ts": 0},
    ]

    archiver.write_live_snapshot(cams)

    with open(tmp_path / "data" / "roads_index.csv", encoding="utf-8-sig") as f:
        rows = {r[0]: r for r in list(csv.reader(f))[1:]}
    assert rows["Road A"][1:3] == ["1", "10"]   # one camera, 10 vehicles: not 109
    assert "Road B" not in rows
