"""Fetch a satellite tile for (lat, lon) from the Google Maps Static API.

The API key is read from, in order:
  1. the GOOGLE_MAPS_API_KEY environment variable
  2. Streamlit secrets (`.streamlit/secrets.toml` locally, or the app's Secrets on
     Streamlit Community Cloud) under the same name.
It is never stored in the code. Without a key the app runs in demo mode.
"""
import argparse
import os
from io import BytesIO

import requests
from PIL import Image

ZOOM_LEVEL = 20
IMAGE_SIZE = "640x640"
MAP_TYPE = "satellite"
KEY_NAME = "GOOGLE_MAPS_API_KEY"


def get_api_key():
    key = os.environ.get(KEY_NAME, "").strip()
    if key:
        return key
    try:
        import streamlit as st
        return str(st.secrets.get(KEY_NAME, "")).strip() or None
    except Exception:  # no streamlit, or no secrets file
        return None


# Google's plain-text 403 reasons -> what to change in Google Cloud Console.
_HINTS = [
    ("api key is invalid", "The key value is wrong. Re-paste it into Secrets with no extra spaces or quotes."),
    ("not authorized to use this api", "Enable the **Maps Static API** for the key's project, and if the key has "
                                       "API restrictions, add Maps Static API to the allowed list."),
    ("referer", "The key is restricted to HTTP referrers (websites). Server-side calls send no referrer: set "
                "Application restrictions to *None* and restrict by API instead."),
    ("billing", "Enable billing on the Google Cloud project (Maps Platform needs it even within the free tier)."),
    ("must use an api key", "No key reached Google. Check the secret is named exactly GOOGLE_MAPS_API_KEY."),
    ("quota", "Daily quota exceeded. Raise it in Google Cloud Console or wait for the reset."),
]


def _explain(status, text, api_key):
    msg = (text or "").strip().replace(api_key, "***")[:300]
    hint = next((h for k, h in _HINTS if k in msg.lower()), None)
    return f"Google returned HTTP {status}: {msg or 'no details'}" + (f"\n\n**Fix:** {hint}" if hint else "")


def fetch_satellite_image(lat, lon, sample_id, output_dir, api_key=None):
    """Save <output_dir>/<sample_id>.png. Returns (path, None) on success, (None, reason) on failure.

    The reason is safe to display: the key is never part of it.
    """
    api_key = api_key or get_api_key()
    if not api_key:
        return None, f"No {KEY_NAME} set: live imagery is unavailable (demo mode still works)."
    params = {"center": f"{lat},{lon}", "zoom": ZOOM_LEVEL, "size": IMAGE_SIZE,
              "maptype": MAP_TYPE, "key": api_key}
    try:
        r = requests.get("https://maps.googleapis.com/maps/api/staticmap", params=params, timeout=20)
    except requests.RequestException as e:
        # Don't echo the exception text: it can contain the request URL, which contains the key.
        return None, f"Network error reaching Google ({type(e).__name__}). Try again."
    if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image"):
        return None, _explain(r.status_code, r.text, api_key)
    try:
        img = Image.open(BytesIO(r.content)).convert("RGB")
    except Exception:
        return None, "Google returned data that is not a readable image."
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, f"{sample_id}.png")
    img.save(path)
    return path, None


if __name__ == "__main__":
    import pandas as pd
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Fetch tiles for every row of an xlsx")
    ap.add_argument("--input", default=os.path.join(base, "input", "coordinates.xlsx"))
    ap.add_argument("--images", default=os.path.join(base, "output", "images"))
    a = ap.parse_args()
    for _, row in pd.read_excel(a.input).iterrows():
        p, err = fetch_satellite_image(row["latitude"], row["longitude"], str(row["sample_id"]), a.images)
        print(row["sample_id"], "->", p or err)
