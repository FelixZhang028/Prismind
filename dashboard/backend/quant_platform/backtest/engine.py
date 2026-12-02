"""Point-in-time daily backtest engine."""

from __future__ import annotations

from quant_platform.core import progress

from dataclasses import asdict, replace
from datetime import date, timedelta
from math import isclose, isfinite
from uuid import uuid4

import pandas as pd

from quant_platform.accounts.account import Account
from quant_platform.accounts.models import CorporateAction
from quant_platform.backtest.analytics import analyze_backtest
from quant_platform.backtest.result import BacktestResult
from quant_platform.backtest.validity import assess_backtest_validity
from quant_platform.core import deadline
from quant_platform.core.exceptions import BacktestValidityError
from quant_platform.data.corporate_actions import load_corporate_actions
from quant_platform.data.interfaces import MarketDataRepository
from quant_platform.execution.models import Fill, Order, OrderSide, TradeReason
from quant_platform.execution.next_open import NextOpenExecutionModel
from quant_platform.execution.order_generator import OrderGenerator
from quant_platform.portfolio.equal_weight import EqualWeightPortfolio
from quant_platform.portfolio.models import TargetPosition
from quant_platform.portfolio.risk_weighted import constrain_turnover
from quant_platform.risk.basic_rules import (
    PortfolioRiskAction,
    RiskDecision,
    evaluate_daily_portfolio_risk,
    evaluate_target_risk,
)
from quant_platform.risk.config import RiskLimits
from quant_platform.signals.models import Signal
from quant_platform.data.extras import extra_columns, require_extra_data
from quant_platform.strategies.base import Strategy
from quant_platform.strategies.context import StrategyContext
from quant_platform.universe.base import Universe

RISK_EVENT_COLUMNS = [
    "trade_date",
    "strategy_id",
    "event_type",
    "decision",
    "action",
    "reason",
    "target_count",
    "total_weight",
    "max_weight",
    "current_total_weight",
    "current_max_weight",
    "current_drawdown",
]


class BacktestEngine:
    """Run signals at close and execute their orders at the next trading-day open."""

    def __init__(
        self,
        repository: MarketDataRepository,
        universe: Universe,
        strategy: Strategy,
        portfolio: EqualWeightPortfolio,
        order_generator: OrderGenerator,
        execution_model: NextOpenExecutionModel,
        rebalance: str = "weekly",
        risk_free_rate: float = 0.0,
        risk_limits: RiskLimits | None = None,
        evaluation_mode: str = "in_sample",
        fixed_universe: bool = True,
        benchmark_symbol: str | None = None,
        warmup_days: int = 120,
        annualization: int = 252,
        hold_buffer: int | None = None,
        market_timing: object | None = None,
        exit_rules: object | None = None,
        initial_rebalance: bool = False,
    ) -> None:
        self.repository = repository
        self.universe = universe
        self.strategy = strategy
        self.portfolio = portfolio
        self.order_generator = order_generator
        self.execution_model = execution_model
        self.rebalance = rebalance
        self.initial_rebalance = bool(initial_rebalance)
        self.risk_free_rate = risk_free_rate
        self.risk_limits = risk_limits or RiskLimits()
        self.evaluation_mode = evaluation_mode
        self.fixed_universe = fixed_universe
        self.benchmark_symbol = benchmark_symbol
        min_history_days = getattr(getattr(universe, "config", None), "minimum_history_days", 0)
        self.warmup_days = max(
            warmup_days,
            getattr(strategy, "min_history", 1) - 1,
            min_history_days + 20 if min_history_days > 0 else 0,
        )
        self.annualization = annualization
        self.hold_buffer = (
            int(hold_buffer)
            if hold_buffer is not None
            else int(getattr(strategy, "hold_buffer", 0) or 0)
        )
        self.market_timing = (
            market_timing
            if market_timing is not None
            else getattr(strategy, "market_timing", None)
        )
        self.exit_rules = (
            exit_rules
            if exit_rules is not None
            else getattr(strategy, "exit_rules", None)
        )

    def run(
        self,
        start_date: date,
        end_date: date,
        initial_cash: float,
        *,
        run_id: str | None = None,
    ) -> BacktestResult:
        """Execute a deterministic long-only backtest over the requested dates."""

        progress.report("加载行情与交易日历")
        calendar = self.repository.get_trade_calendar(start_date, end_date)
        if calendar.empty:
            raise ValueError("No trading calendar data in requested range")
        dates = [timestamp.date() for timestamp in pd.to_datetime(calendar["cal_date"])]
        # 只加载股票池 × 回测区间 + warmup 缓冲的行情：策略动量与估值底仓
        # 都需要 start 之前的历史，但不需要全市场全历史。
        universe_symbols = self.universe.symbols
        self.execution_model.reset()
        if hasattr(self.universe, "period_symbols"):
            universe_symbols = self.universe.period_symbols(start_date, end_date)
            if not universe_symbols:
                raise BacktestValidityError("回测区间内没有可验证的历史成分")
        load_start = self._warmup_start_date(start_date)
        # 策略用到估值、换手率或财务数据时，把这几列接到行情上。
        extra = extra_columns(
            set(self.strategy.required_fields) | set(getattr(self.strategy, "data_fields", ()))
        )
        bars = self.repository.get_daily_bars(
            symbols=list(universe_symbols) if universe_symbols else None,
            start_date=load_start,
            end_date=end_date,
            **({"extras": extra} if extra else {}),
        )
        if bars.empty:
            raise ValueError("No daily bars available for backtest")
        require_extra_data(bars, extra)
        bars["trade_date"] = pd.to_datetime(bars["trade_date"]).dt.normalize()
        bars = bars.sort_values("trade_date").reset_index(drop=True)
        master = self.repository.read_table("security_master")
        if {"symbol", "list_date", "delist_date"}.issubset(master.columns):
            lifetime = master.drop_duplicates("symbol").set_index("symbol")
            listed = pd.to_datetime(bars.symbol.map(lifetime.list_date))
            delisted = pd.to_datetime(bars.symbol.map(lifetime.delist_date))
            known = listed.notna()
            bars.loc[known, "is_listed"] = (
                (bars.trade_date >= listed) & (delisted.isna() | (bars.trade_date <= delisted))
            )[known]
            if "list_date" not in bars.columns:
                bars["list_date"] = listed
            else:
                existing_list = pd.to_datetime(bars["list_date"], errors="coerce")
                bars["list_date"] = existing_list.where(existing_list.notna(), listed)
        if not self.fixed_universe:
            absent = set(universe_symbols) - set(bars.symbol)
            if absent:
                names = "、".join(sorted(absent)[:10]) + ("等" if len(absent) > 10 else "")
                raise BacktestValidityError(
                    f"这段时间的成分股里有 {len(absent)} 只在本地完全没有行情：{names}。"
                    "去掉它们再回测会让结果偏高，所以没有运行。可以换一个不包含它们的回测区间，或等平台补齐这些股票的行情。"
                )
        members_missing_bars = (
            self.universe.members_missing_bars(bars, start_date, end_date)
            if hasattr(self.universe, "members_missing_bars")
            else []
        )
        if hasattr(self.universe, "prepare"):
            self.universe.prepare(bars)
        # Opening capacity is capped by prior observed daily volume AND today's
        # realized volume. This is a conservative daily proxy, not auction depth.
        if "volume" in bars:
            bars["liquidity_volume"] = bars.groupby("symbol", sort=False)["volume"].shift(1)
        master = self.repository.read_table("security_master")
        delist_dates = {}
        if {"symbol", "delist_date"}.issubset(master.columns):
            delist_dates = dict(zip(master.symbol, pd.to_datetime(master.delist_date), strict=True))
        settlements = self.repository.read_table("delisting_settlements")
        settlement_rows = (
            {str(row["symbol"]): row for row in settlements.to_dict("records")}
            if not settlements.empty
            else {}
        )
        settled_count = 0
        exposures = self.repository.read_table("security_exposures")
        if not exposures.empty:
            exposures["date"] = pd.to_datetime(exposures["date"])
            exposures = exposures.sort_values("date")
        market_cap_by_date: dict[date, dict[str, float]] = {}
        if getattr(self.strategy, "needs_market_cap", False) and "raw_close" in bars.columns:
            fundamentals = self.repository.get_fundamentals()
            if not fundamentals.empty:
                from quant_platform.data.fundamentals import market_capitalization, point_in_time

                day_bars = bars[bars["trade_date"].isin(pd.to_datetime(dates))][
                    ["symbol", "trade_date", "raw_close"]
                ].copy()
                if not day_bars.empty:
                    shares = point_in_time(day_bars, fundamentals, ["total_shares"])["total_shares"]
                    day_bars["market_cap"] = market_capitalization(day_bars["raw_close"], shares)
                    valid_caps = day_bars.dropna(subset=["market_cap"])
                    valid_caps = valid_caps[valid_caps["market_cap"] > 0]
                    for ts, grp in valid_caps.groupby("trade_date", sort=False):
                        market_cap_by_date[ts.date()] = dict(
                            zip(grp["symbol"].astype(str), grp["market_cap"].astype(float), strict=True)
                        )
        missing_fields = sorted(self.strategy.required_fields.difference(bars.columns))
        if missing_fields:
            raise ValueError(f"Market data does not satisfy strategy fields: {missing_fields}")
        rebalance_dates = self._rebalance_dates(dates)
        bars_by_date: dict[date, pd.DataFrame] = {
            timestamp.date(): group for timestamp, group in bars.groupby("trade_date", sort=False)
        }
        empty_day = bars.iloc[0:0].copy()

        account = Account(account_id=self.strategy.strategy_id, initial_cash=initial_cash)
        # 用回测起点之前的最后收盘价做估值底仓：区间内停牌、退市或数据缺失的
        # 股票不会被错误地按 0 估值，也不会在持仓记录里留下 None 价格。
        last_closing_prices: dict[str, float] = self._seed_closing_prices(bars, start_date)
        # 复权因子底仓：同样取回测起点之前的最后有效因子，日内前向填充。
        last_adj_factors: dict[str, float] = self._seed_adj_factors(bars, start_date)
        corporate_actions = load_corporate_actions(
            self.repository, start_date, end_date, universe_symbols
        )
        actions_by_date = {}
        for action in corporate_actions:
            if action.ex_date not in dates:
                raise BacktestValidityError(
                    f"INVALID_CORPORATE_ACTION_DATE: {action.symbol} {action.ex_date} "
                    "不在交易日历中"
                )
            actions_by_date.setdefault(action.ex_date, []).append(action)
        # 基准净值列：首条基准行情锚定为 initial_cash，缺失日期前向填充。
        benchmark_equity = self._benchmark_equity_series(dates, initial_cash)
        # 大盘择时指数收盘序列：只使用 <= 调仓日 的历史收盘价，含回测起点前的均线预热期。
        timing_series = self._timing_benchmark_series(end_date)
        market_timing_triggers = 0
        stop_loss_triggers = 0
        trailing_stop_triggers = 0
        # 复权口径（raw_price * adj_factor）跟踪个股持仓成本与持仓期最高收盘价，避免除权除息误触发止损。
        tracked_qty: dict[str, int] = {}
        position_adj_cost: dict[str, float] = {}
        position_adj_peak: dict[str, float] = {}

        pending: dict[date, list[Order]] = {}
        all_signals: list[Signal] = []
        all_targets: list[TargetPosition] = []
        all_orders: list[Order] = []
        all_fills: list[Fill] = []
        nav_rows: list[dict[str, object]] = []
        position_rows: list[dict[str, object]] = []
        risk_rows: list[dict[str, object]] = []

        missing_adj_factor_events = 0
        implied_actions: list[dict[str, object]] = []
        risk_interventions: list[dict[str, object]] = []
        unobserved_action_symbols: set[str] = set()
        for index, trade_date in enumerate(dates):
            progress.report("逐日回测", index, len(dates))
            deadline.check()  # 网页请求有时间限制：超时就在两个交易日之间停下
            account.start_day(trade_date)
            for symbol in list(account.positions):
                delisted = delist_dates.get(symbol)
                if pd.isna(delisted) or delisted is None or pd.Timestamp(trade_date) <= delisted:
                    continue
                delist_iso = pd.Timestamp(delisted).date().isoformat()
                trade_iso = trade_date.isoformat()
                record = settlement_rows.get(symbol)
                if record is None:
                    raise BacktestValidityError(
                        f"MISSING_DELISTING_SETTLEMENT: {symbol}（退市日 {delist_iso}，回测触发日 {trade_iso}）"
                    )
                settlement_day = pd.Timestamp(record["settlement_date"])
                if settlement_day > pd.Timestamp(trade_date):
                    raise BacktestValidityError(
                        f"退市后至结算前估值未提供：{symbol}（退市日 {delist_iso}，结算日 {settlement_day.date().isoformat()}，回测触发日 {trade_iso}）"
                    )
                cash_per_share = float(record["cash_per_share"])
                if not isfinite(cash_per_share) or cash_per_share < 0:
                    raise BacktestValidityError(
                        f"退市结算价格无效：{symbol}（退市日 {delist_iso}，回测触发日 {trade_iso}）"
                    )
                account.cash += account.positions.pop(symbol).quantity * cash_per_share
                tracked_qty.pop(symbol, None)
                position_adj_cost.pop(symbol, None)
                position_adj_peak.pop(symbol, None)
                settled_count += 1
            day_rows = bars_by_date.get(trade_date, empty_day)
            day_factors = self._valid_factors(day_rows)
            day_actions = actions_by_date.get(trade_date, [])
            action_symbols = {action.symbol for action in day_actions}
            unobserved_action_symbols.update(action_symbols)
            for symbol in account.positions:
                previous, current = last_adj_factors.get(symbol), day_factors.get(symbol)
                if (
                    previous is not None
                    and current is not None
                    and not isclose(previous, current, rel_tol=1e-7)
                    and symbol not in unobserved_action_symbols
                ):
                    # 没有分红送转记录（多半是配股）：按复权因子推算成现金，并在结果里写明。
                    # 因子变大 r 倍，相当于除权前的价格里有 1 - 1/r 是派给股东的价值。
                    close = last_closing_prices.get(symbol)
                    ratio = current / previous
                    if ratio <= 1 or close is None or not isfinite(close) or close <= 0:
                        raise BacktestValidityError(
                            f"MISSING_CORPORATE_ACTION: {symbol} {trade_date} 复权因子变小或缺少前一天的收盘价，"
                            "又没有分红送转记录，无法推算持仓的变化，所以没有继续回测。"
                        )
                    cash = close * (1 - 1 / ratio)
                    day_actions = [*day_actions, CorporateAction(symbol=symbol, ex_date=trade_date, cash_per_share=cash)]
                    implied_actions.append(
                        {"symbol": symbol, "ex_date": trade_date, "ratio": ratio, "cash_per_share": cash}
                    )
            unobserved_action_symbols.difference_update(day_factors)
            todays_orders = pending.pop(trade_date, [])
            for action in day_actions:
                account.apply_corporate_action(action)
                if action.symbol in account.positions:
                    tracked_qty[action.symbol] = account.positions[action.symbol].quantity
                if action.symbol in last_closing_prices:
                    last_closing_prices[action.symbol] = (
                        last_closing_prices[action.symbol] - action.cash_per_share
                    ) / action.share_multiplier
                if action.share_multiplier != 1:
                    todays_orders = [
                        replace(order, quantity=int(order.quantity * action.share_multiplier))
                        if order.symbol == action.symbol
                        else order
                        for order in todays_orders
                    ]
            executed_orders, fills = self.execution_model.execute(
                todays_orders, day_rows, account, adj_factors=last_adj_factors
            )
            all_orders.extend(executed_orders)
            all_fills.extend(fills)
            for fill in fills:
                factor = fill.adj_factor if isfinite(fill.adj_factor) and fill.adj_factor > 0 else 1.0
                adj_fill = fill.price * factor
                if fill.side == OrderSide.BUY:
                    old_qty = tracked_qty.get(fill.symbol, 0)
                    old_cost = position_adj_cost.get(fill.symbol, adj_fill)
                    new_qty = old_qty + fill.quantity
                    position_adj_cost[fill.symbol] = (old_qty * old_cost + fill.quantity * adj_fill) / new_qty
                    tracked_qty[fill.symbol] = new_qty
                    position_adj_peak[fill.symbol] = (
                        adj_fill if old_qty == 0 else max(position_adj_peak.get(fill.symbol, adj_fill), adj_fill)
                    )
                else:
                    new_qty = max(tracked_qty.get(fill.symbol, 0) - fill.quantity, 0)
                    if new_qty == 0 or fill.symbol not in account.positions:
                        tracked_qty.pop(fill.symbol, None)
                        position_adj_cost.pop(fill.symbol, None)
                        position_adj_peak.pop(fill.symbol, None)
                    else:
                        tracked_qty[fill.symbol] = new_qty
            # 成交当日既无行因子也无历史因子 → 执行模型已回退比率 1，计入告警。
            missing_adj_factor_events += sum(
                1
                for fill in fills
                if fill.symbol not in day_factors and fill.symbol not in last_adj_factors
            )

            closing_prices: dict[str, float] = {}
            if not day_rows.empty:
                valid = day_rows[["symbol", "raw_close"]].dropna(subset=["raw_close"])
                closing_prices = {
                    str(symbol): float(price)
                    for symbol, price in zip(valid["symbol"], valid["raw_close"], strict=True)
                }
            last_closing_prices.update(closing_prices)
            last_adj_factors.update(day_factors)
            for symbol in account.positions:
                observed_close = closing_prices.get(symbol)
                if observed_close is not None and observed_close > 0:
                    factor = last_adj_factors.get(symbol) or 1.0
                    adj_close = observed_close * factor
                    position_adj_peak[symbol] = max(position_adj_peak.get(symbol, adj_close), adj_close)
            # 实际股数 × 未复权价格；分红现金/应收款已单独入账。
            valuation_prices: dict[str, float] = {}
            for symbol in account.positions:
                raw_close = last_closing_prices.get(symbol)
                if raw_close is None:
                    continue
                factor = last_adj_factors.get(symbol)
                if factor is None:
                    missing_adj_factor_events += 1
                valuation_prices[symbol] = raw_close
            snapshot = account.mark_to_market(trade_date, valuation_prices)
            nav_row = asdict(snapshot)
            if self.benchmark_symbol is not None:
                nav_row["benchmark_equity"] = benchmark_equity.get(trade_date)
            nav_rows.append(nav_row)
            for symbol, position in sorted(account.positions.items()):
                raw_close = last_closing_prices.get(symbol)
                anchored_price = valuation_prices.get(symbol)
                position_rows.append(
                    {
                        "trade_date": trade_date,
                        "symbol": symbol,
                        "quantity": position.quantity,
                        "available_quantity": position.available_quantity,
                        "average_cost": position.average_cost,
                        "close": raw_close,
                        "cost_adj_factor": position.cost_adj_factor,
                        "adj_factor": last_adj_factors.get(symbol),
                        "market_value": position.quantity
                        * (anchored_price if anchored_price is not None else 0.0),
                    }
                )

            # 下单和成交统一使用实际股数及未复权价格。
            pricing_map = {**last_closing_prices, **valuation_prices}
            weights = self._position_weights(account, valuation_prices, snapshot.equity)
            industry_map = {}
            if not exposures.empty and "industry" in exposures:
                known = (
                    exposures[exposures.date <= pd.Timestamp(trade_date)]
                    .drop_duplicates("symbol", keep="last")
                    .dropna(subset=["industry"])
                )
                industry_map = dict(zip(known.symbol, known.industry, strict=True))
            previous_equity = nav_rows[-2]["equity"] if len(nav_rows) > 1 else initial_cash
            daily_return = snapshot.equity / previous_equity - 1 if previous_equity > 0 else 0
            daily_risk = evaluate_daily_portfolio_risk(
                weights,
                self.risk_limits,
                strategy_id=self.strategy.strategy_id,
                trade_date=trade_date,
                current_drawdown=snapshot.drawdown,
                daily_return=daily_return,
                industry_map=industry_map,
            )
            risk_rows.append(
                {
                    "trade_date": trade_date,
                    "strategy_id": self.strategy.strategy_id,
                    "event_type": "DAILY_POSITION",
                    "decision": daily_risk.decision.value,
                    "action": daily_risk.action.value,
                    "reason": "；".join(daily_risk.reasons),
                    "target_count": len(daily_risk.targets),
                    "total_weight": sum(target.target_weight for target in daily_risk.targets),
                    "max_weight": max(
                        (target.target_weight for target in daily_risk.targets),
                        default=0.0,
                    ),
                    "current_total_weight": daily_risk.current_total_weight,
                    "current_max_weight": daily_risk.current_max_weight,
                    "current_drawdown": daily_risk.current_drawdown,
                }
            )
            if index + 1 < len(dates) and daily_risk.decision == RiskDecision.ADJUST:
                next_date = dates[index + 1]
                corrective_targets = list(daily_risk.targets)
                all_targets.extend(corrective_targets)
                corrective_reason = (
                    TradeReason.RISK_LIQUIDATE.value
                    if daily_risk.action == PortfolioRiskAction.LIQUIDATE
                    else TradeReason.RISK_REDUCE.value
                )
                corrective_orders = self.order_generator.generate(
                    targets=corrective_targets,
                    account=account,
                    signal_date=trade_date,
                    execution_date=next_date,
                    closing_prices=pricing_map,
                    default_sell_reason=corrective_reason,
                )
                pending[next_date] = corrective_orders
                continue
            triggered_exits: dict[str, tuple[str, str]] = {}
            if self.exit_rules is not None and index + 1 < len(dates) and account.positions:
                triggered_exits = self._check_position_exits(
                    account=account,
                    closing_prices=closing_prices,
                    last_adj_factors=last_adj_factors,
                    position_adj_cost=position_adj_cost,
                    position_adj_peak=position_adj_peak,
                    exit_rules=self.exit_rules,
                )
                for symbol, (reason_code, detail_text) in triggered_exits.items():
                    if reason_code == TradeReason.STOP_LOSS.value:
                        stop_loss_triggers += 1
                    elif reason_code == TradeReason.TRAILING_STOP.value:
                        trailing_stop_triggers += 1
                    risk_rows.append(
                        {
                            "trade_date": trade_date,
                            "strategy_id": self.strategy.strategy_id,
                            "event_type": "POSITION_EXIT",
                            "decision": RiskDecision.ADJUST.value,
                            "action": PortfolioRiskAction.REDUCE.value,
                            "reason": detail_text,
                            "target_count": max(len(account.positions) - len(triggered_exits), 0),
                            "total_weight": max(
                                daily_risk.current_total_weight - weights.get(symbol, 0.0), 0.0
                            ),
                            "max_weight": daily_risk.current_max_weight,
                            "current_total_weight": daily_risk.current_total_weight,
                            "current_max_weight": daily_risk.current_max_weight,
                            "current_drawdown": snapshot.drawdown,
                        }
                    )
            # 回撤停止线的「停止新开仓」交给下面的目标检查：不买新股票，但已有持仓照常卖出或减少，
            # 否则持仓会一直冻结。单日亏损或行业缺失同时命中时仍跳过这一天，并记下来。
            drawdown_stop = (
                self.risk_limits.drawdown_action == "stop_new"
                and snapshot.drawdown <= -self.risk_limits.max_drawdown
            )
            other_stop_new = (
                daily_return <= -self.risk_limits.max_daily_loss
                or (
                    self.risk_limits.max_industry_weight < 1
                    and any(not industry_map.get(symbol) for symbol in weights)
                )
            )
            if daily_risk.action == PortfolioRiskAction.STOP_NEW and (not drawdown_stop or other_stop_new):
                if trade_date in rebalance_dates and index + 1 < len(dates):
                    risk_interventions.append(
                        {"trade_date": trade_date, "decision": "REJECT", "reasons": daily_risk.reasons}
                    )
                if triggered_exits and index + 1 < len(dates):
                    next_date = dates[index + 1]
                    pending.setdefault(next_date, []).extend(
                        self._build_exit_orders(
                            account=account,
                            triggered_exits=triggered_exits,
                            signal_date=trade_date,
                            execution_date=next_date,
                        )
                    )
                continue

            if trade_date not in rebalance_dates or index + 1 >= len(dates):
                if triggered_exits and index + 1 < len(dates):
                    next_date = dates[index + 1]
                    pending.setdefault(next_date, []).extend(
                        self._build_exit_orders(
                            account=account,
                            triggered_exits=triggered_exits,
                            signal_date=trade_date,
                            execution_date=next_date,
                        )
                    )
                continue
            history = self._history_through(bars, trade_date)
            symbols = self.universe.select(trade_date, history)
            context = StrategyContext.create(
                trade_date,
                history,
                symbols,
                portfolio_drawdown=snapshot.drawdown,
                industry_map=industry_map,
                market_caps=market_cap_by_date.get(trade_date),
            )
            context.require_fields(self.strategy.required_fields)
            signals = self.strategy.generate_signals(context)
            eligible_signals = (
                [signal for signal in signals if signal.symbol not in triggered_exits]
                if triggered_exits
                else signals
            )
            held_symbols = {
                symbol
                for symbol, position in account.positions.items()
                if position.quantity > 0 and symbol not in triggered_exits
            }
            industry_cap_kwargs: dict[str, object] = {}
            if (
                self.risk_limits.enabled
                and self.risk_limits.max_industry_weight < 1.0 - 1e-9
                and industry_map
            ):
                industry_cap_kwargs = {
                    "max_industry_weight": self.risk_limits.max_industry_weight,
                    "industry_map": industry_map,
                }
            if hasattr(self.portfolio, "construct_with_history"):
                if self.hold_buffer > 0:
                    targets = self.portfolio.construct_with_history(
                        eligible_signals,
                        history,
                        held_symbols=held_symbols,
                        hold_buffer=self.hold_buffer,
                    )
                else:
                    targets = self.portfolio.construct_with_history(eligible_signals, history)
            else:
                from quant_platform.portfolio.equal_weight import EqualWeightPortfolio

                construct_kwargs: dict[str, object] = {}
                if self.hold_buffer > 0:
                    construct_kwargs.update(held_symbols=held_symbols, hold_buffer=self.hold_buffer)
                if industry_cap_kwargs and isinstance(self.portfolio, EqualWeightPortfolio):
                    construct_kwargs.update(industry_cap_kwargs)
                targets = self.portfolio.construct(eligible_signals, **construct_kwargs)
            pre_timing_weights = {target.symbol: target.target_weight for target in targets}
            timing_triggered = False
            if self.market_timing is not None and timing_series is not None:
                triggered, close_val, ma_val = self._check_market_timing(
                    timing_series, trade_date, self.market_timing
                )
                if triggered:
                    timing_triggered = True
                    market_timing_triggers += 1
                    off_weight = float(self.market_timing.off_weight)
                    if off_weight <= 0.0:
                        targets = []
                    else:
                        total_w = sum(target.target_weight for target in targets)
                        if total_w > off_weight + 1e-9:
                            scale = off_weight / total_w
                            targets = [
                                replace(target, target_weight=target.target_weight * scale)
                                for target in targets
                            ]
                    timing_reason = (
                        f"大盘择时触发：{self.market_timing.benchmark} 收盘 {close_val:.2f} "
                        f"低于 {self.market_timing.ma_window} 日均线 {ma_val:.2f}，"
                        + ("目标仓位清空" if off_weight <= 0.0 else f"目标仓位降至 {off_weight:.0%}")
                    )
                    risk_rows.append(
                        {
                            "trade_date": trade_date,
                            "strategy_id": self.strategy.strategy_id,
                            "event_type": "MARKET_TIMING",
                            "decision": RiskDecision.ADJUST.value,
                            "action": (
                                PortfolioRiskAction.LIQUIDATE.value
                                if off_weight <= 0.0
                                else PortfolioRiskAction.REDUCE.value
                            ),
                            "reason": timing_reason,
                            "target_count": len(targets),
                            "total_weight": sum(target.target_weight for target in targets),
                            "max_weight": max((target.target_weight for target in targets), default=0.0),
                            "current_total_weight": daily_risk.current_total_weight,
                            "current_max_weight": daily_risk.current_max_weight,
                            "current_drawdown": snapshot.drawdown,
                        }
                    )
            post_timing_weights = {target.symbol: target.target_weight for target in targets}
            if self.risk_limits.enabled:
                targets = constrain_turnover(
                    targets,
                    weights,
                    self.risk_limits.max_rebalance_turnover,
                    reference=TargetPosition(self.strategy.strategy_id, trade_date, "", 0),
                )
            all_signals.extend(signals)
            pre_risk_weights = {target.symbol: target.target_weight for target in targets}
            evaluation = evaluate_target_risk(
                targets,
                self.risk_limits,
                current_drawdown=snapshot.drawdown,
                industry_map=industry_map,
                current_weights=weights,
            )
            # 记下真正用来下单的目标：调整过的用调整后的；被拒绝的仍记策略原来的目标，方便核对。
            all_targets.extend(evaluation.targets if evaluation.decision != RiskDecision.REJECT else targets)
            if evaluation.decision != RiskDecision.PASS:
                risk_interventions.append(
                    {"trade_date": trade_date, "decision": evaluation.decision.value, "reasons": evaluation.reasons}
                )
            risk_rows.append(
                {
                    "trade_date": trade_date,
                    "strategy_id": self.strategy.strategy_id,
                    "event_type": "TARGET_PORTFOLIO",
                    "decision": evaluation.decision.value,
                    "action": PortfolioRiskAction.NONE.value,
                    "reason": "；".join(evaluation.reasons),
                    "target_count": evaluation.target_count,
                    "total_weight": evaluation.total_weight,
                    "max_weight": evaluation.max_weight,
                    "current_total_weight": daily_risk.current_total_weight,
                    "current_max_weight": daily_risk.current_max_weight,
                    "current_drawdown": evaluation.current_drawdown,
                }
            )
            if evaluation.decision == RiskDecision.REJECT:
                if triggered_exits:
                    next_date = dates[index + 1]
                    pending.setdefault(next_date, []).extend(
                        self._build_exit_orders(
                            account=account,
                            triggered_exits=triggered_exits,
                            signal_date=trade_date,
                            execution_date=next_date,
                        )
                    )
                continue
            targets = list(evaluation.targets)
            sell_reasons: dict[str, str] = {
                symbol: reason_code for symbol, (reason_code, _) in triggered_exits.items()
            }
            if timing_triggered:
                for symbol, prev_w in pre_timing_weights.items():
                    if symbol not in sell_reasons and post_timing_weights.get(symbol, 0.0) < prev_w - 1e-9:
                        sell_reasons[symbol] = TradeReason.MARKET_TIMING_SELL.value
            if evaluation.decision == RiskDecision.ADJUST:
                final_weights = {target.symbol: target.target_weight for target in targets}
                risk_sell_reason = (
                    TradeReason.RISK_LIQUIDATE.value
                    if not targets
                    else TradeReason.RISK_REDUCE.value
                )
                for symbol, prev_w in pre_risk_weights.items():
                    if symbol not in sell_reasons and final_weights.get(symbol, 0.0) < prev_w - 1e-9:
                        sell_reasons[symbol] = risk_sell_reason
            next_date = dates[index + 1]
            orders = self.order_generator.generate(
                targets=targets,
                account=account,
                signal_date=trade_date,
                execution_date=next_date,
                closing_prices=pricing_map,
                sell_reasons=sell_reasons or None,
            )
            pending.setdefault(next_date, []).extend(orders)

        progress.report("统计与保存结果", len(dates), len(dates))
        nav = pd.DataFrame(nav_rows)
        signals_frame = pd.DataFrame([signal.to_dict() for signal in all_signals])
        targets_frame = pd.DataFrame([asdict(target) for target in all_targets])
        orders_frame = pd.DataFrame([asdict(order) for order in all_orders])
        fills_frame = pd.DataFrame([asdict(fill) for fill in all_fills])
        positions_frame = pd.DataFrame(position_rows)
        risk_frame = pd.DataFrame(risk_rows, columns=RISK_EVENT_COLUMNS)
        requested_bars = bars[
            bars["trade_date"].between(pd.Timestamp(start_date), pd.Timestamp(end_date))
        ]
        unknown_market = requested_bars[
            requested_bars.get(
                "quality_status",
                pd.Series("UNKNOWN_STATUS", index=requested_bars.index, dtype="string"),
            )
            .astype("string")
            .fillna("UNKNOWN_STATUS")
            .ne("OK")
        ]
        validity = assess_backtest_validity(
            nav,
            start_date=start_date,
            end_date=end_date,
            calendar=calendar,
            orders=orders_frame,
            unknown_market_rows=len(unknown_market),
            unknown_market_symbols=(
                int(unknown_market["symbol"].nunique()) if "symbol" in unknown_market.columns else 0
            ),
            missing_adj_factor_rows=missing_adj_factor_events,
            evaluation_mode=self.evaluation_mode,
            fixed_universe=self.fixed_universe,
            members_missing_bars=members_missing_bars,
            implied_actions=implied_actions,
            risk_interventions=risk_interventions,
        )
        if validity.blocks_completion:
            errors = "；".join(
                issue.message for issue in validity.issues if issue.severity.value == "ERROR"
            )
            raise BacktestValidityError(errors or "回测有效性检查未通过")

        analytics_nav = nav
        if "benchmark_equity" in nav and nav["benchmark_equity"].iloc[[0, -1]].isna().any():
            analytics_nav = nav.drop(columns="benchmark_equity")
        analytics = analyze_backtest(
            analytics_nav,
            orders_frame,
            fills_frame,
            positions_frame,
            initial_cash=initial_cash,
            risk_free_rate=self.risk_free_rate,
            corporate_actions=corporate_actions,
            annualization=self.annualization,
        )
        analytics.summary.update(_benchmark_summary(nav, analytics.summary, self.benchmark_symbol))
        analytics.summary.update(
            {
                "risk_checks": len(risk_frame),
                "execution_model_version": "capacity-dated-costs-v1",
                "delisting_settlements": settled_count,
                "liquidity_model": "min(previous_day_volume, realized_day_volume) participation cap",
                "risk_rejections": (
                    int(risk_frame["decision"].eq(RiskDecision.REJECT.value).sum())
                    if not risk_frame.empty
                    else 0
                ),
                "risk_adjustments": (
                    int(risk_frame["decision"].eq(RiskDecision.ADJUST.value).sum())
                    if not risk_frame.empty
                    else 0
                ),
                "validity_status": validity.status.value,
                "metrics_reliable": validity.metrics_reliable,
                "evaluation_mode": self.evaluation_mode,
                "validity_audit_version": validity.audit_version,
                "universe_count": len(set(universe_symbols)) if universe_symbols else None,
                "unknown_market_rows": validity.unknown_market_rows,
                "unknown_market_symbols": validity.unknown_market_symbols,
                "unknown_status_orders": validity.unknown_status_orders,
                "missing_adj_factor_rows": validity.missing_adj_factor_rows,
                **({"hold_buffer": self.hold_buffer} if self.hold_buffer > 0 else {}),
                **(
                    {
                        "market_timing": self.market_timing.to_dict(),
                        "market_timing_triggers": market_timing_triggers,
                    }
                    if self.market_timing is not None
                    else {}
                ),
                **(
                    {
                        "exit_rules": self.exit_rules.to_dict(),
                        "stop_loss_triggers": stop_loss_triggers,
                        "trailing_stop_triggers": trailing_stop_triggers,
                    }
                    if self.exit_rules is not None
                    else {}
                ),
            }
        )
        return BacktestResult(
            run_id=run_id or str(uuid4()),
            nav=nav,
            signals=signals_frame,
            targets=targets_frame,
            orders=orders_frame,
            fills=fills_frame,
            trades=analytics.trades,
            positions=positions_frame,
            risk_events=risk_frame,
            summary=analytics.summary,
            validity=validity.to_dict(),
            # 推算出来的那几次也写进运行明细，标明来源，方便核对。
            corporate_actions=pd.DataFrame(
                [{**asdict(action), "source": "record"} for action in corporate_actions]
                + [{**item, "source": "implied_from_adj_factor"} for item in implied_actions]
            ),
        )

    @staticmethod
    def _position_weights(
        account: Account, closing_prices: dict[str, float], equity: float
    ) -> dict[str, float]:
        if equity <= 0:
            return {}
        return {
            symbol: position.quantity * closing_prices.get(symbol, 0.0) / equity
            for symbol, position in account.positions.items()
            if position.quantity > 0 and closing_prices.get(symbol, 0.0) > 0
        }

    def _rebalance_dates(self, dates: list[date]) -> set[date]:
        if not dates:
            return set()
        frame = pd.DataFrame({"trade_date": pd.to_datetime(dates)})
        if self.rebalance == "daily":
            return set(dates)
        if self.rebalance == "quarterly":
            periods = frame["trade_date"].dt.to_period("Q")
        elif self.rebalance == "monthly":
            periods = frame["trade_date"].dt.to_period("M")
        elif self.rebalance == "weekly":
            periods = frame["trade_date"].dt.to_period("W-FRI")
        else:
            raise ValueError(f"Unsupported rebalance frequency: {self.rebalance}")
        frame["period"] = periods
        tails = frame.groupby("period", observed=True).tail(1)
        scheduled = {timestamp.date() for timestamp in tails["trade_date"]}
        if getattr(self, "initial_rebalance", False):
            scheduled.add(dates[0])
        return scheduled

    def _warmup_start_date(self, start_date: date) -> date:
        """按交易日历把加载起点回推 ``warmup_days`` 个交易日。

        回看窗口用日历日近似放宽（交易日约占日历日的 5/7，外加节假日），
        日历不足 warmup_days 时取窗口内最早交易日，无日历数据时
        直接退化为日历日近似——由 get_daily_bars 的日期过滤兜底。
        """

        if self.warmup_days <= 0:
            return start_date
        lookback_start = start_date - timedelta(days=self.warmup_days * 2 + 30)
        calendar = self.repository.get_trade_calendar(
            lookback_start, start_date - timedelta(days=1)
        )
        if calendar.empty:
            return lookback_start
        trading_days = sorted(
            timestamp.date() for timestamp in pd.to_datetime(calendar["cal_date"])
        )
        if len(trading_days) >= self.warmup_days:
            return trading_days[-self.warmup_days]
        return trading_days[0]

    @staticmethod
    def _seed_adj_factors(bars: pd.DataFrame, start_date: date) -> dict[str, float]:
        """Return each symbol's latest valid adjustment factor before ``start_date``."""

        if bars.empty or "adj_factor" not in bars.columns:
            return {}
        factors = pd.to_numeric(bars["adj_factor"], errors="coerce")
        prior = bars[
            (bars["trade_date"] < pd.Timestamp(start_date)) & factors.gt(0) & factors.map(isfinite)
        ]
        if prior.empty:
            return {}
        latest = prior.groupby("symbol", observed=True).tail(1)
        return {
            str(symbol): float(factor)
            for symbol, factor in zip(latest["symbol"], factors.loc[latest.index], strict=True)
        }

    @staticmethod
    def _valid_factors(day_rows: pd.DataFrame) -> dict[str, float]:
        """Return today's positive adjustment factors keyed by symbol."""

        if day_rows.empty or "adj_factor" not in day_rows.columns:
            return {}
        factors = pd.to_numeric(day_rows["adj_factor"], errors="coerce")
        valid = day_rows[factors.gt(0) & factors.map(isfinite)]
        return {
            str(symbol): float(factor)
            for symbol, factor in zip(valid["symbol"], factors.loc[valid.index], strict=True)
        }

    @staticmethod
    def _seed_closing_prices(bars: pd.DataFrame, start_date: date) -> dict[str, float]:
        """Return each symbol's latest close strictly before ``start_date``."""

        if bars.empty or "raw_close" not in bars.columns:
            return {}
        prior = bars[(bars["trade_date"] < pd.Timestamp(start_date)) & bars["raw_close"].notna()]
        if prior.empty:
            return {}
        latest = prior.groupby("symbol", observed=True).tail(1)
        return {
            str(symbol): float(price)
            for symbol, price in zip(latest["symbol"], latest["raw_close"], strict=True)
            if float(price) > 0
        }

    def _benchmark_equity_series(self, dates: list[date], initial_cash: float) -> dict[date, float]:
        """Map trade dates to benchmark equity anchored at the first in-range close.

        未配置基准（benchmark_symbol 为空）时返回空字典且 nav 不写该列；
        配置了基准但本地无行情时同样返回空字典，nav 中该列整列为 NA。
        首末条行情之间的缺口沿用最近一次收盘价；区间两端缺失保持为空。
        """

        if not self.benchmark_symbol:
            return {}
        bars = self.repository.read_table("benchmark_bars")
        if bars.empty:
            return {}
        selected = bars[bars["symbol"].astype(str).eq(self.benchmark_symbol)]
        if selected.empty:
            return {}
        selected = selected.copy()
        selected["trade_date"] = pd.to_datetime(selected["trade_date"]).dt.normalize()
        selected["raw_close"] = pd.to_numeric(selected["raw_close"], errors="coerce")
        selected = selected[selected["raw_close"].gt(0) & selected["raw_close"].lt(float("inf"))]
        if selected.empty:
            return {}
        selected = selected[
            selected["trade_date"].between(pd.Timestamp(dates[0]), pd.Timestamp(dates[-1]))
        ]
        selected = selected.sort_values("trade_date").drop_duplicates("trade_date", keep="last")
        close_by_date = {
            timestamp.date(): float(price)
            for timestamp, price in zip(selected["trade_date"], selected["raw_close"], strict=True)
        }
        observed = [day for day in dates if day in close_by_date]
        if not observed:
            return {}
        series: dict[date, float] = {}
        first_close: float | None = None
        last_close: float | None = None
        for trade_date in dates:
            if trade_date > observed[-1]:
                break
            close = close_by_date.get(trade_date)
            if close is not None:
                if first_close is None:
                    first_close = close
                last_close = close
            if first_close is not None and last_close is not None and first_close > 0:
                series[trade_date] = initial_cash * last_close / first_close
        return series

    def _timing_benchmark_series(self, end_date: date) -> pd.Series | None:
        """Load point-in-time benchmark closes through ``end_date`` for MA market timing."""

        if self.market_timing is None:
            return None
        symbol = str(self.market_timing.benchmark)
        bars = self.repository.read_table("benchmark_bars")
        if bars.empty or "symbol" not in bars.columns:
            raise BacktestValidityError(
                f"大盘择时缺少 {symbol} 的本地指数行情，请先在数据管理中更新指数行情。"
            )
        selected = bars[bars["symbol"].astype(str).eq(symbol)].copy()
        if selected.empty:
            raise BacktestValidityError(
                f"大盘择时缺少 {symbol} 的本地指数行情，请先在数据管理中更新指数行情。"
            )
        selected["trade_date"] = pd.to_datetime(selected["trade_date"]).dt.normalize()
        selected["raw_close"] = pd.to_numeric(selected["raw_close"], errors="coerce")
        selected = selected[
            selected["raw_close"].gt(0)
            & selected["raw_close"].lt(float("inf"))
            & selected["trade_date"].le(pd.Timestamp(end_date))
        ]
        selected = selected.sort_values("trade_date").drop_duplicates("trade_date", keep="last")
        if selected.empty:
            raise BacktestValidityError(
                f"大盘择时缺少 {symbol} 在 {end_date} 及之前的指数行情，请先更新指数行情。"
            )
        return pd.Series(
            selected["raw_close"].to_numpy(dtype=float),
            index=pd.DatetimeIndex(selected["trade_date"]),
        )

    @staticmethod
    def _check_market_timing(
        timing_series: pd.Series, trade_date: date, timing_spec: object
    ) -> tuple[bool, float | None, float | None]:
        """Compare latest close <= trade_date against its trailing moving average."""

        known = timing_series.loc[: pd.Timestamp(trade_date)]
        window = int(timing_spec.ma_window)
        if len(known) < window:
            return False, None, None
        close_val = float(known.iloc[-1])
        ma_val = float(known.iloc[-window:].mean())
        return close_val < ma_val, close_val, ma_val

    @staticmethod
    def _check_position_exits(
        *,
        account: Account,
        closing_prices: dict[str, float],
        last_adj_factors: dict[str, float],
        position_adj_cost: dict[str, float],
        position_adj_peak: dict[str, float],
        exit_rules: object,
    ) -> dict[str, tuple[str, str]]:
        """Evaluate per-position stop-loss and trailing-stop using adjusted closing prices."""

        stop_loss_pct = getattr(exit_rules, "stop_loss_pct", None)
        trailing_stop_pct = getattr(exit_rules, "trailing_stop_pct", None)
        triggered: dict[str, tuple[str, str]] = {}
        for symbol in sorted(account.positions):
            position = account.positions[symbol]
            if position.quantity <= 0:
                continue
            observed_close = closing_prices.get(symbol)
            if observed_close is None or observed_close <= 0:
                continue
            factor = last_adj_factors.get(symbol) or 1.0
            adj_close = observed_close * factor
            adj_cost = position_adj_cost.get(symbol, 0.0)
            if (
                stop_loss_pct is not None
                and adj_cost > 0
                and adj_close <= adj_cost * (1.0 - float(stop_loss_pct)) + 1e-12
            ):
                loss_pct = (adj_close / adj_cost - 1.0) * 100.0
                triggered[symbol] = (
                    TradeReason.STOP_LOSS.value,
                    f"个股止损触发：{symbol} 较成本亏损 {loss_pct:.2f}%（阈值 -{float(stop_loss_pct) * 100:.1f}%），次日开盘卖出",
                )
                continue
            adj_peak = position_adj_peak.get(symbol, 0.0)
            if (
                trailing_stop_pct is not None
                and adj_peak > 0
                and adj_close <= adj_peak * (1.0 - float(trailing_stop_pct)) + 1e-12
            ):
                dd_pct = (adj_close / adj_peak - 1.0) * 100.0
                triggered[symbol] = (
                    TradeReason.TRAILING_STOP.value,
                    f"移动止盈触发：{symbol} 从持仓高点回撤 {dd_pct:.2f}%（阈值 -{float(trailing_stop_pct) * 100:.1f}%），次日开盘卖出",
                )
        return triggered

    def _build_exit_orders(
        self,
        *,
        account: Account,
        triggered_exits: dict[str, tuple[str, str]],
        signal_date: date,
        execution_date: date,
    ) -> list[Order]:
        orders: list[Order] = []
        for symbol in sorted(triggered_exits):
            position = account.positions.get(symbol)
            if position is None or position.quantity <= 0:
                continue
            reason_code, _ = triggered_exits[symbol]
            orders.append(
                Order.create(
                    strategy_id=self.strategy.strategy_id,
                    symbol=symbol,
                    side=OrderSide.SELL,
                    quantity=position.quantity,
                    signal_date=signal_date,
                    execution_date=execution_date,
                    priority=0,
                    reason=reason_code,
                )
            )
        return orders

    @staticmethod
    def _history_through(bars: pd.DataFrame, trade_date: date) -> pd.DataFrame:
        """Return all bars up to ``trade_date`` using an already-sorted frame."""

        position = bars["trade_date"].searchsorted(pd.Timestamp(trade_date), side="right")
        return bars.iloc[: int(position)]


def _benchmark_summary(
    nav: pd.DataFrame,
    summary: dict[str, object],
    benchmark_symbol: str | None,
) -> dict[str, object]:
    """Attach benchmark return and excess return when benchmark data exists."""

    metrics: dict[str, object] = {}
    if benchmark_symbol:
        metrics["benchmark_symbol"] = benchmark_symbol
    if "benchmark_equity" not in nav.columns:
        return metrics
    benchmark = pd.to_numeric(nav["benchmark_equity"], errors="coerce")
    observed = benchmark.dropna()
    if not observed.empty:
        if pd.isna(benchmark.iloc[0]):
            metrics["benchmark_start"] = pd.Timestamp(nav.loc[observed.index[0], "trade_date"]).date().isoformat()
        if pd.isna(benchmark.iloc[-1]):
            metrics["benchmark_end"] = pd.Timestamp(nav.loc[observed.index[-1], "trade_date"]).date().isoformat()
    if len(benchmark) >= 2 and benchmark.iloc[[0, -1]].notna().all() and float(benchmark.iloc[0]) > 0:
        benchmark_return = float(benchmark.iloc[-1]) / float(benchmark.iloc[0]) - 1.0
        metrics["benchmark_return"] = benchmark_return
        cumulative = summary.get("cumulative_return")
        if isinstance(cumulative, (int, float)) and not isinstance(cumulative, bool):
            metrics["excess_return"] = float(cumulative) - benchmark_return
    return metrics
