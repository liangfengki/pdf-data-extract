import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).parent

# Vercel has read-only filesystem except /tmp
# Use /tmp for writable storage, or fall back to local directory
_repo_data = PROJECT_ROOT / "data"

if os.getenv("VERCEL"):
    DATA_ROOT = Path("/tmp/data")
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    # Copy bundled users.db to /tmp on cold start
    _bundled_db = _repo_data / "users.db"
    _tmp_db = DATA_ROOT / "users.db"
    if _bundled_db.exists() and not _tmp_db.exists():
        import shutil
        shutil.copy2(str(_bundled_db), str(_tmp_db))
    # Symlink user data directories from repo to /tmp
    if _repo_data.exists():
        for _item in _repo_data.iterdir():
            if _item.is_dir() and not (DATA_ROOT / _item.name).exists():
                try:
                    (DATA_ROOT / _item.name).symlink_to(_item)
                except Exception:
                    pass
else:
    DATA_ROOT = Path(os.getenv("DATA_ROOT", str(_repo_data)))

PDF_ROOT = PROJECT_ROOT / "日期"

if os.getenv("VERCEL"):
    OUTPUT_ROOT = DATA_ROOT / "output"
else:
    OUTPUT_ROOT = PROJECT_ROOT / "output"

RAW_OUTPUT = OUTPUT_ROOT / "raw"
STRUCTURED_OUTPUT = OUTPUT_ROOT / "structured"
EXCEL_OUTPUT = OUTPUT_ROOT / "excel"
VALIDATION_REPORT = OUTPUT_ROOT / "validation_report.json"

# Default categories - can be extended dynamically
DEFAULT_CATEGORIES = ["CK", "HU", "KE", "MO", "YO"]

# All known categories (will be extended with user data)
CATEGORIES = DEFAULT_CATEGORIES.copy()

def get_all_categories() -> list:
    """Get all categories including dynamically discovered ones."""
    global CATEGORIES
    # Blacklist of non-shop tags that should not be treated as categories
    category_blacklist = {"VMI", "JIT", "SKU", "SKC", "PDF", "URL", "API", "XML", "HTML", "JSON"}
    # Check user data directories for new categories
    all_cats = set(CATEGORIES)
    if DATA_ROOT.exists():
        for user_dir in DATA_ROOT.iterdir():
            if not user_dir.is_dir() or user_dir.name in ("users.db", "inventory"):
                continue
            structured_dir = user_dir / "structured"
            if structured_dir.exists():
                for f in structured_dir.glob("*_structured.json*"):
                    # Extract category from filename: date_category_name_structured.json
                    parts = f.name.split("_")
                    if len(parts) >= 2:
                        cat = parts[1]
                        if cat and cat not in all_cats and cat not in category_blacklist:
                            all_cats.add(cat)
                            if cat not in CATEGORIES:
                                CATEGORIES.append(cat)
    return sorted(all_cats)

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me")
DB_PATH = Path(os.getenv("DATABASE_PATH", str(DATA_ROOT / "users.db")))

LLM_API_KEY = os.getenv("OPENAI_API_KEY", "sk-IjjkyCTRn3mHYlOyxJcDMHW7Df9ITMMVNf2V571kMOdTTRon")
LLM_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://yunwu.ai/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-v4-flash")

def get_user_dirs(username: str) -> dict:
    base = DATA_ROOT / username
    dirs = {
        "uploads": base / "uploads",
        "structured": base / "structured",
        "excel": base / "excel",
    }
    if not os.getenv("VERCEL"):
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
    return dirs

def get_user_inventory_dir(username: str) -> Path:
    """返回当前用户的 inventory 子目录，必要时创建。"""
    d = DATA_ROOT / username / "inventory"
    if not os.getenv("VERCEL"):
        d.mkdir(parents=True, exist_ok=True)
    return d

def get_user_inventory_paths(username: str) -> dict:
    """返回库存功能需要的全部文件路径 dict。"""
    base = get_user_inventory_dir(username)
    return {
        "items": base / "items.json",
        "audit": base / "audit_log.jsonl",
        "pending": base / "pending_registration.json",
        "pending_ai": base / "pending_ai.json",
        "sku_mapping": base / "sku_mapping.json",
        "settings": base / "settings.json",
        "pre_activation": base / "pre_activation.json",
        "lock": base / ".lock",
    }

def ensure_output_dirs():
    if os.getenv("VERCEL"):
        return
    for d in [RAW_OUTPUT, STRUCTURED_OUTPUT, EXCEL_OUTPUT]:
        d.mkdir(parents=True, exist_ok=True)

def get_all_dates():
    dates = []
    if not PDF_ROOT.exists():
        return dates
    for entry in sorted(PDF_ROOT.iterdir()):
        if entry.is_dir():
            dates.append(entry.name)
    return dates

def get_pdf_files(date: str, category: str):
    cat_dir = PDF_ROOT / date / category
    if not cat_dir.exists():
        return []
    return sorted(cat_dir.glob("*.pdf"))
