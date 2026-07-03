"""AI 识别 — 待补全 SKU 批量推断、超时/降级、SKU_Mapping 应用。

覆盖 tasks 8.1–8.4：
- ``submit``：把 ``inventory.apply_deduction`` 输出的 ``ai_candidates`` 批量交给
  LLM 推断 ``pattern/style/color/size``，结果写入 ``pending_ai.json``；任何
  LLM 异常（连接失败 / 超时 / 解析失败）→ 全部候选标记为 ``ai_unavailable``
  并追加 ``ai_unavailable`` 审计事件，调用方仍能拿到一个完整的建议列表。
- ``accept_ai_suggestion`` / ``reject_ai_suggestion`` / ``list_ai_suggestions``：
  审计 + 状态机维护，accept 写入 ``sku_mapping.json``（``inventory.apply_deduction``
  会在下一次扣减时自动应用此映射，task 8.4 的「SKU_Mapping 应用」环节已在
  task 5.3 中完成，此处不再修改 ``inventory.py``）。

设计要点：
- LLM 调用统一走 ``app.llm_client``（在 ``app.py`` 顶层用 OPENAI_API_KEY 初始化），
  延迟 import 以避免 Flask 启动期循环依赖。
- 超时由 OpenAI SDK 的 ``timeout=`` 参数兜底；无论同步阻塞或异常都会被外层
  ``try/except`` 捕获并降级到 ``ai_unavailable`` 路径。
- 去重：同一 ``(sku_code, attribute_set)`` 已有 ``pending`` 建议或已存在于
  ``sku_mapping`` 的，不再重复提交。
- 批大小：单次最多 50 条候选，避免 prompt 爆长 / token 超限。
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Optional

from data_processor import COLOR_MAP, VALID_SIZES
from inventory_errors import ErrorCode, InventoryError
from inventory_models import validate_sku_field
from inventory_store import InventoryStore

logger = logging.getLogger(__name__)


# 单批最多多少条候选送给 LLM；超过则切片多次调用
_BATCH_SIZE = 50
# 提示词中带的「已登记 SKU 样本」上限，避免 prompt 过长
_MAX_KNOWN_SKUS = 50
# COLOR_MAP 截取数量（颜色缩写表很长，采样即可）
_MAX_COLOR_HINTS = 30
# LLM 超时时间（秒）
_LLM_TIMEOUT_S = 30


def _now_ms() -> int:
    return int(time.time() * 1000)


# ---------------------------------------------------------------------------
# Prompt & LLM 调用
# ---------------------------------------------------------------------------


def _build_prompt(candidates: list[dict], known_skus: list[str]) -> list[dict]:
    """构造交给 LLM 的 system / user 消息对。

    包含：已登记 SKU 样本、颜色缩写映射表、合法尺码集合，以及候选列表。
    要求模型输出 ``{"results": [{index, pattern, style, color, size, confidence}]}``
    形式的 JSON（``response_format={"type": "json_object"}`` 强制约束）。
    """
    color_lines = "\n".join(
        f"  {k}={v}" for k, v in list(COLOR_MAP.items())[:_MAX_COLOR_HINTS]
    )
    sample_skus = known_skus[:_MAX_KNOWN_SKUS]
    sys_msg = (
        "你是 SKU 编码专家。根据原始 sku_code 与 attribute_set 推断 "
        "pattern/style/color/size 字段，输出严格的 JSON。"
    )
    user_lines = [
        "已登记 SKU 样本（style-color-size）：",
        f"  {', '.join(sample_skus) if sample_skus else '(无)'}",
        "",
        "颜色缩写表（部分）：",
        color_lines or "  (无)",
        "",
        f"合法尺码：{', '.join(sorted(VALID_SIZES))}",
        "",
        '请对以下候选推断字段，输出 JSON 格式 {"results": [{...}]}：',
        "每个结果包含 index, pattern (可空字符串), style, color, size, confidence (0-1)",
        "",
        "候选列表：",
    ]
    for i, c in enumerate(candidates):
        sku_code = str(c.get("sku_code", "") or "")
        attr_set = str(c.get("attribute_set", "") or "")
        user_lines.append(
            f"  {i}. sku_code='{sku_code}', attribute_set='{attr_set}'"
        )
    return [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": "\n".join(user_lines)},
    ]


def _call_llm(messages: list[dict], timeout_s: int = _LLM_TIMEOUT_S) -> list[dict]:
    """调用 LLM 并解析 JSON；任何异常/超时 → 返回 ``[]``。

    延迟 import ``app`` / ``config`` 避免：
      - Flask 启动期循环依赖（``app.py`` 顶部就 import 了一堆业务模块）
      - 单元测试中 monkeypatch ``app.llm_client`` 时被先一步绑定。
    """
    try:
        from app import llm_client  # type: ignore  # noqa: WPS433
        from config import LLM_MODEL  # noqa: WPS433
    except Exception as e:  # pragma: no cover - import 几乎不会失败
        logger.warning("LLM client import failed: %s", e)
        return []

    if llm_client is None:
        # 未配置 OPENAI_API_KEY 时 app.llm_client 为 None
        return []

    try:
        resp = llm_client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0.1,
            timeout=timeout_s,
        )
        content = resp.choices[0].message.content if resp.choices else ""
        if not content:
            return []
        data = json.loads(content)
    except Exception as e:
        logger.warning("LLM call/parse failed: %s", e)
        return []

    if not isinstance(data, dict):
        return []
    results = data.get("results", [])
    return results if isinstance(results, list) else []


# ---------------------------------------------------------------------------
# 公开 API
# ---------------------------------------------------------------------------


def submit(username: str, candidates: list[dict]) -> list[dict]:
    """对一批候选调用 LLM 推断，结果写入 ``pending_ai.json``。

    Args:
        username: 当前操作用户。
        candidates: ``inventory.apply_deduction`` 输出的 ``ai_candidates``，每项
            形如 ``{sku_code, attribute_set, quantity, source_date,
            source_category}``。

    Returns:
        新写入的建议 dict 列表（已遵循 ``PendingAI`` schema），可直接回给前端。

    去重：(sku_code, attribute_set) 已存在于 ``pending_ai`` 且 status=='pending'
    或已存在于 ``sku_mapping`` 的候选直接跳过。
    """
    if not candidates:
        return []

    store = InventoryStore(username)

    # --- 去重 -----------------------------------------------------------
    existing_pa = store.load_ai_suggestions()
    existing_pa_keys = {
        (s.get("original_sku_code", ""), s.get("original_attribute_set", ""))
        for s in existing_pa
        if isinstance(s, dict) and s.get("status") == "pending"
    }
    existing_mapping = store.load_sku_mapping()
    mapped_keys = set()
    for m in existing_mapping:
        if not isinstance(m, dict):
            continue
        key = m.get("key") or {}
        mapped_keys.add(
            (str(key.get("sku_code", "")), str(key.get("attribute_set", "")))
        )

    new_candidates: list[dict] = []
    seen_in_batch: set[tuple[str, str]] = set()
    for c in candidates:
        if not isinstance(c, dict):
            continue
        k = (str(c.get("sku_code", "") or ""), str(c.get("attribute_set", "") or ""))
        if k in existing_pa_keys or k in mapped_keys or k in seen_in_batch:
            continue
        seen_in_batch.add(k)
        new_candidates.append(c)

    if not new_candidates:
        return []

    # --- 已登记 SKU 样本（用于 prompt 提供上下文）-------------------------
    items = store.load_items()
    known_skus = []
    for it in items[:_MAX_KNOWN_SKUS]:
        if not isinstance(it, dict):
            continue
        style = str(it.get("style", "") or "")
        color = str(it.get("color", "") or "")
        size = str(it.get("size", "") or "")
        known_skus.append(f"{style}-{color}-{size}")

    # --- 分批调用 LLM 并组装建议 -----------------------------------------
    new_suggestions: list[dict] = []
    any_unavailable = False
    now = _now_ms()

    for batch_start in range(0, len(new_candidates), _BATCH_SIZE):
        batch = new_candidates[batch_start : batch_start + _BATCH_SIZE]
        prompt = _build_prompt(batch, known_skus)
        llm_results = _call_llm(prompt)

        # 把模型返回的结果按 index 索引；缺失项视为 ai_unavailable
        result_by_idx: dict[int, dict] = {}
        for r in llm_results:
            if not isinstance(r, dict):
                continue
            try:
                idx = int(r.get("index"))
            except (TypeError, ValueError):
                continue
            result_by_idx[idx] = r

        for j, c in enumerate(batch):
            r = result_by_idx.get(j)
            if r:
                conf_raw = r.get("confidence", 0.5)
                try:
                    conf = float(conf_raw)
                except (TypeError, ValueError):
                    conf = 0.5
                # 限制到 [0, 1]
                if conf < 0.0:
                    conf = 0.0
                elif conf > 1.0:
                    conf = 1.0
                inferred = {
                    "pattern": str(r.get("pattern", "") or ""),
                    "style": str(r.get("style", "") or ""),
                    "color": str(r.get("color", "") or ""),
                    "size": str(r.get("size", "") or ""),
                }
                status = "pending"
            else:
                inferred = {"pattern": "", "style": "", "color": "", "size": ""}
                conf = 0.0
                status = "ai_unavailable"
                any_unavailable = True

            new_suggestions.append(
                {
                    "id": uuid.uuid4().hex,
                    "original_sku_code": str(c.get("sku_code", "") or ""),
                    "original_attribute_set": str(c.get("attribute_set", "") or ""),
                    "inferred": inferred,
                    "confidence": conf,
                    "status": status,
                    "source_date": str(c.get("source_date", "") or ""),
                    "source_category": str(c.get("source_category", "") or ""),
                    "quantity": int(c.get("quantity", 0) or 0),
                    "created_at": now,
                }
            )

    # --- 写入 + 审计 ----------------------------------------------------
    with store.lock():
        all_pa = store.load_ai_suggestions()
        all_pa.extend(new_suggestions)
        store.save_ai_suggestions(all_pa)
        if any_unavailable:
            store.append_audit(
                {
                    "event_id": uuid.uuid4().hex,
                    "event_type": "ai_unavailable",
                    "timestamp": _now_ms(),
                    "operator": username,
                    "reason": "LLM call failed or timed out",
                }
            )

    return new_suggestions


def list_ai_suggestions(username: str) -> list:
    """返回当前所有待确认 / 已拒绝 / ai_unavailable 建议（持久层原样）。"""
    return InventoryStore(username).load_ai_suggestions()


def accept_ai_suggestion(
    username: str,
    sugg_id: str,
    override: Optional[dict] = None,
) -> dict:
    """接受一条 AI 建议，写入 ``sku_mapping.json``。

    - 若提供 ``override``，以 override 字段为准（缺省字段回退到 inferred）；
      否则直接使用 ``inferred``。
    - 校验 ``style/color/size`` 必填、``pattern`` 可选；任一字段非法 → 抛
      ``InventoryError``（``INVALID_SKU_FIELD`` / ``MISSING_REQUIRED_FIELD``）。
    - 写映射、移除原建议、追加 ``ai_accept`` 审计三步在同一把锁内完成。

    Returns:
        新写入的 SKUMapping dict。
    """
    store = InventoryStore(username)
    with store.lock():
        suggestions = store.load_ai_suggestions()
        idx = next(
            (i for i, s in enumerate(suggestions) if isinstance(s, dict) and s.get("id") == sugg_id),
            None,
        )
        if idx is None:
            raise InventoryError(
                ErrorCode.SUGGESTION_NOT_FOUND,
                f"suggestion {sugg_id} not found",
            )

        sugg = suggestions[idx]
        inferred = sugg.get("inferred") or {}
        if not isinstance(inferred, dict):
            inferred = {}

        if isinstance(override, dict):
            mapped = {
                "pattern": override.get("pattern", inferred.get("pattern", "")) or "",
                "style": override.get("style", inferred.get("style", "")),
                "color": override.get("color", inferred.get("color", "")),
                "size": override.get("size", inferred.get("size", "")),
            }
        else:
            mapped = {
                "pattern": inferred.get("pattern", "") or "",
                "style": inferred.get("style", ""),
                "color": inferred.get("color", ""),
                "size": inferred.get("size", ""),
            }

        # 字段校验（pattern 可选、其他必填）
        mapped["pattern"] = validate_sku_field(
            "pattern", mapped.get("pattern", "") or "", required=False
        )
        mapped["style"] = validate_sku_field(
            "style", mapped.get("style", ""), required=True
        )
        mapped["color"] = validate_sku_field(
            "color", mapped.get("color", ""), required=True
        )
        mapped["size"] = validate_sku_field(
            "size", mapped.get("size", ""), required=True
        )

        new_mapping = {
            "id": uuid.uuid4().hex,
            "key": {
                "sku_code": str(sugg.get("original_sku_code", "") or ""),
                "attribute_set": str(sugg.get("original_attribute_set", "") or ""),
            },
            "mapped": mapped,
            "source": "ai_accepted",
            "created_at": _now_ms(),
        }

        mappings = store.load_sku_mapping()
        mappings.append(new_mapping)
        store.save_sku_mapping(mappings)

        # 移除已接受的建议
        suggestions.pop(idx)
        store.save_ai_suggestions(suggestions)

        store.append_audit(
            {
                "event_id": uuid.uuid4().hex,
                "event_type": "ai_accept",
                "timestamp": _now_ms(),
                "operator": username,
                "sku": mapped,
                "reason": f"accepted suggestion {sugg_id}",
            }
        )

    return new_mapping


def reject_ai_suggestion(username: str, sugg_id: str) -> dict:
    """拒绝一条 AI 建议；将其状态置为 ``user_rejected`` 并追加 ``ai_reject`` 审计。"""
    store = InventoryStore(username)
    with store.lock():
        suggestions = store.load_ai_suggestions()
        idx = next(
            (i for i, s in enumerate(suggestions) if isinstance(s, dict) and s.get("id") == sugg_id),
            None,
        )
        if idx is None:
            raise InventoryError(
                ErrorCode.SUGGESTION_NOT_FOUND,
                f"suggestion {sugg_id} not found",
            )

        suggestions[idx]["status"] = "user_rejected"
        store.save_ai_suggestions(suggestions)

        store.append_audit(
            {
                "event_id": uuid.uuid4().hex,
                "event_type": "ai_reject",
                "timestamp": _now_ms(),
                "operator": username,
                "reason": f"rejected suggestion {sugg_id}",
            }
        )

    return {"success": True, "id": sugg_id}


__all__ = [
    "submit",
    "list_ai_suggestions",
    "accept_ai_suggestion",
    "reject_ai_suggestion",
]
