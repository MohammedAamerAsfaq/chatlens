import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const router = vi.hoisted(() => ({ push: vi.fn() }))
const perms = vi.hoisted(() => ({ granted: new Set() }))
const api = vi.hoisted(() => ({
  inbox: { chats: vi.fn(), messages: vi.fn(), markRead: vi.fn(), send: vi.fn(), retry: vi.fn() },
  accounts: { list: vi.fn() },
}))
vi.mock('vue-router', () => ({ useRouter: () => router }))
vi.mock('@/api', () => ({ telegramInboxApi: api.inbox, telegramAccountsApi: api.accounts }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ hasPermission: code => perms.granted.has(code) }) }))

const ALL = ['conversations.accounts.view', 'conversations.accounts.manage', 'conversations.chats.view', 'conversations.messages.view', 'conversations.messages.send']
const account = (fields = {}) => ({
  id: 1, name: 'Sales TG', connection_type: 'user', is_active: true, status: 'connected',
  listener_running: true, sync_state: 'live', listener_error: '', last_error: '', ...fields,
})
const chat = (fields = {}) => ({
  id: 10, account_id: 1, account_name: 'Sales TG', chat_type: 'private', title: 'Ali', username: 'ali',
  last_message_at: '2026-12-11T10:00:00Z', last_message_preview: 'Need 20 pcs', unread_count: 2, ...fields,
})
const msg = (id, fields = {}) => ({
  id, chat_id: 10, direction: 'inbound', text: `message ${id}`, message_type: 'text', media_file_name: '',
  message_time: `2026-12-11T10:0${id}:00Z`, edited_at: null, is_deleted: false, send_status: '', send_error: '',
  sender_name: 'Ali', reply_to: null, ...fields,
})
const button = (wrapper, text) => wrapper.findAll('button').find(b => b.text().includes(text))

async function mountInbox() {
  const { default: View } = await import('@/views/TelegramInboxView.vue')
  const wrapper = mount(View, { attachTo: document.body })
  await flushPromises()
  return wrapper
}

describe('Telegram Inbox', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ shouldAdvanceTime: true })
    perms.granted = new Set(ALL)
    api.accounts.list.mockResolvedValue({ data: [account()] })
    api.inbox.chats.mockResolvedValue({ data: [chat(), chat({ id: 11, chat_type: 'group', title: 'Dealers', unread_count: 0, last_message_preview: 'Document: prices.pdf' })] })
    api.inbox.markRead.mockResolvedValue({ data: { unread_count: 0 } })
  })
  afterEach(() => { vi.useRealTimers(); document.body.innerHTML = '' })

  it('lists chats and opens one, marking it read', async () => {
    api.inbox.messages.mockResolvedValue({ data: [msg(1), msg(2, { message_type: 'document', text: '', media_file_name: 'prices.pdf' }), msg(3, { is_deleted: true, text: '' })] })
    const wrapper = await mountInbox()

    const rows = wrapper.findAll('.tg-chat')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('Ali')
    expect(rows[0].find('.tg-chat__unread').text()).toBe('2')

    await rows[0].trigger('click')
    await flushPromises()
    expect(api.inbox.messages).toHaveBeenCalledWith(10, { limit: 40 })
    expect(api.inbox.markRead).toHaveBeenCalledWith(10)
    const text = wrapper.find('.tg-panel__messages').text()
    expect(text).toContain('message 1')
    expect(text).toContain('Document: prices.pdf')
    expect(text).toContain('This message was deleted.')
    expect(wrapper.find('.tg-chat__unread').exists()).toBe(false)
  })

  it('filters by chat type', async () => {
    const wrapper = await mountInbox()
    await button(wrapper, 'Groups').trigger('click')
    await flushPromises()
    expect(api.inbox.chats).toHaveBeenLastCalledWith({ type: 'group' })
  })

  it('sends a reply, follows it to sent, and shows a failure with retry', async () => {
    api.inbox.messages.mockResolvedValueOnce({ data: [msg(1)] })
    const wrapper = await mountInbox()
    await wrapper.findAll('.tg-chat')[0].trigger('click')
    await flushPromises()

    api.inbox.send.mockResolvedValue({ data: msg(50, { direction: 'outbound', text: 'We have stock', send_status: 'pending', sender_name: '' }) })
    await wrapper.find('textarea').setValue('  We have stock  ')
    await wrapper.find('form.tg-panel__composer').trigger('submit')
    await flushPromises()
    expect(api.inbox.send).toHaveBeenCalledWith(10, 'We have stock')
    expect(wrapper.find('textarea').element.value).toBe('')
    expect(wrapper.find('.tg-msg--out').text()).toContain('Sending...')

    // Next poll: the reply failed in Telegram.
    api.inbox.messages.mockImplementation((chatId, params) => Promise.resolve({
      data: params.ids ? [msg(50, { direction: 'outbound', text: 'We have stock', send_status: 'failed', send_error: 'Telegram refused the message: ChatWriteForbiddenError.' })] : [msg(1)],
    }))
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(api.inbox.messages).toHaveBeenCalledWith(10, { ids: '50' })
    const failed = wrapper.find('.tg-msg--failed')
    expect(failed.text()).toContain('ChatWriteForbiddenError')

    api.inbox.retry.mockResolvedValue({ data: msg(50, { direction: 'outbound', text: 'We have stock', send_status: 'pending' }) })
    await button(failed, 'Retry').trigger('click')
    await flushPromises()
    expect(api.inbox.retry).toHaveBeenCalledWith(50)
    expect(wrapper.find('.tg-msg--failed').exists()).toBe(false)
  })

  it('shows why a reply could not be queued', async () => {
    api.inbox.messages.mockResolvedValue({ data: [msg(1)] })
    api.inbox.send.mockRejectedValue({ response: { data: { detail: 'The Telegram listener service is not running.' } } })
    const wrapper = await mountInbox()
    await wrapper.findAll('.tg-chat')[0].trigger('click')
    await flushPromises()
    await wrapper.find('textarea').setValue('hello')
    await wrapper.find('form.tg-panel__composer').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('The Telegram listener service is not running.')
    expect(wrapper.find('textarea').element.value).toBe('hello')
  })

  it('blocks messages over Telegram\'s 4096-character limit', async () => {
    api.inbox.messages.mockResolvedValue({ data: [msg(1)] })
    const wrapper = await mountInbox()
    await wrapper.findAll('.tg-chat')[0].trigger('click')
    await flushPromises()
    await wrapper.find('textarea').setValue('x'.repeat(4097))
    expect(button(wrapper, 'Send').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.tg-panel__counter').classes()).toContain('is-over')
  })

  it('warns when the listener is not running and hides the composer without send permission', async () => {
    api.accounts.list.mockResolvedValue({ data: [account({ listener_running: false })] })
    perms.granted = new Set(ALL.filter(code => code !== 'conversations.messages.send'))
    api.inbox.messages.mockResolvedValue({ data: [msg(1)] })
    const wrapper = await mountInbox()
    expect(wrapper.text()).toContain('ChatLensTelegramListener')
    await wrapper.findAll('.tg-chat')[0].trigger('click')
    await flushPromises()
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.text()).toContain('do not have permission to send')
  })

  it('offers to connect when there are no personal accounts', async () => {
    api.accounts.list.mockResolvedValue({ data: [] })
    api.inbox.chats.mockResolvedValue({ data: [] })
    const wrapper = await mountInbox()
    expect(wrapper.text()).toContain('No personal Telegram account connected')
    await button(wrapper, 'Connect Telegram').trigger('click')
    expect(router.push).toHaveBeenCalledWith({ name: 'inbox-telegram-connect' })
  })
})

describe('mergeMessages', () => {
  it('keeps one copy per id, newest data wins, ordered by time', async () => {
    const { mergeMessages } = await import('@/features/telegramInbox/useTelegramInbox')
    const merged = mergeMessages(
      [msg(2), msg(5, { send_status: 'pending', message_time: '2026-12-11T10:09:00Z' })],
      [msg(1), msg(5, { send_status: 'sent', message_time: '2026-12-11T10:03:00Z' })],
    )
    expect(merged.map(m => [m.id, m.send_status])).toEqual([[1, ''], [2, ''], [5, 'sent']])
  })
})
