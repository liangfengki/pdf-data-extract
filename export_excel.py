import json
import sys
import pandas as pd
from pathlib import Path
from config import STRUCTURED_OUTPUT, EXCEL_OUTPUT, OUTPUT_ROOT, ensure_output_dirs, CATEGORIES


def load_all_structured(structured_dir=None) -> dict:
    target = structured_dir or STRUCTURED_OUTPUT
    by_category = {cat: [] for cat in CATEGORIES}
    by_category["OTHER"] = []

    for f in sorted(target.glob("*_structured.json")):
        if f.name == "extraction_summary.json":
            continue
        with open(f, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            if isinstance(data, list):
                for item in data:
                    cat = item.get("source_category", "OTHER")
                    if cat not in by_category:
                        cat = "OTHER"
                    by_category[cat].append(item)
    return by_category


def load_validation_issues() -> dict:
    report_file = OUTPUT_ROOT / "validation_report.json"
    if not report_file.exists():
        return {}
    with open(report_file, "r", encoding="utf-8") as f:
        report = json.load(f)

    issue_map = {}
    for issue in report.get("issues", []):
        key = (issue.get("source_file", ""), issue.get("source_page", ""), issue.get("sequence", ""))
        if key not in issue_map:
            issue_map[key] = []
        issue_map[key].append(issue)
    return issue_map


def flatten_item(item: dict) -> dict:
    main_row = {
        "source_file": item.get("source_file", ""),
        "source_category": item.get("source_category", ""),
        "source_date": item.get("source_date", ""),
        "source_page": item.get("source_page", ""),
        "print_time": item.get("print_time", ""),
        "sequence": item.get("sequence", ""),
        "skc": item.get("skc", ""),
        "skc_code": item.get("skc_code", ""),
        "parent_order_no": item.get("parent_order_no", ""),
        "order_no": item.get("order_no", ""),
        "create_time": item.get("create_time", ""),
        "required_ship_time": item.get("required_ship_time", ""),
        "tags": ", ".join(item.get("tags", [])),
        "attribute_set": item.get("attribute_set", ""),
        "sku_id": item.get("sku_id", ""),
        "sku_code": item.get("sku_code", ""),
        "quantity": item.get("quantity", ""),
        "picked_qty": item.get("picked_qty", ""),
        "subtotal_qty": item.get("subtotal_qty", ""),
        "is_continuation": False,
    }
    rows = [main_row]

    for sub in item.get("sub_items", []):
        sub_row = {
            "source_file": item.get("source_file", ""),
            "source_category": item.get("source_category", ""),
            "source_date": item.get("source_date", ""),
            "source_page": item.get("source_page", ""),
            "print_time": item.get("print_time", ""),
            "sequence": item.get("sequence", ""),
            "skc": item.get("skc", ""),
            "skc_code": item.get("skc_code", ""),
            "parent_order_no": item.get("parent_order_no", ""),
            "order_no": item.get("order_no", ""),
            "create_time": item.get("create_time", ""),
            "required_ship_time": item.get("required_ship_time", ""),
            "tags": ", ".join(item.get("tags", [])),
            "attribute_set": sub.get("attribute_set", ""),
            "sku_id": sub.get("sku_id", ""),
            "sku_code": sub.get("sku_code", ""),
            "quantity": sub.get("quantity", ""),
            "picked_qty": sub.get("picked_qty", ""),
            "subtotal_qty": "",
            "is_continuation": True,
        }
        rows.append(sub_row)

    return rows


def export_category(category: str, items: list, issue_map: dict, excel_dir=None):
    target_dir = excel_dir or EXCEL_OUTPUT
    all_rows = []
    for item in items:
        all_rows.extend(flatten_item(item))

    if not all_rows:
        print(f"  [{category}] No data, skipping")
        return

    df = pd.DataFrame(all_rows)

    has_issues = []
    for _, row in df.iterrows():
        key = (row["source_file"], row["source_page"], row["sequence"])
        issues = issue_map.get(key, [])
        if issues:
            error_msgs = [f"{i['level']}: {i['field']} - {i['message']}" for i in issues]
            has_issues.append("; ".join(error_msgs))
        else:
            has_issues.append("")
    df["validation_issues"] = has_issues

    output_file = target_dir / f"{category}.xlsx"

    with pd.ExcelWriter(output_file, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name=category, index=False)

        ws = writer.sheets[category]
        for col_idx, col_name in enumerate(df.columns, 1):
            max_len = max(
                df[col_name].astype(str).str.len().max(),
                len(col_name)
            )
            ws.column_dimensions[chr(64 + col_idx) if col_idx <= 26 else "A"].width = min(max_len + 2, 40)

        from openpyxl.styles import PatternFill
        red_fill = PatternFill(start_color="FFCCCC", end_color="FFCCCC", fill_type="solid")
        yellow_fill = PatternFill(start_color="FFFFCC", end_color="FFFFCC", fill_type="solid")

        for row_idx in range(2, len(df) + 2):
            cell = ws.cell(row=row_idx, column=len(df.columns))
            if cell.value and "ERROR" in str(cell.value):
                for col_idx in range(1, len(df.columns) + 1):
                    ws.cell(row=row_idx, column=col_idx).fill = red_fill
            elif cell.value and "WARNING" in str(cell.value):
                for col_idx in range(1, len(df.columns) + 1):
                    ws.cell(row=row_idx, column=col_idx).fill = yellow_fill

    print(f"  [{category}] {len(all_rows)} rows -> {output_file}")


def run_export(user_dirs=None):
    ensure_output_dirs()
    structured_dir = user_dirs["structured"] if user_dirs else None
    excel_dir = user_dirs["excel"] if user_dirs else None
    target_excel = excel_dir or EXCEL_OUTPUT

    by_category = load_all_structured(structured_dir)
    issue_map = load_validation_issues()

    total_rows = 0
    for cat, items in by_category.items():
        if items:
            export_category(cat, items, issue_map, excel_dir)
            total_rows += sum(1 + len(it.get("sub_items", [])) for it in items)

    all_rows = []
    for cat, items in by_category.items():
        for item in items:
            all_rows.extend(flatten_item(item))

    if all_rows:
        combined_file = target_excel / "ALL_CATEGORIES.xlsx"
        df = pd.DataFrame(all_rows)
        has_issues = []
        for _, row in df.iterrows():
            key = (row["source_file"], row["source_page"], row["sequence"])
            issues = issue_map.get(key, [])
            if issues:
                error_msgs = [f"{i['level']}: {i['field']} - {i['message']}" for i in issues]
                has_issues.append("; ".join(error_msgs))
            else:
                has_issues.append("")
        df["validation_issues"] = has_issues

        with pd.ExcelWriter(combined_file, engine="openpyxl") as writer:
            for cat in CATEGORIES + ["OTHER"]:
                cat_df = df[df["source_category"] == cat]
                if not cat_df.empty:
                    cat_df.to_excel(writer, sheet_name=cat, index=False)
        print(f"  [ALL] Combined file -> {combined_file}")

    print(f"\n{'='*60}")
    print(f"  EXPORT COMPLETE")
    print(f"  Total rows: {total_rows}")
    print(f"  Output: {target_excel}")
    print(f"{'='*60}")


if __name__ == "__main__":
    run_export()
