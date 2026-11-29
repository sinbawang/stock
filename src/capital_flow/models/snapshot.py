"""Standardized capital-flow snapshot input model."""

from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict

from .common import MarketCode


class CapitalFlowSnapshot(BaseModel):
    """A standardized capital-flow snapshot for one symbol and one trade date."""

    model_config = ConfigDict(extra="ignore")

    symbol: str
    name: str
    market: MarketCode
    trade_date: date
    source: str
    updated_at: datetime

    turnover: Optional[float] = None
    turnover_rate: Optional[float] = None
    volume_ratio: Optional[float] = None
    amount_ratio_5d: Optional[float] = None

    main_net_inflow: Optional[float] = None
    main_net_inflow_3d: Optional[float] = None
    main_net_inflow_5d: Optional[float] = None
    main_net_inflow_10d: Optional[float] = None
    super_large_net_inflow: Optional[float] = None
    large_order_net_inflow: Optional[float] = None
    medium_order_net_inflow: Optional[float] = None
    small_order_net_inflow: Optional[float] = None
    # 市值归一化的资金强度（主力净流入 / 当日成交额），便于跨标的横向比较。
    main_inflow_turnover_ratio: Optional[float] = None

    northbound_holding_change: Optional[float] = None
    margin_balance_change: Optional[float] = None
    # 融资买入额及其占成交额比，衡量杠杆资金当日参与强度。
    financing_buy: Optional[float] = None
    financing_buy_ratio: Optional[float] = None

    # 龙虎榜 / 大宗交易由布尔事件标记升级为带符号量级（席位净买额、大宗成交额与折溢率）。
    dragon_tiger_net_buy: Optional[float] = None
    dragon_tiger_net_buy_ratio: Optional[float] = None
    block_trade_turnover: Optional[float] = None
    block_trade_premium_ratio: Optional[float] = None

    southbound_net_buy: Optional[float] = None
    southbound_net_buy_3d: Optional[float] = None
    southbound_net_buy_5d: Optional[float] = None
    southbound_net_buy_10d: Optional[float] = None
    southbound_holding_change: Optional[float] = None
    southbound_holding_change_5d: Optional[float] = None
    southbound_holding_change_10d: Optional[float] = None
    short_sell_ratio: Optional[float] = None
    short_sell_turnover: Optional[float] = None

    dragon_tiger_flag: bool = False
    block_trade_flag: bool = False
    notes: Optional[str] = None
    raw_payload_ref: Optional[str] = None