import test from 'node:test'
import assert from 'node:assert/strict'
import {
  AVATAR_COLORS,
  AVATAR_ICONS,
  DEFAULT_COLOR,
  DEFAULT_ICON,
  avatarColor,
  avatarIcon,
  avatarInitial,
  formatAvatar,
  parseAvatar,
} from '../src/workspace/avatars.js'

test('预设头像样式与配色定义完整且有中文标签', () => {
  assert.equal(AVATAR_ICONS.length, 9)
  assert.equal(AVATAR_COLORS.length, 6)
  assert.equal(new Set(AVATAR_ICONS.map((i) => i.id)).size, 9)
  assert.equal(new Set(AVATAR_COLORS.map((c) => c.id)).size, 6)
  for (const icon of AVATAR_ICONS) {
    assert.ok(icon.id && icon.label)
  }
  for (const color of AVATAR_COLORS) {
    assert.ok(color.id && color.label)
    assert.match(color.gradient, /^from-\S+\s+to-\S+$/)
  }
})

test('parseAvatar 解析合法值并在空值或异常值时安全回退到默认', () => {
  assert.deepEqual(parseAvatar(''), { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true })
  assert.deepEqual(parseAvatar(null), { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true })
  assert.deepEqual(parseAvatar(undefined), { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true })
  assert.deepEqual(parseAvatar('initial:indigo'), { icon: 'initial', color: 'indigo', isDefault: true })
  assert.deepEqual(parseAvatar('PRISM:EMERALD'), { icon: 'prism', color: 'emerald', isDefault: false })
  assert.deepEqual(parseAvatar(' owl : rose '), { icon: 'owl', color: 'rose', isDefault: false })
  assert.deepEqual(parseAvatar('unknown:emerald'), { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true })
  assert.deepEqual(parseAvatar('prism:unknown'), { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true })
  assert.deepEqual(parseAvatar('https://bad.test/a.png'), { icon: DEFAULT_ICON, color: DEFAULT_COLOR, isDefault: true })
})

test('formatAvatar 与默认配色图标查找', () => {
  assert.equal(formatAvatar('initial', 'indigo'), '')
  assert.equal(formatAvatar('bull', 'amber'), 'bull:amber')
  assert.equal(formatAvatar('bad', 'bad'), '')
  assert.equal(avatarColor('ocean').id, 'ocean')
  assert.equal(avatarColor('missing').id, DEFAULT_COLOR)
  assert.equal(avatarIcon('whale').id, 'whale')
  assert.equal(avatarIcon('missing').id, DEFAULT_ICON)
})

test('avatarInitial 取首字符且支持中英文与代理对字符', () => {
  assert.equal(avatarInitial('张研究员'), '张')
  assert.equal(avatarInitial('  Alice '), 'A')
  assert.equal(avatarInitial(''), 'U')
  assert.equal(avatarInitial('🚀量化'), '🚀')
})
