"""
Weather and the sky: wind, air quality, NASA fires and storms, the weather here and TMD warnings.
"""
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from backend.core.response_cache import cached_json
from backend.water import water_service, weather_now, wind_field
from backend.water.air_forecast import air_forecast
from backend.water.air_service import air
from backend.water.road_air import road_air
from backend.water.flood_feeds import tmd_warnings
from backend.water.nasa_feeds import nasa_feeds

router = APIRouter()


@router.get("/api/weather/wind")
def weather_wind():
    """Current wind / rain / cloud on a 7x7 grid over Bangkok (Open-Meteo) for the map overlay."""
    return water_service.get_wind_grid()

@router.get("/api/weather/wind_field")
def weather_wind_field():
    """Hourly 10 m wind (u, v in m/s) on a 1 degree grid over Thailand (Open-Meteo) for the moving wind lines."""
    return wind_field.get()

@router.get("/api/air/stations")
def air_stations(request: Request):
    """PM2.5 / AQI per monitoring station in Bangkok + surrounding provinces (Air4Thai)."""
    return cached_json(request, ("air/stations",), air.status)

@router.get("/api/air/national")
def air_national(request: Request):
    """PM2.5 for every station in Thailand (Air4Thai) for the map, and the 24 h mean per province."""
    return cached_json(request, ("air/national",), air.national)

@router.get("/api/air/forecast")
def air_forecast_route(request: Request):
    """PM2.5 outlook for today, tomorrow and the day after, scaled to the live stations (air_forecast.py).
    202 until the first read."""
    if air_forecast.status() is None:
        return JSONResponse(status_code=202, content={"ready": False})
    return cached_json(request, ("air/forecast",), air_forecast.status)

@router.get("/api/air/roads")
def air_roads(request: Request):
    """PM2.5 per main road in Bangkok: now, 24 h means and a 48 h forecast (road_air.py). 202 until the first read."""
    if road_air.status() is None:
        return JSONResponse(status_code=202, content={"ready": False})
    return cached_json(request, ("air/roads",), road_air.status)

@router.get("/api/nasa/fires")
def nasa_fires():
    """Fire hotspots in Thailand and along its borders from NASA FIRMS (VIIRS), last 24 h, with the numbers
    against the 24 h before (nasa_feeds.py). 202 until the first read."""
    data = nasa_feeds.fires()
    return data if data else JSONResponse(status_code=202, content={"ready": False})

@router.get("/api/nasa/events")
def nasa_events():
    """Open natural events NASA tracks from India to the western Pacific (EONET): storms with their track and
    distance to Thailand, floods, volcanoes (nasa_feeds.py). 202 until the first read."""
    data = nasa_feeds.events()
    return data if data else JSONResponse(status_code=202, content={"ready": False})

@router.get("/api/weather/now")
def weather_now_at(lat: float = Query(None), lng: float = Query(None)):
    """Weather this hour at the viewer's spot (MET Norway, cached ~1 km / 10 min); Bangkok centre without one."""
    try:
        return weather_now.get(lat, lng)
    except Exception as e:  # noqa: BLE001 - upstream down
        raise HTTPException(status_code=502, detail=f"weather: {str(e)[:120]}") from None

@router.get("/api/weather/warnings")
def weather_warnings():
    """TMD heavy-rain / storm warnings; `active` holds the ones issued in the last two days."""
    return tmd_warnings.status()
