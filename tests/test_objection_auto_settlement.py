from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.cogs.Voting.views.VoteEmbedBuilder import VoteEmbedBuilder
from StellariaPact.cogs.Voting.VotingLogic import VotingLogic
from StellariaPact.models.UserVote import UserVote
from StellariaPact.models.VoteOption import VoteOption
from StellariaPact.models.VoteSession import VoteSession
from StellariaPact.share.enums import VoteOptionStatus


async def seed(engine, *, option_age_hours: float = 13, session_status: int = 1):
    """写入一个进行中的提案投票和两条异议，供结算测试使用。"""
    async with AsyncSession(engine) as session:
        vote_session = VoteSession(
            guild_id=1,
            context_thread_id=100,
            context_message_id=200,
            total_choices=2,
            status=session_status,
        )
        session.add(vote_session)
        await session.flush()
        old_option = VoteOption(
            session_id=vote_session.id,
            option_type=1,
            choice_index=1,
            choice_text="应被结算的异议",
            creator_id=20,
            created_at=datetime.now(timezone.utc) - timedelta(hours=option_age_hours),
        )
        fresh_option = VoteOption(
            session_id=vote_session.id,
            option_type=1,
            choice_index=2,
            choice_text="尚未到点的异议",
            creator_id=21,
            created_at=datetime.now(timezone.utc),
        )
        session.add(old_option)
        session.add(fresh_option)
        await session.flush()
        session.add_all(
            [
                UserVote(
                    session_id=vote_session.id,
                    user_id=30,
                    option_type=1,
                    choice_index=1,
                    choice=1,
                ),
                UserVote(
                    session_id=vote_session.id,
                    user_id=31,
                    option_type=1,
                    choice_index=1,
                    choice=1,
                ),
                UserVote(
                    session_id=vote_session.id,
                    user_id=32,
                    option_type=1,
                    choice_index=1,
                    choice=0,
                ),
                # 普通选项的同序号票不应计入异议结算
                UserVote(
                    session_id=vote_session.id,
                    user_id=9401,
                    option_type=0,
                    choice_index=1,
                    choice=1,
                ),
                UserVote(
                    session_id=vote_session.id,
                    user_id=9402,
                    option_type=0,
                    choice_index=1,
                    choice=1,
                ),
                UserVote(
                    session_id=vote_session.id,
                    user_id=9403,
                    option_type=0,
                    choice_index=1,
                    choice=0,
                ),
            ]
        )
        await session.flush()
        session_id = vote_session.id
        old_option_id = old_option.id
        fresh_option_id = fresh_option.id
        await session.commit()
        return session_id, old_option_id, fresh_option_id


@pytest.mark.asyncio
async def test_settles_only_expired_active_objections():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    bot = SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        dispatch=MagicMock(),
    )
    session_id, old_id, fresh_id = await seed(engine)

    settlements = await VotingLogic(bot).settle_expired_objections()

    assert len(settlements) == 1
    settlement = settlements[0]
    assert settlement.thread_id == 100
    assert len(settlement.options) == 1
    option = settlement.options[0]
    assert option.option_id == old_id
    assert (option.approve_votes, option.reject_votes) == (2, 1)
    assert option.is_active is False
    assert option.created_at is not None

    async with AsyncSession(engine) as session:
        old_option = await session.get(VoteOption, old_id)
        fresh_option = await session.get(VoteOption, fresh_id)
        assert old_option.voting_status == VoteOptionStatus.CLOSED
        assert old_option.closed_at is not None
        assert old_option.resolution_description == "满 12 小时自动结算"
        assert fresh_option.voting_status == VoteOptionStatus.ACTIVE
    assert bot.dispatch.call_args.args[0] == "vote_details_updated"
    await engine.dispose()


@pytest.mark.asyncio
async def test_skips_finished_sessions_and_fresh_objections():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    bot = SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        dispatch=MagicMock(),
    )
    await seed(engine, option_age_hours=1)
    settlements = await VotingLogic(bot).settle_expired_objections()
    assert settlements == []

    async with AsyncSession(engine) as session:
        statuses = [
            option.voting_status for option in (await session.exec(select(VoteOption))).all()
        ]
    assert statuses == [VoteOptionStatus.ACTIVE, VoteOptionStatus.ACTIVE]
    await engine.dispose()


@pytest.mark.asyncio
async def test_settlement_embed_reports_verdict_and_footer():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    bot = SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        dispatch=MagicMock(),
    )
    await seed(engine)
    settlements = await VotingLogic(bot).settle_expired_objections()

    embed = VoteEmbedBuilder.build_objection_settlement_embed(settlements[0])
    assert embed.title == "⏰ 异议投票已自动结算"
    assert "成立" in embed.fields[0].name
    assert "赞成 2" in embed.fields[0].value
    assert embed.footer.text == "请提案委跟进异议结果"
    await engine.dispose()
