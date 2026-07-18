import json
import mimetypes
import os
import secrets
import socket
import sqlite3
import string
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import error, parse, request

try:
    import socks
except ImportError:
    socks = None


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("OWNAGE_DATA_DIR", "/data" if Path("/data").exists() else str(BASE_DIR)))
DB_PATH = Path(os.getenv("OWNAGE_DB_PATH", DATA_DIR / "ownage.db"))
BOT_STORAGE_DIR = Path(os.getenv("OWNAGE_BOT_STORAGE_DIR", DATA_DIR / "bot_storage"))
BACKUP_STORAGE_DIR = BOT_STORAGE_DIR / "backups"
LATEST_USERLIST_SNAPSHOT_PATH = BACKUP_STORAGE_DIR / "_latest_userlist_snapshot.json"
LOADER_BINARY_PATH = BOT_STORAGE_DIR / "loader.bin"
LOADER_META_PATH = BOT_STORAGE_DIR / "loader_meta.json"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

WORKER_URL = os.getenv(
    "OWNAGE_WORKER_URL",
    "https://wispy-credit-c40e.vasev28042011.workers.dev",
).rstrip("/")
BACKEND_API_BASE_URL = os.getenv(
    "OWNAGE_API_BASE_URL",
    "https://backendownage.onrender.com",
).strip().rstrip("/")
BACKEND_PROXY_MODE = os.getenv("OWNAGE_BACKEND_PROXY_MODE", "").strip().lower()
BACKEND_PROXY_SECRET = os.getenv("OWNAGE_BACKEND_PROXY_SECRET", "").strip()
BOT_TOKEN = os.getenv("OWNAGE_BOT_TOKEN", "8735227496:AAGQgvzRpYm9FZD4rh-vvUEgCkqmYT51n8w").strip()
TELEGRAM_API_BASE_URL = os.getenv(
    "OWNAGE_TELEGRAM_API_BASE_URL",
    "https://api.telegram.org",
).rstrip("/")
TELEGRAM_DIRECT_API_BASE_URL = os.getenv(
    "OWNAGE_TELEGRAM_DIRECT_API_BASE_URL",
    "https://api.telegram.org",
).rstrip("/")
TELEGRAM_ALLOW_DIRECT_FALLBACK = (
    os.getenv("OWNAGE_TELEGRAM_ALLOW_DIRECT_FALLBACK", "1").strip().lower()
    not in {"0", "false", "no"}
)
TELEGRAM_PROXY_URL = os.getenv("OWNAGE_TELEGRAM_PROXY_URL", "").strip()
PAYMENT_INSTRUCTIONS = os.getenv(
    "OWNAGE_PAYMENT_INSTRUCTIONS",
    "На данный момент оплата принимается только на FunPay.\n\n"
    "Тарифы Ownage:\n"
    "30 days - 249р\n"
    "90 days - 499р\n"
    "180 days - 799р\n\n"
    "https://funpay.com/lots/offer?id=73138979 - на 30 дней\n\n"
    "https://funpay.com/lots/offer?id=73138991 - 90 дней\n\n"
    "https://funpay.com/lots/offer?id=73139000 - 180 дней",
).strip()
ADMIN_IDS = {
    item.strip()
    for item in os.getenv("OWNAGE_ADMIN_IDS", "8319635290").split(",")
    if item.strip()
}
USERLIST_MONITOR_INTERVAL = max(
    15,
    int(os.getenv("OWNAGE_USERLIST_MONITOR_INTERVAL", "60").strip() or "60"),
)

USER_KEYBOARD = {
    "keyboard": [[{"text": "Купить"}, {"text": "Статус"}], [{"text": "Лоудер"}, {"text": "Активировать ключ"}]],
    "resize_keyboard": True,
}

START_TEXT = (
    "Ownage - перспективный гост клиент что означает то что этот клиент "
    "предназначен для легитной игры и способность легко проходить проверку "
    "на читы, выбирая нас вы выбираете безопасность и низкие цены"
)

TARIFFS_TEXT = PAYMENT_INSTRUCTIONS

TELEGRAM_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    )
}


def build_telegram_opener():
    proxy_url = TELEGRAM_PROXY_URL.strip()
    if not proxy_url:
        return request.build_opener(request.ProxyHandler({}))

    parsed = parse.urlparse(proxy_url)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        return request.build_opener(
            request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        )

    if scheme in {"socks5", "socks5h", "socks4", "socks4a"}:
        if socks is None:
            raise RuntimeError(
                "OWNAGE_TELEGRAM_PROXY_URL uses SOCKS, but PySocks is not installed. "
                "Run: pip install PySocks"
            )
        if not parsed.hostname or not parsed.port:
            raise RuntimeError(
                "OWNAGE_TELEGRAM_PROXY_URL must include host and port, "
                "for example socks5://127.0.0.1:1080"
            )

        proxy_types = {
            "socks5": socks.SOCKS5,
            "socks5h": socks.SOCKS5,
            "socks4": socks.SOCKS4,
            "socks4a": socks.SOCKS4,
        }
        socks.setdefaultproxy(
            proxy_types[scheme],
            parsed.hostname,
            parsed.port,
            rdns=scheme in {"socks5h", "socks4a"},
            username=parse.unquote(parsed.username) if parsed.username else None,
            password=parse.unquote(parsed.password) if parsed.password else None,
        )
        socket.socket = socks.socksocket
        return request.build_opener(request.ProxyHandler({}))

    raise RuntimeError(
        "Unsupported OWNAGE_TELEGRAM_PROXY_URL scheme. "
        "Use http://..., https://..., socks5://... or socks5h://..."
    )


TELEGRAM_OPENER = build_telegram_opener()
PENDING_ACTIONS = {}


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BOT_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_STORAGE_DIR.mkdir(parents=True, exist_ok=True)


def format_datetime(value):
    if not value:
        return "без срока"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    local_dt = dt.astimezone()
    return local_dt.strftime("%d.%m.%Y | %H:%M")


def is_active_subscription(user):
    if not user or user.get("license_status") != "active":
        return False
    expires_at = user.get("expires_at")
    if not expires_at:
        return True
    try:
        return datetime.fromisoformat(expires_at) > datetime.now(timezone.utc).replace(microsecond=0)
    except ValueError:
        return False


def safe_loader_name(text):
    cleaned = "".join(ch for ch in str(text or "").strip() if ch.isalnum() or ch in {"_", "-"})
    if not cleaned:
        return None
    return cleaned[:64]


def generate_backup_code():
    alphabet = string.ascii_uppercase + string.digits
    return "SNAP-" + "".join(secrets.choice(alphabet) for _ in range(8))


def backup_file_path(code):
    return BACKUP_STORAGE_DIR / f"{code}.json"


def save_snapshot_backup(snapshot, created_by):
    ensure_dirs()
    while True:
        code = generate_backup_code()
        path = backup_file_path(code)
        if not path.exists():
            break
    payload = {
        "code": code,
        "created_at": utc_now(),
        "created_by": str(created_by or "").strip() or None,
        "snapshot": snapshot,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return code


def save_latest_userlist_snapshot(snapshot, created_by, reason):
    ensure_dirs()
    payload = {
        "updated_at": utc_now(),
        "created_by": str(created_by or "").strip() or None,
        "reason": str(reason or "").strip() or None,
        "snapshot": snapshot or {},
    }
    LATEST_USERLIST_SNAPSHOT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_latest_userlist_snapshot():
    ensure_dirs()
    if not LATEST_USERLIST_SNAPSHOT_PATH.exists():
        return None
    try:
        return json.loads(LATEST_USERLIST_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def load_snapshot_backup(code):
    normalized = str(code or "").strip().upper()
    if not normalized:
        return None
    path = backup_file_path(normalized)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def load_latest_backup_snapshot():
    ensure_dirs()
    backup_files = sorted(
        (path for path in BACKUP_STORAGE_DIR.glob("SNAP-*.json") if path.is_file()),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for path in backup_files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if payload.get("snapshot"):
            return payload
    return None


def notify_admins_about_auto_backup(created_by, reason):
    try:
        result = backend_admin_export_snapshot(created_by)
        snapshot = result.get("snapshot") or {}
        code = save_snapshot_backup(snapshot, created_by)
        save_latest_userlist_snapshot(snapshot, created_by, reason)
        users = snapshot.get("users") or []
        license_keys = snapshot.get("license_keys") or []
        text = (
            "Автобэкап подписок сохранен.\n"
            f"Причина: {reason}\n"
            f"Пользователей: {len(users)}\n"
            f"Ключей: {len(license_keys)}\n"
            f"Команда восстановления: /restoreusers {code}"
        )
        for admin_id in ADMIN_IDS:
            send_message(admin_id, text, reply_markup=USER_KEYBOARD)
    except Exception:
        return


def restore_userlist_baseline_on_startup():
    admin_id = userlist_monitor_admin_id()
    if not admin_id:
        return

    latest_payload = load_latest_userlist_snapshot()
    if not latest_payload or not (latest_payload.get("snapshot") or {}):
        latest_payload = load_latest_backup_snapshot()

    current_result = backend_admin_export_snapshot(admin_id)
    current_snapshot = current_result.get("snapshot") or {}
    latest_snapshot = (latest_payload or {}).get("snapshot") or {}

    if not latest_snapshot:
        save_latest_userlist_snapshot(current_snapshot, admin_id, "startup-baseline")
        return

    missing_users, missing_keys = snapshot_missing_entries(latest_snapshot, current_snapshot)
    if missing_users or missing_keys:
        result = backend_admin_import_snapshot(admin_id, latest_snapshot)
        notify_admins_about_userlist_restore(
            "startup baseline restore",
            missing_users,
            missing_keys,
            result,
        )
        healed_result = backend_admin_export_snapshot(admin_id)
        healed_snapshot = healed_result.get("snapshot") or latest_snapshot
        save_latest_userlist_snapshot(healed_snapshot, admin_id, "startup-post-restore")
        return

    save_latest_userlist_snapshot(current_snapshot, admin_id, "startup-sync")


def snapshot_user_ids(snapshot):
    result = set()
    for entry in snapshot.get("users") or []:
        telegram_id = str(entry.get("telegram_id") or "").strip()
        if telegram_id:
            result.add(telegram_id)
    return result


def snapshot_license_keys(snapshot):
    result = set()
    for entry in snapshot.get("license_keys") or []:
        license_key = str(entry.get("license_key") or "").strip().upper()
        if license_key:
            result.add(license_key)
    return result


def snapshot_missing_entries(reference_snapshot, current_snapshot):
    reference_users = snapshot_user_ids(reference_snapshot)
    current_users = snapshot_user_ids(current_snapshot)
    reference_keys = snapshot_license_keys(reference_snapshot)
    current_keys = snapshot_license_keys(current_snapshot)
    missing_users = sorted(reference_users - current_users)
    missing_keys = sorted(reference_keys - current_keys)
    return missing_users, missing_keys


def userlist_monitor_admin_id():
    if not ADMIN_IDS:
        return None
    return sorted(ADMIN_IDS)[0]


def notify_admins_about_userlist_restore(reason, missing_users, missing_keys, result):
    sample_users = ", ".join(missing_users[:5]) if missing_users else "-"
    sample_keys = ", ".join(missing_keys[:5]) if missing_keys else "-"
    text = (
        "Userlist auto-restore выполнен.\n"
        f"Причина: {reason}\n"
        f"Пропавших users: {len(missing_users)}\n"
        f"Пропавших keys: {len(missing_keys)}\n"
        f"Восстановлено users: {result.get('restored_users', 0)}\n"
        f"Восстановлено keys: {result.get('restored_keys', 0)}\n"
        f"Users sample: {sample_users}\n"
        f"Keys sample: {sample_keys}"
    )
    for admin_id in ADMIN_IDS:
        try:
            send_message(admin_id, text, reply_markup=USER_KEYBOARD)
        except Exception:
            continue


def monitor_userlist_once():
    admin_id = userlist_monitor_admin_id()
    if not admin_id:
        return

    current_result = backend_admin_export_snapshot(admin_id)
    current_snapshot = current_result.get("snapshot") or {}
    latest_payload = load_latest_userlist_snapshot()
    latest_snapshot = (latest_payload or {}).get("snapshot") or {}

    if not latest_snapshot:
        save_latest_userlist_snapshot(current_snapshot, admin_id, "initial-userlist-baseline")
        return

    missing_users, missing_keys = snapshot_missing_entries(latest_snapshot, current_snapshot)
    if missing_users or missing_keys:
        result = backend_admin_import_snapshot(admin_id, latest_snapshot)
        notify_admins_about_userlist_restore(
            "missing users or keys detected",
            missing_users,
            missing_keys,
            result,
        )
        healed_result = backend_admin_export_snapshot(admin_id)
        healed_snapshot = healed_result.get("snapshot") or latest_snapshot
        save_latest_userlist_snapshot(healed_snapshot, admin_id, "post-auto-restore")
        return

    save_latest_userlist_snapshot(current_snapshot, admin_id, "userlist-monitor-sync")


def userlist_monitor_loop():
    while True:
        try:
            monitor_userlist_once()
        except Exception as exc:
            print(f"Userlist monitor error: {exc}")
        time.sleep(USERLIST_MONITOR_INTERVAL)


class Storage:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _init_db(self):
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id TEXT UNIQUE NOT NULL,
                    telegram_username TEXT,
                    license_key TEXT UNIQUE,
                    license_status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    approved_at TEXT,
                    expires_at TEXT,
                    bound_at TEXT,
                    last_login_at TEXT,
                    last_device_name TEXT
                );

                CREATE TABLE IF NOT EXISTS payment_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id TEXT NOT NULL,
                    telegram_username TEXT,
                    amount TEXT NOT NULL,
                    proof_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT,
                    reviewed_by TEXT,
                    issued_key TEXT
                );
                """
            )

            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(users)").fetchall()
            }
            if "expires_at" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN expires_at TEXT")

    def _normalize_username(self, username):
        value = str(username or "").strip()
        return value[1:] if value.startswith("@") else value

    def _resolve_user_row(self, connection, query):
        target = str(query or "").strip()
        if not target:
            return None

        row = connection.execute(
            "SELECT * FROM users WHERE telegram_id = ?",
            (target,),
        ).fetchone()
        if row:
            return row

        normalized = self._normalize_username(target)
        if not normalized:
            return None
        return connection.execute(
            "SELECT * FROM users WHERE lower(telegram_username) = lower(?)",
            (normalized,),
        ).fetchone()

    def _parse_duration(self, duration_text):
        raw = str(duration_text or "").strip().lower()
        if not raw:
            return None
        if raw.endswith("min"):
            return timedelta(minutes=int(raw[:-3]))
        if raw.endswith("h"):
            return timedelta(hours=int(raw[:-1]))
        if raw.endswith("d"):
            return timedelta(days=int(raw[:-1]))
        if raw.endswith("m"):
            return timedelta(days=int(raw[:-1]) * 30)
        raise ValueError("Неподдерживаемый формат срока. Используй 1m, 1d, 1h или 1min.")

    def _generate_key(self):
        alphabet = string.ascii_uppercase + string.digits
        chunks = ["".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(3)]
        return "-".join(chunks)

    def _ensure_license_for_user(self, connection, telegram_id, telegram_username):
        row = connection.execute(
            "SELECT * FROM users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        if not row:
            created_at = utc_now()
            license_key = self._generate_key()
            connection.execute(
                """
                INSERT INTO users (
                    telegram_id, telegram_username, license_key, created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (telegram_id, telegram_username, license_key, created_at),
            )
            return license_key

        if row["license_key"]:
            return row["license_key"]

        license_key = self._generate_key()
        connection.execute(
            "UPDATE users SET license_key = ? WHERE telegram_id = ?",
            (license_key, telegram_id),
        )
        return license_key

    def upsert_telegram_user(self, telegram_id, telegram_username):
        created_at = utc_now()
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT telegram_id FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
            if row:
                connection.execute(
                    """
                    UPDATE users
                    SET telegram_username = COALESCE(?, telegram_username)
                    WHERE telegram_id = ?
                    """,
                    (telegram_username or None, telegram_id),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO users (telegram_id, telegram_username, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (telegram_id, telegram_username or None, created_at),
                )

    def get_user_by_telegram_id(self, telegram_id):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_user(self, query):
        with self._connect() as connection:
            row = self._resolve_user_row(connection, query)
            return dict(row) if row else None

    def get_latest_payment(self, telegram_id):
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM payment_requests
                WHERE telegram_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (telegram_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_pending_payments(self):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM payment_requests
                WHERE status = 'pending'
                ORDER BY created_at DESC
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def activate_user(self, query, reviewed_by, duration_text):
        with self._lock, self._connect() as connection:
            user = self._resolve_user_row(connection, query)
            if not user:
                raise ValueError("Пользователь не найден.")

            license_key = self._ensure_license_for_user(
                connection,
                user["telegram_id"],
                user["telegram_username"],
            )
            expires_at = None
            if duration_text:
                expires_at = (
                    datetime.now(timezone.utc).replace(microsecond=0)
                    + self._parse_duration(duration_text)
                ).isoformat()

            connection.execute(
                """
                UPDATE users
                SET license_status = 'active',
                    approved_at = COALESCE(approved_at, ?),
                    expires_at = ?
                WHERE telegram_id = ?
                """,
                (utc_now(), expires_at, user["telegram_id"]),
            )
            return license_key

    def revoke_user_for_query(self, query):
        with self._lock, self._connect() as connection:
            user = self._resolve_user_row(connection, query)
            if not user:
                raise ValueError("Пользователь не найден.")
            connection.execute(
                """
                UPDATE users
                SET license_status = 'revoked'
                WHERE telegram_id = ?
                """,
                (user["telegram_id"],),
            )


storage = Storage(DB_PATH)


def load_loader_meta():
    if not LOADER_META_PATH.exists():
        return {}
    try:
        return json.loads(LOADER_META_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_loader_meta(meta):
    ensure_dirs()
    LOADER_META_PATH.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def loader_is_available():
    return LOADER_BINARY_PATH.exists()


def save_loader_file(file_bytes, original_name, uploaded_by):
    ensure_dirs()
    LOADER_BINARY_PATH.write_bytes(file_bytes)
    save_loader_meta(
        {
            "original_name": original_name,
            "uploaded_by": str(uploaded_by),
            "uploaded_at": utc_now(),
        }
    )


def flatten_payload(payload):
    flat = {}
    for key, value in payload.items():
        if isinstance(value, (dict, list)):
            flat[key] = json.dumps(value, ensure_ascii=False)
        else:
            flat[key] = value
    return flat


def telegram_api_url(base_url):
    return f"{base_url.rstrip('/')}/bot{BOT_TOKEN}"


def telegram_file_url(base_url, file_path):
    return f"{base_url.rstrip('/')}/file/bot{BOT_TOKEN}/{file_path.lstrip('/')}"


def iter_telegram_bases():
    primary = TELEGRAM_API_BASE_URL.rstrip("/")
    yield primary
    direct = TELEGRAM_DIRECT_API_BASE_URL.rstrip("/")
    if TELEGRAM_ALLOW_DIRECT_FALLBACK and direct != primary:
        yield direct


def describe_telegram_base(base_url):
    if base_url.rstrip("/") == TELEGRAM_DIRECT_API_BASE_URL.rstrip("/"):
        return "Telegram direct API"
    return "Telegram proxy"


def telegram_call_via(base_url, method, payload):
    data = parse.urlencode(flatten_payload(payload)).encode("utf-8")
    req = request.Request(
        f"{telegram_api_url(base_url)}/{method}",
        data=data,
        headers=TELEGRAM_HEADERS,
        method="POST",
    )
    label = describe_telegram_base(base_url)
    try:
        with TELEGRAM_OPENER.open(req, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{label} HTTP {exc.code}: {body or exc.reason}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"{label} недоступен: {exc.reason}") from exc

    if not result.get("ok"):
        raise RuntimeError(result.get("description") or f"{label} request failed")
    return result


def encode_multipart_form(fields, files):
    boundary = f"----OwnageBoundary{secrets.token_hex(12)}"
    chunks = []
    for key, value in fields.items():
        chunks.extend(
            [
                f"--{boundary}\r\n".encode("utf-8"),
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8"),
                str(value).encode("utf-8"),
                b"\r\n",
            ]
        )
    for file_info in files:
        content_type = file_info.get("content_type") or "application/octet-stream"
        chunks.extend(
            [
                f"--{boundary}\r\n".encode("utf-8"),
                (
                    f'Content-Disposition: form-data; name="{file_info["field_name"]}"; '
                    f'filename="{file_info["filename"]}"\r\n'
                ).encode("utf-8"),
                f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
                file_info["content"],
                b"\r\n",
            ]
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return boundary, b"".join(chunks)


def telegram_call_multipart_via(base_url, method, fields, files):
    boundary, data = encode_multipart_form(fields, files)
    headers = dict(TELEGRAM_HEADERS)
    headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req = request.Request(
        f"{telegram_api_url(base_url)}/{method}",
        data=data,
        headers=headers,
        method="POST",
    )
    label = describe_telegram_base(base_url)
    try:
        with TELEGRAM_OPENER.open(req, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{label} HTTP {exc.code}: {body or exc.reason}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"{label} недоступен: {exc.reason}") from exc

    if not result.get("ok"):
        raise RuntimeError(result.get("description") or f"{label} request failed")
    return result


def telegram_call(method, payload):
    last_error = None
    for base_url in iter_telegram_bases():
        try:
            return telegram_call_via(base_url, method, payload)
        except RuntimeError as exc:
            last_error = exc
    raise last_error or RuntimeError("Telegram request failed")


def telegram_call_multipart(method, fields, files):
    last_error = None
    for base_url in iter_telegram_bases():
        try:
            return telegram_call_multipart_via(base_url, method, fields, files)
        except RuntimeError as exc:
            last_error = exc
    raise last_error or RuntimeError("Telegram multipart request failed")


def get_updates_via(base_url, query):
    label = describe_telegram_base(base_url)
    try:
        with TELEGRAM_OPENER.open(
            request.Request(
                f"{telegram_api_url(base_url)}/getUpdates?{query}",
                headers=TELEGRAM_HEADERS,
                method="GET",
            ),
            timeout=35,
        ) as response:
            result = json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{label} HTTP {exc.code}: {body or exc.reason}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"{label} недоступен: {exc.reason}") from exc

    if not result.get("ok"):
        raise RuntimeError(result.get("description") or f"{label} getUpdates failed")
    return result


def get_updates(offset):
    query = parse.urlencode({"timeout": 25, "offset": offset})
    last_error = None
    for base_url in iter_telegram_bases():
        try:
            return get_updates_via(base_url, query)
        except RuntimeError as exc:
            last_error = exc
    raise last_error or RuntimeError("Telegram getUpdates failed")


def download_telegram_file(file_id):
    file_result = telegram_call("getFile", {"file_id": file_id})
    file_path = file_result["result"]["file_path"]
    last_error = None
    for base_url in iter_telegram_bases():
        url = telegram_file_url(base_url, file_path)
        label = describe_telegram_base(base_url)
        try:
            with TELEGRAM_OPENER.open(
                request.Request(url, headers=TELEGRAM_HEADERS, method="GET"),
                timeout=60,
            ) as response:
                return response.read()
        except error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            last_error = RuntimeError(f"{label} HTTP {exc.code}: {body or exc.reason}")
        except error.URLError as exc:
            last_error = RuntimeError(f"{label} недоступен: {exc.reason}")
    raise last_error or RuntimeError("Не удалось скачать файл из Telegram.")


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": str(chat_id), "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    telegram_call("sendMessage", payload)


def send_document(chat_id, file_path, filename, caption=None, reply_markup=None):
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    fields = {"chat_id": str(chat_id)}
    if caption:
        fields["caption"] = caption
    if reply_markup:
        fields["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    files = [
        {
            "field_name": "document",
            "filename": filename,
            "content_type": content_type,
            "content": Path(file_path).read_bytes(),
        }
    ]
    telegram_call_multipart("sendDocument", fields, files)


def backend_call(path, payload):
    if not BACKEND_API_BASE_URL:
        raise RuntimeError("OWNAGE_API_BASE_URL is not configured")

    target_url = f"{BACKEND_API_BASE_URL}{path}"
    request_payload = payload
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "OwnageBot/1.0",
    }
    if BACKEND_PROXY_MODE == "worker":
        target_url = f"{BACKEND_API_BASE_URL}/backend-proxy"
        request_payload = {
            "path": path,
            "payload": payload,
        }
        if BACKEND_PROXY_SECRET:
            headers["X-Ownage-Backend-Proxy-Secret"] = BACKEND_PROXY_SECRET

    req = request.Request(
        target_url,
        data=json.dumps(request_payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with TELEGRAM_OPENER.open(req, timeout=20) as response:
            raw = response.read().decode("utf-8")
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {}
        raise RuntimeError(str(data.get("error") or raw or exc.reason)) from exc
    except error.URLError as exc:
        raise RuntimeError(f"Backend недоступен: {exc.reason}") from exc

    try:
        data = json.loads(raw) if raw else {}
    except json.JSONDecodeError as exc:
        raise RuntimeError("Backend returned invalid JSON") from exc
    if not data.get("ok", False):
        raise RuntimeError(str(data.get("error") or "Backend request failed"))
    return data


def backend_user_status(telegram_id):
    return backend_call("/api/user-status", {"telegram_id": str(telegram_id)})


def backend_sync_user(telegram_id, telegram_username):
    return backend_call(
        "/api/sync-user",
        {
            "telegram_id": str(telegram_id),
            "telegram_username": str(telegram_username or "").strip(),
        },
    )


def backend_admin_lookup(admin_telegram_id, target):
    return backend_call(
        "/api/admin/user",
        {
            "admin_telegram_id": str(admin_telegram_id),
            "target": str(target).strip(),
        },
    )


def backend_admin_activate(admin_telegram_id, query, duration_text):
    normalized = str(query).strip()
    payload = {
        "admin_telegram_id": str(admin_telegram_id),
        "target": normalized,
        "duration": str(duration_text).strip(),
    }
    if normalized.startswith("@"):
        payload["telegram_username"] = normalized
    else:
        payload["telegram_id"] = normalized
    return backend_call("/api/admin/activate-user", payload)


def backend_admin_create_keys(admin_telegram_id, count, duration_text):
    return backend_call(
        "/api/admin/create-keys",
        {
            "admin_telegram_id": str(admin_telegram_id),
            "count": str(count).strip(),
            "duration": str(duration_text).strip(),
        },
    )


def backend_admin_revoke(admin_telegram_id, target):
    return backend_call(
        "/api/admin/revoke-user",
        {
            "admin_telegram_id": str(admin_telegram_id),
            "target": str(target).strip(),
        },
    )


def backend_admin_reset_hwid(admin_telegram_id, target):
    return backend_call(
        "/api/admin/reset-hwid",
        {
            "admin_telegram_id": str(admin_telegram_id),
            "target": str(target).strip(),
        },
    )


def backend_admin_users(admin_telegram_id, query=""):
    return backend_call(
        "/api/admin/users",
        {
            "admin_telegram_id": str(admin_telegram_id),
            "query": str(query).strip(),
        },
    )


def backend_admin_export_snapshot(admin_telegram_id):
    return backend_call(
        "/api/admin/export-snapshot",
        {
            "admin_telegram_id": str(admin_telegram_id),
        },
    )


def backend_admin_import_snapshot(admin_telegram_id, snapshot):
    return backend_call(
        "/api/admin/import-snapshot",
        {
            "admin_telegram_id": str(admin_telegram_id),
            "snapshot": snapshot or {},
        },
    )


def backend_claim_key(telegram_id, telegram_username, license_key):
    return backend_call(
        "/api/claim-key",
        {
            "telegram_id": str(telegram_id),
            "telegram_username": str(telegram_username or "").strip(),
            "license_key": str(license_key or "").strip(),
        },
    )


def is_admin(telegram_id):
    return str(telegram_id or "").strip() in ADMIN_IDS


def clear_pending_action(chat_id):
    PENDING_ACTIONS.pop(str(chat_id), None)


def admin_commands_text():
    return (
        "Команды админа:\n"
        "/lookup - найти пользователя по ID или @username\n"
        "/activate - выдать или продлить подписку\n"
        "/createkeys - создать неактивированные ключи\n"
        "/revoke - отозвать доступ\n"
        "/backupusers - сохранить снимок базы\n"
        "/restoreusers - восстановить снимок по коду\n"
        "/pending - показать ожидающие заявки\n"
        "/setloader - загрузить новый exe лоудер\n"
        "/cancel - выйти из текущего шага\n\n"
        "Формат выдачи подписки:\n"
        "<id или @username> <срок>\n"
        "Примеры:\n"
        "8319635290 1m\n"
        "@dark2 1d\n"
        "@dark2 1h\n"
        "@dark2 1min\n\n"
        "Формат создания ключей:\n"
        "<количество> <срок>\n"
        "Примеры:\n"
        "10 1d\n"
        "50 1m"
)

def admin_commands_text():
    return (
        "Admin commands:\n"
        "/lookup - find user by ID or @username\n"
        "/activate - grant or extend subscription\n"
        "/createkeys - create unactivated keys\n"
        "/revoke - revoke access\n"
        "/hwidreset - reset HWID/device binding\n"
        "/backupusers - save database snapshot\n"
        "/restoreusers - restore snapshot by code\n"
        "/pending - show pending requests\n"
        "/setloader - upload new loader exe\n"
        "/cancel - cancel current step\n\n"
        "Subscription format:\n"
        "<id or @username> <duration>\n"
        "Examples:\n"
        "8319635290 1m\n"
        "@dark2 1d\n"
        "@dark2 1h\n"
        "@dark2 1min\n\n"
        "Create keys format:\n"
        "<count> <duration>\n"
        "Examples:\n"
        "10 1d\n"
        "50 1m"
    )


def format_user_card(user, latest_payment=None):
    if not user:
        return "Пользователь не найден."

    lines = [
        f"Telegram ID: {user['telegram_id']}",
        f"Username: @{user['telegram_username']}" if user.get("telegram_username") else "Username: -",
        f"Статус: {user.get('license_status') or '-'}",
        f"Ключ: {user.get('license_key') or '-'}",
        f"Подписка до: {format_datetime(user.get('expires_at'))}",
        f"Последний вход: {format_datetime(user.get('last_login_at')) if user.get('last_login_at') else '-'}",
        f"Устройство: {user.get('last_device_name') or '-'}",
    ]
    if latest_payment:
        lines.append(
            f"Последняя заявка: #{latest_payment['id']} {latest_payment['amount']} [{latest_payment['status']}]"
        )
    return "\n".join(lines)


def handle_start(chat_id, telegram_id, telegram_username):
    storage.upsert_telegram_user(str(telegram_id), telegram_username)
    try:
        backend_sync_user(telegram_id, telegram_username)
    except RuntimeError as exc:
        print(f"Backend sync failed on /start for {telegram_id}: {exc}")
    clear_pending_action(chat_id)
    send_message(chat_id, START_TEXT, reply_markup=USER_KEYBOARD)


def handle_buy(chat_id):
    clear_pending_action(chat_id)
    send_message(chat_id, TARIFFS_TEXT, reply_markup=USER_KEYBOARD)


def handle_status(chat_id, telegram_id, telegram_username):
    clear_pending_action(chat_id)
    try:
        backend_sync_user(telegram_id, telegram_username)
        status = backend_user_status(telegram_id)
    except RuntimeError as exc:
        send_message(chat_id, f"Не удалось получить статус: {exc}", reply_markup=USER_KEYBOARD)
        return
    user = status.get("user")
    latest_payment = status.get("latest_payment")
    send_message(chat_id, format_user_card(user, latest_payment), reply_markup=USER_KEYBOARD)


def handle_loader(chat_id, telegram_id, telegram_username):
    clear_pending_action(chat_id)
    try:
        backend_sync_user(telegram_id, telegram_username)
        status = backend_user_status(telegram_id)
    except RuntimeError as exc:
        send_message(chat_id, f"Не удалось проверить подписку: {exc}", reply_markup=USER_KEYBOARD)
        return
    user = status.get("user")
    if not is_active_subscription(user):
        send_message(chat_id, "Лоудер доступен только при активной подписке.", reply_markup=USER_KEYBOARD)
        return
    if not loader_is_available():
        send_message(chat_id, "Лоудер пока не загружен администратором.", reply_markup=USER_KEYBOARD)
        return

    PENDING_ACTIONS[str(chat_id)] = {"type": "user_loader_name"}
    send_message(chat_id, "Введите название для лоудера.", reply_markup=USER_KEYBOARD)


def handle_activate_key(chat_id):
    clear_pending_action(chat_id)
    PENDING_ACTIONS[str(chat_id)] = {"type": "user_activate_key"}
    send_message(chat_id, "Отправь ключ одним сообщением для активации.", reply_markup=USER_KEYBOARD)


def handle_admin(chat_id, telegram_id):
    clear_pending_action(chat_id)
    if not is_admin(telegram_id):
        send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
        return
    send_message(chat_id, admin_commands_text(), reply_markup=USER_KEYBOARD)


def handle_pending(chat_id, telegram_id):
    clear_pending_action(chat_id)
    if not is_admin(telegram_id):
        send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
        return

    pending = storage.get_pending_payments()
    if not pending:
        send_message(chat_id, "Ожидающих заявок нет.", reply_markup=USER_KEYBOARD)
        return

    lines = ["Ожидающие заявки:"]
    for item in pending[:20]:
        username = f"@{item['telegram_username']}" if item.get("telegram_username") else "-"
        lines.append(
            f"#{item['id']} | {item['telegram_id']} | {username} | {item['amount']} | {item['proof_text']}"
        )
    send_message(chat_id, "\n".join(lines), reply_markup=USER_KEYBOARD)


def handle_userlist(chat_id, telegram_id):
    clear_pending_action(chat_id)
    if not is_admin(telegram_id):
        send_message(chat_id, "Р”РѕСЃС‚СѓРї Р°РґРјРёРЅРёСЃС‚СЂР°С‚РѕСЂР° Р·Р°РїСЂРµС‰РµРЅ.", reply_markup=USER_KEYBOARD)
        return

    try:
        result = backend_admin_users(telegram_id)
    except RuntimeError as exc:
        send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
        return

    users = result.get("users") or []
    if not users:
        send_message(chat_id, "РџРѕР»СЊР·РѕРІР°С‚РµР»РµР№ РЅРµС‚.", reply_markup=USER_KEYBOARD)
        return

    lines = []
    for user in users[:100]:
        username = str(user.get("telegram_username") or "").strip()
        if not username:
            username = "@unknown"
        elif not username.startswith("@"):
            username = f"@{username}"
        telegram_id_value = str(user.get("telegram_id") or "-")
        lines.append(f"{username} | {telegram_id_value} (id)")

    send_message(chat_id, "\n".join(lines), reply_markup=USER_KEYBOARD)


def prompt_admin_lookup(chat_id):
    PENDING_ACTIONS[str(chat_id)] = {"type": "admin_lookup"}
    send_message(chat_id, "Отправь Telegram ID или @username пользователя.", reply_markup=USER_KEYBOARD)


def prompt_admin_activate(chat_id):
    PENDING_ACTIONS[str(chat_id)] = {"type": "admin_activate"}
    send_message(
        chat_id,
        "Отправь в одном сообщении: <id или @username> <срок>\nПример: @dark2 1m",
        reply_markup=USER_KEYBOARD,
    )


def prompt_admin_revoke(chat_id):
    PENDING_ACTIONS[str(chat_id)] = {"type": "admin_revoke"}
    send_message(
        chat_id,
        "Отправь Telegram ID или @username, у кого нужно отозвать доступ.",
        reply_markup=USER_KEYBOARD,
    )


def prompt_admin_hwid_reset(chat_id):
    PENDING_ACTIONS[str(chat_id)] = {"type": "admin_hwid_reset"}
    send_message(
        chat_id,
        "Send Telegram ID or @username to reset HWID.",
        reply_markup=USER_KEYBOARD,
    )


def prompt_admin_setloader(chat_id):
    PENDING_ACTIONS[str(chat_id)] = {"type": "admin_setloader"}
    send_message(
        chat_id,
        "Отправь EXE-файл лоудера следующим сообщением.",
        reply_markup=USER_KEYBOARD,
    )


def prompt_admin_create_keys(chat_id):
    PENDING_ACTIONS[str(chat_id)] = {"type": "admin_create_keys"}
    send_message(
        chat_id,
        "Отправь в одном сообщении: <количество> <срок>\nПример: 20 1d",
        reply_markup=USER_KEYBOARD,
    )


def prompt_admin_restore_users(chat_id):
    PENDING_ACTIONS[str(chat_id)] = {"type": "admin_restore_users"}
    send_message(
        chat_id,
        "Отправь код снимка вида SNAP-XXXXXXXX.",
        reply_markup=USER_KEYBOARD,
    )


def process_pending_action(chat_id, telegram_id, text, message):
    action = PENDING_ACTIONS.get(str(chat_id))
    if not action:
        return False

    if text == "/cancel":
        clear_pending_action(chat_id)
        send_message(chat_id, "Текущее действие отменено.", reply_markup=USER_KEYBOARD)
        return True

    if action["type"] == "admin_lookup":
        clear_pending_action(chat_id)
        try:
            result = backend_admin_lookup(telegram_id, text)
        except RuntimeError as exc:
            send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
            return True
        user = result.get("user")
        latest_payment = result.get("latest_payment")
        send_message(chat_id, format_user_card(user, latest_payment), reply_markup=USER_KEYBOARD)
        return True

    if action["type"] == "admin_activate":
        parts = text.split(maxsplit=1)
        if len(parts) != 2:
            send_message(chat_id, "Используй формат: <id или @username> <срок>", reply_markup=USER_KEYBOARD)
            return True

        query, duration_text = parts
        try:
            activation = backend_admin_activate(telegram_id, query, duration_text)
            license_key = activation.get("license_key", "-")
            lookup = backend_admin_lookup(telegram_id, query)
            user = lookup.get("user")
        except RuntimeError as exc:
            send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
            return True

        clear_pending_action(chat_id)
        send_message(
            chat_id,
            "Доступ выдан.\n"
            f"Ключ: {license_key}\n"
            f"Пользователь: {user['telegram_id']}\n"
            f"Подписка до: {format_datetime(user.get('expires_at'))}",
            reply_markup=USER_KEYBOARD,
        )
        notify_admins_about_auto_backup(
            telegram_id,
            f"activate {user['telegram_id']} {duration_text}",
        )
        return True

    if action["type"] == "admin_create_keys":
        parts = text.split(maxsplit=1)
        if len(parts) != 2:
            send_message(chat_id, "Используй формат: <количество> <срок>", reply_markup=USER_KEYBOARD)
            return True

        count_text, duration_text = parts
        try:
            result = backend_admin_create_keys(telegram_id, count_text, duration_text)
        except RuntimeError as exc:
            send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
            return True

        clear_pending_action(chat_id)
        keys = result.get("keys") or []
        expires_at = result.get("expires_at")
        lines = [
            f"Создано ключей: {len(keys)}",
            f"Срок: до {format_datetime(expires_at)}" if expires_at else "Срок: без даты окончания",
            "",
            *keys,
        ]
        send_message(chat_id, "\n".join(lines), reply_markup=USER_KEYBOARD)
        notify_admins_about_auto_backup(
            telegram_id,
            f"createkeys {len(keys)} {duration_text}",
        )
        return True

    if action["type"] == "admin_restore_users":
        backup = load_snapshot_backup(text)
        if not backup:
            send_message(chat_id, "Снимок не найден. Проверь код.", reply_markup=USER_KEYBOARD)
            return True
        try:
            result = backend_admin_import_snapshot(telegram_id, backup.get("snapshot") or {})
        except RuntimeError as exc:
            send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
            return True

        clear_pending_action(chat_id)
        send_message(
            chat_id,
            "Снимок восстановлен.\n"
            f"Users: {result.get('restored_users', 0)}\n"
            f"Keys: {result.get('restored_keys', 0)}",
            reply_markup=USER_KEYBOARD,
        )
        return True

    if action["type"] == "admin_revoke":
        clear_pending_action(chat_id)
        try:
            backend_admin_revoke(telegram_id, text)
            message_text = "Доступ отозван."
        except RuntimeError as exc:
            message_text = str(exc)
        send_message(chat_id, message_text, reply_markup=USER_KEYBOARD)
        return True

    if action["type"] == "admin_hwid_reset":
        clear_pending_action(chat_id)
        try:
            result = backend_admin_reset_hwid(telegram_id, text)
            user = result.get("user") or {}
            username = user.get("telegram_username")
            message_text = "\n".join(
                [
                    "HWID reset.",
                    f"Telegram ID: {user.get('telegram_id') or '-'}",
                    f"Username: @{username}" if username else "Username: -",
                ]
            )
        except RuntimeError as exc:
            message_text = str(exc)
        send_message(chat_id, message_text, reply_markup=USER_KEYBOARD)
        return True

    if action["type"] == "admin_setloader":
        document = message.get("document") or {}
        if not document:
            send_message(chat_id, "Нужно отправить именно EXE-файл документом.", reply_markup=USER_KEYBOARD)
            return True
        original_name = document.get("file_name") or "loader.exe"
        if not original_name.lower().endswith(".exe"):
            send_message(chat_id, "Разрешен только файл с расширением .exe", reply_markup=USER_KEYBOARD)
            return True
        try:
            file_bytes = download_telegram_file(document["file_id"])
            save_loader_file(file_bytes, original_name, telegram_id)
        except Exception as exc:
            send_message(chat_id, f"Не удалось сохранить лоудер: {exc}", reply_markup=USER_KEYBOARD)
            return True
        clear_pending_action(chat_id)
        send_message(chat_id, f"Лоудер {original_name} сохранен и готов к выдаче.", reply_markup=USER_KEYBOARD)
        return True

    if action["type"] == "user_loader_name":
        desired_name = safe_loader_name(text)
        if not desired_name:
            send_message(chat_id, "Введи название из букв, цифр, _ или -", reply_markup=USER_KEYBOARD)
            return True
        try:
            status = backend_user_status(telegram_id)
        except RuntimeError as exc:
            clear_pending_action(chat_id)
            send_message(chat_id, f"Backend error: {exc}", reply_markup=USER_KEYBOARD)
            return True
        user = status.get("user")
        if not is_active_subscription(user):
            clear_pending_action(chat_id)
            send_message(chat_id, "Подписка неактивна.", reply_markup=USER_KEYBOARD)
            return True
        if not loader_is_available():
            clear_pending_action(chat_id)
            send_message(chat_id, "Лоудер пока не загружен администратором.", reply_markup=USER_KEYBOARD)
            return True
        clear_pending_action(chat_id)
        send_document(
            chat_id,
            LOADER_BINARY_PATH,
            f"{desired_name}.exe",
            caption=f"Подписка до: {format_datetime(user.get('expires_at'))}",
            reply_markup=USER_KEYBOARD,
        )
        return True

    if action["type"] == "user_activate_key":
        try:
            result = backend_claim_key(telegram_id, message.get("from", {}).get("username") or "", text)
            user = result.get("user") or {}
        except RuntimeError as exc:
            send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
            return True

        clear_pending_action(chat_id)
        send_message(
            chat_id,
            "Ключ активирован.\n"
            f"Ключ: {user.get('license_key') or '-'}\n"
            f"Подписка до: {format_datetime(user.get('expires_at'))}",
            reply_markup=USER_KEYBOARD,
        )
        return True

    return False


def normalize_text(text):
    return (text or "").strip()


def process_message(message):
    chat = message.get("chat") or {}
    from_user = message.get("from") or {}
    text = normalize_text(message.get("text"))
    document = message.get("document")

    chat_id = str(chat.get("id"))
    telegram_id = str(from_user.get("id"))
    telegram_username = from_user.get("username") or ""
    storage.upsert_telegram_user(telegram_id, telegram_username)
    try:
        backend_sync_user(telegram_id, telegram_username)
    except RuntimeError as exc:
        print(f"Backend sync failed for {telegram_id}: {exc}")

    if process_pending_action(chat_id, telegram_id, text, message):
        return

    if document and is_admin(telegram_id):
        send_message(
            chat_id,
            "Файл получен, но для обновления лоудера сначала используй /setloader.",
            reply_markup=USER_KEYBOARD,
        )
        return

    if not text:
        return

    command = text.split()[0].lower()
    lowered = text.lower()

    if command == "/start":
        handle_start(chat_id, telegram_id, telegram_username)
        return
    if command == "/admin":
        handle_admin(chat_id, telegram_id)
        return
    if command == "/lookup":
        if is_admin(telegram_id):
            prompt_admin_lookup(chat_id)
        else:
            send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
        return
    if command == "/activate":
        if is_admin(telegram_id):
            prompt_admin_activate(chat_id)
        else:
            send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
        return
    if command == "/createkeys":
        if is_admin(telegram_id):
            prompt_admin_create_keys(chat_id)
        else:
            send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
        return
    if command == "/revoke":
        if is_admin(telegram_id):
            prompt_admin_revoke(chat_id)
        else:
            send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
        return
    if command == "/hwidreset":
        if not is_admin(telegram_id):
            send_message(chat_id, "Р”РѕСЃС‚СѓРї Р°РґРјРёРЅРёСЃС‚СЂР°С‚РѕСЂР° Р·Р°РїСЂРµС‰РµРЅ.", reply_markup=USER_KEYBOARD)
            return
        parts = text.split(maxsplit=1)
        if len(parts) == 2 and parts[1].strip():
            try:
                result = backend_admin_reset_hwid(telegram_id, parts[1].strip())
                user = result.get("user") or {}
                username = user.get("telegram_username")
                send_message(
                    chat_id,
                    "\n".join(
                        [
                            "HWID reset.",
                            f"Telegram ID: {user.get('telegram_id') or '-'}",
                            f"Username: @{username}" if username else "Username: -",
                        ]
                    ),
                    reply_markup=USER_KEYBOARD,
                )
            except RuntimeError as exc:
                send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
        else:
            prompt_admin_hwid_reset(chat_id)
        return
    if command == "/backupusers":
        if not is_admin(telegram_id):
            send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
            return
        clear_pending_action(chat_id)
        try:
            result = backend_admin_export_snapshot(telegram_id)
            snapshot = result.get("snapshot") or {}
            code = save_snapshot_backup(snapshot, telegram_id)
            save_latest_userlist_snapshot(snapshot, telegram_id, "manual-backupusers")
        except RuntimeError as exc:
            send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
            return
        send_message(
            chat_id,
            "Снимок сохранен.\n"
            f"Код: {code}\n"
            f"Для восстановления: /restoreusers {code}",
            reply_markup=USER_KEYBOARD,
        )
        return
    if command == "/restoreusers":
        if not is_admin(telegram_id):
            send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
            return
        parts = text.split(maxsplit=1)
        if len(parts) == 2:
            backup = load_snapshot_backup(parts[1])
            if not backup:
                send_message(chat_id, "Снимок не найден. Проверь код.", reply_markup=USER_KEYBOARD)
                return
            try:
                result = backend_admin_import_snapshot(telegram_id, backup.get("snapshot") or {})
            except RuntimeError as exc:
                send_message(chat_id, str(exc), reply_markup=USER_KEYBOARD)
                return
            clear_pending_action(chat_id)
            send_message(
                chat_id,
                "Снимок восстановлен.\n"
                f"Users: {result.get('restored_users', 0)}\n"
                f"Keys: {result.get('restored_keys', 0)}",
                reply_markup=USER_KEYBOARD,
            )
        else:
            prompt_admin_restore_users(chat_id)
        return
    if command == "/pending":
        handle_pending(chat_id, telegram_id)
        return
    if command == "/userlist":
        handle_userlist(chat_id, telegram_id)
        return
    if command == "/setloader":
        if is_admin(telegram_id):
            prompt_admin_setloader(chat_id)
        else:
            send_message(chat_id, "Доступ администратора запрещен.", reply_markup=USER_KEYBOARD)
        return
    if command == "/loader":
        handle_loader(chat_id, telegram_id, telegram_username)
        return
    if command == "/cancel":
        clear_pending_action(chat_id)
        send_message(chat_id, "Текущее действие отменено.", reply_markup=USER_KEYBOARD)
        return

    if lowered == "купить":
        handle_buy(chat_id)
        return
    if lowered == "статус":
        handle_status(chat_id, telegram_id, telegram_username)
        return
    if lowered == "лоудер":
        handle_loader(chat_id, telegram_id, telegram_username)
        return
    if lowered == "активировать ключ":
        handle_activate_key(chat_id)
        return

    send_message(
        chat_id,
        "Неизвестная команда. Используй /start, чтобы открыть кнопки.",
        reply_markup=USER_KEYBOARD,
    )


def run():
    if not BOT_TOKEN:
        raise RuntimeError("Токен бота не задан.")
    ensure_dirs()
    try:
        restore_userlist_baseline_on_startup()
    except Exception as exc:
        print(f"Startup userlist restore error: {exc}")
    offset = 0
    print("Ownage bot started")
    if TELEGRAM_PROXY_URL:
        print(f"Telegram proxy enabled: {TELEGRAM_PROXY_URL}")
    threading.Thread(target=userlist_monitor_loop, daemon=True).start()
    while True:
        try:
            updates = get_updates(offset)
            for item in updates.get("result", []):
                offset = item["update_id"] + 1
                message = item.get("message")
                if message:
                    process_message(message)
        except Exception as exc:
            print(f"Bot loop error: {exc}")
            time.sleep(3)


if __name__ == "__main__":
    run()
