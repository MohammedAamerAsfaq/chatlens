<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faPaperclip, faPaperPlane, faReply, faReplyAll, faRotateRight } from '@fortawesome/free-solid-svg-icons'
import UiButton from '@/components/ui/UiButton.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import { TEXT_LIMIT } from '@/features/emailInbox/useEmailInbox'
import { addressLabel, fileSize, fullTime, participantsLabel, splitQuoted } from '@/features/emailInbox/emailFormat'

const props = defineProps({
  thread: { type: Object, default: null },
  messages: { type: Array, required: true },
  loading: Boolean,
  loadingOlder: Boolean,
  hasOlder: Boolean,
  canSend: Boolean,
  sending: Boolean,
  sendError: { type: String, default: '' },
})
const emit = defineEmits(['load-older', 'reply', 'retry'])

const draft = ref('')
const replyAll = ref(false)
const scroller = ref(null)
const openQuotes = reactive(new Set())
const tooLong = computed(() => draft.value.length > TEXT_LIMIT)
const parts = computed(() => Object.fromEntries(props.messages.map(message => [message.id, splitQuoted(message.body_text)])))

function scrollToBottom() {
  nextTick(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight })
}
watch(() => props.thread?.id, () => { draft.value = ''; replyAll.value = false; openQuotes.clear(); scrollToBottom() })
watch(() => props.messages.at(-1)?.id, (now, before) => { if (!before) scrollToBottom() })

function toggleQuote(id) {
  if (openQuotes.has(id)) openQuotes.delete(id)
  else openQuotes.add(id)
}
function recipients(list) {
  return (list || []).map(addressLabel).join(', ')
}
function submit() {
  const text = draft.value.trim()
  if (!text || tooLong.value || props.sending) return
  emit('reply', text, replyAll.value, () => { draft.value = ''; scrollToBottom() })
}
function onKeydown(event) {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault()
    submit()
  }
}
const statusLabel = { pending: 'Sending...', sent: 'Sent from ChatLens', failed: 'Failed' }
</script>

<template>
  <section class="em-panel" aria-label="Emails">
    <div v-if="!thread" class="em-panel__placeholder">Select a conversation to read it.</div>
    <template v-else>
      <header class="em-panel__header">
        <strong>{{ thread.subject || '(no subject)' }}</strong>
        <span>{{ participantsLabel(thread.participants) }} · {{ thread.account_name }} ({{ thread.account_email }})</span>
      </header>

      <div ref="scroller" class="em-panel__messages">
        <div v-if="hasOlder" class="em-panel__older">
          <UiButton size="small" :disabled="loadingOlder" @click="emit('load-older')">{{ loadingOlder ? 'Loading...' : 'Load older emails' }}</UiButton>
        </div>
        <p v-if="loading" class="em-panel__hint">Loading emails...</p>
        <p v-else-if="!messages.length" class="em-panel__hint">No emails in the synced period.</p>
        <article
          v-for="message in messages" :key="message.id" class="em-msg"
          :class="[message.direction === 'outbound' ? 'em-msg--out' : 'em-msg--in', { 'em-msg--failed': message.send_status === 'failed', 'em-msg--removed': message.removed_in_outlook }]"
        >
          <header class="em-msg__head">
            <div class="em-msg__from">
              <strong>{{ addressLabel({ name: message.from_name, address: message.from_address }) || 'Unknown sender' }}</strong>
              <span v-if="message.to.length">To: {{ recipients(message.to) }}</span>
              <span v-if="message.cc.length">Cc: {{ recipients(message.cc) }}</span>
            </div>
            <div class="em-msg__meta">
              <time>{{ fullTime(message.message_time) }}</time>
              <span v-if="message.send_status" class="em-msg__status" :class="`is-${message.send_status}`">{{ statusLabel[message.send_status] }}{{ message.reply_all ? ' · Reply all' : '' }}</span>
              <span v-else-if="message.direction === 'outbound'" class="em-msg__status">Sent from Outlook</span>
              <span v-if="message.removed_in_outlook" class="em-msg__removed">Moved or deleted in Outlook</span>
            </div>
          </header>
          <p v-if="parts[message.id].body" class="em-msg__body">{{ parts[message.id].body }}</p>
          <template v-if="parts[message.id].quoted">
            <button type="button" class="em-msg__quote-toggle" @click="toggleQuote(message.id)">
              {{ openQuotes.has(message.id) ? 'Hide quoted text' : 'Show quoted text' }}
            </button>
            <p v-if="openQuotes.has(message.id)" class="em-msg__body em-msg__quoted">{{ parts[message.id].quoted }}</p>
          </template>
          <ul v-if="message.attachments.length" class="em-msg__attachments" aria-label="Attachments">
            <li v-for="file in message.attachments" :key="file.name + file.size">
              <FontAwesomeIcon :icon="faPaperclip" /> {{ file.name }} <span v-if="file.size">({{ fileSize(file.size) }})</span>
            </li>
          </ul>
          <p v-else-if="message.has_attachments" class="em-msg__attachments-note"><FontAwesomeIcon :icon="faPaperclip" /> Has attachments (open in Outlook)</p>
          <div v-if="message.send_status === 'failed'" class="em-msg__failure" role="alert">
            <span>{{ message.send_error || 'Microsoft did not accept this reply.' }}</span>
            <UiButton v-if="canSend" size="small" @click="emit('retry', message)"><FontAwesomeIcon :icon="faRotateRight" /> Retry</UiButton>
          </div>
        </article>
      </div>

      <form v-if="canSend" class="em-panel__composer" @submit.prevent="submit">
        <UiNotice v-if="sendError" tone="danger">{{ sendError }}</UiNotice>
        <div class="em-panel__modes" role="radiogroup" aria-label="Reply to">
          <button type="button" role="radio" :aria-checked="!replyAll" :class="{ 'is-active': !replyAll }" @click="replyAll = false">
            <FontAwesomeIcon :icon="faReply" /> Reply
          </button>
          <button type="button" role="radio" :aria-checked="replyAll" :class="{ 'is-active': replyAll }" @click="replyAll = true">
            <FontAwesomeIcon :icon="faReplyAll" /> Reply all
          </button>
          <span class="em-panel__hint-inline">Replies to the latest received email; Outlook adds the quoted original.</span>
        </div>
        <div class="em-panel__compose-row">
          <textarea
            v-model="draft" rows="4" placeholder="Write a reply (Ctrl+Enter to send)"
            aria-label="Reply" :disabled="sending" @keydown="onKeydown"
          ></textarea>
          <UiButton type="submit" variant="primary" :disabled="sending || !draft.trim() || tooLong">
            <FontAwesomeIcon :icon="faPaperPlane" /> {{ sending ? 'Sending...' : 'Send' }}
          </UiButton>
        </div>
        <span v-if="tooLong" class="em-panel__counter is-over">{{ draft.length }} / {{ TEXT_LIMIT }}</span>
      </form>
      <p v-else class="em-panel__readonly">You can read this conversation but do not have permission to send replies.</p>
    </template>
  </section>
</template>

<style scoped>
.em-panel { display:flex; flex-direction:column; min-width:0; min-height:0; background:var(--ui-surface-muted); }
.em-panel__placeholder { display:grid; flex:1; place-items:center; color:var(--ui-text-muted); }
.em-panel__header { display:grid; gap:.1rem; padding:.75rem 1rem; border-bottom:1px solid var(--ui-border); background:var(--ui-surface); }
.em-panel__header strong { color:var(--ui-text-strong); }
.em-panel__header span { color:var(--ui-text-muted); font-size:.82rem; }
.em-panel__messages { display:flex; flex:1; flex-direction:column; gap:.75rem; min-height:0; padding:1rem; overflow-y:auto; }
.em-panel__older { display:flex; justify-content:center; }
.em-panel__hint { margin:auto; color:var(--ui-text-muted); }
.em-msg { display:grid; gap:.5rem; padding:.75rem .9rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-md); background:var(--ui-surface); box-shadow:var(--ui-shadow-card); }
.em-msg--out { border-left:3px solid var(--ui-primary); }
.em-msg--failed { border-color:var(--ui-danger); }
.em-msg--removed { opacity:.75; }
.em-msg__head { display:flex; flex-wrap:wrap; justify-content:space-between; gap:.5rem; }
.em-msg__from { display:grid; gap:.1rem; min-width:0; }
.em-msg__from strong { color:var(--ui-text-strong); overflow-wrap:anywhere; }
.em-msg__from span { color:var(--ui-text-muted); font-size:.8rem; overflow-wrap:anywhere; }
.em-msg__meta { display:grid; justify-items:end; gap:.1rem; color:var(--ui-text-subtle); font-size:.75rem; }
.em-msg__status { color:var(--ui-primary); font-weight:600; }
.em-msg__status.is-failed { color:var(--ui-danger); }
.em-msg__status.is-pending { color:var(--ui-text-muted); }
.em-msg__removed { color:var(--ui-text-muted); font-style:italic; }
.em-msg__body { margin:0; color:var(--ui-text); white-space:pre-wrap; overflow-wrap:anywhere; }
.em-msg__quoted { padding-left:.75rem; border-left:3px solid var(--ui-border-strong); color:var(--ui-text-muted); font-size:.88rem; }
.em-msg__quote-toggle { justify-self:start; padding:0; border:0; background:none; color:var(--ui-primary); font-size:.8rem; cursor:pointer; }
.em-msg__attachments { display:flex; flex-wrap:wrap; gap:.4rem; margin:0; padding:0; list-style:none; }
.em-msg__attachments li { padding:.2rem .55rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-pill); background:var(--ui-surface-muted); color:var(--ui-text-muted); font-size:.78rem; }
.em-msg__attachments-note { margin:0; color:var(--ui-text-muted); font-size:.8rem; }
.em-msg__failure { display:flex; flex-wrap:wrap; align-items:center; gap:.5rem; color:var(--ui-danger); font-size:.82rem; }
.em-panel__composer { display:grid; gap:.5rem; padding:.75rem 1rem; border-top:1px solid var(--ui-border); background:var(--ui-surface); }
.em-panel__modes { display:flex; flex-wrap:wrap; align-items:center; gap:.35rem; }
.em-panel__modes button { padding:.25rem .65rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-pill); background:var(--ui-surface); color:var(--ui-text-muted); font-size:.8rem; cursor:pointer; }
.em-panel__modes button.is-active { border-color:var(--ui-primary); background:var(--ui-primary-soft); color:var(--ui-primary); font-weight:600; }
.em-panel__hint-inline { color:var(--ui-text-subtle); font-size:.75rem; }
.em-panel__compose-row { display:flex; align-items:flex-end; gap:.5rem; }
.em-panel__compose-row textarea { flex:1; min-height:5rem; max-height:16rem; padding:.5rem .7rem; border:1px solid var(--ui-border-strong); border-radius:var(--ui-radius-sm); background:var(--ui-surface); color:var(--ui-text); font:inherit; resize:vertical; }
.em-panel__compose-row textarea:focus { border-color:var(--ui-primary); outline:0; box-shadow:var(--ui-focus-ring); }
.em-panel__counter { justify-self:end; font-size:.75rem; }
.em-panel__counter.is-over { color:var(--ui-danger); font-weight:600; }
.em-panel__readonly { margin:0; padding:.75rem 1rem; border-top:1px solid var(--ui-border); background:var(--ui-surface); color:var(--ui-text-muted); font-size:.85rem; }
@media (max-width: 760px) {
  .em-msg__meta { justify-items:start; }
}
</style>
