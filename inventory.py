"""业务逻辑 — CRUD、扣减流程、阈值重算、店铺模式切换、逆向补回、激活流程。

本模块实现需求 R1/R3/R6/R11/R13/R14 相关的库存基本操作（任务 5.1/5.2）：

- ``create_item`` / ``update_item`` / ``delete_item``：库存条目 CRUD，写入前
  重算 ``alert_level``，写入后追加对应审计事件。
- ``list_items``：筛选 + 分页 + ``updated_at`` 倒序。
- ``get_summary``：概览聚合（含 pending 数量）。
- ``_apply_alert_level``：调用 ``inventory_models.recalc_alert_level``，失败
  抛 ``ALERT_RECALC_FAILED`` 供上层回滚（R11.5）。

并发 / 原子性契约：所有写路径通过 ``InventoryStore.lock()`` 跨进程 + 进程内
锁；写入前 ``store.load_items()`` 获取最新快照，失败时因未调用 ``save_items``
而磁盘状态保持不变（R1.7 / R2.9）。
"""

from __future__ import annotations

import copy
import gzip
import json
import math
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import data_processor  # 现有模块：提供 flatten_items / COLOR_MAP / VALID_SIZES

from config import get_user_dirs
from inventory_errors import ErrorCode, InventoryError
from inventory_models import (
    ShopMode,
    extract_key,
    recalc_alert_level,
    validate_item,
    validate_qty,
    validate_threshold,
)
from inventory_store import InventoryStore


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_ALLOWED_ALERT_LEVELS: tuple[str, ...] = ("normal", "low", "out")
_KEYWORD_MIN, _KEYWORD_MAX = 1, 50
_FILTER_TEXT_MAX = 64
_PAGE_MIN = 1
_PAGE_SIZE_MIN, _PAGE_SIZE_MAX = 1, 500

_UPDATABLE_FIELDS: frozenset[str] = frozenset({"on_hand_qty", "production_qty", "threshold", "reason"})


# ---------------------------------------------------------------------------
# 通用 helper
# ---------------------------------------------------------------------------


def _now_ms() -> int:
    return int(time.time() * 1000)


def _make_audit(event_type: str, operator: str, **kw: Any) -> dict:
    """构造审计事件字典；``None`` 值字段会被过滤掉以保持 JSONL 紧凑。"""
    ev: dict = {
        "event_id": uuid.uuid4().hex,
        "event_type": event_type,
        "timestamp": _now_ms(),
        "operator": operator,
    }
    for k, v in kw.items():
        if v is not None:
            ev[k] = v
    return ev


def _apply_alert_level(item: dict) -> dict:
    """重算并设置 ``item['alert_level']``。

    失败（``recalc_alert_level`` 抛任何异常）→ ``ALERT_RECALC_FAILED``，由
    调用方在锁内决定回滚策略。返回原 ``item`` 以便链式调用。
    """
    try:
        item["alert_level"] = recalc_alert_level(
            item["on_hand_qty"], item["threshold"]
        )
    except Exception as e:  # noqa: BLE001 — 任何异常都转换为领域错误码
        raise InventoryError(
            ErrorCode.ALERT_RECALC_FAILED,
            f"alert recalc failed: {e}",
        )
    return item


def _load_shop_mode(store: InventoryStore) -> str:
    """读取当前店铺模式；未激活时返回 ``per_shop`` 默认值。"""
    settings = store.load_settings()
    mode = settings.get("shop_mode", ShopMode.PER_SHOP.value)
    return mode if mode in (ShopMode.PER_SHOP.value, ShopMode.SHARED.value) else ShopMode.PER_SHOP.value


def _check_blocked(store: InventoryStore) -> None:
    """若 ``shop_mode_pending_split`` 存在，阻塞所有写操作（R7.4）。"""
    settings = store.load_settings()
    if settings.get("shop_mode_pending_split"):
        raise InventoryError(
            ErrorCode.SHOP_MODE_SWITCH_IN_PROGRESS,
            "allocation pending after shared→per_shop switch",
        )


def _sku_of(item: dict) -> dict:
    """提取 item 的 5 元组 SKU 字段，用于审计事件 ``sku`` 字段。"""
    return {
        "pattern": item.get("pattern", ""),
        "style": item.get("style", ""),
        "color": item.get("color", ""),
        "size": item.get("size", ""),
        "source_category": item.get("source_category", ""),
    }


def _snapshot(item: dict) -> dict:
    """审计 old/new_value 使用的紧凑快照字段。"""
    return {
        "on_hand_qty": item.get("on_hand_qty"),
        "production_qty": item.get("production_qty"),
        "threshold": item.get("threshold"),
        "alert_level": item.get("alert_level"),
    }


def _shared_key(item: dict) -> tuple[str, str, str, str]:
    """始终使用四元组 (pattern, style, color, size) 作为库存主键。

    库存与店铺无关，所有产品放在同一个仓库。
    """
    return (
        str(item.get("pattern", "") or ""),
        str(item.get("style", "") or ""),
        str(item.get("color", "") or ""),
        str(item.get("size", "") or ""),
    )


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def create_item(username: str, payload: dict) -> dict:
    """创建新库存条目。

    流程：
      1. ``_check_blocked``：若处于 shop_mode 待分配状态 → 阻塞。
      2. ``validate_item``：规范化字段并抛出细粒度校验错误。
      3. 加锁后基于当前 shop_mode 用 ``extract_key`` 检查主键冲突。
      4. 生成 ``id`` / ``created_at`` / ``updated_at`` 并重算 ``alert_level``。
      5. append + save_items；随后追加 ``create`` 审计事件。

    冲突时抛 :class:`InventoryError` ``INVENTORY_ITEM_EXISTS`` 并附 ``existing_id``。
    """
    store = InventoryStore(username)
    _check_blocked(store)

    normalized = validate_item(payload)
    if not normalized.get("source_category"):
        normalized["source_category"] = "ALL"

    with store.lock():
        items = store.load_items()
        new_key = _shared_key(normalized)
        for existing in items:
            if _shared_key(existing) == new_key:
                err = InventoryError(
                    ErrorCode.INVENTORY_ITEM_EXISTS,
                    f"item already exists: {new_key}",
                )
                # 附带 existing_id 便于前端跳转至已有条目
                err.existing_id = existing.get("id")  # type: ignore[attr-defined]
                raise err

        now = _now_ms()
        new_item: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            **normalized,
            "alert_level": "normal",
            "created_at": now,
            "updated_at": now,
        }
        _apply_alert_level(new_item)

        items.append(new_item)
        store.save_items(items)
        store.append_audit(
            _make_audit(
                "create",
                username,
                item_id=new_item["id"],
                sku=_sku_of(new_item),
                new_value=_snapshot(new_item),
            )
        )

    return new_item


def update_item(username: str, item_id: str, payload: dict) -> dict:
    """更新 ``on_hand_qty`` / ``threshold``（允许同时带 ``reason``）。

    其他字段一律忽略；主键字段不可变更（R1.3）。重算 ``alert_level`` 失败
    时回滚（load 的是磁盘快照，未 save 即视为未发生，R11.5）。
    """
    store = InventoryStore(username)
    _check_blocked(store)

    allowed: dict[str, Any] = {
        k: v
        for k, v in (payload or {}).items()
        if k in _UPDATABLE_FIELDS
    }

    with store.lock():
        items = store.load_items()
        idx = next(
            (i for i, it in enumerate(items) if it.get("id") == item_id),
            None,
        )
        if idx is None:
            raise InventoryError(
                ErrorCode.ITEM_NOT_FOUND,
                f"item {item_id} not found",
            )

        item = items[idx]
        old_snapshot = _snapshot(item)
        old_qty = int(item.get("on_hand_qty", 0) or 0)

        if "on_hand_qty" in allowed:
            item["on_hand_qty"] = validate_qty(allowed["on_hand_qty"])
        if "production_qty" in allowed:
            item["production_qty"] = validate_qty(allowed["production_qty"], "production_qty")
        if "threshold" in allowed:
            item["threshold"] = validate_threshold(allowed["threshold"])

        _apply_alert_level(item)  # 失败 → 抛 ALERT_RECALC_FAILED，未 save，回滚
        item["updated_at"] = _now_ms()

        items[idx] = item
        store.save_items(items)

        new_snapshot = _snapshot(item)
        store.append_audit(
            _make_audit(
                "manual_adjust",
                username,
                item_id=item_id,
                sku=_sku_of(item),
                old_value=old_snapshot,
                new_value=new_snapshot,
                quantity_delta=int(item["on_hand_qty"]) - old_qty,
                reason=allowed.get("reason"),
            )
        )

    return item


def delete_item(username: str, item_id: str) -> dict:
    """删除指定 ``item_id`` 条目。未找到 → ``ITEM_NOT_FOUND``。"""
    store = InventoryStore(username)
    _check_blocked(store)

    with store.lock():
        items = store.load_items()
        idx = next(
            (i for i, it in enumerate(items) if it.get("id") == item_id),
            None,
        )
        if idx is None:
            raise InventoryError(
                ErrorCode.ITEM_NOT_FOUND,
                f"item {item_id} not found",
            )

        snapshot = dict(items[idx])
        items.pop(idx)
        store.save_items(items)

        store.append_audit(
            _make_audit(
                "delete",
                username,
                item_id=item_id,
                sku=_sku_of(snapshot),
                old_value=_snapshot(snapshot),
            )
        )

    return {"success": True, "deleted_id": item_id}


def delete_all_items(username: str) -> dict:
    """清空所有库存项。返回删除数量。"""
    store = InventoryStore(username)
    _check_blocked(store)

    with store.lock():
        items = store.load_items()
        count = len(items)
        if count == 0:
            return {"success": True, "deleted_count": 0}

        store.save_items([])

        store.append_audit(
            _make_audit(
                "clear_all",
                username,
                reason=f"批量清空 {count} 个库存项",
            )
        )

    return {"success": True, "deleted_count": count}


# ---------------------------------------------------------------------------
# 列表 / 汇总
# ---------------------------------------------------------------------------


def _validate_text_filter(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or len(value) > _FILTER_TEXT_MAX:
        raise InventoryError(
            ErrorCode.INVALID_FILTER_PARAM,
            f"invalid {field_name}",
            field=field_name,
        )
    return value


def _validate_filters(filters: Optional[dict]) -> dict:
    """校验 / 规范化筛选参数；非法 → ``INVALID_FILTER_PARAM`` + ``field``。"""
    filters = filters or {}
    if not isinstance(filters, dict):
        raise InventoryError(
            ErrorCode.INVALID_FILTER_PARAM,
            "filters must be a dict",
        )

    out: dict[str, Any] = {}
    for name in ("pattern", "style", "color", "size", "category"):
        if name in filters and filters[name] not in (None, ""):
            out[name] = _validate_text_filter(name, filters[name])

    if "alert_level" in filters and filters["alert_level"] not in (None, ""):
        level = filters["alert_level"]
        if level not in _ALLOWED_ALERT_LEVELS:
            raise InventoryError(
                ErrorCode.INVALID_FILTER_PARAM,
                "invalid alert_level",
                field="alert_level",
            )
        out["alert_level"] = level

    if "keyword" in filters and filters["keyword"] not in (None, ""):
        kw = filters["keyword"]
        if not isinstance(kw, str) or not (_KEYWORD_MIN <= len(kw) <= _KEYWORD_MAX):
            raise InventoryError(
                ErrorCode.INVALID_FILTER_PARAM,
                f"keyword length must be {_KEYWORD_MIN}-{_KEYWORD_MAX}",
                field="keyword",
            )
        out["keyword"] = kw.lower()

    return out


def _validate_pagination(page: Any, page_size: Any) -> tuple[int, int]:
    if not isinstance(page, int) or isinstance(page, bool) or page < _PAGE_MIN:
        raise InventoryError(
            ErrorCode.INVALID_FILTER_PARAM,
            f"page must be >= {_PAGE_MIN}",
            field="page",
        )
    if (
        not isinstance(page_size, int)
        or isinstance(page_size, bool)
        or not (_PAGE_SIZE_MIN <= page_size <= _PAGE_SIZE_MAX)
    ):
        raise InventoryError(
            ErrorCode.INVALID_FILTER_PARAM,
            f"page_size must be in [{_PAGE_SIZE_MIN}, {_PAGE_SIZE_MAX}]",
            field="page_size",
        )
    return page, page_size


def list_items(
    username: str,
    filters: Optional[dict] = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """筛选 + 分页返回库存列表。

    - 排序：按 ``updated_at`` 倒序（相同时间以列表读入顺序为稳定序）
    - ``keyword`` 对 pattern/style/color/size/source_category 的拼接做小写
      子串匹配
    - 非法参数 → ``INVALID_FILTER_PARAM`` 附 ``field``

    返回 ``{"items", "total", "page", "page_size", "total_pages"}``。
    ``total_pages`` 在 ``total == 0`` 时为 0。
    """
    store = InventoryStore(username)
    f = _validate_filters(filters)
    page, page_size = _validate_pagination(page, page_size)

    items = store.load_items()

    def _match(it: dict) -> bool:
        if "pattern" in f and it.get("pattern", "") != f["pattern"]:
            return False
        if "style" in f and it.get("style", "") != f["style"]:
            return False
        if "color" in f and it.get("color", "") != f["color"]:
            return False
        if "size" in f and it.get("size", "") != f["size"]:
            return False
        if "category" in f and it.get("source_category", "") != f["category"]:
            return False
        if "alert_level" in f and it.get("alert_level") != f["alert_level"]:
            return False
        if "keyword" in f:
            hay = " ".join(
                str(it.get(k, "") or "")
                for k in ("pattern", "style", "color", "size", "source_category")
            ).lower()
            if f["keyword"] not in hay:
                return False
        return True

    filtered = [it for it in items if _match(it)]
    filtered.sort(key=lambda it: it.get("updated_at", 0) or 0, reverse=True)

    total = len(filtered)
    total_pages = math.ceil(total / page_size) if total else 0
    start = (page - 1) * page_size
    page_slice = filtered[start : start + page_size]

    return {
        "items": page_slice,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def get_summary(username: str) -> dict:
    """汇总：``total_skus / total_on_hand / low_count / out_count / pending_count``。

    无任何数据时全部计数为 0（R13.4）。
    """
    store = InventoryStore(username)
    items = store.load_items()
    pending = store.load_pending()

    low = 0
    out = 0
    total_on_hand = 0
    total_production = 0
    for it in items:
        level = it.get("alert_level")
        if level == "low":
            low += 1
        elif level == "out":
            out += 1
        qty = it.get("on_hand_qty", 0) or 0
        try:
            total_on_hand += int(qty)
        except (TypeError, ValueError):
            continue
        pqty = it.get("production_qty", 0) or 0
        try:
            total_production += int(pqty)
        except (TypeError, ValueError):
            continue

    return {
        "total_skus": len(items),
        "total_on_hand": total_on_hand,
        "total_production": total_production,
        "low_count": low,
        "out_count": out,
        "pending_count": len(pending),
    }


# ---------------------------------------------------------------------------
# Task 5.3 — apply_deduction（扣减核心）
# ---------------------------------------------------------------------------
# 对应设计 §3.2 伪代码与需求 R2/R5/R6/R12/R14：
#   1. 加锁 → 幂等检查（idempotency_key = 结构化文件名）
#   2. 激活检查（未激活或 pre_activation 标记 → 跳过扣减）
#   3. 读取结构化 JSON(.gz) → flatten_items → 过滤 quantity>0 且 attribute_set≠合计
#   4. 应用 SKU_Mapping 覆盖缺失字段
#   5. 按五/四元组 key 聚合 sum(quantity)，按字段完整性分类 affected/unmatched
#      /pending_new/ai_candidates
#   6. 对 affected 执行扣减 + 重算 alert_level；>1 匹配 emit warning_multi_match
#   7. 原子写 items / pending / audit（任一失败 → 深拷贝回滚 items+pending）
#   8. 返回 DeductionResult dict

# 完整 SKU 需要的字段：style/color/size；pattern 可为空
_REQUIRED_MATCH_FIELDS: tuple[str, ...] = ("style", "color", "size")


def _has_complete_fields(row: dict) -> bool:
    """判断 flatten 后的行是否具备能够匹配库存的五元组字段。

    pattern 允许为空字符串；style/color/size 缺一即视为不完整（走 unmatched /
    ai_candidates 分支，不影响库存）。source_category 由 flatten_items 从
    structured 文件中原样带入，默认非空。
    """
    for f in _REQUIRED_MATCH_FIELDS:
        v = row.get(f)
        if v is None or v == "":
            return False
    return True


def _read_structured_file(username: str, filename: str) -> list:
    """读取用户 structured 目录下的结构化文件（支持 .gz）。

    失败统一映射为 ``DEDUCTION_FAILED``，上层锁内捕获并滚回快照。
    """
    path: Path = get_user_dirs(username)["structured"] / filename
    if not path.exists():
        raise InventoryError(
            ErrorCode.DEDUCTION_FAILED,
            f"structured file not found: {filename}",
        )
    try:
        if filename.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                data = json.load(f)
        else:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise InventoryError(
            ErrorCode.DEDUCTION_FAILED,
            f"read structured failed: {e}",
        )
    if not isinstance(data, list):
        raise InventoryError(
            ErrorCode.DEDUCTION_FAILED,
            "structured file content is not a list",
        )
    return data


def _parse_filename_parts(filename: str) -> tuple[str, str]:
    """从形如 ``4.17_CK_xxx_structured.json.gz`` 的文件名解析 (date, category)。

    解析失败返回 ``("", "")``；仅用于审计事件的 ``source_date / source_category``，
    不参与业务校验。
    """
    base = filename
    for suffix in (".json.gz", ".json"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    parts = base.split("_")
    if len(parts) >= 2:
        return parts[0], parts[1]
    return "", ""


def _build_sku_mapping_lookup(mapping_rows: list) -> dict:
    """构造 ``{(sku_code, attribute_set): mapped}`` 反查表。"""
    lookup: dict[tuple[str, str], dict] = {}
    for m in mapping_rows or []:
        k = m.get("key") or {}
        mapped = m.get("mapped") or {}
        sku_code = k.get("sku_code", "") or ""
        attr_set = k.get("attribute_set", "") or ""
        if sku_code or attr_set:
            lookup[(sku_code, attr_set)] = mapped
    return lookup


def _apply_mapping(row: dict, lookup: dict) -> dict:
    """若 ``(sku_code, attribute_set)`` 命中 mapping，用 mapped 字段覆盖 row。"""
    key = (row.get("sku_code", "") or "", row.get("attribute_set", "") or "")
    mapped = lookup.get(key)
    if mapped:
        for f in ("pattern", "style", "color", "size"):
            v = mapped.get(f)
            if v:
                row[f] = v
    return row


def _check_pre_activation(store: InventoryStore, filename: str) -> bool:
    """激活检查：未激活 或 文件已被标记 pre_activation → True（跳过扣减）。

    Side effect：未激活时自动将 ``filename`` 追加到 ``pre_activation.files``。
    """
    settings = store.load_settings()
    pa = store.load_pre_activation() or {"files": []}
    files: list = pa.get("files", []) or []

    # 未激活：全部视为历史数据，记录为 pre_activation
    if settings.get("activation_time") is None:
        if not any(
            isinstance(f, dict) and f.get("filename") == filename for f in files
        ):
            files.append(
                {
                    "filename": filename,
                    "status": "pre_activation",
                    "marked_at": _now_ms(),
                }
            )
            pa["files"] = files
            store.save_pre_activation(pa)
        return True

    # 已激活：检查是否已被打上 pre_activation 标记
    for f in files:
        if isinstance(f, dict) and f.get("filename") == filename:
            return f.get("status") == "pre_activation"

    return False


def _empty_result(status: str, event_id: Optional[str] = None) -> dict:
    """构造不产生扣减的返回体（PRE_ACTIVATION / ALREADY_APPLIED）。"""
    out = {
        "status": status,
        "deducted": 0,
        "unmatched_count": 0,
        "pending_new_count": 0,
        "alert_changes": [],
        "ai_candidates": [],
    }
    if event_id is not None:
        out["event_id"] = event_id
    return out


def _merge_pending(
    existing: list,
    pending_new: list,
    filename: str,
) -> list:
    """合并新的 pending 登记到已有 pending 列表。

    以四元组 (pattern,style,color,size) 为归并键；命中已有条目 → 累加
    ``accumulated_order_qty`` 并追加 ``sources``；否则创建新条目。
    """
    by_key: dict[tuple, dict] = {}
    for p in existing or []:
        sku = (p or {}).get("sku", {}) or {}
        k = (
            sku.get("pattern", "") or "",
            sku.get("style", "") or "",
            sku.get("color", "") or "",
            sku.get("size", "") or "",
        )
        by_key[k] = p

    now = _now_ms()
    for key, qty in pending_new:
        if key in by_key:
            p = by_key[key]
            p["accumulated_order_qty"] = int(
                p.get("accumulated_order_qty", 0) or 0
            ) + int(qty)
            p["last_seen_at"] = now
            sources = p.get("sources") or []
            sources.append({"filename": filename, "qty": int(qty)})
            p["sources"] = sources
        else:
            sku_dict = {
                "pattern": key[0],
                "style": key[1],
                "color": key[2],
                "size": key[3],
            }
            new_entry = {
                "id": uuid.uuid4().hex,
                "sku": sku_dict,
                "on_hand_qty": None,
                "accumulated_order_qty": int(qty),
                "first_seen_at": now,
                "last_seen_at": now,
                "sources": [{"filename": filename, "qty": int(qty)}],
            }
            by_key[key] = new_entry

    return list(by_key.values())


def apply_deduction(username: str, structured_filename: str) -> dict:
    """针对单个结构化文件应用扣减。

    幂等契约：对同一 ``structured_filename`` 重复调用 → 仅首次生效，后续返回
    ``{"status": "ALREADY_APPLIED", "event_id": 首次事件 ID}``（R2.6/R5.1-5.3）。

    原子性契约：items / pending / audit 三个写入步骤包裹在同一锁内；任一
    ``InventoryError`` 或其他异常发生时恢复 ``items`` 与 ``pending`` 到进入
    锁时的快照，并向外抛 ``DEDUCTION_FAILED``（R2.9 / R6.3）。

    Returns
    -------
    dict
        ``{"status": "APPLIED"|"PRE_ACTIVATION"|"ALREADY_APPLIED",
           "event_id"?: str, "deducted": int, "unmatched_count": int,
           "pending_new_count": int, "alert_changes": list,
           "ai_candidates": list}``
    """
    store = InventoryStore(username)
    _check_blocked(store)

    with store.lock():
        # ------------------------------------------------------------------
        # 1. 幂等检查：文件名作为 idempotency_key
        # ------------------------------------------------------------------
        existing_event_id = store.has_idempotency_key(structured_filename)
        if existing_event_id:
            return _empty_result("ALREADY_APPLIED", event_id=existing_event_id)

        # ------------------------------------------------------------------
        # 2. 激活检查（R8.2/R8.3）
        # ------------------------------------------------------------------
        if _check_pre_activation(store, structured_filename):
            return _empty_result("PRE_ACTIVATION")

        # ------------------------------------------------------------------
        # 3. 读结构化文件 + flatten + 基本过滤
        # ------------------------------------------------------------------
        raw_items = _read_structured_file(username, structured_filename)
        try:
            flat = data_processor.flatten_items(raw_items)
        except Exception as e:  # noqa: BLE001
            raise InventoryError(
                ErrorCode.DEDUCTION_FAILED, f"flatten failed: {e}"
            )
        flat = [
            r
            for r in flat
            if (r.get("quantity") or 0) > 0 and r.get("attribute_set") != "合计"
        ]

        # ------------------------------------------------------------------
        # 4. 应用 SKU_Mapping（任务 8.4 在扣减流程内的钩子点）
        # ------------------------------------------------------------------
        sku_mapping_lookup = _build_sku_mapping_lookup(store.load_sku_mapping())
        flat = [_apply_mapping(dict(r), sku_mapping_lookup) for r in flat]

        # ------------------------------------------------------------------
        # 5. 按 key 聚合 & 分类
        # ------------------------------------------------------------------
        grouped: dict[tuple, int] = {}
        unmatched_rows: list[dict] = []
        ai_candidates: list[dict] = []

        for row in flat:
            if not _has_complete_fields(row):
                unmatched_rows.append(row)
                if row.get("sku_code") or row.get("attribute_set"):
                    ai_candidates.append(
                        {
                            "sku_code": row.get("sku_code", "") or "",
                            "attribute_set": row.get("attribute_set", "") or "",
                            "quantity": int(row.get("quantity", 0) or 0),
                            "source_date": row.get("source_date", "") or "",
                            "source_category": row.get("source_category", "")
                            or "",
                        }
                    )
                continue
            k = _shared_key(row)
            grouped[k] = grouped.get(k, 0) + int(row.get("quantity", 0) or 0)

        # ------------------------------------------------------------------
        # 6. 读 items / pending 快照（深拷贝用于失败回滚）
        # ------------------------------------------------------------------
        items_snapshot = store.load_items()
        old_items_snapshot = copy.deepcopy(items_snapshot)
        pending_snapshot = store.load_pending()
        old_pending_snapshot = copy.deepcopy(pending_snapshot)

        key_index: dict[tuple, list[dict]] = {}
        for it in items_snapshot:
            k = _shared_key(it)
            key_index.setdefault(k, []).append(it)

        # ------------------------------------------------------------------
        # 7. 分类 affected / pending_new / warning_multi_match
        # ------------------------------------------------------------------
        affected: list[tuple[dict, int]] = []  # [(item, qty)]
        pending_new: list[tuple[tuple, int]] = []  # [(key, qty)]
        warning_audits: list[dict] = []

        for key, total_qty in grouped.items():
            matches = key_index.get(key, [])
            if len(matches) == 0:
                pending_new.append((key, total_qty))
            elif len(matches) > 1:
                sku_dict = {
                    "pattern": key[0],
                    "style": key[1],
                    "color": key[2],
                    "size": key[3],
                }
                warning_audits.append(
                    _make_audit(
                        "warning_multi_match",
                        username,
                        sku=sku_dict,
                        reason=f"multi-match {len(matches)} items",
                    )
                )
            else:
                affected.append((matches[0], int(total_qty)))

        # ------------------------------------------------------------------
        # 8. 应用扣减 + 重算 alert_level（全内存）
        # ------------------------------------------------------------------
        alert_changes: list[dict] = []
        now = _now_ms()
        try:
            for item, qty in affected:
                old_level = item.get("alert_level", "normal")
                item["on_hand_qty"] = int(item.get("on_hand_qty", 0) or 0) - int(
                    qty
                )
                _apply_alert_level(item)  # 失败 → 进入下面的 except，统一回滚
                item["updated_at"] = now
                new_level = item["alert_level"]
                if old_level != new_level:
                    alert_changes.append(
                        {
                            "item_id": item.get("id"),
                            "sku": _sku_of(item),
                            "old_level": old_level,
                            "new_level": new_level,
                        }
                    )
        except InventoryError:
            # 重算失败：items_snapshot 已在内存被修改；这里仅需不做 save 即可，
            # 但为稳妥起见写入原始深拷贝以保证磁盘与内存一致
            store.save_items(old_items_snapshot)
            raise
        except Exception as e:  # noqa: BLE001
            store.save_items(old_items_snapshot)
            raise InventoryError(
                ErrorCode.DEDUCTION_FAILED, f"deduction compute failed: {e}"
            )

        # ------------------------------------------------------------------
        # 9. 合并 pending_new 到 pending 快照
        # ------------------------------------------------------------------
        new_pending = _merge_pending(
            pending_snapshot, pending_new, structured_filename
        )

        # ------------------------------------------------------------------
        # 10. 原子写：save_items → save_pending → append audit * N
        # 任一失败 → 恢复 items + pending 到进入锁时的快照并抛 DEDUCTION_FAILED
        # ------------------------------------------------------------------
        source_date, source_category = _parse_filename_parts(structured_filename)
        event_id = uuid.uuid4().hex
        try:
            store.save_items(items_snapshot)
            store.save_pending(new_pending)

            main_event = _make_audit(
                "auto_deduct",
                username,
                idempotency_key=structured_filename,
                source_date=source_date or None,
                source_category=source_category or None,
                affected_items=[
                    {"item_id": i.get("id"), "qty": int(q)}
                    for i, q in affected
                ],
                total_qty_deducted=sum(int(q) for _, q in affected),
                unmatched_count=len(unmatched_rows),
                pending_registration_count=len(pending_new),
                alert_changes=alert_changes,
            )
            main_event["event_id"] = event_id  # 覆盖为我们准备返回的 id
            store.append_audit(main_event)

            # pending_registration 事件（每个新的 pending key 一条）
            for key, qty in pending_new:
                sku_dict = {
                    "pattern": key[0],
                    "style": key[1],
                    "color": key[2],
                    "size": key[3],
                }
                store.append_audit(
                    _make_audit(
                        "pending_registration",
                        username,
                        sku=sku_dict,
                        quantity_delta=int(qty),
                        source_date=source_date or None,
                        source_category=source_category or None,
                    )
                )

            # warning_multi_match 审计（若有）
            for wa in warning_audits:
                store.append_audit(wa)
        except InventoryError:
            # 已知错误码直接抛出，但先尝试滚回 items/pending
            store.save_items(old_items_snapshot)
            store.save_pending(old_pending_snapshot)
            raise
        except Exception as e:  # noqa: BLE001
            store.save_items(old_items_snapshot)
            store.save_pending(old_pending_snapshot)
            raise InventoryError(
                ErrorCode.DEDUCTION_FAILED, f"deduction write failed: {e}"
            )

    return {
        "status": "APPLIED",
        "event_id": event_id,
        "deducted": sum(int(q) for _, q in affected),
        "unmatched_count": len(unmatched_rows),
        "pending_new_count": len(pending_new),
        "alert_changes": alert_changes,
        "ai_candidates": ai_candidates,
    }


# ---------------------------------------------------------------------------
# Task 5.4 — reverse_event（逆向补回）
# ---------------------------------------------------------------------------
# 对应 design §3.2 / 端点 (12) DELETE /api/inventory/audit/{event_id} 与
# 需求 R5.4 / R5.6：
#   1. 加锁 → 反向扫描审计日志找到 event_id 对应事件（必须 auto_deduct）
#   2. 对 ``affected_items[*].qty`` 累加回对应 item 的 ``on_hand_qty``
#   3. 重算 alert_level + 更新 updated_at
#   4. save_items → append `reverse` 审计 → 从内存幂等索引移除 idempotency_key
#   5. 任一步失败 → 回滚 items 到快照、失效幂等缓存、抛 REVERSE_FAILED


def reverse_event(username: str, event_id: str) -> dict:
    """逆向补回单个 ``auto_deduct`` 审计事件。

    错误码：
      - ``EVENT_NOT_FOUND`` (404)：未找到该事件
      - ``EVENT_NOT_REVERSIBLE`` (400)：事件不是 ``auto_deduct``
      - ``REVERSE_FAILED`` (500)：内部失败（已自动回滚）

    Returns
    -------
    dict
        ``{"reversed_event_id", "reverse_event_id", "affected": [{"item_id","qty"}]}``
    """
    store = InventoryStore(username)
    _check_blocked(store)

    with store.lock():
        # 反向扫描更快命中近期事件；非 dict 已被 iter_audit 过滤
        target_event: Optional[dict] = None
        for ev in store.iter_audit(reverse=True, limit=None):
            if ev.get("event_id") == event_id:
                target_event = ev
                break

        if target_event is None:
            raise InventoryError(
                ErrorCode.EVENT_NOT_FOUND,
                f"event {event_id} not found",
            )

        if target_event.get("event_type") != "auto_deduct":
            raise InventoryError(
                ErrorCode.EVENT_NOT_REVERSIBLE,
                "only auto_deduct events are reversible",
            )

        affected_items: list = target_event.get("affected_items") or []
        idempotency_key: Optional[str] = target_event.get("idempotency_key")

        items_snapshot = store.load_items()
        items = copy.deepcopy(items_snapshot)
        id_index = {it.get("id"): it for it in items}

        new_event_id = uuid.uuid4().hex
        affected_out: list[dict] = []

        try:
            now = _now_ms()
            for ai in affected_items:
                iid = ai.get("item_id")
                qty = int(ai.get("qty") or 0)
                item = id_index.get(iid)
                if item is None:
                    # 历史 item 已被删除 → 仍记录到 affected_out 以便上层观测
                    affected_out.append({"item_id": iid, "qty": qty})
                    continue
                item["on_hand_qty"] = int(item.get("on_hand_qty", 0) or 0) + qty
                _apply_alert_level(item)
                item["updated_at"] = now
                affected_out.append({"item_id": iid, "qty": qty})

            store.save_items(items)

            reverse_audit = {
                "event_id": new_event_id,
                "event_type": "reverse",
                "timestamp": now,
                "operator": username,
                "affected_items": [
                    {"item_id": a["item_id"], "qty": a["qty"]} for a in affected_out
                ],
                "quantity_delta": sum(a["qty"] for a in affected_out),
                "reason": f"reverse of {event_id}",
            }
            if idempotency_key:
                reverse_audit["idempotency_key"] = idempotency_key
            store.append_audit(reverse_audit)

            # 从内存幂等索引移除 → 同名文件可重新扣减
            if idempotency_key:
                store.remove_idempotency_key(idempotency_key)

        except InventoryError:
            store.save_items(items_snapshot)
            store._idempotency_index = None  # 失效，触发下次 lazy 重建
            raise
        except Exception as e:  # noqa: BLE001
            store.save_items(items_snapshot)
            store._idempotency_index = None
            raise InventoryError(
                ErrorCode.REVERSE_FAILED, f"reverse failed: {e}"
            )

    return {
        "reversed_event_id": event_id,
        "reverse_event_id": new_event_id,
        "affected": affected_out,
    }


# ---------------------------------------------------------------------------
# Task 5.5 — Pending 与激活流程
# ---------------------------------------------------------------------------


def list_pending(username: str) -> list:
    """返回当前用户的 pending 登记列表。"""
    return InventoryStore(username).load_pending()


def register_pending(
    username: str,
    pending_id: str,
    on_hand_qty: int,
    threshold: Optional[int] = None,
) -> dict:
    """将一条 pending 登记转为正式 ``Inventory_Item``。

    流程：
      1. 校验 ``on_hand_qty`` / ``threshold``（如提供）
      2. 加锁 → 在 ``pending`` 列表中按 ``id`` 定位条目；缺失 → ``PENDING_NOT_FOUND``
      3. 用 pending.sku 拼出新 Item payload；走 ``validate_item`` 规范化
      4. 检查当前 shop_mode 下主键不冲突（else ``INVENTORY_ITEM_EXISTS``）
      5. append 新 item / 移除 pending 条目；保存 items + pending
      6. 追加 ``register_pending`` 审计事件
    """
    store = InventoryStore(username)
    _check_blocked(store)

    qty = validate_qty(on_hand_qty)
    th = validate_threshold(threshold) if threshold is not None else 0

    with store.lock():
        pending = store.load_pending()
        idx = next(
            (i for i, p in enumerate(pending) if p.get("id") == pending_id),
            None,
        )
        if idx is None:
            raise InventoryError(
                ErrorCode.PENDING_NOT_FOUND,
                f"pending {pending_id} not found",
            )

        sku = pending[idx].get("sku") or {}
        normalized = validate_item(
            {
                "pattern": sku.get("pattern", "") or "",
                "style": sku.get("style", "") or "",
                "color": sku.get("color", "") or "",
                "size": sku.get("size", "") or "",
                "source_category": sku.get("source_category", "") or "ALL",
                "on_hand_qty": qty,
                "threshold": th,
            }
        )

        items = store.load_items()
        new_key = _shared_key(normalized)
        for existing in items:
            if _shared_key(existing) == new_key:
                err = InventoryError(
                    ErrorCode.INVENTORY_ITEM_EXISTS,
                    f"item already exists: {new_key}",
                )
                err.existing_id = existing.get("id")  # type: ignore[attr-defined]
                raise err

        now = _now_ms()
        new_item: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            **normalized,
            "alert_level": "normal",
            "created_at": now,
            "updated_at": now,
        }
        _apply_alert_level(new_item)

        items.append(new_item)
        new_pending = pending[:idx] + pending[idx + 1 :]

        store.save_items(items)
        store.save_pending(new_pending)

        store.append_audit(
            _make_audit(
                "register_pending",
                username,
                item_id=new_item["id"],
                sku=_sku_of(new_item),
                new_value=_snapshot(new_item),
                reason=f"register pending {pending_id}",
            )
        )

    return new_item


def activate(username: str) -> dict:
    """首次启用库存功能。

    - 已激活 → ``ALREADY_ACTIVATED`` (409)
    - 否则：set ``settings.activation_time = now_ms``；将
      ``user_data/{username}/structured/`` 下所有现存结构化文件标记为
      ``status="pre_activation"`` 写入 ``pre_activation.json``；append
      ``activate`` 审计；返回 ``{"activation_time", "marked_pre_activation"}``。
    """
    store = InventoryStore(username)
    _check_blocked(store)

    with store.lock():
        settings = store.load_settings()
        if settings.get("activation_time") is not None:
            raise InventoryError(
                ErrorCode.ALREADY_ACTIVATED,
                "inventory already activated",
            )

        # 枚举结构化目录下所有 *.json / *.json.gz 文件
        struct_dir: Path = get_user_dirs(username)["structured"]
        existing_filenames: list[str] = []
        if struct_dir.exists():
            for entry in sorted(struct_dir.iterdir()):
                if entry.is_file() and (
                    entry.name.endswith(".json")
                    or entry.name.endswith(".json.gz")
                ):
                    existing_filenames.append(entry.name)

        now = _now_ms()
        pa = store.load_pre_activation() or {"files": []}
        files: list = pa.get("files", []) or []
        existing_keys = {
            f.get("filename")
            for f in files
            if isinstance(f, dict)
        }
        marked = 0
        for name in existing_filenames:
            if name in existing_keys:
                continue
            files.append(
                {
                    "filename": name,
                    "status": "pre_activation",
                    "marked_at": now,
                }
            )
            marked += 1
        pa["files"] = files
        store.save_pre_activation(pa)

        new_settings = dict(settings)
        new_settings["activation_time"] = now
        store.save_settings(new_settings)

        store.append_audit(
            _make_audit(
                "activate",
                username,
                new_value={"activation_time": now},
                reason=f"marked {marked} pre_activation files",
            )
        )

    return {"activation_time": now, "marked_pre_activation": marked}


def list_pre_activation(
    username: str, filters: Optional[dict] = None
) -> list:
    """返回 pre_activation 文件列表（可选筛选 status / source_date / source_category）。

    每个条目附 ``source_date`` / ``source_category``（从文件名解析）。
    """
    store = InventoryStore(username)
    pa = store.load_pre_activation() or {"files": []}
    files: list = pa.get("files", []) or []

    f = filters or {}
    out: list[dict] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        filename = entry.get("filename", "")
        date, category = _parse_filename_parts(filename)
        merged = dict(entry)
        merged["source_date"] = date
        merged["source_category"] = category

        if "status" in f and merged.get("status") != f["status"]:
            continue
        if "source_date" in f and date != f["source_date"]:
            continue
        if "source_category" in f and category != f["source_category"]:
            continue
        out.append(merged)
    return out


def apply_pre_activation(username: str, filenames: list) -> dict:
    """批量将 pre_activation 文件纳入扣减。

    - filenames 长度 > 200 → ``INVALID_FILTER_PARAM`` (field=filenames)
    - 对每个 filename：
        1. 在 pre_activation.json 中将 status 由 ``pre_activation`` 翻转为 ``activated``
        2. 调用 ``apply_deduction(username, filename)``
        3. 根据返回 status 归类到 applied / skipped；异常 → 回滚翻转并归 failed
        4. 成功 APPLIED 时追加 ``activate_historical`` 审计
    """
    if not isinstance(filenames, list):
        raise InventoryError(
            ErrorCode.INVALID_FILTER_PARAM,
            "filenames must be a list",
            field="filenames",
        )
    if len(filenames) > 200:
        raise InventoryError(
            ErrorCode.INVALID_FILTER_PARAM,
            "filenames length must be <= 200",
            field="filenames",
        )

    store = InventoryStore(username)
    _check_blocked(store)

    applied: list[dict] = []
    skipped: list[dict] = []
    failed: list[dict] = []

    for filename in filenames:
        if not isinstance(filename, str):
            failed.append(
                {
                    "filename": str(filename),
                    "code": ErrorCode.INVALID_FILTER_PARAM.value,
                    "message": "filename must be a string",
                }
            )
            continue

        # ---- 1. flip status pre_activation → activated ---------------
        flipped = False
        with store.lock():
            pa = store.load_pre_activation() or {"files": []}
            files = pa.get("files", []) or []
            for f in files:
                if (
                    isinstance(f, dict)
                    and f.get("filename") == filename
                    and f.get("status") == "pre_activation"
                ):
                    f["status"] = "activated"
                    f["activated_at"] = _now_ms()
                    flipped = True
                    break
            if flipped:
                pa["files"] = files
                store.save_pre_activation(pa)

        # ---- 2. apply_deduction --------------------------------------
        try:
            result = apply_deduction(username, filename)
        except InventoryError as e:
            # 回滚 flip
            if flipped:
                with store.lock():
                    pa = store.load_pre_activation() or {"files": []}
                    for f in pa.get("files", []) or []:
                        if (
                            isinstance(f, dict)
                            and f.get("filename") == filename
                            and f.get("status") == "activated"
                        ):
                            f["status"] = "pre_activation"
                            f.pop("activated_at", None)
                            break
                    store.save_pre_activation(pa)
            failed.append(
                {"filename": filename, "code": e.code, "message": e.message}
            )
            continue
        except Exception as e:  # noqa: BLE001
            if flipped:
                with store.lock():
                    pa = store.load_pre_activation() or {"files": []}
                    for f in pa.get("files", []) or []:
                        if (
                            isinstance(f, dict)
                            and f.get("filename") == filename
                            and f.get("status") == "activated"
                        ):
                            f["status"] = "pre_activation"
                            f.pop("activated_at", None)
                            break
                    store.save_pre_activation(pa)
            failed.append(
                {
                    "filename": filename,
                    "code": ErrorCode.DEDUCTION_FAILED.value,
                    "message": str(e)[:256],
                }
            )
            continue

        status = result.get("status")
        if status == "APPLIED":
            entry = {
                "filename": filename,
                "event_id": result.get("event_id"),
                "deducted": result.get("deducted", 0),
                "alert_changes": result.get("alert_changes", []),
            }
            applied.append(entry)
            with store.lock():
                store.append_audit(
                    _make_audit(
                        "activate_historical",
                        username,
                        idempotency_key=filename,
                        reason="apply_pre_activation",
                    )
                )
        elif status == "ALREADY_APPLIED":
            skipped.append({"filename": filename, "reason": "ALREADY_APPLIED"})
        elif status == "PRE_ACTIVATION":
            # 理论上不会发生（我们刚翻转过状态）；保险归 skipped
            skipped.append({"filename": filename, "reason": "PRE_ACTIVATION"})
        else:
            failed.append(
                {
                    "filename": filename,
                    "code": ErrorCode.DEDUCTION_FAILED.value,
                    "message": f"unexpected status: {status}",
                }
            )

    return {"applied": applied, "skipped": skipped, "failed": failed}


# ---------------------------------------------------------------------------
# Task 5.6 — Settings 与店铺模式切换
# ---------------------------------------------------------------------------


def get_settings(username: str) -> dict:
    """返回当前用户的 settings。"""
    return InventoryStore(username).load_settings()


def update_settings(username: str, payload: dict) -> dict:
    """更新设置（shop_mode / default_threshold / allocation 三个字段）。

    - ``shop_mode`` 与当前不同 → 委托给 ``switch_shop_mode``
    - ``default_threshold`` → ``validate_threshold`` 后写入 settings
    - ``allocation`` 仅在切换时使用，单独传 update_settings 时忽略

    Returns 更新后的 settings dict（若切换返回 ``pending_split`` 则附带）。
    """
    if not isinstance(payload, dict):
        raise InventoryError(
            ErrorCode.INVALID_INVENTORY_INPUT,
            "payload must be a dict",
        )

    store = InventoryStore(username)
    target_mode = payload.get("shop_mode")
    allocation = payload.get("allocation")
    default_threshold = payload.get("default_threshold")

    extra_result: dict = {}
    if target_mode is not None:
        current_mode = _load_shop_mode(store)
        if target_mode != current_mode:
            extra_result = switch_shop_mode(username, target_mode, allocation)

    if default_threshold is not None:
        # default_threshold 走 validate_threshold（同一规则集）
        th = validate_threshold(default_threshold, field_name="default_threshold")
        with store.lock():
            settings = store.load_settings()
            settings["default_threshold"] = th
            store.save_settings(settings)

    settings = store.load_settings()
    if extra_result and "pending_split" in extra_result:
        return {**settings, "pending_split": extra_result["pending_split"]}
    return settings


def _merge_groups_per_shop_to_shared(items: list) -> tuple[list, list]:
    """将 per_shop 库存按 (pattern,style,color,size) 分组合并。

    Returns
    -------
    (merged_items, audit_affected)
        - merged_items：合并后的 shared 模式库存列表（每组一条）
        - audit_affected：审计 affected_items 列表，元素形如
          ``{"old_ids":[...], "new_id": "...", "old_qtys":[...]}``
    """
    groups: dict[tuple, list[dict]] = {}
    for it in items:
        k = (
            str(it.get("pattern", "") or ""),
            str(it.get("style", "") or ""),
            str(it.get("color", "") or ""),
            str(it.get("size", "") or ""),
        )
        groups.setdefault(k, []).append(it)

    merged: list[dict] = []
    affected: list[dict] = []
    now = _now_ms()
    for key, group in groups.items():
        total_qty = sum(int(g.get("on_hand_qty", 0) or 0) for g in group)
        max_th = max(int(g.get("threshold", 0) or 0) for g in group)
        new_id = uuid.uuid4().hex
        new_item = {
            "id": new_id,
            "pattern": key[0],
            "style": key[1],
            "color": key[2],
            "size": key[3],
            "source_category": "ALL",
            "on_hand_qty": total_qty,
            "threshold": max_th,
            "alert_level": "normal",
            "created_at": min(
                int(g.get("created_at", now) or now) for g in group
            ),
            "updated_at": now,
        }
        _apply_alert_level(new_item)
        merged.append(new_item)
        affected.append(
            {
                "old_ids": [g.get("id") for g in group],
                "new_id": new_id,
                "old_qtys": [int(g.get("on_hand_qty", 0) or 0) for g in group],
            }
        )
    return merged, affected


def _split_shared_to_per_shop(
    items: list, allocation: dict
) -> tuple[list, list]:
    """根据 allocation 将 shared 库存拆为 per_shop 库存。

    allocation 形如 ``{item_id: {category: qty, ...}, ...}``。
    校验：
      - 每个 item 必须在 allocation 中有条目
      - ``Σ allocation[item_id].values() == item.on_hand_qty``
      - 所有 qty >= 0

    校验失败抛 ``ALLOCATION_MISMATCH``；通过后返回新 items 与审计 affected。
    """
    if not isinstance(allocation, dict):
        raise InventoryError(
            ErrorCode.ALLOCATION_MISMATCH,
            "allocation must be a dict",
        )

    new_items: list[dict] = []
    affected: list[dict] = []
    now = _now_ms()

    for it in items:
        iid = it.get("id")
        per_cat = allocation.get(iid)
        if not isinstance(per_cat, dict):
            raise InventoryError(
                ErrorCode.ALLOCATION_MISMATCH,
                f"missing allocation for item {iid}",
            )

        total_qty = int(it.get("on_hand_qty", 0) or 0)
        alloc_sum = 0
        for cat, qty in per_cat.items():
            if not _is_strict_int_safe(qty) or qty < 0:
                raise InventoryError(
                    ErrorCode.ALLOCATION_MISMATCH,
                    f"allocation qty invalid for {iid}/{cat}",
                )
            alloc_sum += int(qty)
        if alloc_sum != total_qty:
            raise InventoryError(
                ErrorCode.ALLOCATION_MISMATCH,
                f"sum {alloc_sum} != on_hand_qty {total_qty} for {iid}",
            )

        new_ids: list[str] = []
        for cat, qty in per_cat.items():
            new_id = uuid.uuid4().hex
            new_item = {
                "id": new_id,
                "pattern": str(it.get("pattern", "") or ""),
                "style": str(it.get("style", "") or ""),
                "color": str(it.get("color", "") or ""),
                "size": str(it.get("size", "") or ""),
                "source_category": str(cat),
                "on_hand_qty": int(qty),
                "threshold": int(it.get("threshold", 0) or 0),
                "alert_level": "normal",
                "created_at": int(it.get("created_at", now) or now),
                "updated_at": now,
            }
            _apply_alert_level(new_item)
            new_items.append(new_item)
            new_ids.append(new_id)

        affected.append(
            {
                "old_id": iid,
                "new_ids": new_ids,
                "allocation": dict(per_cat),
            }
        )

    return new_items, affected


def _is_strict_int_safe(v: Any) -> bool:
    """True iff v 是 int 且不是 bool（用于 allocation 数字校验）。"""
    return isinstance(v, int) and not isinstance(v, bool)


def switch_shop_mode(
    username: str,
    target_mode: str,
    allocation: Optional[dict] = None,
) -> dict:
    """店铺模式切换 (per_shop ↔ shared)。

    注意：本函数 *不* 调用 ``_check_blocked``——它本身就是用于解除/触发
    ``shop_mode_pending_split`` 的入口。
    """
    if target_mode not in (ShopMode.PER_SHOP.value, ShopMode.SHARED.value):
        raise InventoryError(
            ErrorCode.INVALID_SHOP_MODE,
            f"invalid shop_mode: {target_mode}",
            field="shop_mode",
        )

    store = InventoryStore(username)

    with store.lock():
        items_snapshot = store.load_items()
        settings_snapshot = store.load_settings()
        old_items = copy.deepcopy(items_snapshot)
        old_settings = copy.deepcopy(settings_snapshot)
        current_mode = _load_shop_mode(store)
        now = _now_ms()

        # 同模式：无操作但仍刷新 switched_at
        if target_mode == current_mode:
            new_settings = dict(settings_snapshot)
            new_settings["shop_mode"] = target_mode
            store.save_settings(new_settings)
            return new_settings

        try:
            if (
                current_mode == ShopMode.PER_SHOP.value
                and target_mode == ShopMode.SHARED.value
            ):
                merged_items, affected = _merge_groups_per_shop_to_shared(
                    items_snapshot
                )

                store.save_items(merged_items)
                new_settings = dict(settings_snapshot)
                new_settings["shop_mode"] = ShopMode.SHARED.value
                new_settings["shop_mode_switched_at"] = now
                new_settings["shop_mode_pending_split"] = None
                store.save_settings(new_settings)

                store.append_audit(
                    _make_audit(
                        "merge",
                        username,
                        affected_items=affected,
                        reason="per_shop -> shared merge",
                    )
                )
                return new_settings

            if (
                current_mode == ShopMode.SHARED.value
                and target_mode == ShopMode.PER_SHOP.value
            ):
                if allocation is None:
                    # 无 allocation → 写入 pending_split 并保持 shared 不切
                    pending_split = {
                        "requested_at": now,
                        "items": [
                            {
                                "id": it.get("id"),
                                "sku": _sku_of(it),
                                "on_hand_qty": int(it.get("on_hand_qty", 0) or 0),
                            }
                            for it in items_snapshot
                        ],
                    }
                    new_settings = dict(settings_snapshot)
                    new_settings["shop_mode_pending_split"] = pending_split
                    store.save_settings(new_settings)
                    return {"pending_split": pending_split}

                new_items, affected = _split_shared_to_per_shop(
                    items_snapshot, allocation
                )

                store.save_items(new_items)
                new_settings = dict(settings_snapshot)
                new_settings["shop_mode"] = ShopMode.PER_SHOP.value
                new_settings["shop_mode_switched_at"] = now
                new_settings["shop_mode_pending_split"] = None
                store.save_settings(new_settings)

                store.append_audit(
                    _make_audit(
                        "manual_split",
                        username,
                        affected_items=affected,
                        reason="shared -> per_shop split",
                    )
                )
                return new_settings

            # Should not reach here given the validation above
            raise InventoryError(
                ErrorCode.INVALID_SHOP_MODE,
                f"unsupported transition: {current_mode} -> {target_mode}",
                field="shop_mode",
            )

        except InventoryError:
            store.save_items(old_items)
            store.save_settings(old_settings)
            raise
        except Exception as e:  # noqa: BLE001
            store.save_items(old_items)
            store.save_settings(old_settings)
            raise InventoryError(
                ErrorCode.INVALID_SHOP_MODE,
                f"shop mode switch failed: {e}",
            )


# ---------------------------------------------------------------------------
# Task 5.7 — 自动识别 & 批量创建
# ---------------------------------------------------------------------------


_AUTO_DETECT_MAX = 500


def auto_detect_items(username: str) -> dict:
    """扫描用户所有结构化文件，提取唯一 SKU 组合，返回待创建列表。

    流程：
      1. 加载用户 structured/ 目录下所有结构化文件
      2. 调用 flatten_items() 解析所有记录
      3. 过滤有效记录（quantity > 0 且 attribute_set != "合计"）
      4. 应用 SKU_Mapping 补全缺失字段
      5. 按 (pattern,style,color,size) 四元组分组，累加 quantity
      6. 加载已存在 items，提取已有主键集合
      7. 拆分 detected / unidentified / existing
      8. 返回 {detected, unidentified, existing_count}
    """
    store = InventoryStore(username)
    struct_dir = get_user_dirs(username)["structured"]

    raw_items = data_processor.load_all_structured(struct_dir)
    flat = data_processor.flatten_items(raw_items)
    flat = [
        r for r in flat
        if (r.get("quantity") or 0) > 0 and r.get("attribute_set") != "合计"
    ]

    sku_mapping_lookup = _build_sku_mapping_lookup(store.load_sku_mapping())
    flat = [_apply_mapping(dict(r), sku_mapping_lookup) for r in flat]

    grouped: dict[tuple, int] = {}
    unidentified_rows: list[dict] = []

    for row in flat:
        if not _has_complete_fields(row):
            if row.get("sku_code") or row.get("attribute_set"):
                unidentified_rows.append({
                    "sku_code": row.get("sku_code", "") or "",
                    "attribute_set": row.get("attribute_set", "") or "",
                    "quantity": int(row.get("quantity", 0) or 0),
                    "source_category": row.get("source_category", "") or "",
                })
            continue
        k = _shared_key(row)
        grouped[k] = grouped.get(k, 0) + int(row.get("quantity", 0) or 0)

    existing_items = store.load_items()
    existing_keys = {_shared_key(it) for it in existing_items}

    detected: list[dict] = []
    existing_count = 0
    for key, total_qty in grouped.items():
        if key in existing_keys:
            existing_count += 1
            continue
        detected.append({
            "pattern": key[0],
            "style": key[1],
            "color": key[2],
            "size": key[3],
            "order_qty": int(total_qty),
        })

    if len(detected) > _AUTO_DETECT_MAX:
        detected = detected[:_AUTO_DETECT_MAX]

    return {
        "detected": detected,
        "unidentified": unidentified_rows[:100],
        "existing_count": existing_count,
        "unidentified_total": len(unidentified_rows),
    }


def bulk_create_items(username: str, items_payload: list) -> dict:
    """批量创建库存项。

    在单次锁内完成所有创建：validate → key 冲突检查 → 生成 id/timestamps →
    save → append audit。返回 {created, skipped, errors}。

    items_payload: list of dicts with pattern/style/color/size/source_category/
                   on_hand_qty/threshold
    """
    if not isinstance(items_payload, list):
        raise InventoryError(
            ErrorCode.INVALID_INVENTORY_INPUT,
            "items must be a list",
        )
    if len(items_payload) > _AUTO_DETECT_MAX:
        raise InventoryError(
            ErrorCode.INVALID_INVENTORY_INPUT,
            f"items length must be <= {_AUTO_DETECT_MAX}",
        )

    store = InventoryStore(username)
    _check_blocked(store)

    created_items: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []

    with store.lock():
        items = store.load_items()
        existing_keys = {_shared_key(it) for it in items}
        now = _now_ms()

        for idx, payload in enumerate(items_payload):
            try:
                normalized = validate_item(payload)
            except InventoryError as e:
                errors.append({
                    "index": idx,
                    "code": e.code,
                    "message": e.message,
                    "field": e.field,
                })
                continue

            if not normalized.get("source_category"):
                normalized["source_category"] = "ALL"

            new_key = _shared_key(normalized)
            if new_key in existing_keys:
                skipped.append({
                    "index": idx,
                    "pattern": normalized.get("pattern", ""),
                    "style": normalized.get("style", ""),
                    "color": normalized.get("color", ""),
                    "size": normalized.get("size", ""),
                    "reason": "already_exists",
                })
                continue

            new_item: dict[str, Any] = {
                "id": uuid.uuid4().hex,
                **normalized,
                "alert_level": "normal",
                "created_at": now,
                "updated_at": now,
            }
            _apply_alert_level(new_item)

            items.append(new_item)
            existing_keys.add(new_key)
            created_items.append(new_item)

        # 批量写入
        store.save_items(items)

        # 批量审计
        for new_item in created_items:
            store.append_audit(
                _make_audit(
                    "create",
                    username,
                    item_id=new_item["id"],
                    sku=_sku_of(new_item),
                    new_value=_snapshot(new_item),
                    reason="auto_detect_bulk_create",
                )
            )

    data_processor.clear_cache()

    return {
        "created": len(created_items),
        "skipped": skipped,
        "errors": errors,
    }


def get_filter_options(username: str) -> dict:
    """返回当前用户库存中所有不重复的 style/color/size 列表。"""
    store = InventoryStore(username)
    items = store.load_items()

    styles = sorted(set(str(it.get("style", "") or "") for it in items if it.get("style")))
    colors = sorted(set(str(it.get("color", "") or "") for it in items if it.get("color")))
    sizes = sorted(set(str(it.get("size", "") or "") for it in items if it.get("size")))

    return {
        "styles": styles,
        "colors": colors,
        "sizes": sizes,
    }


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

__all__ = [
    "create_item",
    "update_item",
    "delete_item",
    "list_items",
    "get_summary",
    "apply_deduction",
    "_apply_alert_level",
    "reverse_event",
    "list_pending",
    "register_pending",
    "activate",
    "list_pre_activation",
    "apply_pre_activation",
    "get_settings",
    "update_settings",
    "switch_shop_mode",
    "auto_detect_items",
    "bulk_create_items",
]
