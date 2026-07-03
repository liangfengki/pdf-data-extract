"""持久化层 — 负责 user_data/{username}/inventory/ 下所有文件的原子读写。

覆盖 tasks 3.1–3.5：
- 跨进程 ``fcntl.flock`` + 进程内 ``threading.RLock`` 锁（可重入）
- items / pending / pending_ai / sku_mapping / settings / pre_activation 的
  临时文件 + ``os.replace`` 原子写与对应加载器
- ``audit_log.jsonl`` 的 append-only 追加与反向/过滤迭代
- auto_deduct 幂等键内存索引（启动时扫一遍）
- ``export_all`` / ``import_all`` 序列化器（失败尝试从 ``*.bak`` 恢复）

本模块只做「持久化层」的事：
- 入参的字段校验 *不* 在这里做（由上层业务逻辑或 ``inventory_models.validate_*``
  负责）；这里只调用 dataclass 的 ``from_dict`` / ``to_dict`` 做 schema 往返。
- 业务级操作（扣减、合并、逆向等）放在 ``inventory.py``。
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from config import get_user_inventory_paths
from inventory_errors import ErrorCode, InventoryError
from inventory_models import (
    AuditEvent,
    InventoryItem,
    PendingAI,
    PendingRegistration,
    PreActivation,
    Settings,
    SKUMapping,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Module-level per-user 进程内锁注册表
# ---------------------------------------------------------------------------
# 同一进程内多线程访问同一用户的库存数据时共享同一把 ``RLock``，
# 避免系统调用 (flock) 在线程竞争下被反复触发。
# ``RLock`` 保证同线程嵌套 ``with store.lock():`` 不会死锁。

_PROCESS_LOCKS: dict[str, threading.RLock] = {}
_PROCESS_LOCKS_GUARD = threading.Lock()


def _get_process_lock(username: str) -> threading.RLock:
    with _PROCESS_LOCKS_GUARD:
        lk = _PROCESS_LOCKS.get(username)
        if lk is None:
            lk = threading.RLock()
            _PROCESS_LOCKS[username] = lk
        return lk


# ---------------------------------------------------------------------------
# InventoryStore
# ---------------------------------------------------------------------------


class InventoryStore:
    """单用户库存持久化门面。

    每个用户一个 ``InventoryStore`` 实例；本实例非线程安全，但所有写路径都会
    通过 :meth:`lock` 进入全局（跨进程 + 进程内）临界区。
    """

    # 默认锁超时 (秒)；对应 R7.4 描述的「切换期间暂停扣减最长 30 秒」语义，
    # 日常扣减/读取请求用 10 秒默认值即足够。
    DEFAULT_LOCK_TIMEOUT = 10.0

    def __init__(self, username: str) -> None:
        self.username = username
        self.paths: dict[str, Path] = get_user_inventory_paths(username)
        self._proc_lock = _get_process_lock(username)
        # flock 文件句柄；仅在最外层 lock() 持有
        self._fd: Optional[Any] = None
        # 同线程嵌套 lock() 的计数器（RLock 已保证线程安全，我们自己再数一层
        # 只是为了决定何时获取/释放 flock）
        self._lock_depth: int = 0
        # auto_deduct 幂等键 → 首次 event_id 的内存索引；lazy 构建
        self._idempotency_index: Optional[dict[str, str]] = None

    # ------------------------------------------------------------------
    # Task 3.1 — 跨进程 + 进程内文件锁
    # ------------------------------------------------------------------

    def acquire_lock(self, timeout: float = DEFAULT_LOCK_TIMEOUT) -> None:
        """显式获取锁（与 :meth:`release_lock` 配对）。

        多数情况下应使用 :meth:`lock` 上下文管理器，本方法仅供需要手动控制
        生命周期的测试/调试代码使用。
        """
        self._proc_lock.acquire()
        try:
            if self._lock_depth == 0:
                self._acquire_flock(timeout)
            self._lock_depth += 1
        except BaseException:
            # 任何一步失败都必须释放进程锁，避免泄漏
            self._proc_lock.release()
            raise

    def release_lock(self) -> None:
        """显式释放一层锁。

        仅当 :attr:`_lock_depth` 回到 0 时才释放跨进程 ``flock``。
        """
        if self._lock_depth <= 0:
            raise RuntimeError("release_lock called without a matching acquire_lock")
        try:
            self._lock_depth -= 1
            if self._lock_depth == 0:
                self._release_flock()
        finally:
            self._proc_lock.release()

    @contextmanager
    def lock(self, timeout: float = DEFAULT_LOCK_TIMEOUT):
        """可重入锁上下文管理器。

        跨进程：对 ``.lock`` 文件执行 ``fcntl.flock(LOCK_EX)``；超时抛
        :class:`InventoryError` (``SHOP_MODE_SWITCH_IN_PROGRESS``)，对应
        R5.5 / R7.4 的「切换中阻塞其他写操作」契约。

        进程内：叠一层 :class:`threading.RLock`，允许同线程嵌套调用（例如
        ``apply_deduction`` 在锁内调用 ``save_items``）。
        """
        self.acquire_lock(timeout)
        try:
            yield
        finally:
            self.release_lock()

    # ---- 内部 flock helpers ------------------------------------------

    def _acquire_flock(self, timeout: float) -> None:
        """对 ``.lock`` 文件执行非阻塞 ``LOCK_EX``，超时抛 InventoryError。"""
        lock_path = self.paths["lock"]
        # 确保锁文件所在目录存在（get_user_inventory_paths 已保证，但冗余一次）
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        # 用 a+ 打开，既能创建新文件也不会截断已有内容
        fd = open(lock_path, "a+")
        start = time.monotonic()
        try:
            while True:
                try:
                    fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() - start > timeout:
                        raise InventoryError(
                            ErrorCode.SHOP_MODE_SWITCH_IN_PROGRESS,
                            "inventory lock busy",
                        )
                    time.sleep(0.05)
        except BaseException:
            fd.close()
            raise
        self._fd = fd

    def _release_flock(self) -> None:
        fd = self._fd
        if fd is None:
            return
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
        finally:
            try:
                fd.close()
            finally:
                self._fd = None

    # ------------------------------------------------------------------
    # 通用 JSON 原子写 / 读 helper
    # ------------------------------------------------------------------

    def _atomic_write_json(self, path: Path, data: Any) -> None:
        """临时文件 + ``os.replace`` 原子写。

        ``tmp`` 与目标同目录，保证 ``os.replace`` 在同一文件系统内完成，
        即使跨进程崩溃也只会留下 ``*.tmp`` 残留，永远不会看到半写入的目标。
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _read_json(self, path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            # 解析失败时不抛异常，返回默认值并记录 WARN（R15.3）
            logger.warning("failed to read %s: %s; returning default", path, e)
            return default

    # ------------------------------------------------------------------
    # Task 3.2 — items / pending / pending_ai / sku_mapping / settings /
    #            pre_activation 的原子写 & 加载
    # ------------------------------------------------------------------
    # 持久化层只做 dataclass 往返，不做业务级字段校验；上层业务在调用前
    # 应使用 ``inventory_models.validate_*`` 预校验。

    # ---- items -------------------------------------------------------
    def load_items(self) -> list[dict]:
        data = self._read_json(self.paths["items"], [])
        return data if isinstance(data, list) else []

    def save_items(self, items: list[dict]) -> None:
        with self.lock():
            self._atomic_write_json(self.paths["items"], items)

    # ---- pending -----------------------------------------------------
    def load_pending(self) -> list[dict]:
        data = self._read_json(self.paths["pending"], [])
        return data if isinstance(data, list) else []

    def save_pending(self, rows: list[dict]) -> None:
        with self.lock():
            self._atomic_write_json(self.paths["pending"], rows)

    # ---- pending_ai --------------------------------------------------
    def load_ai_suggestions(self) -> list[dict]:
        data = self._read_json(self.paths["pending_ai"], [])
        return data if isinstance(data, list) else []

    def save_ai_suggestions(self, rows: list[dict]) -> None:
        with self.lock():
            self._atomic_write_json(self.paths["pending_ai"], rows)

    # ---- sku_mapping -------------------------------------------------
    def load_sku_mapping(self) -> list[dict]:
        data = self._read_json(self.paths["sku_mapping"], [])
        return data if isinstance(data, list) else []

    def save_sku_mapping(self, rows: list[dict]) -> None:
        with self.lock():
            self._atomic_write_json(self.paths["sku_mapping"], rows)

    # ---- settings ----------------------------------------------------
    def load_settings(self) -> dict:
        data = self._read_json(self.paths["settings"], Settings().to_dict())
        return data if isinstance(data, dict) else Settings().to_dict()

    def save_settings(self, settings: dict) -> None:
        with self.lock():
            self._atomic_write_json(self.paths["settings"], settings)

    # ---- activation (alias of settings, per design §4.7) ------------
    # 任务 3.2 要求的 ``save_activation`` / ``load_activation`` 只是 settings
    # 的别名（activation_time 就是 Settings.activation_time），简化上层调用。
    def save_activation(self, settings: dict) -> None:
        self.save_settings(settings)

    def load_activation(self) -> dict:
        return self.load_settings()

    # ---- pre_activation ----------------------------------------------
    def load_pre_activation(self) -> dict:
        default = PreActivation().to_dict()
        data = self._read_json(self.paths["pre_activation"], default)
        return data if isinstance(data, dict) else default

    def save_pre_activation(self, data: dict) -> None:
        with self.lock():
            self._atomic_write_json(self.paths["pre_activation"], data)

    # ------------------------------------------------------------------
    # Task 3.3 — append-only audit log
    # ------------------------------------------------------------------

    def append_audit(self, event: dict) -> None:
        """追加一条审计事件到 ``audit_log.jsonl``。

        加锁 → ``open("a", encoding="utf-8")`` 追加一行 JSON。
        对 ``auto_deduct`` 事件同步增量更新幂等键索引。
        """
        if not isinstance(event, dict):
            raise InventoryError(
                ErrorCode.AUDIT_WRITE_FAILED, "audit event must be a dict"
            )
        with self.lock():
            path = self.paths["audit"]
            path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(event, ensure_ascii=False) + "\n"
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
            # 增量维护幂等索引（task 3.4）
            if event.get("event_type") == "auto_deduct":
                key = event.get("idempotency_key")
                if key:
                    idx = self._get_idempotency_index()
                    if key not in idx:
                        idx[key] = event.get("event_id", "")

    def iter_audit(
        self,
        reverse: bool = True,
        limit: Optional[int] = None,
        filters: Optional[dict] = None,
    ) -> Iterator[dict]:
        """迭代审计事件；reverse=True 从文件尾部反向。

        ≤100k 行下直接 ``readlines()`` + ``reversed()`` 即可满足 R14.2 的
        P95 ≤2s 目标；更大规模再考虑基于 block 的尾部逆读。
        支持的 filters 字段：
            event_type, item_id, from_ts, to_ts,
            sku_style, sku_color, sku_size, sku_category
        解析失败的行直接跳过并 WARN，保证部分损坏不影响整体可用性。
        """
        path = self.paths["audit"]
        if not path.exists():
            return iter([])

        f = filters or {}

        def _match(ev: dict) -> bool:
            if "event_type" in f and ev.get("event_type") != f["event_type"]:
                return False
            if "item_id" in f and ev.get("item_id") != f["item_id"]:
                return False
            ts = ev.get("timestamp", 0)
            if "from_ts" in f and ts < f["from_ts"]:
                return False
            if "to_ts" in f and ts > f["to_ts"]:
                return False
            # SKU 维度筛选：事件 sku 字段可能不存在（非 SKU 类事件），视为不匹配
            sku = ev.get("sku") or {}
            sku_field_map = {
                "sku_style": "style",
                "sku_color": "color",
                "sku_size": "size",
                "sku_category": "source_category",
            }
            for fk, ek in sku_field_map.items():
                if fk in f and sku.get(ek) != f[fk]:
                    return False
            return True

        def _gen():
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    lines = fp.readlines()
            except OSError as e:
                logger.warning("failed to read audit log %s: %s", path, e)
                return
            iterable = reversed(lines) if reverse else iter(lines)
            count = 0
            for raw in iterable:
                line = raw.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    # R15.3：损坏行跳过 + WARN，不抛异常
                    logger.warning(
                        "skipping corrupted audit line in %s", path
                    )
                    continue
                if not isinstance(ev, dict):
                    continue
                if _match(ev):
                    yield ev
                    count += 1
                    if limit is not None and count >= limit:
                        return

        return _gen()

    # ------------------------------------------------------------------
    # Task 3.4 — 幂等键内存索引
    # ------------------------------------------------------------------

    def _get_idempotency_index(self) -> dict[str, str]:
        """返回 ``idempotency_key → event_id`` 的内存索引，lazy 初始化。

        首次访问时扫一遍 ``audit_log.jsonl``，只收录 ``auto_deduct`` 事件。
        同一 key 出现多次（理论上幂等保证不会，但损坏情况下容错）只保留首次。
        """
        if self._idempotency_index is not None:
            return self._idempotency_index

        idx: dict[str, str] = {}
        path = self.paths["audit"]
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for raw in f:
                        line = raw.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            logger.warning(
                                "skipping corrupted line while building idempotency index"
                            )
                            continue
                        if (
                            isinstance(ev, dict)
                            and ev.get("event_type") == "auto_deduct"
                        ):
                            key = ev.get("idempotency_key")
                            if key and key not in idx:
                                idx[key] = ev.get("event_id", "")
            except OSError as e:
                logger.warning("failed to scan audit log %s: %s", path, e)

        self._idempotency_index = idx
        return idx

    def has_idempotency_key(self, key: str) -> Optional[str]:
        """返回首次出现的 ``event_id``；不存在时返回 None。"""
        if not key:
            return None
        return self._get_idempotency_index().get(key)

    def remove_idempotency_key(self, key: str) -> None:
        """从内存索引移除 key（用于 reverse 场景）；不修改审计文件。"""
        idx = self._get_idempotency_index()
        idx.pop(key, None)

    # ------------------------------------------------------------------
    # Task 3.5 — 导入 / 导出序列化器
    # ------------------------------------------------------------------

    # R10.1-6：export / import 需要尽量健壮
    # - export 返回 dict，调用方负责写磁盘
    # - import 加锁 → 备份 → 校验 → 原子写；任一子步失败尝试从 ``*.bak``
    #   恢复；若恢复本身失败，logger.warning 记录但不中止其余子步（R10.6）。

    _EXPORT_VERSION = 1

    def export_all(self) -> dict:
        """完整导出所有集合为一个 dict。"""
        audit_events = list(self.iter_audit(reverse=False, limit=None))
        return {
            "version": self._EXPORT_VERSION,
            "exported_at": int(time.time() * 1000),
            "items": self.load_items(),
            "audit_log": audit_events,
            "pending": self.load_pending(),
            "pending_ai": self.load_ai_suggestions(),
            "sku_mapping": self.load_sku_mapping(),
            "settings": self.load_settings(),
            "pre_activation": self.load_pre_activation(),
        }

    def import_all(self, payload: dict) -> dict:
        """全量导入 payload。

        流程：
          1. 基本 schema 校验（必填键存在且类型符合）；失败抛
             ``IMPORT_SCHEMA_MISMATCH`` + field。
          2. 加锁 → 对每个现存文件生成 ``*.bak`` 备份。
          3. 通过 dataclass ``from_dict`` 做结构校验并规范化数据。
          4. 原子写入新数据（包括覆盖 audit_log.jsonl）。
          5. 成功：清理 ``*.bak``；失败：尝试从 ``*.bak`` 回滚，记录 WARN。
          6. 任一子步失败 → 抛 ``InventoryError(IMPORT_FAILED, field=…)``。
        """
        if not isinstance(payload, dict):
            raise InventoryError(
                ErrorCode.IMPORT_FAILED, "payload must be a dict"
            )

        # --- (1) 基础 schema 必填键 -----------------------------------
        required_keys = (
            "items",
            "pending",
            "sku_mapping",
            "settings",
            "audit_log",
        )
        for k in required_keys:
            if k not in payload:
                raise InventoryError(
                    ErrorCode.IMPORT_SCHEMA_MISMATCH,
                    f"missing key: {k}",
                    field=k,
                )

        # 类型检查（避免 list 被 dict 覆盖等）
        _list_keys = ("items", "pending", "pending_ai", "sku_mapping", "audit_log")
        for k in _list_keys:
            if k in payload and not isinstance(payload[k], list):
                raise InventoryError(
                    ErrorCode.IMPORT_SCHEMA_MISMATCH,
                    f"{k} must be a list",
                    field=k,
                )
        _dict_keys = ("settings", "pre_activation")
        for k in _dict_keys:
            if k in payload and not isinstance(payload[k], dict):
                raise InventoryError(
                    ErrorCode.IMPORT_SCHEMA_MISMATCH,
                    f"{k} must be a dict",
                    field=k,
                )

        with self.lock():
            # --- (2) 备份 ----------------------------------------------
            backups: list[tuple[Path, Path]] = []
            for key, p in self.paths.items():
                if key == "lock":
                    continue
                if p.exists():
                    bak = p.with_suffix(p.suffix + ".bak")
                    try:
                        bak.write_bytes(p.read_bytes())
                        backups.append((p, bak))
                    except OSError as e:
                        logger.warning("backup failed for %s: %s", p, e)

            try:
                # --- (3) 校验并规范化 ----------------------------------
                items = [
                    InventoryItem.from_dict(x).to_dict()
                    for x in payload.get("items", [])
                ]
                pending = [
                    PendingRegistration.from_dict(x).to_dict()
                    for x in payload.get("pending", [])
                ]
                pending_ai = [
                    PendingAI.from_dict(x).to_dict()
                    for x in payload.get("pending_ai", [])
                ]
                sku_mapping = [
                    SKUMapping.from_dict(x).to_dict()
                    for x in payload.get("sku_mapping", [])
                ]
                settings = Settings.from_dict(
                    payload.get("settings", {})
                ).to_dict()
                pre_activation = PreActivation.from_dict(
                    payload.get("pre_activation", {"files": []})
                ).to_dict()
                audit_events = [
                    AuditEvent.from_dict(ev).to_dict()
                    for ev in payload.get("audit_log", [])
                ]

                # --- (4) 原子写 ----------------------------------------
                self._atomic_write_json(self.paths["items"], items)
                self._atomic_write_json(self.paths["pending"], pending)
                self._atomic_write_json(self.paths["pending_ai"], pending_ai)
                self._atomic_write_json(self.paths["sku_mapping"], sku_mapping)
                self._atomic_write_json(self.paths["settings"], settings)
                self._atomic_write_json(
                    self.paths["pre_activation"], pre_activation
                )

                # audit_log.jsonl 用 ``.tmp`` + rename 整体替换
                audit_path = self.paths["audit"]
                audit_path.parent.mkdir(parents=True, exist_ok=True)
                audit_tmp = audit_path.with_suffix(audit_path.suffix + ".tmp")
                with open(audit_tmp, "w", encoding="utf-8") as fp:
                    for ev in audit_events:
                        fp.write(json.dumps(ev, ensure_ascii=False) + "\n")
                os.replace(audit_tmp, audit_path)

                # --- (5a) 成功：失效幂等索引 + 清理备份 ----------------
                self._idempotency_index = None
                for _, bak in backups:
                    try:
                        bak.unlink()
                    except OSError:
                        # R10.6：单步失败不中止
                        pass

                return {
                    "imported": {
                        "items": len(items),
                        "audit_log": len(audit_events),
                        "pending": len(pending),
                        "pending_ai": len(pending_ai),
                        "sku_mapping": len(sku_mapping),
                    }
                }

            except Exception as e:
                # --- (5b) 失败：尝试回滚 ---------------------------------
                failed_field: Optional[str] = None
                if isinstance(e, InventoryError):
                    failed_field = e.field
                for orig, bak in backups:
                    try:
                        orig.write_bytes(bak.read_bytes())
                    except OSError as restore_err:
                        # R10.6：恢复失败仅记录 WARN，继续处理其他文件
                        logger.warning(
                            "restore failed for %s: %s", orig, restore_err
                        )
                    try:
                        bak.unlink()
                    except OSError:
                        pass
                # 失败后也要失效缓存，避免内存与磁盘不一致
                self._idempotency_index = None

                if isinstance(e, InventoryError):
                    raise
                raise InventoryError(
                    ErrorCode.IMPORT_FAILED, str(e), field=failed_field
                )


__all__ = ["InventoryStore"]
