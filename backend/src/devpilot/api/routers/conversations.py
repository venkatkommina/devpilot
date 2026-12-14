import uuid

from fastapi import APIRouter

from devpilot.api.auth import OwnerDep
from devpilot.api.dependencies import LimitParam, SessionDep
from devpilot.api.schemas import (
    ConversationDetail,
    ConversationOut,
    CreateConversationRequest,
    MessageOut,
    PageOut,
    RunSummary,
)
from devpilot.services import conversations

router = APIRouter(tags=["conversations"])


@router.post("/conversations", status_code=201)
async def create_conversation(
    body: CreateConversationRequest, session: SessionDep, owner: OwnerDep
) -> ConversationOut:
    conversation = await conversations.create_conversation(
        session, body.repository_id, owner_id=owner
    )
    return ConversationOut.model_validate(conversation)


@router.get("/conversations")
async def list_conversations(
    session: SessionDep,
    owner: OwnerDep,
    repository_id: uuid.UUID | None = None,
    limit: LimitParam = 20,
    cursor: str | None = None,
) -> PageOut[ConversationOut]:
    page = await conversations.list_conversations(
        session, owner_id=owner, repository_id=repository_id, limit=limit, cursor=cursor
    )
    return PageOut[ConversationOut].model_validate(page, from_attributes=True)


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: uuid.UUID, session: SessionDep, owner: OwnerDep
) -> ConversationDetail:
    conversation, messages, latest_run = await conversations.get_conversation(
        session, conversation_id, owner_id=owner
    )
    return ConversationDetail(
        **ConversationOut.model_validate(conversation).model_dump(),
        messages=[MessageOut.model_validate(message) for message in messages],
        latest_run=RunSummary.model_validate(latest_run) if latest_run else None,
    )
