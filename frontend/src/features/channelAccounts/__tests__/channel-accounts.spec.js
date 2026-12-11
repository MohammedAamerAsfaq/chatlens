import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const route = vi.hoisted(() => ({ params: {}, query: {} }))
const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }))
const api = vi.hoisted(() => ({
  telegram: {
    options: vi.fn(), list: vi.fn(), get: vi.fn(), connectBot: vi.fn(), startLogin: vi.fn(), submitCode: vi.fn(),
    resendCode: vi.fn(), submitPassword: vi.fn(), test: vi.fn(), update: vi.fn(), remove: vi.fn(),
  },
  email: { options: vi.fn(), list: vi.fn(), connectImap: vi.fn(), startOAuth: vi.fn(), test: vi.fn(), update: vi.fn(), remove: vi.fn() },
}))
vi.mock('vue-router', () => ({ useRoute: () => route, useRouter: () => router }))
vi.mock('@/api', () => ({ telegramAccountsApi: api.telegram, emailAccountsApi: api.email }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ hasPermission: () => true }) }))

const button = (wrapper, text) => wrapper.findAll('button').find(b => b.text().includes(text))

describe('Telegram accounts', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    route.params = {}; route.query = {}
    api.telegram.options.mockResolvedValue({ data: { secrets_configured: true, personal_login_configured: true } })
  })

  it('lists accounts with their status and records a failed check', async () => {
    api.telegram.list.mockResolvedValue({ data: [
      { id: 1, name: 'Leads bot', is_active: true, status: 'connected', connection_type: 'bot', username: 'leads_bot', last_verified_at: null, last_error: '' },
      { id: 2, name: 'Sales phone', is_active: true, status: 'pending_code', connection_type: 'user', phone_number: '+971500000000', last_verified_at: null, last_error: '' },
    ] })
    api.telegram.test.mockResolvedValue({ data: { ok: false, detail: 'Telegram rejected this bot token.', account: {
      id: 1, name: 'Leads bot', is_active: true, status: 'error', connection_type: 'bot', username: 'leads_bot', last_error: 'Telegram rejected this bot token.',
    } } })
    const { default: View } = await import('@/views/TelegramAccountsView.vue')
    const wrapper = mount(View)
    await flushPromises()

    const cards = wrapper.findAll('.channel-account')
    expect(cards[0].text()).toContain('@leads_bot')
    expect(cards[0].text()).toContain('Connected')
    expect(cards[1].text()).toContain('Waiting for login code')
    await button(cards[1], 'Finish login').trigger('click')
    expect(router.push).toHaveBeenCalledWith({ name: 'inbox-telegram-resume', params: { id: 2 } })

    await button(cards[0], 'Test').trigger('click')
    await flushPromises()
    expect(wrapper.find('.channel-account').text()).toContain('Needs attention')
    expect(wrapper.find('.ui-notice').text()).toContain('Leads bot: Telegram rejected this bot token.')
  })

  it('signs in a personal account through the code and 2FA steps', async () => {
    const pending = { id: 9, status: 'pending_code', phone_number: '+971501234567' }
    api.telegram.startLogin.mockResolvedValue({ data: pending })
    api.telegram.submitCode.mockResolvedValue({ data: { ...pending, status: 'pending_password' } })
    api.telegram.submitPassword.mockResolvedValue({ data: { ...pending, status: 'connected' } })
    const { default: View } = await import('@/views/TelegramConnectView.vue')
    const wrapper = mount(View)
    await flushPromises()

    await wrapper.find('input[type="tel"]').setValue('+971 50 123 4567')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.telegram.startLogin).toHaveBeenCalledWith({ name: '', phone_number: '+971 50 123 4567' })
    expect(wrapper.text()).toContain('Telegram sent a code to +971501234567')

    await wrapper.find('input[autocomplete="one-time-code"]').setValue('12345')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.telegram.submitCode).toHaveBeenCalledWith(9, '12345')
    expect(wrapper.text()).toContain('Two-step verification')

    await wrapper.find('input[type="password"]').setValue('cloud-pass')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.telegram.submitPassword).toHaveBeenCalledWith(9, 'cloud-pass')
    expect(router.push).toHaveBeenCalledWith({ name: 'inbox-telegram-accounts' })
  })

  it('shows a wrong code next to the code box', async () => {
    route.params = { id: '9' }
    api.telegram.get.mockResolvedValue({ data: { id: 9, status: 'pending_code', phone_number: '+971501234567' } })
    api.telegram.submitCode.mockRejectedValue({ response: { data: { detail: 'That login code is not correct.', field: 'code' } } })
    const { default: View } = await import('@/views/TelegramConnectView.vue')
    const wrapper = mount(View)
    await flushPromises()
    await wrapper.find('input[autocomplete="one-time-code"]').setValue('1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('.ui-field__error').text()).toBe('That login code is not correct.')
  })

  it('offers only bots when personal login is not set up on the server', async () => {
    api.telegram.options.mockResolvedValue({ data: { secrets_configured: true, personal_login_configured: false } })
    api.telegram.connectBot.mockResolvedValue({ data: { id: 3 } })
    const { default: View } = await import('@/views/TelegramConnectView.vue')
    const wrapper = mount(View)
    await flushPromises()
    expect(wrapper.find('input[value="user"]').element.disabled).toBe(true)
    await wrapper.find('input[placeholder="123456789:AA..."]').setValue(' 5:abc ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.telegram.connectBot).toHaveBeenCalledWith({ name: '', bot_token: '5:abc' })
  })
})

describe('Email accounts', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    route.params = {}; route.query = {}
    api.email.options.mockResolvedValue({ data: {
      secrets_configured: true, providers: { gmail: true, microsoft: false },
      redirect_uris: { gmail: 'https://app.test/api/email-accounts/oauth/gmail/callback/', microsoft: '' },
    } })
  })

  it('connects an IMAP mailbox with the chosen provider preset', async () => {
    api.email.connectImap.mockResolvedValue({ data: { id: 4 } })
    const { default: View } = await import('@/views/EmailConnectView.vue')
    const wrapper = mount(View)
    await flushPromises()
    expect(button(wrapper, 'Sign in with Microsoft').element.disabled).toBe(true)
    expect(wrapper.text()).toContain('https://app.test/api/email-accounts/oauth/gmail/callback/')

    await button(wrapper, 'IMAP / SMTP').trigger('click')
    const presetSelect = wrapper.findAll('select').at(0)
    await presetSelect.setValue('outlook')
    await wrapper.find('input[type="email"]').setValue('sales@example.com')
    await wrapper.find('input[type="password"]').setValue('app-pass')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.email.connectImap).toHaveBeenCalledWith(expect.objectContaining({
      email_address: 'sales@example.com', password: 'app-pass',
      imap_host: 'outlook.office365.com', imap_port: 993, imap_security: 'ssl',
      smtp_host: 'smtp.office365.com', smtp_port: 587, smtp_security: 'starttls',
    }))
    expect(router.push).toHaveBeenCalledWith({ name: 'inbox-email-accounts', query: { connected: 'imap' } })
  })

  it('reports a sign-in that came back with an error', async () => {
    route.query = { error: 'Google sign-in was not completed: access_denied' }
    api.email.list.mockResolvedValue({ data: [] })
    const { default: View } = await import('@/views/EmailAccountsView.vue')
    const wrapper = mount(View)
    await flushPromises()
    expect(wrapper.find('.ui-notice').text()).toContain('access_denied')
    expect(router.replace).toHaveBeenCalledWith({ query: {} })
    expect(wrapper.text()).toContain('No mailboxes yet')
  })

  it('shows the inbox sync of each mailbox', async () => {
    const base = { is_active: true, status: 'connected', last_verified_at: null, last_error: '', created_at: '2026-12-01T00:00:00Z', sync_error: '' }
    api.email.list.mockResolvedValue({ data: [
      { ...base, id: 1, name: 'Sales', auth_type: 'microsoft_oauth', email_address: 'sales@contoso.com', sync_supported: true, sync_state: 'live', sync_running: true, last_synced_at: new Date().toISOString() },
      { ...base, id: 2, name: 'Support', auth_type: 'microsoft_oauth', email_address: 'support@contoso.com', sync_supported: true, sync_state: 'live', sync_running: false, last_synced_at: '2026-12-01T00:00:00Z' },
      { ...base, id: 3, name: 'Old Gmail', auth_type: 'gmail_oauth', email_address: 'old@gmail.com', sync_supported: false, sync_state: 'idle', sync_running: false, last_synced_at: null },
    ] })
    const { default: View } = await import('@/views/EmailAccountsView.vue')
    const wrapper = mount(View)
    await flushPromises()
    const cards = wrapper.findAll('.channel-account')
    expect(cards[0].text()).toContain('Live')
    expect(cards[0].text()).toContain('Last synced')
    expect(cards[1].text()).toContain('Not syncing')
    expect(cards[1].text()).toContain('ChatLensTaskWorker')
    expect(cards[2].text()).toContain('Inbox syncing is available for Microsoft 365')
    await button(wrapper, 'Open Email Inbox').trigger('click')
    expect(router.push).toHaveBeenCalledWith({ name: 'inbox-email' })
    wrapper.unmount()
  })
})
