<script setup>
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faMagnifyingGlass, faPaperclip } from '@fortawesome/free-solid-svg-icons'
import { chatTime } from '@/features/telegramInbox/telegramFormat'
import { participantsLabel } from '@/features/emailInbox/emailFormat'

const props = defineProps({
  threads: { type: Array, required: true },
  selectedThreadId: { type: [Number, null], default: null },
  accounts: { type: Array, default: () => [] },
  account: { type: [String, Number], default: '' },
  unread: Boolean,
  search: { type: String, default: '' },
  loading: Boolean,
})
const emit = defineEmits(['select', 'update:account', 'update:unread', 'update:search'])
const showAccount = () => props.accounts.length > 1
</script>

<template>
  <aside class="em-threads" aria-label="Email conversations">
    <div class="em-threads__filters">
      <label class="em-threads__search">
        <FontAwesomeIcon :icon="faMagnifyingGlass" />
        <input :value="search" type="search" placeholder="Search subject or sender" aria-label="Search conversations" @input="emit('update:search', $event.target.value)" />
      </label>
      <select v-if="showAccount()" class="em-threads__account" :value="account" aria-label="Mailbox" @change="emit('update:account', $event.target.value)">
        <option value="">All mailboxes</option>
        <option v-for="item in accounts" :key="item.id" :value="String(item.id)">{{ item.name }}</option>
      </select>
      <div class="em-threads__types" role="tablist">
        <button type="button" role="tab" :aria-selected="!unread" :class="{ 'is-active': !unread }" @click="emit('update:unread', false)">All</button>
        <button type="button" role="tab" :aria-selected="unread" :class="{ 'is-active': unread }" @click="emit('update:unread', true)">Unread</button>
      </div>
    </div>

    <p v-if="loading && !threads.length" class="em-threads__empty">Loading conversations...</p>
    <p v-else-if="!threads.length" class="em-threads__empty">No conversations{{ search ? ' match this search' : unread ? ' with unread mail' : '' }}.</p>
    <ul v-else class="em-threads__list">
      <li v-for="thread in threads" :key="thread.id">
        <button
          type="button" class="em-thread" :class="{ 'is-selected': thread.id === selectedThreadId, 'is-unread': thread.unread_count }"
          :aria-current="thread.id === selectedThreadId ? 'true' : undefined" @click="emit('select', thread.id)"
        >
          <span class="em-thread__top">
            <strong class="em-thread__people">{{ participantsLabel(thread.participants) }}</strong>
            <time class="em-thread__time">{{ chatTime(thread.last_message_at) }}</time>
          </span>
          <span class="em-thread__subject">
            <FontAwesomeIcon v-if="thread.has_attachments" :icon="faPaperclip" title="Has attachments" />
            {{ thread.subject || '(no subject)' }}
          </span>
          <span class="em-thread__bottom">
            <span class="em-thread__preview">{{ thread.last_message_preview }}</span>
            <span v-if="thread.unread_count" class="em-thread__unread" :aria-label="`${thread.unread_count} unread`">{{ thread.unread_count }}</span>
          </span>
          <span v-if="showAccount()" class="em-thread__account">{{ thread.account_name }}</span>
        </button>
      </li>
    </ul>
  </aside>
</template>

<style scoped>
.em-threads { display:flex; flex-direction:column; min-height:0; border-right:1px solid var(--ui-border); background:var(--ui-surface); }
.em-threads__filters { display:grid; gap:.5rem; padding:.75rem; border-bottom:1px solid var(--ui-border); background:var(--ui-surface-muted); }
.em-threads__search { display:flex; align-items:center; gap:.5rem; padding:0 .75rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-pill); background:var(--ui-surface); color:var(--ui-text-subtle); }
.em-threads__search:focus-within { border-color:var(--ui-primary); box-shadow:var(--ui-focus-ring); }
.em-threads__search input { flex:1; min-width:0; height:2.1rem; border:0; outline:0; background:transparent; color:var(--ui-text); }
.em-threads__account { height:2.1rem; padding:0 .5rem; border:1px solid var(--ui-border-strong); border-radius:var(--ui-radius-sm); background:var(--ui-surface); color:var(--ui-text); }
.em-threads__types { display:flex; gap:.25rem; }
.em-threads__types button { flex:1; padding:.3rem .5rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-pill); background:var(--ui-surface); color:var(--ui-text-muted); font-size:.8rem; cursor:pointer; }
.em-threads__types button.is-active { border-color:var(--ui-primary); background:var(--ui-primary-soft); color:var(--ui-primary); font-weight:600; }
.em-threads__empty { margin:0; padding:1.5rem 1rem; color:var(--ui-text-muted); text-align:center; }
.em-threads__list { flex:1; min-height:0; margin:0; padding:0; overflow-y:auto; list-style:none; }
.em-thread { display:grid; gap:.15rem; width:100%; padding:.7rem .85rem; border:0; border-bottom:1px solid var(--ui-border); background:var(--ui-surface); color:var(--ui-text); text-align:left; cursor:pointer; }
.em-thread:hover { background:var(--ui-surface-muted); }
.em-thread.is-selected { background:var(--ui-primary-soft); }
.em-thread__top, .em-thread__bottom { display:flex; align-items:center; justify-content:space-between; gap:.5rem; min-width:0; }
.em-thread__people { overflow:hidden; color:var(--ui-text-strong); font-weight:500; text-overflow:ellipsis; white-space:nowrap; }
.em-thread.is-unread .em-thread__people, .em-thread.is-unread .em-thread__subject { font-weight:700; }
.em-thread__time { flex:none; color:var(--ui-text-subtle); font-size:.75rem; }
.em-thread__subject { overflow:hidden; color:var(--ui-text); font-size:.86rem; text-overflow:ellipsis; white-space:nowrap; }
.em-thread__preview { overflow:hidden; color:var(--ui-text-muted); font-size:.82rem; text-overflow:ellipsis; white-space:nowrap; }
.em-thread__unread { flex:none; min-width:1.3rem; padding:0 .35rem; border-radius:var(--ui-radius-pill); background:var(--ui-primary); color:var(--ui-on-primary); font-size:.72rem; font-weight:700; line-height:1.3rem; text-align:center; }
.em-thread__account { color:var(--ui-text-subtle); font-size:.72rem; }
</style>
