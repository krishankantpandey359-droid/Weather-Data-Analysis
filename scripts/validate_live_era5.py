"""Run a live, multi-year Open-Meteo ERA5 API validation."""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path

from scripts.download_historical_weather import download_weather
from scripts.analyze_historical_weather import analyze_historical_weather


def validate_live_range(
    latitude: float,
    longitude: float,
    location_label: str,
    start_date: str,
    end_date: str,
    output_dir: str | Path,
    minimum_coverage: float = 98.0,
) -> dict:
    """Download, fingerprint, and analyze a live multi-year ERA5 date range."""
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError as exc:
        raise ValueError("Dates must use valid ISO YYYY-MM-DD format") from exc

    if start.isoformat() != start_date or end.isoformat() != end_date:
        raise ValueError("Dates must use strict YYYY-MM-DD format")
    if (end - start).days < 730:
        raise ValueError("Live validation requires at least 731 inclusive calendar days")
    if not 0.0 < minimum_coverage <= 100.0:
        raise ValueError("minimum_coverage must be in (0, 100]")

    root = Path(output_dir)
    csv_path = root / "era5_live_multiyear.csv"
    frame, metadata, sidecar = download_weather(
        latitude=latitude,
        longitude=longitude,
        start_date=start_date,
        end_date=end_date,
        location_label=location_label,
        output_csv=csv_path,
        timezone="auto",
    )
    coverage = float(metadata["calendar_coverage_percent"])
    if coverage < minimum_coverage:
        raise RuntimeError(
            f"ERA5 calendar coverage {coverage:.2f}% is below "
            f"the required {minimum_coverage:.2f}%"
        )

    expected_start = start.isoformat()
    expected_end = end.isoformat()
    if metadata["returned_start_date"] != expected_start:
        raise RuntimeError(
            f"Returned start date {metadata['returned_start_date']} "
            f"does not match requested {expected_start}"
        )
    if metadata["returned_end_date"] != expected_end:
        raise RuntimeError(
            f"Returned end date {metadata['returned_end_date']} "
            f"does not match requested {expected_end}"
        )
    if metadata.get("timezone") in (None, ""):
        raise RuntimeError("Open-Meteo did not return a coordinate-resolved timezone")
    coordinate_offset_km = metadata.get("requested_to_returned_grid_offset_km")
    if coordinate_offset_km is None or coordinate_offset_km > 50:
        raise RuntimeError(
            "Returned ERA5 grid coordinate is missing or more than 50 km "
            "from the requested coordinate"
        )

    analysis = analyze_historical_weather(csv_path, root / "analysis")
    result = {
        "status": "passed",
        "provider": metadata["provider"],
        "model": metadata["model"],
        "location_label": metadata["location_label"],
        "latitude_requested": metadata["latitude_requested"],
        "longitude_requested": metadata["longitude_requested"],
        "latitude_returned": metadata["latitude_returned"],
        "longitude_returned": metadata["longitude_returned"],
        "requested_to_returned_grid_offset_km": coordinate_offset_km,
        "timezone": metadata["timezone"],
        "requested_start_date": expected_start,
        "requested_end_date": expected_end,
        "expected_calendar_days": metadata["expected_calendar_days"],
        "returned_calendar_days": metadata["returned_calendar_days"],
        "missing_calendar_dates": metadata["missing_calendar_dates"],
        "calendar_coverage_percent": coverage,
        "minimum_required_coverage_percent": minimum_coverage,
        "csv_file": csv_path.name,
        "metadata_file": sidecar.name,
        "analysis_summary_file": "analysis/historical_weather_summary.json",
        "analysis_records": analysis["records"],
        "dataset_note": "ERA5 gridded reanalysis estimates, not local weather station observations.",
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "live_validation_summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latitude", type=float, required=True)
    parser.add_argument("--longitude", type=float, required=True)
    parser.add_argument("--location-label", required=True)
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--output-dir", default="artifacts/live-era5")
    parser.add_argument("--minimum-coverage", type=float, default=98.0)
    args = parser.parse_args()

    result = validate_live_range(
        args.latitude,
        args.longitude,
        args.location_label,
        args.start_date,
        args.end_date,
        args.output_dir,
        args.minimum_coverage,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
