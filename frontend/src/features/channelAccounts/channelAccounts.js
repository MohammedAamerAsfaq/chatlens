// Shared labels and helpers for the Telegram and Email account pages.

export const statusMeta = {
  connected: { label: 'Connected', tone: 'success' },
  pending_code: { label: 'Waiting for login code', tone: 'warning' },
  pending_password: { label: 'Waiting for 2FA password', tone: 'warning' },
  error: { label: 'Needs attention', tone: 'danger' },
}

export function accountStatus(account) {
  if (!account.is_active) return { label: 'Disabled', tone: 'neutral' }
  return statusMeta[account.status] || { label: account.status, tone: 'neutral' }
}

export const telegramTypeLabels = { user: 'Personal account', bot: 'Bot' }
export const emailAuthLabels = { imap: 'IMAP / SMTP', gmail_oauth: 'Google', microsoft_oauth: 'Microsoft 365' }

export function telegramIdentity(account) {
  return [account.username ? `@${account.username}` : '', account.phone_number, account.display_name]
    .filter(Boolean).filter((value, index, all) => all.indexOf(value) === index).join(' · ')
}

const syncLabels = { idle: 'Waiting for the listener', importing: 'Importing the last 7 days', live: 'Live', error: 'Listener error' }

// Message sync of a personal Telegram account, as reported by the Telegram listener service.
export function telegramSync(account) {
  if (account.connection_type !== 'user' || account.status !== 'connected' || !account.is_active) return null
  if (!account.listener_running) {
    return {
      tone: 'warning', label: 'Not syncing',
      detail: 'The Telegram listener service (ChatLensTelegramListener) is not running, so new messages are not coming in.',
    }
  }
  const tone = account.sync_state === 'error' ? 'danger' : account.sync_state === 'live' ? 'success' : 'info'
  return { tone, label: syncLabels[account.sync_state] || account.sync_state, detail: account.listener_error || '' }
}

export function emailIdentity(account) {
  return account.email_address
}

export function formatChecked(value) {
  if (!value) return 'Not checked yet'
  return `Checked ${new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}`
}

// The API answers with { detail, field? } or DRF field errors; show whichever is there.
export function errorMessage(exc, fallback) {
  const data = exc?.response?.data
  if (typeof data === 'string' && data.trim()) return data
  if (data?.detail) return data.detail
  if (data && typeof data === 'object') {
    const first = Object.entries(data).find(([, value]) => value)
    if (first) return `${first[0].replaceAll('_', ' ')}: ${[].concat(first[1]).join(' ')}`
  }
  return exc?.message || fallback
}

export function errorField(exc) {
  const data = exc?.response?.data
  if (data?.field) return data.field
  if (data && typeof data === 'object' && !data.detail) return Object.keys(data)[0] || ''
  return ''
}
