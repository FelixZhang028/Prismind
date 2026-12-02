"""Tests for delisting settlement generation, gap diagnostics, and detailed error messages."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pandas as pd

from app.routes import workspace
from quant_platform.application.data_service import DataCenterService
from quant_platform.core.exceptions import BacktestValidityError
from quant_platform.data.full_market_backfill import FullMarketBackfill
from quant_platform.data.repositories.parquet_repository import ParquetMarketDataRepository
from quant_platform.data.repositories.raw_repository import RawDataRepository


def test_friendly_engine_error_preserves_delisting_symbol_name_and_dates(monkeypatch):
    monkeypatch.setattr(workspace, "security_names", lambda: {"600123.SH": "示例退"})
    exc = BacktestValidityError(
        "MISSING_DELISTING_SETTLEMENT: 600123.SH（退市日 2024-06-28，回测触发日 2024-07-01）"
    )
    msg = workspace._friendly_engine_error(exc)
    assert "600123.SH 示例退" in msg
    assert "2024-06-28" in msg
    assert "2024-07-01" in msg
    assert "数据管理" not in msg
    assert "反馈管理员" in msg

    corp_exc = BacktestValidityError("MISSING_CORPORATE_ACTION: 600123.SH 2024-05-10 复权因子变化")
    corp_msg = workspace._friendly_engine_error(corp_exc)
    assert "缺少分红明细" in corp_msg
    assert "600123.SH 示例退" in corp_msg
    assert "2024-05-10" in corp_msg
    assert "数据管理" not in corp_msg


def test_build_delisting_settlements_handles_trailing_nan_and_date_skew(tmp_path):
    repo = ParquetMarketDataRepository(tmp_path / "market")
    raw = RawDataRepository(tmp_path / "raw")

    repo.save_table(
        "security_master",
        pd.DataFrame(
            [
                {"symbol": "000001.SZ", "name": "正常股", "list_date": "2015-01-01", "delist_date": pd.NaT},
                {"symbol": "000002.SZ", "name": "停牌退", "list_date": "2015-01-01", "delist_date": "2024-06-28"},
                {"symbol": "000003.SZ", "name": "偏日退", "list_date": "2015-01-01", "delist_date": "2024-05-10"},
            ]
        ),
    )
    repo.save_table(
        "daily_bars",
        pd.DataFrame(
            [
                # 000002.SZ 退市前两天停牌 raw_close 为 NaN / 0，应取更早有效收盘价 2.35
                {"trade_date": "2024-06-25", "symbol": "000002.SZ", "raw_close": 2.35, "adjusted_close": 2.35},
                {"trade_date": "2024-06-26", "symbol": "000002.SZ", "raw_close": float("nan"), "adjusted_close": float("nan")},
                {"trade_date": "2024-06-27", "symbol": "000002.SZ", "raw_close": 0.0, "adjusted_close": 0.0},
                # 000003.SZ 数据源仅有晚于 delist_date 一天的 bar，应兜底钳位 settlement_date=delist_date
                {"trade_date": "2024-05-13", "symbol": "000003.SZ", "raw_close": 1.12, "adjusted_close": 1.12},
            ]
        ),
    )

    backfill = FullMarketBackfill(raw, repo)
    settlements = backfill.build_delisting_settlements().set_index("symbol")

    assert set(settlements.index) == {"000002.SZ", "000003.SZ"}
    assert float(settlements.loc["000002.SZ", "cash_per_share"]) == 2.35
    assert pd.Timestamp(settlements.loc["000002.SZ", "settlement_date"]).date() == date(2024, 6, 25)
    assert float(settlements.loc["000003.SZ", "cash_per_share"]) == 1.12
    assert pd.Timestamp(settlements.loc["000003.SZ", "settlement_date"]).date() == date(2024, 5, 10)


def test_settlement_gap_status_reports_delisted_symbols_with_bars_missing_settlement(tmp_path):
    repo = ParquetMarketDataRepository(tmp_path / "market")
    repo.save_table(
        "security_master",
        pd.DataFrame(
            [
                {"symbol": "000001.SZ", "name": "在市股", "list_date": "2015-01-01", "delist_date": pd.NaT},
                {"symbol": "000002.SZ", "name": "已结退", "list_date": "2015-01-01", "delist_date": "2024-06-28"},
                {"symbol": "000003.SZ", "name": "缺结退", "list_date": "2015-01-01", "delist_date": "2024-08-15"},
                {"symbol": "000004.SZ", "name": "无行情退", "list_date": "2015-01-01", "delist_date": "2024-09-01"},
            ]
        ),
    )
    repo.save_table(
        "daily_bars",
        pd.DataFrame(
            [
                {"trade_date": "2024-06-25", "symbol": "000001.SZ", "raw_close": 10.0, "adjusted_close": 10.0},
                {"trade_date": "2024-06-25", "symbol": "000002.SZ", "raw_close": 2.0, "adjusted_close": 2.0},
                {"trade_date": "2024-08-14", "symbol": "000003.SZ", "raw_close": 1.5, "adjusted_close": 1.5},
            ]
        ),
    )
    repo.save_table(
        "delisting_settlements",
        pd.DataFrame([{"symbol": "000002.SZ", "settlement_date": "2024-06-25", "cash_per_share": 2.0}]),
    )

    svc = object.__new__(DataCenterService)
    svc.repository = repo
    gaps = svc.settlement_gap_status()
    assert gaps["symbols"] == 1
    assert gaps["examples"] == [{"symbol": "000003.SZ", "name": "缺结退", "delist_date": "2024-08-15"}]
