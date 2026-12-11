import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const router = vi.hoisted(() => ({ push: vi.fn() }))
const perms = vi.hoisted(() => ({ granted: new Set() }))
const api = vi.hoisted(() => ({
  inbox: { threads: vi.fn(), messages: vi.fn(), markRead: vi.fn(), reply: vi.fn(), retry: vi.fn() },
  accounts: { list: vi.fn() },
}))
vi.mock('vue-router', () => ({ useRouter: () => router }))
vi.mock('@/api', () => ({ emailInboxApi: api.inbox, emailAccountsApi: api.accounts }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ hasPermission: code => perms.granted.has(code) }) }))

const ALL = ['conversations.accounts.view', 'conversations.accounts.manage', 'conversations.chats.view', 'conversations.messages.view', 'conversations.messages.send']
const account = (fields = {}) => ({
  id: 1, name: 'Sales mailbox', auth_type: 'microsoft_oauth', email_address: 'sales@contoso.com', is_active: true, status: 'connected',
  sync_supported: true, sync_state: 'live', sync_running: true, last_synced_at: new Date().toISOString(), sync_error: '',
  last_error: '', created_at: '2026-12-01T00:00:00Z', ...fields,
})
const thread = (fields = {}) => ({
  id: 10, account_id: 1, account_name: 'Sales mailbox', account_email: 'sales@contoso.com', subject: 'Price request',
  participants: [{ name: 'Ali Buyer', address: 'ali@client.com' }], last_message_at: '2026-12-11T10:00:00Z',
  last_message_preview: 'Need 20 pcs', unread_count: 2, has_attachments: false, ...fields,
})
const msg = (id, fields = {}) => ({
  id, thread_id: 10, direction: 'inbound', folder: 'inbox', from_name: 'Ali Buyer', from_address: 'ali@client.com',
  to: [{ name: '', address: 'sales@contoso.com' }], cc: [], subject: 'Price request', body_text: `body ${id}`,
  has_attachments: false, attachments: [], message_time: `2026-12-11T10:0${id}:00Z`, removed_in_outlook: false,
  reply_all: false, sent_from_chatlens: false, send_status: '', send_error: '', ...fields,
})
const button = (wrapper, text) => wrapper.findAll('button').find(b => b.text().includes(text))

async function mountInbox() {
  const { default: View } = await import('@/views/EmailInboxView.vue')
  const wrapper = mount(View, { attachTo: document.body })
  await flushPromises()
  return wrapper
}

describe('Email Inbox', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ shouldAdvanceTime: true })
    perms.granted = new Set(ALL)
    api.accounts.list.mockResolvedValue({ data: [account()] })
    api.inbox.threads.mockResolvedValue({ data: [thread(), thread({ id: 11, subject: 'Delivery', unread_count: 0, has_attachments: true })] })
    api.inbox.markRead.mockResolvedValue({ data: { unread_count: 0 } })
  })
  afterEach(() => { vi.useRealTimers(); document.body.innerHTML = '' })

  it('lists conversations and opens one, folding quoted text and listing attachments', async () => {
    api.inbox.messages.mockResolvedValue({ data: [
      msg(1, { body_text: 'Need 20 pcs\n\nFrom: Sales <sales@contoso.com>\nSent: Monday\nOld offer', attachments: [{ name: 'spec.pdf', size: 2048 }] }),
      msg(2, { direction: 'outbound', folder: 'sentitems', from_address: 'sales@contoso.com', body_text: 'Answered in Outlook' }),
      msg(3, { removed_in_outlook: true }),
    ] })
    const wrapper = await mountInbox()

    const rows = wrapper.findAll('.em-thread')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('Ali Buyer')
    expect(rows[0].find('.em-thread__unread').text()).toBe('2')

    await rows[0].trigger('click')
    await flushPromises()
    expect(api.inbox.messages).toHaveBeenCalledWith(10, { limit: 30 })
    expect(api.inbox.markRead).toHaveBeenCalledWith(10)
    const text = wrapper.find('.em-panel__messages').text()
    expect(text).toContain('Need 20 pcs')
    expect(text).not.toContain('Old offer')
    expect(text).toContain('spec.pdf (2 KB)')
    expect(text).toContain('Sent from Outlook')
    expect(text).toContain('Moved or deleted in Outlook')
    await button(wrapper, 'Show quoted text').trigger('click')
    expect(wrapper.find('.em-panel__messages').text()).toContain('Old offer')
  })

  it('filters unread conversations', async () => {
    const wrapper = await mountInbox()
    await button(wrapper, 'Unread').trigger('click')
    await flushPromises()
    expect(api.inbox.threads).toHaveBeenLastCalledWith({ unread: '1' })
  })

  it('replies to all, follows the reply to sent, and shows a failure with retry', async () => {
    api.inbox.messages.mockResolvedValueOnce({ data: [msg(1)] })
    const wrapper = await mountInbox()
    await wrapper.findAll('.em-thread')[0].trigger('click')
    await flushPromises()

    api.inbox.reply.mockResolvedValue({ data: msg(50, { direction: 'outbound', body_text: 'We have stock', send_status: 'pending', reply_all: true }) })
    await button(wrapper, 'Reply all').trigger('click')
    await wrapper.find('textarea').setValue('  We have stock  ')
    await wrapper.find('form.em-panel__composer').trigger('submit')
    await flushPromises()
    expect(api.inbox.reply).toHaveBeenCalledWith(10, { text: 'We have stock', reply_all: true })
    expect(wrapper.find('textarea').element.value).toBe('')
    expect(wrapper.find('.em-msg--out').text()).toContain('Sending...')

    api.inbox.messages.mockImplementation((threadId, params) => Promise.resolve({
      data: params.ids ? [msg(50, { direction: 'outbound', body_text: 'We have stock', send_status: 'failed', send_error: 'Microsoft Graph refused the request: Access is denied.' })] : [msg(1)],
    }))
    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()
    expect(api.inbox.messages).toHaveBeenCalledWith(10, { ids: '50' })
    const failed = wrapper.find('.em-msg--failed')
    expect(failed.text()).toContain('Access is denied')

    api.inbox.retry.mockResolvedValue({ data: msg(50, { direction: 'outbound', body_text: 'We have stock', send_status: 'pending' }) })
    await button(failed, 'Retry').trigger('click')
    await flushPromises()
    expect(api.inbox.retry).toHaveBeenCalledWith(50)
    expect(wrapper.find('.em-msg--failed').exists()).toBe(false)
  })

  it('keeps the draft and shows why a reply could not be queued', async () => {
    api.inbox.messages.mockResolvedValue({ data: [msg(1)] })
    api.inbox.reply.mockRejectedValue({ response: { data: { detail: 'Email sync has not run in the last few minutes.' } } })
    const wrapper = await mountInbox()
    await wrapper.findAll('.em-thread')[0].trigger('click')
    await flushPromises()
    await wrapper.find('textarea').setValue('hello')
    await wrapper.find('textarea').trigger('keydown', { key: 'Enter', ctrlKey: true })
    await flushPromises()
    expect(api.inbox.reply).toHaveBeenCalledWith(10, { text: 'hello', reply_all: false })
    expect(wrapper.text()).toContain('Email sync has not run in the last few minutes.')
    expect(wrapper.find('textarea').element.value).toBe('hello')
  })

  it('warns about stopped sync and unsynced providers, and hides the composer without send permission', async () => {
    api.accounts.list.mockResolvedValue({ data: [
      account({ sync_running: false, last_synced_at: '2026-12-01T00:00:00Z' }),
      account({ id: 2, name: 'Old Gmail', auth_type: 'gmail_oauth', sync_supported: false }),
    ] })
    perms.granted = new Set(ALL.filter(code => code !== 'conversations.messages.send'))
    api.inbox.messages.mockResolvedValue({ data: [msg(1)] })
    const wrapper = await mountInbox()
    expect(wrapper.text()).toContain('Sales mailbox is not syncing')
    expect(wrapper.text()).toContain('ChatLensTaskWorker')
    expect(wrapper.text()).toContain('Not synced yet: Old Gmail')
    await wrapper.findAll('.em-thread')[0].trigger('click')
    await flushPromises()
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.text()).toContain('do not have permission to send')
  })

  it('offers to connect when there is no Microsoft 365 mailbox', async () => {
    api.accounts.list.mockResolvedValue({ data: [] })
    api.inbox.threads.mockResolvedValue({ data: [] })
    const wrapper = await mountInbox()
    expect(wrapper.text()).toContain('No Microsoft 365 mailbox connected')
    await button(wrapper, 'Connect mailbox').trigger('click')
    expect(router.push).toHaveBeenCalledWith({ name: 'inbox-email-connect' })
  })
})

describe('splitQuoted', () => {
  it('splits Outlook quoted history and leaves mail without it alone', async () => {
    const { splitQuoted } = await import('@/features/emailInbox/emailFormat')
    expect(splitQuoted('Thanks\r\n\r\nFrom: Ali <ali@client.com>\r\nSent: Monday')).toEqual({ body: 'Thanks', quoted: 'From: Ali <ali@client.com>\r\nSent: Monday' })
    expect(splitQuoted('Just text')).toEqual({ body: 'Just text', quoted: '' })
    expect(splitQuoted('From: someone at the top')).toEqual({ body: 'From: someone at the top', quoted: '' })
  })
})
