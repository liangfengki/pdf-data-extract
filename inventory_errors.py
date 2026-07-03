"""错误码枚举 ErrorCode 与 InventoryError 异常类。

本模块定义库存统计（inventory-tracking）全部 26 个错误码，前后端共享。
错误响应遵循需求 R15.3/R15.4/R15.5/R15.6：
- message 长度 ≤ 256 字符
- 自动脱敏：移除 `File "`、`/Users/`、`/home/`、`Traceback`、`Flask/`、`Python 3.` 等敏感片段
- 不泄露堆栈、绝对路径、框架版本、模块名

用法示例
--------

    from inventory_errors import ErrorCode, InventoryError

    # 直接用枚举构造
    raise InventoryError(ErrorCode.ITEM_NOT_FOUND, "item_id=abc 不存在")

    # 使用字符串 code 构造（兼容反序列化场景）
    err = InventoryError("INVENTORY_QTY_OUT_OF_RANGE",
                        "on_hand_qty 超出范围",
                        field="on_hand_qty")
    assert err.status == 400
    assert err.to_dict() == {
        "error": {
            "code": "INVENTORY_QTY_OUT_OF_RANGE",
            "message": "on_hand_qty 超出范围",
            "field": "on_hand_qty",
        }
    }

    # message 自动截断 + 脱敏
    err = InventoryError(ErrorCode.DEDUCTION_FAILED,
                        'Traceback File "/Users/alice/app.py"...' * 20)
    assert len(err.message) <= 256
    assert '/Users/' not in err.message
"""

from __future__ import annotations

from enum import Enum
from typing import Optional, Union


# ---------------------------------------------------------------------------
# ErrorCode 枚举（覆盖 design §9 全部 26 个错误码）
# ---------------------------------------------------------------------------

class ErrorCode(str, Enum):
    """库存统计错误码，继承 ``str`` 方便直接序列化为 JSON 字符串。"""

    # --- 4xx 输入/业务校验 ------------------------------------------------
    INVENTORY_ITEM_EXISTS = "INVENTORY_ITEM_EXISTS"
    ITEM_NOT_FOUND = "ITEM_NOT_FOUND"
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    INVALID_INVENTORY_INPUT = "INVALID_INVENTORY_INPUT"
    INVALID_SKU_FIELD = "INVALID_SKU_FIELD"
    INVENTORY_QTY_OUT_OF_RANGE = "INVENTORY_QTY_OUT_OF_RANGE"
    INVALID_THRESHOLD = "INVALID_THRESHOLD"
    INVALID_FILTER_PARAM = "INVALID_FILTER_PARAM"
    EVENT_NOT_FOUND = "EVENT_NOT_FOUND"
    EVENT_NOT_REVERSIBLE = "EVENT_NOT_REVERSIBLE"
    PENDING_NOT_FOUND = "PENDING_NOT_FOUND"
    SUGGESTION_NOT_FOUND = "SUGGESTION_NOT_FOUND"
    INVALID_SHOP_MODE = "INVALID_SHOP_MODE"
    ALLOCATION_MISMATCH = "ALLOCATION_MISMATCH"
    SHOP_MODE_SWITCH_IN_PROGRESS = "SHOP_MODE_SWITCH_IN_PROGRESS"
    IMPORT_FAILED = "IMPORT_FAILED"
    IMPORT_SCHEMA_MISMATCH = "IMPORT_SCHEMA_MISMATCH"
    ALREADY_ACTIVATED = "ALREADY_ACTIVATED"

    # --- 认证 -------------------------------------------------------------
    UNAUTHORIZED = "UNAUTHORIZED"

    # --- 5xx 服务端 -------------------------------------------------------
    DEDUCTION_FAILED = "DEDUCTION_FAILED"
    AUDIT_WRITE_FAILED = "AUDIT_WRITE_FAILED"
    REVERSE_FAILED = "REVERSE_FAILED"
    ALERT_RECALC_FAILED = "ALERT_RECALC_FAILED"

    # --- 2xx 非错误状态（以 code 形式返回给前端用于分支判断） --------------
    ALREADY_APPLIED = "ALREADY_APPLIED"
    PRE_ACTIVATION = "PRE_ACTIVATION"
    PERFORMANCE_LIMIT_EXCEEDED = "PERFORMANCE_LIMIT_EXCEEDED"


# ---------------------------------------------------------------------------
# 默认 HTTP 状态映射
# ---------------------------------------------------------------------------

_DEFAULT_STATUS: dict[ErrorCode, int] = {
    # 2xx
    ErrorCode.ALREADY_APPLIED: 200,
    ErrorCode.PRE_ACTIVATION: 200,
    ErrorCode.PERFORMANCE_LIMIT_EXCEEDED: 200,
    # 4xx
    ErrorCode.MISSING_REQUIRED_FIELD: 400,
    ErrorCode.INVALID_INVENTORY_INPUT: 400,
    ErrorCode.INVALID_SKU_FIELD: 400,
    ErrorCode.INVENTORY_QTY_OUT_OF_RANGE: 400,
    ErrorCode.INVALID_THRESHOLD: 400,
    ErrorCode.INVALID_FILTER_PARAM: 400,
    ErrorCode.EVENT_NOT_REVERSIBLE: 400,
    ErrorCode.INVALID_SHOP_MODE: 400,
    ErrorCode.ALLOCATION_MISMATCH: 400,
    ErrorCode.IMPORT_FAILED: 400,
    ErrorCode.IMPORT_SCHEMA_MISMATCH: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.ITEM_NOT_FOUND: 404,
    ErrorCode.EVENT_NOT_FOUND: 404,
    ErrorCode.PENDING_NOT_FOUND: 404,
    ErrorCode.SUGGESTION_NOT_FOUND: 404,
    ErrorCode.INVENTORY_ITEM_EXISTS: 409,
    ErrorCode.SHOP_MODE_SWITCH_IN_PROGRESS: 409,
    ErrorCode.ALREADY_ACTIVATED: 409,
    # 5xx
    ErrorCode.DEDUCTION_FAILED: 500,
    ErrorCode.AUDIT_WRITE_FAILED: 500,
    ErrorCode.REVERSE_FAILED: 500,
    ErrorCode.ALERT_RECALC_FAILED: 500,
}


def default_status(code: Union[ErrorCode, str]) -> int:
    """返回错误码对应的默认 HTTP 状态；未知 code 回退到 500。"""
    if isinstance(code, str) and not isinstance(code, ErrorCode):
        try:
            code = ErrorCode(code)
        except ValueError:
            return 500
    return _DEFAULT_STATUS.get(code, 500)


# ---------------------------------------------------------------------------
# message 脱敏与截断
# ---------------------------------------------------------------------------

_MAX_MESSAGE_LENGTH = 256

# 这些子串一旦出现就整体移除，避免泄露堆栈、绝对路径、框架与解释器版本
_REDACT_SUBSTRINGS: tuple[str, ...] = (
    'File "',
    "/Users/",
    "/home/",
    "Traceback",
    "Flask/",
    "Python 3.",
)


def _sanitize_message(msg: str) -> str:
    """清理错误消息：移除敏感子串并截断到 256 字符。

    规则（对应 R15.3/R15.4）：
    1. 输入非字符串转为字符串
    2. 逐条删除 ``_REDACT_SUBSTRINGS`` 列表中的子串
    3. 折叠脱敏后产生的多余空白
    4. 截断到 ``_MAX_MESSAGE_LENGTH`` 字符
    """
    if msg is None:
        return ""
    if not isinstance(msg, str):
        msg = str(msg)

    cleaned = msg
    for needle in _REDACT_SUBSTRINGS:
        if needle in cleaned:
            cleaned = cleaned.replace(needle, "")

    # 折叠脱敏后可能产生的连续空白，保持可读
    if "  " in cleaned:
        cleaned = " ".join(cleaned.split())

    if len(cleaned) > _MAX_MESSAGE_LENGTH:
        cleaned = cleaned[:_MAX_MESSAGE_LENGTH]

    return cleaned


# ---------------------------------------------------------------------------
# InventoryError 异常
# ---------------------------------------------------------------------------

class InventoryError(Exception):
    """库存统计统一异常。

    属性
    ----
    code : str
        错误码字符串（来自 :class:`ErrorCode` 枚举值）。
    message : str
        已脱敏并截断（≤256 字符）的用户可见消息。
    field : Optional[str]
        触发错误的字段名，仅在输入校验类错误中有意义。
    status : int
        建议返回的 HTTP 状态码。
    """

    __slots__ = ("code", "message", "field", "status")

    def __init__(
        self,
        code: Union[ErrorCode, str],
        message: str = "",
        field: Optional[str] = None,
        status: Optional[int] = None,
    ) -> None:
        if isinstance(code, ErrorCode):
            code_str = code.value
            resolved_status = status if status is not None else default_status(code)
        else:
            code_str = str(code)
            resolved_status = status if status is not None else default_status(code_str)

        self.code = code_str
        self.message = _sanitize_message(message)
        self.field = field
        self.status = resolved_status

        # Exception.args 仍保留原样以便调试
        super().__init__(self.code, self.message)

    def to_dict(self) -> dict:
        """返回契约化的错误响应字典 ``{"error": {"code", "message", "field"?}}``。"""
        payload: dict = {"code": self.code, "message": self.message}
        if self.field is not None:
            payload["field"] = self.field
        return {"error": payload}

    def __repr__(self) -> str:  # pragma: no cover - 仅调试用
        return (
            f"InventoryError(code={self.code!r}, status={self.status}, "
            f"field={self.field!r}, message={self.message!r})"
        )


__all__ = [
    "ErrorCode",
    "InventoryError",
    "default_status",
]
