<script setup>
import { computed, nextTick, reactive, ref } from 'vue'
import { changeAvatar, changeName, changePassword, deleteAccount, logout } from '../../api.js'
import UserAvatar from '../../components/UserAvatar.vue'
import { AVATAR_COLORS, AVATAR_ICONS, DEFAULT_COLOR, DEFAULT_ICON, formatAvatar, parseAvatar } from '../avatars.js'
import { LEAVE_REASONS, LEAVE_TEXT_MAX } from '../feedback.js'

const props = defineProps({
  user: { type: Object, default: null },
  notify: { type: Function, default: () => {} },
})
const emit = defineEmits(['renamed', 'avatar-changed'])

// 换头像：9 种预设样式 × 6 套配色组合，实时预览；每天最多换 20 次。
const editingAvatar = ref(false)
const draftIcon = ref(DEFAULT_ICON)
const draftColor = ref(DEFAULT_COLOR)
const savingAvatar = ref(false)
const avatarError = ref('')
const draftAvatar = computed(() => formatAvatar(draftIcon.value, draftColor.value))
const currentAvatar = computed(() => {
  const parsed = parseAvatar(props.user?.avatar)
  return formatAvatar(parsed.icon, parsed.color)
})
const avatarUnchanged = computed(() => draftAvatar.value === currentAvatar.value)
const draftIsDefault = computed(() => draftIcon.value === DEFAULT_ICON && draftColor.value === DEFAULT_COLOR)
function openAvatarPicker() {
  const parsed = parseAvatar(props.user?.avatar)
  draftIcon.value = parsed.icon
  draftColor.value = parsed.color
  avatarError.value = ''
  editingAvatar.value = !editingAvatar.value
}
function resetAvatarDraft() {
  draftIcon.value = DEFAULT_ICON
  draftColor.value = DEFAULT_COLOR
  avatarError.value = ''
}
async function saveAvatar() {
  avatarError.value = ''
  if (avatarUnchanged.value) return (editingAvatar.value = false)
  savingAvatar.value = true
  try {
    emit('avatar-changed', await changeAvatar(draftAvatar.value))
    editingAvatar.value = false
    props.notify('头像已更新')
  } catch (e) {
    avatarError.value = e.message || '更换头像失败'
  } finally {
    savingAvatar.value = false
  }
}

// 改昵称：登录用邮箱，昵称只是显示的名字，可以重名；每天最多改 5 次。
const NAME_MAX = 40
const editingName = ref(false)
const nameDraft = ref('')
const savingName = ref(false)
const nameError = ref('')
const nameInput = ref(null)
async function startRename() {
  nameDraft.value = props.user?.name || ''
  nameError.value = ''
  editingName.value = true
  await nextTick()
  nameInput.value?.select()
}
async function saveName() {
  const name = nameDraft.value.replace(/\s+/g, ' ').trim()
  nameError.value = ''
  if (!name) return (nameError.value = '昵称不能为空')
  if (name.length > NAME_MAX) return (nameError.value = `昵称最多 ${NAME_MAX} 个字`)
  if (name === props.user?.name) return (editingName.value = false)
  savingName.value = true
  try {
    emit('renamed', await changeName(name))
    editingName.value = false
    props.notify('昵称已修改')
  } catch (e) {
    nameError.value = e.message || '修改失败'
  } finally {
    savingName.value = false
  }
}

function doLogout() {
  logout()
  window.location.href = '/'
}

// 修改密码：要输入原密码；改完以后其他设备上的登录会失效，这台设备不用重新登录。
const password = reactive({ old: '', next: '', confirm: '' })
const changing = ref(false)
const passwordError = ref('')
async function savePassword() {
  passwordError.value = ''
  if (!password.old) return (passwordError.value = '请输入原密码')
  if (password.next.length < 8 || password.next.length > 128) return (passwordError.value = '新密码需要 8 到 128 位')
  if (password.next !== password.confirm) return (passwordError.value = '两次输入的新密码不一致')
  changing.value = true
  try {
    await changePassword({ old_password: password.old, new_password: password.next })
    Object.assign(password, { old: '', next: '', confirm: '' })
    props.notify('密码已修改，其他设备需要重新登录')
  } catch (e) {
    passwordError.value = e.message || '修改失败'
  } finally {
    changing.value = false
  }
}

// 注销账户：删除账户和全部数据（策略、回测、研究记录、AI 分析），不能恢复。
const confirmingDelete = ref(false)
const deletePassword = ref('')
const deleting = ref(false)
const deleteError = ref('')
// 选填的离开原因：匿名保存（不记是谁），帮我们改进；不选也能注销。
const leaveReason = ref('')
const leaveText = ref('')
async function removeAccount() {
  deleteError.value = ''
  if (!deletePassword.value) return (deleteError.value = '请输入密码确认')
  deleting.value = true
  try {
    await deleteAccount({ password: deletePassword.value, reason: leaveReason.value, reason_text: leaveText.value.trim().slice(0, LEAVE_TEXT_MAX) })
    window.location.href = '/'
  } catch (e) {
    deleteError.value = e.message || '注销失败'
  } finally {
    deleting.value = false
  }
}

const inputClass = 'w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-white outline-none focus:border-indigo-400/50'
</script>

<template>
  <div class="space-y-6">
    <section class="glass glass-sheen relative overflow-hidden rounded-2xl p-6">
      <div class="pointer-events-none absolute -right-10 -top-10 h-44 w-44 rounded-full bg-indigo-500/20 blur-3xl" />
      <div class="flex items-center gap-4">
        <button
          type="button"
          class="group relative shrink-0 rounded-2xl focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400"
          :aria-expanded="editingAvatar"
          aria-label="更换头像"
          title="点击更换头像"
          @click="openAvatarPicker"
        >
          <UserAvatar :name="user?.name" :avatar="user?.avatar" size="lg" rounded="xl" />
          <span class="absolute -bottom-1 -right-1 flex h-6 w-6 items-center justify-center rounded-full border border-white/20 bg-ink text-slate-200 shadow-md transition group-hover:border-indigo-400 group-hover:text-white">
            <svg class="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L10.582 16.07a4.5 4.5 0 01-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 011.13-1.897l8.932-8.931z" /></svg>
          </span>
        </button>
        <div class="min-w-0 flex-1">
          <form v-if="editingName" class="flex flex-wrap items-center gap-2" @submit.prevent="saveName" @keydown.esc="editingName = false">
            <input ref="nameInput" v-model="nameDraft" :maxlength="NAME_MAX + 20" aria-label="新昵称" :class="inputClass" class="max-w-xs text-base" />
            <button type="submit" :disabled="savingName" class="rounded-full bg-gradient-to-r from-indigo-500 to-violet-500 px-4 py-1.5 text-sm font-semibold text-white disabled:opacity-50">{{ savingName ? '保存中…' : '保存' }}</button>
            <button type="button" class="rounded-full px-3 py-1.5 text-sm text-slate-400 hover:text-white" @click="editingName = false">取消</button>
          </form>
          <div v-else class="flex flex-wrap items-center gap-2">
            <p class="min-w-0 break-all text-xl font-bold text-white">{{ user?.name }}</p>
            <button type="button" class="rounded-full bg-gradient-to-r from-indigo-500 to-violet-500 px-4 py-1.5 text-sm font-semibold text-white transition hover:-translate-y-0.5" @click="startRename">修改昵称</button>
            <button type="button" class="rounded-full border border-white/15 bg-white/5 px-4 py-1.5 text-sm font-medium text-slate-200 transition hover:border-indigo-400/50 hover:text-white" @click="openAvatarPicker">{{ editingAvatar ? '收起头像' : '更换头像' }}</button>
          </div>
          <p v-if="nameError" role="alert" class="mt-1 text-sm text-rose-300">{{ nameError }}</p>
          <p v-else-if="editingName" class="mt-1 text-xs text-slate-500">最多 {{ NAME_MAX }} 个字，可以和别人重名；每天最多改 5 次。</p>
          <p class="text-sm text-slate-400">{{ user?.email }}</p>
        </div>
      </div>

      <div v-if="editingAvatar" class="mt-5 rounded-2xl border border-white/10 bg-white/5 p-4 sm:p-5" role="region" aria-label="选择预设头像" @keydown.esc="editingAvatar = false">
        <div class="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
          <div class="flex items-center gap-3">
            <UserAvatar :name="user?.name" :avatar="draftAvatar" size="lg" rounded="xl" />
            <UserAvatar :name="user?.name" :avatar="draftAvatar" size="sm" />
            <div>
              <p class="text-sm font-semibold text-white">预览效果</p>
              <p class="text-xs text-slate-400">选择喜欢的图标和配色，实时同步到侧栏与右上角</p>
            </div>
          </div>
          <button
            v-if="!draftIsDefault"
            type="button"
            class="rounded-full border border-white/15 px-3 py-1 text-xs text-slate-300 transition hover:border-white/30 hover:text-white"
            @click="resetAvatarDraft"
          >恢复默认</button>
        </div>

        <div class="mt-4">
          <p class="text-xs font-medium text-slate-400">样式</p>
          <div class="mt-2 grid grid-cols-3 gap-2 sm:grid-cols-5 lg:grid-cols-9">
            <button
              v-for="item in AVATAR_ICONS"
              :key="item.id"
              type="button"
              :aria-pressed="draftIcon === item.id"
              :title="item.hint"
              class="flex flex-col items-center gap-1.5 rounded-xl border p-2.5 text-xs transition"
              :class="draftIcon === item.id ? 'border-indigo-400 bg-indigo-500/15 text-white ring-1 ring-indigo-400/50' : 'border-white/10 bg-white/5 text-slate-300 hover:border-white/25 hover:text-white'"
              @click="draftIcon = item.id"
            >
              <UserAvatar :name="user?.name" :avatar="`${item.id}:${draftColor}`" size="md" />
              <span>{{ item.label }}</span>
            </button>
          </div>
        </div>

        <div class="mt-4">
          <p class="text-xs font-medium text-slate-400">配色</p>
          <div class="mt-2 flex flex-wrap gap-2">
            <button
              v-for="palette in AVATAR_COLORS"
              :key="palette.id"
              type="button"
              :aria-pressed="draftColor === palette.id"
              class="flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs transition"
              :class="draftColor === palette.id ? 'border-indigo-400 bg-indigo-500/15 text-white ring-1 ring-indigo-400/50' : 'border-white/10 bg-white/5 text-slate-300 hover:border-white/25 hover:text-white'"
              @click="draftColor = palette.id"
            >
              <span class="h-3.5 w-3.5 rounded-full bg-gradient-to-br" :class="palette.gradient" aria-hidden="true" />
              <span>{{ palette.label }}</span>
            </button>
          </div>
        </div>

        <p v-if="avatarError" role="alert" class="mt-3 text-sm text-rose-300">{{ avatarError }}</p>
        <div class="mt-4 flex flex-wrap items-center gap-2">
          <button
            type="button"
            :disabled="savingAvatar || avatarUnchanged"
            class="rounded-full bg-gradient-to-r from-indigo-500 to-violet-500 px-5 py-1.5 text-sm font-semibold text-white transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:opacity-50"
            @click="saveAvatar"
          >{{ savingAvatar ? '保存中…' : '保存头像' }}</button>
          <button type="button" class="rounded-full px-4 py-1.5 text-sm text-slate-400 hover:text-white" @click="editingAvatar = false">取消</button>
        </div>
      </div>
      <p class="mt-4 text-xs text-slate-500">注册时间：{{ user?.created_at || '—' }}</p>
    </section>

    <section class="glass rounded-2xl p-5">
      <h2 class="text-sm font-semibold text-white">账户信息</h2>
      <div class="mt-4 grid gap-4 sm:grid-cols-2">
        <div class="rounded-xl border border-white/10 bg-white/5 p-4">
          <p class="text-xs text-slate-400">用户编号</p>
          <p class="mt-1 font-mono text-sm text-indigo-300">U-{{ user?.id || '—' }}</p>
        </div>
        <div class="rounded-xl border border-white/10 bg-white/5 p-4">
          <p class="text-xs text-slate-400">账户类型</p>
          <p class="mt-1 text-sm text-white">{{ user?.is_admin ? '管理员' : user?.is_sub_admin ? '子管理员' : '标准用户' }}</p>
        </div>
      </div>
    </section>

    <section class="glass rounded-2xl p-5" aria-label="修改密码">
      <h2 class="text-sm font-semibold text-white">修改密码</h2>
      <p class="mt-2 text-sm text-slate-400">改完以后，其他设备上的登录会失效，需要用新密码重新登录。</p>
      <form class="mt-4 grid max-w-md gap-3" @submit.prevent="savePassword">
        <label class="text-xs text-slate-400">原密码<input v-model="password.old" type="password" autocomplete="current-password" :class="inputClass" class="mt-1" /></label>
        <label class="text-xs text-slate-400">新密码（8 到 128 位）<input v-model="password.next" type="password" autocomplete="new-password" :class="inputClass" class="mt-1" /></label>
        <label class="text-xs text-slate-400">再输入一次新密码<input v-model="password.confirm" type="password" autocomplete="new-password" :class="inputClass" class="mt-1" /></label>
        <p v-if="passwordError" role="alert" class="text-sm text-rose-300">{{ passwordError }}</p>
        <button type="submit" :disabled="changing" class="justify-self-start rounded-full bg-gradient-to-r from-indigo-500 to-violet-500 px-5 py-2 text-sm font-semibold text-white disabled:opacity-50">{{ changing ? '保存中…' : '修改密码' }}</button>
      </form>
    </section>

    <section class="glass rounded-2xl p-5">
      <h2 class="text-sm font-semibold text-white">会话</h2>
      <p class="mt-2 text-sm text-slate-400">退出登录后，这个账户在所有设备上的登录都会失效，需要重新验证身份才能访问功能台。</p>
      <button @click="doLogout" class="mt-4 rounded-full border border-rose-400/20 px-5 py-2 text-sm text-rose-300 transition hover:bg-rose-400/10">退出登录</button>
    </section>

    <section v-if="!user?.is_admin" class="glass rounded-2xl border border-rose-400/15 p-5" aria-label="注销账户">
      <h2 class="text-sm font-semibold text-white">注销账户</h2>
      <p class="mt-2 text-sm text-slate-400">删除这个账户和它的全部数据：策略、回测、研究记录、AI 分析和研究经验。删除后不能恢复。</p>
      <button v-if="!confirmingDelete" type="button" class="mt-4 rounded-full border border-rose-400/30 px-5 py-2 text-sm text-rose-300 hover:bg-rose-400/10" @click="confirmingDelete = true">注销账户</button>
      <form v-else class="mt-4 grid max-w-md gap-3" @submit.prevent="removeAccount">
        <fieldset class="rounded-xl border border-white/10 p-3">
          <legend class="px-1 text-xs text-slate-400">为什么离开？（选填，匿名保存，帮我们改进）</legend>
          <div class="flex flex-wrap gap-2">
            <label v-for="item in LEAVE_REASONS" :key="item.value"
              class="cursor-pointer rounded-full border px-3 py-1 text-xs transition"
              :class="leaveReason === item.value ? 'border-indigo-400/60 bg-indigo-500/15 text-white' : 'border-white/10 text-slate-300 hover:bg-white/5'">
              <input v-model="leaveReason" type="radio" name="leave-reason" :value="item.value" class="sr-only" />{{ item.label }}
            </label>
          </div>
          <input v-model="leaveText" :maxlength="LEAVE_TEXT_MAX" placeholder="还想说点什么（选填）" aria-label="离开原因的补充" :class="inputClass" class="mt-3" />
        </fieldset>
        <label class="text-xs text-slate-400">输入密码确认注销<input v-model="deletePassword" type="password" autocomplete="current-password" :class="inputClass" class="mt-1" /></label>
        <p v-if="deleteError" role="alert" class="text-sm text-rose-300">{{ deleteError }}</p>
        <div class="flex flex-wrap gap-3">
          <button type="submit" :disabled="deleting" class="rounded-full bg-rose-500/80 px-5 py-2 text-sm font-semibold text-white disabled:opacity-50">{{ deleting ? '删除中…' : '确认删除账户和全部数据' }}</button>
          <button type="button" class="rounded-full border border-white/10 px-5 py-2 text-sm text-slate-300" @click="confirmingDelete = false; deletePassword = ''; leaveReason = ''; leaveText = ''">取消</button>
        </div>
      </form>
    </section>
  </div>
</template>
