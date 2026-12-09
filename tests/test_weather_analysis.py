import json
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "weather-Data-Analysis.py"
DATA = PROJECT / "weather.csv"


def run_script(data, output):
    env = os.environ.copy()
    env["MPLBACKEND"] = "Agg"
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--data", str(data), "--output-dir", str(output)],
        cwd=PROJECT, env=env, text=True, capture_output=True,
    )


def test_dataset_schema_and_summary_values():
    df = pd.read_csv(DATA)
    assert {"Date", "Temperature", "Humidity", "Rainfall", "Weather"} <= set(df.columns)
    assert len(df) == 7
    assert round(df["Temperature"].mean(), 2) == 25.0
    assert round(df["Humidity"].mean(), 2) == 66.86
    assert df["Rainfall"].sum() == 18


def test_full_analysis_exports_charts_and_summary_metrics(tmp_path):
    result = run_script(DATA, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Average Temperature (°C): 25.0" in result.stdout
    assert "Average Humidity (%): 66.86" in result.stdout
    assert "Rainy Days: 4 (57.14%)" in result.stdout
    for name in ("temperature_trend.png", "rainfall_analysis.png", "weather_distribution.png"):
        output = tmp_path / name
        assert output.is_file() and output.stat().st_size > 0
    summary = json.loads((tmp_path / "weather_summary.json").read_text(encoding="utf-8"))
    assert summary["records"] == 7
    assert summary["date_start"] == "2024-01-01"
    assert summary["date_end"] == "2024-01-07"
    assert summary["average_temperature_c"] == 25.0
    assert summary["median_temperature_c"] == 25.0
    assert summary["minimum_temperature_c"] == 22.0
    assert summary["maximum_temperature_c"] == 28.0
    assert summary["average_humidity_percent"] == 66.86
    assert summary["total_rainfall_dataset_units"] == 18.0
    assert summary["average_daily_rainfall_dataset_units"] == round(18 / 7, 2)
    assert summary["rainy_days"] == 4
    assert summary["rainy_day_share_percent"] == round(4 / 7 * 100, 2)
    assert summary["weather_category_counts"] == {"Cloudy": 2, "Rainy": 3, "Sunny": 2}
    assert summary["calendar_day_coverage_percent"] == 100.0
    assert summary["missing_calendar_days"] == []
    assert summary["rainfall_unit"] is None
    assert summary["dataset_sha256"]


def test_missing_dataset_fails_with_clear_error(tmp_path):
    result = run_script(tmp_path / "missing.csv", tmp_path / "out")
    assert result.returncode != 0
    assert "Weather dataset not found" in result.stderr


def test_invalid_humidity_is_rejected(tmp_path):
    frame = pd.read_csv(DATA)
    frame.loc[0, "Humidity"] = 101
    invalid = tmp_path / "invalid_humidity.csv"
    frame.to_csv(invalid, index=False)
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "Humidity values must be between 0 and 100" in result.stderr


def test_negative_rainfall_is_rejected(tmp_path):
    frame = pd.read_csv(DATA)
    frame.loc[0, "Rainfall"] = -1
    invalid = tmp_path / "negative_rainfall.csv"
    frame.to_csv(invalid, index=False)
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "Rainfall values cannot be negative" in result.stderr


def test_duplicate_dates_are_rejected(tmp_path):
    frame = pd.read_csv(DATA)
    frame.loc[1, "Date"] = frame.loc[0, "Date"]
    invalid = tmp_path / "duplicate_dates.csv"
    frame.to_csv(invalid, index=False)
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "duplicate calendar dates" in result.stderr


def test_calendar_coverage_detects_missing_days(tmp_path):
    frame = pd.read_csv(DATA).drop(index=3)
    incomplete = tmp_path / "incomplete.csv"
    frame.to_csv(incomplete, index=False)
    result = run_script(incomplete, tmp_path / "out")
    assert result.returncode == 0, result.stderr
    summary = json.loads((tmp_path / "out" / "weather_summary.json").read_text(encoding="utf-8"))
    assert summary["calendar_span_days"] == 7
    assert summary["observed_calendar_days"] == 6
    assert summary["missing_calendar_days"] == ["2024-01-04"]
    assert summary["calendar_day_coverage_percent"] == round(6 / 7 * 100, 2)


def test_duplicate_calendar_dates_with_different_times_are_rejected(tmp_path):
    frame = pd.read_csv(DATA)
    parsed = pd.to_datetime(frame["Date"])
    frame["Date"] = parsed.dt.strftime("%Y-%m-%d %H:%M:%S")
    frame.loc[1, "Date"] = (pd.Timestamp(frame.loc[0, "Date"]) + pd.Timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S")
    invalid = tmp_path / "duplicate_calendar_dates.csv"
    frame.to_csv(invalid, index=False)
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "duplicate calendar dates" in result.stderr


def test_weather_category_whitespace_and_case_are_normalized(tmp_path):
    frame = pd.read_csv(DATA)
    frame.loc[0, "Weather"] = " sunny "
    modified = tmp_path / "category_variation.csv"
    frame.to_csv(modified, index=False)
    result = run_script(modified, tmp_path / "out")
    assert result.returncode == 0, result.stderr
    summary = json.loads((tmp_path / "out" / "weather_summary.json").read_text(encoding="utf-8"))
    assert summary["weather_category_counts"] == {"Cloudy": 2, "Rainy": 3, "Sunny": 2}


def test_weather_category_blank_values_are_rejected(tmp_path):
    frame = pd.read_csv(DATA)
    frame.loc[0, "Weather"] = "   "
    invalid = tmp_path / "blank_weather.csv"
    frame.to_csv(invalid, index=False)
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "Weather descriptions must not be blank" in result.stderr


def test_duplicate_csv_headers_are_rejected_before_pandas_renames_them(tmp_path):
    invalid = tmp_path / "duplicate_headers.csv"
    invalid.write_text(
        "Date,Temperature,Humidity,Rainfall,Weather,Temperature\n"
        "2024-01-01,22,60,0,Sunny,23\n",
        encoding="utf-8",
    )
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "duplicate column names" in result.stderr
    assert "Temperature" in result.stderr


def test_blank_csv_header_is_rejected(tmp_path):
    invalid = tmp_path / "blank_header.csv"
    invalid.write_text(
        "Date,Temperature,Humidity,Rainfall,Weather,\n"
        "2024-01-01,22,60,0,Sunny,extra\n",
        encoding="utf-8",
    )
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "blank column names" in result.stderr


def test_header_whitespace_is_normalized_before_duplicate_check(tmp_path):
    invalid = tmp_path / "duplicate_trimmed_headers.csv"
    invalid.write_text(
        "Date,Temperature, Temperature,Humidity,Rainfall,Weather\n"
        "2024-01-01,22,23,60,0,Sunny\n",
        encoding="utf-8",
    )
    result = run_script(invalid, tmp_path / "out")
    assert result.returncode != 0
    assert "duplicate column names" in result.stderr


def test_sample_weather_metadata_fingerprints_exact_csv_bytes():
    metadata_path = PROJECT / "data" / "sample_weather_metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    payload = DATA.read_bytes()
    assert metadata["file_size_bytes"] == len(payload)
    assert metadata["sha256"] == hashlib.sha256(payload).hexdigest()
    assert metadata["git_blob_sha"]
    assert metadata["rows"] == len(pd.read_csv(DATA))
    assert metadata["source_provider"] is None
    assert metadata["rainfall_unit"] is None
    assert metadata["timezone"].startswith("not recorded")
    assert metadata["license_status"] == "unknown"
