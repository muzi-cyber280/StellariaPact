from typing import TYPE_CHECKING

import discord

from StellariaPact.cogs.Punishment.dto import PunishmentTierDto, ThreadPunishmentHistoryDto
from StellariaPact.cogs.Punishment.views.PunishmentHistoryModal import PunishmentHistoryModal

from ..constants import OFF_TOPIC_REASON, chinese_number
from ..qo import SubmitQuickPunishmentQo
from .QuickPunishmentZeroMuteView import QuickPunishmentZeroMuteView

if TYPE_CHECKING:
    from ..PunishmentCog import PunishmentCog


class QuickPunishmentConfirmModal(discord.ui.Modal):
    """确认累计处罚，并允许覆盖默认理由与禁言时长。"""

    def __init__(
        self,
        cog: "PunishmentCog",
        target_user: discord.User | discord.Member,
        message: discord.Message,
        history: ThreadPunishmentHistoryDto,
        tier: PunishmentTierDto,
    ):
        """展示累计档位和历史原因，并提供理由与时长输入。"""
        super().__init__(title="确认累计处罚", timeout=300)
        self.cog = cog
        self.target_user = target_user
        self.message = message
        self.tier = tier

        # 顶部展示累计次数、本次档位和最近记录
        self.add_item(discord.ui.TextDisplay(self.build_summary(history, tier)))

        default_reason = f"{OFF_TOPIC_REASON}，{chinese_number(tier.ordinal)}次处罚"
        self.reason = discord.ui.TextInput(
            label="理由（留空使用默认）",
            required=False,
            max_length=200,
            placeholder=default_reason,
        )
        self.add_item(self.reason)

        default_duration = "永久" if tier.is_permanent else f"{tier.minutes} 分钟"
        self.duration = discord.ui.TextInput(
            label="禁言时长（留空使用默认）",
            required=False,
            max_length=20,
            placeholder=f"留空使用默认：{default_duration}；可填分钟数、永久或 0",
        )
        self.add_item(self.duration)

    @staticmethod
    def build_summary(history: ThreadPunishmentHistoryDto, tier: PunishmentTierDto) -> str:
        """把累计次数、本次档位和全部记录拼成弹窗说明。"""
        lines = [
            f"该用户在本帖已累计 **{history.cumulative_count} 次**，"
            f"共 {history.total} 条处罚记录。",
            f"本次为**{tier.label}**。",
        ]
        if history.records:
            lines.append("")
            lines.append("以下按时间从新到旧列出全部记录（🔸 计次、⚪ 计次已解除）：")
            for index, record in enumerate(history.records, start=1):
                lines.append(PunishmentHistoryModal.format_record(index, record))
        summary = "\n".join(lines)
        if len(summary) > 3500:
            summary = summary[:3400] + "\n…（记录过多，后面的明细已省略）"
        return summary

    async def on_submit(self, interaction: discord.Interaction) -> None:
        """解析人工输入，累计处罚改 0 分钟时再确认一次。"""
        raw_duration = self.duration.value.strip()
        minutes = None
        permanent = raw_duration == "永久"
        if raw_duration and not permanent:
            try:
                minutes = int(raw_duration)
            except ValueError:
                await interaction.response.send_message(
                    "禁言时长要填非负整数，或填「永久」。", ephemeral=True
                )
                return
            if minutes < 0:
                await interaction.response.send_message("禁言时长不能是负数。", ephemeral=True)
                return
        qo = SubmitQuickPunishmentQo(
            message=self.message,
            target_user=self.target_user,
            cumulative=True,
            custom_reason=self.reason.value.strip() or None,
            custom_mute_minutes=minutes,
            custom_permanent_mute=permanent,
        )
        # 不禁言仍会增加累计次数，先让管理员再确认一次
        if qo.custom_mute_minutes == 0:
            await interaction.response.send_message(
                "累计处罚不禁言仍会增加累计次数，确认执行？",
                view=QuickPunishmentZeroMuteView(self.cog, qo),
                ephemeral=True,
            )
            return
        await self.cog.execute_quick_punishment(interaction, qo)
