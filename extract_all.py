import os
import re
import sys
import json
import time
import pdfplumber
from pathlib import Path
from config import (
    PDF_ROOT, CATEGORIES, RAW_OUTPUT, STRUCTURED_OUTPUT,
    ensure_output_dirs, get_all_dates, get_pdf_files,
    LLM_API_KEY, LLM_BASE_URL, LLM_MODEL,
)


def _extract_value(line: str, prefix_cn: str, prefix_en: str) -> str:
    if line.startswith(prefix_cn):
        return line[len(prefix_cn):].strip()
    if line.startswith(prefix_en):
        return line[len(prefix_en):].strip()
    return ""


_TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_product_info(text: str) -> dict:
    if not text:
        return {}

    result = {}
    lines = text.strip().split("\n")
    pending_time_field = None

    for line in lines:
        line = line.strip()
        if not line:
            continue

        if pending_time_field and _TIME_RE.match(line):
            result[pending_time_field] += " " + line
            pending_time_field = None
            continue
        pending_time_field = None

        if line.startswith("SKC：") or line.startswith("SKC:"):
            result["skc"] = _extract_value(line, "SKC：", "SKC:")
        elif line.startswith("SKC货号：") or line.startswith("SKC货号:"):
            result["skc_code"] = _extract_value(line, "SKC货号：", "SKC货号:")
        elif line.startswith("备货母单号：") or line.startswith("备货母单号:"):
            val = _extract_value(line, "备货母单号：", "备货母单号:")
            if "parent_order_no" in result and val.isdigit() and len(val) <= 3:
                result["parent_order_no"] += val
            else:
                result["parent_order_no"] = val
        elif line.startswith("备货单号：") or line.startswith("备货单号:"):
            result["order_no"] = _extract_value(line, "备货单号：", "备货单号:")
        elif line.startswith("创建时间：") or line.startswith("创建时间:"):
            val = _extract_value(line, "创建时间：", "创建时间:")
            result["create_time"] = val
            if _DATE_ONLY_RE.match(val):
                pending_time_field = "create_time"
        elif line.startswith("要求发货时间：") or line.startswith("要求发货时间:"):
            val = _extract_value(line, "要求发货时间：", "要求发货时间:")
            result["required_ship_time"] = val
            if _DATE_ONLY_RE.match(val):
                pending_time_field = "required_ship_time"
        elif "【" in line and "】" in line:
            tags = re.findall(r"【([^】]+)】", line)
            result.setdefault("tags", []).extend(tags)
        elif line.isdigit() and len(line) <= 3:
            if "order_no" not in result:
                if "parent_order_no" in result:
                    result["parent_order_no"] += line
                else:
                    pass

    return result


def parse_table_row(row: list, prev_context: dict | None) -> dict | list:
    seq = row[0]
    product_info_raw = row[1] or ""
    attr_set = row[2] or ""
    sku_id = row[3] or ""
    sku_code = row[4] or ""
    quantity = row[5] or ""
    picked_qty = row[6] or ""

    if attr_set.strip() == "合计":
        return {
            "_type": "subtotal",
            "subtotal_qty": quantity.strip(),
        }

    if seq is None and attr_set.strip() != "合计":
        return {
            "_type": "continuation",
            "attribute_set": attr_set.strip(),
            "sku_id": sku_id.strip(),
            "sku_code": sku_code.strip(),
            "quantity": quantity.strip(),
            "picked_qty": picked_qty.strip(),
        }

    parsed_info = parse_product_info(product_info_raw)

    record = {
        "_type": "item",
        "sequence": seq.strip() if seq else "",
        "skc": parsed_info.get("skc", ""),
        "skc_code": parsed_info.get("skc_code", ""),
        "parent_order_no": parsed_info.get("parent_order_no", ""),
        "order_no": parsed_info.get("order_no", ""),
        "create_time": parsed_info.get("create_time", ""),
        "required_ship_time": parsed_info.get("required_ship_time", ""),
        "tags": parsed_info.get("tags", []),
        "attribute_set": attr_set.strip(),
        "sku_id": sku_id.strip(),
        "sku_code": sku_code.strip(),
        "quantity": quantity.strip(),
        "picked_qty": picked_qty.strip(),
    }

    return record


def extract_single_pdf(pdf_path: str, category: str, date: str) -> list:
    pdf_path = Path(pdf_path)
    all_items = []

    with pdfplumber.open(pdf_path) as pdf:
        for page_idx, page in enumerate(pdf.pages):
            page_num = page_idx + 1
            tables = page.extract_tables()
            text = page.extract_text() or ""

            header_match = re.search(r"打印时间[：:](.+?)\s+拣货单\s+(\d+)/(\d+)", text)
            print_time = header_match.group(1).strip() if header_match else ""
            page_seq = f"{header_match.group(2)}/{header_match.group(3)}" if header_match else ""

            for t_idx, table in enumerate(tables):
                if not table or len(table) < 2:
                    continue

                header = table[0]
                if not header or header[0] != "序号":
                    continue

                prev_context = None
                current_item = None

                for r_idx in range(1, len(table)):
                    row = table[r_idx]
                    result = parse_table_row(row, prev_context)

                    if isinstance(result, dict) and result.get("_type") == "item":
                        if current_item:
                            all_items.append(current_item)

                        current_item = {
                            "source_file": str(pdf_path),
                            "source_category": category,
                            "source_date": date,
                            "source_page": page_num,
                            "print_time": print_time,
                            "page_sequence": page_seq,
                            **{k: v for k, v in result.items() if k != "_type"},
                            "sub_items": [],
                        }

                    elif isinstance(result, dict) and result.get("_type") == "continuation":
                        if current_item:
                            current_item["sub_items"].append({
                                "attribute_set": result["attribute_set"],
                                "sku_id": result["sku_id"],
                                "sku_code": result["sku_code"],
                                "quantity": result["quantity"],
                                "picked_qty": result["picked_qty"],
                            })

                    elif isinstance(result, dict) and result.get("_type") == "subtotal":
                        if current_item:
                            current_item["subtotal_qty"] = result["subtotal_qty"]

                if current_item:
                    all_items.append(current_item)

    return all_items


def call_llm_for_cleanup(items: list, pdf_path: str) -> list:
    if not LLM_API_KEY:
        return items

    try:
        from openai import OpenAI

        client_kwargs = {"api_key": LLM_API_KEY}
        if LLM_BASE_URL:
            client_kwargs["base_url"] = LLM_BASE_URL
        client = OpenAI(**client_kwargs)

        batch_size = 10
        cleaned_items = []

        for i in range(0, len(items), batch_size):
            batch = items[i:i + batch_size]
            prompt = f"""你是一个数据清洗助手。以下是PDF拣货单提取的结构化数据，请检查并修正以下问题：
1. 时间格式统一为 YYYY-MM-DD HH:MM
2. 属性集格式统一为 "颜色-尺码"（如 "黑色-XL"）
3. SKU货号中可能有换行符导致的断裂（如 "D1307B-K008-HS-XX\\nL" 应为 "D1307B-K008-HS-XXL"）
4. 清理tags列表中可能的重复项
5. 检查数量是否为有效数字

请直接返回修正后的JSON数组，不要添加额外说明。输入数据：
{json.dumps(batch, ensure_ascii=False, indent=2)}"""

            try:
                response = client.chat.completions.create(
                    model=LLM_MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    response_format={"type": "json_object"},
                )
                content = response.choices[0].message.content
                parsed = json.loads(content)
                if isinstance(parsed, dict) and "items" in parsed:
                    cleaned_items.extend(parsed["items"])
                elif isinstance(parsed, list):
                    cleaned_items.extend(parsed)
                else:
                    cleaned_items.extend(batch)
            except Exception as e:
                print(f"  LLM batch {i//batch_size + 1} failed: {e}")
                cleaned_items.extend(batch)

            if i + batch_size < len(items):
                time.sleep(0.5)

        return cleaned_items

    except ImportError:
        print("  openai not installed, skipping LLM cleanup")
        return items
    except Exception as e:
        print(f"  LLM cleanup error: {e}")
        return items


def process_single_pdf(pdf_path: str, category: str, date: str, use_llm: bool = False) -> list:
    pdf_path = Path(pdf_path)
    cache_file = STRUCTURED_OUTPUT / f"{date}_{category}_{pdf_path.stem}_structured.json"

    if cache_file.exists():
        print(f"  [CACHED] {pdf_path.name}")
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)

    print(f"  Extracting: {pdf_path.name}")
    items = extract_single_pdf(str(pdf_path), category, date)
    print(f"    -> {len(items)} items found")

    if use_llm and LLM_API_KEY:
        print(f"    -> Running LLM cleanup...")
        items = call_llm_for_cleanup(items, str(pdf_path))

    with open(cache_file, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

    return items


def run_batch(use_llm: bool = False, dates: list | None = None, categories: list | None = None):
    ensure_output_dirs()

    if dates is None:
        dates = get_all_dates()
    if categories is None:
        categories = CATEGORIES

    all_results = {}
    total_items = 0
    total_pdfs = 0
    errors = []

    for date in dates:
        print(f"\n{'='*60}")
        print(f"  Date: {date}")
        print(f"{'='*60}")

        for cat in categories:
            pdfs = get_pdf_files(date, cat)
            if not pdfs:
                continue

            print(f"\n  [{cat}] {len(pdfs)} PDF(s)")
            for pdf_path in pdfs:
                try:
                    items = process_single_pdf(str(pdf_path), cat, date, use_llm)
                    key = f"{date}/{cat}/{pdf_path.stem}"
                    all_results[key] = items
                    total_items += len(items)
                    total_pdfs += 1
                except Exception as e:
                    error_msg = f"{date}/{cat}/{pdf_path.name}: {e}"
                    print(f"    ERROR: {error_msg}")
                    errors.append(error_msg)

    summary_file = STRUCTURED_OUTPUT / "extraction_summary.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump({
            "total_pdfs_processed": total_pdfs,
            "total_items_extracted": total_items,
            "errors": errors,
            "dates_processed": dates,
            "categories_processed": categories,
        }, f, ensure_ascii=False, indent=2)

    print(f"\n{'='*60}")
    print(f"  EXTRACTION COMPLETE")
    print(f"  PDFs processed: {total_pdfs}")
    print(f"  Items extracted: {total_items}")
    print(f"  Errors: {len(errors)}")
    print(f"  Summary: {summary_file}")
    print(f"{'='*60}")

    return all_results


if __name__ == "__main__":
    use_llm = "--llm" in sys.argv
    target_dates = None
    target_cats = None

    for arg in sys.argv[1:]:
        if arg.startswith("--date="):
            target_dates = [arg.split("=", 1)[1]]
        elif arg.startswith("--cat="):
            target_cats = [arg.split("=", 1)[1]]
        elif arg == "--llm":
            use_llm = True

    run_batch(use_llm=use_llm, dates=target_dates, categories=target_cats)
