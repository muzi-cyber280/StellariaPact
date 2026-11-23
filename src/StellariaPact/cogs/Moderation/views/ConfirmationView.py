import logging

import discord

from StellariaPact.cogs.Moderation.ModerationLogic import ModerationLogic
from StellariaPact.cogs.Moderation.qo import BuildConfirmationEmbedQo
from StellariaPact.cogs.Moderation.views.ModerationEmbedBuilder import ModerationEmbedBuilder
from StellariaPact.dto import ConfirmationSessionDto
from StellariaPact.share import StellariaPactBot, UnitOfWork, safeDefer
from StellariaPact.share.auth import RoleGuard
from StellariaPact.share.enums import ConfirmationStatus

logger = logging.getLogger(__name__)


class ConfirmationView(discord.ui.View):
    def __init__(self, bot: StellariaPactBot, hide_cancel: bool = False):
        super().__init__(timeout=None)
        self.bot = bot
        self.hide_cancel = hide_cancel

        # 添加确认按钮
        confirm_btn = discord.ui.Button(
            label="确认", style=discord.ButtonStyle.green, custom_id="moderation_confirm"
        )
        confirm_btn.callback = self.confirm_callback
        self.add_item(confirm_btn)

        # 根据参数决定是否添加反对/取消按钮
        if not hide_cancel:
            cancel_btn = discord.ui.Button(
                label="反对", style=discord.ButtonStyle.red, custom_id="moderation_cancel"
            )
            cancel_btn.callback = self.cancel_callback
            self.add_item(cancel_btn)

    def _disable_all_buttons(self):
        """禁用当前实例中的所有按钮"""
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True

    async def confirm_callback(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member) or not self.bot.user:
            return await self.bot.api_scheduler.submit(
                interaction.response.send_message("无法验证您的身份。", ephemeral=True), 1
            )

        if not interaction.message:
            return await self.bot.api_scheduler.submit(
                interaction.response.send_message("无法找到原始消息。", ephemeral=True), 1
            )

        await safeDefer(interaction, ephemeral=True)

        updated_status: int = 0
        affected_messages: list[int] = []
        rediscuss_logic = None

        async with UnitOfWork(self.bot.db_handler) as uow:
            session = await uow.confirmation_session.get_confirmation_session_by_message_id(
                interaction.message.id
            )

            if not session:
                return await self.bot.api_scheduler.submit(
                    interaction.followup.send("未找到相关的确认会话。", ephemeral=True), 1
                )

            if session.status != ConfirmationStatus.PENDING:
                return await self.bot.api_scheduler.submit(
                    interaction.followup.send("此确认流程已结束。", ephemeral=True), 1
                )

            if interaction.user.id in session.confirmed_parties.values():
                return await self.bot.api_scheduler.submit(
                    interaction.followup.send("您已经确认过了，不能重复确认。", ephemeral=True),
                    1,
                )

            unconfirmed_roles = set(session.required_roles) - set(session.confirmed_parties.keys())
            role_to_confirm = next(
                (
                    role_key
                    for role_key in unconfirmed_roles
                    if RoleGuard.hasRoles(interaction, role_key)
                ),
                None,
            )

            if not role_to_confirm:
                return await self.bot.api_scheduler.submit(
                    interaction.followup.send("您没有权限执行此操作", ephemeral=True),
                    1,
                )

            updated_session = await uow.confirmation_session.add_confirmation(
                session, role_to_confirm, interaction.user.id
            )
            if (
                updated_session.context == "proposal_rediscuss"
                and updated_session.status == ConfirmationStatus.COMPLETED
            ):
                rediscuss_logic = ModerationLogic(self.bot)
                affected_messages = await rediscuss_logic.finalize_rediscuss(uow, updated_session)
            updated_status = updated_session.status

            # 准备 Embed QO
            role_display_names = {}
            if interaction.guild and hasattr(self.bot, "config"):
                roles_config = self.bot.config.get("roles", {})
                for role_key in updated_session.required_roles:
                    role_id = roles_config.get(role_key)
                    if role_id:
                        role = interaction.guild.get_role(int(role_id))
                        role_display_names[role_key] = role.name if role else role_key
                    else:
                        role_display_names[role_key] = role_key

            qo = BuildConfirmationEmbedQo(
                context=updated_session.context,
                status=updated_session.status,
                canceler_id=updated_session.canceler_id,
                confirmed_parties=updated_session.confirmed_parties or {},
                required_roles=updated_session.required_roles,
                role_display_names=role_display_names,
                reason=updated_session.reason,
                payload=updated_session.payload,
            )
            embed = ModerationEmbedBuilder.build_confirmation_embed(qo, self.bot.user)
            # 使用 DTO 替代 ORM 实例，避免事务外访问问题
            dto = ConfirmationSessionDto.model_validate(updated_session, from_attributes=True)

            await uow.commit()

        # --- 事务外执行API调用 ---
        updated_view = ConfirmationView(self.bot, hide_cancel=self.hide_cancel)

        if updated_status != ConfirmationStatus.PENDING:
            updated_view._disable_all_buttons()
        await self.bot.api_scheduler.submit(
            interaction.edit_original_response(embed=embed, view=updated_view), 1
        )
        if updated_status == ConfirmationStatus.COMPLETED:
            self.bot.dispatch("confirmation_completed", dto)
            if rediscuss_logic:
                await rediscuss_logic.refresh_objection_vote_panels(affected_messages)

    async def cancel_callback(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member) or not self.bot.user:
            return await self.bot.api_scheduler.submit(
                interaction.response.send_message("无法验证您的身份。", ephemeral=True), 1
            )

        if not interaction.message:
            return await self.bot.api_scheduler.submit(
                interaction.response.send_message("无法找到原始消息。", ephemeral=True), 1
            )

        await safeDefer(interaction, ephemeral=True)

        async with UnitOfWork(self.bot.db_handler) as uow:
            session = await uow.confirmation_session.get_confirmation_session_by_message_id(
                interaction.message.id
            )

            if not session:
                return await self.bot.api_scheduler.submit(
                    interaction.followup.send("未找到相关的确认会话。", ephemeral=True), 1
                )

            # 检查用户是否有权取消
            if not RoleGuard.hasRoles(interaction, *session.required_roles):
                return await self.bot.api_scheduler.submit(
                    interaction.followup.send("您没有权限取消此操作。", ephemeral=True), 1
                )

            updated_session = await uow.confirmation_session.cancel_confirmation_session(
                session, interaction.user.id
            )

            # 准备角色显示名称的映射
            role_display_names = {}
            if interaction.guild and hasattr(self.bot, "config"):
                roles_config = self.bot.config.get("roles", {})
                for role_key in updated_session.required_roles:
                    role_id = roles_config.get(role_key)
                    if role_id:
                        role = interaction.guild.get_role(int(role_id))
                        role_display_names[role_key] = role.name if role else role_key
                    else:
                        role_display_names[role_key] = role_key

            qo = BuildConfirmationEmbedQo(
                context=updated_session.context,
                status=updated_session.status,
                canceler_id=updated_session.canceler_id,
                confirmed_parties=updated_session.confirmed_parties or {},
                required_roles=updated_session.required_roles,
                role_display_names=role_display_names,
                reason=updated_session.reason,
                payload=updated_session.payload,
            )

            if not self.bot.user:
                return await self.bot.api_scheduler.submit(
                    interaction.followup.send("机器人尚未准备好，无法构建消息。", ephemeral=True),
                    1,
                )

            embed = ModerationEmbedBuilder.build_confirmation_embed(qo, self.bot.user)

            await uow.commit()

        updated_view = ConfirmationView(self.bot, hide_cancel=self.hide_cancel)
        updated_view._disable_all_buttons()

        await self.bot.api_scheduler.submit(
            interaction.edit_original_response(embed=embed, view=updated_view), 1
        )
