from datetime import datetime, timezone
from typing import Dict

import discord

from StellariaPact.cogs.Moderation.qo import BuildConfirmationEmbedQo
from StellariaPact.share.enums import ConfirmationStatus, ObjectionResolutionType


class ModerationEmbedBuilder:
    """
    构建议事管理相关操作的 Embed 消息。
    """

    @staticmethod
    def build_rediscuss_objection_embed(
        objection: dict, description: str, resolution_type: int, reason: str | None
    ) -> discord.Embed:
        """展示当前异议及其重新讨论确认结果。"""
        embed = discord.Embed(
            title="重新讨论确认",
            description=description,
            color=discord.Color.orange(),
        )
        embed.add_field(name="异议", value=objection["choice_text"][:1024], inline=False)
        resolution_label = (
            "恶意违规" if resolution_type == ObjectionResolutionType.MALICIOUS else "正常流程"
        )
        embed.add_field(name="异议处理类型", value=resolution_label, inline=False)
        if reason:
            embed.add_field(name="原因", value=reason, inline=False)
        return embed

    @staticmethod
    def build_confirmation_embed(
        qo: "BuildConfirmationEmbedQo", bot_user: discord.ClientUser
    ) -> discord.Embed:
        """
        根据确认会话状态构建Embed。
        """
        title_map = {
            "intake_transition": {
                ConfirmationStatus.PENDING.value: "⏳ 流程确认中：提案转入讨论阶段",
                ConfirmationStatus.COMPLETED.value: "✅ 确认完成：提案已进入讨论阶段",
                ConfirmationStatus.CANCELED.value: "❌ 操作已取消",
            },
            "proposal_execution": {
                ConfirmationStatus.PENDING.value: "⏳ 流程确认中：进入执行阶段",
                ConfirmationStatus.COMPLETED.value: "✅ 确认完成：提案已进入执行阶段",
                ConfirmationStatus.CANCELED.value: "❌ 操作已取消",
            },
            "proposal_completion": {
                ConfirmationStatus.PENDING.value: "⏳ 流程确认中：确定提案完成",
                ConfirmationStatus.COMPLETED.value: "✅ 确认完成：提案已进入完成阶段",
                ConfirmationStatus.CANCELED.value: "❌ 操作已取消",
            },
            "proposal_abandonment": {
                ConfirmationStatus.PENDING.value: "⏳ 流程确认中：废弃提案",
                ConfirmationStatus.COMPLETED.value: "✅ 确认完成：提案已废弃",
                ConfirmationStatus.CANCELED.value: "❌ 操作已取消",
            },
            "proposal_rediscuss": {
                ConfirmationStatus.PENDING.value: "⏳ 流程确认中：恢复为讨论中",
                ConfirmationStatus.COMPLETED.value: "✅ 确认完成：提案已恢复为讨论中",
                ConfirmationStatus.CANCELED.value: "❌ 操作已取消",
            },
            "proposal_objection_removal": {
                ConfirmationStatus.PENDING.value: "⏳ 流程确认中：移除异议",
                ConfirmationStatus.COMPLETED.value: "✅ 确认完成：异议已移除",
                ConfirmationStatus.CANCELED.value: "❌ 操作已取消",
            },
        }
        color_map = {
            ConfirmationStatus.PENDING.value: discord.Color.yellow(),
            ConfirmationStatus.COMPLETED.value: discord.Color.green(),
            ConfirmationStatus.CANCELED.value: discord.Color.red(),
        }

        # 获取默认标题和颜色，以防 context 未知
        default_titles = title_map.get("proposal_execution", {})
        title = default_titles.get(qo.status, "操作状态未知")
        color = color_map.get(qo.status, discord.Color.default())

        # 根据 context 获取特定的标题
        if qo.context in title_map:
            title = title_map[qo.context].get(qo.status, title)

        embed = discord.Embed(title=title, color=color)

        if qo.status == ConfirmationStatus.CANCELED.value and qo.canceler_id:
            embed.description = f"操作由 <@{qo.canceler_id}> 取消。"
        if (qo.payload or {}).get("rediscuss_stale"):
            embed.description = "提案状态或异议已变化，请重新发起命令。"

        confirmed_lines = []
        pending_lines = []

        # 获取角色名称和确认者ID
        confirmed_parties: Dict[str, int] = qo.confirmed_parties

        for role_key in qo.required_roles:
            role_name = qo.role_display_names.get(role_key, role_key)
            user_id = confirmed_parties.get(role_key)
            if user_id:
                confirmed_lines.append(f"✅ **{role_name}**: <@{user_id}>")
            else:
                pending_lines.append(f"⏳ **{role_name}**: 待确认")

        confirmed_field_value = "\n".join(confirmed_lines) if confirmed_lines else "无"
        embed.add_field(name="已确认方", value=confirmed_field_value, inline=False)

        if pending_lines:
            pending_field_value = "\n".join(pending_lines)
            embed.add_field(name="待确认方", value=pending_field_value, inline=False)

        # 如果存在原因，则显示
        if qo.reason:
            embed.add_field(name="原因", value=qo.reason, inline=False)

        if qo.context in {"proposal_rediscuss", "proposal_objection_removal"}:
            payload = qo.payload or {}
            resolution_type = int(payload.get("resolution_type", 1))
            resolution_label = "恶意违规" if resolution_type == 2 else "正常流程"
            embed.add_field(name="异议处理类型", value=resolution_label, inline=False)

            if qo.context == "proposal_rediscuss":
                embed.add_field(
                    name="处理范围",
                    value="确认完成时帖子内全部仍在进行中的异议",
                    inline=False,
                )
            else:
                objection_lines = []
                for item in payload.get("objections", []):
                    if not isinstance(item, dict):
                        continue
                    text = discord.utils.escape_markdown(
                        str(item.get("text", "未知异议"))
                    )[:120]
                    # 票数与发布时间让确认人看到这是不是多数票异议
                    detail_parts = []
                    approve = item.get("approve")
                    reject = item.get("reject")
                    if isinstance(approve, int) and isinstance(reject, int):
                        detail_parts.append(f"✅ {approve} / ❌ {reject}")
                    created_at = item.get("created_at")
                    if isinstance(created_at, str):
                        try:
                            created_ts = int(datetime.fromisoformat(created_at).timestamp())
                            detail_parts.append(f"发布于 <t:{created_ts}:R>")
                        except ValueError:
                            pass
                    detail = f"（{'，'.join(detail_parts)}）" if detail_parts else ""
                    objection_lines.append(f"- {text}{detail}")
                chunks: list[str] = []
                current = ""
                for line in objection_lines:
                    candidate = f"{current}\n{line}".strip()
                    if current and len(candidate) > 1000:
                        chunks.append(current)
                        current = line
                    else:
                        current = candidate
                if current:
                    chunks.append(current)
                for index, chunk in enumerate(chunks, start=1):
                    field_name = (
                        "所选异议" if index == 1 else f"所选异议（续 {index}）"
                    )
                    embed.add_field(name=field_name, value=chunk, inline=False)

        return embed

    @staticmethod
    def build_status_change_embed(
        thread_name: str,
        new_status: str,
        moderator: discord.User | discord.Member,
        reason: str | None = None,
    ) -> discord.Embed:
        """
        构建状态变更通知的Embed。
        """
        embed = discord.Embed(
            title=f"📢 提案状态变更: {thread_name}",
            description=f"提案的状态已被 {moderator.mention} 变更为{new_status}",
            color=discord.Color.orange(),
        )
        if reason:
            embed.add_field(name="原因", value=reason, inline=False)
        embed.timestamp = datetime.now(timezone.utc)
        return embed

