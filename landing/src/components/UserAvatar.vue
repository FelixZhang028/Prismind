<script setup>
import { computed } from 'vue'
import { avatarColor, avatarInitial, parseAvatar } from '../workspace/avatars.js'

const props = defineProps({
  name: { type: String, default: '' },
  avatar: { type: String, default: '' },
  size: { type: String, default: 'md' },
  rounded: { type: String, default: 'full' },
})

const parsed = computed(() => parseAvatar(props.avatar))
const palette = computed(() => avatarColor(parsed.value.color))
const initial = computed(() => avatarInitial(props.name))

const BOX_CLASSES = {
  sm: 'h-7 w-7 text-xs',
  md: 'h-10 w-10 text-sm',
  lg: 'h-16 w-16 text-2xl',
}
const ICON_CLASSES = {
  sm: 'h-4 w-4',
  md: 'h-5 w-5',
  lg: 'h-8 w-8',
}

const boxClass = computed(() => [
  'inline-flex shrink-0 select-none items-center justify-center bg-gradient-to-br font-bold text-white',
  palette.value.gradient,
  BOX_CLASSES[props.size] || BOX_CLASSES.md,
  props.rounded === 'xl' ? 'rounded-2xl' : 'rounded-full',
  props.size === 'lg' ? `shadow-lg ${palette.value.shadow}` : '',
])
const iconClass = computed(() => ICON_CLASSES[props.size] || ICON_CLASSES.md)
</script>

<template>
  <span :class="boxClass">
    <template v-if="parsed.icon === 'initial'">{{ initial }}</template>
    <svg
      v-else-if="parsed.icon === 'prism'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M12 4.5L4.5 18.5h15L12 4.5z" />
      <path d="M2.5 12h5.2" />
      <path d="M16 11l5.5-2" />
      <path d="M16.6 13.2l4.9 1.3" />
    </svg>
    <svg
      v-else-if="parsed.icon === 'candlestick'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M6.5 5v3m0 7v4" />
      <rect x="4.8" y="8" width="3.4" height="7" rx="0.8" />
      <path d="M12 4v3.5m0 5.5v6" />
      <rect x="10.3" y="7.5" width="3.4" height="5.5" rx="0.8" fill="currentColor" fill-opacity="0.28" />
      <path d="M17.5 6.5v2.5m0 6.5v3.5" />
      <rect x="15.8" y="9" width="3.4" height="6.5" rx="0.8" />
    </svg>
    <svg
      v-else-if="parsed.icon === 'trend'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.9"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M4 17l5.2-5.2 3.6 3.2L19.5 7.5" />
      <path d="M15.5 7.5h4v4" />
      <path d="M4 20h16" stroke-opacity="0.55" />
    </svg>
    <svg
      v-else-if="parsed.icon === 'compass'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="8.5" />
      <polygon points="15.5 8.5 13.4 13.4 8.5 15.5 10.6 10.6 15.5 8.5" fill="currentColor" fill-opacity="0.22" />
    </svg>
    <svg
      v-else-if="parsed.icon === 'nodes'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="5.5" r="2" />
      <circle cx="5.5" cy="12" r="2" />
      <circle cx="18.5" cy="12" r="2" />
      <circle cx="12" cy="18.5" r="2" />
      <path d="M10.6 6.9L6.9 10.6M13.4 6.9l3.7 3.7M6.9 13.4l3.7 3.7M17.1 13.4l-3.7 3.7M7.5 12h9" />
    </svg>
    <svg
      v-else-if="parsed.icon === 'bull'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M5 5.5c0 3 1.8 4.8 4.2 5.2h5.6c2.4-.4 4.2-2.2 4.2-5.2" />
      <path d="M7.5 10.5L9 17.5a3 3 0 003 2.3 3 3 0 003-2.3l1.5-7" />
      <circle cx="10.2" cy="13.2" r="0.7" fill="currentColor" stroke="none" />
      <circle cx="13.8" cy="13.2" r="0.7" fill="currentColor" stroke="none" />
      <path d="M10.5 17h3" />
    </svg>
    <svg
      v-else-if="parsed.icon === 'owl'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M6.5 6.5L9 8.5h6l2.5-2v6.2a5.5 5.5 0 01-11 0V6.5z" />
      <circle cx="9.6" cy="12" r="1.4" />
      <circle cx="14.4" cy="12" r="1.4" />
      <path d="M11 14.5l1 1.4 1-1.4" />
      <path d="M9.5 18.2l-.7 1.8M14.5 18.2l.7 1.8" />
    </svg>
    <svg
      v-else-if="parsed.icon === 'whale'"
      :class="iconClass"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M4 13.5c0-3.3 2.8-5.5 6.8-5.5 3.6 0 6.2 2 6.7 5.2l2.8-2.2-.6 4.2-2.3-.7c-.8 1.9-2.8 3-5.8 3-4.6 0-7.6-1.5-7.6-4z" />
      <circle cx="8.2" cy="12.5" r="0.7" fill="currentColor" stroke="none" />
      <path d="M10.5 5.8c0-1.2.8-2 1.8-2m-1.8 2c0-1.2-.8-2-1.8-2" />
    </svg>
  </span>
</template>
