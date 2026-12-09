"""Download daily ERA5 historical weather data from Open-Meteo.

The downloader writes a unit-labelled CSV and a JSON provenance sidecar.
The original seven-row weather.csv remains a separate teaching example.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import requests

API_URL = "https://archive-api.open-meteo.com/v1/archive"
DAILY_VARIABLES = [
    "temperature_2m_mean",
    "temperature_2m_max",
    "temperature_2m_min",
    "relative_humidity_2m_mean",
    "precipitation_sum",
    "wind_speed_10m_max",
]
OUTPUT_COLUMNS = [
    "Date",
    "Temperature_Mean_C",
    "Temperature_Max_C",
    "Temperature_Min_C",
    "Humidity_Mean_Percent",
    "Precipitation_Sum_mm",
    "Wind_Speed_Max_kmh",
]


def _validate_timezone(timezone: str) -> str:
    """Return 'auto' or a valid IANA timezone name."""
    if not isinstance(timezone, str) or not timezone.strip():
        raise ValueError("timezone must be 'auto' or a valid IANA timezone")
    timezone = timezone.strip()
    if timezone.lower() == "auto":
        return "auto"
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Unknown IANA timezone: {timezone}") from exc
    return timezone


def _coordinate_offset_km(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    """Calculate great-circle separation between requested and returned grid coordinates."""
    radius_km = 6371.0088
    phi_a, phi_b = math.radians(latitude_a), math.radians(latitude_b)
    delta_phi = math.radians(latitude_b - latitude_a)
    delta_lambda = math.radians(longitude_b - longitude_a)
    value = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi_a) * math.cos(phi_b) * math.sin(delta_lambda / 2) ** 2
    )
    return 2 * radius_km * math.asin(math.sqrt(min(1.0, value)))


def _parse_iso_date(value: str, field_name: str) -> pd.Timestamp:
    """Parse a calendar date in strict YYYY-MM-DD format."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{field_name} must use YYYY-MM-DD format")
    try:
        return pd.Timestamp(date.fromisoformat(value))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid calendar date") from exc


def fetch_daily_weather(
    latitude: float,
    longitude: float,
    start_date: str,
    end_date: str,
    location_label: str,
    timezone: str = "auto",
):
    """Fetch ERA5 daily values and return a normalized frame and provenance.

    timezone='auto' asks Open-Meteo to resolve the local timezone from the
    supplied coordinates. An explicit IANA timezone overrides it.
    """
    if not -90 <= latitude <= 90:
        raise ValueError("latitude must be between -90 and 90")
    if not -180 <= longitude <= 180:
        raise ValueError("longitude must be between -180 and 180")
    if not isinstance(location_label, str) or not location_label.strip():
        raise ValueError("location_label must not be blank")
    timezone = _validate_timezone(timezone)

    start = _parse_iso_date(start_date, "start_date")
    end = _parse_iso_date(end_date, "end_date")
    if start > end:
        raise ValueError("start_date must be on or before end_date")

    params = {
        "latitude": latitude,
        "longitude": longitude,
        "start_date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
        "daily": ",".join(DAILY_VARIABLES),
        "timezone": timezone,
        "temperature_unit": "celsius",
        "wind_speed_unit": "kmh",
        "precipitation_unit": "mm",
        "models": "era5",
    }
    response = requests.get(API_URL, params=params, timeout=60)
    response.raise_for_status()
    payload = response.json()
    if payload.get("error"):
        raise ValueError(payload.get("reason", "Open-Meteo returned an error"))

    daily = payload.get("daily") or {}
    dates = daily.get("time") or []
    if not dates:
        raise ValueError("Open-Meteo response did not include daily observations")

    missing = [name for name in DAILY_VARIABLES if name not in daily]
    if missing:
        raise ValueError(f"Open-Meteo response is missing daily variables: {missing}")
    lengths = {len(daily[name]) for name in DAILY_VARIABLES}
    if len(lengths) != 1 or lengths != {len(dates)}:
        raise ValueError("Open-Meteo daily variables have inconsistent lengths")

    frame = pd.DataFrame({
        "Date": pd.to_datetime(dates, errors="raise"),
        "Temperature_Mean_C": daily["temperature_2m_mean"],
        "Temperature_Max_C": daily["temperature_2m_max"],
        "Temperature_Min_C": daily["temperature_2m_min"],
        "Humidity_Mean_Percent": daily["relative_humidity_2m_mean"],
        "Precipitation_Sum_mm": daily["precipitation_sum"],
        "Wind_Speed_Max_kmh": daily["wind_speed_10m_max"],
    })
    for column in OUTPUT_COLUMNS[1:]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if frame[OUTPUT_COLUMNS[1:]].isna().any().any():
        raise ValueError("Open-Meteo response contains missing or non-numeric values")
    import numpy as np
    if not np.isfinite(frame[OUTPUT_COLUMNS[1:]].to_numpy(dtype=float)).all():
        raise ValueError("Open-Meteo response contains non-finite numeric values")
    if frame["Date"].duplicated().any():
        raise ValueError("Open-Meteo response contains duplicate dates")
    if not frame["Date"].between(start.normalize(), end.normalize()).all():
        raise ValueError("Open-Meteo response contains dates outside the requested range")
    if not frame["Humidity_Mean_Percent"].between(0, 100).all():
        raise ValueError("Open-Meteo humidity must be between 0 and 100 percent")
    if (frame["Precipitation_Sum_mm"] < 0).any():
        raise ValueError("Open-Meteo precipitation cannot be negative")
    if (frame["Wind_Speed_Max_kmh"] < 0).any():
        raise ValueError("Open-Meteo wind speed cannot be negative")
    if (
        (frame["Temperature_Min_C"] > frame["Temperature_Mean_C"]).any()
        or (frame["Temperature_Mean_C"] > frame["Temperature_Max_C"]).any()
    ):
        raise ValueError("Open-Meteo minimum, mean and maximum temperatures are inconsistent")

    expected_dates = pd.date_range(start.normalize(), end.normalize(), freq="D")
    returned_dates = pd.DatetimeIndex(frame["Date"]).normalize().unique()
    missing_dates = expected_dates.difference(returned_dates)
    calendar_coverage = round(
        len(returned_dates) / len(expected_dates) * 100, 2
    )

    returned_latitude = payload.get("latitude")
    returned_longitude = payload.get("longitude")
    if returned_latitude is None or returned_longitude is None:
        raise ValueError("Open-Meteo response is missing returned grid coordinates")
    returned_latitude = float(returned_latitude)
    returned_longitude = float(returned_longitude)
    if (
        not math.isfinite(returned_latitude)
        or not math.isfinite(returned_longitude)
        or not -90 <= returned_latitude <= 90
        or not -180 <= returned_longitude <= 180
    ):
        raise ValueError("Open-Meteo returned invalid grid coordinates")
    coordinate_offset = _coordinate_offset_km(
        float(latitude), float(longitude), returned_latitude, returned_longitude
    )
    returned_timezone = payload.get("timezone")
    if not isinstance(returned_timezone, str) or not returned_timezone.strip():
        raise ValueError("Open-Meteo response is missing its resolved timezone")

    metadata = {
        "provider": "Open-Meteo",
        "api": API_URL,
        "source_documentation": "https://open-meteo.com/en/docs/historical-weather-api",
        "model": "ERA5",
        "location_label": location_label.strip(),
        "latitude_requested": latitude,
        "longitude_requested": longitude,
        "latitude_returned": returned_latitude,
        "longitude_returned": returned_longitude,
        "requested_to_returned_grid_offset_km": round(coordinate_offset, 3),
        "elevation_m": payload.get("elevation"),
        "timezone_requested": timezone,
        "timezone": returned_timezone,
        "requested_start_date": start.date().isoformat(),
        "requested_end_date": end.date().isoformat(),
        "returned_start_date": frame["Date"].min().date().isoformat(),
        "returned_end_date": frame["Date"].max().date().isoformat(),
        "expected_calendar_days": int(len(expected_dates)),
        "returned_calendar_days": int(len(returned_dates)),
        "missing_calendar_dates": [
            value.date().isoformat() for value in missing_dates
        ],
        "calendar_coverage_percent": calendar_coverage,
        "daily_units": payload.get("daily_units", {}),
        "variables": DAILY_VARIABLES,
        "output_columns": OUTPUT_COLUMNS,
        "license": "CC BY 4.0; attribution required. Verify current Open-Meteo terms before reuse.",
        "attribution": "Weather data by Open-Meteo.com",
        "model_note": "ERA5 gridded reanalysis estimates, not direct weather-station measurements.",
    }
    return frame, metadata


def download_weather(
    latitude: float,
    longitude: float,
    start_date: str,
    end_date: str,
    location_label: str,
    output_csv: str | Path,
    timezone: str = "auto",
):
    """Fetch and persist CSV plus provenance JSON."""
    frame, metadata = fetch_daily_weather(
        latitude, longitude, start_date, end_date, location_label, timezone
    )
    output = Path(output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(output, index=False)
    csv_bytes = output.read_bytes()
    metadata["csv_file"] = output.name
    metadata["csv_file_size_bytes"] = len(csv_bytes)
    metadata["csv_sha256"] = hashlib.sha256(csv_bytes).hexdigest()
    metadata["records"] = len(frame)
    metadata_path = output.with_suffix(".metadata.json")
    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return frame, metadata, metadata_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latitude", type=float, required=True)
    parser.add_argument("--longitude", type=float, required=True)
    parser.add_argument("--location-label", required=True)
    parser.add_argument("--start-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="YYYY-MM-DD")
    parser.add_argument(
        "--timezone",
        default="auto",
        help="IANA timezone name (default: auto, resolved from coordinates)",
    )
    parser.add_argument("--output", default="data/external/era5_daily.csv")
    args = parser.parse_args()
    frame, metadata, metadata_path = download_weather(
        args.latitude, args.longitude, args.start_date, args.end_date,
        args.location_label, args.output, args.timezone,
    )
    print(f"Saved {len(frame)} daily records to {args.output}")
    print(f"Saved provenance metadata to {metadata_path}")
    print(f"Source: Open-Meteo ERA5; timezone: {metadata.get('timezone')}")


if __name__ == "__main__":
    main()
