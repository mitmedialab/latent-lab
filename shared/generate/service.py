"""Conversation + credential helpers shared by the app-server Generate
router and the generate-worker steps (ADR-073).

Import-safe: only v2 models (their module never connects) and
shared/auth/crypto (lazy, inside functions that need it).
"""

from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    GenerationConversation,
    GenerationCredential,
    GenerationMessage,
)


def create_conversation(
    session: Session, owner_id: str, title: Optional[str] = None
) -> GenerationConversation:
    conv = GenerationConversation(owner_id=str(owner_id), title=title)
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv


def get_conversation_for_owner(
    session: Session, conversation_id: int, owner_id: str
) -> Optional[GenerationConversation]:
    """Owner-scoped fetch. Returns None for other people's conversations
    AND for nonexistent ids — callers surface one identical 404 for both
    (the existence-masking posture from spec-agentic-system-access-v2)."""
    conv = session.get(GenerationConversation, conversation_id)
    if conv is None or str(conv.owner_id) != str(owner_id):
        return None
    return conv


def list_conversations(
    session: Session, owner_id: str, limit: int = 50
) -> List[GenerationConversation]:
    return (
        session.query(GenerationConversation)
        .filter(GenerationConversation.owner_id == str(owner_id))
        .order_by(GenerationConversation.updated_at.desc())
        .limit(limit)
        .all()
    )


def delete_conversation(session: Session, conversation: GenerationConversation) -> None:
    """Delete a conversation with its transcript and credentials.

    The dataset it built (if any) is NOT touched — datasets are deleted
    from the homescreen — and a build still in flight keeps running: the
    builder tolerates a missing conversation row (no cancel checks, no
    credential lookups; the free collectors need none). Children are
    deleted explicitly rather than via the FK cascade so the outcome does
    not depend on how the constraint was created.
    """
    conv_id = conversation.id
    session.query(GenerationCredential).filter(
        GenerationCredential.conversation_id == conv_id
    ).delete(synchronize_session=False)
    session.query(GenerationMessage).filter(
        GenerationMessage.conversation_id == conv_id
    ).delete(synchronize_session=False)
    session.delete(conversation)
    session.commit()


def append_message(
    session: Session,
    conversation_id: int,
    role: str,
    content: Dict[str, Any],
    commit: bool = True,
) -> GenerationMessage:
    msg = GenerationMessage(
        conversation_id=conversation_id, role=role, content=content
    )
    session.add(msg)
    # Touch the parent so the resume list orders by real activity.
    conv = session.get(GenerationConversation, conversation_id)
    if conv is not None:
        conv.updated_at = datetime.datetime.now(datetime.timezone.utc)
    if commit:
        session.commit()
    return msg


def turn_in_flight_db(
    session: Session, conversation_id: int, max_age_seconds: float
) -> bool:
    """Cross-process view of "a planning turn is still running": the
    transcript's last row is an unpaired user message younger than the
    turn's maximum lifetime. The turn runner stores the user row before
    the loop and always appends the assistant row when it ends (success
    or failure), so this is true exactly while a turn runs — on ANY
    app-server process — and heals itself after ``max_age_seconds`` if a
    process died mid-turn."""
    last = (
        session.query(GenerationMessage.role, GenerationMessage.created_at)
        .filter(GenerationMessage.conversation_id == conversation_id)
        .order_by(GenerationMessage.id.desc())
        .first()
    )
    if last is None or last[0] != "user" or last[1] is None:
        return False
    created = last[1]
    if created.tzinfo is None:
        created = created.replace(tzinfo=datetime.timezone.utc)
    age = (datetime.datetime.now(datetime.timezone.utc) - created).total_seconds()
    return age < max_age_seconds


def get_messages(
    session: Session, conversation_id: int, limit: int = 500
) -> List[GenerationMessage]:
    return (
        session.query(GenerationMessage)
        .filter(GenerationMessage.conversation_id == conversation_id)
        .order_by(GenerationMessage.id.asc())
        .limit(limit)
        .all()
    )


def chat_history_for_agent(
    session: Session, conversation_id: int
) -> List[Dict[str, str]]:
    """Flatten stored turns into the QA-style [{query, answer}] pairs the
    agent loop replays. Tool traces are stored for audit but never
    re-enter model context (ADR-073 spec §4.3)."""
    history: List[Dict[str, str]] = []
    pending_user: Optional[str] = None
    for msg in get_messages(session, conversation_id):
        content = msg.content or {}
        text = content.get("text") or ""
        if msg.role == "user":
            pending_user = text
        elif msg.role == "assistant" and pending_user is not None:
            if not text.strip():
                # A failed or empty turn is persisted with an error marker
                # so the transcript stays paired; replay it as a short note
                # rather than an empty assistant message, which the
                # Anthropic API rejects (text blocks must be non-empty)
                # and which would poison every later turn. Only the stable
                # code is replayed — never the message text, which is
                # written for people and may quote provider internals.
                err = content.get("error") or {}
                text = f"[Reply interrupted: {err.get('code') or 'no reply was produced'}]"
            history.append({"query": pending_user, "answer": text})
            pending_user = None
    return history


# ─────────────────────────────────────────────────────────────────────
# Credentials (ADR-057 Fernet at rest; values never reach the model)
# ─────────────────────────────────────────────────────────────────────

def store_credential(
    session: Session,
    conversation_id: int,
    owner_id: str,
    provider: str,
    kind: str,
    secret: str,
) -> GenerationCredential:
    from shared.auth import crypto  # lazy: touches LATENTLAB_ENCRYPTION_KEYS

    cred = GenerationCredential(
        conversation_id=conversation_id,
        owner_id=str(owner_id),
        provider=provider,
        kind=kind,
        secret_ciphertext=crypto.encrypt(secret),
    )
    session.add(cred)
    session.commit()
    session.refresh(cred)
    return cred


def credential_ids_for_conversation(
    session: Session, conversation_id: int
) -> List[int]:
    rows = (
        session.query(GenerationCredential.id)
        .filter(GenerationCredential.conversation_id == conversation_id)
        .all()
    )
    return [r[0] for r in rows]


def decrypt_credential(
    session: Session,
    credential_id: int,
    conversation_id: Optional[int] = None,
) -> Optional[str]:
    """Worker-side only. Returns the plaintext secret or None.

    ``conversation_id`` scopes the lookup (defense in depth on top of
    plan validation): a credential id belonging to a different
    conversation reads as missing, never as another user's secret.
    """
    from shared.auth import crypto  # lazy

    cred = session.get(GenerationCredential, credential_id)
    if cred is None:
        return None
    if conversation_id is not None and cred.conversation_id != conversation_id:
        return None
    return crypto.decrypt(cred.secret_ciphertext)
