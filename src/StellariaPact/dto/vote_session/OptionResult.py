from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class OptionResult(BaseModel):
    """
    单个投票选项的结果
    """

    option_id: Optional[int] = Field(default=None, description="选项的数据库主键ID")
    creator_id: Optional[int] = Field(default=None, description="选项的创建人ID")
    choice_index: int = Field(..., description="选项的索引")
    choice_text: str = Field(..., description="选项的显示文本")
    approve_votes: int = Field(..., description="赞成票数")
    reject_votes: int = Field(..., description="反对票数")
    total_votes: int = Field(..., description="总票数")
    is_active: bool = Field(default=True, description="该选项是否仍可投票")
    closed_at: Optional[datetime] = Field(default=None, description="该选项的结束时间")
    created_at: Optional[datetime] = Field(default=None, description="该选项的创建时间")
