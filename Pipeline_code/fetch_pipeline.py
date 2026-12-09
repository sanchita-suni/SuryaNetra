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


def fetch_satellite_image(lat, lon, sample_id, output_dir, api_key=None):
    """Save <output_dir>/<sample_id>.png and return its path, or None on failure."""
    api_key = api_key or get_api_key()
    if not api_key:
        print(f"   ! No {KEY_NAME} set: cannot fetch live imagery (use demo mode).")
        return None
    params = {"center": f"{lat},{lon}", "zoom": ZOOM_LEVEL, "size": IMAGE_SIZE,
              "maptype": MAP_TYPE, "key": api_key}
    try:
        r = requests.get("https://maps.googleapis.com/maps/api/staticmap", params=params, timeout=20)
        r.raise_for_status()
        if not r.headers.get("content-type", "").startswith("image"):
            print(f"   ! Google API error for {sample_id}: {r.text[:200]}")
            return None
        img = Image.open(BytesIO(r.content)).convert("RGB")
        os.makedirs(output_dir, exist_ok=True)
        path = os.path.join(output_dir, f"{sample_id}.png")
        img.save(path)
        return path
    except Exception as e:  # network errors must not take the app down
        # Don't echo the request URL: it contains the key.
        print(f"   ! Fetch failed for {sample_id}: {type(e).__name__}")
        return None


if __name__ == "__main__":
    import pandas as pd
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Fetch tiles for every row of an xlsx")
    ap.add_argument("--input", default=os.path.join(base, "input", "coordinates.xlsx"))
    ap.add_argument("--images", default=os.path.join(base, "output", "images"))
    a = ap.parse_args()
    for _, row in pd.read_excel(a.input).iterrows():
        p = fetch_satellite_image(row["latitude"], row["longitude"], str(row["sample_id"]), a.images)
        print(row["sample_id"], "->", p)
