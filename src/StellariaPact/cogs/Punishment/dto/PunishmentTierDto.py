from dataclasses import dataclass


@dataclass(slots=True)
class PunishmentTierDto:
    """表示累计处罚下一次生效的档位。"""

    ordinal: int
    """本次处罚是第几次。"""

    minutes: int | None
    """默认禁言分钟数，None 表示永久。"""

    is_permanent: bool
    """是否永久禁言本帖。"""

    label: str
    """给弹窗展示的档位文案。"""
