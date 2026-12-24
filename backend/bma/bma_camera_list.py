"""
The BMA camera list, read from the bmatraffic home page. Its `var locations = [...]` array has one row per camera:
[camid, title, title_en, road, direction, latitude, longitude, ip_camera, icon].

parse_locations() reads those rows; merge_cameras() folds them into the list the scanner already has, keeping the
fields the old list had (camera code, district) and borrowing coordinates when the page sends a bad one.
"""
import ast
import re

from backend.core.geo import haversine_km

MIN_CAMERAS = 300             # a page with fewer rows is a broken or changed page: keep the old list
REFRESH_SECONDS = 86400       # the list is read again every 24 hours
RETRY_SECONDS = 3600          # after a failed read (down, rate-limited, wrong page) the next try is in an hour
BKK_BOX = (13.4, 100.2, 14.2, 101.0)   # lat min, lng min, lat max, lng max
NEAR_KM = 1.5                 # a new camera takes the district of an old camera this close

PROVINCE = "กรุงเทพมหานคร"
ORGANIZATION = "สำนักการจราจรและขนส่ง (สจส.) กทม."

_LOCATIONS_RE = re.compile(r"var\s+locations\s*=\s*(\[.*?\])\s*;", re.DOTALL)
_CODE_RE = re.compile(r"^([A-Z]{1,3}\d?(?:-[A-Z0-9]+){1,4})\s")


def _float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_locations(html):
    """The cameras of the page's `var locations` array, first row first. An empty list when there is no array."""
    m = _LOCATIONS_RE.search(html)
    if not m:
        return []
    rows = ast.literal_eval(m.group(1))
    cams = {}
    for row in rows:
        camid = str(row[0])
        if camid in cams:
            continue
        title, road, direction = row[1], row[3], row[4]
        cams[camid] = {
            "camid": camid,
            "title": title,
            "road": title if road in ("", "-") else road,
            "direction": "" if direction == "-" else direction,
            "latitude": _float_or_none(row[5]),
            "longitude": _float_or_none(row[6]),
            "ip_camera": row[7],
        }
    return list(cams.values())


def valid_coord(lat, lng):
    """True when the position is inside Bangkok's box."""
    if lat is None or lng is None:
        return False
    lat_min, lng_min, lat_max, lng_max = BKK_BOX
    return lat_min <= lat <= lat_max and lng_min <= lng <= lng_max


def camera_code_from_title(title):
    """The camera code at the start of a title such as "TF1-BE-01 ถนนกัลปพฤกษ์", or "" when there is none."""
    m = _CODE_RE.match(title or "")
    return m.group(1) if m else ""


def _position(fresh, old_cam, twins, old_twins):
    """(latitude, longitude) from the page when valid, else the old camera's with the same camid, else a fresh
    twin's (same title), else an old twin's, else (None, None)."""
    if valid_coord(fresh["latitude"], fresh["longitude"]):
        return fresh["latitude"], fresh["longitude"]
    if old_cam and valid_coord(old_cam.get("latitude"), old_cam.get("longitude")):
        return old_cam["latitude"], old_cam["longitude"]
    for found in (twins, old_twins):
        if fresh["title"] in found:
            return found[fresh["title"]]
    return None, None


def _district_near(lat, lng, old):
    """The district of the nearest old camera within NEAR_KM, or "" when none is that close."""
    if not valid_coord(lat, lng):
        return ""
    best, best_km = "", NEAR_KM
    for cam in old:
        if not valid_coord(cam.get("latitude"), cam.get("longitude")):
            continue
        km = haversine_km(lat, lng, cam["latitude"], cam["longitude"])
        if km <= best_km:
            best, best_km = cam.get("district") or "", km
    return best


def _twins_by_title(cams):
    """The first valid position of each title among cams."""
    found = {}
    for cam in cams:
        if valid_coord(cam.get("latitude"), cam.get("longitude")):
            found.setdefault(cam["title"], (cam["latitude"], cam["longitude"]))
    return found


def merge_cameras(old, fresh):
    """The new camera list, or None when the page has fewer than MIN_CAMERAS cameras.
    One camera per fresh camid, in fresh order: cameras that left the page are dropped."""
    if len(fresh) < MIN_CAMERAS:
        return None
    by_id = {}
    for cam in fresh:
        by_id.setdefault(str(cam["camid"]), cam)
    old_by_id = {str(c.get("camid")): c for c in old}
    twins = _twins_by_title(by_id.values())
    old_twins = _twins_by_title(old)

    merged = []
    for camid, cam in by_id.items():
        lat, lng = _position(cam, old_by_id.get(camid), twins, old_twins)
        fields = {"title": cam["title"], "road": cam["road"], "direction": cam["direction"],
                  "ip_camera": cam["ip_camera"], "latitude": lat, "longitude": lng}
        if camid in old_by_id:
            merged.append({**old_by_id[camid], **fields, "camid": camid})
            continue
        merged.append({
            "camid": camid,
            "camera_code": camera_code_from_title(cam["title"]),
            "short_title": cam["title"],
            "district": _district_near(lat, lng, old),
            "province": PROVINCE,
            "organization": ORGANIZATION,
            **fields,
        })
    return merged
