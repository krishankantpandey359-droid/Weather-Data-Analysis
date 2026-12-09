import hashlib
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from scripts import download_historical_weather as downloader


class FakeResponse:
    def __init__(self, timezone="Europe/Paris"):
        self.timezone = timezone

    def raise_for_status(self):
        return None

    def json(self):
        return {
            "daily": {
                "time": ["2024-01-01", "2024-01-02"],
                "temperature_2m_mean": [20.0, 21.0],
                "temperature_2m_max": [25.0, 26.0],
                "temperature_2m_min": [15.0, 16.0],
                "relative_humidity_2m_mean": [60.0, 61.0],
                "precipitation_sum": [0.0, 2.0],
                "wind_speed_10m_max": [10.0, 11.0],
            },
            "latitude": 48.85,
            "longitude": 2.35,
            "elevation": 90,
            "timezone": self.timezone,
            "daily_units": {"precipitation_sum": "mm"},
        }


def test_fetch_daily_weather_defaults_to_coordinate_timezone(monkeypatch):
    captured = {}

    def fake_get(url, params, timeout):
        captured.update(url=url, params=params, timeout=timeout)
        return FakeResponse()

    monkeypatch.setattr(downloader.requests, "get", fake_get)
    frame, metadata = downloader.fetch_daily_weather(
        48.85, 2.35, "2024-01-01", "2024-01-02", "Paris"
    )
    assert captured["url"] == downloader.API_URL
    assert captured["params"]["timezone"] == "auto"
    assert metadata["timezone_requested"] == "auto"
    assert metadata["timezone"] == "Europe/Paris"
    assert frame["Date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2024-01-01", "2024-01-02"
    ]


def test_fetch_daily_weather_accepts_explicit_iana_timezone(monkeypatch):
    captured = {}

    def fake_get(url, params, timeout):
        captured.update(params=params)
        return FakeResponse(timezone="America/Los_Angeles")

    monkeypatch.setattr(downloader.requests, "get", fake_get)
    _, metadata = downloader.fetch_daily_weather(
        48.85, 2.35, "2024-01-01", "2024-01-02", "Paris",
        timezone="America/Los_Angeles",
    )
    assert captured["params"]["timezone"] == "America/Los_Angeles"
    assert metadata["timezone_requested"] == "America/Los_Angeles"
    assert metadata["timezone"] == "America/Los_Angeles"


@pytest.mark.parametrize("timezone", ["", "Not/A_Timezone"])
def test_fetch_daily_weather_rejects_invalid_timezone(monkeypatch, timezone):
    monkeypatch.setattr(
        downloader.requests, "get",
        lambda *args, **kwargs: pytest.fail("API must not be called"),
    )
    with pytest.raises(ValueError, match="timezone|IANA"):
        downloader.fetch_daily_weather(
            48.85, 2.35, "2024-01-01", "2024-01-02", "Paris",
            timezone=timezone,
        )


def test_download_weather_passes_timezone_through(monkeypatch, tmp_path):
    captured = {}

    def fake_fetch(*args, **kwargs):
        captured["timezone"] = kwargs.get("timezone", args[5] if len(args) > 5 else "auto")
        return pd.DataFrame({"Date": pd.to_datetime(["2024-01-01"])}), {
            "timezone": "Europe/Paris"
        }

    monkeypatch.setattr(downloader, "fetch_daily_weather", fake_fetch)
    downloader.download_weather(
        48.85, 2.35, "2024-01-01", "2024-01-01", "Paris",
        tmp_path / "weather.csv", timezone="Europe/Paris",
    )
    assert captured["timezone"] == "Europe/Paris"


@pytest.mark.parametrize(
    "latitude,longitude,start,end,label",
    [
        (91, 0, "2024-01-01", "2024-01-02", "X"),
        (0, 181, "2024-01-01", "2024-01-02", "X"),
        (0, 0, "2024-01-03", "2024-01-02", "X"),
        (0, 0, "not-a-date", "2024-01-02", "X"),
        (0, 0, "2024-01-01", "2024-01-02", "  "),
    ],
)
def test_fetch_daily_weather_rejects_invalid_request(
    monkeypatch, latitude, longitude, start, end, label
):
    monkeypatch.setattr(
        downloader.requests, "get",
        lambda *args, **kwargs: pytest.fail("API must not be called"),
    )
    with pytest.raises(ValueError):
        downloader.fetch_daily_weather(latitude, longitude, start, end, label)


def test_fetch_daily_weather_rejects_empty_payload(monkeypatch):
    class EmptyResponse(FakeResponse):
        def json(self):
            return {"daily": None}

    monkeypatch.setattr(
        downloader.requests, "get", lambda *args, **kwargs: EmptyResponse()
    )
    with pytest.raises(ValueError, match="did not include daily observations"):
        downloader.fetch_daily_weather(26.8, 82.7, "2024-01-01", "2024-01-02", "Test")


def test_fetch_daily_weather_rejects_inconsistent_api_arrays(monkeypatch):
    class BadResponse(FakeResponse):
        def json(self):
            payload = super().json()
            payload["daily"]["temperature_2m_mean"] = [20.0]
            return payload

    monkeypatch.setattr(
        downloader.requests, "get", lambda *args, **kwargs: BadResponse()
    )
    with pytest.raises(ValueError, match="inconsistent lengths"):
        downloader.fetch_daily_weather(26.8, 82.7, "2024-01-01", "2024-01-02", "Test")



def test_fetch_daily_weather_reports_full_multiyear_calendar_coverage(monkeypatch):
    dates = pd.date_range("2022-01-01", "2024-12-31", freq="D")

    class MultiYearResponse(FakeResponse):
        def json(self):
            count = len(dates)
            return {
                "daily": {
                    "time": dates.strftime("%Y-%m-%d").tolist(),
                    "temperature_2m_mean": [20.0] * count,
                    "temperature_2m_max": [25.0] * count,
                    "temperature_2m_min": [15.0] * count,
                    "relative_humidity_2m_mean": [60.0] * count,
                    "precipitation_sum": [0.0] * count,
                    "wind_speed_10m_max": [10.0] * count,
                },
                "latitude": 48.85,
                "longitude": 2.35,
                "elevation": 90,
                "timezone": "Europe/Paris",
                "daily_units": {
                    "temperature_2m_mean": "°C",
                    "relative_humidity_2m_mean": "%",
                    "precipitation_sum": "mm",
                    "wind_speed_10m_max": "km/h",
                },
            }

    monkeypatch.setattr(
        downloader.requests, "get",
        lambda *args, **kwargs: MultiYearResponse(),
    )
    frame, metadata = downloader.fetch_daily_weather(
        48.85, 2.35, "2022-01-01", "2024-12-31", "Paris multi-year test"
    )

    assert len(frame) == 1096
    assert metadata["expected_calendar_days"] == 1096
    assert metadata["returned_calendar_days"] == 1096
    assert metadata["missing_calendar_dates"] == []
    assert metadata["calendar_coverage_percent"] == 100.0
    assert frame["Date"].min() == pd.Timestamp("2022-01-01")
    assert frame["Date"].max() == pd.Timestamp("2024-12-31")


def test_fetch_daily_weather_reports_missing_dates_without_hiding_them(monkeypatch):
    class GappedResponse(FakeResponse):
        def json(self):
            payload = super().json()
            payload["daily"]["time"] = ["2024-01-01", "2024-01-03"]
            for variable in downloader.DAILY_VARIABLES:
                payload["daily"][variable] = payload["daily"][variable][:1] * 2
            return payload

    monkeypatch.setattr(
        downloader.requests, "get",
        lambda *args, **kwargs: GappedResponse(),
    )
    _, metadata = downloader.fetch_daily_weather(
        48.85, 2.35, "2024-01-01", "2024-01-03", "Paris"
    )
    assert metadata["expected_calendar_days"] == 3
    assert metadata["returned_calendar_days"] == 2
    assert metadata["missing_calendar_dates"] == ["2024-01-02"]
    assert metadata["calendar_coverage_percent"] == round(2 / 3 * 100, 2)


def test_download_weather_writes_csv_and_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(
        downloader.requests, "get", lambda *args, **kwargs: FakeResponse()
    )
    output = tmp_path / "nested" / "history.csv"
    frame, metadata, metadata_path = downloader.download_weather(
        48.85, 2.35, "2024-01-01", "2024-01-02", "Paris", output
    )
    assert output.is_file()
    assert metadata_path.is_file()
    saved = pd.read_csv(output)
    assert list(saved.columns) == downloader.OUTPUT_COLUMNS
    sidecar = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert sidecar["records"] == 2
    assert sidecar["csv_file"] == "history.csv"
    assert sidecar["timezone_requested"] == "auto"
    assert sidecar["csv_file_size_bytes"] == output.stat().st_size
    assert sidecar["csv_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert metadata["requested_to_returned_grid_offset_km"] == 0.0
    assert metadata["model"] == "ERA5"


@pytest.mark.parametrize(
    "field,values,message",
    [
        ("relative_humidity_2m_mean", [60.0, 101.0], "humidity must be between"),
        ("precipitation_sum", [0.0, -1.0], "precipitation cannot be negative"),
        ("wind_speed_10m_max", [10.0, -1.0], "wind speed cannot be negative"),
        ("temperature_2m_min", [26.0, 16.0], "temperatures are inconsistent"),
    ],
)
def test_fetch_daily_weather_rejects_invalid_weather_domains(
    monkeypatch, field, values, message
):
    class InvalidDomainResponse(FakeResponse):
        def json(self):
            payload = super().json()
            payload["daily"][field] = values
            return payload

    monkeypatch.setattr(
        downloader.requests, "get",
        lambda *args, **kwargs: InvalidDomainResponse(),
    )
    with pytest.raises(ValueError, match=message):
        downloader.fetch_daily_weather(
            26.8, 82.7, "2024-01-01", "2024-01-02", "Test"
        )


def test_fetch_daily_weather_rejects_dates_outside_requested_range(monkeypatch):
    class OutOfRangeResponse(FakeResponse):
        def json(self):
            payload = super().json()
            payload["daily"]["time"] = ["2023-12-31", "2024-01-02"]
            return payload

    monkeypatch.setattr(
        downloader.requests, "get",
        lambda *args, **kwargs: OutOfRangeResponse(),
    )
    with pytest.raises(ValueError, match="outside the requested range"):
        downloader.fetch_daily_weather(
            26.8, 82.7, "2024-01-01", "2024-01-02", "Test"
        )


def test_fetch_daily_weather_preserves_local_dates_across_dst_transition(monkeypatch):
    class DstResponse(FakeResponse):
        def json(self):
            dates = [
                "2024-03-29",
                "2024-03-30",
                "2024-03-31",
                "2024-04-01",
                "2024-04-02",
            ]
            payload = super().json()
            payload["daily"]["time"] = dates
            for variable in downloader.DAILY_VARIABLES:
                payload["daily"][variable] = payload["daily"][variable][:1] * len(dates)
            payload["timezone"] = "Europe/Paris"
            return payload

    captured = {}
    def fake_get(url, params, timeout):
        captured.update(params=params)
        return DstResponse(timezone="Europe/Paris")

    monkeypatch.setattr(downloader.requests, "get", fake_get)
    frame, metadata = downloader.fetch_daily_weather(
        48.85, 2.35, "2024-03-29", "2024-04-02", "Paris",
        timezone="Europe/Paris",
    )

    assert captured["params"]["timezone"] == "Europe/Paris"
    assert metadata["timezone"] == "Europe/Paris"
    assert frame["Date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2024-03-29", "2024-03-30", "2024-03-31", "2024-04-01", "2024-04-02"
    ]
    assert frame["Date"].is_monotonic_increasing
    assert not frame["Date"].duplicated().any()


@pytest.mark.parametrize(
    "start_date,end_date",
    [
        ("01/02/2024", "2024-02-02"),
        ("2024-02-01T00:00:00", "2024-02-02"),
        ("2024-02-30", "2024-03-01"),
        ("2024-02-01", "02-02-2024"),
    ],
)
def test_fetch_daily_weather_rejects_non_iso_or_invalid_calendar_dates(
    monkeypatch, start_date, end_date
):
    monkeypatch.setattr(
        downloader.requests, "get",
        lambda *args, **kwargs: pytest.fail("API must not be called"),
    )
    with pytest.raises(ValueError, match="YYYY-MM-DD|valid calendar date"):
        downloader.fetch_daily_weather(
            48.85, 2.35, start_date, end_date, "Paris"
        )
