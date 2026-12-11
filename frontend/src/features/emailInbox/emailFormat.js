// Display helpers for the Email Inbox.

export function personLabel(person) {
  if (!person) return ''
  return person.name && person.name !== person.address ? person.name : (person.address || '')
}

export function addressLabel(person) {
  if (!person) return ''
  return person.name && person.address && person.name !== person.address ? `${person.name} <${person.address}>` : (person.address || person.name || '')
}

export function participantsLabel(participants = []) {
  if (!participants.length) return '(no other participants)'
  const names = participants.slice(0, 3).map(personLabel)
  return participants.length > 3 ? `${names.join(', ')} +${participants.length - 3}` : names.join(', ')
}

export function fullTime(value) {
  return value ? new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : ''
}

export function fileSize(bytes) {
  if (!bytes) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

// Outlook puts the quoted earlier mail under a "From: ..." header (or a "-----Original Message-----"
// line). Split there so the inbox can fold the quote away; nothing is removed.
const QUOTE_START = /^(?:_{8,}|-{3,}\s*Original Message\s*-{3,}|From:\s.+)$/im

export function splitQuoted(text = '') {
  const match = QUOTE_START.exec(text)
  if (!match || match.index === 0) return { body: text.trimEnd(), quoted: '' }
  return { body: text.slice(0, match.index).trimEnd(), quoted: text.slice(match.index).trim() }
}
