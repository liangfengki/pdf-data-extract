"""Vercel Blob 持久化存储 — 上传后推送到 Blob，刷新时从 Blob + repo 合并读取。

需要操作: Vercel Dashboard → Storage → Create Blob Store (1分钟，免费)
环境变量 BLOB_READ_WRITE_TOKEN 自动注入，无需手动配置。

读取优先级: repo data/ (已部署的历史数据) → Blob (新上传的数据)
"""

import os
import json
import gzip
import io
import logging
from typing import Optional

logger = logging.getLogger(__name__)

TOKEN = os.getenv("BLOB_READ_WRITE_TOKEN", "")
ENABLED = bool(TOKEN)

API = "https://api.vercel.com/v1/blob"


def put(username: str, filename: str, data: list) -> bool:
    """上传结构化数据到 Blob，成功返回 True。"""
    if not ENABLED:
        return False
    path = f"users/{username}/structured/{filename}"

    # gzip 序列化
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="w") as gz:
        gz.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    body = buf.getvalue()

    try:
        import requests
        r = requests.put(
            f"{API}/put",
            headers={"Authorization": f"Bearer {TOKEN}"},
            params={"path": path, "access": "public"},
            data=body,
            timeout=20,
        )
        if r.status_code == 200:
            logger.info(f"[blob] ✓ 持久化: {path}")
            return True
        else:
            logger.warning(f"[blob] 失败 HTTP {r.status_code}")
            return False
    except Exception as e:
        logger.warning(f"[blob] 异常: {e}")
        return False


def list_files(username: str) -> list:
    """列出用户在 Blob 中的所有文件名。"""
    if not ENABLED:
        return []
    prefix = f"users/{username}/structured/"
    try:
        import requests
        r = requests.get(
            f"{API}/list",
            headers={"Authorization": f"Bearer {TOKEN}"},
            params={"prefix": prefix},
            timeout=10,
        )
        if r.status_code != 200:
            return []
        result = r.json()
        return [
            b.get("pathname", "").replace(prefix, "")
            for b in result.get("blobs", [])
            if b.get("pathname", "").endswith((".json.gz", ".json"))
        ]
    except Exception as e:
        logger.debug(f"[blob] list 异常: {e}")
        return []


def get_file(username: str, filename: str) -> Optional[bytes]:
    """从 Blob 下载一个文件的原始字节。"""
    if not ENABLED:
        return None
    path = f"users/{username}/structured/{filename}"
    try:
        import requests
        r = requests.get(
            f"{API}/get",
            headers={"Authorization": f"Bearer {TOKEN}"},
            params={"path": path},
            timeout=10,
        )
        if r.status_code == 200:
            return r.content
        return None
    except Exception as e:
        logger.debug(f"[blob] get 异常 {filename}: {e}")
        return None
