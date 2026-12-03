"""Strava API access and Wrapped statistics.

Every function that talks to Strava receives the *user's own* access token;
there is no shared/global token anywhere.
"""
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

from src import config

log = logging.getLogger(__name__)

BASE_URL = "https://www.strava.com/api/v3"
OAUTH_URL = "https://www.strava.com/oauth"
REQUEST_TIMEOUT = 15
PER_PAGE = 200
MAX_PAGES = 10  # 2000 activities/year; protects the app's Strava rate limit
KWH_PER_HOUSE_DAY = 9  # average household consumption per day
EVEREST_HEIGHT_M = 8848


class StravaError(Exception):
    """Strava call failed. `code` is a stable string the frontend can show."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def _raise_for_status(r: requests.Response) -> None:
    if r.status_code == 200:
        return
    log.warning("Strava %s returned %s", r.request.path_url.split("?")[0], r.status_code)
    if r.status_code == 401:
        raise StravaError(401, "strava_unauthorized")
    if r.status_code == 429:
        raise StravaError(503, "strava_rate_limited")
    raise StravaError(502, "strava_unavailable")


# --------------------------------------------------------------------------- #
# OAuth
# --------------------------------------------------------------------------- #
def exchange_code(code: str) -> dict:
    try:
        r = requests.post(
            f"{OAUTH_URL}/token",
            data={
                "client_id": config.STRAVA_CLIENT_ID,
                "client_secret": config.STRAVA_CLIENT_SECRET,
                "code": code,
                "grant_type": "authorization_code",
            },
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException:
        raise StravaError(502, "strava_unavailable")
    if r.status_code in (400, 401):
        raise StravaError(400, "invalid_code")
    _raise_for_status(r)
    return r.json()


def deauthorize(access_token: str) -> None:
    """Revoke the app's access to the athlete's Strava account."""
    try:
        requests.post(
            f"{OAUTH_URL}/deauthorize",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException:
        log.warning("Strava deauthorize request failed")


# --------------------------------------------------------------------------- #
# Activities
# --------------------------------------------------------------------------- #
def default_wrapped_year(now: Optional[datetime] = None) -> int:
    """The year a Wrapped covers: the current year, except in Jan/Feb when
    people are still sharing the previous one."""
    now = now or datetime.now(timezone.utc)
    return now.year - 1 if now.month <= 2 else now.year


def fetch_activities(access_token: str, year: int) -> list:
    """All activities whose *local* start date falls in `year`."""
    # Pad the UTC window by a day each side so time zones can't cut activities
    # off, then filter exactly on the local start date.
    after = int((datetime(year, 1, 1, tzinfo=timezone.utc) - timedelta(days=1)).timestamp())
    before = int((datetime(year + 1, 1, 1, tzinfo=timezone.utc) + timedelta(days=1)).timestamp())
    headers = {"Authorization": f"Bearer {access_token}"}

    activities = []
    for page in range(1, MAX_PAGES + 1):
        try:
            r = requests.get(
                f"{BASE_URL}/athlete/activities",
                headers=headers,
                params={"after": after, "before": before, "page": page, "per_page": PER_PAGE},
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException:
            raise StravaError(502, "strava_unavailable")
        _raise_for_status(r)
        batch = r.json()
        if not isinstance(batch, list):
            raise StravaError(502, "strava_unavailable")
        activities.extend(batch)
        if len(batch) < PER_PAGE:
            break
    else:
        log.info("Hit MAX_PAGES (%s) while fetching activities", MAX_PAGES)

    return [a for a in activities if str(a.get("start_date_local", "")).startswith(str(year))]


def get_wrapped_stats(access_token: str, year: int) -> dict:
    return compute_stats(fetch_activities(access_token, year))


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #
SPORT_NAMES_CA = {
    "Run": "Córrer", "TrailRun": "Trail", "VirtualRun": "Cinta",
    "Ride": "Ciclisme", "MountainBikeRide": "BTT", "GravelRide": "Gravel",
    "EBikeRide": "Bici elèctrica", "EMountainBikeRide": "BTT elèctrica",
    "VirtualRide": "Rodets", "Velomobile": "Velomòbil", "Handcycle": "Handbike",
    "Walk": "Caminar", "Hike": "Excursionisme", "Wheelchair": "Cadira de rodes",
    "Swim": "Natació", "Rowing": "Rem", "VirtualRow": "Rem indoor",
    "Canoeing": "Piragüisme", "Kayaking": "Caiac", "StandUpPaddling": "Paddle surf",
    "Surfing": "Surf", "Kitesurf": "Kitesurf", "Windsurf": "Windsurf", "Sail": "Vela",
    "AlpineSki": "Esquí", "BackcountrySki": "Esquí de muntanya", "NordicSki": "Esquí de fons",
    "Snowboard": "Snowboard", "Snowshoe": "Raquetes de neu", "IceSkate": "Patinatge sobre gel",
    "InlineSkate": "Patins en línia", "Skateboard": "Skate", "RollerSki": "Esquí roller",
    "RockClimbing": "Escalada", "WeightTraining": "Gimnàs", "Workout": "Entrenament",
    "Crossfit": "Crossfit", "HighIntensityIntervalTraining": "HIIT", "Yoga": "Ioga",
    "Pilates": "Pilates", "Elliptical": "El·líptica", "StairStepper": "Escales",
    "Soccer": "Futbol", "Tennis": "Tennis", "Padel": "Pàdel", "Badminton": "Bàdminton",
    "Squash": "Esquaix", "TableTennis": "Tennis taula", "Pickleball": "Pickleball",
    "Racquetball": "Raquetbol", "Golf": "Golf",
}


def sport_name(sport_type: Optional[str]) -> Optional[str]:
    if not sport_type:
        return None
    # Unknown types: "SomeNewSport" -> "Some New Sport"
    return SPORT_NAMES_CA.get(sport_type) or re.sub(r"(?<!^)(?=[A-Z])", " ", sport_type)


def fmt_num(value: float, decimals: int = 0) -> str:
    """Catalan number format: 12.345,6"""
    s = f"{value:,.{decimals}f}"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


DISTANCE_COMPARISONS = [  # (minimum km, text) – every trip starts in Barcelona
    (14000, "Gairebé mitja volta al món"),
    (8000, "Barcelona - Tòquio"),
    (4000, "Barcelona - Nova York"),
    (2000, "Barcelona - Moscou"),
    (1000, "Barcelona - Berlín"),
    (600, "Barcelona - París"),
    (300, "Barcelona - Madrid"),
    (150, "Barcelona - Perpinyà"),
    (50, "Barcelona - Girona"),
    (20, "Barcelona - Mataró"),
    (0.001, "Una volta a la Diagonal"),
]


def distance_comparison(total_km: float) -> str:
    for minimum, text in DISTANCE_COMPARISONS:
        if total_km >= minimum:
            return text
    return "Cap activitat"


def social_ratio(total_athletes: int, total_activities: int) -> str:
    """Average group size per activity (Strava's athlete_count includes you)."""
    if total_activities <= 0:
        return "Solo"
    avg_group = total_athletes / total_activities
    if avg_group <= 1.75:
        return "Solo"
    if avg_group <= 2.75:
        return "Duo"
    if avg_group <= 3.75:
        return "Trio"
    return "Group"


def training_time_profile(hour_counter: Counter) -> str:
    if not hour_counter:
        return "Matiner"
    dominant = hour_counter.most_common(1)[0][0]
    return {"morning": "Matiner", "afternoon": "De tardes", "night": "Nocturn"}[dominant]


def compute_stats(activities: list) -> dict:
    total_distance_m = 0.0
    total_time_s = 0
    total_elevation_m = 0.0
    total_kj = 0.0
    total_kudos = total_photos = total_comments = total_prs = 0
    total_athletes = total_mates = 0
    sports = Counter()
    hours = Counter()
    top_activity = None

    for a in activities:
        moving_time = a.get("moving_time") or 0
        total_distance_m += a.get("distance") or 0
        total_time_s += moving_time
        total_elevation_m += a.get("total_elevation_gain") or 0

        # Mechanical work. Strava reports kilojoules for rides (measured or
        # estimated); fall back to weighted power × time when only that exists.
        if a.get("kilojoules"):
            total_kj += a["kilojoules"]
        elif a.get("weighted_average_watts"):
            total_kj += a["weighted_average_watts"] * moving_time / 1000

        kudos = a.get("kudos_count") or 0
        total_kudos += kudos
        if top_activity is None or kudos > (top_activity.get("kudos_count") or 0):
            top_activity = a

        total_photos += a.get("total_photo_count") or 0
        total_comments += a.get("comment_count") or 0
        total_prs += a.get("pr_count") or 0
        athletes = max(a.get("athlete_count") or 1, 1)
        total_athletes += athletes
        total_mates += athletes - 1

        if a.get("sport_type"):
            sports[a["sport_type"]] += 1

        # start_date_local is the wall-clock time where the activity happened.
        local = a.get("start_date_local")
        if local:
            try:
                hour = datetime.fromisoformat(local.replace("Z", "")).hour
            except ValueError:
                hour = None
            if hour is not None:
                if 5 <= hour < 12:
                    hours["morning"] += 1
                elif 12 <= hour < 19:
                    hours["afternoon"] += 1
                else:
                    hours["night"] += 1

    n = len(activities)
    total_km = total_distance_m / 1000
    total_minutes = total_time_s / 60
    total_kwh = total_kj / 3600

    podium = {"first": {"sport": None, "count": 0},
              "second": {"sport": None, "count": 0},
              "third": {"sport": None, "count": 0}}
    for key, (sport, count) in zip(podium, sports.most_common(3)):
        podium[key] = {"sport": sport_name(sport), "count": count}

    has_kudos = top_activity is not None and (top_activity.get("kudos_count") or 0) > 0

    return {
        "activities_count": n,
        "activities_last_year": f"{fmt_num(n)} Activitats",
        "total_distance_km": f"{fmt_num(total_km, 1)} Km",
        "distance_comparasion": distance_comparison(total_km),
        "total_time_minutes": f"{fmt_num(total_minutes)} min",
        "total_time_days": f"{fmt_num(total_minutes / 1440, 2)} dies",
        "total_elevation_m": f"{fmt_num(total_elevation_m)} m",
        "everest_equivalent": fmt_num(total_elevation_m / EVEREST_HEIGHT_M, 2),
        "dominant_sport": podium["first"]["sport"],
        "sports_practiced": len(sports),
        "sport_podium": podium,
        "total_energy_kwh": f"{fmt_num(total_kwh, 2)} kWh",
        "house_power_days": f"{fmt_num(total_kwh / KWH_PER_HOUSE_DAY, 1)} dies",
        "most_kudos_activity": {
            "name": top_activity.get("name") if has_kudos else None,
            "kudos": top_activity.get("kudos_count") if has_kudos else 0,
        },
        "total_prs": total_prs,
        "total_kudos": total_kudos,
        "total_photos": total_photos,
        "total_comments": total_comments,
        "total_mates": total_mates,
        "social_ratio": social_ratio(total_athletes, n),
        "train_time": training_time_profile(hours),
    }
