from __future__ import annotations

import pytest

from scripts.validate_live_era5 import validate_live_range


def test_live_validation_requires_at_least_two_calendar_years(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "scripts.validate_live_era5.download_weather",
        lambda **kwargs: pytest.fail("Live API must not be called for a short range"),
    )
    with pytest.raises(ValueError, match="731 inclusive"):
        validate_live_range(
            51.5072, -0.1276, "London example grid",
            "2025-01-01", "2025-12-31", tmp_path,
        )


def test_live_validation_rejects_non_iso_dates_before_api_call(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "scripts.validate_live_era5.download_weather",
        lambda **kwargs: pytest.fail("Live API must not be called for invalid dates"),
    )
    with pytest.raises(ValueError, match="ISO YYYY-MM-DD"):
        validate_live_range(
            51.5072, -0.1276, "London example grid",
            "01/01/2022", "2025-12-31", tmp_path,
        )
