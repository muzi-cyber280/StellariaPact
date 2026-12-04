from typing import Optional, Sequence

from sqlalchemy import and_, func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.dto.UserVoteDto import UserVoteDto
from StellariaPact.models.UserVote import UserVote
from StellariaPact.models.VoteOption import VoteOption
from StellariaPact.models.VoteSession import VoteSession
from StellariaPact.qo.user_vote import RecordVoteQo
from StellariaPact.share.enums import VoteOptionStatus


class UserVoteRepository:
    """
    提供处理用户投票记录 (`UserVote`) 相关数据库操作的服务。
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_session_id(self, user_id: int, session_id: int) -> Optional[UserVoteDto]:
        """
        根据会话ID获取用户的投票记录
        """
        statement = select(UserVote).where(
            UserVote.user_id == user_id, UserVote.session_id == session_id
        )
        result = await self.session.exec(statement)
        vote = result.one_or_none()
        if not vote:
            return None
        return UserVoteDto.model_validate(vote)

    async def get_votes_by_session_ids(self, session_ids: Sequence[int]) -> Sequence[UserVote]:
        """
        批量获取多个会话下的全部投票记录
        """
        if not session_ids:
            return []
        statement = select(UserVote).where(UserVote.session_id.in_(session_ids))  # type: ignore
        return (await self.session.exec(statement)).all()

    async def record_vote(self, qo: RecordVoteQo, vote_session: VoteSession) -> VoteSession:
        """
        记录或更新用户的投票。
        """
        if not vote_session:
            raise ValueError(f"找不到与消息 ID {qo.message_id} 关联的投票会话。")

        existing_vote = next(
            (
                vote
                for vote in vote_session.userVotes
                if vote.user_id == qo.user_id
                and vote.option_type == qo.option_type
                and vote.choice_index == qo.choice_index
            ),
            None,
        )

        if existing_vote:
            existing_vote.choice = qo.choice
            self.session.add(existing_vote)
        else:
            if vote_session.id is None:
                raise ValueError("无法为没有 ID 的会话记录投票。")
            new_vote = UserVote(
                session_id=vote_session.id,
                user_id=qo.user_id,
                choice=qo.choice,
                option_type=qo.option_type,
                choice_index=qo.choice_index,
            )
            self.session.add(new_vote)
            vote_session.userVotes.append(new_vote)

        return vote_session

    async def delete_vote(
        self, user_id: int, option_type: int, choice_index: int, vote_session: VoteSession
    ) -> Optional[VoteSession]:
        """
        删除用户的投票。
        """
        if not vote_session:
            return None

        user_vote_to_delete = next(
            (
                vote
                for vote in vote_session.userVotes
                if vote.user_id == user_id
                and vote.option_type == option_type
                and vote.choice_index == choice_index
            ),
            None,
        )

        if user_vote_to_delete:
            await self.session.delete(user_vote_to_delete)
            vote_session.userVotes.remove(user_vote_to_delete)

        return vote_session

    async def delete_all_user_votes_in_thread(
        self, user_id: int, session_ids: Sequence[int]
    ) -> int:
        """
        删除一个用户在指定投票会话中的所有投票。
        """
        if not session_ids:
            return 0

        # 只撤销仍在进行中的选项上的投票。已结束异议必须保持不变。
        votes_statement = (
            select(UserVote)
            .join(
                VoteOption,
                and_(
                    UserVote.session_id == VoteOption.session_id,
                    UserVote.option_type == VoteOption.option_type,
                    UserVote.choice_index == VoteOption.choice_index,
                ),
            )
            .join(VoteSession, UserVote.session_id == VoteSession.id)
            .where(
                UserVote.user_id == user_id,
                UserVote.session_id.in_(session_ids),  # type: ignore
                VoteSession.status == 1,
                VoteOption.data_status == 1,
                VoteOption.voting_status == VoteOptionStatus.ACTIVE,
            )
        )
        votes_result = await self.session.exec(votes_statement)
        votes_to_delete = votes_result.all()

        if not votes_to_delete:
            return 0

        # 删除所有找到的投票
        for vote in votes_to_delete:
            await self.session.delete(vote)

        return len(votes_to_delete)

    async def get_voter_by_session_id(self, session_id: int) -> Sequence[UserVote]:
        """根据会话 ID 获取该会话下的所有投票记录。"""
        statement = select(UserVote).where(UserVote.session_id == session_id)
        result = await self.session.exec(statement)
        return result.all()

    async def get_vote_count_by_session_id(self, session_id: int) -> int:
        """
        获取特定投票会话的总票数
        """
        result = await self.session.exec(
            select(func.count(UserVote.id)).where(UserVote.session_id == session_id)  # type: ignore
        )
        count = result.one_or_none()
        return count if count is not None else 0
