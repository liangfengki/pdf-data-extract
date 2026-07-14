
import os
import re
import json
import sys
import gzip
import glob as globmod
import logging
from pathlib import Path
from flask import Flask, render_template, request, jsonify, send_file, session, redirect, url_for, Response
from config import STRUCTURED_OUTPUT, EXCEL_OUTPUT, ensure_output_dirs, CATEGORIES, SECRET_KEY, get_user_dirs, DB_PATH, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
from auth import (
    init_db, verify_user, get_user_by_id, login_required, admin_required,
    list_users, delete_user, update_password, create_user, rename_user,
)
from data_processor import (
    load_and_process, filter_records, aggregate_for_charts,
    get_summary, get_filter_options, aggregate_by_shop, clear_cache,
    build_ai_context,
)
from inventory_api import bp as inventory_bp
import blob_store

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
app.register_blueprint(inventory_bp)

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

# LLM client initialization
llm_client = None
if LLM_API_KEY:
    try:
        from openai import OpenAI
        _kwargs = {"api_key": LLM_API_KEY}
        if LLM_BASE_URL:
            _kwargs["base_url"] = LLM_BASE_URL
        llm_client = OpenAI(**_kwargs)
    except Exception:
        pass


def compress_existing_json():
    """Compress existing .json files to .json.gz on startup."""
    if os.getenv("VERCEL"):
        return
    from config import DATA_ROOT as data_root
    if not data_root.exists():
        return
    for user_dir in data_root.iterdir():
        if not user_dir.is_dir() or user_dir.name == "users.db":
            continue
        structured_dir = user_dir / "structured"
        if not structured_dir.exists():
            continue
        for f in structured_dir.glob("*_structured.json"):
            gz_path = f.with_suffix(f.suffix + ".gz")
            if gz_path.exists():
                continue
            try:
                with open(f, "rb") as src, gzip.open(gz_path, "wb") as dst:
                    dst.write(src.read())
                f.unlink()
            except Exception:
                pass


if not os.getenv("VERCEL"):
    ensure_output_dirs()
init_db()
compress_existing_json()


@app.route("/", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = verify_user(username, password)
        if user:
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["is_admin"] = user["is_admin"]
            return redirect(url_for("index"))
        error = "用户名或密码错误"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/platform")
@login_required
def index():
    return render_template("index.html", username=session.get("username", ""), is_admin=session.get("is_admin", 0))


@app.route("/admin")
@login_required
@admin_required
def admin_page():
    return render_template("admin.html", username=session.get("username", ""))


@app.route("/admin/api/users", methods=["GET"])
@login_required
@admin_required
def admin_list_users():
    users = list_users()
    return jsonify({"users": users})


@app.route("/admin/api/users", methods=["POST"])
@login_required
@admin_required
def admin_create_user():
    data = request.get_json(silent=True) or {}
    username = data.get("username", "").strip()
    password = data.get("password", "")
    if not username or not password:
        return jsonify({"error": "用户名和密码不能为空"}), 400
    if len(password) < 6:
        return jsonify({"error": "密码至少6位"}), 400
    ok = create_user(username, password)
    if not ok:
        return jsonify({"error": "用户名已存在"}), 400
    return jsonify({"success": True})


@app.route("/admin/api/users/<int:user_id>", methods=["DELETE"])
@login_required
@admin_required
def admin_delete_user(user_id):
    if user_id == session["user_id"]:
        return jsonify({"error": "不能删除自己"}), 400
    ok, msg = delete_user(user_id)
    if not ok:
        return jsonify({"error": msg}), 400
    return jsonify({"success": True, "message": msg})


@app.route("/admin/api/users/<int:user_id>/reset-password", methods=["POST"])
@login_required
@admin_required
def admin_reset_password(user_id):
    data = request.get_json(silent=True) or {}
    new_password = data.get("password", "")
    if not new_password or len(new_password) < 6:
        return jsonify({"error": "密码至少6位"}), 400
    user = get_user_by_id(user_id)
    if not user:
        return jsonify({"error": "用户不存在"}), 404
    update_password(user["username"], new_password)
    return jsonify({"success": True})


@app.route("/admin/api/users/<int:user_id>/rename", methods=["POST"])
@login_required
@admin_required
def admin_rename_user(user_id):
    data = request.get_json(silent=True) or {}
    new_username = data.get("new_username", "").strip()
    if not new_username:
        return jsonify({"error": "新用户名不能为空"}), 400
    if len(new_username) < 2:
        return jsonify({"error": "用户名至少2个字符"}), 400
    user = get_user_by_id(user_id)
    if not user:
        return jsonify({"error": "用户不存在"}), 404
    old_username = user["username"]
    if old_username == new_username:
        return jsonify({"error": "新用户名与原用户名相同"}), 400
    ok, msg = rename_user(old_username, new_username)
    if not ok:
        return jsonify({"error": msg}), 400
    # Move user data directory
    from config import DATA_ROOT
    old_dir = DATA_ROOT / old_username
    new_dir = DATA_ROOT / new_username
    try:
        if old_dir.exists():
            old_dir.rename(new_dir)
    except Exception:
        pass
    # Update session if admin renamed themselves
    if session.get("username") == old_username:
        session["username"] = new_username
    return jsonify({"success": True})


@app.route("/api/change-password", methods=["POST"])
@login_required
def api_change_password():
    data = request.get_json(silent=True) or {}
    current = data.get("current_password", "")
    new_pw = data.get("new_password", "")
    confirm = data.get("confirm_password", "")
    if not current or not new_pw or not confirm:
        return jsonify({"error": "所有字段都必填"}), 400
    if new_pw != confirm:
        return jsonify({"error": "两次输入的新密码不一致"}), 400
    if len(new_pw) < 6:
        return jsonify({"error": "新密码至少6位"}), 400
    user = verify_user(session["username"], current)
    if not user:
        return jsonify({"error": "当前密码错误"}), 400
    update_password(session["username"], new_pw)
    return jsonify({"success": True})


@app.route("/api/change-username", methods=["POST"])
@login_required
def api_change_username():
    data = request.get_json(silent=True) or {}
    new_username = data.get("new_username", "").strip()
    password = data.get("password", "")
    if not new_username or not password:
        return jsonify({"error": "所有字段都必填"}), 400
    if len(new_username) < 2:
        return jsonify({"error": "用户名至少2个字符"}), 400
    old_username = session["username"]
    if old_username == new_username:
        return jsonify({"error": "新用户名与原用户名相同"}), 400
    # Verify password
    user = verify_user(old_username, password)
    if not user:
        return jsonify({"error": "密码错误"}), 400
    ok, msg = rename_user(old_username, new_username)
    if not ok:
        return jsonify({"error": msg}), 400
    # Move user data directory
    from config import DATA_ROOT
    old_dir = DATA_ROOT / old_username
    new_dir = DATA_ROOT / new_username
    try:
        if old_dir.exists():
            old_dir.rename(new_dir)
    except Exception:
        pass
    session["username"] = new_username
    return jsonify({"success": True})


@app.route("/api/categories", methods=["GET"])
@login_required
def api_categories():
    """Get all available categories including dynamically discovered ones."""
    from config import get_all_categories
    all_categories = get_all_categories()
    return jsonify({"categories": all_categories})


@app.route("/api/data", methods=["GET"])
@login_required
def api_data():
    user_dirs = get_user_dirs(session["username"])
    records = load_and_process(user_dirs["structured"])

    filters = {
        "date_from": request.args.get("date_from"),
        "date_to": request.args.get("date_to"),
        "dates": request.args.get("dates"),
        "category": request.args.get("category"),
        "style": request.args.get("style"),
        "color": request.args.get("color"),
        "size": request.args.get("size"),
        "pattern": request.args.get("pattern"),
        "keyword": request.args.get("keyword"),
    }
    filters = {k: v for k, v in filters.items() if v}

    filtered = filter_records(records, filters)

    page = int(request.args.get("page", 1))
    per_page = int(request.args.get("per_page", 100))
    offset = (page - 1) * per_page
    total = len(filtered)
    page_data = filtered[offset:offset + per_page]

    return jsonify({
        "records": page_data,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": (total + per_page - 1) // per_page,
    })


@app.route("/api/summary", methods=["GET"])
@login_required
def api_summary():
    user_dirs = get_user_dirs(session["username"])
    records = load_and_process(user_dirs["structured"])

    filters = {
        "date_from": request.args.get("date_from"),
        "date_to": request.args.get("date_to"),
        "dates": request.args.get("dates"),
        "category": request.args.get("category"),
        "style": request.args.get("style"),
        "color": request.args.get("color"),
        "size": request.args.get("size"),
        "pattern": request.args.get("pattern"),
        "keyword": request.args.get("keyword"),
    }
    filters = {k: v for k, v in filters.items() if v}

    filtered = filter_records(records, filters)
    charts = aggregate_for_charts(filtered)
    summary = get_summary(filtered)
    options = get_filter_options(records)

    return jsonify({
        "summary": summary,
        "charts": charts,
        "options": options,
    })


@app.route("/api/shop-analysis", methods=["GET"])
@login_required
def api_shop_analysis():
    user_dirs = get_user_dirs(session["username"])
    records = load_and_process(user_dirs["structured"])

    filters = {
        "date_from": request.args.get("date_from"),
        "date_to": request.args.get("date_to"),
        "dates": request.args.get("dates"),
        "category": request.args.get("category"),
        "style": request.args.get("style"),
        "color": request.args.get("color"),
        "size": request.args.get("size"),
        "pattern": request.args.get("pattern"),
        "keyword": request.args.get("keyword"),
    }
    filters = {k: v for k, v in filters.items() if v}

    filtered = filter_records(records, filters)
    shop_data = aggregate_by_shop(filtered)

    return jsonify(shop_data)


@app.route("/api/issues", methods=["GET"])
@login_required
def api_issues():
    user_dirs = get_user_dirs(session["username"])
    records = load_and_process(user_dirs["structured"])

    filters = {
        "date_from": request.args.get("date_from"),
        "date_to": request.args.get("date_to"),
        "dates": request.args.get("dates"),
        "category": request.args.get("category"),
        "style": request.args.get("style"),
        "color": request.args.get("color"),
        "size": request.args.get("size"),
        "pattern": request.args.get("pattern"),
        "keyword": request.args.get("keyword"),
    }
    filters = {k: v for k, v in filters.items() if v}
    records = filter_records(records, filters)

    issues = []
    for r in records:
        missing = []
        if not r["style"]:
            missing.append("款式")
        if not r["color"]:
            missing.append("颜色")
        if not r["size"]:
            missing.append("尺码")
        if missing:
            issues.append({
                "source_date": r["source_date"],
                "source_category": r["source_category"],
                "sku_code": r["sku_code"],
                "attribute_set": r["attribute_set"],
                "style": r["style"] or "",
                "color": r["color"] or "",
                "color_cn": r["color_cn"] or "",
                "size": r["size"] or "",
                "quantity": r["quantity"],
                "order_no": r["order_no"],
                "missing": missing,
            })

    return jsonify({
        "total": len(issues),
        "issues": issues,
    })


def detect_pdf_info(pdf_path: str) -> dict:
    import pdfplumber
    from config import get_all_categories
    result = {"date": None, "category": None}

    # Get all categories including dynamically discovered ones
    all_categories = get_all_categories()
    filename = Path(pdf_path).stem

    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages[:3]:
                text = page.extract_text() or ""
                lines = text.split("\n")

                # Try multiple date formats - prioritize 创建时间/创建日期 over generic patterns
                for line in lines:
                    line = line.strip()

                    # Skip lines with non-creation time keywords to avoid false matches
                    if re.search(r"打印时间|要求发货|发货时间|更新时间|修改时间|付款时间|支付时间", line):
                        continue

                    # Format 1: 创建日期：YYYY-MM-DD
                    date_match = re.search(r"创建日期[：:]\s*(\d{4}-\d{2}-\d{2})", line)
                    if date_match and not result["date"]:
                        raw_date = date_match.group(1)
                        parts = raw_date.split("-")
                        if len(parts) == 3:
                            result["date"] = f"{int(parts[1])}.{int(parts[2])}"
                            continue

                    # Format 2: 创建时间：YYYY-MM-DD
                    date_match2 = re.search(r"创建时间[：:]\s*(\d{4}-\d{2}-\d{2})", line)
                    if date_match2 and not result["date"]:
                        raw_date = date_match2.group(1)
                        parts = raw_date.split("-")
                        if len(parts) == 3:
                            result["date"] = f"{int(parts[1])}.{int(parts[2])}"
                            continue

                    # Format 2b: 创建时间/创建日期：YYYY年MM月DD日
                    date_match2b = re.search(r"创建[日期时间][：:]\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", line)
                    if date_match2b and not result["date"]:
                        result["date"] = f"{int(date_match2b.group(2))}.{int(date_match2b.group(3))}"
                        continue

                    # Format 3: YYYY-MM-DD HH:MM:SS (generic, only if no creation time found)
                    date_match3 = re.search(r"(\d{4}-\d{2}-\d{2})\s+\d{1,2}:\d{2}", line)
                    if date_match3 and not result["date"]:
                        raw_date = date_match3.group(1)
                        parts = raw_date.split("-")
                        if len(parts) == 3:
                            result["date"] = f"{int(parts[1])}.{int(parts[2])}"
                            continue

                    # Format 4: MM.DD or M.D in text (with word boundary check)
                    date_match4 = re.search(r"(?<!\d)(\d{1,2})\.(\d{1,2})(?:\s|$)", line)
                    if date_match4 and not result["date"]:
                        month, day = int(date_match4.group(1)), int(date_match4.group(2))
                        if 1 <= month <= 12 and 1 <= day <= 31:
                            result["date"] = f"{month}.{day}"

                    # Format 5: YYYY/MM/DD
                    date_match5 = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})", line)
                    if date_match5 and not result["date"]:
                        m, d = int(date_match5.group(2)), int(date_match5.group(3))
                        if 1 <= m <= 12 and 1 <= d <= 31:
                            result["date"] = f"{m}.{d}"

                # Try multiple category formats
                for cat in all_categories:
                    # Format 1: 【CK】
                    tag1 = f"【{cat}】"
                    if tag1 in text:
                        result["category"] = cat
                        break

                    # Format 2: [CK]
                    tag2 = f"[{cat}]"
                    if tag2 in text:
                        result["category"] = cat
                        break

                    # Format 3: Category name in specific context
                    cat_patterns = [
                        rf"店铺[：:]\s*{cat}",
                        rf"店铺名称[：:]\s*{cat}",
                        rf"分类[：:]\s*{cat}",
                    ]
                    for pattern in cat_patterns:
                        if re.search(pattern, text, re.IGNORECASE):
                            result["category"] = cat
                            break
                    if result["category"]:
                        break

                # Also check for new categories not in the list
                if not result["category"]:
                    # Look for patterns like 【XX】 or [XX] that might be new categories
                    bracket_matches = re.findall(r"[【\[]([A-Z]{2,4})[】\]]", text)
                    # Blacklist of non-shop tags that should not be treated as categories
                    category_blacklist = {"VMI", "JIT", "SKU", "SKC", "PDF", "URL", "API", "XML", "HTML", "JSON"}
                    for match in bracket_matches:
                        if match not in all_categories and match not in category_blacklist:
                            # Found a new category, add it
                            result["category"] = match
                            if match not in CATEGORIES:
                                CATEGORIES.append(match)
                            break

                if result["date"] and result["category"]:
                    return result

    except Exception:
        pass

    # Fallback: extract from filename

    # Try multiple date formats from filename
    if not result["date"]:
        # Format 1: M.D or MM.DD
        date_match = re.search(r"(\d{1,2})[._](\d{1,2})", filename)
        if date_match:
            month, day = int(date_match.group(1)), int(date_match.group(2))
            if 1 <= month <= 12 and 1 <= day <= 31:
                result["date"] = f"{month}.{day}"

        # Format 2: YYYY-MM-DD or YYYYMMDD
        date_match2 = re.search(r"(\d{4})[-_]?(\d{2})[-_]?(\d{2})", filename)
        if date_match2 and not result["date"]:
            year, month, day = date_match2.group(1), int(date_match2.group(2)), int(date_match2.group(3))
            if 1 <= month <= 12 and 1 <= day <= 31:
                result["date"] = f"{month}.{day}"

    # Extract category from filename
    if not result["category"]:
        filename_upper = filename.upper()
        for cat in all_categories:
            if re.search(r'[\b_\-]' + cat + r'[\b_\-]|^' + cat + r'[\b_\-]|[\b_\-]' + cat + r'$', filename_upper):
                result["category"] = cat
                break

        # Also check for category at the beginning or end of filename
        if not result["category"]:
            for cat in all_categories:
                if filename_upper.startswith(cat) or filename_upper.endswith(cat):
                    result["category"] = cat
                    break

    if not result["date"]:
        logger.warning(f"[detect] 未找到日期: {filename}")
    return result


def detect_shop_with_ai(text: str, known_categories: list) -> str:
    """Use AI to detect shop name from PDF text content.

    Args:
        text: The extracted text from PDF
        known_categories: List of known category names

    Returns:
        Detected category name or empty string if detection fails
    """
    if not llm_client or not text:
        return ""

    try:
        # Prepare the prompt
        known_cats_str = ", ".join(known_categories) if known_categories else "None"

        prompt = f"""Analyze this PDF text and identify the shop/store name (店铺名称).

Known shop names: {known_cats_str}

Rules:
1. Look for shop name patterns like 【XX】, [XX], 店铺:XX, 店铺名称:XX
2. Shop names are typically 2-4 uppercase letters (like CK, HU, KE, etc.)
3. If you find a shop name that's not in the known list, return it anyway
4. If you cannot determine the shop name, return empty string
5. Return ONLY the shop name, nothing else

PDF text (first 500 chars):
{text[:500]}"""

        response = llm_client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=50,
            timeout=5  # 5 second timeout
        )

        if response.choices and response.choices[0].message.content:
            detected = response.choices[0].message.content.strip()
            # Validate: should be 2-10 uppercase letters
            if detected and re.match(r'^[A-Z]{2,10}$', detected):
                return detected

    except Exception as e:
        # Silently fail - don't block the upload process
        pass

    return ""


@app.route("/api/detect-info", methods=["POST"])
@login_required
def api_detect_info():
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"error": "No file provided"}), 400

    safe_name = Path(file.filename).name
    if not safe_name or not safe_name.lower().endswith(".pdf"):
        return jsonify({"error": "Not a PDF file"}), 400

    user_dirs = get_user_dirs(session["username"])
    tmp_path = user_dirs["uploads"] / ("_detect_" + safe_name)
    try:
        file.save(str(tmp_path))
        detected = detect_pdf_info(str(tmp_path))
        logger.info(f"[detect] {safe_name} -> date={detected.get('date')}, category={detected.get('category')}")
        return jsonify({"detected": detected, "filename": file.filename})
    except Exception as e:
        logger.error(f"[detect] {safe_name} 异常: {e}")
        return jsonify({"detected": {"date": None, "category": None}, "filename": file.filename, "error": str(e)})
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


@app.route("/upload", methods=["POST"])
@login_required
def upload_pdf():
    files = request.files.getlist("files")
    if not files or all(not f.filename for f in files):
        return jsonify({"error": "No file provided"}), 400

    category = request.form.get("category", "")
    date = request.form.get("date", "")

    user_dirs = get_user_dirs(session["username"])
    upload_dir = user_dirs["uploads"]
    structured_dir = user_dirs["structured"]

    # Get all categories including dynamically discovered ones
    from config import get_all_categories
    all_categories = get_all_categories()

    results = []
    new_categories_found = []

    for file in files:
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            continue

        safe_name = Path(file.filename).name
        if not safe_name:
            continue
        upload_path = upload_dir / safe_name
        file.save(str(upload_path))

        detected = detect_pdf_info(str(upload_path))
        file_category = category or detected.get("category") or ""
        file_date = date or detected.get("date") or "uploaded"

        # If category not detected, try AI detection with timeout
        if not file_category and llm_client:
            try:
                import pdfplumber
                with pdfplumber.open(str(upload_path)) as pdf:
                    if pdf.pages:
                        first_page_text = pdf.pages[0].extract_text() or ""
                        if first_page_text:
                            ai_result = detect_shop_with_ai(first_page_text, all_categories)
                            if ai_result:
                                file_category = ai_result
            except Exception:
                pass

        # Default to CK if still no category
        if not file_category:
            file_category = "CK"

        # Track new categories found
        if file_category not in all_categories and file_category not in new_categories_found:
            new_categories_found.append(file_category)

        try:
            from extract_all import extract_single_pdf
            items = extract_single_pdf(str(upload_path), file_category, file_date)

            cache_file = structured_dir / f"{file_date}_{file_category}_{upload_path.stem}_structured.json.gz"
            with gzip.open(cache_file, "wt", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False)

            # Persist to Vercel Blob (free, instantly available)
            blob_store.put(session["username"], cache_file.name, items)

            # Delete PDF after successful extraction
            upload_path.unlink(missing_ok=True)

            results.append({
                "success": True,
                "filename": file.filename,
                "items_extracted": len(items),
                "category": file_category,
                "date": file_date,
                "detected": detected,
            })
        except Exception as e:
            results.append({
                "success": False,
                "filename": file.filename,
                "error": str(e),
            })

    # Inventory deduction hook
    inventory_results = []
    try:
        import inventory as inv_module
        for r in results:
            if r.get("success"):
                cache_file_name = f"{r['date']}_{r['category']}_{Path(r['filename']).stem}_structured.json.gz"
                try:
                    ir = inv_module.apply_deduction(session["username"], cache_file_name)
                    inventory_results.append({"filename": r["filename"], **ir})
                except Exception as e:
                    inventory_results.append({"filename": r["filename"], "status": "DEDUCTION_FAILED", "message": str(e)[:256]})
    except ImportError:
        pass

    # Add new categories to the global list
    for cat in new_categories_found:
        if cat not in CATEGORIES:
            CATEGORIES.append(cat)

    clear_cache()
    return jsonify({
        "results": results,
        "inventory": inventory_results,
        "new_categories": new_categories_found if new_categories_found else None
    })


@app.route("/download/excel", methods=["GET"])
@login_required
def download_excel():
    category = request.args.get("category", "ALL")
    user_dirs = get_user_dirs(session["username"])
    excel_dir = user_dirs["excel"]

    if category == "ALL":
        excel_file = excel_dir / "ALL_CATEGORIES.xlsx"
    else:
        excel_file = excel_dir / f"{category}.xlsx"

    if not excel_file.exists():
        from export_excel import run_export
        run_export(user_dirs)
        if not excel_file.exists():
            return jsonify({"error": "Excel file not found. Run export first."}), 404

    return send_file(str(excel_file), as_attachment=True)


@app.route("/api/uploads", methods=["GET"])
@login_required
def api_uploads():
    user_dirs = get_user_dirs(session["username"])
    structured_dir = user_dirs["structured"]

    uploads = []
    if structured_dir.exists():
        files = sorted(structured_dir.glob("*_structured.json")) + sorted(structured_dir.glob("*_structured.json.gz"))
        for f in files:
            base_name = f.name.replace(".gz", "")
            parts = base_name.split("_")
            date = parts[0] if len(parts) >= 1 else ""
            cat = parts[1] if len(parts) >= 2 else ""
            uploads.append({
                "filename": f.name,
                "size": f.stat().st_size,
                "date": date,
                "category": cat,
            })

    return jsonify({"uploads": uploads})


@app.route("/api/data/all", methods=["DELETE"])
@login_required
def api_delete_all_data():
    user_dirs = get_user_dirs(session["username"])
    deleted = {"uploads": 0, "structured": 0, "excel": 0}

    for key in ("uploads", "structured", "excel"):
        d = user_dirs[key]
        if d.exists():
            for f in d.iterdir():
                if f.is_file():
                    f.unlink()
                    deleted[key] += 1

    clear_cache()
    return jsonify({"success": True, "deleted": deleted})


@app.route("/api/data/by-date", methods=["DELETE"])
@login_required
def api_delete_by_date():
    data = request.get_json(silent=True) or {}
    date = data.get("date", "").strip()
    if not date:
        return jsonify({"error": "请提供日期参数"}), 400

    user_dirs = get_user_dirs(session["username"])
    structured_dir = user_dirs["structured"]
    deleted_files = []

    if structured_dir.exists():
        matched = list(structured_dir.glob(f"{date}_*_structured.json")) + list(structured_dir.glob(f"{date}_*_structured.json.gz"))
        for sf in matched:
            sf.unlink()
            deleted_files.append(sf.name)

    clear_cache()
    return jsonify({"success": True, "deleted_files": deleted_files})


@app.route("/api/data/uploads/<path:filename>", methods=["DELETE"])
@login_required
def api_delete_upload(filename):
    user_dirs = get_user_dirs(session["username"])
    structured_dir = user_dirs["structured"]

    # Decode URL-encoded filename
    from urllib.parse import unquote
    decoded_filename = unquote(filename)

    # Try multiple filename variations
    safe_name = Path(decoded_filename).name
    deleted_files = []

    if structured_dir.exists():
        # Try exact match first
        target = structured_dir / safe_name
        if target.exists() and target.is_file():
            target.unlink()
            deleted_files.append(safe_name)
            clear_cache()
            return jsonify({"success": True, "deleted_files": deleted_files})

        # Try with .json extension if not present
        if not safe_name.endswith('.json') and not safe_name.endswith('.gz'):
            for ext in ['.json', '.json.gz']:
                target_with_ext = structured_dir / (safe_name + ext)
                if target_with_ext.exists() and target_with_ext.is_file():
                    target_with_ext.unlink()
                    deleted_files.append(target_with_ext.name)
                    clear_cache()
                    return jsonify({"success": True, "deleted_files": deleted_files})

        # Try to find file by partial match
        for f in structured_dir.iterdir():
            if f.is_file() and (safe_name in f.name or f.name in safe_name):
                f.unlink()
                deleted_files.append(f.name)
                clear_cache()
                return jsonify({"success": True, "deleted_files": deleted_files})

        # List available files for debugging
        available_files = [f.name for f in structured_dir.iterdir() if f.is_file()]
        return jsonify({
            "error": f"文件不存在: {safe_name}",
            "available_files": available_files[:10]  # Show first 10 files
        }), 404

    return jsonify({"error": "结构化数据目录不存在"}), 404


# --- AI Analysis ---

AI_SYSTEM_PROMPT = """你是一位资深跨境电商数据分析师，专注于TEMU平台的订单数据分析。基于提供的订单数据给出专业、可操作的分析洞察。

要求：
1. 中文回答，Markdown格式
2. 精简输出：每个要点1-2句话，用具体数字说话，不要展开解释
3. 总字数控制在500字以内，重点突出，不废话
4. 末尾给出2-3条最核心的"行动建议"
5. 如果数据量不足以支撑某个结论，直接说明"""

AI_TOPIC_PROMPTS = {
    "trend": """请对以下订单数据进行销售趋势分析，重点分析：
1. 整体销售走势（增长/下降趋势）
2. 各日期的销售波动及可能原因
3. 各店铺的销售趋势差异
4. 识别销售高峰和低谷
5. 基于趋势的未来预测和建议""",

    "product": """请对以下订单数据进行款式洞察分析，重点分析：
1. 最受欢迎的款式及其占比
2. 款式的销量分布（头部集中度）
3. 各店铺的款式偏好差异
4. 款式与颜色/尺码的关联性
5. 针对款式选品的建议""",

    "color_size": """请对以下订单数据进行颜色与尺码偏好分析，重点分析：
1. 最受欢迎的颜色及其占比
2. 尺码分布特征（偏大码/偏小码）
3. 颜色与尺码的热门组合
4. 各店铺的颜色/尺码偏好差异
5. 针对颜色和尺码备货的建议""",

    "shop": """请对以下订单数据进行店铺对比分析，重点分析：
1. 各店铺的销售总量和占比
2. 各店铺的日均销量对比
3. 各店铺的SKU结构差异
4. 各店铺的增长趋势差异
5. 针对各店铺运营的差异化建议""",

    "inventory": """请基于以下订单数据给出备货建议，重点分析：
1. 应该多备的款式/颜色/尺码（及其依据）
2. 应该减少备货的款式/颜色/尺码
3. 高风险品项（销量波动大或趋势下降的）
4. 各店铺的差异化备货策略
5. 具体的备货数量建议（基于日均销量和趋势）""",

    "comprehensive": """请对以下订单数据进行全面的综合分析，涵盖：
1. 整体销售趋势和关键指标
2. 款式、颜色、尺码的分布特征
3. 店铺对比和贡献分析
4. 热门组合和潜在机会
5. 数据中发现的异常或值得关注的模式
6. 综合行动建议""",
}


@app.route("/api/ai-analysis", methods=["GET"])
@login_required
def api_ai_analysis():
    if not llm_client:
        return jsonify({"error": "AI 服务未配置，请联系管理员设置 LLM API Key"}), 503

    topic = request.args.get("topic", "comprehensive")
    question = request.args.get("question", "")

    user_dirs = get_user_dirs(session["username"])
    records = load_and_process(user_dirs["structured"])

    filters = {
        "date_from": request.args.get("date_from"),
        "date_to": request.args.get("date_to"),
        "dates": request.args.get("dates"),
        "category": request.args.get("category"),
        "style": request.args.get("style"),
        "color": request.args.get("color"),
        "size": request.args.get("size"),
        "pattern": request.args.get("pattern"),
        "keyword": request.args.get("keyword"),
    }
    filters = {k: v for k, v in filters.items() if v}
    filtered = filter_records(records, filters)

    if not filtered:
        return jsonify({"error": "当前筛选条件下无数据"}), 400

    context_text = build_ai_context(filtered)

    if topic == "custom":
        if not question.strip():
            return jsonify({"error": "请输入问题"}), 400
        topic_prompt = f"用户提问：{question.strip()}"
    else:
        topic_prompt = AI_TOPIC_PROMPTS.get(topic, AI_TOPIC_PROMPTS["comprehensive"])

    user_message = topic_prompt + "\n\n以下是当前筛选条件下的订单数据摘要：\n\n" + context_text

    def generate():
        try:
            stream = llm_client.chat.completions.create(
                model=LLM_MODEL,
                messages=[
                    {"role": "system", "content": AI_SYSTEM_PROMPT},
                    {"role": "user", "content": user_message},
                ],
                temperature=0.7,
                max_tokens=2048,
                stream=True,
            )
            thinking_sent = False
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                # Handle reasoning model: reasoning_content comes first
                if hasattr(delta, 'reasoning_content') and delta.reasoning_content:
                    if not thinking_sent:
                        yield f"data: {json.dumps({'thinking': True})}\n\n"
                        thinking_sent = True
                    continue
                # Actual content
                if delta.content:
                    if thinking_sent:
                        yield f"data: {json.dumps({'thinking_done': True})}\n\n"
                        thinking_sent = False
                    yield f"data: {json.dumps({'chunk': delta.content}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'done': True})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    ensure_output_dirs()
    port = int(os.environ.get("PORT", 5001))
    debug = "--debug" in sys.argv
    app.run(host="0.0.0.0", port=port, debug=debug)
# Force rebuild 2026年 5月18日 星期一 19时05分09秒 CST
