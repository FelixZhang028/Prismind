// 预设头像：9 种极简样式 × 6 套渐变配色，仅存简短标识（如 prism:emerald），空串表示默认首字母+靛紫。

export const DEFAULT_ICON = 'initial'
export const DEFAULT_COLOR = 'indigo'

export const AVATAR_ICONS = [
  { id: 'initial', label: '首字母', hint: '显示昵称第一个字' },
  { id: 'prism', label: '棱镜', hint: '镜思几何棱镜' },
  { id: 'candlestick', label: 'K 线', hint: '极简阴阳 K 线' },
  { id: 'trend', label: '趋势', hint: '上升趋势折线' },
  { id: 'compass', label: '罗盘', hint: '量化探索罗盘' },
  { id: 'nodes', label: '节点', hint: '多因子研究网格' },
  { id: 'bull', label: '极简牛', hint: '几何线条公牛' },
  { id: 'owl', label: '猫头鹰', hint: '冷静观察研究' },
  { id: 'whale', label: '鲸鱼', hint: '稳健深水视角' },
]

export const AVATAR_COLORS = [
  { id: 'indigo', label: '靛紫', gradient: 'from-indigo-500 to-violet-600', shadow: 'shadow-indigo-500/35', swatch: '#6366f1' },
  { id: 'emerald', label: '翡翠青', gradient: 'from-emerald-400 to-teal-600', shadow: 'shadow-emerald-500/30', swatch: '#10b981' },
  { id: 'ocean', label: '深海蓝', gradient: 'from-sky-400 to-blue-600', shadow: 'shadow-sky-500/30', swatch: '#0ea5e9' },
  { id: 'amber', label: '琥珀金', gradient: 'from-amber-400 to-orange-500', shadow: 'shadow-amber-500/30', swatch: '#f59e0b' },
  { id: 'rose', label: '玫瑰绯', gradient: 'from-rose-400 to-pink-600', shadow: 'shadow-rose-500/30', swatch: '#f43f5e' },
  { id: 'slate', label: '墨岩灰', gradient: 'from-slate-500 to-zinc-700', shadow: 'shadow-slate-500/25', swatch: '#64748b' },
]

const ICON_MAP = new Map(AVATAR_ICONS.map((item) => [item.id, item]))
const COLOR_MAP = new Map(AVATAR_COLORS.map((item) => [item.id, item]))

export function parseAvatar(raw) {
  const text = String(raw || '').trim().toLowerCase()
  if (!text) return { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true }
  const parts = text.split(':')
  if (parts.length !== 2) return { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true }
  const icon = parts[0].trim()
  const color = parts[1].trim()
  if (!ICON_MAP.has(icon) || !COLOR_MAP.has(color)) {
    return { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true }
  }
  return {
    icon,
    color,
    isDefault: icon === DEFAULT_ICON && color === DEFAULT_COLOR,
  }
}

export function formatAvatar(icon, color) {
  const safeIcon = ICON_MAP.has(icon) ? icon : DEFAULT_ICON
  const safeColor = COLOR_MAP.has(color) ? color : DEFAULT_COLOR
  if (safeIcon === DEFAULT_ICON && safeColor === DEFAULT_COLOR) return ''
  return `${safeIcon}:${safeColor}`
}

export function avatarColor(colorId) {
  return COLOR_MAP.get(colorId) || COLOR_MAP.get(DEFAULT_COLOR)
}

export function avatarIcon(iconId) {
  return ICON_MAP.get(iconId) || ICON_MAP.get(DEFAULT_ICON)
}

export function avatarInitial(name) {
  const trimmed = String(name || '').trim()
  if (!trimmed) return 'U'
  return Array.from(trimmed)[0] || 'U'
}
