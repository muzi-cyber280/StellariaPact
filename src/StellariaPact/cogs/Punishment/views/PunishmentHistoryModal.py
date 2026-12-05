from __future__ import annotations

import discord

from ..constants import PERMANENT_THREAD_MUTE
from ..dto import PunishmentRecordDto, ThreadPunishmentHistoryDto


class PunishmentHistoryModal(discord.ui.Modal):
    """只读展示用户在当前帖子中的处罚历史。"""

    def __init__(
        self,
        target_user: discord.User | discord.Member,
        history: ThreadPunishmentHistoryDto,
    ):
        """构造模态框，生成摘要信息与逐条处罚记录的只读展示项。"""
        # 优先使用服务器昵称作为标题前缀
        display_name = getattr(target_user, "display_name", target_user.name)
        super().__init__(title=f"本帖处罚记录 — {display_name}"[:45], timeout=300)

        summary = self.format_summary(target_user, history)
        self.add_item(discord.ui.TextDisplay(summary))

        # 逐条渲染处罚记录为只读文本展示
        for index, record in enumerate(history.records, start=1):
            self.add_item(discord.ui.TextDisplay(self.format_record(index, record)))

    @staticmethod
    def format_summary(
        target_user: discord.User | discord.Member,
        history: ThreadPunishmentHistoryDto,
    ) -> str:
        """区分历史记录总数与用于升级处罚的当前累计次数。"""
        # 摘要明确区分所有历史记录与尚未解除的累计次数。
        summary_lines = [
            f"👤 用户：{target_user.mention}",
            f"📊 历史记录总数：**{history.total} 次**；"
            f"当前累计处罚：**{history.cumulative_count} 次**",
        ]
        if history.total == 0:
            summary_lines.append("该用户在本帖暂无处罚记录。")
        else:
            summary_lines.append(f"以下显示最近 {len(history.records)} 条记录")
        return "\n".join(summary_lines)

    @staticmethod
    def format_record(index: int, record: PunishmentRecordDto) -> str:
        """把单条处罚记录格式化成紧凑的 Markdown 文本。"""
        # 将创建时间转换为 Unix 时间戳供 Discord 时间戳渲染
        created_timestamp = int(record.created_at.timestamp())
        # 投票权与禁言状态的精简描述
        voting = "投票权 ✅" if record.voting_allowed else "投票权 ❌"
        # 记录只存截止时间，用创建时间差还原实际禁言分钟数
        if record.mute_end_time is None:
            mute = "未禁言"
        elif record.mute_end_time == PERMANENT_THREAD_MUTE:
            mute = "永久禁言"
        else:
            minutes = max(
                0, round((record.mute_end_time - record.created_at).total_seconds() / 60)
            )
            mute = f"禁言 {minutes} 分钟"

        # 转义原因中的 Markdown 字符，防止格式注入
        reason = discord.utils.escape_markdown(record.reason[:200])
        if len(record.reason) > 200:
            reason += "…"
        state = "已解除" if record.lifted_at is not None else "生效中"
        # 计次记录在状态行直接标注，弹窗和查询历史共用同一份文案
        if record.counts_toward_cumulative:
            counted = "🔸 计次" if record.lifted_at is None else "⚪ 计次已解除"
        else:
            counted = "不计次"
        # 新记录优先跳转正式处罚面板，旧记录和降级记录回退到违规消息。
        if (
            record.publicity_guild_id is not None
            and record.publicity_channel_id is not None
            and record.publicity_message_id is not None
        ):
            publicity_url = (
                f"https://discord.com/channels/{record.publicity_guild_id}/"
                f"{record.publicity_channel_id}/{record.publicity_message_id}"
            )
            message_link = f"[公示]({publicity_url})"
        elif record.source_publicity_message_id is not None:
            message_link = (
                f"[公示](https://discord.com/channels/{record.guild_id}/"
                f"{record.thread_id}/{record.source_publicity_message_id})"
            )
        elif record.source_message_url:
            message_link = f"[原消息]({record.source_message_url})"
        else:
            message_link = "无公示链接"
        return (
            f"**{index}.** <t:{created_timestamp}:F>\n"
            f"原因：{reason}\n"
            f"处理：{mute} · {voting}\n"
            f"状态：{state} · {counted}\n"
            f"{message_link}"
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        """模态框提交时静默确认，仅关闭弹窗不执行额外操作。"""
        await interaction.response.defer(ephemeral=True)
