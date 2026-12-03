"""Application configuration, read from environment variables.

Locally the values come from src/.env (see src/.env.example).
On Render they come from the service's Environment settings; a .env file,
if present, never overrides variables that are already set.
"""
import os

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


STRAVA_CLIENT_ID = _required("STRAVA_CLIENT_ID")
STRAVA_CLIENT_SECRET = _required("STRAVA_CLIENT_SECRET")
STRAVA_REDIRECT_URI = _required("STRAVA_REDIRECT_URI")
SECRET_KEY = _required("SECRET_KEY")

# Where the backend sends the user after login. No trailing slash.
FRONTEND_URL = _required("FRONTEND_URL").rstrip("/")

# Extra origins allowed by CORS, comma separated (e.g. http://localhost:5500).
EXTRA_ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.getenv("EXTRA_ALLOWED_ORIGINS", "").split(",")
    if o.strip()
]

if len(SECRET_KEY) < 16 or SECRET_KEY == "super-secret-production-key":
    raise RuntimeError("SECRET_KEY must be a random string of at least 16 characters")
