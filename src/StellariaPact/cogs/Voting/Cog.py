import asyncio
import logging
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands

from StellariaPact.cogs.Voting.views import VoteEmbedBuilder, VotingChannelView
from StellariaPact.cogs.Voting.VotingLogic import VotingLogic
from StellariaPact.dto import ProposalDto
from StellariaPact.share import (
    DiscordUtils,
    MissingRole,
    RoleGuard,
    StellariaPactBot,
    StringUtils,
    UnitOfWork,
    safeDefer,
)

logger = logging.getLogger(__name__)


class Voting(commands.Cog):
    """
    处理所有与投票相关的命令和交互。
    """

    vote_panel_group = app_commands.Group(
        name="投票",
        description="投票面板管理",
    )

    def __init__(self, bot: StellariaPactBot):
        self.bot = bot
        self.logic = VotingLogic(bot)

    @staticmethod
    def _parse_discord_message_link(message_link: str) -> tuple[int, int, int] | None:
        """从 Discord 消息链接中解析服务器、频道和消息 ID。"""
        normalized_link = message_link.strip()
        if normalized_link.startswith("<") and normalized_link.endswith(">"):
            normalized_link = normalized_link[1:-1]

        parsed = urlparse(normalized_link)
        allowed_hosts = {
            "discord.com",
            "www.discord.com",
            "ptb.discord.com",
            "canary.discord.com",
            "discordapp.com",
            "www.discordapp.com",
        }
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in allowed_hosts:
            return None

        path_parts = parsed.path.strip("/").split("/")
        if (
            len(path_parts) != 4
            or path_parts[0] != "channels"
            or not all(part.isdecimal() for part in path_parts[1:])
        ):
            return None

        guild_id, channel_id, message_id = map(int, path_parts[1:])
        return guild_id, channel_id, message_id

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        """
        投票 Cog 的局部错误处理器
        """
        original_error = getattr(error, "original", error)

        if isinstance(original_error, MissingRole):
            if not interaction.response.is_done():
                await self.bot.api_scheduler.submit(
                    coro=interaction.response.send_message(str(original_error), ephemeral=True),
                    priority=1,
                )
            else:
                await self.bot.api_scheduler.submit(
                    coro=interaction.followup.send(str(original_error), ephemeral=True),
                    priority=1,
                )
        else:
            logger.error(f"在 Voting Cog 中发生未处理的错误: {error}", exc_info=True)
            if not interaction.response.is_done():
                await self.bot.api_scheduler.submit(
                    coro=interaction.response.send_message(
                        "发生了一个未知错误，请联系技术员", ephemeral=True
                    ),
                    priority=1,
                )
            else:
                await self.bot.api_scheduler.submit(
                    coro=interaction.followup.send(
                        "发生了一个未知错误，请联系技术员", ephemeral=True
                    ),
                    priority=1,
                )

    @app_commands.command(
        name="创建新提案投票",
        description="为当前讨论帖创建一个新的提案投票",
    )
    @app_commands.rename(
        option_1="选项1",
        option_2="选项2",
        option_3="选项3",
        option_4="选项4",
        option_5="选项5",
        option_6="选项6",
        duration_hours="持续时间",
        description="详细描述",
        anonymous="匿名投票",
        realtime="实时显示",
        notify="结束通知",
        max_choices_per_user="每人最多选项数",
        ui_style="面板样式",
    )
    @app_commands.describe(
        option_1="投票选项1（必填）",
        option_2="投票选项2（选填）",
        option_3="投票选项3（选填）",
        option_4="投票选项4（选填）",
        option_5="投票选项5（选填）",
        option_6="投票选项6（选填）",
        duration_hours="投票持续时间（小时），默认72小时",
        description="对整个投票的详细说明（选填）",
        anonymous="是否匿名投票，默认是",
        realtime="是否实时公开票数，默认否；投票结束后公开结果",
        notify="结束时是否通知提案组，默认是",
        max_choices_per_user="单个用户最多可支持的选项数量，默认为1",
        ui_style="投票面板样式, 默认简洁样式",
    )
    @app_commands.choices(
        ui_style=[
            app_commands.Choice(name="1 - 标准样式", value=1),
            app_commands.Choice(name="2 - 简洁样式", value=2),
        ],
    )
    @app_commands.guild_only()
    @RoleGuard.requireRoles("stewards", "councilModerator", "executionAuditor")
    async def create_new_proposal_vote(
        self,
        interaction: discord.Interaction,
        option_1: str,
        option_2: str | None = None,
        option_3: str | None = None,
        option_4: str | None = None,
        option_5: str | None = None,
        option_6: str | None = None,
        duration_hours: int = 72,
        description: str | None = None,
        anonymous: bool = True,
        realtime: bool = False,
        notify: bool = True,
        max_choices_per_user: int = 1,
        ui_style: app_commands.Choice[int] | None = None,
    ):
        """
        创建一个新的提案投票会话。
        在已有投票的情况下也可创建新的投票会话，旧投票不受影响。
        """
        await safeDefer(interaction, ephemeral=True)

        # 检查是否在讨论帖内
        if not isinstance(interaction.channel, discord.Thread):
            await self.bot.api_scheduler.submit(
                interaction.followup.send("此命令只能在讨论帖内使用。"), priority=1
            )
            return

        # --- 处理并验证选项 ---
        raw_options = [option_1, option_2, option_3, option_4, option_5, option_6]
        valid_options = [opt.strip() for opt in raw_options if opt and opt.strip()]

        if not valid_options:
            await self.bot.api_scheduler.submit(
                interaction.followup.send(
                    "❌ 创建失败：必须至少提供一个有效的投票选项（不能全为空格）。"
                ),
                priority=1,
            )
            return

        thread = interaction.channel

        # 确保提案记录存在
        proposal = await self._ensure_proposal_exists(thread)
        if not proposal:
            await self.bot.api_scheduler.submit(
                interaction.followup.send(
                    "无法找到或创建关联的提案记录，请确保帖子在正确的讨论频道内。"
                ),
                priority=1,
            )
            return

        # 处理默认值
        duration = duration_hours
        style = ui_style.value if ui_style else 2

        # 参数校验
        if max_choices_per_user < 1:
            await self.bot.api_scheduler.submit(
                interaction.followup.send("每人最多可支持的选项数量必须大于等于1。"),
                priority=1,
            )
            return

        if style not in (1, 2):
            await self.bot.api_scheduler.submit(
                interaction.followup.send("UI样式必须是1（标准）或2（简洁）。"),
                priority=1,
            )
            return

        try:
            # 派发创建新投票事件，传入收集到的有效选项列表
            self.bot.dispatch(
                "vote_session_created",
                proposal_dto=proposal,
                options=valid_options,
                duration_hours=duration,
                anonymous=anonymous,
                realtime=realtime,
                notify=notify,
                create_in_voting_channel=True,
                notify_creation_role=True,
                thread=thread,
                description=description,
                max_choices_per_user=max_choices_per_user,
                ui_style=style,
                creator=interaction.user,
            )

            # 发送确认消息
            style_text = "标准样式" if style == 1 else "简洁样式"

            max_choices_text = (
                str(max_choices_per_user)
                if max_choices_per_user < 999999
                else "无限制"
            )
            confirm_msg = (
                f"✅ 已创建新的提案投票。\n"
                f"- 持续时间: {duration}小时\n"
                f"- 每人最多支持选项数: {max_choices_text}\n"
                f"- 面板样式: {style_text}"
            )

            await self.bot.api_scheduler.submit(
                interaction.followup.send(confirm_msg), priority=1
            )

        except Exception as e:
            logger.error(f"创建新提案投票时出错: {e}", exc_info=True)
            await self.bot.api_scheduler.submit(
                interaction.followup.send(f"创建投票时发生错误: {str(e)}"), priority=1
            )

    # -------------------------
    # 内部辅助方法
    # -------------------------

    @vote_panel_group.command(
        name="刷新面板",
        description="[提案组+管理组] 仅重绘进行中投票的面板",
    )
    @app_commands.guild_only()
    @RoleGuard.requireRoles("stewards", "councilModerator", "executionAuditor")
    async def refresh_vote_panels(self, interaction: discord.Interaction) -> None:
        """逐个重绘进行中投票的帖子面板、镜像与额外镜像。"""
        await safeDefer(interaction, ephemeral=True)
        async with UnitOfWork(self.bot.db_handler) as uow:
            sessions = await uow.vote_session.get_active_sessions()
            # 事务内取出消息 ID，避免提交后访问游离对象
            message_ids = sorted(
                {
                    session.context_message_id
                    for session in sessions
                    if session.context_message_id
                }
            )
        for message_id in message_ids:
            try:
                details = await self.logic.get_vote_details(message_id)
                self.bot.dispatch("vote_details_updated", details)
                # 分批派发，避免瞬时编辑过多消息触发限速
                await asyncio.sleep(0.5)
            except Exception:
                logger.exception("刷新投票面板失败 message_id=%s", message_id)
        await interaction.followup.send(
            f"已刷新 {len(message_ids)} 个进行中的投票面板（已结束的不处理）。", ephemeral=True
        )

    async def _ensure_proposal_exists(self, thread: discord.Thread) -> "ProposalDto | None":
        """
        确保指定帖子关联的提案记录存在，若不存在则尝试自动创建。
        返回 ProposalDto 或 None（如果创建失败）。
        """
        async with UnitOfWork(self.bot.db_handler) as uow:
            proposal = await uow.proposal.get_proposal_by_thread_id(thread.id)
            if proposal:
                return ProposalDto.model_validate(proposal)

            # 检查是否在讨论频道内
            discussion_channel_id_str = self.bot.config.get("channels", {}).get("discussion")
            try:
                discussion_channel_id = (
                    int(discussion_channel_id_str)
                    if discussion_channel_id_str
                    else None
                )
            except ValueError:
                discussion_channel_id = None

            if not discussion_channel_id or thread.parent_id != discussion_channel_id:
                return None

            logger.info(f"帖子 {thread.id} 缺失 Proposal，开始尝试自动补全...")

            # 尝试获取 Intake 记录
            intake = await uow.intake.get_intake_by_discussion_thread_id(thread.id)
            if intake:
                content = (
                    f"**提案原因:**\n{intake.reason}\n\n"
                    f"**议案动议:**\n{intake.motion}\n\n"
                    f"**执行方案:**\n{intake.implementation}\n\n"
                    f"**执行人:**\n{intake.executor}"
                )
                proposal = await uow.proposal.create_proposal(
                    thread_id=thread.id,
                    proposer_id=intake.author_id,
                    title=intake.title,
                    content=content,
                    is_special=intake.is_special,
                )
                logger.info(f"根据 Intake (ID: {intake.id}) 为帖子 {thread.id} 补全了 Proposal。")
            else:
                # 回退方案：通过首楼内容解析
                starter_content = await StringUtils.extract_starter_content(thread)
                if not starter_content:
                    return None

                proposer_id = StringUtils.extract_proposer_id_from_content(starter_content)
                if not proposer_id:
                    proposer_id = thread.owner_id

                if proposer_id is None:
                    return None

                clean_title = StringUtils.clean_title(thread.name)
                clean_content = StringUtils.clean_proposal_content(starter_content)

                proposal = await uow.proposal.create_proposal(
                    thread_id=thread.id,
                    proposer_id=proposer_id,
                    title=clean_title,
                    content=clean_content
                )
                logger.info(f"根据首楼解析为帖子 {thread.id} 补全了 Proposal。")

            if proposal:
                proposal_dto = ProposalDto.model_validate(proposal)
                await uow.commit()
                return proposal_dto
            return None

    @app_commands.command(
        name="复制该投票的镜像",
        description="通过投票消息链接将投票镜像复制到当前频道",
    )
    @app_commands.rename(vote_link="目标投票链接")
    @app_commands.describe(vote_link="目标投票、主镜像或额外镜像的消息链接")
    @app_commands.guild_only()
    @RoleGuard.requireRoles("stewards", "councilModerator", "executionAuditor")
    async def copy_vote_mirror(
        self, interaction: discord.Interaction, vote_link: str
    ) -> None:
        """通过消息链接将指定投票的镜像复制到当前频道或帖子中。"""
        await safeDefer(interaction, ephemeral=True)

        if not interaction.guild_id or not interaction.channel_id:
            await self.bot.api_scheduler.submit(
                interaction.followup.send("此命令只能在服务器频道内使用。"), priority=1
            )
            return

        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            await self.bot.api_scheduler.submit(
                interaction.followup.send("此命令只能在文本频道或帖子内使用。"), priority=1
            )
            return

        target = self._parse_discord_message_link(vote_link)
        if target is None:
            await self.bot.api_scheduler.submit(
                interaction.followup.send(
                    "投票链接格式无效，请右键目标投票消息并选择“复制消息链接”。"
                ),
                priority=1,
            )
            return

        source_guild_id, _, message_id = target
        if source_guild_id != interaction.guild_id:
            await self.bot.api_scheduler.submit(
                interaction.followup.send("目标投票必须来自当前服务器。"), priority=1
            )
            return

        # 获取 DTO
        vote_details = await self.logic.get_vote_details_by_any_message_id(message_id)

        if not vote_details or not vote_details.context_message_id:
            await self.bot.api_scheduler.submit(
                interaction.followup.send("找不到该消息对应的有效投票会话。"), priority=1
            )
            return

        #获取原始讨论帖名称作为 Embed 的标题
        thread = await DiscordUtils.fetch_thread(self.bot, vote_details.context_thread_id)
        topic = StringUtils.clean_title(thread.name) if thread else "投票面板"

        # 生成 Embed 和 镜像 View
        embeds = VoteEmbedBuilder.create_vote_panel_embed_v2(topic, vote_details)
        view = VotingChannelView(self.bot, vote_details=vote_details)

        # 在用户执行命令的当前频道中发送这条镜像消息
        channel = interaction.channel
        new_msg = await self.bot.api_scheduler.submit(
            channel.send(embeds=embeds, view=view),  # type: ignore
            priority=2,
        )

        # 记录新镜像到数据库
        await self.logic.add_mirror_record_by_context(
            context_message_id=vote_details.context_message_id,
            guild_id=interaction.guild_id,
            channel_id=interaction.channel_id,
            new_message_id=new_msg.id,
        )

        await self.bot.api_scheduler.submit(
            interaction.followup.send("✅ 投票镜像复制成功！该面板的数据与原贴同步更新。"),
            priority=1,
        )
