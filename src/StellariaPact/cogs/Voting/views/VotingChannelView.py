import discord

from StellariaPact.share import safeDefer

from .VoteView import VoteView


class VotingChannelView(VoteView):
    """投票频道镜像复用讨论帖投票面板的按钮样式。"""

    _button_id_prefix = "mirror_"

    async def manage_vote(self, interaction: discord.Interaction):
        await safeDefer(interaction, ephemeral=True)
        self.bot.dispatch("mirror_panel_clicked", interaction, "manage_vote")

    async def manage_rules(self, interaction: discord.Interaction):
        await safeDefer(interaction, ephemeral=True)
        self.bot.dispatch("mirror_panel_clicked", interaction, "manage_rules")

    async def create_normal(self, interaction: discord.Interaction):
        # 弹窗不能 defer
        self.bot.dispatch("mirror_panel_clicked", interaction, "create_normal")

    async def create_objection(self, interaction: discord.Interaction):
        self.bot.dispatch("mirror_panel_clicked", interaction, "create_objection")
