<script setup>
import { computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import UiButton from '@/components/ui/UiButton.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import TelegramChatList from '@/features/telegramInbox/TelegramChatList.vue'
import TelegramMessagePanel from '@/features/telegramInbox/TelegramMessagePanel.vue'
import { useTelegramInbox } from '@/features/telegramInbox/useTelegramInbox'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const auth = useAuthStore()
const inbox = useTelegramInbox()
const canSeeAccounts = computed(() => auth.hasPermission('conversations.accounts.view'))
const canManage = computed(() => auth.hasPermission('conversations.accounts.manage'))
const canSend = computed(() => auth.hasPermission('conversations.messages.send'))
const noAccounts = computed(() => canSeeAccounts.value && !inbox.loadingChats.value && !inbox.personalAccounts.value.length && !inbox.chats.value.length)

let searchTimer = null
watch(() => [inbox.filters.account, inbox.filters.type], () => inbox.loadChats())
watch(() => inbox.filters.search, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => inbox.loadChats(), 300)
})

async function send(text, done) {
  if (await inbox.send(text)) done()
}

onMounted(inbox.start)
onUnmounted(() => { inbox.stop(); clearTimeout(searchTimer) })
</script>

<template>
  <div class="tg-inbox">
    <header class="tg-inbox__header">
      <div>
        <h1>Telegram Inbox</h1>
        <p>Private chats and groups of connected personal Telegram accounts. Broadcast channels are not synced.</p>
      </div>
      <UiButton v-if="canSeeAccounts" @click="router.push({ name: 'inbox-telegram-accounts' })">Manage accounts</UiButton>
    </header>

    <div class="tg-inbox__notices">
      <UiNotice v-if="inbox.error.value" tone="danger">{{ inbox.error.value }}</UiNotice>
      <UiNotice v-for="account in inbox.notSyncing.value" :key="`down-${account.id}`" tone="warning">
        {{ account.name }} is not syncing: the Telegram listener service (ChatLensTelegramListener) is not running, so new messages are not coming in and replies cannot be sent.
      </UiNotice>
      <UiNotice v-for="account in inbox.needsAttention.value" :key="`err-${account.id}`" tone="danger">
        {{ account.name }} needs attention: {{ account.last_error || 'the Telegram login is no longer working.' }}
      </UiNotice>
      <UiNotice v-if="inbox.importing.value" tone="info">Importing the last 7 days of Telegram messages. Chats appear as they are imported.</UiNotice>
    </div>

    <UiEmptyState
      v-if="noAccounts" title="No personal Telegram account connected"
      :description="canManage ? 'Connect a personal Telegram account to see its chats and groups here.' : 'Ask an administrator to connect one.'"
    >
      <UiButton v-if="canManage" variant="primary" @click="router.push({ name: 'inbox-telegram-connect' })">Connect Telegram</UiButton>
    </UiEmptyState>

    <div v-else class="tg-inbox__workspace">
      <TelegramChatList
        v-model:account="inbox.filters.account" v-model:type="inbox.filters.type" v-model:search="inbox.filters.search"
        class="tg-inbox__chats" :chats="inbox.chats.value" :selected-chat-id="inbox.selectedChatId.value"
        :accounts="inbox.personalAccounts.value" :loading="inbox.loadingChats.value" @select="inbox.selectChat"
      />
      <TelegramMessagePanel
        class="tg-inbox__panel" :chat="inbox.selectedChat.value" :messages="inbox.messages.value"
        :loading="inbox.loadingMessages.value" :loading-older="inbox.loadingOlder.value" :has-older="inbox.hasOlder.value"
        :can-send="canSend" :sending="inbox.sending.value" :send-error="inbox.sendError.value"
        @load-older="inbox.loadOlder" @send="send" @retry="inbox.retry"
      />
    </div>
  </div>
</template>

<style scoped>
.tg-inbox { display:flex; flex-direction:column; height:100%; min-height:0; background:var(--ui-bg); color:var(--ui-text); font-family:var(--ui-font-sans); }
.tg-inbox__header { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:.75rem; padding:.85rem 1rem; border-bottom:1px solid var(--ui-border); background:var(--ui-surface); }
.tg-inbox__header h1 { margin:0; color:var(--ui-text-strong); font-size:1.1rem; }
.tg-inbox__header p { margin:.15rem 0 0; color:var(--ui-text-muted); font-size:.85rem; }
.tg-inbox__notices { display:grid; gap:.5rem; padding:0 1rem; }
.tg-inbox__notices:not(:empty) { padding:.75rem 1rem; }
.tg-inbox__workspace { display:flex; flex:1; min-height:0; }
.tg-inbox__chats { width:20rem; flex:none; }
.tg-inbox__panel { flex:1; }
@media (max-width: 760px) {
  .tg-inbox__workspace { flex-direction:column; }
  .tg-inbox__chats { width:auto; max-height:40vh; }
}
</style>
