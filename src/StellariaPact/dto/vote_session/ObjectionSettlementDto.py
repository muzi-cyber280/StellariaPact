from datetime import datetime

from StellariaPact.share.BaseDto import BaseDto

from .OptionResult import OptionResult


class ObjectionSettlementDto(BaseDto):
    """一批异议自动结算后的公告快照。"""

    guild_id: int
    """结算所属服务器 ID。"""

    thread_id: int
    """结算所属提案帖子 ID。"""

    settled_at: datetime
    """本次结算时间。"""

    options: list[OptionResult]
    """本次结算的异议选项及最终票数。"""
