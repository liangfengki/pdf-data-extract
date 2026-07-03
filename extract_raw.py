import sys
import json
import pdfplumber
from pathlib import Path
from config import PDF_ROOT, ensure_output_dirs, RAW_OUTPUT


def extract_page_data(page, page_num):
    text = page.extract_text() or ""
    tables = page.extract_tables()
    chars = page.chars[:50] if page.chars else []

    table_data = []
    for t_idx, table in enumerate(tables):
        table_data.append({
            "table_index": t_idx,
            "rows": table,
            "row_count": len(table),
            "col_count": len(table[0]) if table else 0,
        })

    sample_chars = []
    for c in chars:
        sample_chars.append({
            "text": c.get("text", ""),
            "x0": round(c.get("x0", 0), 2),
            "top": round(c.get("top", 0), 2),
            "x1": round(c.get("x1", 0), 2),
            "bottom": round(c.get("bottom", 0), 2),
            "fontname": c.get("fontname", ""),
            "size": round(c.get("size", 0), 2),
        })

    return {
        "page_num": page_num,
        "width": float(page.width),
        "height": float(page.height),
        "text": text,
        "tables": table_data,
        "char_count": len(page.chars) if page.chars else 0,
        "sample_chars": sample_chars,
    }


def extract_pdf(pdf_path: str):
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        print(f"ERROR: File not found: {pdf_path}")
        return

    print(f"=== Extracting: {pdf_path} ===")
    print(f"File size: {pdf_path.stat().st_size / 1024:.1f} KB")
    print()

    with pdfplumber.open(pdf_path) as pdf:
        total_pages = len(pdf.pages)
        print(f"Total pages: {total_pages}")
        print("=" * 60)

        all_pages = []
        for i, page in enumerate(pdf.pages):
            page_data = extract_page_data(page, i + 1)
            all_pages.append(page_data)

            print(f"\n{'='*60}")
            print(f"  PAGE {i+1} / {total_pages}")
            print(f"  Size: {page_data['width']:.0f} x {page_data['height']:.0f}")
            print(f"  Characters: {page_data['char_count']}")
            print(f"  Tables found: {len(page_data['tables'])}")
            print(f"{'='*60}")

            print(f"\n--- RAW TEXT ---")
            if page_data["text"]:
                print(page_data["text"])
            else:
                print("(no text extracted)")

            if page_data["tables"]:
                print(f"\n--- TABLES ---")
                for t in page_data["tables"]:
                    print(f"\n  Table {t['table_index']}: {t['row_count']} rows x {t['col_count']} cols")
                    for r_idx, row in enumerate(t["rows"]):
                        print(f"    Row {r_idx}: {row}")

            if page_data["sample_chars"]:
                print(f"\n--- SAMPLE CHAR STYLES (first 20) ---")
                for c in page_data["sample_chars"][:20]:
                    print(f"    '{c['text']}' font={c['fontname']} size={c['size']} @ ({c['x0']},{c['top']})-({c['x1']},{c['bottom']})")

        ensure_output_dirs()
        output_file = RAW_OUTPUT / f"{pdf_path.stem}_raw.json"
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump({
                "source_file": str(pdf_path),
                "total_pages": total_pages,
                "pages": all_pages,
            }, f, ensure_ascii=False, indent=2)

        print(f"\n{'='*60}")
        print(f"Raw JSON saved to: {output_file}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target = sys.argv[1]
    else:
        target = str(PDF_ROOT / "4.19" / "CK" / "4.19.pdf")

    extract_pdf(target)
