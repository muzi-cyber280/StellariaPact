from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

import discord

from StellariaPact.cogs.Voting.EligibilityService import EligibilityService
from StellariaPact.dto import ConfirmationSessionDto, ProposalDto
from StellariaPact.dto.vote_session import ObjectionSettlementDto, OptionResult, VoteDetailDto
from StellariaPact.share.enums import VoteDuration

logger = logging.getLogger(__name__)


class VoteEmbedBuilder:
    """
    一个构建器类，负责创建和更新与投票相关的 discord.Embed 对象
    """

    @staticmethod
    def _add_end_time_field(embed: discord.Embed, end_time: Optional[datetime]):
        """
        向 Embed 添加截止时间字段。
        """
        if end_time:
            end_time_ts = int(end_time.timestamp())
            embed.add_field(
                name="截止时间",
                value=f"<t:{end_time_ts}:F> (<t:{end_time_ts}:R>)",
                inline=False,
            )

    @staticmethod
    def _objection_field_name(option: OptionResult) -> str:
        status = "" if option.is_active else "🔒 已结束 | "
        return f"{status}异议 {option.choice_index}: {option.choice_text}"

    @staticmethod
    def _objection_field_value(option: OptionResult, realtime_flag: bool) -> str:
        lines: list[str] = []
        # 已结束异议是历史快照，即使不实时展示也要公布最终票数。
        if realtime_flag or not option.is_active:
            lines.append(
                f"✅ 赞成异议: {option.approve_votes} | "
                f"❌ 反对异议: {option.reject_votes}"
            )
        # 进行中的异议显示自动结算时间，避免大家以为能一直投
        if option.is_active and option.created_at:
            deadline = option.created_at + timedelta(hours=VoteDuration.OBJECTION_DEFAULT)
            lines.append(f"⏳ 自动结算: <t:{int(deadline.timestamp())}:R>")
        if not option.is_active and option.closed_at:
            closed_ts = int(option.closed_at.timestamp())
            lines.append(f"结束时间: <t:{closed_ts}:F>")
        return "\n".join(lines)

    @staticmethod
    def build_objection_settlement_embed(
        settlement: ObjectionSettlementDto,
    ) -> discord.Embed:
        """构建异议满 12 小时自动结算的公告。"""
        embed = discord.Embed(
            title="⏰ 异议投票已自动结算",
            description=(
                f"以下异议已满 {VoteDuration.OBJECTION_DEFAULT} 小时，"
                "票数已冻结，后续投票不再计入。"
            ),
            color=discord.Color.orange(),
        )
        for option in settlement.options:
            passed = option.approve_votes > option.reject_votes
            embed.add_field(
                name=f"异议 {option.choice_index}: {'成立' if passed else '不成立'}",
                value=(
                    f"{discord.utils.escape_markdown(option.choice_text)[:300]}\n"
                    f"✅ 赞成 {option.approve_votes} | ❌ 反对 {option.reject_votes}"
                    f" | 总票数 {option.total_votes}"
                )[:1024],
                inline=False,
            )
        embed.set_footer(text="请提案委跟进异议结果")
        return embed

    @staticmethod
    def create_confirmation_embed(title: str, description: str) -> discord.Embed:
        """创建一个通用的、用于二次确认的 Embed。"""
        return discord.Embed(
            title=title,
            description=description,
            color=discord.Color.orange(),
        )

    @staticmethod
    def create_setting_changed_embed(
        changed_by: discord.User | discord.Member,
        setting_name: str,
        new_status: str,
    ) -> discord.Embed:
        """创建一个公开通示，告知某项设置已被更改。"""
        embed = discord.Embed(
            title="投票设置已更新",
            description=f"**{setting_name}** 已被 {changed_by.mention} 切换为 **{new_status}**",
            color=discord.Color.blue(),
        )
        return embed

    @staticmethod
    def create_settings_changed_notification_embed(
        operator: discord.User | discord.Member,
        reason: str,
        new_end_time: Optional[datetime] = None,
        old_end_time: Optional[datetime] = None,
    ) -> discord.Embed:
        """创建一个通用的、用于公示投票设置变更的 Embed。"""
        embed = discord.Embed(
            title="📢 投票设置已更新",
            description=f"{operator.mention} {reason}",
            color=discord.Color.blue(),
        )

        if old_end_time:
            old_ts = int(old_end_time.timestamp())
            embed.add_field(
                name="原截止时间", value=f"<t:{old_ts}:F> (<t:{old_ts}:R>)", inline=False
            )

        if new_end_time:
            new_ts = int(new_end_time.timestamp())
            embed.add_field(
                name="新的截止时间", value=f"<t:{new_ts}:F> (<t:{new_ts}:R>)", inline=False
            )

        return embed

    @staticmethod
    def build_vote_result_embeds(
        topic: str, result: VoteDetailDto, jump_url: str | None = None
    ) -> list[discord.Embed]:
        """
        构建通用投票结果的 Embed 消息列表。
        第一个是普通投票embed，如果有异议投票，则追加第二个异议投票结果embed。
        当 ui_style == 2 时，采用简洁样式排列结果。
        """
        embeds = []
        description = None
        if jump_url:
            description = f"[点击跳转至原投票]({jump_url})"

        # --- 普通投票 Embed ---
        normal_embed = discord.Embed(
            title=f"议题「{topic}」的投票已结束",
            description=description,
            color=discord.Color.dark_green(),
        )

        normal_options = result.normal_options if result.normal_options else result.options
        if normal_options:
            for option in normal_options:
                if result.ui_style == 2:
                    # 简洁样式：标题包含支持人数，Value 显示选项文本
                    normal_embed.add_field(
                        name=f"**选项 {option.choice_index} : 支持人数 {option.approve_votes}**",
                        value=option.choice_text,
                        inline=False,
                    )
                else:
                    # 标准样式：展示 赞成/反对/总票数 详情
                    normal_embed.add_field(
                        name=f"**选项 {option.choice_index} : {option.choice_text}**",
                        value="",
                        inline=False,
                    )
                    normal_embed.add_field(
                        name="赞成", value=str(option.approve_votes), inline=True
                    )
                    normal_embed.add_field(
                        name="反对", value=str(option.reject_votes), inline=True
                    )
                    normal_embed.add_field(
                        name="总票数", value=str(option.total_votes), inline=True
                    )

        embeds.append(normal_embed)

        # --- 异议投票 Embed ---
        if result.objection_options:
            objection_embed = discord.Embed(
                title=f"议题「{topic}」的异议投票已结束",
                color=discord.Color.orange(),
            )
            for option in result.objection_options:
                objection_embed.add_field(
                    name=f"**异议 {option.choice_index} : {option.choice_text}**",
                    value="",
                    inline=False,
                )
                objection_embed.add_field(
                    name="赞成异议", value=str(option.approve_votes), inline=True
                )
                objection_embed.add_field(
                    name="反对异议", value=str(option.reject_votes), inline=True
                )
                objection_embed.add_field(
                    name="总票数", value=str(option.total_votes), inline=True
                )

            embeds.append(objection_embed)

        return embeds

    @staticmethod
    def build_voter_list_embeds_from_details(result: VoteDetailDto) -> list[discord.Embed]:
        """
        从 VoteDetailDto 构建详细的实名投票者名单 Embed 列表，支持按不同选项划分。
        """
        embeds = []
        if result.is_anonymous or not result.voters:
            return embeds

        # 按 (option_type, choice_index, choice) 分组记录 voter_id
        # option_type: 0-普通, 1-异议 | choice: 1-赞成, 0-反对
        groups = {}
        for v in result.voters:
            key = (v.option_type, v.choice_index, v.choice)
            if key not in groups:
                groups[key] = []
            groups[key].append(v.user_id)

        # 辅助获取选项文本的方法
        def get_option_text(opt_type, idx):
            if opt_type == 0:
                opts = result.normal_options if result.normal_options else result.options
                prefix = "选项"
            else:
                opts = result.objection_options
                prefix = "异议"

            for o in opts:
                if o.choice_index == idx:
                    return f"{prefix} {idx}: {o.choice_text}"
            return f"{prefix} {idx}"

        # 遍历所有存在票数的选项群组
        for (opt_type, idx, choice), user_ids in sorted(groups.items()):
            choice_str = "赞成" if choice == 1 else "反对"
            color = discord.Color.green() if choice == 1 else discord.Color.red()
            opt_text = get_option_text(opt_type, idx)

            title = f"{choice_str}名单 - {opt_text}"

            # 分块以避开 Discord 字符限制
            chunk_size = 40
            for i in range(0, len(user_ids), chunk_size):
                chunk = user_ids[i : i + chunk_size]
                description = "\n".join(f"<@{user_id}>" for user_id in chunk)
                page_title = (
                    title
                    if len(user_ids) <= chunk_size
                    else f"{title} ({i + 1} - {i + len(chunk)})"
                )

                embed = discord.Embed(
                    title=page_title,
                    description=description,
                    color=color,
                )
                embeds.append(embed)

        return embeds

    @staticmethod
    def create_rule_management_embed(
        jump_url: str,
        vote_details: VoteDetailDto,
        page: int = 0,
        page_size: int = 10,
    ) -> discord.Embed:
        """创建含私有票数统计的规则管理面板。"""
        embed = discord.Embed(
            title="规则管理",
            url=jump_url,
            description="以下票数仅在此私有面板中显示。",
            color=discord.Color.blue(),
        )
        embed.add_field(
            name="匿名投票",
            value="✅ 是" if vote_details.is_anonymous else "❌ 否",
            inline=True,
        )
        embed.add_field(
            name="实时票数",
            value="✅ 是" if vote_details.realtime_flag else "❌ 否",
            inline=True,
        )
        embed.add_field(
            name="结束通知",
            value="✅ 是" if vote_details.notify_flag else "❌ 否",
            inline=True,
        )

        if vote_details.end_time:
            end_ts = int(vote_details.end_time.timestamp())
            end_time_value = f"<t:{end_ts}:F> (<t:{end_ts}:R>)"
        else:
            end_time_value = "手动结束"

        embed.add_field(name="投票截止时间", value=end_time_value, inline=False)

        # 每个选项仅占一个字段，截取正文以满足 Embed 字段和总长度限制。
        normal_options = vote_details.normal_options
        if not normal_options and not vote_details.objection_options:
            normal_options = vote_details.options
        options = [(False, option) for option in normal_options]
        options += [(True, option) for option in vote_details.objection_options]
        start = page * page_size
        for is_objection, option in options[start:start + page_size]:
            label = "异议" if is_objection else "普通选项"
            closed = "（已结束）" if not option.is_active or vote_details.status == 0 else ""
            escaped_text = discord.utils.escape_markdown(option.choice_text)
            preview = escaped_text if len(escaped_text) <= 240 else escaped_text[:239] + "…"
            if vote_details.ui_style == 2 and not is_objection:
                counts = f"支持人数 {option.approve_votes}"
            else:
                counts = (
                    f"赞成 {option.approve_votes} · 反对 {option.reject_votes}"
                    f" · 总票数 {option.total_votes}"
                )
            embed.add_field(
                name=f"{label} {option.choice_index}{closed}",
                value=f"{counts}\n{preview}" if preview else counts,
                inline=False,
            )
        if not options:
            embed.add_field(name="票数统计", value="暂无投票选项。", inline=False)

        page_count = max(1, (len(options) + page_size - 1) // page_size)
        embed.set_footer(text=f"票数统计 · 第 {page + 1}/{page_count} 页")
        return embed

    @staticmethod
    def create_new_option_notification_embed(
        creator: discord.User | discord.Member,
        option_type: int,
        option_text: str
    ) -> discord.Embed:
        """创建一个通知贴内所有人有新选项/异议被添加的 Embed。"""
        option_type_name = "普通投票选项" if option_type == 0 else "异议选项"
        color = discord.Color.green() if option_type == 0 else discord.Color.orange()

        embed = discord.Embed(
            title=f"新增{option_type_name}",
            description=f"> 创建人 : {creator.mention} \n\n{option_text}",
            color=color,
        )
        return embed

    @staticmethod
    def create_delete_option_notification_embed(
        operator: discord.User | discord.Member,
        option_type: int,
        choice_index: int,
        option_text: str,
        reason: str
    ) -> discord.Embed:
        """创建一个通知贴内选项被原作者删除的 Embed。"""
        option_type_name = "普通投票选项" if option_type == 0 else "异议"

        embed = discord.Embed(
            title=f"🗑️ {option_type_name} 已删除",
            description=f"{operator.mention} 撤销了其创建的{option_type_name}。\n\n"
                        f"> **选项 {choice_index}:** {option_text}\n\n"
                        f"**删除理由:** {reason}",
            color=discord.Color.red(),
        )
        return embed

    @staticmethod
    def build_objection_support_embed(session_dto: ConfirmationSessionDto) -> discord.Embed:
        """构建异议附议（支持收集）的 UI 面板"""

        parties = session_dto.confirmed_parties or {}

        if session_dto.status == 2:
            # 发起人主动撤销与 3 天过期都记为已取消，标题区分开
            title = "❌ 异议已撤销" if session_dto.canceler_id else "❌ 异议创建失败"
            color = discord.Color.red()
        elif session_dto.status == 1:
            title = "✅ 异议已正式创建"
            color = discord.Color.green()
        else:
            title = "⏳ 异议创建中"
            color = discord.Color.yellow()

        embed = discord.Embed(
            title=title,
            description=f"**异议内容：**\n{session_dto.reason}",
            color=color
        )

        support_lines = []
        for key, uid in parties.items():
            support_lines.append(f" **{key} :** <@{uid}>")

        embed.add_field(
            name=f"当前支持情况 ({len(parties)}/3)",
            value="\n".join(support_lines),
            inline=False
        )

        if session_dto.status == 0:
            # 根据创建时间计算 3 天后的过期时间
            expire_time = session_dto.created_at + timedelta(days=3)
            expire_ts = int(expire_time.timestamp())
            embed.add_field(
                name="失效时间",
                value=(
                    f"<t:{expire_ts}:F> (<t:{expire_ts}:R>)\n"
                ),
                inline=False
            )
            embed.set_footer(text="支持资格: 管理组/提案组/社区建设者")

        return embed

    @staticmethod
    def build_voting_channel_embed(
        proposal: ProposalDto, vote_details: VoteDetailDto, thread_jump_url: str
    ) -> list[discord.Embed]:
        """
        为投票频道构建三段式镜像投票面板 Embed：
         1. 提案内容（固定第一个）
         2. 普通投票（固定第二个）
         3. 异议投票（仅在存在异议选项时追加）
        """
        embeds: list[discord.Embed] = []

        # --- 提案内容 Embed---
        description = (
            (proposal.content[:600] + "\n\n...\n\n")
            if len(proposal.content) > 600
            else proposal.content
        )
        proposal_embed = discord.Embed(
            title=f"{proposal.title}",
            url=f"{thread_jump_url}",
            description=description,
            color=discord.Color.blue(),
        )
        VoteEmbedBuilder._add_end_time_field(proposal_embed, vote_details.end_time)
        proposal_embed.set_footer(
            text=f"投票资格 : 点击标题，在对应讨论帖内有效发言数 ≥"
            f" {EligibilityService.REQUIRED_MESSAGES}的 [社区建设者]"
            "\n有效发言 : 去除表情后, 长度 ≥ 5"
        )
        embeds.append(proposal_embed)

        # --- 普通投票 Embed---
        normal_options = vote_details.normal_options
        if not normal_options and not vote_details.objection_options:
            # 兼容旧数据：若未拆分类型且不存在异议选项，回退使用扁平 options
            normal_options = vote_details.options

        normal_embed = discord.Embed(
            title="普通投票",
            description=vote_details.description or None,
            color=discord.Color.green(),
        )
        # 若多选项数不等于默认值，添加提醒字段
        if vote_details.max_choices_per_user != 999999:
            normal_embed.add_field(
                name=f"每人最多可支持 {vote_details.max_choices_per_user} 个选项",
                value="",
                inline=False,
            )
        if normal_options:
            for opt in normal_options:
                if vote_details.realtime_flag:
                    # 简洁样式仅显示支持人数
                    if vote_details.ui_style == 2:
                        name = (
                            f"选项 {opt.choice_index} : 支持人数 {opt.approve_votes}\n"
                            f"{opt.choice_text}\n"
                        )
                        value = ""
                    else:
                        name = f"选项 {opt.choice_index}: \n{opt.choice_text}\n"
                        value = f"✅ 赞成: {opt.approve_votes} | ❌ 反对: {opt.reject_votes}"
                else:
                    name = f"选项 {opt.choice_index}: \n{opt.choice_text}\n"
                    value = ""
                normal_embed.add_field(
                    name=name,
                    value=value,
                    inline=False,
                )
        else:
            desc = (
                f"{vote_details.description}\n\n暂无选项"
                if vote_details.description
                else "暂无选项"
            )
            normal_embed.description = desc
            if vote_details.realtime_flag:
                normal_embed.add_field(
                    name="总赞成票",
                    value=str(vote_details.total_approve_votes),
                    inline=True,
                )
                normal_embed.add_field(
                    name="总反对票",
                    value=str(vote_details.total_reject_votes),
                    inline=True,
                )
                normal_embed.add_field(
                    name="总票数",
                    value=str(vote_details.total_votes),
                    inline=True,
                )
        embeds.append(normal_embed)

        # --- 异议投票 Embed（仅在存在异议选项时追加）---
        objection_options = vote_details.objection_options
        if objection_options:
            objection_embed = discord.Embed(
                title="异议投票",
                color=discord.Color.orange(),
            )
            for opt in objection_options:
                objection_embed.add_field(
                    name=VoteEmbedBuilder._objection_field_name(opt),
                    value=VoteEmbedBuilder._objection_field_value(
                        opt, vote_details.realtime_flag
                    ),
                    inline=False,
                )
            embeds.append(objection_embed)

        return embeds

    @staticmethod
    def create_vote_panel_embed_v2(topic: str, vote_details: VoteDetailDto) -> list[discord.Embed]:
        """
        构建新的三段式投票面板 Embed，返回最多三个独立的 Embed：
         1. 投票规则（固定第一个）
         2. 普通投票（固定第二个）
         3. 异议投票（仅在存在异议选项时追加）
        """
        embeds = []

        # --- 投票规则 Embed ---
        rule_embed = discord.Embed(
            title=f"议题：{topic}",
            description="",
            color=discord.Color.blue(),
        )
        rule_embed.add_field(
            name="是否匿名",
            value="✅ 是" if vote_details.is_anonymous else "❌ 否",
            inline=True,
        )
        rule_embed.add_field(
            name="实时票数",
            value="✅ 是" if vote_details.realtime_flag else "❌ 否",
            inline=True,
        )
        rule_embed.add_field(name="\u200b", value="\u200b", inline=True)  # 占位

        if vote_details.end_time:
            end_ts = int(vote_details.end_time.timestamp())
            rule_embed.add_field(
                name="截止时间",
                value=f"<t:{end_ts}:F> (<t:{end_ts}:R>)",
                inline=False,
            )
        else:
            rule_embed.add_field(name="截止时间", value="手动结束", inline=False)

        rule_embed.set_footer(
            text=f"投票资格 : 在本讨论帖内有效发言数 ≥"
            f" {EligibilityService.REQUIRED_MESSAGES}的 [社区建设者]\n"
            "有效发言 : 去除表情后, 长度 ≥ 5"
        )
        embeds.append(rule_embed)

        # --- 普通投票 Embed ---
        # 普通选项来源：优先使用 normal_options，回退到 options
        normal_options = vote_details.normal_options
        if not normal_options and not vote_details.objection_options:
            # 只有无分类的旧数据才回退到扁平选项，避免把异议当成普通票。
            normal_options = vote_details.options
        if normal_options:
            normal_embed = discord.Embed(
                title="普通投票",
                description=vote_details.description or None,
                color=discord.Color.green(),
            )
            # 若多选项数不等于默认值，添加提醒字段
            if vote_details.max_choices_per_user != 999999:
                normal_embed.add_field(
                    name=f"每人最多可支持 {vote_details.max_choices_per_user} 个选项",
                    value="",
                    inline=False,
                )
            for opt in normal_options:
                if vote_details.realtime_flag:
                    # 简洁样式仅显示支持人数
                    if vote_details.ui_style == 2:
                        name = f"选项 {opt.choice_index} : 支持人数 {opt.approve_votes}"
                        val = f"\n\n{opt.choice_text}\n"
                    else:
                        name = f"选项 {opt.choice_index}: "
                        val = (
                            f"\n\n{opt.choice_text}\n"
                            f"✅ 赞成: {opt.approve_votes} | "
                            f"❌ 反对: {opt.reject_votes}\n"
                        )
                else:
                    name = f"选项 {opt.choice_index}: "
                    val = f"\n\n{opt.choice_text}\n"
                normal_embed.add_field(
                    name=name,
                    value=val,
                    inline=False,
                )
            embeds.append(normal_embed)
        else:
            # 没有普通选项时，显示总票数汇总
            desc = (
                f"{vote_details.description}\n\n暂无选项"
                if vote_details.description
                else "暂无选项"
            )
            normal_embed = discord.Embed(
                title="普通投票",
                description=desc,
                color=discord.Color.green(),
            )
            if vote_details.realtime_flag:
                normal_embed.add_field(
                    name="总赞成票",
                    value=str(vote_details.total_approve_votes),
                    inline=True,
                )
                normal_embed.add_field(
                    name="总反对票",
                    value=str(vote_details.total_reject_votes),
                    inline=True,
                )
                normal_embed.add_field(
                    name="总票数",
                    value=str(vote_details.total_votes),
                    inline=True,
                )
            embeds.append(normal_embed)

        # --- 异议投票 Embed（仅在存在异议选项时追加）---
        objection_options = vote_details.objection_options
        if objection_options:
            objection_embed = discord.Embed(
                title="异议投票",
                color=discord.Color.orange(),
            )
            for opt in objection_options:
                objection_embed.add_field(
                    name=VoteEmbedBuilder._objection_field_name(opt),
                    value=VoteEmbedBuilder._objection_field_value(
                        opt, vote_details.realtime_flag
                    ),
                    inline=False,
                )
            embeds.append(objection_embed)

        return embeds

    @staticmethod
    def build_paginated_manage_embed(
        jump_url: str,
        option_type: int,
        options: list[OptionResult],
        realtime_flag: bool,
        ui_style: int = 1,
        max_choices_per_user: int = 999999,
        description: str | None = None,
    ) -> discord.Embed:
        """
        构建分页管理视图的 Embed。
        依次显示每个投票选项的投票选项内容。
        若 realtime_flag == True，则在每个选项内容下方显示其对应的票数。
        """
        summary = "普通投票" if option_type == 0 else "异议投票"
        title = f"对 {jump_url} 的" + summary
        embed_description = description if option_type == 0 and description else None
        embed = discord.Embed(
            title=title,
            description=embed_description,
            color=discord.Color.blurple(),
        )

        # 若多选项数不等于默认值且为普通投票，添加提醒字段
        if option_type == 0 and max_choices_per_user != 999999:
            embed.add_field(
                name=f"每人最多可支持 {max_choices_per_user} 个选项",
                value="",
                inline=False,
            )

        # 依次显示每个选项内容
        for opt in options:
            if realtime_flag and ui_style == 2 and option_type == 0:
                # 简洁样式：支持人数显示在标题中
                embed.add_field(
                    name=f"**选项 {opt.choice_index}** : 支持人数 {opt.approve_votes}",
                    value=f"{opt.choice_text}",
                    inline=False,
                )
            else:
                # 显示选项标题和文本
                option_label = "选项" if option_type == 0 else "异议"
                status_label = "" if opt.is_active else "🔒 已结束 | "
                embed.add_field(
                    name=f"**{status_label}{option_label} {opt.choice_index}** :",
                    value=f"{opt.choice_text}",
                    inline=False,
                )
            if realtime_flag or not opt.is_active:
                # 简洁样式仅显示支持人数（已在标题中显示，跳过）
                if ui_style == 2 and option_type == 0:
                    pass  # 支持人数已在标题中显示
                else:
                    # 显示票数统计
                    embed.add_field(
                        name="赞成",
                        value=str(opt.approve_votes),
                        inline=True,
                    )
                    embed.add_field(
                        name="反对",
                        value=str(opt.reject_votes),
                        inline=True,
                    )
                    embed.add_field(
                        name="总票数",
                        value=str(opt.total_votes),
                        inline=True,
                    )

        return embed

    @staticmethod
    def create_intake_founders_embed(
        voter_ids: list[int],
        proposal_title: str,
        thread_url: str,
    ) -> discord.Embed:
        """
        构建草案阶段支持者名单的 Embed。
        """
        title = f"草案「{proposal_title}」初始支持名单"
        embed = discord.Embed(
            title=title,
            url=thread_url,
            description="以下成员在草案阶段给予支持，使本提案得以进入正式讨论：",
            color=discord.Color.gold(),
        )

        # 将用户ID分批，每批40人（Discord Embed 字段值长度限制约1024字符）
        batch_size = 40
        batches = [
            voter_ids[i:i + batch_size]
            for i in range(0, len(voter_ids), batch_size)
        ]

        for idx, batch in enumerate(batches, start=1):
            mentions = " ".join(f"<@{uid}>" for uid in batch)
            field_name = f"联署人名单 - 批次 {idx}" if len(batches) > 1 else "联署人名单"
            embed.add_field(name=field_name, value=mentions, inline=False)

        embed.set_footer(text=f"共计 {len(voter_ids)} 位联署人")
        return embed
