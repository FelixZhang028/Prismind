"""全市场因子画像预计算。测试只在临时目录里模拟数据落盘。"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from app.quant import daily_schedule, factor_profiles
from quant_platform.ai_research import report


@pytest.fixture
def market(tmp_path, monkeypatch):
    root = tmp_path / "market"
    bars = root / "daily_bars" / "year=2026"
    bars.mkdir(parents=True)
    (bars / "part.parquet").write_bytes(b"bars")
    day = pd.Timestamp("2026-12-24")
    repo = SimpleNamespace(root=root, daily_bar_bounds=lambda: (day, day))
    compute = Mock(return_value=pd.DataFrame({"value": [1.0]}))
    monkeypatch.setattr(report, "compute_cross_section", compute)
    monkeypatch.setattr(factor_profiles, "market_repository", lambda: repo)
    monkeypatch.setenv("FELLOWQUANT_FACTOR_PROFILE", "on")
    monkeypatch.setenv("FELLOWQUANT_DAILY_UPDATE", "on")
    monkeypatch.setenv("FELLOWQUANT_DAILY_UPDATE_TIME", "18:05")
    now = datetime(2026, 12, 24, 20, tzinfo=daily_schedule.CHINA)
    monkeypatch.setattr(daily_schedule, "china_now", lambda: now)
    return repo, day, compute


def test_unrelated_writes_reuse_one_profile_even_after_restart(market):
    repo, day, compute = market
    for i in range(24):
        (repo.root / "index_constituents.parquet").write_bytes(b"x" * (i + 1))
        if i == 12:
            report._FACTOR_CACHE.clear()
        assert report.ensure_cross_section(repo, day, background=False, exact=True) is not None
    assert compute.call_count == 1


@pytest.mark.parametrize("table", [
    "daily_bars/year=2026/part.parquet", "daily_indicators/year=2026/part.parquet",
    "quarterly_fundamentals.parquet", "corporate_actions.parquet",
])
def test_corrections_refresh_same_day_profile(market, table):
    repo, day, compute = market
    warmer = factor_profiles.FactorProfileWarmer(SimpleNamespace(records=lambda: []))
    assert warmer.tick()
    path = repo.root / table
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"corrected")
    assert report.known_cross_section(repo, day, exact=False) is not None
    assert warmer.tick()
    assert not warmer.tick()
    assert compute.call_count == 2


def test_wait_for_update_and_scheduled_retry_then_compute_once(market):
    repo, day, compute = market
    job = dict(datasets=["daily"], end_date=day.date().isoformat(), updated_at="2026-12-24T19:55:00+08:00")
    warmer = factor_profiles.FactorProfileWarmer(SimpleNamespace(records=lambda: [job]))
    for i, status in enumerate(["STARTING", "RUNNING", "RETRYING", "PARTIAL", "RUNNING"]):
        job["status"] = status
        (repo.root / "corporate_actions.parquet").write_bytes(b"x" * (i + 1))
        assert not warmer.tick()
    compute.assert_not_called()
    job.update(status="SUCCESS", result={"market": "updated"})
    assert warmer.tick()
    assert not warmer.tick()
    compute.assert_called_once_with(repo, day)


def test_same_day_requests_do_not_overlap_across_versions(market):
    repo, day, compute = market

    def during_compute(repository, trade_ts):
        if compute.call_count == 1:
            (repo.root / "quarterly_fundamentals.parquet").write_bytes(b"late")
            assert report.ensure_cross_section(repository, trade_ts, background=False) is None
        return pd.DataFrame({"value": [1.0]})

    compute.side_effect = during_compute
    assert report.ensure_cross_section(repo, day, background=False) is not None
    assert compute.call_count == 1
    assert report.ensure_cross_section(repo, day, background=False, exact=True) is not None
    assert compute.call_count == 2


def test_failure_retries_and_new_day_gets_its_own_profile(market):
    repo, day, compute = market
    warmer = factor_profiles.FactorProfileWarmer(SimpleNamespace(records=lambda: []))
    compute.side_effect = [OSError("read failed"), compute.return_value, compute.return_value]
    assert not warmer.tick()
    assert warmer.tick()
    assert not warmer.tick()
    tomorrow = day + pd.Timedelta(days=1)
    repo.daily_bar_bounds = lambda: (day, tomorrow)
    assert warmer.tick()
    assert not warmer.tick()
    assert compute.call_count == 3
    compute.assert_called_with(repo, tomorrow)


def test_manual_updates_defer_warming_but_not_on_demand_analysis(market):
    repo, day, compute = market
    jobs = [dict(status="RUNNING", datasets=["fundamentals"])]
    warmer = factor_profiles.FactorProfileWarmer(SimpleNamespace(records=lambda: jobs))
    assert not warmer.tick()
    compute.assert_not_called()
    assert report.ensure_cross_section(repo, day, background=False) is not None
    jobs.clear()
    assert not warmer.tick()
    compute.assert_called_once_with(repo, day)
