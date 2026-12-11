<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faPaperclip, faPaperPlane, faRotateRight } from '@fortawesome/free-solid-svg-icons'
import UiButton from '@/components/ui/UiButton.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import { TEXT_LIMIT } from '@/features/telegramInbox/useTelegramInbox'
import { dayLabel, mediaLabel, messageTime } from '@/features/telegramInbox/telegramFormat'

const props = defineProps({
  chat: { type: Object, default: null },
  messages: { type: Array, required: true },
  loading: Boolean,
  loadingOlder: Boolean,
  hasOlder: Boolean,
  canSend: Boolean,
  sending: Boolean,
  sendError: { type: String, default: '' },
})
const emit = defineEmits(['load-older', 'send', 'retry'])

const draft = ref('')
const scroller = ref(null)
const tooLong = computed(() => draft.value.length > TEXT_LIMIT)
const isGroup = computed(() => props.chat?.chat_type === 'group')

// Day separators between messages from different days.
const rows = computed(() => {
  const out = []
  let lastDay = ''
  for (const message of props.messages) {
    const day = new Date(message.message_time).toDateString()
    if (day !== lastDay) {
      out.push({ key: `day-${day}`, day: dayLabel(message.message_time) })
      lastDay = day
    }
    out.push({ key: message.id, message })
  }
  return out
})

function atBottom() {
  const el = scroller.value
  return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 80
}
function scrollToBottom() {
  nextTick(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight })
}

watch(() => props.chat?.id, () => { draft.value = ''; restoreFromHeight = null; scrollToBottom() })
// When older messages are prepended, keep the reader's place instead of jumping.
let restoreFromHeight = null
watch(() => props.messages.at(0)?.id, () => {
  if (restoreFromHeight === null) return
  const previous = restoreFromHeight
  restoreFromHeight = null
  nextTick(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight - previous })
})
watch(() => props.messages.at(-1)?.id, (now, before) => {
  // Follow new messages only when the reader is already at the bottom (or just loaded the chat).
  if (!before || atBottom()) scrollToBottom()
})

function loadOlder() {
  restoreFromHeight = scroller.value?.scrollHeight ?? null
  emit('load-older')
}

function submit() {
  const text = draft.value.trim()
  if (!text || tooLong.value || props.sending) return
  emit('send', text, () => { draft.value = ''; scrollToBottom() })
}
function onKeydown(event) {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    submit()
  }
}
const statusLabel = { pending: 'Sending...', sent: 'Sent', failed: 'Failed' }
</script>

<template>
  <section class="tg-panel" aria-label="Messages">
    <div v-if="!chat" class="tg-panel__placeholder">Select a chat to read its messages.</div>
    <template v-else>
      <header class="tg-panel__header">
        <div>
          <strong>{{ chat.title }}</strong>
          <span>{{ isGroup ? 'Group' : (chat.username ? `@${chat.username}` : 'Private chat') }} · {{ chat.account_name }}</span>
        </div>
      </header>

      <div ref="scroller" class="tg-panel__messages">
        <div v-if="hasOlder" class="tg-panel__older">
          <UiButton size="small" :disabled="loadingOlder" @click="loadOlder">{{ loadingOlder ? 'Loading...' : 'Load older messages' }}</UiButton>
        </div>
        <p v-if="loading" class="tg-panel__hint">Loading messages...</p>
        <p v-else-if="!messages.length" class="tg-panel__hint">No messages in the synced period.</p>
        <template v-for="row in rows" :key="row.key">
          <div v-if="row.day" class="tg-panel__day"><span>{{ row.day }}</span></div>
          <div
            v-else class="tg-msg"
            :class="[row.message.direction === 'outbound' ? 'tg-msg--out' : 'tg-msg--in', { 'tg-msg--failed': row.message.send_status === 'failed' }]"
          >
            <div class="tg-msg__bubble">
              <span v-if="isGroup && row.message.direction === 'inbound'" class="tg-msg__sender">{{ row.message.sender_name || 'Unknown' }}</span>
              <blockquote v-if="row.message.reply_to" class="tg-msg__quote">
                <strong>{{ row.message.reply_to.sender_name || 'Reply' }}</strong>
                <span>{{ row.message.reply_to.text || 'Message' }}</span>
              </blockquote>
              <p v-if="row.message.is_deleted" class="tg-msg__deleted">This message was deleted.</p>
              <template v-else>
                <p v-if="mediaLabel(row.message)" class="tg-msg__media"><FontAwesomeIcon :icon="faPaperclip" /> {{ mediaLabel(row.message) }}</p>
                <p v-if="row.message.text" class="tg-msg__text">{{ row.message.text }}</p>
              </template>
              <span class="tg-msg__meta">
                <span v-if="row.message.edited_at && !row.message.is_deleted">edited · </span>
                {{ messageTime(row.message.message_time) }}
                <span v-if="row.message.send_status" class="tg-msg__status" :class="`is-${row.message.send_status}`"> · {{ statusLabel[row.message.send_status] }}</span>
              </span>
            </div>
            <div v-if="row.message.send_status === 'failed'" class="tg-msg__failure" role="alert">
              <span>{{ row.message.send_error || 'Telegram did not accept this message.' }}</span>
              <UiButton v-if="canSend" size="small" @click="emit('retry', row.message)"><FontAwesomeIcon :icon="faRotateRight" /> Retry</UiButton>
            </div>
          </div>
        </template>
      </div>

      <form v-if="canSend" class="tg-panel__composer" @submit.prevent="submit">
        <UiNotice v-if="sendError" tone="danger">{{ sendError }}</UiNotice>
        <div class="tg-panel__compose-row">
          <textarea
            v-model="draft" rows="2" placeholder="Write a reply (Enter to send, Shift+Enter for a new line)"
            aria-label="Reply" :disabled="sending" @keydown="onKeydown"
          ></textarea>
          <UiButton type="submit" variant="primary" :disabled="sending || !draft.trim() || tooLong">
            <FontAwesomeIcon :icon="faPaperPlane" /> {{ sending ? 'Sending...' : 'Send' }}
          </UiButton>
        </div>
        <span v-if="draft.length > TEXT_LIMIT - 200" class="tg-panel__counter" :class="{ 'is-over': tooLong }">{{ draft.length }} / {{ TEXT_LIMIT }}</span>
      </form>
      <p v-else class="tg-panel__readonly">You can read this chat but do not have permission to send messages.</p>
    </template>
  </section>
</template>

<style scoped>
.tg-panel { display:flex; flex-direction:column; min-width:0; min-height:0; background:var(--ui-surface-muted); }
.tg-panel__placeholder { display:grid; flex:1; place-items:center; color:var(--ui-text-muted); }
.tg-panel__header { display:flex; align-items:center; justify-content:space-between; padding:.75rem 1rem; border-bottom:1px solid var(--ui-border); background:var(--ui-surface); }
.tg-panel__header div { display:grid; gap:.1rem; }
.tg-panel__header strong { color:var(--ui-text-strong); }
.tg-panel__header span { color:var(--ui-text-muted); font-size:.82rem; }
.tg-panel__messages { display:flex; flex:1; flex-direction:column; gap:.35rem; min-height:0; padding:1rem; overflow-y:auto; }
.tg-panel__older { display:flex; justify-content:center; margin-bottom:.5rem; }
.tg-panel__hint { margin:auto; color:var(--ui-text-muted); }
.tg-panel__day { display:flex; justify-content:center; margin:.5rem 0; }
.tg-panel__day span { padding:.15rem .65rem; border-radius:var(--ui-radius-pill); background:var(--ui-surface); color:var(--ui-text-muted); font-size:.75rem; box-shadow:var(--ui-shadow-card); }
.tg-msg { display:flex; flex-direction:column; max-width:min(72%, 40rem); }
.tg-msg--in { align-self:flex-start; }
.tg-msg--out { align-self:flex-end; align-items:flex-end; }
.tg-msg__bubble { display:grid; gap:.2rem; padding:.5rem .75rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-md); background:var(--ui-surface); color:var(--ui-text); }
.tg-msg--out .tg-msg__bubble { border-color:color-mix(in srgb, var(--ui-primary) 25%, var(--ui-surface)); background:var(--ui-primary-soft); }
.tg-msg--failed .tg-msg__bubble { border-color:var(--ui-danger); }
.tg-msg__sender { color:var(--ui-primary); font-size:.78rem; font-weight:600; }
.tg-msg__quote { display:grid; margin:0; padding:.25rem .5rem; border-left:3px solid var(--ui-primary); background:var(--ui-surface-muted); font-size:.8rem; }
.tg-msg__quote span { overflow:hidden; color:var(--ui-text-muted); text-overflow:ellipsis; white-space:nowrap; }
.tg-msg__text { margin:0; white-space:pre-wrap; overflow-wrap:anywhere; }
.tg-msg__media { margin:0; color:var(--ui-text-muted); font-style:italic; }
.tg-msg__deleted { margin:0; color:var(--ui-text-subtle); font-style:italic; }
.tg-msg__meta { justify-self:end; color:var(--ui-text-subtle); font-size:.7rem; }
.tg-msg__status.is-failed { color:var(--ui-danger); font-weight:600; }
.tg-msg__failure { display:flex; flex-wrap:wrap; align-items:center; gap:.5rem; margin-top:.25rem; color:var(--ui-danger); font-size:.8rem; }
.tg-panel__composer { display:grid; gap:.4rem; padding:.75rem 1rem; border-top:1px solid var(--ui-border); background:var(--ui-surface); }
.tg-panel__compose-row { display:flex; align-items:flex-end; gap:.5rem; }
.tg-panel__compose-row textarea { flex:1; min-height:2.6rem; max-height:10rem; padding:.5rem .7rem; border:1px solid var(--ui-border-strong); border-radius:var(--ui-radius-sm); background:var(--ui-surface); color:var(--ui-text); font:inherit; resize:vertical; }
.tg-panel__compose-row textarea:focus { border-color:var(--ui-primary); outline:0; box-shadow:var(--ui-focus-ring); }
.tg-panel__counter { justify-self:end; color:var(--ui-text-subtle); font-size:.75rem; }
.tg-panel__counter.is-over { color:var(--ui-danger); font-weight:600; }
.tg-panel__readonly { margin:0; padding:.75rem 1rem; border-top:1px solid var(--ui-border); background:var(--ui-surface); color:var(--ui-text-muted); font-size:.85rem; }
</style>
