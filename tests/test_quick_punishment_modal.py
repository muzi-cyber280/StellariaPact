from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from StellariaPact.cogs.Punishment.dto import PunishmentTierDto, ThreadPunishmentHistoryDto
from StellariaPact.cogs.Punishment.qo import SubmitQuickPunishmentQo
from StellariaPact.cogs.Punishment.views.QuickPunishmentConfirmModal import (
    QuickPunishmentConfirmModal,
)
from StellariaPact.cogs.Punishment.views.QuickPunishmentZeroMuteView import (
    QuickPunishmentZeroMuteView,
)


def build_modal(minutes: int | None = 10) -> tuple[QuickPunishmentConfirmModal, MagicMock]:
    """构造只依赖 DTO 的累计处罚弹窗，隔离 Discord 与数据库。"""
    cog = MagicMock()
    cog.execute_quick_punishment = AsyncMock()
    history = ThreadPunishmentHistoryDto(total=1, cumulative_count=1, latest=None, records=[])
    tier = PunishmentTierDto(
        ordinal=2,
        minutes=minutes,
        is_permanent=minutes is None,
        label="第二次：永久禁言本帖" if minutes is None else f"第二次：禁言 {minutes} 分钟",
    )
    message = MagicMock(id=300)
    modal = QuickPunishmentConfirmModal(cog, MagicMock(id=20), message, history, tier)
    return modal, cog


def build_interaction() -> MagicMock:
    """构造只记录响应和后续消息的交互对象。"""
    interaction = MagicMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


@pytest.mark.asyncio
async def test_modal_defaults_and_summary_show_tier_and_history():
    modal, _ = build_modal()
    assert "1 次" in modal.children[0].content
    assert "第二次：禁言 10 分钟" in modal.children[0].content
    assert modal.reason.placeholder == "请不要歪楼滑坡，二次处罚"
    assert "10 分钟" in modal.duration.placeholder


@pytest.mark.asyncio
async def test_modal_submit_passes_custom_reason_and_minutes():
    modal, cog = build_modal()
    modal.reason._value = "屡次带偏讨论"
    modal.duration._value = "30"
    interaction = build_interaction()

    await modal.on_submit(interaction)

    qo = cog.execute_quick_punishment.await_args.args[1]
    assert isinstance(qo, SubmitQuickPunishmentQo)
    assert qo.cumulative is True
    assert qo.custom_reason == "屡次带偏讨论"
    assert qo.custom_mute_minutes == 30
    assert qo.custom_permanent_mute is False


@pytest.mark.asyncio
async def test_modal_submit_permanent_and_blank_values():
    modal, cog = build_modal()
    modal.reason._value = "   "
    modal.duration._value = "永久"
    interaction = build_interaction()

    await modal.on_submit(interaction)

    qo = cog.execute_quick_punishment.await_args.args[1]
    assert qo.custom_reason is None
    assert qo.custom_mute_minutes is None
    assert qo.custom_permanent_mute is True


@pytest.mark.asyncio
async def test_modal_zero_minutes_requires_second_confirmation():
    modal, cog = build_modal()
    modal.duration._value = "0"
    interaction = build_interaction()

    await modal.on_submit(interaction)

    cog.execute_quick_punishment.assert_not_awaited()
    sent_view = interaction.response.send_message.await_args.kwargs["view"]
    assert isinstance(sent_view, QuickPunishmentZeroMuteView)


@pytest.mark.asyncio
async def test_modal_rejects_invalid_duration():
    modal, cog = build_modal()
    modal.duration._value = "半小时"
    interaction = build_interaction()

    await modal.on_submit(interaction)

    cog.execute_quick_punishment.assert_not_awaited()
    assert "非负整数" in interaction.response.send_message.await_args.args[0]


@pytest.mark.asyncio
async def test_zero_mute_view_confirms_or_cancels():
    cog = MagicMock()
    cog.execute_quick_punishment = AsyncMock()
    qo = SubmitQuickPunishmentQo(
        message=MagicMock(),
        target_user=MagicMock(),
        cumulative=True,
        custom_mute_minutes=0,
    )
    view = QuickPunishmentZeroMuteView(cog, qo)

    confirm_interaction = build_interaction()
    await view.confirm.callback(confirm_interaction)
    cog.execute_quick_punishment.assert_awaited_once_with(confirm_interaction, qo)

    cancel_interaction = SimpleNamespace(response=SimpleNamespace(edit_message=AsyncMock()))
    await view.cancel.callback(cancel_interaction)
    assert "已取消" in cancel_interaction.response.edit_message.await_args.kwargs["content"]
