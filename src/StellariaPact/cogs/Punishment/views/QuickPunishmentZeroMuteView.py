from typing import TYPE_CHECKING

import discord

from ..qo import SubmitQuickPunishmentQo

if TYPE_CHECKING:
    from ..PunishmentCog import PunishmentCog


class QuickPunishmentZeroMuteView(discord.ui.View):
    """累计处罚改成 0 分钟时要求再次确认。"""

    def __init__(self, cog: "PunishmentCog", qo: SubmitQuickPunishmentQo):
        """保存待执行的处罚参数，确认后原样提交。"""
        super().__init__(timeout=120)
        self.cog = cog
        self.qo = qo

    @discord.ui.button(label="确认不禁言", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        """确认后执行不禁言的累计处罚。"""
        await self.cog.execute_quick_punishment(interaction, self.qo)

    @discord.ui.button(label="取消", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        """取消本次处罚，不写任何记录。"""
        await interaction.response.edit_message(content="已取消本次处罚。", view=None)
