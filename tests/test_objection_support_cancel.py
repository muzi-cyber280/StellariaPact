from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.cogs.Voting.VotingLogic import VotingLogic
from StellariaPact.models.ConfirmationSession import ConfirmationSession


@pytest.mark.asyncio
async def test_initiator_withdraw_cancels_objection_support():
    """发起人点撤回支持应直接撤销整条异议。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        record = ConfirmationSession(
            context="objection_support",
            target_id=100,
            message_id=200,
            status=0,
            required_roles=[],
            confirmed_parties={"发起人": 7, "支持者 1": 8},
            reason="测试异议",
        )
        session.add(record)
        await session.flush()
        session_id = record.id
        await session.commit()

    bot = SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        dispatch=lambda *args, **kwargs: None,
    )
    interaction = SimpleNamespace(
        message=SimpleNamespace(id=200),
        user=SimpleNamespace(id=7),
    )

    with patch(
        "StellariaPact.cogs.Voting.VotingLogic.RoleGuard.hasRoles", return_value=True
    ):
        dto, completed = await VotingLogic(bot).handle_objection_support_click(
            interaction, "withdraw"
        )

    assert completed is False
    assert dto.status == 2
    assert dto.canceler_id == 7

    async with AsyncSession(engine) as session:
        stored = await session.get(ConfirmationSession, session_id)
        assert stored is not None
        assert stored.status == 2
        assert stored.canceler_id == 7


@pytest.mark.asyncio
async def test_supporter_withdraw_keeps_session_pending():
    """普通支持者撤回只移除自己，异议继续征集附议。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        record = ConfirmationSession(
            context="objection_support",
            target_id=100,
            message_id=200,
            status=0,
            required_roles=[],
            confirmed_parties={"发起人": 7, "支持者 1": 8},
            reason="测试异议",
        )
        session.add(record)
        await session.commit()

    bot = SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        dispatch=lambda *args, **kwargs: None,
    )
    interaction = SimpleNamespace(
        message=SimpleNamespace(id=200),
        user=SimpleNamespace(id=8),
    )

    with patch(
        "StellariaPact.cogs.Voting.VotingLogic.RoleGuard.hasRoles", return_value=True
    ):
        dto, completed = await VotingLogic(bot).handle_objection_support_click(
            interaction, "withdraw"
        )

    assert completed is False
    assert dto.status == 0
    assert dto.confirmed_parties == {"发起人": 7}
