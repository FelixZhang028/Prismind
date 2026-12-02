// 管理后台「数据运维」的缺口与覆盖情况文案整理（来自 closedLoopStatus()）。

const num = (value) => Number(value || 0).toLocaleString('zh-CN')

export function settlementGapSummary(status) {
  if (!status?.symbols) return ''
  const first = (status.examples || [])[0]
  const example = first
    ? `例如${first.name ? `${first.name}（${first.symbol}）` : first.symbol}（退市日 ${first.delist_date}）。`
    : ''
  return `有 ${num(status.symbols)} 只已退市且本地有行情的股票缺少有效退市结算记录，回测持有到退市后会报错。${example}`
}

export function barGapSummary(status) {
  if (!status?.symbols) return ''
  const late = (status.examples || []).find((item) => item.first_bar)
  const example = late
    ? `例如${late.name || late.symbol}（${late.symbol}）应从 ${late.expected_start} 开始，本地从 ${late.first_bar} 才开始。`
    : ''
  const absent = status.without_bars ? `其中 ${num(status.without_bars)} 只完全没有行情。` : ''
  return `有 ${num(status.symbols)} 只股票的行情不完整。${example}${absent}`
}

export function actionGapSummary(status) {
  if (!status?.changes) return ''
  const head = `有 ${num(status.changes)} 次复权因子变化找不到分红送转记录（${num(status.symbols)} 只股票）。`
  if (status.to_check) return `${head}其中 ${num(status.to_check)} 只可向 BaoStock 补查。`
  return `${head}多半为配股，回测时会自动按复权因子推算并标明。`
}

export function indicatorSummary(status) {
  if (!status) return ''
  if (!status.symbols) return `尚未下载（本地有行情的 ${num(status.missing_symbols)} 只可补全）。`
  const span = `${status.start_date} 至 ${status.end_date}`
  if (!status.missing_symbols) return `已覆盖全部 ${num(status.symbols)} 只股票（${span}）。`
  return `已有 ${num(status.symbols)} 只（${span}），还有 ${num(status.missing_symbols)} 只待补。`
}

export function industrySummary(status) {
  if (!status) return ''
  if (!status.snapshots) return '尚未下载。'
  const span = `${status.start_date} 至 ${status.end_date}`
  const missing = status.missing_symbols ? `；${num(status.missing_symbols)} 只无分类（多为退市股）` : ''
  return `已有 ${num(status.symbols)} 只（${span}，${num(status.snapshots)} 个时点）${missing}。`
}

export function indexConstituentsSummary(status) {
  return (status || []).map((item) => {
    if (!item.start_date) return `${item.name}：尚未下载`
    return `${item.name}：${item.start_date} ~ ${item.end_date}（变更 ${item.changes} 次，现 ${item.members} 只）`
  })
}
