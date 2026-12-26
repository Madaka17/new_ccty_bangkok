"""
The traffic assistant (/api/chat): every live source it may cite, and the flood-aware router.
"""
from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from backend.agents import chat_service
from backend.agents.chat_sources import gather
from backend.bma.bma_events import bma_feed
from backend.core import access_guard
from backend.core.stream_slots import StreamSlots
from backend.services import bkk_districts, bma_scanner, detector, flood_agent, flood_router, guidance, helmet, incidents, national_forecast, north_route, province_flood, violations, wrongway
from backend.traffic import analytics_service, rsc_service
from backend.traffic.area_traffic import area_traffic
from backend.traffic.road_service import road_risk
from backend.traffic.traffic_service import traffic
from backend.water import north_flow, water_service, weather_now
from backend.water.air_forecast import air_forecast
from backend.water.air_service import air
from backend.water.flood_feeds import tmd_warnings
from backend.water.flood_service import flood_roads

router = APIRouter()

# Chats answered at once. Each one holds a thread of the pool every sync route shares (40), for minutes when the
# model is slow: without a cap a handful of visitors would stop the whole site. One visitor may hold two.
_chats = StreamSlots(8, 2)


def _user_location(v):
    """{lat, lng} the browser shared, if it is a real point in Thailand; None otherwise."""
    try:
        lat, lng = float(v["lat"]), float(v["lng"])
    except (TypeError, ValueError, KeyError):
        return None
    return {"lat": lat, "lng": lng} if 5.5 <= lat <= 20.5 and 97.3 <= lng <= 105.7 else None

@router.post("/api/chat")
def chat_endpoint(request: Request, payload: dict = Body(...)):
    messages = payload.get("messages") or []
    messages = [m for m in messages if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str)]
    if not messages:
        return JSONResponse(status_code=400, content={"error": "messages required"})
    release = _chats.acquire(access_guard.rate_key(access_guard.client_ip(request)))
    if release is None:
        return JSONResponse(status_code=503, content={"error": "busy"}, headers={"Retry-After": "30"})
    try:
        return _answer(messages, payload.get("location"))
    finally:
        release()


def _answer(messages, location):
    extra = gather((("water", water_service.get_summary),
                    ("incidents", incidents.status), ("bma_events", lambda: bma_feed.get(hours=12, limit=20)),
                    ("bma_analytics", bma_scanner.get_analytics), ("rsc", rsc_service.get_summary),
                    ("camera_risk", lambda: rsc_service.get_camera_risk(limit=8)),
                    ("air", air.status), ("air_forecast", air_forecast.status), ("guidance", guidance.status),
                    ("road_risk", lambda: road_risk.status(limit=2000)), ("flood_report", flood_roads.report),
                    ("helmet", lambda: {"status": helmet.status(), "recent": helmet.recent(verdict="no_helmet", limit=5)["items"]}),
                    ("wrongway", lambda: {"status": wrongway.status(), "recent": wrongway.recent(verdict="wrong_way", limit=5)["items"]}),
                    ("violations", lambda: violations.recent(hours=24, limit=1)),
                    ("analytics", analytics_service.get_summary), ("north_flow", north_flow.brief),
                    ("weather_outlook", weather_now.outlook), ("tmd", tmd_warnings.status),
                    ("flood_agent", lambda: flood_agent.status()), ("bkk_districts", bkk_districts.status),
                    ("north_route", north_route.status), ("national_forecast", national_forecast.status),
                    ("areas", area_traffic.status), ("provinces", province_flood.status)))
    water = extra.pop("water", None)
    extra["weather_at"] = weather_now.outlook   # forecast of a province the question names
    return chat_service.chat(traffic, messages, detector.get_stats(), water, extra, router=flood_router,
                             location=_user_location(location))
