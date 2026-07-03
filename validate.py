import json
import re
import sys
from pathlib import Path
from config import STRUCTURED_OUTPUT, OUTPUT_ROOT, ensure_output_dirs


def load_all_structured() -> list:
    all_items = []
    for f in sorted(STRUCTURED_OUTPUT.glob("*_structured.json")):
        if f.name == "extraction_summary.json":
            continue
        with open(f, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            if isinstance(data, list):
                all_items.extend(data)
    return all_items


def validate_type_checks(item: dict, idx: int) -> list:
    issues = []

    if not item.get("sku_id") or not item["sku_id"].strip():
        issues.append({
            "level": "ERROR",
            "rule": "type_check",
            "field": "sku_id",
            "message": "SKU ID is empty",
        })

    qty = item.get("quantity", "").strip()
    if qty:
        try:
            q = int(qty)
            if q <= 0:
                issues.append({
                    "level": "WARNING",
                    "rule": "type_check",
                    "field": "quantity",
                    "message": f"Quantity is non-positive: {qty}",
                })
        except ValueError:
            issues.append({
                "level": "ERROR",
                "rule": "type_check",
                "field": "quantity",
                "message": f"Quantity is not a valid number: {qty}",
            })

    create_time = item.get("create_time", "").strip()
    if create_time:
        if not re.match(r"\d{4}-\d{2}-\d{2}(\s+\d{2}:\d{2})?", create_time):
            issues.append({
                "level": "WARNING",
                "rule": "type_check",
                "field": "create_time",
                "message": f"Unexpected time format: {create_time}",
            })

    ship_time = item.get("required_ship_time", "").strip()
    if ship_time:
        if not re.match(r"\d{4}-\d{2}-\d{2}(\s+\d{2}:\d{2})?", ship_time):
            issues.append({
                "level": "WARNING",
                "rule": "type_check",
                "field": "required_ship_time",
                "message": f"Unexpected time format: {ship_time}",
            })

    return issues


def validate_logic_checks(item: dict, idx: int) -> list:
    issues = []

    if item.get("sub_items"):
        sub_qty_sum = 0
        for sub in item["sub_items"]:
            try:
                sub_qty_sum += int(sub.get("quantity", "0"))
            except ValueError:
                pass

        subtotal = item.get("subtotal_qty", "")
        if subtotal:
            try:
                expected = int(subtotal)
                if sub_qty_sum + int(item.get("quantity", "0")) != expected:
                    issues.append({
                        "level": "WARNING",
                        "rule": "logic_check",
                        "field": "subtotal_qty",
                        "message": f"Subtotal mismatch: main={item.get('quantity')}, subs={sub_qty_sum}, declared={subtotal}",
                    })
            except ValueError:
                pass

    create_time = item.get("create_time", "").strip()
    ship_time = item.get("required_ship_time", "").strip()
    if create_time and ship_time:
        try:
            create_clean = re.sub(r"\s+", " ", create_time)
            ship_clean = re.sub(r"\s+", " ", ship_time)
            if create_clean > ship_clean:
                issues.append({
                    "level": "WARNING",
                    "rule": "logic_check",
                    "field": "time_order",
                    "message": f"Create time ({create_time}) > Ship time ({ship_time})",
                })
        except Exception:
            pass

    sku_code = item.get("sku_code", "").strip()
    attr = item.get("attribute_set", "").strip()
    if sku_code and attr:
        attr_clean = attr.replace("-", "").replace(" ", "").upper()
        if attr_clean and attr_clean not in sku_code.replace("-", "").replace(" ", "").upper():
            pass

    return issues


def validate_completeness(item: dict, idx: int) -> list:
    issues = []

    required_fields = ["skc", "skc_code", "order_no", "attribute_set", "sku_id", "quantity"]
    for field in required_fields:
        val = item.get(field, "")
        if isinstance(val, str) and not val.strip():
            issues.append({
                "level": "WARNING",
                "rule": "completeness",
                "field": field,
                "message": f"Required field '{field}' is empty",
            })

    return issues


def validate_item(item: dict, idx: int) -> list:
    issues = []
    issues.extend(validate_type_checks(item, idx))
    issues.extend(validate_logic_checks(item, idx))
    issues.extend(validate_completeness(item, idx))
    return issues


def run_validation():
    ensure_output_dirs()

    items = load_all_structured()
    print(f"Loaded {len(items)} items for validation")

    all_issues = []
    items_with_issues = 0
    error_count = 0
    warning_count = 0

    for idx, item in enumerate(items):
        issues = validate_item(item, idx)
        if issues:
            items_with_issues += 1
            for issue in issues:
                issue["item_index"] = idx
                issue["source_file"] = item.get("source_file", "")
                issue["source_page"] = item.get("source_page", "")
                issue["sequence"] = item.get("sequence", "")
                issue["order_no"] = item.get("order_no", "")
                if issue["level"] == "ERROR":
                    error_count += 1
                else:
                    warning_count += 1
            all_issues.extend(issues)

    report = {
        "total_items_validated": len(items),
        "items_with_issues": items_with_issues,
        "total_errors": error_count,
        "total_warnings": warning_count,
        "issues": all_issues,
    }

    report_file = OUTPUT_ROOT / "validation_report.json"
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"\n{'='*60}")
    print(f"  VALIDATION COMPLETE")
    print(f"  Items validated: {len(items)}")
    print(f"  Items with issues: {items_with_issues}")
    print(f"  Errors: {error_count}")
    print(f"  Warnings: {warning_count}")
    print(f"  Report: {report_file}")
    print(f"{'='*60}")

    if error_count > 0:
        print(f"\n  Top errors:")
        error_items = [i for i in all_issues if i["level"] == "ERROR"]
        for e in error_items[:10]:
            print(f"    [{e['source_file']}] p{e['source_page']} seq={e['sequence']}: {e['field']} - {e['message']}")
        if len(error_items) > 10:
            print(f"    ... and {len(error_items) - 10} more")

    return report


if __name__ == "__main__":
    run_validation()
