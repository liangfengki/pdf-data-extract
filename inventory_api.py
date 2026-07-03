"""Flask Blueprint — 所有 /api/inventory/* 路由与统一错误响应。"""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session

import ai_recognizer
import inventory
from auth import login_required
from inventory_errors import InventoryError, ErrorCode
from inventory_store import InventoryStore

bp = Blueprint("inventory", __name__, url_prefix="/api/inventory")


# ---------------------------------------------------------------------------
# 统一错误处理
# ---------------------------------------------------------------------------


@bp.errorhandler(InventoryError)
def handle_inventory_error(e: InventoryError):
    return jsonify(e.to_dict()), e.status


@bp.errorhandler(404)
def handle_404(_e):
    return jsonify({"error": {"code": "NOT_FOUND", "message": "resource not found"}}), 404


@bp.errorhandler(405)
def handle_405(_e):
    return jsonify({"error": {"code": "METHOD_NOT_ALLOWED", "message": "method not allowed"}}), 405


# ---------------------------------------------------------------------------
# (1) GET / — 库存列表
# ---------------------------------------------------------------------------


@bp.route("/", methods=["GET"])
@login_required
def list_items():
    username = session["username"]
    filters = {}
    for key in ("pattern", "style", "color", "size", "alert_level", "keyword"):
        val = request.args.get(key)
        if val:
            filters[key] = val
    page = int(request.args.get("page", 1))
    page_size = int(request.args.get("page_size", 50))
    result = inventory.list_items(username, filters, page, page_size)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (2) POST / — 创建库存项
# ---------------------------------------------------------------------------


@bp.route("/", methods=["POST"])
@login_required
def create_item():
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    item = inventory.create_item(username, payload)
    return jsonify(item), 201


# ---------------------------------------------------------------------------
# (3) PUT /<item_id> — 更新库存项
# ---------------------------------------------------------------------------


@bp.route("/<item_id>", methods=["PUT"])
@login_required
def update_item(item_id):
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    item = inventory.update_item(username, item_id, payload)
    return jsonify(item)


# ---------------------------------------------------------------------------
# (4) DELETE /<item_id> — 删除库存项
# ---------------------------------------------------------------------------


@bp.route("/<item_id>", methods=["DELETE"])
@login_required
def delete_item(item_id):
    username = session["username"]
    result = inventory.delete_item(username, item_id)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (4b) DELETE / — 清空所有库存项
# ---------------------------------------------------------------------------


@bp.route("/", methods=["DELETE"])
@login_required
def delete_all_items():
    username = session["username"]
    result = inventory.delete_all_items(username)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (5) GET /summary — 库存概览
# ---------------------------------------------------------------------------


@bp.route("/summary", methods=["GET"])
@login_required
def get_summary():
    username = session["username"]
    result = inventory.get_summary(username)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (6) GET /filter-options — 筛选选项
# ---------------------------------------------------------------------------


@bp.route("/filter-options", methods=["GET"])
@login_required
def get_filter_options():
    username = session["username"]
    result = inventory.get_filter_options(username)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (6) GET /pending — 待登记列表
# ---------------------------------------------------------------------------


@bp.route("/pending", methods=["GET"])
@login_required
def list_pending():
    username = session["username"]
    result = inventory.list_pending(username)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (7) POST /pending/<pending_id>/register — 登记 pending
# ---------------------------------------------------------------------------


@bp.route("/pending/<pending_id>/register", methods=["POST"])
@login_required
def register_pending(pending_id):
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    on_hand_qty = payload.get("on_hand_qty", 0)
    threshold = payload.get("threshold")
    result = inventory.register_pending(username, pending_id, on_hand_qty, threshold)
    return jsonify(result), 201


# ---------------------------------------------------------------------------
# (8) GET /ai-suggestions — AI 建议列表
# ---------------------------------------------------------------------------


@bp.route("/ai-suggestions", methods=["GET"])
@login_required
def list_ai_suggestions():
    username = session["username"]
    result = ai_recognizer.list_ai_suggestions(username)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (9) POST /ai-suggestions/<sugg_id>/accept — 接受 AI 建议
# ---------------------------------------------------------------------------


@bp.route("/ai-suggestions/<sugg_id>/accept", methods=["POST"])
@login_required
def accept_ai_suggestion(sugg_id):
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    override = payload.get("override")
    result = ai_recognizer.accept_ai_suggestion(username, sugg_id, override)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (10) POST /ai-suggestions/<sugg_id>/reject — 拒绝 AI 建议
# ---------------------------------------------------------------------------


@bp.route("/ai-suggestions/<sugg_id>/reject", methods=["POST"])
@login_required
def reject_ai_suggestion(sugg_id):
    username = session["username"]
    result = ai_recognizer.reject_ai_suggestion(username, sugg_id)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (11) GET /audit — 审计日志（分页）
# ---------------------------------------------------------------------------


@bp.route("/audit", methods=["GET"])
@login_required
def list_audit():
    username = session["username"]
    store = InventoryStore(username)
    limit = int(request.args.get("limit", 50))
    reverse = request.args.get("reverse", "true").lower() != "false"
    filters = {}
    for key in ("event_type", "item_id", "sku_style", "sku_color", "sku_size", "sku_category"):
        val = request.args.get(key)
        if val:
            filters[key] = val
    from_ts = request.args.get("from_ts")
    to_ts = request.args.get("to_ts")
    if from_ts:
        filters["from_ts"] = int(from_ts)
    if to_ts:
        filters["to_ts"] = int(to_ts)
    events = list(store.iter_audit(filters=filters, limit=limit, reverse=reverse))
    return jsonify({"events": events, "count": len(events)})


# ---------------------------------------------------------------------------
# (12) DELETE /audit/<event_id> — 逆向补回
# ---------------------------------------------------------------------------


@bp.route("/audit/<event_id>", methods=["DELETE"])
@login_required
def reverse_event(event_id):
    username = session["username"]
    result = inventory.reverse_event(username, event_id)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (13) GET /settings — 获取设置
# ---------------------------------------------------------------------------


@bp.route("/settings", methods=["GET"])
@login_required
def get_settings():
    username = session["username"]
    result = inventory.get_settings(username)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (14) PUT /settings — 更新设置
# ---------------------------------------------------------------------------


@bp.route("/settings", methods=["PUT"])
@login_required
def update_settings():
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    result = inventory.update_settings(username, payload)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (15) POST /activation — 启用库存功能
# ---------------------------------------------------------------------------


@bp.route("/activation", methods=["POST"])
@login_required
def activate():
    username = session["username"]
    result = inventory.activate(username)
    return jsonify(result), 201


# ---------------------------------------------------------------------------
# (16) GET /pre-activation — 预激活文件列表
# ---------------------------------------------------------------------------


@bp.route("/pre-activation", methods=["GET"])
@login_required
def list_pre_activation():
    username = session["username"]
    filters = {}
    for key in ("status", "source_date", "source_category"):
        val = request.args.get(key)
        if val:
            filters[key] = val
    result = inventory.list_pre_activation(username, filters)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (17) POST /pre-activation/apply — 批量激活历史文件
# ---------------------------------------------------------------------------


@bp.route("/pre-activation/apply", methods=["POST"])
@login_required
def apply_pre_activation():
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    filenames = payload.get("filenames", [])
    result = inventory.apply_pre_activation(username, filenames)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (18) GET /export — 导出全部数据
# ---------------------------------------------------------------------------


@bp.route("/export", methods=["GET"])
@login_required
def export_all():
    username = session["username"]
    store = InventoryStore(username)
    data = store.export_all()
    return jsonify(data), 200, {
        "Content-Disposition": "attachment; filename=inventory_export.json"
    }


# ---------------------------------------------------------------------------
# (19) POST /auto-detect — 自动识别库存项
# ---------------------------------------------------------------------------


@bp.route("/auto-detect", methods=["POST"])
@login_required
def auto_detect_items():
    username = session["username"]
    result = inventory.auto_detect_items(username)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (20) POST /auto-create — 批量创建库存项
# ---------------------------------------------------------------------------


@bp.route("/auto-create", methods=["POST"])
@login_required
def auto_create_items():
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    items = payload.get("items", [])
    result = inventory.bulk_create_items(username, items)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (21) POST /import — 导入数据
# ---------------------------------------------------------------------------


@bp.route("/import", methods=["POST"])
@login_required
def import_all():
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    store = InventoryStore(username)
    result = store.import_all(payload)
    return jsonify(result)


# ---------------------------------------------------------------------------
# (22) POST /table-import/parse — AI 识别表格文件
# ---------------------------------------------------------------------------


@bp.route("/table-import/parse", methods=["POST"])
@login_required
def parse_table_import():
    username = session["username"]
    file = request.files.get("file")
    if not file:
        raise InventoryError(ErrorCode.MISSING_REQUIRED_FIELD, "请上传文件", field="file")

    from inventory_table_import import parse_table_file  # noqa: WPS433

    result = parse_table_file(
        username,
        file.read(),
        file.content_type or "",
        file.filename or "",
    )
    return jsonify(result)


# ---------------------------------------------------------------------------
# (23) POST /table-import/apply — 确认导入到库存
# ---------------------------------------------------------------------------


@bp.route("/table-import/apply", methods=["POST"])
@login_required
def apply_table_import():
    username = session["username"]
    payload = request.get_json(silent=True) or {}
    items = payload.get("items", [])
    mode = payload.get("mode", "update")

    from inventory_table_import import apply_table_import as _apply  # noqa: WPS433

    result = _apply(username, items, mode)
    return jsonify(result)
