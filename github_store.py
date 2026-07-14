"""GitHub 持久化存储 — 上传的结构化数据通过 GitHub API 写回仓库 data/ 目录。

Vercel 检测到 main 分支有新的 commit 后自动重部署，新数据即持久化。

需要环境变量:
  GITHUB_TOKEN — Personal Access Token with repo scope
  GITHUB_REPO  — 可选，默认 liangfengki/pdf-data-extract

如未配置 GITHUB_TOKEN，静默跳过（不影响已有功能）。
"""

import os
import json
import base64
import gzip
import io
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 优先级: GITHUB_TOKEN (Vercel env) > GITHUB_TOKEN_FALLBACK (gh CLI local)
_FALLBACK = os.getenv("GITHUB_TOKEN_FALLBACK", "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")
TOKEN = os.getenv("GITHUB_TOKEN", _FALLBACK)
REPO = os.getenv("GITHUB_REPO", "liangfengki/pdf-data-extract")
BRANCH = "main"
ENABLED = bool(TOKEN)

API = "https://api.github.com"


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _url(path: str) -> str:
    return f"{API}/repos/{REPO}/contents/{path.lstrip('/')}"


def _remote_path(username: str, filename: str) -> str:
    """Git 仓库中的路径，与本地 data/ 目录一致"""
    return f"data/{username}/structured/{filename}"


def get_existing_sha(username: str, filename: str) -> Optional[str]:
    """检查文件是否已存在，返回 SHA。不存在返回 None。"""
    rpath = _remote_path(username, filename)
    try:
        import requests
        r = requests.get(_url(rpath), headers=_headers(), params={"ref": BRANCH}, timeout=10)
        if r.status_code == 200:
            return r.json().get("sha")
        elif r.status_code == 404:
            return None
        else:
            logger.debug(f"[github] GET status={r.status_code} for {rpath}")
            return None
    except Exception as e:
        logger.debug(f"[github] 检查失败 {rpath}: {e}")
        return None


def commit_structured(username: str, filename: str, data: list) -> bool:
    """提交一个结构化数据文件到仓库。创建或更新。"""
    if not ENABLED:
        logger.info("[github] GITHUB_TOKEN 未配置，跳过持久化")
        return False

    rpath = _remote_path(username, filename)

    # 压缩 gzip → base64
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="w") as gz:
        gz.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    b64_content = base64.b64encode(buf.getvalue()).decode("ascii")

    sha = get_existing_sha(username, filename)
    payload = {
        "message": f"persist(data): {filename} for {username} [skip ci]",
        "content": b64_content,
        "branch": BRANCH,
    }
    if sha:
        payload["sha"] = sha

    try:
        import requests
        r = requests.put(_url(rpath), json=payload, headers=_headers(), timeout=30)
        if r.status_code in (200, 201):
            logger.info(f"[github] ✓ 提交成功: {rpath}")
            return True
        else:
            logger.warning(f"[github] 提交失败 HTTP {r.status_code}: {r.text[:150]}")
            return False
    except Exception as e:
        logger.warning(f"[github] 提交异常: {e}")
        return False


def list_remote_files(username: str) -> list:
    """列出用户远程目录中的文件（用于与本地合并）。"""
    if not ENABLED:
        return []

    rpath = f"data/{username}/structured"
    try:
        import requests
        r = requests.get(_url(rpath), headers=_headers(), params={"ref": BRANCH}, timeout=10)
        if r.status_code == 200:
            items = []
            for item in r.json():
                nm = item.get("name", "")
                if nm.endswith(".json.gz") or nm.endswith(".json"):
                    items.append({
                        "filename": nm,
                        "sha": item.get("sha", ""),
                        "size": item.get("size", 0),
                    })
            return items
        return []
    except Exception as e:
        logger.debug(f"[github] list 失败: {e}")
        return []


def get_raw_content(username: str, filename: str) -> Optional[list]:
    """从 raw.githubusercontent.com 下载文件并解析为 list。

    不经过 API（无需认证），适合读取所有已持久化的文件。
    返回 None 表示文件不存在或读取失败。
    """
    path = f"{REPO}/main/data/{username}/structured/{filename}"
    try:
        import requests
        r = requests.get(f"https://raw.githubusercontent.com/{path}", timeout=10)
        if r.status_code != 200:
            return None
        return json.loads(gzip.decompress(r.content))
    except Exception as e:
        logger.debug(f"[github] raw 读取失败 {filename}: {e}")
        return None
