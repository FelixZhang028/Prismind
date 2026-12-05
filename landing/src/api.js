// 后端 API 封装（FastAPI）
// 开发时（npm run dev）连 http://127.0.0.1:8000；打包后的网页默认连自己所在的地址（前后端同一个地址，见 scripts/serve.ps1）。
// 两种情况都可以用环境变量 VITE_API_BASE 指定别的后端地址。
import { checkSavedSession } from './sessionState.js'
import { sanitizeError } from './errorMessage.js'

export { sanitizeError }

export const API_BASE = import.meta.env.VITE_API_BASE || (import.meta.env.DEV ? 'http://127.0.0.1:8000' : '')

const TOKEN_KEY = 'zt_token'
const USER_KEY = 'zt_user'

export function getToken() {
  return localStorage.getItem(TOKEN_KEY)
}
export function setSession(token, user) {
  localStorage.setItem(TOKEN_KEY, token)
  if (user) localStorage.setItem(USER_KEY, JSON.stringify(user))
}
export function clearSession() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}
export function getLocalUser() {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  } catch {
    return null
  }
}

async function request(path, { method = 'GET', body, auth = false, timeoutMs = 0 } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  if (auth) {
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
  }
  const controller = timeoutMs ? new AbortController() : null
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null
  let res
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method, headers, body: body ? JSON.stringify(body) : undefined,
      ...(controller ? { signal: controller.signal } : {}),
    })
  } catch (e) {
    if (e.name === 'AbortError') throw new Error(method === 'GET' ? '读取状态超时' : '响应超时，请先查看任务列表确认最新状态')
    throw e
  } finally { if (timer) clearTimeout(timer) }

  let data = null
  try {
    data = await res.json()
  } catch {
    /* ignore */
  }
  if (!res.ok) {
    let msg = (data && (data.detail || data.message)) || `请求失败 (${res.status})`
    if (data && data.detail && typeof data.detail === 'object') {
      msg = data.detail.blockers ? data.detail.blockers.map((b) => b.message).join('；') : JSON.stringify(data.detail)
    }
    const err = new Error(sanitizeError(msg))
    err.status = res.status
    err.data = data
    throw err
  }
  return data
}

// ---- 认证 ----
export function registrationMode() {
  return request('/api/v1/auth/registration')
}
// 注册前发验证码到要注册的邮箱（邮件服务配好以后注册都要）。
export function signupCode(email) {
  return request('/api/v1/auth/register/code', { method: 'POST', body: { email } })
}
export function register({ name, email, password, invite_code = '', email_code = '' }) {
  return request('/api/v1/auth/register', { method: 'POST', body: { name, email, password, invite_code, email_code } })
}
export async function login({ email, password }) {
  const data = await request('/api/v1/auth/login', { method: 'POST', body: { email, password } })
  setSession(data.token, data.user)
  return data
}
export function me() {
  return request('/api/v1/auth/me', { auth: true })
}
export async function restoreSession() {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const session = await checkSavedSession({ readToken: getToken, fetchUser: me, clear: clearSession })
    if (session.status === 'changed') continue
    if (session.status === 'authenticated') localStorage.setItem(USER_KEY, JSON.stringify(session.user))
    return session
  }
  return { status: 'unavailable', user: null, error: new Error('登录状态正在变化，请重试') }
}
// 找回密码只看邮箱：昵称可以改，用户不一定记得现在的昵称。
export function forgotRequest({ email }) {
  return request('/api/v1/auth/forgot/request', { method: 'POST', body: { email } })
}
export function forgotReset({ email, code, new_password }) {
  return request('/api/v1/auth/forgot/reset', { method: 'POST', body: { email, code, new_password } })
}
// 退出登录：先在本机清掉，再通知后端让这个账户的令牌全部作废（失败也不影响本机退出）。
export function logout() {
  const token = getToken()
  clearSession()
  if (token) {
    fetch(`${API_BASE}/api/v1/auth/logout`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } }).catch(() => {})
  }
}
export async function changePassword({ old_password, new_password }) {
  const data = await request('/api/v1/auth/password', { method: 'POST', body: { old_password, new_password }, auth: true })
  if (data?.token) setSession(data.token)
  return data
}
// 改自己的昵称：存到本机的用户信息里，顶栏和侧栏马上显示新的名字。
export async function changeName(name) {
  const user = await request('/api/v1/auth/name', { method: 'POST', body: { name }, auth: true })
  localStorage.setItem(USER_KEY, JSON.stringify(user))
  return user
}
// 改自己的预设头像：存到本机的用户信息里，顶栏、侧栏和个人中心同步更新。
export async function changeAvatar(avatar) {
  const user = await request('/api/v1/auth/avatar', { method: 'POST', body: { avatar }, auth: true })
  localStorage.setItem(USER_KEY, JSON.stringify(user))
  return user
}
// reason / reason_text：选填的离开原因，匿名保存。
export async function deleteAccount({ password, reason = '', reason_text = '' }) {
  const data = await request('/api/v1/auth/delete', { method: 'POST', body: { password, reason, reason_text }, auth: true })
  clearSession()
  return data
}

// ---- 策略（通用 CRUD，功能台概览页使用）----
export function listStrategies() {
  return request('/api/v1/strategies', { auth: true })
}
export function createStrategy(payload) {
  return request('/api/v1/strategies', { method: 'POST', body: payload, auth: true })
}
export function updateStrategyStatus(id, status) {
  return request(`/api/v1/strategies/${id}`, { method: 'PATCH', body: { status }, auth: true })
}
export function deleteStrategy(id) {
  return request(`/api/v1/strategies/${id}`, { method: 'DELETE', auth: true })
}

// ---- 回测 ----
export function submitBacktest(payload) {
  return request('/api/v1/backtest-jobs', { method: 'POST', body: { kind: 'backtest', request: payload }, auth: true, timeoutMs: 30000 })
}
export function getBacktestBenchmark(id, symbol) {
  return request(`/api/v1/backtests/${id}/benchmark?${new URLSearchParams({ symbol })}`, { auth: true })
}
export function getBacktestReview(id) {
  return request(`/api/v1/backtests/${id}/ai-review`, { auth: true })
}
export function runBacktestReview(id) {
  return request(`/api/v1/backtests/${id}/ai-review`, { method: 'POST', auth: true })
}
export function getBacktest(id) {
  return request(`/api/v1/backtests/${id}`, { auth: true })
}

// ---- 模拟账户 ----
export function paperAccounts() {
  return request('/api/v1/paper-accounts', { auth: true })
}
export function getPaperBacktestReference(packageId) {
  return request(`/api/v1/paper-accounts/backtest-reference/${encodeURIComponent(packageId)}`, { auth: true })
}
export function createPaperAccount(payload) {
  return request('/api/v1/paper-accounts', { method: 'POST', body: payload, auth: true })
}
export function getPaperAccount(id) {
  return request(`/api/v1/paper-accounts/${encodeURIComponent(id)}`, { auth: true })
}
export function advancePaperAccount(id) {
  return request(`/api/v1/paper-accounts/${encodeURIComponent(id)}/advance`, { method: 'POST', auth: true })
}
export function deletePaperAccount(id) {
  return request(`/api/v1/paper-accounts/${encodeURIComponent(id)}`, { method: 'DELETE', auth: true })
}

// ---- 策略包（策略创作中心 / 自然语言 / 零代码工作台）----
export function listPackages() {
  return request('/api/v1/packages', { auth: true })
}
export function createPackage(payload) {
  return request('/api/v1/packages', { method: 'POST', body: payload, auth: true })
}
export function updatePackage(id, payload) {
  return request(`/api/v1/packages/${encodeURIComponent(id)}`, { method: 'PUT', body: payload, auth: true })
}
export function getPackage(id) {
  return request(`/api/v1/packages/${id}`, { auth: true })
}
export function copyPackage(id, name) {
  return request(`/api/v1/packages/${id}/copy`, { method: 'POST', body: name ? { name } : {}, auth: true })
}
export function deletePackage(id) {
  return request(`/api/v1/packages/${id}`, { method: 'DELETE', auth: true })
}
// 今天符合条件的股票：用规则策略的选股条件在本地最新一个交易日筛一遍
export function screenPackage(payload) {
  return request('/api/v1/packages/screen', { method: 'POST', body: payload, auth: true })
}
// 条件选股：AI 解读这组股票（同一组条件、同一天不重复扣次数）；用同样的条件回测最近几年
export function screenBrief(payload) {
  return request('/api/v1/packages/screen/brief', { method: 'POST', body: payload, auth: true })
}
export function screenHistory(payload) {
  return request('/api/v1/backtest-jobs', { method: 'POST', body: { kind: 'screen', request: payload }, auth: true, timeoutMs: 30000 })
}
export function preflightPackage(payload) {
  return request('/api/v1/packages/preflight', { method: 'POST', body: payload, auth: true })
}
export function backtestPackage(id, payload) {
  return request('/api/v1/backtest-jobs', { method: 'POST', body: { kind: 'package', package_id: id, request: payload || {} }, auth: true, timeoutMs: 30000 })
}
export function studioOptions() {
  return request('/api/v1/studio/options', { auth: true })
}

// ---- 自然语言建策略 ----
export function nlStatus() {
  return request('/api/v1/nl/status', { auth: true })
}
export function nlGenerate(payload) {
  return request('/api/v1/nl/generate', { method: 'POST', body: payload, auth: true })
}

// ---- 因子研究室 ----
export function listFactors() {
  return request('/api/v1/factors', { auth: true })
}
export function evaluateFactor(payload) {
  return request('/api/v1/factors/evaluate', { method: 'POST', body: payload, auth: true })
}
export function factorUniverses() {
  return request('/api/v1/factors/universes', { auth: true })
}
export function compositeFactors(payload) {
  return request('/api/v1/factors/composite', { method: 'POST', body: payload, auth: true })
}
export function researchFactors(payload) {
  return request('/api/v1/factors/research', { method: 'POST', body: payload, auth: true })
}
export function createCustomFactor(payload) {
  return request('/api/v1/factors/custom', { method: 'POST', body: payload, auth: true })
}
export function deleteCustomFactor(name) {
  return request(`/api/v1/factors/custom/${name}`, { method: 'DELETE', auth: true })
}

// ---- 个人设置 ----
export function getPreferences() {
  return request('/api/v1/settings/preferences', { auth: true })
}
export function savePreferences(preferences) {
  return request('/api/v1/settings/preferences', { method: 'PUT', body: preferences, auth: true })
}
export function todayUsage() {
  return request('/api/v1/settings/usage', { auth: true })
}
// ---- 用户反馈 ----
export function submitSuggestion({ text, view = '', contact_ok = false, context = {} }) {
  return request('/api/v1/feedback/suggestions', { method: 'POST', body: { text, view, contact_ok, context }, auth: true })
}
export function usefulAnswered() {
  return request('/api/v1/feedback/useful', { auth: true })
}
export function rateUseful({ feature, rating = null, text = '', context = {} }) {
  return request('/api/v1/feedback/useful', { method: 'POST', body: { feature, rating, text, context }, auth: true })
}
// ---- 积分 ----
export function getPoints() {
  return request('/api/v1/points', { auth: true })
}
export function checkIn() {
  return request('/api/v1/points/checkin', { method: 'POST', auth: true })
}
export function makeupCheckin() {
  return request('/api/v1/points/makeup', { method: 'POST', auth: true })
}
export function redeemPoints(code) {
  return request('/api/v1/points/redeem', { method: 'POST', body: { code }, auth: true })
}
// 导出我的数据：下载成一个 JSON 文件。
export async function exportMyData() {
  const res = await fetch(`${API_BASE}/api/v1/settings/export`, { headers: { Authorization: `Bearer ${getToken()}` } })
  if (!res.ok) {
    let detail = ''
    try { detail = (await res.json()).detail } catch { /* ignore */ }
    const err = new Error(sanitizeError(typeof detail === 'string' && detail ? detail : `导出失败 (${res.status})`))
    err.status = res.status
    throw err
  }
  const name = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') || '')?.[1] || 'prismind-export.json'
  return { blob: await res.blob(), name }
}

// 功能台首页：市场概况、我的股票池、最近的研究、新手任务、行业涨跌、数据日历，一个请求
export function workspaceHome() {
  return request('/api/v1/home', { auth: true })
}
// 日频市场情绪与异动面板（window：60 / 120 / 250 个交易日）
export function marketSentiment(window = 60) {
  return request(`/api/v1/market/sentiment?window=${encodeURIComponent(window)}`, { auth: true })
}
// 事件研究：满足条件以后，全市场历史上通常怎么样
export function eventStudyOptions() {
  return request('/api/v1/event-study/options', { auth: true })
}
export function runEventStudy(payload) {
  return request('/api/v1/event-study', { method: 'POST', body: payload, auth: true })
}
// ---- AI 研究员 ----
// AI 问答（右下角悬浮窗）：context 是正在看的页面、股票和回测。
export function askAiChat({ message, chatId = '', context = {} }) {
  return request('/api/v1/agent-lab/chats', { method: 'POST', body: { message, chat_id: chatId, context }, auth: true })
}
export function listAiChats() {
  return request('/api/v1/agent-lab/chats', { auth: true })
}
export function getAiChat(id) {
  return request(`/api/v1/agent-lab/chats/${encodeURIComponent(id)}`, { auth: true })
}
export function deleteAiChat(id) {
  return request(`/api/v1/agent-lab/chats/${encodeURIComponent(id)}`, { method: 'DELETE', auth: true })
}
export function aiStatus() {
  return request('/api/v1/agent-lab/status', { auth: true })
}
export function createBrief(payload) {
  return request('/api/v1/agent-lab/briefs', { method: 'POST', body: payload, auth: true })
}
export function readBrief(id) {
  return request(`/api/v1/agent-lab/briefs/${id}/reading`, { method: 'POST', auth: true })
}
export function decideBrief(id, { upgrade = false } = {}) {
  return request(`/api/v1/agent-lab/briefs/${id}/decision${upgrade ? '?upgrade=true' : ''}`, { method: 'POST', auth: true })
}
export function deleteBrief(id) {
  return request(`/api/v1/agent-lab/briefs/${id}`, { method: 'DELETE', auth: true })
}
export function getBrief(id) {
  return request(`/api/v1/agent-lab/briefs/${id}`, { auth: true })
}
export function listBriefs() {
  return request('/api/v1/agent-lab/briefs', { auth: true })
}
export function askBrief(id, message) {
  return request(`/api/v1/agent-lab/briefs/${id}/questions`, { method: 'POST', body: { message }, auth: true })
}
export function listPriorKnowledge() {
  return request('/api/v1/agent-lab/prior-knowledge', { auth: true })
}
export function addPriorKnowledge(payload) {
  return request('/api/v1/agent-lab/prior-knowledge', { method: 'POST', body: payload, auth: true })
}
export function deletePriorKnowledge(id) {
  return request(`/api/v1/agent-lab/prior-knowledge/${id}`, { method: 'DELETE', auth: true })
}

// ---- 参数优化与稳健性验证 ----
export function researchBaselines() {
  return request('/api/v1/research/baselines', { auth: true })
}
export function runOptimization(payload) {
  return request('/api/v1/research/optimize', { method: 'POST', body: payload, auth: true })
}
export function runWalkForward(payload) {
  return request('/api/v1/research/walk-forward', { method: 'POST', body: payload, auth: true })
}

// ---- 回测记录库 ----
export function listRuns(params = {}) {
  const q = new URLSearchParams(params).toString()
  return request(`/api/v1/runs${q ? `?${q}` : ''}`, { auth: true })
}
export function compareRuns(runIds) {
  return request('/api/v1/runs/compare', { method: 'POST', body: { run_ids: runIds }, auth: true })
}

// ---- 可信度审计（迁移自 AlphaQuant audit_report）----
export function listAuditRuns() {
  return request('/api/v1/runs/audit', { auth: true })
}
export function runTradedSymbols(runId) {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}/trades`, { auth: true })
}
export function runSymbolTrades(runId, symbol) {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}/trades/${encodeURIComponent(symbol)}`, { auth: true })
}
export function getRunAudit(runId) {
  return request(`/api/v1/runs/${runId}/audit`, { auth: true })
}

// ---- 外部成交核查（迁移自 AlphaQuant forensics + external_audit）----
export function forensicsTemplateUrl() {
  return '/api/v1/forensics/template'
}
export function forensicsPreview(content) {
  return request('/api/v1/forensics/preview', { method: 'POST', body: { content }, auth: true })
}
export function forensicsCheck(payload) {
  return request('/api/v1/forensics/check', { method: 'POST', body: payload, auth: true })
}

// ---- 数据管理 ----
export function dataOverview() {
  return request('/api/v1/data-center/overview', { auth: true })
}
export function localMarketList(params = {}) {
  return request(`/api/v1/data-center/market?${new URLSearchParams(params)}`, { auth: true })
}
export function localMarketDetail(symbol) {
  return request(`/api/v1/data-center/market/${encodeURIComponent(symbol)}`, { auth: true })
}
export function localMarketFinancials(symbol) {
  return request(`/api/v1/data-center/market/${encodeURIComponent(symbol)}/financials`, { auth: true })
}
export function localMarketBars(symbol, adjust = 'forward') {
  return request(`/api/v1/data-center/market/${encodeURIComponent(symbol)}/bars?${new URLSearchParams({ adjust })}`, { auth: true })
}
export function chartDrawings(symbol) {
  return request(`/api/v1/data-center/market/${encodeURIComponent(symbol)}/drawings`, { auth: true })
}
export function saveChartDrawings(symbol, drawings) {
  return request(`/api/v1/data-center/market/${encodeURIComponent(symbol)}/drawings`, { method: 'PUT', body: { drawings }, auth: true })
}
export function updateLocalStock(symbol, payload) {
  return request(`/api/v1/data-center/market/${encodeURIComponent(symbol)}/update`, { method: 'POST', body: payload, auth: true })
}
export function dataUpdate(payload) {
  return request('/api/v1/data-center/update', { method: 'POST', body: payload, auth: true })
}
// 每天自动更新：状态所有人可看，现在运行只有管理员。
export function dailyUpdateStatus() {
  return request('/api/v1/data-center/daily-update', { auth: true })
}
export function runDailyUpdate() {
  return request('/api/v1/data-center/daily-update/run', { method: 'POST', body: {}, auth: true })
}
export function dataJobs() {
  return request('/api/v1/data-center/jobs', { auth: true })
}
export function startDataJob(payload) {
  return request('/api/v1/data-center/jobs/start', { method: 'POST', body: payload, auth: true })
}
export function stopDataJob(jobId) {
  return request(`/api/v1/data-center/jobs/${jobId}/stop`, { method: 'POST', body: {}, auth: true })
}
export function dataJobLog(jobId) {
  return request(`/api/v1/data-center/jobs/${jobId}/log`, { auth: true })
}
export function closedLoopStatus() {
  return request('/api/v1/data-center/closed-loop', { auth: true })
}

// ---- XTick 数据服务 ----
export function xtickCatalog() {
  return request('/api/v1/xtick/catalog', { auth: true })
}
export function xtickStatus() {
  return request('/api/v1/xtick/status', { auth: true })
}
export function xtickSaveCredentials(payload) {
  return request('/api/v1/xtick/credentials', { method: 'POST', body: payload, auth: true })
}
export function xtickRequest(payload) {
  return request('/api/v1/xtick/request', { method: 'POST', body: payload, auth: true })
}

// ---- 风险管理 ----
export function getRisk() {
  return request('/api/v1/risk', { auth: true })
}
export function saveRisk(payload) {
  return request('/api/v1/risk', { method: 'PUT', body: payload, auth: true })
}

// ---- 股票池管理 ----
export function getUniverse() {
  return request('/api/v1/universe', { auth: true })
}
export function listUniversePresets() {
  return request('/api/v1/universe/presets', { auth: true })
}
export function useUniversePreset(index, snapshot_date) {
  return request('/api/v1/universe/preset', { method: 'POST', body: { index, snapshot_date }, auth: true })
}
export function universeAdd(symbols) {
  return request('/api/v1/universe/add', { method: 'POST', body: { symbols }, auth: true })
}
export function universeRemove(symbols) {
  return request('/api/v1/universe/remove', { method: 'POST', body: { symbols }, auth: true })
}
export function universeSearch(q) {
  return request(`/api/v1/universe/search?q=${encodeURIComponent(q)}`, { auth: true })
}
export function universeSaveFilters(payload) {
  return request('/api/v1/universe/filters', { method: 'PUT', body: payload, auth: true })
}

// ---- Jev 结构化决策中心 ----
export function jevDecide(payload) {
  return request('/api/v1/jev/decide', { method: 'POST', body: payload, auth: true })
}

// ---- WeKnora 知识库问答 ----
export function weknoraSettings() {
  return request('/api/v1/weknora/settings', { auth: true })
}
export function weknoraSaveSettings(payload) {
  return request('/api/v1/weknora/settings', { method: 'POST', body: payload, auth: true })
}
export function weknoraKnowledgeBases() {
  return request('/api/v1/weknora/knowledge-bases', { auth: true })
}
export function weknoraChat(payload) {
  return request('/api/v1/weknora/chat', { method: 'POST', body: payload, auth: true })
}
export function weknoraQuery(payload) {
  return request('/api/v1/weknora/query', { method: 'POST', body: payload, auth: true })
}

export function jevStatus() { return request('/api/v1/jev/status', { auth: true }) }

export function getBacktestCatalog() {
  return request('/api/v1/backtests/catalog', { auth: true })
}

// Durable jobs are independent of the current page and browser connection.
export function listBacktestJobs(category = 'backtest') {
  return request(`/api/v1/backtest-jobs?category=${encodeURIComponent(category)}`, { auth: true, timeoutMs: 15000 })
}
export function submitFactorJob(payload) {
  return request('/api/v1/backtest-jobs', { method: 'POST', body: { kind: 'factor', request: payload }, auth: true, timeoutMs: 30000 })
}
export function submitFactorResearchJob(payload) {
  return request('/api/v1/backtest-jobs', { method: 'POST', body: { kind: 'factor_research', request: payload }, auth: true, timeoutMs: 30000 })
}
export function getFactorJobReport(id) {
  return request(`/api/v1/backtest-jobs/${encodeURIComponent(id)}/factor-report`, { auth: true, timeoutMs: 30000 })
}
export function cancelBacktestJob(id) { return request(`/api/v1/backtest-jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST', auth: true, timeoutMs: 15000 }) }
export function archiveRuns(runIds, archived = true) { return request('/api/v1/runs/archive', { method: 'POST', body: { run_ids: runIds, archived }, auth: true }) }

export function getBacktestJob(id) { return request(`/api/v1/backtest-jobs/${encodeURIComponent(id)}`, { auth: true, timeoutMs: 15000 }) }
