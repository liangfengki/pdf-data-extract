import re
import json
import gzip
import time
from pathlib import Path
from collections import defaultdict
from config import STRUCTURED_OUTPUT, CATEGORIES


def _date_sort_key(d):
    """Convert 'M.D' date string to sortable (month, day) tuple."""
    parts = d.split(".")
    return (int(parts[0]), int(parts[1]))


# In-memory cache for processed records
_cache = {}


def clear_cache():
    global _cache
    _cache = {}


COLOR_MAP = {
    "HS": "黑色", "JL": "军绿色", "MH": "玫红色", "LS": "蓝色",
    "DH": "红色", "QH": "灰色", "XS": "杏色", "JH": "金黄色",
    "BS": "白色", "FS": "粉色", "LS2": "浅蓝色", "ZS": "紫色",
    "QS": "青色", "CH": "橙色", "HS2": "红色",
    "YG": "荧光绿", "SN": "米色", "MG": "玫瑰粉",
}

SKU_RE = re.compile(
    r"^(?:(D[A-Za-z0-9]+)-)?(K\d+)-([A-Z]{2,3})(?:-(.+))?$"
)

SM_RE = re.compile(r"^SM-\d+-(\d*X*[LSM]+)$", re.IGNORECASE)

SIZE_RE = re.compile(r"^(\d*X*[LSM]+)$", re.IGNORECASE)

ATTR_SIZE_RE = re.compile(r"(\d*X*[LSM]+)", re.IGNORECASE)

VALID_SIZES = {"S", "M", "L", "XL", "XXL", "1XL", "2XL", "3XL", "4XL", "5XL", "6XL"}


def _normalize_size(size: str) -> str:
    if not size:
        return size
    s = size.upper().strip()
    if s in VALID_SIZES:
        return s
    m = re.match(r"^(\d+)(XL+)$", s)
    if m:
        num = int(m.group(1))
        if num > 6:
            return str(num % 10 or 4) + m.group(2)
    return s


def _clean_sku(code: str) -> str:
    code = code.replace("\n", "").replace("\r", "").replace("\t", "").strip()
    code = re.sub(r"(K\d+)[A-Z]{2,3}(?=-)", r"\1", code)
    return code


def _parse_attr_fallback(attr: str) -> dict:
    result = {"pattern": None, "style": None, "color": None, "size": None}
    if not attr:
        return result
    attr = attr.replace("\n", "").replace("\r", "").strip()
    cn_colors = {"黑色": "HS", "军绿色": "JL", "玫红色": "MH", "蓝色": "LS",
                 "红色": "DH", "灰色": "QH", "杏色": "XS", "金黄色": "JH",
                 "白色": "BS", "粉色": "FS", "浅蓝色": "LS2", "紫色": "ZS",
                 "青色": "QS", "橙色": "CH", "浅灰色": "QH", "荧光绿": "JL",
                 "玫瑰粉": "MH", "藏蓝色": "LS"}
    parts = re.split(r"[-]", attr)
    for p in parts:
        p = p.strip()
        m = SIZE_RE.match(p)
        if m:
            result["size"] = m.group(1).upper()
        else:
            clean_p = re.sub(r"\d+$", "", p)
            if clean_p in cn_colors:
                result["color"] = cn_colors[clean_p]
    return result


def parse_sku_code(sku_code: str) -> dict:
    if not sku_code or not sku_code.strip():
        return {"pattern": None, "style": None, "color": None, "size": None, "raw": sku_code or ""}

    code = _clean_sku(sku_code)
    raw_orig = sku_code.strip()

    if "+" in code:
        return {"pattern": None, "style": None, "color": None, "size": None, "raw": raw_orig, "combo": True}

    sm = SM_RE.match(code)
    if sm:
        size_raw = sm.group(1).upper()
        return {"pattern": None, "style": "SM", "color": None, "size": size_raw, "raw": raw_orig}

    m = SKU_RE.match(code)
    if m:
        size_val = m.group(4)
        if size_val:
            size_val = size_val.replace("\n", "").replace("\r", "").replace(" ", "").strip().upper()
        return {
            "pattern": m.group(1) or None,
            "style": m.group(2),
            "color": m.group(3),
            "size": size_val or None,
            "raw": raw_orig,
        }

    parts = code.split("-")
    result = {"pattern": None, "style": None, "color": None, "size": None, "raw": raw_orig}
    if len(parts) >= 2 and parts[0].startswith("K"):
        result["style"] = parts[0]
        if len(parts) >= 3:
            result["color"] = parts[1]
            result["size"] = parts[2].upper() if parts[2] else None
        elif len(parts) == 2:
            result["color"] = parts[1]
    return result


def clean_attribute_set(attr: str) -> str:
    if not attr:
        return ""
    cleaned = attr.replace("\n", "").replace("\r", "").replace(" ", "")
    cleaned = re.sub(r"(\d+)(XL|XXL|XS)", r"\1\2", cleaned)
    return cleaned


def clean_quantity(qty_str: str) -> int:
    if not qty_str:
        return 0
    try:
        return int(str(qty_str).strip())
    except (ValueError, TypeError):
        return 0


def load_all_structured(structured_dir=None) -> list:
    target = structured_dir or STRUCTURED_OUTPUT
    all_items = []
    files = sorted(target.glob("*_structured.json")) + sorted(target.glob("*_structured.json.gz"))
    for f in files:
        if f.name == "extraction_summary.json":
            continue
        if not f.exists():
            continue
        try:
            if f.suffix == ".gz":
                with gzip.open(f, "rt", encoding="utf-8") as fh:
                    data = json.load(fh)
            else:
                with open(f, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            if isinstance(data, list):
                all_items.extend(data)
        except (json.JSONDecodeError, OSError, IOError):
            continue
    return all_items


def _apply_attr_fallback(sku_parsed: dict, attr_clean: str) -> dict:
    fb = _parse_attr_fallback(attr_clean)

    if sku_parsed.get("size"):
        sku_parsed["size"] = _normalize_size(sku_parsed["size"])
    if fb.get("size"):
        fb["size"] = _normalize_size(fb["size"])

    if sku_parsed.get("style") and sku_parsed.get("size") and sku_parsed.get("color"):
        if sku_parsed["size"] not in VALID_SIZES and fb.get("size") in VALID_SIZES:
            sku_parsed["size"] = fb["size"]
        return sku_parsed

    if not sku_parsed.get("style") and fb.get("style"):
        sku_parsed["style"] = fb["style"]
    if not sku_parsed.get("color") and fb.get("color"):
        sku_parsed["color"] = fb["color"]
    if not sku_parsed.get("size") and fb.get("size"):
        sku_parsed["size"] = fb["size"]
    return sku_parsed


def flatten_items(items: list) -> list:
    rows = []
    for item in items:
        attr_clean = clean_attribute_set(item.get("attribute_set", ""))
        sku_parsed = parse_sku_code(item.get("sku_code", ""))
        sku_parsed = _apply_attr_fallback(sku_parsed, attr_clean)
        qty = clean_quantity(item.get("quantity", ""))

        create_time = item.get("create_time", "").strip()
        date_str = item.get("source_date", "")
        time_part = ""
        if " " in create_time:
            date_str_full, time_part = create_time.split(" ", 1)
        else:
            date_str_full = create_time

        sku_code_clean = _clean_sku(item.get("sku_code", "")) if item.get("sku_code") else ""

        rows.append({
            "source_date": item.get("source_date", ""),
            "source_category": item.get("source_category", ""),
            "create_time": create_time,
            "date_display": date_str_full or item.get("source_date", ""),
            "time_part": time_part,
            "attribute_set": attr_clean,
            "sku_id": item.get("sku_id", ""),
            "sku_code": sku_code_clean,
            "quantity": qty,
            "pattern": sku_parsed.get("pattern"),
            "style": sku_parsed.get("style"),
            "color": sku_parsed.get("color"),
            "color_cn": COLOR_MAP.get(sku_parsed.get("color", ""), sku_parsed.get("color", "")),
            "size": sku_parsed.get("size"),
            "order_no": item.get("order_no", ""),
            "skc": item.get("skc", ""),
            "skc_code": item.get("skc_code", ""),
            "tags": ", ".join(item.get("tags", [])),
        })

        for sub in item.get("sub_items", []):
            sub_attr = clean_attribute_set(sub.get("attribute_set", ""))
            sub_sku = parse_sku_code(sub.get("sku_code", ""))
            sub_sku = _apply_attr_fallback(sub_sku, sub_attr)
            sub_qty = clean_quantity(sub.get("quantity", ""))
            sub_sku_clean = _clean_sku(sub.get("sku_code", "")) if sub.get("sku_code") else ""
            rows.append({
                "source_date": item.get("source_date", ""),
                "source_category": item.get("source_category", ""),
                "create_time": create_time,
                "date_display": date_str_full or item.get("source_date", ""),
                "time_part": time_part,
                "attribute_set": sub_attr,
                "sku_id": sub.get("sku_id", ""),
                "sku_code": sub_sku_clean,
                "quantity": sub_qty,
                "pattern": sub_sku.get("pattern"),
                "style": sub_sku.get("style"),
                "color": sub_sku.get("color"),
                "color_cn": COLOR_MAP.get(sub_sku.get("color", ""), sub_sku.get("color", "")),
                "size": sub_sku.get("size"),
                "order_no": item.get("order_no", ""),
                "skc": item.get("skc", ""),
                "skc_code": item.get("skc_code", ""),
                "tags": ", ".join(item.get("tags", [])),
            })

    return rows


_CACHE_TTL = 60  # seconds


def load_and_process(structured_dir=None) -> list:
    global _cache
    target = structured_dir or STRUCTURED_OUTPUT
    cache_key = str(target)
    now = time.time()

    if cache_key in _cache and now - _cache[cache_key]["time"] < _CACHE_TTL:
        return _cache[cache_key]["records"]

    items = load_all_structured(structured_dir)
    rows = flatten_items(items)
    rows = [r for r in rows if r["attribute_set"] != "合计" and r["quantity"] > 0]

    _cache[cache_key] = {"time": now, "records": rows}
    return rows


def filter_records(records: list, filters: dict) -> list:
    result = records

    if filters.get("dates"):
        date_set = set(filters["dates"].split(","))
        result = [r for r in result if r["source_date"] in date_set]
    else:
        if filters.get("date_from"):
            from_key = _date_sort_key(filters["date_from"])
            result = [r for r in result if _date_sort_key(r["source_date"]) >= from_key]
        if filters.get("date_to"):
            to_key = _date_sort_key(filters["date_to"])
            result = [r for r in result if _date_sort_key(r["source_date"]) <= to_key]
    if filters.get("category") and filters["category"] != "ALL":
        cats = filters["category"].split(",") if "," in filters["category"] else [filters["category"]]
        result = [r for r in result if r["source_category"] in cats]
    if filters.get("style"):
        styles = filters["style"].split(",") if "," in filters["style"] else [filters["style"]]
        result = [r for r in result if r["style"] in styles]
    if filters.get("color"):
        colors = filters["color"].split(",") if "," in filters["color"] else [filters["color"]]
        result = [r for r in result if r["color"] in colors]
    if filters.get("size"):
        sizes = filters["size"].split(",") if "," in filters["size"] else [filters["size"]]
        result = [r for r in result if r["size"] in sizes]
    if filters.get("pattern"):
        patterns = filters["pattern"].split(",") if "," in filters["pattern"] else [filters["pattern"]]
        result = [r for r in result if r["pattern"] in patterns]
    if filters.get("keyword"):
        kw = filters["keyword"].lower()
        result = [r for r in result if kw in r["sku_code"].lower() or kw in r["attribute_set"].lower()
                  or kw in r["order_no"].lower() or kw in r["skc"].lower()]

    return result


def aggregate_for_charts(records: list) -> dict:
    date_qty = defaultdict(lambda: defaultdict(int))
    style_qty = defaultdict(int)
    color_qty = defaultdict(int)
    size_qty = defaultdict(int)
    pattern_qty = defaultdict(int)
    color_size_matrix = defaultdict(lambda: defaultdict(int))

    for r in records:
        date_qty[r["source_date"]][r["source_category"]] += r["quantity"]
        if r["style"]:
            style_qty[r["style"]] += r["quantity"]
        if r["color"]:
            color_qty[r["color_cn"] or r["color"]] += r["quantity"]
        if r["size"]:
            size_qty[r["size"]] += r["quantity"]
        if r["pattern"]:
            pattern_qty[r["pattern"]] += r["quantity"]
        if r["color"] and r["size"]:
            color_size_matrix[r["color_cn"] or r["color"]][r["size"]] += r["quantity"]

    dates_sorted = sorted(date_qty.keys(), key=_date_sort_key)
    categories_in_data = sorted(set(r["source_category"] for r in records))

    date_series = {}
    for cat in categories_in_data:
        date_series[cat] = [date_qty[d].get(cat, 0) for d in dates_sorted]

    style_sorted = sorted(style_qty.items(), key=lambda x: -x[1])
    color_sorted = sorted(color_qty.items(), key=lambda x: -x[1])
    size_sorted = sorted(size_qty.items(), key=lambda x: -x[1])
    pattern_sorted = sorted(pattern_qty.items(), key=lambda x: -x[1])[:20]

    all_colors = sorted(color_size_matrix.keys())
    all_sizes_list = []
    seen = set()
    for r in records:
        if r["size"] and r["size"] not in seen:
            all_sizes_list.append(r["size"])
            seen.add(r["size"])

    heatmap_data = []
    for ci, color in enumerate(all_colors):
        for si, size in enumerate(all_sizes_list):
            val = color_size_matrix[color].get(size, 0)
            if val > 0:
                heatmap_data.append([si, ci, val])

    return {
        "dates": dates_sorted,
        "categories": categories_in_data,
        "date_series": date_series,
        "styles": {
            "labels": [s[0] for s in style_sorted],
            "values": [s[1] for s in style_sorted],
        },
        "colors": {
            "labels": [c[0] for c in color_sorted],
            "values": [c[1] for c in color_sorted],
        },
        "sizes": {
            "labels": [s[0] for s in size_sorted],
            "values": [s[1] for s in size_sorted],
        },
        "patterns": {
            "labels": [p[0] for p in pattern_sorted],
            "values": [p[1] for p in pattern_sorted],
        },
        "color_size_heatmap": {
            "colors": all_colors,
            "sizes": all_sizes_list,
            "data": heatmap_data,
        },
    }


def get_summary(records: list) -> dict:
    total_qty = sum(r["quantity"] for r in records)
    unique_orders = len(set(r["order_no"] for r in records if r["order_no"]))
    unique_skus = len(set(r["sku_code"] for r in records if r["sku_code"]))
    unique_styles = len(set(r["style"] for r in records if r["style"]))
    unique_colors = len(set(r["color"] for r in records if r["color"]))
    unique_sizes = len(set(r["size"] for r in records if r["size"]))
    unique_patterns = len(set(r["pattern"] for r in records if r["pattern"]))

    return {
        "total_records": len(records),
        "total_quantity": total_qty,
        "unique_orders": unique_orders,
        "unique_skus": unique_skus,
        "unique_styles": unique_styles,
        "unique_colors": unique_colors,
        "unique_sizes": unique_sizes,
        "unique_patterns": unique_patterns,
    }


def aggregate_by_shop(records: list) -> dict:
    shop_totals = defaultdict(int)
    daily_by_shop = defaultdict(lambda: defaultdict(int))
    shop_sku_qty = defaultdict(lambda: defaultdict(int))

    for r in records:
        cat = r["source_category"]
        qty = r["quantity"]
        date = r["source_date"]
        sku = r["sku_code"]

        shop_totals[cat] += qty
        daily_by_shop[date][cat] += qty
        if sku:
            shop_sku_qty[cat][sku] += qty

    dates_sorted = sorted(daily_by_shop.keys(), key=_date_sort_key)
    shops_sorted = sorted(shop_totals.keys(), key=lambda s: -shop_totals[s])

    daily_matrix = {}
    for d in dates_sorted:
        daily_matrix[d] = {s: daily_by_shop[d].get(s, 0) for s in shops_sorted}

    shop_sku_top = {}
    for shop in shops_sorted:
        skus = sorted(shop_sku_qty[shop].items(), key=lambda x: -x[1])[:20]
        shop_sku_top[shop] = [{"sku": s, "qty": q} for s, q in skus]

    return {
        "shop_totals": {s: shop_totals[s] for s in shops_sorted},
        "dates": dates_sorted,
        "shops": shops_sorted,
        "daily_matrix": daily_matrix,
        "shop_sku_top": shop_sku_top,
    }


def get_filter_options(records: list) -> dict:
    dates = sorted(set(r["source_date"] for r in records), key=_date_sort_key)
    categories = sorted(set(r["source_category"] for r in records))
    styles = sorted(set(r["style"] for r in records if r["style"]))
    colors = sorted(set(r["color"] for r in records if r["color"]))
    sizes = sorted(set(r["size"] for r in records if r["size"]))
    patterns = sorted(set(r["pattern"] for r in records if r["pattern"]))

    return {
        "dates": dates,
        "categories": categories,
        "styles": styles,
        "colors": colors,
        "sizes": sizes,
        "patterns": patterns,
        "color_map": COLOR_MAP,
    }


def build_ai_context(records: list) -> str:
    """Build a compact text summary of filtered records for LLM analysis."""
    if not records:
        return "（无数据）"

    summary = get_summary(records)
    charts = aggregate_for_charts(records)
    shop_data = aggregate_by_shop(records)

    lines = []

    # Overview
    lines.append("=== 数据概览 ===")
    lines.append(f"总记录数: {summary['total_records']:,}")
    lines.append(f"总数量: {summary['total_quantity']:,}")
    lines.append(f"唯一订单数: {summary['unique_orders']:,}")
    lines.append(f"唯一SKU数: {summary['unique_skus']:,}")
    lines.append(f"唯一款式数: {summary['unique_styles']:,}")
    lines.append(f"唯一颜色数: {summary['unique_colors']:,}")
    lines.append(f"唯一尺码数: {summary['unique_sizes']:,}")
    lines.append(f"唯一图案数: {summary['unique_patterns']:,}")
    lines.append("")

    # Date trends
    dates = charts.get("dates", [])
    date_series = charts.get("date_series", {})
    categories = charts.get("categories", [])
    if dates:
        lines.append("=== 日期趋势 ===")
        for d in dates:
            parts = []
            total = 0
            for cat in categories:
                val = date_series.get(cat, [0] * len(dates))
                idx = dates.index(d)
                qty = val[idx] if idx < len(val) else 0
                total += qty
                if qty > 0:
                    parts.append(f"{cat}:{qty}")
            lines.append(f"{d}: 总量 {total:,}" + (f" ({', '.join(parts)})" if parts else ""))
        lines.append("")

    # Style distribution
    styles = charts.get("styles", {})
    if styles.get("labels"):
        total_qty = summary["total_quantity"] or 1
        lines.append("=== 款式分布 (Top 10) ===")
        for i, (label, val) in enumerate(zip(styles["labels"][:10], styles["values"][:10])):
            pct = val / total_qty * 100
            lines.append(f"{label}: {val:,} ({pct:.1f}%)")
        lines.append("")

    # Color distribution
    colors = charts.get("colors", {})
    if colors.get("labels"):
        total_qty = summary["total_quantity"] or 1
        lines.append("=== 颜色分布 (Top 10) ===")
        for i, (label, val) in enumerate(zip(colors["labels"][:10], colors["values"][:10])):
            pct = val / total_qty * 100
            lines.append(f"{label}: {val:,} ({pct:.1f}%)")
        lines.append("")

    # Size distribution
    sizes = charts.get("sizes", {})
    if sizes.get("labels"):
        total_qty = summary["total_quantity"] or 1
        lines.append("=== 尺码分布 ===")
        for label, val in zip(sizes["labels"], sizes["values"]):
            pct = val / total_qty * 100
            lines.append(f"{label}: {val:,} ({pct:.1f}%)")
        lines.append("")

    # Pattern distribution
    patterns = charts.get("patterns", {})
    if patterns.get("labels"):
        lines.append("=== 图案分布 (Top 10) ===")
        for label, val in zip(patterns["labels"][:10], patterns["values"][:10]):
            lines.append(f"{label}: {val:,}")
        lines.append("")

    # Color x Size top combos
    heatmap = charts.get("color_size_heatmap", {})
    if heatmap.get("data"):
        lines.append("=== 颜色x尺码 热门组合 (Top 10) ===")
        color_names = heatmap.get("colors", [])
        size_names = heatmap.get("sizes", [])
        sorted_data = sorted(heatmap["data"], key=lambda x: -x[2])[:10]
        for si, ci, val in sorted_data:
            c = color_names[ci] if ci < len(color_names) else "?"
            s = size_names[si] if si < len(size_names) else "?"
            lines.append(f"{c}-{s}: {val:,}")
        lines.append("")

    # Shop comparison
    shop_totals = shop_data.get("shop_totals", {})
    shop_dates = shop_data.get("dates", [])
    num_dates = len(shop_dates) or 1
    if shop_totals:
        total_qty = sum(shop_totals.values()) or 1
        lines.append("=== 店铺对比 ===")
        for shop, qty in shop_totals.items():
            pct = qty / total_qty * 100
            avg = qty / num_dates
            lines.append(f"{shop}: 总量 {qty:,} ({pct:.1f}%), 日均 {avg:.0f}")
        lines.append("")

    return "\n".join(lines)
