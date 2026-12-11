import { computed, reactive, ref } from 'vue'
import { emailAccountsApi, emailInboxApi } from '@/api'
import { emailSync, errorMessage } from '@/features/channelAccounts/channelAccounts'
import { mergeMessages } from '@/features/telegramInbox/useTelegramInbox'

export { mergeMessages }
export const PAGE_SIZE = 30
export const TEXT_LIMIT = 100000
// Mail is synced from Microsoft every minute; polling faster would not show it sooner.
const POLL_MS = 10000

export function useEmailInbox() {
  const accounts = ref([])
  const threads = ref([])
  const messages = ref([])
  const selectedThreadId = ref(null)
  const filters = reactive({ account: '', unread: false, search: '' })
  const loadingThreads = ref(false)
  const loadingMessages = ref(false)
  const loadingOlder = ref(false)
  const hasOlder = ref(false)
  const error = ref('')
  const sendError = ref('')
  const sending = ref(false)
  let timer = null
  let accountTimer = null

  const selectedThread = computed(() => threads.value.find(thread => thread.id === selectedThreadId.value) || null)
  const syncedAccounts = computed(() => accounts.value.filter(account => account.sync_supported))
  const unsupportedAccounts = computed(() => accounts.value.filter(account => account.is_active && !account.sync_supported))
  const notSyncing = computed(() => syncedAccounts.value.filter(account => ['warning', 'danger'].includes(emailSync(account)?.tone)))
  const needsAttention = computed(() => syncedAccounts.value.filter(account => account.is_active && account.status === 'error'))
  const importing = computed(() => syncedAccounts.value.some(account => account.status === 'connected' && account.sync_state === 'importing'))

  async function loadAccounts() {
    try {
      accounts.value = (await emailAccountsApi.list()).data
    } catch {
      accounts.value = []  // without accounts.view the inbox still works; it just shows no mailbox status
    }
  }

  async function loadThreads({ quiet = false } = {}) {
    if (!quiet) loadingThreads.value = true
    try {
      const params = {}
      if (filters.account) params.account = filters.account
      if (filters.unread) params.unread = '1'
      if (filters.search.trim()) params.search = filters.search.trim()
      const { data } = await emailInboxApi.threads(params)
      threads.value = data
      if (selectedThread.value) selectedThread.value.unread_count = 0
      if (!quiet) error.value = ''
    } catch (exc) {
      error.value = errorMessage(exc, 'Unable to load email conversations.')
    } finally {
      loadingThreads.value = false
    }
  }

  async function selectThread(threadId) {
    selectedThreadId.value = threadId
    messages.value = []
    sendError.value = ''
    loadingMessages.value = true
    try {
      const { data } = await emailInboxApi.messages(threadId, { limit: PAGE_SIZE })
      if (selectedThreadId.value !== threadId) return
      messages.value = data
      hasOlder.value = data.length === PAGE_SIZE
      const thread = threads.value.find(item => item.id === threadId)
      if (thread?.unread_count) {
        thread.unread_count = 0
        emailInboxApi.markRead(threadId).catch(() => {})
      }
    } catch (exc) {
      error.value = errorMessage(exc, 'Unable to load the conversation.')
    } finally {
      loadingMessages.value = false
    }
  }

  async function loadOlder() {
    if (!selectedThreadId.value || !messages.value.length || loadingOlder.value) return
    const threadId = selectedThreadId.value
    loadingOlder.value = true
    try {
      const { data } = await emailInboxApi.messages(threadId, { before: messages.value[0].message_time, limit: PAGE_SIZE })
      if (selectedThreadId.value !== threadId) return
      messages.value = mergeMessages(messages.value, data)
      hasOlder.value = data.length === PAGE_SIZE
    } catch (exc) {
      error.value = errorMessage(exc, 'Unable to load older emails.')
    } finally {
      loadingOlder.value = false
    }
  }

  // New mail since the newest one shown, plus any reply still sending.
  async function refreshMessages() {
    const threadId = selectedThreadId.value
    if (!threadId || loadingMessages.value) return
    const newest = messages.value.filter(message => message.send_status !== 'pending').at(-1)
    const requests = [emailInboxApi.messages(threadId, newest ? { after: newest.message_time, limit: 100 } : { limit: PAGE_SIZE })]
    const pendingIds = messages.value.filter(message => message.send_status === 'pending').map(message => message.id)
    if (pendingIds.length) requests.push(emailInboxApi.messages(threadId, { ids: pendingIds.join(',') }))
    const results = await Promise.all(requests)
    if (selectedThreadId.value !== threadId) return
    const incoming = results.flatMap(result => result.data)
    const hadNewInbound = incoming.some(message => message.direction === 'inbound' && !messages.value.some(m => m.id === message.id))
    messages.value = mergeMessages(messages.value, incoming)
    if (hadNewInbound) emailInboxApi.markRead(threadId).catch(() => {})
  }

  async function reply(text, replyAll = false) {
    const body = text.trim()
    if (!body || !selectedThreadId.value) return false
    sending.value = true
    sendError.value = ''
    try {
      const { data } = await emailInboxApi.reply(selectedThreadId.value, { text: body, reply_all: replyAll })
      messages.value = mergeMessages(messages.value, [data])
      return true
    } catch (exc) {
      sendError.value = errorMessage(exc, 'The reply could not be queued.')
      return false
    } finally {
      sending.value = false
    }
  }

  async function retry(message) {
    sendError.value = ''
    try {
      const { data } = await emailInboxApi.retry(message.id)
      messages.value = mergeMessages(messages.value, [data])
    } catch (exc) {
      sendError.value = errorMessage(exc, 'The reply could not be retried.')
    }
  }

  async function poll() {
    try {
      await Promise.all([loadThreads({ quiet: true }), refreshMessages()])
    } catch {
      // A failed poll is retried on the next tick; loadThreads already shows its error.
    }
  }

  async function start() {
    await Promise.all([loadAccounts(), loadThreads()])
    timer = setInterval(poll, POLL_MS)
    accountTimer = setInterval(loadAccounts, POLL_MS * 3)
  }

  function stop() {
    clearInterval(timer)
    clearInterval(accountTimer)
    timer = accountTimer = null
  }

  return {
    accounts, syncedAccounts, unsupportedAccounts, threads, messages, selectedThread, selectedThreadId, filters,
    loadingThreads, loadingMessages, loadingOlder, hasOlder, error, sendError, sending,
    notSyncing, needsAttention, importing,
    loadThreads, selectThread, loadOlder, refreshMessages, reply, retry, start, stop, poll,
  }
}
