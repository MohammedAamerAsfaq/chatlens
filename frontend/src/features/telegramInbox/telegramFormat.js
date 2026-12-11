// Display helpers for the Telegram Inbox.

export function chatTime(value, now = new Date()) {
  if (!value) return ''
  const date = new Date(value)
  if (date.toDateString() === now.toDateString()) {
    return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  }
  return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

export function messageTime(value) {
  return value ? new Date(value).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }) : ''
}

export function dayLabel(value, now = new Date()) {
  const date = new Date(value)
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  if (date.toDateString() === now.toDateString()) return 'Today'
  if (date.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return date.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
}

const MEDIA = {
  photo: 'Photo', video: 'Video', voice: 'Voice message', audio: 'Audio', document: 'Document',
  sticker: 'Sticker', location: 'Location', contact: 'Contact', other: 'Attachment',
}

// Media is not downloaded yet; show what it was so the conversation still reads correctly.
export function mediaLabel(message) {
  if (!message.message_type || message.message_type === 'text') return ''
  const label = MEDIA[message.message_type] || 'Attachment'
  return message.media_file_name ? `${label}: ${message.media_file_name}` : label
}
