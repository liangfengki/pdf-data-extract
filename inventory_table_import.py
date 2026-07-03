"""AI 表格导入 — 识别图片/PDF/Excel 中的库存数据并批量导入。"""

from __future__ import annotations

import base64
import json
import logging
import uuid
from io import BytesIO
from typing import Any

from inventory_errors import ErrorCode, InventoryError
from inventory_store import InventoryStore
from inventory_models import validate_item, recalc_alert_level

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """你是库存数据识别专家。用户会上传一张包含库存数据的表格图片。
请识别表格中每一行的数据，提取以下字段：
- pattern (款号，可能为空)
- style (款式编码，如 K008)
- color (颜色编码)
- size (尺码)
- production_qty (生产中数量，整数，对应"在产"/"生产中"/"下单中"等列)
- warehouse_qty (仓库到达数量/现有库存，整数，对应"到货"/"库存"/"仓库"/"现有"等列)

输出严格的 JSON 格式：
{
  "rows": [
    {"pattern": "", "style": "K008", "color": "HS", "size": "M", "production_qty": 100, "warehouse_qty": 50}
  ],
  "confidence": 0.85,
  "notes": "任何需要用户注意的事项"
}

颜色编码参考（中文→编码）：黑色=HS, 蓝色=LS, 白色=BS, 粉色=FS, 灰色=QH, 红色=DH, 紫色=ZS, 绿色=JL, 橙色=CH, 杏色=XS, 金黄色=JH
尺码统一为大写：S, M, L, XL, XXL, 1XL, 2XL, 3XL, 4XL, 5XL, 6XL
如果某列无法确定，用空字符串或 0。
如果表格中没有"生产中"相关列，production_qty 全部填 0。
如果表格中没有"仓库/库存"相关列，warehouse_qty 全部填 0。"""

_TEXT_PROMPT = """你是库存数据识别专家。以下是用户提供的表格数据文本。
请提取每一行的以下字段：
- pattern (款号，可能为空)
- style (款式编码，如 K008)
- color (颜色编码)
- size (尺码)
- production_qty (生产中数量，整数)
- warehouse_qty (仓库到达数量/现有库存，整数)

输出严格的 JSON：{"rows": [...], "confidence": 0.85, "notes": "..."}
颜色编码参考：黑色=HS, 蓝色=LS, 白色=BS, 粉色=FS, 灰色=QH, 红色=DH, 紫色=ZS, 绿色=JL, 橙色=CH
尺码：S, M, L, XL, XXL, 1XL-6XL"""


# ---------------------------------------------------------------------------
# 文件解析入口
# ---------------------------------------------------------------------------

def parse_table_file(username: str, file_bytes: bytes, content_type: str, filename: str = "") -> dict:
    """解析上传的文件，返回结构化预览数据。

    Returns:
        {"rows": [...], "confidence": float, "notes": str}
    """
    ct = (content_type or "").lower()
    fn = (filename or "").lower()

    # Excel → 直接读取
    if "spreadsheet" in ct or fn.endswith((".xlsx", ".xls")):
        return _parse_excel(file_bytes)

    # 图片 → Vision LLM
    if ct.startswith("image/") or fn.endswith((".png", ".jpg", ".jpeg", ".webp")):
        mime = ct if ct.startswith("image/") else _guess_image_mime(fn)
        return _parse_with_vision_llm(file_bytes, mime)

    # PDF → 提取表格文本 → 文本 LLM
    if "pdf" in ct or fn.endswith(".pdf"):
        return _parse_pdf(file_bytes)

    raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, f"不支持的文件格式: {ct or fn}")


# ---------------------------------------------------------------------------
# Excel 解析
# ---------------------------------------------------------------------------

def _parse_excel(file_bytes: bytes) -> dict:
    """用 openpyxl 直接读取 Excel，不需要 LLM。

    处理：
    - 合并单元格（跟踪上一个非空 style 值）
    - STYLE-COLOR 格式（K001-HS → style=K001, color=HS）
    - 智能列检测（生产中/仓库库存/数量）
    """
    try:
        import openpyxl
    except ImportError:
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, "服务器缺少 openpyxl，无法解析 Excel")

    # 不用 read_only 模式，以便正确处理合并单元格
    wb = openpyxl.load_workbook(BytesIO(file_bytes), data_only=True)
    ws = wb.active
    if ws is None:
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, "Excel 文件无工作表")

    # 构建合并单元格查找表：对于每个合并范围，记录所有子单元格的值
    merged_value_map: dict[tuple[int, int], Any] = {}
    for merge_range in ws.merged_cells.ranges:
        top_left_value = ws.cell(merge_range.min_row, merge_range.min_col).value
        for row in range(merge_range.min_row, merge_range.max_row + 1):
            for col in range(merge_range.min_col, merge_range.max_col + 1):
                if row != merge_range.min_row or col != merge_range.min_col:
                    merged_value_map[(row, col)] = top_left_value

    def cell_value(row_idx: int, col_idx: int) -> str:
        """获取单元格值，包括合并单元格的值。"""
        # 先检查合并单元格映射
        key = (row_idx, col_idx)
        if key in merged_value_map:
            v = merged_value_map[key]
            return str(v).strip() if v is not None else ""
        # 正常单元格
        v = ws.cell(row_idx, col_idx).value
        return str(v).strip() if v is not None else ""

    # 识别表头
    header_map = {}
    max_col = ws.max_column or 5
    for c in range(1, max_col + 1):
        h = cell_value(1, c)
        if h:
            h_lower = h.lower().replace(" ", "").replace("_", "")
            if h_lower in ("款式", "style", "款号", "skc", "skc_code"):
                header_map.setdefault("style", c - 1)
            elif h_lower in ("颜色", "color", "色码"):
                header_map.setdefault("color", c - 1)
            elif h_lower in ("尺码", "size", "码数"):
                header_map.setdefault("size", c - 1)
            elif h_lower in ("款号", "pattern", "skcpattern"):
                header_map.setdefault("pattern", c - 1)
            elif any(k in h_lower for k in ("生产", "在产", "下单", "采购", "production")):
                header_map.setdefault("production_qty", c - 1)
            elif any(k in h_lower for k in ("库存", "到货", "仓库", "现有", "warehouse", "onhand", "在库")):
                header_map.setdefault("warehouse_qty", c - 1)
            elif h_lower in ("数量", "qty", "quantity"):
                mapping_key = "warehouse_qty" if "warehouse_qty" not in header_map else "production_qty"
                header_map.setdefault(mapping_key, c - 1)
            # "图片" 列跳过

    if not header_map or "size" not in header_map:
        return {"rows": [], "confidence": 0.0, "notes": "未识别到有效的表头（需要至少有尺码列）"}

    rows_data = []
    max_row = ws.max_row or 1
    last_style_raw = ""  # 用于合并单元格：继承上一行的 style

    for r in range(2, max_row + 1):
        # 读取所有列值
        vals = []
        for c in range(1, max_col + 1):
            vals.append(cell_value(r, c))

        # 合并单元格：如果 style 列为空，继承上一行
        style_idx = header_map.get("style")
        style_raw = ""
        if style_idx is not None and style_idx < len(vals):
            style_raw = vals[style_idx]
        if not style_raw:
            style_raw = last_style_raw
        else:
            last_style_raw = style_raw

        # 提取各字段
        def get_val(field: str) -> str:
            idx = header_map.get(field)
            if idx is not None and idx < len(vals):
                return vals[idx]
            return ""

        def get_int(field: str) -> int:
            v = get_val(field).replace(",", "").strip()
            try:
                return int(float(v))
            except (ValueError, TypeError):
                return 0

        color_raw = get_val("color")
        size_raw = get_val("size")

        # 跳过完全空行
        if not style_raw and not size_raw:
            continue

        # 解析 STYLE-COLOR 格式（如 K001-HS → style=K001, color=HS）
        pattern = ""
        style = style_raw
        color = _normalize_color(color_raw) if color_raw else ""

        if not color and style_raw:
            # 尝试从 style_raw 中拆分颜色
            parsed = _parse_style_color(style_raw)
            style = parsed["style"]
            color = parsed["color"]
            pattern = parsed.get("pattern", "")

        row_dict = {
            "pattern": pattern,
            "style": style,
            "color": color,
            "size": _normalize_size(size_raw),
            "production_qty": get_int("production_qty"),
            "warehouse_qty": get_int("warehouse_qty"),
        }

        if row_dict["style"] or row_dict["warehouse_qty"] or row_dict["production_qty"]:
            rows_data.append(row_dict)

    wb.close()

    if not rows_data:
        return {"rows": [], "confidence": 0.0, "notes": "未能从 Excel 中识别到有效数据行"}

    return {"rows": rows_data, "confidence": 0.95, "notes": f"从 Excel 识别到 {len(rows_data)} 行数据"}


def _parse_style_color(raw: str) -> dict:
    """解析 STYLE-COLOR 格式。

    K001-HS → {style: K001, color: HS}
    D570C-K001-LS → {pattern: D570C, style: K001, color: LS}
    K008 → {style: K008, color: ""}
    """
    if not raw:
        return {"pattern": "", "style": "", "color": ""}

    parts = raw.split("-")
    if len(parts) == 1:
        # 无分隔符，整体当 style
        return {"pattern": "", "style": parts[0], "color": ""}

    if len(parts) == 2:
        # K001-HS 格式
        first, second = parts
        # 判断哪个是 style（K开头的数字），哪个是 color（2-3个大写字母）
        if second.isalpha() and second.isupper() and len(second) <= 3:
            return {"pattern": "", "style": first, "color": second}
        if first.isalpha() and first.isupper() and len(first) <= 3:
            return {"pattern": "", "style": second, "color": first}
        # 都不像 color，整体当 style
        return {"pattern": "", "style": raw, "color": ""}

    if len(parts) == 3:
        # D570C-K001-LS 格式
        return {"pattern": parts[0], "style": parts[1], "color": _normalize_color(parts[2])}

    # 4+ parts: pattern-style-color-size 等
    # 最后一个可能是 size，倒数第二可能是 color
    return {"pattern": parts[0], "style": parts[1], "color": _normalize_color(parts[2])}



# ---------------------------------------------------------------------------
# 图片 → Vision LLM
# ---------------------------------------------------------------------------

def _parse_with_vision_llm(image_bytes: bytes, mime_type: str) -> dict:
    """调用 Vision LLM 识别图片中的表格。"""
    try:
        from app import llm_client  # noqa: WPS433
        from config import LLM_MODEL  # noqa: WPS433
    except Exception as e:
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, f"LLM 服务不可用: {e}")

    if llm_client is None:
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, "LLM 未配置")

    b64 = base64.b64encode(image_bytes).decode("utf-8")

    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
            {"type": "text", "text": "请识别这张图片中的库存表格数据。"},
        ]},
    ]

    try:
        resp = llm_client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0.1,
            timeout=120,
        )
        content = resp.choices[0].message.content if resp.choices else ""
        if not content:
            return {"rows": [], "confidence": 0.0, "notes": "AI 未返回结果"}
        data = json.loads(content)
    except Exception as e:
        logger.warning("Vision LLM call failed: %s", e)
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, f"AI 识别失败: {e}")

    return _normalize_llm_result(data)


# ---------------------------------------------------------------------------
# PDF → 提取表格文本 → LLM
# ---------------------------------------------------------------------------

def _parse_pdf(file_bytes: bytes) -> dict:
    """用 pdfplumber 提取 PDF 表格，转文本后发给 LLM。"""
    try:
        import pdfplumber
    except ImportError:
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, "服务器缺少 pdfplumber")

    all_text_parts = []
    with pdfplumber.open(BytesIO(file_bytes)) as pdf:
        for page in pdf.pages[:5]:  # 最多读5页
            tables = page.extract_tables()
            for table in tables:
                for row in table:
                    line = " | ".join(str(c or "") for c in row)
                    all_text_parts.append(line)
            if not tables:
                text = page.extract_text()
                if text:
                    all_text_parts.append(text)

    if not all_text_parts:
        return {"rows": [], "confidence": 0.0, "notes": "未能从 PDF 中提取到表格数据"}

    table_text = "\n".join(all_text_parts)
    return _parse_with_text_llm(table_text)


def _parse_with_text_llm(table_text: str) -> dict:
    """调用 LLM 识别文本格式的表格数据。"""
    try:
        from app import llm_client  # noqa: WPS433
        from config import LLM_MODEL  # noqa: WPS433
    except Exception as e:
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, f"LLM 服务不可用: {e}")

    if llm_client is None:
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, "LLM 未配置")

    # 截断过长文本
    if len(table_text) > 8000:
        table_text = table_text[:8000] + "\n...(文本已截断)"

    messages = [
        {"role": "system", "content": _TEXT_PROMPT},
        {"role": "user", "content": f"请识别以下表格数据中的库存信息：\n\n{table_text}"},
    ]

    try:
        resp = llm_client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0.1,
            timeout=60,
        )
        content = resp.choices[0].message.content if resp.choices else ""
        if not content:
            return {"rows": [], "confidence": 0.0, "notes": "AI 未返回结果"}
        data = json.loads(content)
    except Exception as e:
        logger.warning("Text LLM call failed: %s", e)
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, f"AI 识别失败: {e}")

    return _normalize_llm_result(data)


# ---------------------------------------------------------------------------
# 批量导入
# ---------------------------------------------------------------------------

def apply_table_import(username: str, items: list[dict], mode: str = "update") -> dict:
    """将 AI 识别的导入数据应用到库存。

    Args:
        username: 用户名
        items: 列表，每项 {pattern, style, color, size, production_qty, warehouse_qty}
        mode: "update" 更新已有+创建新项, "create_only" 仅创建新项

    Returns:
        {"updated": int, "created": int, "skipped": int}
    """
    if not isinstance(items, list):
        raise InventoryError(ErrorCode.INVALID_INVENTORY_INPUT, "items 必须是列表")

    store = InventoryStore(username)
    updated = 0
    created = 0
    skipped = 0

    with store.lock():
        existing_items = store.load_items()

        # 建立索引: (pattern, style, color, size) → item
        key_index: dict[tuple, dict] = {}
        for it in existing_items:
            k = _item_key(it)
            key_index[k] = it

        from inventory import _shared_key, _apply_alert_level, _now_ms, _make_audit, _sku_of  # noqa: WPS433

        now = _now_ms()
        import_event_items = []

        for row in items:
            pattern = str(row.get("pattern", "") or "")
            style = str(row.get("style", "") or "")
            color = _normalize_color(str(row.get("color", "") or ""))
            size = _normalize_size(str(row.get("size", "") or ""))
            prod_qty = _safe_int(row.get("production_qty", 0))
            wh_qty = _safe_int(row.get("warehouse_qty", 0))

            if not style and not color and not size:
                skipped += 1
                continue

            key = (pattern, style, color, size)
            existing = key_index.get(key)

            if existing:
                if mode == "create_only":
                    skipped += 1
                    continue
                # 更新已有项
                if prod_qty:
                    existing["production_qty"] = int(existing.get("production_qty", 0) or 0) + prod_qty
                if wh_qty:
                    existing["on_hand_qty"] = int(existing.get("on_hand_qty", 0) or 0) + wh_qty
                _apply_alert_level(existing)
                existing["updated_at"] = now
                import_event_items.append({"item_id": existing.get("id"), "action": "updated"})
                updated += 1
            else:
                # 创建新项
                new_item = {
                    "id": uuid.uuid4().hex,
                    "pattern": pattern,
                    "style": style,
                    "color": color,
                    "size": size,
                    "source_category": "ALL",
                    "on_hand_qty": wh_qty,
                    "production_qty": prod_qty,
                    "threshold": 0,
                    "alert_level": recalc_alert_level(wh_qty, 0),
                    "created_at": now,
                    "updated_at": now,
                }
                existing_items.append(new_item)
                key_index[key] = new_item
                import_event_items.append({"item_id": new_item["id"], "action": "created"})
                created += 1

        store.save_items(existing_items)

        store.append_audit(_make_audit(
            "ai_table_import",
            username,
            affected_items=import_event_items,
            reason=f"AI 表格导入: mode={mode}, updated={updated}, created={created}",
        ))

    return {"updated": updated, "created": created, "skipped": skipped}


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _item_key(item: dict) -> tuple[str, str, str, str]:
    return (
        str(item.get("pattern", "") or ""),
        str(item.get("style", "") or ""),
        str(item.get("color", "") or ""),
        str(item.get("size", "") or ""),
    )


def _normalize_color(color: str) -> str:
    """中文颜色→编码，已是编码则返回原样。"""
    if not color:
        return ""
    c = color.strip()
    # 已是编码（2-3个大写字母）
    if len(c) <= 3 and c.isalpha() and c.isupper():
        return c
    from data_processor import COLOR_MAP  # noqa: WPS433
    cn_to_code = {v: k for k, v in COLOR_MAP.items()}
    if c in cn_to_code:
        return cn_to_code[c]
    # 模糊匹配
    for cn, code in cn_to_code.items():
        if cn in c or c in cn:
            return code
    return c


def _normalize_size(size: str) -> str:
    """尺码标准化。"""
    if not size:
        return ""
    from data_processor import _normalize_size as _dp_norm  # noqa: WPS433
    return _dp_norm(size)


def _safe_int(v: Any) -> int:
    try:
        return int(float(str(v).replace(",", "").strip()))
    except (ValueError, TypeError):
        return 0


def _normalize_llm_result(data: dict) -> dict:
    """规范化 LLM 返回结果。"""
    if not isinstance(data, dict):
        return {"rows": [], "confidence": 0.0, "notes": "AI 返回格式错误"}

    rows = data.get("rows", [])
    if not isinstance(rows, list):
        rows = []

    normalized = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        normalized.append({
            "pattern": str(r.get("pattern", "") or ""),
            "style": str(r.get("style", "") or ""),
            "color": _normalize_color(str(r.get("color", "") or "")),
            "size": _normalize_size(str(r.get("size", "") or "")),
            "production_qty": _safe_int(r.get("production_qty", 0)),
            "warehouse_qty": _safe_int(r.get("warehouse_qty", 0)),
        })

    confidence = data.get("confidence", 0.5)
    if not isinstance(confidence, (int, float)):
        confidence = 0.5

    notes = data.get("notes", "")
    if not isinstance(notes, str):
        notes = str(notes)

    return {"rows": normalized, "confidence": float(confidence), "notes": notes}


def _guess_image_mime(filename: str) -> str:
    if filename.endswith(".png"):
        return "image/png"
    if filename.endswith(".webp"):
        return "image/webp"
    return "image/jpeg"
