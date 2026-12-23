"""A bad id from a URL is a 400 with {"detail": "bad id"}, and older code that catches ValueError still works."""
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from backend.vision.frame_utils import BadId, safe_id


@pytest.mark.parametrize("bad", ["../etc", "a/b", "x" * 121, ""])
def test_safe_id_raises_bad_id_which_is_a_value_error(bad):
    with pytest.raises(BadId) as info:
        safe_id(bad)
    assert isinstance(info.value, ValueError)


def test_a_good_id_is_returned_as_it_is():
    assert safe_id("cam-01_a.b") == "cam-01_a.b"


def test_bad_id_gives_400_through_the_app():
    # The same registration as server.py (importing server.py would start the services and free port 8000)
    app = FastAPI()

    @app.exception_handler(BadId)
    async def _bad_id(request, exc):
        return JSONResponse({"detail": "bad id"}, status_code=400)

    @app.get("/item/{item_id}")
    def item(item_id: str):
        return {"id": safe_id(item_id)}

    client = TestClient(app)
    r = client.get("/item/..bad")
    assert r.status_code == 400 and r.json() == {"detail": "bad id"}
    assert client.get("/item/cam-1").json() == {"id": "cam-1"}
