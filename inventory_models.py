"""数据模型 — Inventory_Item / Audit_Event / Pending / SKU_Mapping / Settings / Pre_Activation 的 dataclass 与校验。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict, fields
from enum import Enum
from typing import Any, Optional, Union


class ShopMode(str, Enum):
    """店铺模式：按店铺独立库存 / 跨店铺共享库存。"""

    PER_SHOP = "per_shop"
    SHARED = "shared"


@dataclass
class InventoryItem:
    """库存条目 dataclass。

    字段校验在 `validate_item` (task 2.4) 中集中处理，本类不做校验。
    通过 `to_dict` / `from_dict` 保证 JSON 序列化往返（Property 19 依赖）。
    """

    id: str = ""
    pattern: str = ""
    style: str = ""
    color: str = ""
    size: str = ""
    source_category: str = ""
    on_hand_qty: int = 0
    production_qty: int = 0
    threshold: int = 0
    alert_level: str = "normal"
    created_at: int = 0
    updated_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        """序列化为 dict，pattern=None 归一化为空字符串。"""
        data = asdict(self)
        if data.get("pattern") is None:
            data["pattern"] = ""
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InventoryItem":
        """从 dict 构造 InventoryItem；忽略未知字段，缺省字段用默认值。"""
        if not isinstance(data, dict):
            raise TypeError(f"InventoryItem.from_dict expects dict, got {type(data).__name__}")
        known = {f.name for f in fields(cls)}
        kwargs = {k: v for k, v in data.items() if k in known}
        if kwargs.get("pattern") is None:
            kwargs["pattern"] = ""
        return cls(**kwargs)


def _normalize_pattern(pattern: Any) -> str:
    """pattern=None / "" 归一化为 ""。"""
    if pattern is None:
        return ""
    return str(pattern)


def _get_field(item: Union["InventoryItem", dict], name: str, default: Any = "") -> Any:
    """从 InventoryItem 或 dict 统一取字段值。"""
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def extract_key(
    item: Union["InventoryItem", dict],
    shop_mode: Union[ShopMode, str] = ShopMode.PER_SHOP,
) -> tuple[str, ...]:
    """提取库存主键。

    per_shop 模式：返回 5 元组 (pattern, style, color, size, source_category)
    shared   模式：返回 4 元组 (pattern, style, color, size)

    归一化规则：
      - pattern=None 或 pattern="" → ""
      - 其他字段缺失按空字符串处理
      - 接受 InventoryItem 或 dict
    """
    pattern = _normalize_pattern(_get_field(item, "pattern", ""))
    style = str(_get_field(item, "style", "") or "")
    color = str(_get_field(item, "color", "") or "")
    size = str(_get_field(item, "size", "") or "")

    mode_value = shop_mode.value if isinstance(shop_mode, ShopMode) else str(shop_mode)
    if mode_value == ShopMode.SHARED.value:
        return (pattern, style, color, size)

    source_category = str(_get_field(item, "source_category", "") or "")
    return (pattern, style, color, size, source_category)


def recalc_alert_level(on_hand_qty: int, threshold: int) -> str:
    """根据现有数量与阈值计算预警等级。

    偏序 out > low > normal：
      - qty <= 0              → "out"
      - 0 < qty <= threshold  → "low"
      - qty > threshold       → "normal"
    """
    if on_hand_qty <= 0:
        return "out"
    if on_hand_qty <= threshold:
        return "low"
    return "normal"


__all__ = [
    "ShopMode",
    "InventoryItem",
    "extract_key",
    "recalc_alert_level",
    "AuditEventType",
    "AuditEvent",
    "PendingRegistration",
    "PendingAI",
    "SKUMapping",
    "Settings",
    "PreActivation",
    "validate_qty",
    "validate_threshold",
    "validate_sku_field",
    "validate_item",
]


# ---------------------------------------------------------------------------
# Section 4.3–4.8 辅助数据类
# ---------------------------------------------------------------------------
# 通用 helper：
#   - `_dc_to_dict(obj, skip_none)`：dataclass → dict；可选跳过 None 值以保持紧凑 JSON。
#   - `_dc_from_dict(cls, data)`：dict → dataclass；忽略未知字段；缺省字段使用默认值。
# 这两个 helper 保证 `from_dict(to_dict(x)).to_dict() == x.to_dict()` 的 JSON 往返相等性
# (设计 §6 Property 19 依赖)。


def _dc_to_dict(obj: Any, skip_none: bool = True) -> dict[str, Any]:
    """Convert a dataclass to dict. Optionally skip fields whose value is None."""
    data = asdict(obj)
    if skip_none:
        data = {k: v for k, v in data.items() if v is not None}
    return data


def _dc_from_dict(cls: type, data: dict[str, Any]):
    """Construct a dataclass from a dict, ignoring unknown keys."""
    if not isinstance(data, dict):
        raise TypeError(f"{cls.__name__}.from_dict expects dict, got {type(data).__name__}")
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in known})


class AuditEventType(str, Enum):
    """审计事件类型枚举（design §4.3）。

    以字符串子类形式定义便于直接 JSON 序列化与字符串比较。
    实际 `AuditEvent.event_type` 字段类型为 `str` 以支持 forward-compat 的新增类型。
    """

    AUTO_DEDUCT = "auto_deduct"
    MANUAL_ADJUST = "manual_adjust"
    CREATE = "create"
    DELETE = "delete"
    REVERSE = "reverse"
    PENDING_REGISTRATION = "pending_registration"
    REGISTER_PENDING = "register_pending"
    AI_ACCEPT = "ai_accept"
    AI_REJECT = "ai_reject"
    MERGE = "merge"
    AUTO_SPLIT = "auto_split"
    MANUAL_SPLIT = "manual_split"
    ACTIVATE = "activate"
    ACTIVATE_HISTORICAL = "activate_historical"
    CROSS_USER_ACCESS_ATTEMPTED = "cross_user_access_attempted"
    AI_UNAVAILABLE = "ai_unavailable"
    AI_TABLE_IMPORT = "ai_table_import"
    WARNING_MULTI_MATCH = "warning_multi_match"


@dataclass
class AuditEvent:
    """审计事件 dataclass（design §4.3）。

    不同 `event_type` 对应不同必填字段；本 dataclass 对所有可选字段使用 `None`
    默认值，`to_dict(skip_none=True)` 只输出实际填写过的字段，保证 JSONL 每行紧凑。
    字段类型校验集中在 task 2.4 `validate_*` 中。
    """

    event_id: str = ""
    event_type: str = ""
    idempotency_key: Optional[str] = None
    item_id: Optional[str] = None
    sku: Optional[dict] = None
    quantity_delta: Optional[int] = None
    old_value: Optional[dict] = None
    new_value: Optional[dict] = None
    affected_items: Optional[list] = None
    total_qty_deducted: Optional[int] = None
    unmatched_count: Optional[int] = None
    pending_registration_count: Optional[int] = None
    source_date: Optional[str] = None
    source_category: Optional[str] = None
    alert_changes: Optional[list] = None
    reason: Optional[str] = None
    timestamp: int = 0
    operator: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSONL 序列化：省略 None 字段以保持日志紧凑。"""
        return _dc_to_dict(self, skip_none=True)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AuditEvent":
        return _dc_from_dict(cls, data)


@dataclass
class PendingRegistration:
    """待登记 SKU（design §4.4）。"""

    id: str = ""
    sku: dict = field(default_factory=dict)
    on_hand_qty: Optional[int] = None
    accumulated_order_qty: int = 0
    first_seen_at: int = 0
    last_seen_at: int = 0
    sources: list = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _dc_to_dict(self, skip_none=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PendingRegistration":
        return _dc_from_dict(cls, data)


@dataclass
class PendingAI:
    """待确认 SKU（design §4.5）。"""

    id: str = ""
    original_sku_code: str = ""
    original_attribute_set: str = ""
    inferred: dict = field(default_factory=dict)
    confidence: float = 0.0
    status: str = "pending"
    source_date: str = ""
    source_category: str = ""
    quantity: int = 0
    created_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _dc_to_dict(self, skip_none=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PendingAI":
        return _dc_from_dict(cls, data)


@dataclass
class SKUMapping:
    """AI 接受 / 手动录入的 SKU 映射（design §4.6）。"""

    id: str = ""
    key: dict = field(default_factory=dict)
    mapped: dict = field(default_factory=dict)
    source: str = "ai_accepted"
    created_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _dc_to_dict(self, skip_none=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SKUMapping":
        return _dc_from_dict(cls, data)


@dataclass
class Settings:
    """用户级设置（design §4.7）。

    `activation_time is None` 表示尚未激活；`shop_mode_pending_split` 非 None
    代表店铺模式切换过程中的分配待定状态，会阻塞所有写操作。
    """

    shop_mode: str = "per_shop"
    default_threshold: int = 0
    activation_time: Optional[int] = None
    shop_mode_pending_split: Optional[dict] = None
    shop_mode_switched_at: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        # 保留 None 字段以显式表达「未激活」/「无待定切分」状态
        return _dc_to_dict(self, skip_none=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        return _dc_from_dict(cls, data)


@dataclass
class PreActivation:
    """Pre-activation 文件标记集合（design §4.8）。"""

    files: list = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _dc_to_dict(self, skip_none=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PreActivation":
        return _dc_from_dict(cls, data)


# ---------------------------------------------------------------------------
# Section 2.4 字段校验函数
# ---------------------------------------------------------------------------
# 覆盖需求 R1.4 / R3.4 / R3.6 / R15.1 / R15.2：
#   - 非法输入抛 InventoryError 并附带 ErrorCode + field
#   - 字段长度 > 64 / 含 ASCII 控制字符（含 \n \r \t）→ 拒绝
#   - bool 不视为 int（Python 中 isinstance(True, int) 为 True，需额外排除）
# 导入写在模块顶层以避免循环依赖（inventory_errors 仅依赖 stdlib）。

from inventory_errors import ErrorCode, InventoryError  # noqa: E402

# ASCII 控制字符集合：codepoint < 0x20（含 \t=0x09 \n=0x0A \r=0x0D）或 == 0x7F
_ASCII_CONTROL_CHARS: frozenset[str] = frozenset(
    chr(c) for c in list(range(0x00, 0x20)) + [0x7F]
)

_MAX_SKU_FIELD_LEN = 64
_MIN_INT32 = -(2 ** 31)
_MAX_INT32 = (2 ** 31) - 1
_MAX_THRESHOLD = 999_999_999

_REQUIRED_SKU_FIELDS: tuple[str, ...] = ("style", "color", "size", "source_category")


def _is_strict_int(value: Any) -> bool:
    """True 当且仅当 value 是 int 且不是 bool。

    Python 中 `isinstance(True, int)` 为 True，但库存数量 / 阈值不应接受布尔值。
    """
    return isinstance(value, int) and not isinstance(value, bool)


def validate_qty(value: Any, field_name: str = "on_hand_qty") -> int:
    """校验库存数量，返回 int。

    规则：
      - 非 int 或 bool → ``INVENTORY_QTY_OUT_OF_RANGE``
      - 超出 int32 范围 ``[-2^31, 2^31-1]`` → ``INVENTORY_QTY_OUT_OF_RANGE``

    Raises:
        InventoryError: code=``INVENTORY_QTY_OUT_OF_RANGE``, field=``field_name``
    """
    if not _is_strict_int(value):
        raise InventoryError(
            ErrorCode.INVENTORY_QTY_OUT_OF_RANGE,
            f"{field_name} must be an integer",
            field=field_name,
        )
    if value < _MIN_INT32 or value > _MAX_INT32:
        raise InventoryError(
            ErrorCode.INVENTORY_QTY_OUT_OF_RANGE,
            f"{field_name} is out of int32 range",
            field=field_name,
        )
    return value


def validate_threshold(value: Any, field_name: str = "threshold") -> int:
    """校验阈值，返回 int。

    规则：
      - 非 int 或 bool → ``INVALID_THRESHOLD``
      - < 0 或 > 999_999_999 → ``INVALID_THRESHOLD``
    """
    if not _is_strict_int(value):
        raise InventoryError(
            ErrorCode.INVALID_THRESHOLD,
            f"{field_name} must be a non-negative integer",
            field=field_name,
        )
    if value < 0 or value > _MAX_THRESHOLD:
        raise InventoryError(
            ErrorCode.INVALID_THRESHOLD,
            f"{field_name} is out of range",
            field=field_name,
        )
    return value


def validate_sku_field(name: str, value: Any, required: bool = True) -> str:
    """校验 SKU 文本字段，返回清洁字符串。

    规则：
      - ``required=True`` 且 value 为 ``None`` 或空串 → ``MISSING_REQUIRED_FIELD``
      - ``required=False`` 且 value 为 ``None`` → 返回 ``""``
      - 非 str → ``INVALID_SKU_FIELD``
      - 长度 > 64 → ``INVALID_SKU_FIELD``
      - 含 ASCII 控制字符（含 ``\\n`` ``\\r`` ``\\t``）→ ``INVALID_SKU_FIELD``
    """
    if value is None:
        if required:
            raise InventoryError(
                ErrorCode.MISSING_REQUIRED_FIELD,
                f"{name} is required",
                field=name,
            )
        return ""

    if not isinstance(value, str):
        raise InventoryError(
            ErrorCode.INVALID_SKU_FIELD,
            f"{name} must be a string",
            field=name,
        )

    if value == "":
        if required:
            raise InventoryError(
                ErrorCode.MISSING_REQUIRED_FIELD,
                f"{name} is required",
                field=name,
            )
        return ""

    if len(value) > _MAX_SKU_FIELD_LEN:
        raise InventoryError(
            ErrorCode.INVALID_SKU_FIELD,
            f"{name} exceeds max length {_MAX_SKU_FIELD_LEN}",
            field=name,
        )

    for ch in value:
        if ch in _ASCII_CONTROL_CHARS:
            raise InventoryError(
                ErrorCode.INVALID_SKU_FIELD,
                f"{name} contains a control character",
                field=name,
            )

    return value


def validate_item(payload: dict) -> dict:
    """校验创建/更新库存项的 payload，返回规范化后的 dict。

    返回字段：``pattern / style / color / size / source_category / on_hand_qty / threshold``
    （不含 ``id`` / ``created_at`` / ``updated_at``，由调用方补充）。

    Raises:
        InventoryError: 任一字段非法 → 对应错误码 + field。
    """
    if not isinstance(payload, dict):
        raise InventoryError(
            ErrorCode.INVALID_INVENTORY_INPUT,
            "payload must be a dict",
        )

    # 必填字段预检：None / 缺失 / 空串 → MISSING_REQUIRED_FIELD
    # (`validate_sku_field(required=True)` 本身会检查，这里显式处理「键不存在」)
    for f in _REQUIRED_SKU_FIELDS:
        if f not in payload or payload[f] is None or payload[f] == "":
            raise InventoryError(
                ErrorCode.MISSING_REQUIRED_FIELD,
                f"{f} is required",
                field=f,
            )

    return {
        "pattern": validate_sku_field(
            "pattern", payload.get("pattern", ""), required=False
        ),
        "style": validate_sku_field("style", payload["style"], required=True),
        "color": validate_sku_field("color", payload["color"], required=True),
        "size": validate_sku_field("size", payload["size"], required=True),
        "source_category": validate_sku_field(
            "source_category", payload["source_category"], required=True
        ),
        "on_hand_qty": validate_qty(payload.get("on_hand_qty", 0)),
        "production_qty": validate_qty(payload.get("production_qty", 0), "production_qty"),
        "threshold": validate_threshold(payload.get("threshold", 0)),
    }
