import logging
import re
from typing import Self

import discord

from StellariaPact.cogs.Moderation.ModerationLogic import ModerationLogic
from StellariaPact.cogs.Moderation.views.ModerationEmbedBuilder import ModerationEmbedBuilder
from StellariaPact.share import safeDefer
from StellariaPact.share.enums import ConfirmationStatus

logger = logging.getLogger(__name__)


class RediscussObjectionButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"rediscuss_objection:(?P<session_id>\d+):(?P<option_key>\d+):(?P<agree>[01])",
):
    """将发起人的答复关联到指定的重新讨论请求和异议。"""

    def __init__(self, session_id: int, option_key: str, agreed: bool):
        super().__init__(
            discord.ui.Button(
                label="同意重新讨论" if agreed else "不同意",
                style=discord.ButtonStyle.green if agreed else discord.ButtonStyle.red,
                custom_id=f"rediscuss_objection:{session_id}:{option_key}:{int(agreed)}",
            )
        )
        self.session_id = session_id
        self.option_key = option_key
        self.agreed = agreed

    @classmethod
    async def from_custom_id(
        cls, interaction: discord.Interaction, item: discord.ui.Item, match: re.Match[str]
    ) -> Self:
        """从消息的按钮标识恢复对应的请求、异议及答复。"""
        return cls(int(match["session_id"]), match["option_key"], match["agree"] == "1")

    async def callback(self, interaction: discord.Interaction) -> None:
        """提交当前异议的答复并刷新公开面板。"""
        await safeDefer(interaction, ephemeral=True)
        if not interaction.message or not isinstance(interaction.channel, discord.Thread):
            await interaction.followup.send("找不到该异议确认面板。", ephemeral=True)
            return

        bot = interaction.client
        logic = ModerationLogic(bot)
        try:
            session = await logic.answer_rediscuss_objection(
                session_id=self.session_id,
                option_key=self.option_key,
                message_id=interaction.message.id,
                user_id=interaction.user.id,
                agreed=self.agreed,
            )
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return

        thread = interaction.channel
        payload = session.payload or {}
        if session.status == ConfirmationStatus.COMPLETED:
            await logic.thread_manager.update_status(thread, "discussion")

        for option_key, message_id in payload["message_ids"].items():
            if session.status == ConfirmationStatus.COMPLETED:
                description = "所有异议发起人均已同意，提案已恢复讨论。"
            elif session.status == ConfirmationStatus.CANCELED:
                declined_option = payload.get("declined_option")
                if declined_option:
                    description = "有异议发起人不同意重新讨论，当前异议流程继续。"
                    if declined_option == option_key:
                        description = "本条异议的发起人不同意重新讨论，当前异议流程继续。"
                else:
                    description = "提案状态或异议已变化，请重新发起命令。"
            elif option_key == self.option_key:
                description = "本条异议的发起人已同意重新讨论。"
            else:
                continue

            embed = ModerationEmbedBuilder.build_rediscuss_objection_embed(
                payload["objection_consents"][option_key],
                description,
                payload["resolution_type"],
                session.reason,
            )
            try:
                await bot.api_scheduler.submit(
                    thread.get_partial_message(message_id).edit(embed=embed, view=None), 2
                )
            except discord.HTTPException:
                logger.warning("更新重新讨论确认面板 %s 失败", message_id, exc_info=True)

        await interaction.followup.send("已记录你的答复。", ephemeral=True)
