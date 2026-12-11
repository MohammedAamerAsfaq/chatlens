"""Turns Telethon entities and messages into the plain records the store saves."""
from telethon import types, utils

from apps.channel_accounts.models import TelegramChat, TelegramMessage
from apps.channel_accounts.telegram_listener.store import ChatInfo, MessageInfo


def chat_info(entity):
    """ChatInfo for a private chat or group; None for anything not synced (broadcast
    channels, chats we were removed from)."""
    if isinstance(entity, types.User):
        return ChatInfo(
            peer_id=entity.id, chat_type=TelegramChat.TYPE_PRIVATE, title=display_name(entity),
            username=entity.username or '', access_hash=entity.access_hash,
        )
    if isinstance(entity, types.Chat):
        return ChatInfo(peer_id=utils.get_peer_id(entity), chat_type=TelegramChat.TYPE_GROUP, title=entity.title or '')
    if isinstance(entity, types.Channel) and entity.megagroup:
        return ChatInfo(
            peer_id=utils.get_peer_id(entity), chat_type=TelegramChat.TYPE_GROUP, title=entity.title or '',
            username=entity.username or '', access_hash=entity.access_hash,
        )
    return None


def display_name(entity):
    if entity is None:
        return ''
    if isinstance(entity, types.User):
        name = ' '.join(part for part in (entity.first_name, entity.last_name) if part)
        if name:
            return name
        if entity.username:
            return f'@{entity.username}'
        return f'+{entity.phone}' if entity.phone else 'Deleted account'
    return getattr(entity, 'title', '') or ''


def is_content(message):
    """Service messages (joins, pins, title changes) are not conversation content."""
    return isinstance(message, types.Message)


def message_type(message):
    if message.photo:
        return 'photo'
    if message.sticker:
        return 'sticker'
    if message.voice:
        return 'voice'
    if message.video or message.video_note or message.gif:
        return 'video'
    if message.audio:
        return 'audio'
    if message.document:
        return 'document'
    if message.geo or message.venue:
        return 'location'
    if message.contact:
        return 'contact'
    return 'other' if message.media else 'text'


def message_info(message, sender=None):
    kind = message_type(message)
    file_name = ''
    if kind in ('document', 'audio', 'video') and message.file is not None:
        file_name = message.file.name or ''
    sender = sender if sender is not None else message.sender
    return MessageInfo(
        telegram_message_id=message.id,
        direction=TelegramMessage.DIRECTION_OUTBOUND if message.out else TelegramMessage.DIRECTION_INBOUND,
        message_time=message.date,
        text=message.message or '',
        message_type=kind,
        media_file_name=file_name,
        sender_id=message.sender_id,
        sender_name=display_name(sender),
        sender_username=getattr(sender, 'username', '') or '',
        reply_to_message_id=message.reply_to_msg_id,
        edited_at=message.edit_date,
    )


def input_peer(peer_id, access_hash):
    """Address a stored chat without Telethon's entity cache."""
    real_id, peer_type = utils.resolve_id(peer_id)
    if peer_type is types.PeerUser:
        return types.InputPeerUser(real_id, access_hash) if access_hash is not None else None
    if peer_type is types.PeerChat:
        return types.InputPeerChat(real_id)
    return types.InputPeerChannel(real_id, access_hash) if access_hash is not None else None
