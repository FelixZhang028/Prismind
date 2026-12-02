import test from 'node:test'
import assert from 'node:assert/strict'
import {
  actionGapSummary,
  barGapSummary,
  indexConstituentsSummary,
  indicatorSummary,
  industrySummary,
  settlementGapSummary,
} from '../src/dataDiagnostics.js'

test('退市结算、行情与分红缺口文案在无缺口时返回空串，有缺口时给出数量与样例', () => {
  assert.equal(settlementGapSummary(null), '')
  assert.equal(settlementGapSummary({ symbols: 0, examples: [] }), '')
  assert.match(
    settlementGapSummary({ symbols: 3, examples: [{ symbol: '300114.SZ', name: '中航电测', delist_date: '2025-02-17' }] }),
    /3 只.*中航电测（300114\.SZ）.*2025-02-17/,
  )

  assert.equal(barGapSummary({ symbols: 0, without_bars: 0, examples: [] }), '')
  assert.match(
    barGapSummary({ symbols: 2, without_bars: 1, examples: [{ symbol: '002314.SZ', name: '南山控股', expected_start: '2015-01-05', first_bar: '2022-06-01' }] }),
    /2 只.*南山控股（002314\.SZ）.*1 只完全没有行情/,
  )

  assert.equal(actionGapSummary({ changes: 0, symbols: 0, to_check: 0 }), '')
  assert.match(actionGapSummary({ changes: 10, symbols: 4, to_check: 3 }), /3 只可向 BaoStock 补查/)
  assert.match(actionGapSummary({ changes: 10, symbols: 4, to_check: 0 }), /多半为配股/)
})

test('估值、行业与指数成分覆盖文案正确汇总', () => {
  assert.match(indicatorSummary({ symbols: 5000, missing_symbols: 0, start_date: '2015-01-05', end_date: '2026-12-01' }), /已覆盖全部 5,000 只/)
  assert.match(industrySummary({ symbols: 5200, missing_symbols: 200, snapshots: 48, start_date: '2015-03-31', end_date: '2026-10-13' }), /48 个时点/)
  assert.deepEqual(
    indexConstituentsSummary([
      { name: '沪深300', start_date: '2015-01-05', end_date: '2026-12-01', changes: 27, members: 300 },
      { name: '上证50', start_date: null, end_date: null, changes: 0, members: 0 },
    ]),
    ['沪深300：2015-01-05 ~ 2026-12-01（变更 27 次，现 300 只）', '上证50：尚未下载'],
  )
})
