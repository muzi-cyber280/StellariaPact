import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from sqlalchemy.exc import IntegrityError

from StellariaPact.cogs.Moderation.dto import ExecuteProposalResultDto
from StellariaPact.cogs.Moderation.thread_manager import ProposalThreadManager
from StellariaPact.dto import (
    ConfirmationSessionDto,
    ObjectionSelectionDto,
    ProposalDto,
)
from StellariaPact.dto.vote_session import OptionResult
from StellariaPact.models import Announcement, Proposal
from StellariaPact.models.ConfirmationSession import ConfirmationSession
from StellariaPact.qo.confirmation_session import CreateConfirmationSessionQo
from StellariaPact.repository.VoteSessionRepository import VoteSessionRepository
from StellariaPact.share import DiscordUtils, StellariaPactBot, UnitOfWork
from StellariaPact.share.enums import ConfirmationStatus, ObjectionResolutionType, ProposalStatus

logger = logging.getLogger(__name__)


class ModerationLogic:
    """
    处理议事管理相关的业务流程。
    这一层负责编排 Service、分派事件、处理条件逻辑，
    并将最终结果返回给调用方。
    """

    def __init__(self, bot: StellariaPactBot):
        self.bot = bot
        self.thread_manager = ProposalThreadManager(bot.config)

    async def handle_execute_proposal(
        self,
        channel_id: int,
        guild_id: int,
        user_id: int,
        user_role_ids: set[int],
    ) -> Optional[ExecuteProposalResultDto]:
        """
        处理“进入执行”命令的业务流程。
        """
        return await self._initiate_proposal_confirmation(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=user_id,
            user_role_ids=user_role_ids,
            expected_status=[ProposalStatus.DISCUSSION],
            context="proposal_execution",
            error_message="提案当前状态不是“讨论中”，无法执行此操作。",
            integrity_error_message="操作失败：此提案的确认流程刚刚已被另一位管理员发起。",
            check_24h=True,
        )

    async def handle_complete_proposal(
        self,
        channel_id: int,
        guild_id: int,
        user_id: int,
        user_role_ids: set[int],
    ) -> Optional[ExecuteProposalResultDto]:
        """
        处理“完成提案”命令的业务流程。
        """
        return await self._initiate_proposal_confirmation(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=user_id,
            user_role_ids=user_role_ids,
            expected_status=[ProposalStatus.DISCUSSION, ProposalStatus.EXECUTING],
            context="proposal_completion",
            error_message="提案当前状态不是“讨论中”或“执行中”，无法完成。",
            integrity_error_message="操作失败：此提案的完成流程刚刚已被另一位管理员发起。",
            check_24h=True,
        )

    async def handle_abandon_proposal(
        self,
        channel_id: int,
        guild_id: int,
        user_id: int,
        user_role_ids: set[int],
        reason: str,
    ) -> Optional[ExecuteProposalResultDto]:
        """
        处理“废弃提案”命令的业务流程。
        允许废弃 [讨论中/冻结中/执行中/异议中] 状态的帖子。
        """
        return await self._initiate_proposal_confirmation(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=user_id,
            user_role_ids=user_role_ids,
            expected_status=[
                ProposalStatus.DISCUSSION,
                ProposalStatus.FROZEN,
                ProposalStatus.EXECUTING,
                ProposalStatus.UNDER_OBJECTION
            ],
            context="proposal_abandonment",
            error_message="提案当前状态不是“讨论中”、“冻结中”、“执行中”或“异议中”，无法废弃。",
            integrity_error_message="操作失败：此提案的废弃流程刚刚已被另一位管理员发起。",
            reason=reason,
            check_24h=True,
        )

    async def handle_rediscuss_proposal(
        self,
        channel_id: int,
        guild_id: int,
        user_id: int,
        user_role_ids: set[int],
        resolution_type: int = ObjectionResolutionType.NORMAL,
        description: str | None = None,
        request_consent: bool = False,
    ) -> Optional[ExecuteProposalResultDto]:
        """处理"重新讨论"命令的业务流程。"""
        resolution_type = ObjectionResolutionType(resolution_type)

        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_thread_id(channel_id)
            if not proposal:
                raise ValueError("未找到关连的提案。")
            current_status = ProposalStatus(proposal.status)
            # 只有管理员显式要求征询时，才统计多数票异议并请发起人确认
            majority_objections = (
                await self._get_majority_objections(
                    uow,
                    channel_id,
                    check_minimum_age=(
                        current_status == ProposalStatus.UNDER_OBJECTION
                        and resolution_type == ObjectionResolutionType.NORMAL
                    ),
                )
                if request_consent
                else []
            )

        payload: dict = {"resolution_type": int(resolution_type)}
        if majority_objections:
            if any(not option.creator_id for option in majority_objections):
                raise ValueError("有赞成票居多的异议缺少发起人记录，无法发起重新讨论确认。")
            payload.update(
                proposal_status=int(current_status),
                objection_consents={
                    str(option.option_id): option.model_dump(
                        include={"creator_id", "choice_text"}
                    )
                    for option in majority_objections
                },
            )

        # 发起通用确认流程
        all_statuses = [
            ProposalStatus.DISCUSSION,
            ProposalStatus.EXECUTING,
            ProposalStatus.FROZEN,
            ProposalStatus.ABANDONED,
            ProposalStatus.REJECTED,
            ProposalStatus.FINISHED,
            ProposalStatus.UNDER_OBJECTION,
        ]
        return await self._initiate_proposal_confirmation(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=user_id,
            user_role_ids=user_role_ids,
            expected_status=[current_status] if majority_objections else all_statuses,
            context="proposal_rediscuss",
            error_message="提案当前状态异常，无法重新讨论。",
            integrity_error_message="操作失败：此提案的确认流程刚刚已被另一位管理员发起。",
            reason=description,
            payload=payload,
        )

    async def _get_majority_objections(
        self,
        uow: UnitOfWork,
        thread_id: int,
        *,
        check_minimum_age: bool,
        option_ids: set[int] | None = None,
    ) -> list[OptionResult]:
        """统计进行中的异议，返回赞成票严格多于反对票的选项。"""
        sessions = await uow.vote_session.get_all_sessions_in_thread_with_details(thread_id)
        session_ids = [session.id for session in sessions if session.id is not None]
        options = await uow.vote_option.get_active_options_by_session_ids(session_ids, 1)
        votes = Counter(
            (session.id, vote.choice_index, vote.choice)
            for session in sessions
            for vote in session.userVotes
            if vote.option_type == 1
        )
        now = datetime.now(timezone.utc)
        majority_objections = []
        for option in options:
            if option_ids is not None and option.id not in option_ids:
                continue
            if check_minimum_age and now - option.created_at < timedelta(hours=1):
                raise ValueError(f"无法操作：异议「{option.choice_text}」发布未满 1 小时。")

            approve_votes = votes[option.session_id, option.choice_index, 1]
            reject_votes = votes[option.session_id, option.choice_index, 0]
            if approve_votes > reject_votes:
                majority_objections.append(
                    OptionResult(
                        option_id=option.id,
                        creator_id=option.creator_id,
                        choice_index=option.choice_index,
                        choice_text=option.choice_text,
                        approve_votes=approve_votes,
                        reject_votes=reject_votes,
                        total_votes=approve_votes + reject_votes,
                    )
                )
        return majority_objections

    async def get_latest_active_objections(
        self, thread_id: int
    ) -> list[ObjectionSelectionDto]:
        """返回提案帖中最新的 25 条进行中异议。"""
        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_thread_id(thread_id)
            if not proposal:
                raise ValueError("未找到关连的提案。")
            if proposal.status != ProposalStatus.UNDER_OBJECTION:
                raise ValueError("提案当前不是“异议中”，无法移除异议。")
            options = await uow.vote_option.get_latest_active_objections_in_thread(
                thread_id, limit=25
            )
            return [
                ObjectionSelectionDto(
                    id=option.id,  # type: ignore[arg-type]
                    choice_index=option.choice_index,
                    choice_text=option.choice_text,
                    created_at=option.created_at,
                )
                for option in options
                if option.id is not None
            ]

    async def handle_remove_objections(
        self,
        *,
        channel_id: int,
        guild_id: int,
        user_id: int,
        user_role_ids: set[int],
        option_ids: list[int],
        resolution_type: int,
        description: str | None,
    ) -> Optional[ExecuteProposalResultDto]:
        """校验选中异议并发起提案组双重确认。"""
        resolution_type = ObjectionResolutionType(resolution_type)
        unique_option_ids = list(dict.fromkeys(option_ids))
        if not unique_option_ids:
            raise ValueError("请至少选择一条要移除的异议。")

        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_thread_id(channel_id)
            if not proposal:
                raise ValueError("未找到关连的提案。")
            if proposal.status != ProposalStatus.UNDER_OBJECTION:
                raise ValueError("提案当前不是“异议中”，无法移除异议。")
            options = list(
                await uow.vote_option.get_active_objections_by_ids_in_thread(
                    channel_id, unique_option_ids
                )
            )
            # 一次取回帖内会话及投票，供确认面板展示每条异议的票数
            sessions = await uow.vote_session.get_all_sessions_in_thread_with_details(channel_id)
            tallies = Counter(
                (session.id, vote.choice_index, vote.choice)
                for session in sessions
                for vote in session.userVotes
                if vote.option_type == 1
            )
            objection_snapshots = [
                {
                    "id": option.id,
                    "text": option.choice_text,
                    "approve": tallies[option.session_id, option.choice_index, 1],
                    "reject": tallies[option.session_id, option.choice_index, 0],
                    "created_at": option.created_at.isoformat(),
                }
                for option in options
                if option.id is not None
            ]

        if len(options) != len(unique_option_ids):
            raise ValueError("部分所选异议已结束或不属于当前提案，请重新打开菜单选择。")

        return await self._initiate_proposal_confirmation(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=user_id,
            user_role_ids=user_role_ids,
            expected_status=[ProposalStatus.UNDER_OBJECTION],
            context="proposal_objection_removal",
            error_message="提案当前不是“异议中”，无法移除异议。",
            integrity_error_message="操作失败：此提案的异议移除流程已被另一位管理员发起。",
            reason=description,
            payload={
                "resolution_type": int(resolution_type),
                "objections": objection_snapshots,
            },
        )

    async def _initiate_proposal_confirmation(
        self,
        channel_id: int,
        guild_id: int,
        user_id: int,
        user_role_ids: set[int],
        expected_status: list[ProposalStatus],
        context: str,
        error_message: str,
        integrity_error_message: str,
        reason: str | None = None,
        check_24h: bool = False,
        payload: dict | None = None,
    ) -> Optional[ExecuteProposalResultDto]:
        """
        发起提案确认流程的通用私有方法。
        """
        session_dto: ConfirmationSessionDto | None = None
        objection_consents = (payload or {}).get("objection_consents")

        try:
            async with UnitOfWork(self.bot.db_handler) as uow:
                proposal = await uow.proposal.get_proposal_by_thread_id(channel_id)
                if not proposal:
                    raise ValueError("未找到关连的提案。")

                # 如果要求判断提案生命周期，校验提案创建是否已超过24小时
                if check_24h:
                    now = datetime.now(timezone.utc)
                    if now - proposal.created_at < timedelta(hours=24):
                        raise ValueError("提案讨论时间不足 24 小时，暂无法发起此操作。")

                # 帖子状态验证
                if proposal.status not in expected_status:
                    raise ValueError(error_message)

                assert proposal.id is not None

                config_roles = self.bot.config.get("roles", {})
                initiator_role_keys = [
                    key
                    for key, val in config_roles.items()
                    if val and int(val) in user_role_ids
                ]

                create_session_qo = CreateConfirmationSessionQo(
                    context=context,
                    target_id=proposal.id,
                    message_id=None,
                    required_roles=(
                        list(objection_consents) if objection_consents else
                        ["councilModerator", "executionAuditor"]
                    ),
                    initiator_id=user_id,
                    initiator_role_keys=[] if objection_consents else initiator_role_keys,
                    reason=reason,
                    payload=payload,
                )
                session = await uow.confirmation_session.create_confirmation_session(
                    create_session_qo
                )
                session_dto = ConfirmationSessionDto.model_validate(session)

                roles_config = self.bot.config.get("roles", {})
                role_display_names = {}
                if not objection_consents:
                    for role_key in session_dto.required_roles:
                        role_id = roles_config.get(role_key)
                        role_display_names[role_key] = str(role_id) if role_id else role_key

                await uow.commit()

        except IntegrityError:
            raise ValueError(integrity_error_message)

        if not session_dto:
            return None

        return ExecuteProposalResultDto(
            session_dto=session_dto,
            role_display_names=role_display_names,
            channel_id=channel_id,
            guild_id=guild_id,
        )

    async def update_session_message_id(self, session_id: int, message_id: int):
        """
        在一个独立的事务中更新确认会话的消息ID。
        """
        async with UnitOfWork(self.bot.db_handler) as uow:
            await uow.confirmation_session.update_confirmation_session_message_id(
                session_id, message_id
            )
            await uow.commit()

    async def register_rediscuss_panels(
        self, session_id: int, message_ids: dict[str, int] | None
    ) -> None:
        """全部确认面板发布后开放答复，发布失败时结束请求。"""
        async with UnitOfWork(self.bot.db_handler) as uow:
            session = await uow.confirmation_session.lock_pending_rediscuss_session(session_id)
            if not session:
                raise ValueError("此重新讨论请求已结束。")

            if message_ids is None:
                session.status = ConfirmationStatus.CANCELED
                return

            payload = session.payload or {}
            if set(message_ids) != set(payload.get("objection_consents", {})):
                raise ValueError("重新讨论确认面板未全部发布。")
            session.payload = {**payload, "message_ids": message_ids}

    async def answer_rediscuss_objection(
        self,
        *,
        session_id: int,
        option_key: str,
        message_id: int,
        user_id: int,
        agreed: bool,
    ) -> ConfirmationSessionDto:
        """记录异议发起人的答复，并在最后一个发起人同意时恢复讨论。"""
        affected_messages: list[int] = []
        async with UnitOfWork(self.bot.db_handler) as uow:
            session = await uow.confirmation_session.lock_pending_rediscuss_session(session_id)
            if not session:
                raise ValueError("此重新讨论请求已结束。")

            payload = session.payload or {}
            objection = payload.get("objection_consents", {}).get(option_key)
            if not objection or objection["creator_id"] != user_id:
                raise ValueError("只有这条异议的发起人可以答复。")
            if payload.get("message_ids", {}).get(option_key) != message_id:
                raise ValueError("确认面板正在发布，请稍后重试。")
            if option_key in session.confirmed_parties:
                raise ValueError("你已同意这条异议的重新讨论请求。")

            if not agreed:
                session.payload = {**payload, "declined_option": option_key}
                await uow.confirmation_session.cancel_confirmation_session(session, user_id)
            else:
                await uow.confirmation_session.add_confirmation(session, option_key, user_id)
                if session.status == ConfirmationStatus.COMPLETED:
                    affected_messages = await self.finalize_rediscuss(uow, session)

            result = ConfirmationSessionDto.model_validate(session)

        await self.refresh_objection_vote_panels(affected_messages)
        return result

    async def finalize_rediscuss(
        self, uow: UnitOfWork, session: ConfirmationSession
    ) -> list[int]:
        """在确认事务中复查异议，并同步结案和提案状态。"""
        payload = session.payload or {}
        proposal = await uow.proposal.get_proposal_by_id(session.target_id)
        try:
            if not proposal or proposal.status != payload.get("proposal_status", proposal.status):
                raise ValueError("提案状态已变化。")

            resolution_type = payload.get("resolution_type", ObjectionResolutionType.NORMAL)
            # 只有显式征询过发起人时才复核答复，默认路径直接以提案组确认结果为准
            if payload.get("objection_consents"):
                majority = await self._get_majority_objections(
                    uow,
                    proposal.discussion_thread_id,
                    check_minimum_age=(
                        proposal.status == ProposalStatus.UNDER_OBJECTION
                        and resolution_type == ObjectionResolutionType.NORMAL
                    ),
                )
                author_consents = session.confirmed_parties
                if any(
                    not option.creator_id
                    or author_consents.get(str(option.option_id)) != option.creator_id
                    for option in majority
                ):
                    raise ValueError("赞成票居多的异议需要发起人确认。")
        except ValueError:
            session.status = ConfirmationStatus.CANCELED
            session.payload = {**payload, "rediscuss_stale": True}
            return []

        affected_messages = await self._close_proposal_objections(
            uow, proposal, resolution_type, session.reason
        )
        proposal.status = ProposalStatus.DISCUSSION
        session.payload = {**payload, "rediscuss_applied": True}
        return affected_messages

    async def handle_announcement_finished(self, announcement: Announcement):
        """
        处理公示结束事件的业务逻辑。
        """
        logger.debug(
            f"接收到公示结束事件，帖子ID: {announcement.discussion_thread_id}, "
            f"公示标题: {announcement.title}"
        )
        try:
            async with UnitOfWork(self.bot.db_handler) as uow:
                await uow.proposal.update_proposal_status_by_thread_id(
                    thread_id=announcement.discussion_thread_id,
                    status=ProposalStatus.EXECUTING,
                )
                await uow.commit()
        except Exception as e:
            logger.error(
                f"处理公示结束事件时发生错误 (帖子ID: {announcement.discussion_thread_id}): {e}",
                exc_info=True,
            )

    # async def process_new_discussion_thread(self, thread: discord.Thread) -> None:
    #     """
    #     [预计废弃] 处理一个新发现的、未被记录的讨论区帖子<br>
    #     该方法会先判断帖子是提案还是异议，然后执行相应的处理
    #     """
    #     # 检查帖子是否由 Bot 自己创建
    #     # 如果是 Bot 创建的，说明是 Intake 模块流程自动生成的，数据库中已有记录，无需重复处理
    #     if self.bot.user and thread.owner_id == self.bot.user.id:
    #         logger.info(
    #             f"帖子 {thread.id} 由 Bot 创建 (Intake 流程)，跳过自动发现。"
    #         )
    #         return

    #     try:
    #         async with UnitOfWork(self.bot.db_handler) as uow:

    #             # 检查它是否已经是一个已知的提案帖
    #             proposal = await uow.proposal.get_proposal_by_thread_id(thread.id)
    #             if proposal:
    #                 logger.debug(f"提案 (帖子 ID: {thread.id}) 已存在，跳过处理")
    #                 return

    #         # 如果以上都不是，则认定为新提案，执行创建流程
    #         logger.info(f"发现新的提案帖: {thread.name} ({thread.id})。正在处理...")

    #         # 获取首楼内容和提案人信息
    #         raw_content = await StringUtils.extract_starter_content(thread)
    #         if not raw_content:
    #             logger.warning(f"无法获取帖子 {thread.id} 的首楼内容，中止提案创建。")
    #             return

    #         proposer_id = StringUtils.extract_proposer_id_from_content(raw_content)
    #         if not proposer_id:
    #             proposer_id = thread.owner_id

    #         clean_content = StringUtils.clean_proposal_content(raw_content)
    #         clean_title = StringUtils.clean_title(thread.name)

    #         # 在数据库中创建提案
    #         proposal_dto = None
    #         async with UnitOfWork(self.bot.db_handler) as uow:
    #             proposal = await uow.proposal.create_proposal(
    #                 thread.id, proposer_id, clean_title, clean_content
    #             )
    #             if proposal:
    #                 proposal_dto = ProposalDto.model_validate(proposal)
    #             await uow.commit()

    #         # 如果创建了 *新* 的提案，则更新UI并派发事件
    #         if proposal_dto:
    #             logger.info(f"已处理新提案 '{clean_title}' (帖子 ID: {thread.id})。")
    #             # 更新帖子外观（标签、标题前缀）
    #             thread_manager = ProposalThreadManager(self.bot.config)
    #             await thread_manager.update_status(thread, "discussion")
    #             # 派发事件，让 Voting cog 创建投票面板
    #             self.bot.dispatch(
    #                 "vote_session_created",
    #                 proposal_dto=proposal_dto,
    #                 options=[],
    #                 duration_hours=VoteDuration.PROPOSAL_DEFAULT,
    #                 anonymous=True,
    #                 realtime=True,
    #                 notify=True,
    #                 create_in_voting_channel=True,
    #                 notify_creation_role=True,
    #                 thread=thread,
    #             )

    #     except Exception as e:
    #         logger.error(
    #             f"处理新讨论帖 {thread.id} 时发生错误: {e}",
    #             exc_info=True,
    #         )

    async def mark_proposal_under_objection(self, thread_id: int) -> None:
        """
        将提案标记为“异议中”，并更新帖子外观
        """
        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_thread_id(thread_id)
            if not proposal:
                logger.warning(f"未找到与帖子 {thread_id} 关联的提案，跳过状态更新。")
                return

            if proposal.status == ProposalStatus.UNDER_OBJECTION:
                logger.debug(f"提案帖子 {thread_id} 已是异议中，跳过重复更新。")
                return

            proposal.status = ProposalStatus.UNDER_OBJECTION
            uow.session.add(proposal)
            await uow.commit()

        try:
            thread = await DiscordUtils.fetch_thread(self.bot, thread_id)
            if not isinstance(thread, discord.Thread):
                logger.warning(f"频道 {thread_id} 不是帖子类型，跳过外观同步。")
                return
            await self.thread_manager.update_status(thread, "under_objection")
        except Exception as e:
            logger.error(
                f"提案帖子 {thread_id} 状态已入库，但更新 Discord UI 失败: {e}",
                exc_info=True,
            )
            return

        logger.info(f"提案帖子 {thread_id} 已更新为异议中。")

    async def execute_self_abandon_proposal(
        self,
        channel_id: int,
        user_id: int,
        reason: str
    ) -> None:
        """
        执行“自助废弃”业务逻辑。
        由提案人直接触发，无需双重确认。
        """
        proposal_id = None

        # 校验并获取需要的信息
        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_thread_id(channel_id)
            if not proposal:
                raise ValueError("未找到关连的提案。")

            valid_statuses = [
                ProposalStatus.DISCUSSION,
                ProposalStatus.FROZEN,
                ProposalStatus.EXECUTING,
                ProposalStatus.UNDER_OBJECTION
            ]
            if proposal.status not in valid_statuses:
                raise ValueError("提案当前状态不允许废弃。")

            if proposal.proposer_id != user_id:
                raise ValueError("抱歉，只有此提案的发起人才能使用自助废弃功能。")

            proposal_id = proposal.id

        if not proposal_id:
            return

        # 调用状态变更逻辑，更新数据库，并触发事件
        proposal_dto = await self.proposal_status_change(proposal_id, ProposalStatus.ABANDONED)

        if not proposal_dto:
            raise ValueError("更新提案状态失败。")

        # 更新 Discord 帖子外观 (由 thread_manager 执行)
        try:
            thread = await DiscordUtils.fetch_thread(self.bot, channel_id)
            if isinstance(thread, discord.Thread):
                await self.thread_manager.update_status(thread, "abandoned")
        except Exception as e:
            logger.error(f"自助废弃: 更新帖子 {channel_id} 状态时发生错误: {e}", exc_info=True)

    async def clear_proposal_objection_status(self, thread_id: int) -> None:
        """
        （当异议被清空时）将提案标记为"讨论中"，并更新帖子外观
        """
        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_thread_id(thread_id)
            if not proposal:
                logger.warning(f"未找到与帖子 {thread_id} 关联的提案，跳过状态更新。")
                return

            if proposal.status != ProposalStatus.UNDER_OBJECTION:
                logger.debug(f"提案帖子 {thread_id} 当前不是异议中状态，无需恢复讨论中。")
                return

            proposal.status = ProposalStatus.DISCUSSION
            uow.session.add(proposal)
            await uow.commit()

        try:
            thread = await DiscordUtils.fetch_thread(self.bot, thread_id)
            if not isinstance(thread, discord.Thread):
                logger.warning(f"频道 {thread_id} 不是帖子类型，跳过外观同步。")
                return
            await self.thread_manager.update_status(thread, "discussion")
        except Exception as e:
            logger.error(
                f"提案帖子 {thread_id} 状态已入库，但更新 Discord UI 失败: {e}",
                exc_info=True,
            )
            return

        logger.info(f"提案帖子 {thread_id} 的异议已清空，已恢复为讨论中。")

    async def proposal_status_change(
        self,
        proposal_id: int,
        new_status: ProposalStatus,
        resolution_type: int = ObjectionResolutionType.NORMAL,
        resolution_description: str | None = None,
    ) -> ProposalDto | None:
        """
        通用方法：处理提案状态变更的确认事件。
        """
        session_message_ids_to_refresh: list[int] = []

        # 更新提案状态；必要时结束当前异议选项
        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_id(proposal_id)
            if not proposal:
                logger.warning(
                    f"无法找到ID为 {proposal_id} 的提案，无法更新状态为 {new_status.name}。"
                )
                return None

            # 当“异议中”的提案重新讨论时，只结束进行中的异议。
            needs_objection_closure = (
                proposal.status == ProposalStatus.UNDER_OBJECTION
                and new_status == ProposalStatus.DISCUSSION
            )

            if needs_objection_closure:
                session_message_ids_to_refresh = await self._close_proposal_objections(
                    uow, proposal, resolution_type, resolution_description
                )

            proposal.status = new_status
            result = ProposalDto.model_validate(proposal)
            uow.session.add(proposal)
            await uow.commit()

        await self.refresh_objection_vote_panels(session_message_ids_to_refresh)
        return result

    async def _close_proposal_objections(
        self,
        uow: UnitOfWork,
        proposal: Proposal,
        resolution_type: int,
        resolution_description: str | None,
    ) -> list[int]:
        """结束当前提案的异议选项并返回需要刷新的投票消息。"""
        sessions = await uow.vote_session.get_all_sessions_in_thread_with_details(
            proposal.discussion_thread_id
        )
        session_ids = [session.id for session in sessions if session.id is not None]
        closed_options = await uow.vote_option.close_active_options(
            session_ids,
            1,
            resolution_type=resolution_type,
            resolution_description=resolution_description,
        )
        affected_session_ids = {option.session_id for option in closed_options}
        return [
            session.context_message_id
            for session in sessions
            if session.id in affected_session_ids and session.context_message_id is not None
        ]

    async def execute_objection_removal(
        self,
        *,
        proposal_id: int,
        option_ids: list[int],
        resolution_type: int,
        resolution_description: str | None,
    ) -> tuple[ProposalDto | None, bool]:
        """关闭选中异议，并在异议清空时恢复提案讨论状态。"""
        session_message_ids_to_refresh: list[int] = []
        restored_discussion = False

        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_id(proposal_id)
            if not proposal:
                logger.warning("无法找到ID为 %s 的提案，无法移除异议。", proposal_id)
                return None, False

            sessions = await uow.vote_session.get_all_sessions_in_thread_with_details(
                proposal.discussion_thread_id
            )
            session_ids = [s.id for s in sessions if s.id is not None]
            closed_options = await uow.vote_option.close_active_objections_by_ids(
                session_ids=session_ids,
                option_ids=option_ids,
                resolution_type=resolution_type,
                resolution_description=resolution_description,
            )
            affected_session_ids = {option.session_id for option in closed_options}
            session_message_ids_to_refresh = [
                s.context_message_id
                for s in sessions
                if s.id in affected_session_ids and s.context_message_id is not None
            ]

            remaining_objections = await uow.vote_option.get_active_options_by_session_ids(
                session_ids, 1
            )
            if (
                not remaining_objections
                and proposal.status == ProposalStatus.UNDER_OBJECTION
            ):
                proposal.status = ProposalStatus.DISCUSSION
                restored_discussion = True

            uow.session.add(proposal)
            result = ProposalDto.model_validate(proposal)
            await uow.commit()

        await self.refresh_objection_vote_panels(session_message_ids_to_refresh)
        return result, restored_discussion

    async def refresh_objection_vote_panels(self, message_ids: list[int]) -> None:
        """刷新并派发指定投票面板的最新详情。"""
        for message_id in message_ids:
            try:
                async with UnitOfWork(self.bot.db_handler) as uow:
                    vote_session = await uow.vote_session.get_vote_session_with_details(
                        message_id
                    )
                    if not vote_session:
                        logger.warning(
                            f"找不到与消息 ID {message_id} 关联的投票会话，"
                            "跳过面板刷新。"
                        )
                        continue

                    vote_options = None
                    if vote_session.id:
                        vote_options = await uow.vote_option.get_vote_options(
                            vote_session.id
                        )

                    vote_details = VoteSessionRepository.get_vote_details_dto(
                        vote_session, vote_options
                    )

                self.bot.dispatch("vote_details_updated", vote_details)
            except Exception as e:
                logger.error(f"刷新投票面板失败 message_id={message_id}: {e}", exc_info=True)
