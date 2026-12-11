import { computed, reactive, ref } from 'vue'
import { telegramAccountsApi, telegramInboxApi } from '@/api'
import { errorMessage } from '@/features/channelAccounts/channelAccounts'

export const PAGE_SIZE = 40
export const TEXT_LIMIT = 4096
const POLL_MS = 5000

function byTime(a, b) {
  return new Date(a.message_time) - new Date(b.message_time) || a.id - b.id
}

// Merge freshly fetched messages into the open chat, newest copy of each message wins.
export function mergeMessages(current, incoming) {
  const map = new Map(current.map(message => [message.id, message]))
  for (const message of incoming) map.set(message.id, message)
  return [...map.values()].sort(byTime)
}

export function useTelegramInbox() {
  const accounts = ref([])
  const chats = ref([])
  const messages = ref([])
  const selectedChatId = ref(null)
  const filters = reactive({ account: '', type: '', search: '' })
  const loadingChats = ref(false)
  const loadingMessages = ref(false)
  const loadingOlder = ref(false)
  const hasOlder = ref(false)
  const error = ref('')
  const sendError = ref('')
  const sending = ref(false)
  let timer = null
  let accountTimer = null

  const selectedChat = computed(() => chats.value.find(chat => chat.id === selectedChatId.value) || null)
  const personalAccounts = computed(() => accounts.value.filter(account => account.connection_type === 'user'))
  const notSyncing = computed(() => personalAccounts.value.filter(
    account => account.is_active && account.status === 'connected' && !account.listener_running,
  ))
  const importing = computed(() => personalAccounts.value.some(account => account.listener_running && account.sync_state === 'importing'))
  const needsAttention = computed(() => personalAccounts.value.filter(account => account.is_active && account.status === 'error'))

  async function loadAccounts() {
    try {
      accounts.value = (await telegramAccountsApi.list()).data
    } catch {
      accounts.value = []  // without accounts.view the inbox still works; it just shows no account status
    }
  }

  async function loadChats({ quiet = false } = {}) {
    if (!quiet) loadingChats.value = true
    try {
      const params = {}
      if (filters.account) params.account = filters.account
      if (filters.type) params.type = filters.type
      if (filters.search.trim()) params.search = filters.search.trim()
      const { data } = await telegramInboxApi.chats(params)
      chats.value = data
      if (selectedChat.value && selectedChatId.value) selectedChat.value.unread_count = 0
      if (!quiet) error.value = ''
    } catch (exc) {
      error.value = errorMessage(exc, 'Unable to load Telegram chats.')
    } finally {
      loadingChats.value = false
    }
  }

  async function selectChat(chatId) {
    selectedChatId.value = chatId
    messages.value = []
    sendError.value = ''
    loadingMessages.value = true
    try {
      const { data } = await telegramInboxApi.messages(chatId, { limit: PAGE_SIZE })
      if (selectedChatId.value !== chatId) return
      messages.value = data
      hasOlder.value = data.length === PAGE_SIZE
      const chat = chats.value.find(item => item.id === chatId)
      if (chat?.unread_count) {
        chat.unread_count = 0
        telegramInboxApi.markRead(chatId).catch(() => {})
      }
    } catch (exc) {
      error.value = errorMessage(exc, 'Unable to load messages.')
    } finally {
      loadingMessages.value = false
    }
  }

  async function loadOlder() {
    if (!selectedChatId.value || !messages.value.length || loadingOlder.value) return
    const chatId = selectedChatId.value
    loadingOlder.value = true
    try {
      const { data } = await telegramInboxApi.messages(chatId, { before: messages.value[0].message_time, limit: PAGE_SIZE })
      if (selectedChatId.value !== chatId) return
      messages.value = mergeMessages(messages.value, data)
      hasOlder.value = data.length === PAGE_SIZE
    } catch (exc) {
      error.value = errorMessage(exc, 'Unable to load older messages.')
    } finally {
      loadingOlder.value = false
    }
  }

  // New messages since the newest one shown, plus any reply still sending.
  async function refreshMessages() {
    const chatId = selectedChatId.value
    if (!chatId || loadingMessages.value) return
    const newest = messages.value.filter(message => message.send_status !== 'pending').at(-1)
    const requests = [telegramInboxApi.messages(chatId, newest ? { after: newest.message_time, limit: 100 } : { limit: PAGE_SIZE })]
    const pendingIds = messages.value.filter(message => message.send_status === 'pending').map(message => message.id)
    if (pendingIds.length) requests.push(telegramInboxApi.messages(chatId, { ids: pendingIds.join(',') }))
    const results = await Promise.all(requests)
    if (selectedChatId.value !== chatId) return
    const incoming = results.flatMap(result => result.data)
    const hadNewInbound = incoming.some(message => message.direction === 'inbound' && !messages.value.some(m => m.id === message.id))
    messages.value = mergeMessages(messages.value, incoming)
    if (hadNewInbound) telegramInboxApi.markRead(chatId).catch(() => {})
  }

  async function send(text) {
    const body = text.trim()
    if (!body || !selectedChatId.value) return false
    sending.value = true
    sendError.value = ''
    try {
      const { data } = await telegramInboxApi.send(selectedChatId.value, body)
      messages.value = mergeMessages(messages.value, [data])
      return true
    } catch (exc) {
      sendError.value = errorMessage(exc, 'The message could not be queued.')
      return false
    } finally {
      sending.value = false
    }
  }

  async function retry(message) {
    sendError.value = ''
    try {
      const { data } = await telegramInboxApi.retry(message.id)
      messages.value = mergeMessages(messages.value, [data])
    } catch (exc) {
      sendError.value = errorMessage(exc, 'The message could not be retried.')
    }
  }

  async function poll() {
    try {
      await Promise.all([loadChats({ quiet: true }), refreshMessages()])
    } catch {
      // A failed poll is retried on the next tick; loadChats already shows its error.
    }
  }

  async function start() {
    await Promise.all([loadAccounts(), loadChats()])
    timer = setInterval(poll, POLL_MS)
    accountTimer = setInterval(loadAccounts, POLL_MS * 6)
  }

  function stop() {
    clearInterval(timer)
    clearInterval(accountTimer)
    timer = accountTimer = null
  }

  return {
    accounts, personalAccounts, chats, messages, selectedChat, selectedChatId, filters,
    loadingChats, loadingMessages, loadingOlder, hasOlder, error, sendError, sending,
    notSyncing, importing, needsAttention,
    loadChats, selectChat, loadOlder, refreshMessages, send, retry, start, stop, poll,
  }
}
