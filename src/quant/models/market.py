"""市场数据领域模型。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Candle(BaseModel):
    """一根以 UTC 表示时间的 OHLCV K 线。"""

    model_config = ConfigDict(frozen=True)

    symbol: str = Field(min_length=1)
    interval: str = Field(min_length=1)
    open_time: datetime
    close_time: datetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float = Field(ge=0)

    @model_validator(mode="after")
    def validate_price_range_and_time(self) -> "Candle":
        """确保 K 线基本价格关系与时间顺序正确。"""
        if self.close_time <= self.open_time:
            raise ValueError("close_time 必须晚于 open_time")
        if self.high < max(self.open, self.close):
            raise ValueError("high 不得低于 open 或 close")
        if self.low > min(self.open, self.close):
            raise ValueError("low 不得高于 open 或 close")
        return self
