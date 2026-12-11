<script setup>
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faMagnifyingGlass, faUser, faUserGroup } from '@fortawesome/free-solid-svg-icons'
import { chatTime } from '@/features/telegramInbox/telegramFormat'

const props = defineProps({
  chats: { type: Array, required: true },
  selectedChatId: { type: [Number, null], default: null },
  accounts: { type: Array, default: () => [] },
  account: { type: [String, Number], default: '' },
  type: { type: String, default: '' },
  search: { type: String, default: '' },
  loading: Boolean,
})
const emit = defineEmits(['select', 'update:account', 'update:type', 'update:search'])

const types = [{ value: '', label: 'All' }, { value: 'private', label: 'Private' }, { value: 'group', label: 'Groups' }]
const showAccount = () => props.accounts.length > 1
</script>

<template>
  <aside class="tg-chats" aria-label="Telegram chats">
    <div class="tg-chats__filters">
      <label class="tg-chats__search">
        <FontAwesomeIcon :icon="faMagnifyingGlass" />
        <input :value="search" type="search" placeholder="Search chats" aria-label="Search chats" @input="emit('update:search', $event.target.value)" />
      </label>
      <select v-if="showAccount()" class="tg-chats__account" :value="account" aria-label="Account" @change="emit('update:account', $event.target.value)">
        <option value="">All accounts</option>
        <option v-for="item in accounts" :key="item.id" :value="String(item.id)">{{ item.name }}</option>
      </select>
      <div class="tg-chats__types" role="tablist">
        <button
          v-for="item in types" :key="item.value" type="button" role="tab" :aria-selected="type === item.value"
          :class="{ 'is-active': type === item.value }" @click="emit('update:type', item.value)"
        >{{ item.label }}</button>
      </div>
    </div>

    <p v-if="loading && !chats.length" class="tg-chats__empty">Loading chats...</p>
    <p v-else-if="!chats.length" class="tg-chats__empty">No chats{{ search ? ' match this search' : '' }}.</p>
    <ul v-else class="tg-chats__list">
      <li v-for="chat in chats" :key="chat.id">
        <button
          type="button" class="tg-chat" :class="{ 'is-selected': chat.id === selectedChatId }"
          :aria-current="chat.id === selectedChatId ? 'true' : undefined" @click="emit('select', chat.id)"
        >
          <span class="tg-chat__icon" :title="chat.chat_type === 'group' ? 'Group' : 'Private chat'">
            <FontAwesomeIcon :icon="chat.chat_type === 'group' ? faUserGroup : faUser" />
          </span>
          <span class="tg-chat__body">
            <span class="tg-chat__top">
              <strong class="tg-chat__title">{{ chat.title }}</strong>
              <time class="tg-chat__time">{{ chatTime(chat.last_message_at) }}</time>
            </span>
            <span class="tg-chat__bottom">
              <span class="tg-chat__preview">{{ chat.last_message_preview }}</span>
              <span v-if="chat.unread_count" class="tg-chat__unread" :aria-label="`${chat.unread_count} unread`">{{ chat.unread_count }}</span>
            </span>
            <span v-if="showAccount()" class="tg-chat__account">{{ chat.account_name }}</span>
          </span>
        </button>
      </li>
    </ul>
  </aside>
</template>

<style scoped>
.tg-chats { display:flex; flex-direction:column; min-height:0; border-right:1px solid var(--ui-border); background:var(--ui-surface); }
.tg-chats__filters { display:grid; gap:.5rem; padding:.75rem; border-bottom:1px solid var(--ui-border); background:var(--ui-surface-muted); }
.tg-chats__search { display:flex; align-items:center; gap:.5rem; padding:0 .75rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-pill); background:var(--ui-surface); color:var(--ui-text-subtle); }
.tg-chats__search:focus-within { border-color:var(--ui-primary); box-shadow:var(--ui-focus-ring); }
.tg-chats__search input { flex:1; min-width:0; height:2.1rem; border:0; outline:0; background:transparent; color:var(--ui-text); }
.tg-chats__account { height:2.1rem; padding:0 .5rem; border:1px solid var(--ui-border-strong); border-radius:var(--ui-radius-sm); background:var(--ui-surface); color:var(--ui-text); }
.tg-chats__types { display:flex; gap:.25rem; }
.tg-chats__types button { flex:1; padding:.3rem .5rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-pill); background:var(--ui-surface); color:var(--ui-text-muted); font-size:.8rem; cursor:pointer; }
.tg-chats__types button.is-active { border-color:var(--ui-primary); background:var(--ui-primary-soft); color:var(--ui-primary); font-weight:600; }
.tg-chats__empty { margin:0; padding:1.5rem 1rem; color:var(--ui-text-muted); text-align:center; }
.tg-chats__list { flex:1; min-height:0; margin:0; padding:0; overflow-y:auto; list-style:none; }
.tg-chat { display:flex; gap:.65rem; width:100%; padding:.7rem .85rem; border:0; border-bottom:1px solid var(--ui-border); background:var(--ui-surface); color:var(--ui-text); text-align:left; cursor:pointer; }
.tg-chat:hover { background:var(--ui-surface-muted); }
.tg-chat.is-selected { background:var(--ui-primary-soft); }
.tg-chat__icon { display:grid; flex:none; place-items:center; width:2.25rem; height:2.25rem; border-radius:50%; background:var(--ui-surface-muted); color:var(--ui-text-muted); }
.tg-chat__body { display:grid; flex:1; gap:.15rem; min-width:0; }
.tg-chat__top, .tg-chat__bottom { display:flex; align-items:center; justify-content:space-between; gap:.5rem; min-width:0; }
.tg-chat__title { overflow:hidden; color:var(--ui-text-strong); font-weight:600; text-overflow:ellipsis; white-space:nowrap; }
.tg-chat__time { flex:none; color:var(--ui-text-subtle); font-size:.75rem; }
.tg-chat__preview { overflow:hidden; color:var(--ui-text-muted); font-size:.85rem; text-overflow:ellipsis; white-space:nowrap; }
.tg-chat__unread { flex:none; min-width:1.3rem; padding:0 .35rem; border-radius:var(--ui-radius-pill); background:var(--ui-primary); color:var(--ui-on-primary); font-size:.72rem; font-weight:700; line-height:1.3rem; text-align:center; }
.tg-chat__account { color:var(--ui-text-subtle); font-size:.72rem; }
</style>
