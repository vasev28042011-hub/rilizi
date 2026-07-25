import base64
import binascii
import hashlib
import html
import json
import os
import secrets
import sqlite3
import string
import threading
import time
from datetime import datetime, timedelta, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("OWNAGE_DATA_DIR", "/data" if Path("/data").exists() else str(BASE_DIR)))
DB_PATH = Path(os.getenv("OWNAGE_DB_PATH", DATA_DIR / "ownage.db"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
API_HOST = os.getenv("OWNAGE_API_HOST", "0.0.0.0").strip()
API_PORT = int(os.getenv("PORT", os.getenv("OWNAGE_API_PORT", "8787")).strip())
ADMIN_PASSWORD = os.getenv("OWNAGE_ADMIN_PASSWORD", "123").strip()
ADMIN_SESSION_TTL_SECONDS = int(os.getenv("OWNAGE_ADMIN_SESSION_TTL_SECONDS", str(60 * 60 * 8)).strip())
ADMIN_TELEGRAM_IDS = {
    item.strip()
    for item in os.getenv("OWNAGE_ADMIN_IDS", "8319635290").split(",")
    if item.strip()
}
LOCAL_MOD_BLOB_PATH = Path(
    os.getenv("OWNAGE_MOD_BLOB_PATH", str(BASE_DIR / "ownage.jar.enc"))
).resolve()
LOCAL_MOD_METADATA_PATH = Path(
    os.getenv("OWNAGE_MOD_METADATA_PATH", str(BASE_DIR / "ownage.mod.json"))
).resolve()
LOCAL_LOADER_BINARY_PATH = Path(
    os.getenv("OWNAGE_LOADER_BINARY_PATH", str(BASE_DIR / "bot_storage" / "loader.bin"))
).resolve()


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_license_key(value):
    text = str(value or "").strip().upper()
    return text or None


def pick_expiry(current_value, imported_value):
    if not current_value:
        return imported_value
    if not imported_value:
        return current_value
    try:
        current_dt = datetime.fromisoformat(current_value)
        imported_dt = datetime.fromisoformat(imported_value)
    except ValueError:
        return imported_value or current_value
    return imported_value if imported_dt > current_dt else current_value


def is_subscription_active(user):
    if not user or str(user.get("license_status") or "").strip().lower() != "active":
        return False
    expires_at = str(user.get("expires_at") or "").strip()
    if not expires_at:
        return True
    try:
        expires_dt = datetime.fromisoformat(expires_at)
    except ValueError:
        return False
    return expires_dt > datetime.now(timezone.utc).replace(microsecond=0)


def normalize_user_subscription_status(user):
    if not user:
        return user
    if is_subscription_active(user):
        return user
    if str(user.get("license_status") or "").strip().lower() != "active":
        return user
    with storage._lock, storage._connect() as connection:
        connection.execute(
            """
            UPDATE users
            SET license_status = 'expired'
            WHERE telegram_id = ?
            """,
            (str(user["telegram_id"]),),
        )
    return storage.get_user_by_telegram_id(str(user["telegram_id"]))


def normalize_sha256_hex(value, field_name):
    text = str(value or "").strip().lower()
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise ValueError(f"{field_name} must be a 64-character sha256 hex string")
    return text


def normalize_positive_int(value, field_name):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} must be an integer")
    if parsed <= 0:
        raise ValueError(f"{field_name} must be greater than zero")
    return parsed


def normalize_base64_bytes(value, field_name, expected_lengths=None):
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field_name} is required")
    try:
        decoded = base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError(f"{field_name} must be valid base64")
    if expected_lengths and len(decoded) not in set(expected_lengths):
        allowed = ", ".join(str(item) for item in expected_lengths)
        raise ValueError(f"{field_name} must decode to {allowed} bytes")
    return text


def guess_file_name_from_url(source_url, fallback_name):
    path = urlparse(str(source_url or "").strip()).path
    candidate = Path(path).name.strip()
    if candidate:
        return candidate
    return str(fallback_name or "").strip() or "download.bin"


def mod_source_is_configured(mod_source):
    if not isinstance(mod_source, dict):
        return False
    required_fields = (
        "file_name",
        "download_name",
        "key_b64",
        "nonce_b64",
        "plaintext_sha256",
        "ciphertext_sha256",
        "plaintext_size",
        "ciphertext_size",
    )
    if not all(mod_source.get(field) for field in required_fields):
        return False
    return bool(mod_source.get("source_url") or mod_source.get("local_path"))


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def looks_like_text_error_payload(data):
    if not data:
        return True
    sample = data[:512].lstrip()
    lowered = sample.lower()
    if lowered.startswith(b"mz"):
        return False
    if lowered.startswith((b"<!doctype", b"<html", b"<?xml", b"{", b"[")):
        return True
    return any(
        marker in lowered
        for marker in (
            b"<body",
            b"<head",
            b"content-type",
            b"error",
            b"forbidden",
            b"expired",
            b"access denied",
            b"not found",
        )
    )


def fetch_loader_binary(source_url):
    normalized_source_url = str(source_url or "").strip()
    request = Request(
        normalized_source_url,
        headers={"User-Agent": "OwnageBackend/1.0"},
    )
    try:
        upstream = urlopen(request, timeout=90)
    except HTTPError as exc:
        raise RuntimeError(
            f"Loader source URL returned HTTP {exc.code}. Update /setloader with a working direct .exe link."
        ) from exc
    except URLError as exc:
        raise RuntimeError(
            f"Failed to reach loader source URL: {exc.reason}. Check the direct .exe link in /setloader."
        ) from exc

    with upstream:
        content_type = upstream.headers.get("Content-Type") or "application/octet-stream"
        payload = upstream.read()

    if len(payload) < 1024:
        raise RuntimeError("Loader source returned a file that is too small to be a valid EXE")
    if looks_like_text_error_payload(payload):
        raise RuntimeError("Loader source returned HTML/JSON instead of raw EXE bytes")
    if not payload.startswith(b"MZ"):
        raise RuntimeError("Loader source is not a valid Windows executable")
    return payload, content_type


def load_local_loader_binary():
    if not LOCAL_LOADER_BINARY_PATH.exists() or not LOCAL_LOADER_BINARY_PATH.is_file():
        raise RuntimeError("Local loader fallback is not available")
    try:
        payload = LOCAL_LOADER_BINARY_PATH.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"Failed to read local loader fallback: {exc}") from exc
    if len(payload) < 1024:
        raise RuntimeError("Local loader fallback is too small to be a valid EXE")
    if not payload.startswith(b"MZ"):
        raise RuntimeError("Local loader fallback is not a valid Windows executable")
    return payload, "application/octet-stream"


def get_local_mod_source():
    if not LOCAL_MOD_BLOB_PATH.is_file() or not LOCAL_MOD_METADATA_PATH.is_file():
        return None
    try:
        metadata = json.loads(LOCAL_MOD_METADATA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(metadata, dict):
        return None
    try:
        ciphertext = LOCAL_MOD_BLOB_PATH.read_bytes()
        ciphertext_sha256 = sha256_hex(ciphertext)
        ciphertext_size = len(ciphertext)
        plaintext_sha256 = normalize_sha256_hex(metadata.get("plaintext_sha256"), "plaintext_sha256")
        plaintext_size = normalize_positive_int(metadata.get("plaintext_size"), "plaintext_size")
        key_b64 = normalize_base64_bytes(metadata.get("key_b64"), "key_b64", expected_lengths=(32,))
        nonce_b64 = normalize_base64_bytes(metadata.get("nonce_b64"), "nonce_b64", expected_lengths=(12, 16))
        expected_ciphertext_sha256 = str(metadata.get("ciphertext_sha256") or "").strip().lower()
        if expected_ciphertext_sha256 and expected_ciphertext_sha256 != ciphertext_sha256:
            return None
        expected_ciphertext_size = metadata.get("ciphertext_size")
        if expected_ciphertext_size not in (None, ""):
            if normalize_positive_int(expected_ciphertext_size, "ciphertext_size") != ciphertext_size:
                return None
    except (OSError, ValueError):
        return None

    file_name = str(metadata.get("file_name") or "ownage-client.jar").strip() or "ownage-client.jar"
    download_name = str(metadata.get("download_name") or LOCAL_MOD_BLOB_PATH.name).strip() or LOCAL_MOD_BLOB_PATH.name
    return {
        "local_path": str(LOCAL_MOD_BLOB_PATH),
        "file_name": file_name,
        "download_name": download_name,
        "algorithm": "aes-256-gcm",
        "key_b64": key_b64,
        "nonce_b64": nonce_b64,
        "plaintext_sha256": plaintext_sha256,
        "ciphertext_sha256": ciphertext_sha256,
        "plaintext_size": plaintext_size,
        "ciphertext_size": ciphertext_size,
        "updated_by": "local_mod_metadata",
        "updated_at": utc_now(),
    }


def get_effective_mod_source():
    local_source = get_local_mod_source()
    if mod_source_is_configured(local_source):
        return local_source
    configured = storage.get_mod_source()
    if mod_source_is_configured(configured):
        return configured
    return None


class Storage:
    def __init__(self, db_path=DB_PATH):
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
                    bound_device_id TEXT,
                    bound_device_name TEXT,
                    last_login_at TEXT,
                    last_device_name TEXT,
                    last_device_id TEXT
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

                CREATE TABLE IF NOT EXISTS license_keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    license_key TEXT UNIQUE NOT NULL,
                    status TEXT NOT NULL DEFAULT 'new',
                    duration_text TEXT,
                    expires_at TEXT,
                    created_at TEXT NOT NULL,
                    created_by TEXT,
                    claimed_at TEXT,
                    claimed_by_telegram_id TEXT,
                    claimed_by_username TEXT
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS download_tokens (
                    token TEXT PRIMARY KEY,
                    telegram_id TEXT NOT NULL,
                    resource_type TEXT NOT NULL,
                    file_name TEXT,
                    device_id TEXT,
                    bound_ip TEXT,
                    first_used_at TEXT,
                    last_used_at TEXT,
                    access_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used_at TEXT
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(users)").fetchall()
            }
            if "expires_at" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN expires_at TEXT")
            if "bound_at" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN bound_at TEXT")
            if "bound_device_id" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN bound_device_id TEXT")
            if "bound_device_name" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN bound_device_name TEXT")
            if "last_device_id" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN last_device_id TEXT")
            key_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(license_keys)").fetchall()
            }
            if "duration_text" not in key_columns:
                connection.execute("ALTER TABLE license_keys ADD COLUMN duration_text TEXT")
            if "expires_at" not in key_columns:
                connection.execute("ALTER TABLE license_keys ADD COLUMN expires_at TEXT")
            if "created_by" not in key_columns:
                connection.execute("ALTER TABLE license_keys ADD COLUMN created_by TEXT")
            if "claimed_at" not in key_columns:
                connection.execute("ALTER TABLE license_keys ADD COLUMN claimed_at TEXT")
            token_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(download_tokens)").fetchall()
            }
            if "device_id" not in token_columns:
                connection.execute("ALTER TABLE download_tokens ADD COLUMN device_id TEXT")
            if "bound_ip" not in token_columns:
                connection.execute("ALTER TABLE download_tokens ADD COLUMN bound_ip TEXT")
            if "first_used_at" not in token_columns:
                connection.execute("ALTER TABLE download_tokens ADD COLUMN first_used_at TEXT")
            if "last_used_at" not in token_columns:
                connection.execute("ALTER TABLE download_tokens ADD COLUMN last_used_at TEXT")
            if "access_count" not in token_columns:
                connection.execute(
                    "ALTER TABLE download_tokens ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0"
                )
            if "claimed_by_telegram_id" not in key_columns:
                connection.execute("ALTER TABLE license_keys ADD COLUMN claimed_by_telegram_id TEXT")
            if "claimed_by_username" not in key_columns:
                connection.execute("ALTER TABLE license_keys ADD COLUMN claimed_by_username TEXT")

    def _parse_duration(self, duration_text):
        raw = str(duration_text or "").strip().lower()
        if not raw:
            return None
        if raw.endswith("min"):
            return timedelta(minutes=int(raw[:-3]))
        if raw.endswith("mo"):
            return timedelta(days=int(raw[:-2]) * 30)
        if raw.endswith("h"):
            return timedelta(hours=int(raw[:-1]))
        if raw.endswith("d"):
            return timedelta(days=int(raw[:-1]))
        if raw.endswith("m"):
            return timedelta(days=int(raw[:-1]) * 30)
        raise ValueError("Unsupported duration format. Use 1m, 1d, 1h or 1min")

    def _normalize_username(self, username):
        value = str(username or "").strip()
        return value[1:] if value.startswith("@") else value

    def _generate_license_key(self, connection):
        alphabet = string.ascii_uppercase + string.digits
        while True:
            candidate = "-".join(
                "".join(secrets.choice(alphabet) for _ in range(5))
                for _ in range(4)
            )
            exists = connection.execute(
                """
                SELECT 1
                FROM (
                    SELECT license_key AS license_key FROM users WHERE license_key IS NOT NULL
                    UNION ALL
                    SELECT license_key AS license_key FROM license_keys
                )
                WHERE license_key = ?
                """,
                (candidate,),
            ).fetchone()
            if not exists:
                return candidate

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

    def upsert_telegram_user(self, telegram_id, telegram_username):
        created_at = utc_now()
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
            if row:
                connection.execute(
                    """
                    UPDATE users
                    SET telegram_username = COALESCE(?, telegram_username)
                    WHERE telegram_id = ?
                    """,
                    (telegram_username, telegram_id),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO users (telegram_id, telegram_username, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (telegram_id, telegram_username, created_at),
                )

    def import_user_state(
        self,
        telegram_id,
        telegram_username=None,
        license_key=None,
        license_status=None,
        approved_at=None,
        expires_at=None,
    ):
        created_at = utc_now()
        normalized_username = self._normalize_username(telegram_username) or None
        normalized_key = normalize_license_key(license_key)
        normalized_status = str(license_status or "").strip().lower() or None
        if normalized_status not in {None, "pending", "active", "revoked"}:
            normalized_status = None

        with self._lock, self._connect() as connection:
            if normalized_key:
                owner = connection.execute(
                    "SELECT telegram_id FROM users WHERE license_key = ?",
                    (normalized_key,),
                ).fetchone()
                if owner and owner["telegram_id"] != telegram_id:
                    normalized_key = None

            row = connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()

            if row:
                current_key = row["license_key"]
                current_status = row["license_status"] or "pending"
                current_approved_at = row["approved_at"]
                current_expires_at = row["expires_at"]

                merged_key = current_key or normalized_key
                merged_status = current_status
                if normalized_status:
                    if current_status != "active" or normalized_status == "active":
                        merged_status = normalized_status
                merged_approved_at = current_approved_at
                if merged_status == "active":
                    merged_approved_at = current_approved_at or approved_at or utc_now()
                merged_expires_at = pick_expiry(current_expires_at, expires_at)

                connection.execute(
                    """
                    UPDATE users
                    SET telegram_username = COALESCE(?, telegram_username),
                        license_key = COALESCE(?, license_key),
                        license_status = ?,
                        approved_at = ?,
                        expires_at = ?
                    WHERE telegram_id = ?
                    """,
                    (
                        normalized_username,
                        merged_key,
                        merged_status,
                        merged_approved_at,
                        merged_expires_at,
                        telegram_id,
                    ),
                )
            else:
                merged_status = normalized_status or "pending"
                merged_approved_at = approved_at
                if merged_status == "active" and not merged_approved_at:
                    merged_approved_at = utc_now()
                connection.execute(
                    """
                    INSERT INTO users (
                        telegram_id, telegram_username, license_key, license_status,
                        created_at, approved_at, expires_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        telegram_id,
                        normalized_username,
                        normalized_key,
                        merged_status,
                        created_at,
                        merged_approved_at,
                        expires_at,
                    ),
                )

        return self.get_user_by_telegram_id(telegram_id)

    def create_payment_request(self, telegram_id, telegram_username, amount, proof_text):
        self.upsert_telegram_user(telegram_id, telegram_username)
        created_at = utc_now()
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO payment_requests (
                    telegram_id, telegram_username, amount, proof_text, created_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (telegram_id, telegram_username, amount, proof_text, created_at),
            )
            return cursor.lastrowid

    def get_user_by_key(self, license_key):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE license_key = ?",
                (license_key,),
            ).fetchone()
            return dict(row) if row else None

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

    def get_pending_payments(self, telegram_id=None):
        with self._connect() as connection:
            if telegram_id:
                rows = connection.execute(
                    """
                    SELECT * FROM payment_requests
                    WHERE telegram_id = ?
                    ORDER BY created_at DESC
                    """,
                    (telegram_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM payment_requests ORDER BY created_at DESC"
                ).fetchall()
            return [dict(row) for row in rows]

    def list_users(self, telegram_id=None):
        with self._connect() as connection:
            if telegram_id:
                rows = connection.execute(
                    """
                    SELECT * FROM users
                    WHERE telegram_id LIKE ?
                       OR lower(COALESCE(telegram_username, '')) LIKE lower(?)
                    ORDER BY created_at DESC
                    """,
                    (f"%{telegram_id}%", f"%{self._normalize_username(telegram_id)}%"),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM users ORDER BY created_at DESC"
                ).fetchall()
            return [dict(row) for row in rows]

    def set_setting(self, key, value):
        normalized_key = str(key or "").strip()
        if not normalized_key:
            raise ValueError("Setting key is required")
        serialized = json.dumps(value, ensure_ascii=False)
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (normalized_key, serialized, utc_now()),
            )

    def get_setting(self, key, default=None):
        normalized_key = str(key or "").strip()
        if not normalized_key:
            return default
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?",
                (normalized_key,),
            ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    def set_loader_source(self, source_url, file_name=None, updated_by=None):
        normalized_url = str(source_url or "").strip()
        if not normalized_url.startswith(("http://", "https://")):
            raise ValueError("source_url must start with http:// or https://")
        normalized_name = str(file_name or "").strip() or "OwnageLoader.exe"
        payload = {
            "source_url": normalized_url,
            "file_name": normalized_name,
            "updated_by": str(updated_by or "").strip() or None,
            "updated_at": utc_now(),
        }
        self.set_setting("loader_source", payload)
        return payload

    def get_loader_source(self):
        value = self.get_setting("loader_source", default=None)
        return value if isinstance(value, dict) else None

    def set_mod_source(
        self,
        source_url,
        file_name=None,
        key_b64=None,
        nonce_b64=None,
        plaintext_sha256=None,
        ciphertext_sha256=None,
        plaintext_size=None,
        ciphertext_size=None,
        updated_by=None,
    ):
        normalized_url = str(source_url or "").strip()
        if not normalized_url.startswith(("http://", "https://")):
            raise ValueError("source_url must start with http:// or https://")
        normalized_name = str(file_name or "").strip() or "ownage-client.jar"
        normalized_key = normalize_base64_bytes(key_b64, "key_b64", expected_lengths=(32,))
        normalized_nonce = normalize_base64_bytes(nonce_b64, "nonce_b64", expected_lengths=(12, 16))
        normalized_plaintext_sha256 = normalize_sha256_hex(plaintext_sha256, "plaintext_sha256")
        normalized_ciphertext_sha256 = normalize_sha256_hex(ciphertext_sha256, "ciphertext_sha256")
        normalized_plaintext_size = normalize_positive_int(plaintext_size, "plaintext_size")
        normalized_ciphertext_size = normalize_positive_int(ciphertext_size, "ciphertext_size")
        download_name = guess_file_name_from_url(normalized_url, "ownage-client.enc")
        payload = {
            "source_url": normalized_url,
            "file_name": normalized_name,
            "download_name": download_name,
            "algorithm": "aes-256-gcm",
            "key_b64": normalized_key,
            "nonce_b64": normalized_nonce,
            "plaintext_sha256": normalized_plaintext_sha256,
            "ciphertext_sha256": normalized_ciphertext_sha256,
            "plaintext_size": normalized_plaintext_size,
            "ciphertext_size": normalized_ciphertext_size,
            "updated_by": str(updated_by or "").strip() or None,
            "updated_at": utc_now(),
        }
        self.set_setting("mod_source", payload)
        return payload

    def get_mod_source(self):
        value = self.get_setting("mod_source", default=None)
        return value if isinstance(value, dict) else None

    def create_download_token(self, telegram_id, resource_type, file_name=None, ttl_seconds=300, device_id=None):
        normalized_telegram_id = str(telegram_id or "").strip()
        normalized_resource_type = str(resource_type or "").strip().lower()
        normalized_device_id = str(device_id or "").strip() or None
        if not normalized_telegram_id:
            raise ValueError("telegram_id is required")
        if not normalized_resource_type:
            raise ValueError("resource_type is required")
        created_at = datetime.now(timezone.utc).replace(microsecond=0)
        expires_at = created_at + timedelta(seconds=max(int(ttl_seconds), 30))
        token = secrets.token_urlsafe(32)
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO download_tokens (
                    token, telegram_id, resource_type, file_name, device_id, created_at, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token,
                    normalized_telegram_id,
                    normalized_resource_type,
                    str(file_name or "").strip() or None,
                    normalized_device_id,
                    created_at.isoformat(),
                    expires_at.isoformat(),
                ),
            )
        return {
            "token": token,
            "expires_at": expires_at.isoformat(),
            "created_at": created_at.isoformat(),
        }

    def consume_download_token(self, token, resource_type, client_ip=None, device_id=None, bind_client=True):
        normalized_token = str(token or "").strip()
        normalized_resource_type = str(resource_type or "").strip().lower()
        normalized_client_ip = str(client_ip or "").strip() or None
        normalized_device_id = str(device_id or "").strip() or None
        if not normalized_token or not normalized_resource_type:
            return None
        with self._lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM download_tokens
                WHERE token = ? AND resource_type = ?
                """,
                (normalized_token, normalized_resource_type),
            ).fetchone()
            if not row:
                return None
            try:
                expires_dt = datetime.fromisoformat(row["expires_at"])
            except ValueError:
                return None
            if expires_dt <= datetime.now(timezone.utc).replace(microsecond=0):
                return None
            row_dict = dict(row)
            stored_device_id = str(row_dict.get("device_id") or "").strip() or None
            bound_ip = str(row_dict.get("bound_ip") or "").strip() or None
            if bind_client:
                if stored_device_id and normalized_device_id and stored_device_id != normalized_device_id:
                    return None
                if stored_device_id and not normalized_device_id:
                    return None
                if bound_ip and normalized_client_ip and bound_ip != normalized_client_ip:
                    return None
                if bound_ip and not normalized_client_ip:
                    return None

            now_text = utc_now()
            new_bound_ip = (bound_ip or normalized_client_ip) if bind_client else bound_ip
            new_device_id = (stored_device_id or normalized_device_id) if bind_client else stored_device_id
            access_count = int(row_dict.get("access_count") or 0) + 1
            first_used_at = row_dict.get("first_used_at") or now_text
            used_at = row_dict.get("used_at") or now_text
            connection.execute(
                """
                UPDATE download_tokens
                SET device_id = ?,
                    bound_ip = ?,
                    first_used_at = ?,
                    last_used_at = ?,
                    access_count = ?,
                    used_at = ?
                WHERE token = ?
                """,
                (
                    new_device_id,
                    new_bound_ip,
                    first_used_at,
                    now_text,
                    access_count,
                    used_at,
                    normalized_token,
                ),
            )
            row_dict["device_id"] = new_device_id
            row_dict["bound_ip"] = new_bound_ip
            row_dict["first_used_at"] = first_used_at
            row_dict["last_used_at"] = now_text
            row_dict["access_count"] = access_count
            row_dict["used_at"] = used_at
            return row_dict

    def reset_user_hwid(self, target):
        normalized_target = str(target or "").strip()
        if not normalized_target:
            raise ValueError("target is required")
        username = self._normalize_username(normalized_target)
        with self._lock, self._connect() as connection:
            if username:
                row = connection.execute(
                    """
                    SELECT telegram_id
                    FROM users
                    WHERE lower(coalesce(telegram_username, '')) = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (username.lower(),),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT telegram_id
                    FROM users
                    WHERE telegram_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (normalized_target,),
                ).fetchone()
            if not row:
                raise ValueError("User not found")
            connection.execute(
                """
                UPDATE users
                SET bound_at = NULL,
                    bound_device_id = NULL,
                    bound_device_name = NULL,
                    last_login_at = NULL,
                    last_device_id = NULL,
                    last_device_name = NULL
                WHERE telegram_id = ?
                """,
                (row["telegram_id"],),
            )
            refreshed = connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (row["telegram_id"],),
            ).fetchone()
        return dict(refreshed) if refreshed else None

    def export_snapshot(self):
        with self._connect() as connection:
            users = connection.execute(
                """
                SELECT telegram_id, telegram_username, license_key, license_status,
                       created_at, approved_at, expires_at, bound_at,
                       bound_device_id, bound_device_name, last_login_at,
                       last_device_name, last_device_id
                FROM users
                ORDER BY created_at DESC, id DESC
                """
            ).fetchall()
            license_keys = connection.execute(
                """
                SELECT license_key, status, duration_text, expires_at, created_at,
                       created_by, claimed_at, claimed_by_telegram_id,
                       claimed_by_username
                FROM license_keys
                ORDER BY created_at DESC, id DESC
                """
            ).fetchall()
        return {
            "exported_at": utc_now(),
            "users": [dict(row) for row in users],
            "license_keys": [dict(row) for row in license_keys],
        }

    def import_snapshot(self, snapshot):
        users = snapshot.get("users") or []
        license_keys = snapshot.get("license_keys") or []
        restored_users = 0
        restored_keys = 0
        with self._lock, self._connect() as connection:
            for entry in users:
                telegram_id = str(entry.get("telegram_id") or "").strip()
                if not telegram_id:
                    continue
                connection.execute(
                    """
                    INSERT INTO users (
                        telegram_id, telegram_username, license_key, license_status,
                        created_at, approved_at, expires_at, bound_at,
                        bound_device_id, bound_device_name, last_login_at,
                        last_device_name, last_device_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(telegram_id) DO UPDATE SET
                        telegram_username = excluded.telegram_username,
                        license_key = excluded.license_key,
                        license_status = excluded.license_status,
                        created_at = excluded.created_at,
                        approved_at = excluded.approved_at,
                        expires_at = excluded.expires_at,
                        bound_at = excluded.bound_at,
                        bound_device_id = excluded.bound_device_id,
                        bound_device_name = excluded.bound_device_name,
                        last_login_at = excluded.last_login_at,
                        last_device_name = excluded.last_device_name,
                        last_device_id = excluded.last_device_id
                    """,
                    (
                        telegram_id,
                        self._normalize_username(entry.get("telegram_username")) or None,
                        normalize_license_key(entry.get("license_key")),
                        str(entry.get("license_status") or "pending").strip().lower() or "pending",
                        str(entry.get("created_at") or utc_now()).strip(),
                        str(entry.get("approved_at") or "").strip() or None,
                        str(entry.get("expires_at") or "").strip() or None,
                        str(entry.get("bound_at") or "").strip() or None,
                        str(entry.get("bound_device_id") or "").strip() or None,
                        str(entry.get("bound_device_name") or "").strip() or None,
                        str(entry.get("last_login_at") or "").strip() or None,
                        str(entry.get("last_device_name") or "").strip() or None,
                        str(entry.get("last_device_id") or "").strip() or None,
                    ),
                )
                restored_users += 1

            for entry in license_keys:
                license_key = normalize_license_key(entry.get("license_key"))
                if not license_key:
                    continue
                connection.execute(
                    """
                    INSERT INTO license_keys (
                        license_key, status, duration_text, expires_at, created_at,
                        created_by, claimed_at, claimed_by_telegram_id,
                        claimed_by_username
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(license_key) DO UPDATE SET
                        status = excluded.status,
                        duration_text = excluded.duration_text,
                        expires_at = excluded.expires_at,
                        created_at = excluded.created_at,
                        created_by = excluded.created_by,
                        claimed_at = excluded.claimed_at,
                        claimed_by_telegram_id = excluded.claimed_by_telegram_id,
                        claimed_by_username = excluded.claimed_by_username
                    """,
                    (
                        license_key,
                        str(entry.get("status") or "new").strip().lower() or "new",
                        str(entry.get("duration_text") or "").strip() or None,
                        str(entry.get("expires_at") or "").strip() or None,
                        str(entry.get("created_at") or utc_now()).strip(),
                        str(entry.get("created_by") or "").strip() or None,
                        str(entry.get("claimed_at") or "").strip() or None,
                        str(entry.get("claimed_by_telegram_id") or "").strip() or None,
                        self._normalize_username(entry.get("claimed_by_username")) or None,
                    ),
                )
                restored_keys += 1
        return {"restored_users": restored_users, "restored_keys": restored_keys}

    def approve_payment(self, payment_id, reviewed_by):
        reviewed_at = utc_now()
        with self._lock, self._connect() as connection:
            payment = connection.execute(
                "SELECT * FROM payment_requests WHERE id = ?",
                (payment_id,),
            ).fetchone()
            if not payment:
                raise ValueError("Payment request not found")
            if payment["status"] == "approved":
                return payment["issued_key"]

            license_key = self._ensure_license_for_user(
                connection,
                payment["telegram_id"],
                payment["telegram_username"],
            )
            connection.execute(
                """
                UPDATE payment_requests
                SET status = 'approved',
                    reviewed_at = ?,
                    reviewed_by = ?,
                    issued_key = ?
                WHERE id = ?
                """,
                (reviewed_at, reviewed_by, license_key, payment_id),
            )
            return license_key

    def reject_payment(self, payment_id, reviewed_by):
        reviewed_at = utc_now()
        with self._lock, self._connect() as connection:
            payment = connection.execute(
                "SELECT id FROM payment_requests WHERE id = ?",
                (payment_id,),
            ).fetchone()
            if not payment:
                raise ValueError("Payment request not found")
            connection.execute(
                """
                UPDATE payment_requests
                SET status = 'rejected',
                    reviewed_at = ?,
                    reviewed_by = ?
                WHERE id = ?
                """,
                (reviewed_at, reviewed_by, payment_id),
            )

    def activate_user(self, telegram_id, telegram_username, reviewed_by, duration_text=None):
        with self._lock, self._connect() as connection:
            license_key = self._ensure_license_for_user(
                connection,
                telegram_id,
                telegram_username,
            )
            current_user = connection.execute(
                "SELECT expires_at FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
            expires_at = current_user["expires_at"] if current_user else None
            if duration_text:
                expires_at = (
                    datetime.now(timezone.utc).replace(microsecond=0)
                    + self._parse_duration(duration_text)
                ).isoformat()
            connection.execute(
                """
                UPDATE users
                SET license_status = 'active',
                    approved_at = ?,
                    expires_at = ?
                WHERE telegram_id = ?
                """,
                (utc_now(), expires_at, telegram_id),
            )
            return license_key

    def revoke_user(self, telegram_id):
        with self._lock, self._connect() as connection:
            user = connection.execute(
                "SELECT id FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
            if not user:
                raise ValueError("User not found")
            connection.execute(
                """
                UPDATE users
                SET license_status = 'revoked'
                WHERE telegram_id = ?
                """,
                (telegram_id,),
            )

    def create_license_keys(self, count, duration_text=None, created_by=None):
        try:
            count_value = int(count)
        except (TypeError, ValueError):
            raise ValueError("Count must be a number")
        if count_value <= 0:
            raise ValueError("Count must be greater than zero")
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        expires_at = None
        if duration_text:
            expires_at = (now_dt + self._parse_duration(duration_text)).isoformat()

        created_at = now_dt.isoformat()
        generated = []
        with self._lock, self._connect() as connection:
            for _ in range(count_value):
                license_key = self._generate_license_key(connection)
                connection.execute(
                    """
                    INSERT INTO license_keys (
                        license_key,
                        status,
                        duration_text,
                        expires_at,
                        created_at,
                        created_by
                    )
                    VALUES (?, 'new', ?, ?, ?, ?)
                    """,
                    (license_key, duration_text or None, expires_at, created_at, str(created_by or "")),
                )
                generated.append(license_key)
        return {"keys": generated, "expires_at": expires_at}

    def claim_license_key(self, telegram_id, telegram_username, license_key):
        normalized_key = normalize_license_key(license_key)
        if not normalized_key:
            raise ValueError("Key is required")

        normalized_username = self._normalize_username(telegram_username) or None
        now = utc_now()
        with self._lock, self._connect() as connection:
            key_row = connection.execute(
                "SELECT * FROM license_keys WHERE license_key = ?",
                (normalized_key,),
            ).fetchone()
            if not key_row:
                raise ValueError("Key not found")

            expires_at = key_row["expires_at"]
            if expires_at:
                expires_dt = datetime.fromisoformat(expires_at)
                if expires_dt <= datetime.now(timezone.utc).replace(microsecond=0):
                    connection.execute(
                        "UPDATE license_keys SET status = 'expired' WHERE license_key = ?",
                        (normalized_key,),
                    )
                    raise ValueError("Key has expired")

            if key_row["status"] == "claimed":
                if str(key_row["claimed_by_telegram_id"] or "").strip() != str(telegram_id).strip():
                    raise ValueError("Key is already activated")
            elif key_row["status"] not in {"new", "expired"}:
                raise ValueError("Key is unavailable")

            user = connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
            if user and user["license_key"] and user["license_key"] != normalized_key:
                raise ValueError("This account already has another key")

            if not user:
                connection.execute(
                    """
                    INSERT INTO users (telegram_id, telegram_username, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (telegram_id, normalized_username, now),
                )
                user = connection.execute(
                    "SELECT * FROM users WHERE telegram_id = ?",
                    (telegram_id,),
                ).fetchone()

            connection.execute(
                """
                UPDATE users
                SET telegram_username = COALESCE(?, telegram_username),
                    license_key = ?,
                    license_status = 'active',
                    approved_at = COALESCE(approved_at, ?),
                    expires_at = ?,
                    bound_at = CASE
                        WHEN license_key IS NULL OR license_key != ? THEN NULL
                        ELSE bound_at
                    END,
                    bound_device_id = CASE
                        WHEN license_key IS NULL OR license_key != ? THEN NULL
                        ELSE bound_device_id
                    END,
                    bound_device_name = CASE
                        WHEN license_key IS NULL OR license_key != ? THEN NULL
                        ELSE bound_device_name
                    END
                WHERE telegram_id = ?
                """,
                (
                    normalized_username,
                    normalized_key,
                    now,
                    expires_at,
                    normalized_key,
                    normalized_key,
                    normalized_key,
                    telegram_id,
                ),
            )
            connection.execute(
                """
                UPDATE license_keys
                SET status = 'claimed',
                    claimed_at = COALESCE(claimed_at, ?),
                    claimed_by_telegram_id = COALESCE(claimed_by_telegram_id, ?),
                    claimed_by_username = COALESCE(claimed_by_username, ?)
                WHERE license_key = ?
                """,
                (now, telegram_id, normalized_username, normalized_key),
            )
            claimed_user = connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()
            return dict(claimed_user)

    def revoke_user_for_query(self, query):
        with self._lock, self._connect() as connection:
            user = self._resolve_user_row(connection, query)
            if not user:
                raise ValueError("User not found")
            connection.execute(
                """
                UPDATE users
                SET license_status = 'revoked'
                WHERE telegram_id = ?
                """,
                (user["telegram_id"],),
            )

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

    def _ensure_license_for_user(self, connection, telegram_id, telegram_username):
        user = connection.execute(
            "SELECT * FROM users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        if not user:
            created_at = utc_now()
            connection.execute(
                """
                INSERT INTO users (telegram_id, telegram_username, created_at)
                VALUES (?, ?, ?)
                """,
                (telegram_id, telegram_username, created_at),
            )
            user = connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()

        if user["license_key"] and user["license_status"] == "active":
            return user["license_key"]

        candidate = self._generate_license_key(connection)

        now = utc_now()
        connection.execute(
            """
            UPDATE users
            SET telegram_username = COALESCE(?, telegram_username),
                license_key = ?,
                license_status = 'active',
                approved_at = ?,
                bound_at = ?
            WHERE telegram_id = ?
            """,
            (telegram_username, candidate, now, now, telegram_id),
        )
        return candidate

    def validate_license(self, license_key, device_name, device_id):
        device_name = str(device_name or "").strip() or "unknown-device"
        device_id = str(device_id or "").strip() or device_name.lower()
        now = utc_now()
        with self._lock, self._connect() as connection:
            user = connection.execute(
                "SELECT * FROM users WHERE license_key = ?",
                (license_key,),
            ).fetchone()
            if not user:
                return None, "Key not found"
            if user["license_status"] != "active":
                return None, "Key is not active"
            expires_at = user["expires_at"]
            if expires_at:
                expires_at_dt = datetime.fromisoformat(expires_at)
                if expires_at_dt <= datetime.now(timezone.utc).replace(microsecond=0):
                    connection.execute(
                        """
                        UPDATE users
                        SET license_status = 'expired'
                        WHERE license_key = ?
                        """,
                        (license_key,),
                    )
                    return None, "Key has expired"
            bound_device_id = (user["bound_device_id"] or "").strip()
            if bound_device_id and bound_device_id != device_id:
                bound_device_name = (user["bound_device_name"] or "another device").strip()
                return None, f"Key is already bound to {bound_device_name}"
            if not bound_device_id:
                connection.execute(
                    """
                    UPDATE users
                    SET bound_at = COALESCE(bound_at, ?),
                        bound_device_id = ?,
                        bound_device_name = ?
                    WHERE license_key = ?
                    """,
                    (now, device_id, device_name, license_key),
                )
            connection.execute(
                """
                UPDATE users
                SET last_login_at = ?,
                    last_device_name = ?,
                    last_device_id = ?
                WHERE license_key = ?
                """,
                (now, device_name, device_id, license_key),
            )
            refreshed = connection.execute(
                "SELECT * FROM users WHERE license_key = ?",
                (license_key,),
            ).fetchone()
            return dict(refreshed), None


storage = Storage()
admin_sessions = {}


def json_response(handler, status, payload):
    data = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def redirect(handler, location):
    handler.send_response(302)
    handler.send_header("Location", location)
    handler.end_headers()


def read_json(handler):
    length = int(handler.headers.get("Content-Length", "0"))
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    return json.loads(raw.decode("utf-8"))


def read_form(handler):
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length).decode("utf-8")
    return parse_qs(raw, keep_blank_values=True)


def page_template(title, body):
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    :root {{
      color-scheme: dark;
      --bg: #0a0a0c;
      --panel: #121216;
      --line: #2b2b31;
      --text: #f3f3f5;
      --muted: #a0a0a8;
      --accent: #202026;
      --danger: #3a1717;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: linear-gradient(180deg, #070707 0%, #111114 100%);
      color: var(--text);
      font: 14px/1.4 Segoe UI, sans-serif;
    }}
    .wrap {{
      max-width: 1180px;
      margin: 0 auto;
      padding: 32px 20px 60px;
    }}
    .panel {{
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 18px;
      padding: 18px;
      margin-bottom: 18px;
    }}
    h1, h2 {{ margin: 0 0 14px; font-weight: 600; }}
    p {{ margin: 0 0 12px; color: var(--muted); }}
    table {{
      width: 100%;
      border-collapse: collapse;
      margin-top: 12px;
    }}
    th, td {{
      padding: 12px 10px;
      border-top: 1px solid var(--line);
      text-align: left;
      vertical-align: top;
      word-break: break-word;
    }}
    input, button {{
      border: 1px solid var(--line);
      background: #18181d;
      color: var(--text);
      border-radius: 10px;
      padding: 10px 12px;
      font: inherit;
    }}
    button {{
      cursor: pointer;
      background: var(--accent);
    }}
    .danger {{
      background: var(--danger);
    }}
    .row {{
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      align-items: center;
    }}
    .small {{
      color: var(--muted);
      font-size: 12px;
    }}
    form.inline {{ display: inline-block; margin-right: 8px; }}
    a {{ color: #d7d7dc; text-decoration: none; }}
  </style>
</head>
<body>
  <div class="wrap">{body}</div>
</body>
</html>"""


class OwnageHandler(BaseHTTPRequestHandler):
    server_version = "OwnageBackend/1.0"

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return json_response(self, 200, {"ok": True})
        if parsed.path == "/api/download/loader":
            return self._api_download_loader(parsed)
        if parsed.path == "/api/download/mod":
            return self._api_download_mod(parsed)
        if parsed.path == "/admin/login":
            return self._render_login()
        if parsed.path == "/admin/logout":
            return self._logout()
        if parsed.path == "/admin":
            return self._render_dashboard(parsed)
        return redirect(self, "/admin")

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/login":
            return self._api_login()
        if parsed.path == "/api/payment-request":
            return self._api_payment_request()
        if parsed.path == "/api/sync-user":
            return self._api_sync_user()
        if parsed.path == "/api/user-status":
            return self._api_user_status()
        if parsed.path == "/api/admin/user":
            return self._api_admin_user()
        if parsed.path == "/api/admin/users":
            return self._api_admin_users()
        if parsed.path == "/api/admin/activate-user":
            return self._api_admin_activate_user()
        if parsed.path == "/api/admin/create-keys":
            return self._api_admin_create_keys()
        if parsed.path == "/api/admin/revoke-user":
            return self._api_admin_revoke_user()
        if parsed.path == "/api/admin/reset-hwid":
            return self._api_admin_reset_hwid()
        if parsed.path == "/api/admin/export-snapshot":
            return self._api_admin_export_snapshot()
        if parsed.path == "/api/admin/import-snapshot":
            return self._api_admin_import_snapshot()
        if parsed.path == "/api/admin/set-loader-source":
            return self._api_admin_set_loader_source()
        if parsed.path == "/api/admin/set-mod-source":
            return self._api_admin_set_mod_source()
        if parsed.path == "/api/claim-key":
            return self._api_claim_key()
        if parsed.path == "/api/loader-link":
            return self._api_loader_link()
        if parsed.path == "/api/mod-link":
            return self._api_mod_link()
        if parsed.path == "/api/mod-key":
            return self._api_mod_key()
        if parsed.path == "/admin/login":
            return self._handle_login()
        if parsed.path.startswith("/admin/payments/") and parsed.path.endswith("/approve"):
            return self._approve_payment(parsed.path)
        if parsed.path.startswith("/admin/payments/") and parsed.path.endswith("/reject"):
            return self._reject_payment(parsed.path)
        if parsed.path.startswith("/admin/users/") and parsed.path.endswith("/activate"):
            return self._activate_user(parsed.path)
        if parsed.path.startswith("/admin/users/") and parsed.path.endswith("/revoke"):
            return self._revoke_user(parsed.path)
        json_response(self, 404, {"ok": False, "error": "Not found"})

    def log_message(self, format_, *args):
        return

    def _parse_admin(self):
        cookie_header = self.headers.get("Cookie")
        if not cookie_header:
            return None
        jar = cookies.SimpleCookie()
        jar.load(cookie_header)
        token = jar.get("ownage_admin")
        if not token:
            return None
        session = admin_sessions.get(token.value)
        if not session:
            return None
        if session["expires_at"] < time.time():
            admin_sessions.pop(token.value, None)
            return None
        return session

    def _render_login(self, error_text=""):
        message = (
            f"<p style='color:#ffb0b0'>{html.escape(error_text)}</p>" if error_text else ""
        )
        body = f"""
        <div class="panel" style="max-width:420px;margin:80px auto 0">
          <h1>Admin Login</h1>
          <p>Sign in to review payments and issue keys.</p>
          {message}
          <form method="post" action="/admin/login">
            <div class="row"><input type="password" name="password" placeholder="Password" required></div>
            <div class="row" style="margin-top:12px"><button type="submit">Login</button></div>
          </form>
        </div>
        """
        markup = page_template("Admin Login", body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(markup)))
        self.end_headers()
        self.wfile.write(markup)

    def _handle_login(self):
        form = read_form(self)
        password = form.get("password", [""])[0]
        if password != ADMIN_PASSWORD:
            return self._render_login("Invalid admin credentials")
        token = secrets.token_urlsafe(24)
        admin_sessions[token] = {
            "username": "admin",
            "expires_at": time.time() + ADMIN_SESSION_TTL_SECONDS,
        }
        self.send_response(302)
        self.send_header("Location", "/admin")
        self.send_header("Set-Cookie", f"ownage_admin={token}; HttpOnly; Path=/")
        self.end_headers()

    def _logout(self):
        session = self._parse_admin()
        if session:
            to_delete = [
                token for token, current in admin_sessions.items() if current is session
            ]
            for token in to_delete:
                admin_sessions.pop(token, None)
        self.send_response(302)
        self.send_header("Location", "/admin/login")
        self.send_header("Set-Cookie", "ownage_admin=; Max-Age=0; Path=/")
        self.end_headers()

    def _render_dashboard(self, parsed):
        session = self._parse_admin()
        if not session:
            return redirect(self, "/admin/login")

        query = parse_qs(parsed.query)
        telegram_filter = query.get("telegram_id", [""])[0].strip()
        payments = storage.get_pending_payments(telegram_filter or None)
        users = storage.list_users(telegram_filter or None)

        payment_rows = []
        for payment in payments:
            actions = ""
            if payment["status"] == "pending":
                actions = f"""
                <form class="inline" method="post" action="/admin/payments/{payment['id']}/approve">
                  <button type="submit">Approve</button>
                </form>
                <form class="inline" method="post" action="/admin/payments/{payment['id']}/reject">
                  <button type="submit" class="danger">Reject</button>
                </form>
                """
            payment_rows.append(
                f"""
                <tr>
                  <td>{payment['id']}</td>
                  <td>{html.escape(payment['telegram_id'])}</td>
                  <td>{html.escape(payment.get('telegram_username') or '-')}</td>
                  <td>{html.escape(payment['amount'])}</td>
                  <td>{html.escape(payment['proof_text'])}</td>
                  <td>{html.escape(payment['status'])}</td>
                  <td>{html.escape(payment.get('issued_key') or '-')}</td>
                  <td>{actions or '-'}</td>
                </tr>
                """
            )

        user_rows = []
        for user in users:
            user_actions = f"""
            <form class="inline" method="post" action="/admin/users/{user['telegram_id']}/activate">
              <input type="text" name="duration" placeholder="1mo / 1d / 1h / 15min" style="width:140px">
              <button type="submit">Issue/Activate</button>
            </form>
            """
            if user["license_status"] == "active":
                user_actions += f"""
                <form class="inline" method="post" action="/admin/users/{user['telegram_id']}/revoke">
                  <button type="submit" class="danger">Revoke</button>
                </form>
                """
            user_rows.append(
                f"""
                <tr>
                  <td>{user['id']}</td>
                  <td>{html.escape(user['telegram_id'])}</td>
                  <td>{html.escape(user.get('telegram_username') or '-')}</td>
                  <td>{html.escape(user.get('license_key') or '-')}</td>
                  <td>{html.escape(user['license_status'])}</td>
                  <td>{html.escape(user.get('expires_at') or '-')}</td>
                  <td>{html.escape(user.get('bound_device_name') or '-')}</td>
                  <td>{html.escape(user.get('bound_device_id') or '-')}</td>
                  <td>{html.escape(user.get('last_device_name') or '-')}</td>
                  <td>{html.escape(user.get('last_login_at') or '-')}</td>
                  <td>{user_actions}</td>
                </tr>
                """
            )

        body = f"""
        <div class="panel">
          <div class="row" style="justify-content:space-between">
            <div>
              <h1>Admin Panel</h1>
              <p>Payment review, key issuing, and Telegram checks by ID or username.</p>
            </div>
            <div><a href="/admin/logout">Logout</a></div>
          </div>
          <form method="get" action="/admin" class="row">
            <input type="text" name="telegram_id" value="{html.escape(telegram_filter)}" placeholder="Filter by Telegram ID or username">
            <button type="submit">Search</button>
          </form>
        </div>
        <div class="panel">
          <h2>Payment Requests</h2>
          <p class="small">Approve a request to issue or reuse a key for the Telegram account.</p>
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Telegram ID</th>
                <th>Username</th>
                <th>Amount</th>
                <th>Proof</th>
                <th>Status</th>
                <th>Issued Key</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>{''.join(payment_rows) or '<tr><td colspan="8">No payment requests</td></tr>'}</tbody>
          </table>
        </div>
        <div class="panel">
          <h2>Users</h2>
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Telegram ID</th>
                <th>Username</th>
                <th>Key</th>
                <th>Status</th>
                <th>Expires At</th>
                <th>Bound Device</th>
                <th>Bound Device ID</th>
                <th>Last Device</th>
                <th>Last Login</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>{''.join(user_rows) or '<tr><td colspan="11">No users</td></tr>'}</tbody>
          </table>
        </div>
        """
        markup = page_template("Admin Panel", body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(markup)))
        self.end_headers()
        self.wfile.write(markup)

    def _approve_payment(self, path):
        session = self._parse_admin()
        if not session:
            return redirect(self, "/admin/login")
        payment_id = int(path.split("/")[3])
        try:
            storage.approve_payment(payment_id, session["username"])
        except ValueError:
            pass
        redirect(self, "/admin")

    def _reject_payment(self, path):
        session = self._parse_admin()
        if not session:
            return redirect(self, "/admin/login")
        payment_id = int(path.split("/")[3])
        try:
            storage.reject_payment(payment_id, session["username"])
        except ValueError:
            pass
        redirect(self, "/admin")

    def _activate_user(self, path):
        session = self._parse_admin()
        if not session:
            return redirect(self, "/admin/login")
        telegram_id = path.split("/")[3]
        user = storage.get_user_by_telegram_id(telegram_id)
        username = user.get("telegram_username") if user else ""
        form = read_form(self)
        duration = form.get("duration", [""])[0].strip()
        try:
            storage.activate_user(
                telegram_id,
                username,
                session["username"],
                duration_text=duration or None,
            )
        except ValueError:
            pass
        redirect(self, "/admin")

    def _revoke_user(self, path):
        session = self._parse_admin()
        if not session:
            return redirect(self, "/admin/login")
        telegram_id = path.split("/")[3]
        try:
            storage.revoke_user(telegram_id)
        except ValueError:
            pass
        redirect(self, "/admin")

    def _api_login(self):
        payload = read_json(self)
        license_key = (payload.get("key") or "").strip().upper()
        device_name = (payload.get("device_name") or "unknown-device").strip()
        device_id = (payload.get("device_id") or device_name.lower()).strip()
        if not license_key:
            return json_response(self, 400, {"ok": False, "error": "Key is required"})
        user, error_text = storage.validate_license(license_key, device_name, device_id)
        if error_text:
            return json_response(self, 403, {"ok": False, "error": error_text})
        json_response(
            self,
            200,
            {
                "ok": True,
                "user": {
                    "telegram_id": user["telegram_id"],
                    "telegram_username": user.get("telegram_username"),
                    "license_key": user.get("license_key"),
                    "license_status": user.get("license_status"),
                    "approved_at": user.get("approved_at"),
                    "expires_at": user.get("expires_at"),
                },
            },
        )

    def _api_payment_request(self):
        payload = read_json(self)
        telegram_id = str(payload.get("telegram_id") or "").strip()
        telegram_username = str(payload.get("telegram_username") or "").strip()
        amount = str(payload.get("amount") or "").strip()
        proof_text = str(payload.get("proof_text") or "").strip()
        if not telegram_id or not amount or not proof_text:
            return json_response(
                self,
                400,
                {"ok": False, "error": "telegram_id, amount and proof_text are required"},
            )
        payment_id = storage.create_payment_request(
            telegram_id=telegram_id,
            telegram_username=telegram_username,
            amount=amount,
            proof_text=proof_text,
        )
        json_response(self, 201, {"ok": True, "payment_id": payment_id})

    def _api_sync_user(self):
        payload = read_json(self)
        telegram_id = str(payload.get("telegram_id") or "").strip()
        telegram_username = str(payload.get("telegram_username") or "").strip()
        if not telegram_id:
            return json_response(self, 400, {"ok": False, "error": "telegram_id is required"})
        storage.upsert_telegram_user(telegram_id, telegram_username or None)
        user = storage.get_user_by_telegram_id(telegram_id)
        json_response(self, 200, {"ok": True, "user": user})

    def _api_user_status(self):
        payload = read_json(self)
        telegram_id = str(payload.get("telegram_id") or "").strip()
        if not telegram_id:
            return json_response(self, 400, {"ok": False, "error": "telegram_id is required"})
        user = storage.get_user_by_telegram_id(telegram_id)
        if not user:
            storage.upsert_telegram_user(telegram_id, None)
            user = storage.get_user_by_telegram_id(telegram_id)
        user = normalize_user_subscription_status(user)
        latest_payment = storage.get_latest_payment(telegram_id)
        json_response(
            self,
            200,
            {
                "ok": True,
                "user": user,
                "latest_payment": latest_payment,
            },
        )

    def _api_admin_user(self):
        payload = read_json(self)
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        target = str(payload.get("telegram_id") or payload.get("telegram_username") or payload.get("target") or "").strip()
        if not target:
            return json_response(self, 400, {"ok": False, "error": "target is required"})
        user = storage.get_user(target)
        latest_payment = storage.get_latest_payment(user["telegram_id"]) if user else None
        return json_response(self, 200, {"ok": True, "user": user, "latest_payment": latest_payment})

    def _api_admin_users(self):
        payload = read_json(self)
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        query = str(payload.get("query") or "").strip()
        users = storage.list_users(query or None)
        return json_response(self, 200, {"ok": True, "users": users})

    def _api_admin_activate_user(self):
        payload = read_json(self)
        admin_telegram_id = payload.get("admin_telegram_id")
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        duration = str(payload.get("duration") or "").strip()
        target = str(payload.get("telegram_id") or payload.get("telegram_username") or payload.get("target") or "").strip()
        if not target:
            return json_response(self, 400, {"ok": False, "error": "target is required"})
        user = storage.get_user(target)
        if user:
            key = storage.activate_user(
                user["telegram_id"],
                user.get("telegram_username") or "",
                str(admin_telegram_id),
                duration_text=duration or None,
            )
        else:
            telegram_id = str(payload.get("telegram_id") or "").strip()
            telegram_username = str(payload.get("telegram_username") or "").strip()
            if not telegram_id:
                return json_response(self, 404, {"ok": False, "error": "User not found"})
            key = storage.activate_user(
                telegram_id,
                telegram_username,
                str(admin_telegram_id),
                duration_text=duration or None,
            )
        return json_response(self, 200, {"ok": True, "license_key": key})

    def _api_admin_create_keys(self):
        payload = read_json(self)
        admin_telegram_id = payload.get("admin_telegram_id")
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        count = payload.get("count")
        duration = str(payload.get("duration") or "").strip()
        try:
            result = storage.create_license_keys(
                count=count,
                duration_text=duration or None,
                created_by=str(admin_telegram_id or ""),
            )
        except ValueError as exc:
            return json_response(self, 400, {"ok": False, "error": str(exc)})
        return json_response(
            self,
            200,
            {
                "ok": True,
                "keys": result["keys"],
                "expires_at": result["expires_at"],
            },
        )

    def _api_admin_revoke_user(self):
        payload = read_json(self)
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        target = str(payload.get("telegram_id") or payload.get("telegram_username") or payload.get("target") or "").strip()
        if not target:
            return json_response(self, 400, {"ok": False, "error": "target is required"})
        try:
            storage.revoke_user_for_query(target)
        except ValueError as exc:
            return json_response(self, 404, {"ok": False, "error": str(exc)})
        return json_response(self, 200, {"ok": True})

    def _api_admin_reset_hwid(self):
        payload = read_json(self)
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        target = str(payload.get("telegram_id") or payload.get("telegram_username") or payload.get("target") or "").strip()
        if not target:
            return json_response(self, 400, {"ok": False, "error": "target is required"})
        try:
            user = storage.reset_user_hwid(target)
        except ValueError as exc:
            return json_response(self, 404, {"ok": False, "error": str(exc)})
        return json_response(self, 200, {"ok": True, "user": user})

    def _api_admin_export_snapshot(self):
        payload = read_json(self)
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        snapshot = storage.export_snapshot()
        return json_response(self, 200, {"ok": True, "snapshot": snapshot})

    def _api_admin_import_snapshot(self):
        payload = read_json(self)
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        snapshot = payload.get("snapshot")
        if not isinstance(snapshot, dict):
            return json_response(self, 400, {"ok": False, "error": "snapshot is required"})
        result = storage.import_snapshot(snapshot)
        return json_response(
            self,
            200,
            {
                "ok": True,
                "restored_users": result["restored_users"],
                "restored_keys": result["restored_keys"],
            },
        )

    def _api_admin_set_loader_source(self):
        payload = read_json(self)
        admin_telegram_id = payload.get("admin_telegram_id")
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        source_url = str(payload.get("source_url") or "").strip()
        file_name = str(payload.get("file_name") or "").strip() or None
        if not source_url:
            return json_response(self, 400, {"ok": False, "error": "source_url is required"})
        try:
            fetch_loader_binary(source_url)
            loader_source = storage.set_loader_source(
                source_url=source_url,
                file_name=file_name,
                updated_by=str(admin_telegram_id or ""),
            )
        except (ValueError, RuntimeError) as exc:
            return json_response(self, 400, {"ok": False, "error": str(exc)})
        return json_response(self, 200, {"ok": True, "loader_source": loader_source})

    def _api_admin_set_mod_source(self):
        payload = read_json(self)
        admin_telegram_id = payload.get("admin_telegram_id")
        if not self._is_admin_request(payload):
            return json_response(self, 403, {"ok": False, "error": "Admin access denied"})
        source_url = str(payload.get("source_url") or "").strip()
        file_name = str(payload.get("file_name") or "").strip() or None
        key_b64 = str(payload.get("key_b64") or "").strip()
        nonce_b64 = str(payload.get("nonce_b64") or "").strip()
        plaintext_sha256 = str(payload.get("plaintext_sha256") or "").strip()
        ciphertext_sha256 = str(payload.get("ciphertext_sha256") or "").strip()
        plaintext_size = payload.get("plaintext_size")
        ciphertext_size = payload.get("ciphertext_size")
        if not source_url:
            return json_response(self, 400, {"ok": False, "error": "source_url is required"})
        try:
            mod_source = storage.set_mod_source(
                source_url=source_url,
                file_name=file_name,
                key_b64=key_b64,
                nonce_b64=nonce_b64,
                plaintext_sha256=plaintext_sha256,
                ciphertext_sha256=ciphertext_sha256,
                plaintext_size=plaintext_size,
                ciphertext_size=ciphertext_size,
                updated_by=str(admin_telegram_id or ""),
            )
        except ValueError as exc:
            return json_response(self, 400, {"ok": False, "error": str(exc)})
        return json_response(self, 200, {"ok": True, "mod_source": mod_source})

    def _api_claim_key(self):
        payload = read_json(self)
        telegram_id = str(payload.get("telegram_id") or "").strip()
        telegram_username = str(payload.get("telegram_username") or "").strip()
        license_key = str(payload.get("license_key") or "").strip()
        if not telegram_id or not license_key:
            return json_response(
                self,
                400,
                {"ok": False, "error": "telegram_id and license_key are required"},
            )
        try:
            user = storage.claim_license_key(
                telegram_id=telegram_id,
                telegram_username=telegram_username,
                license_key=license_key,
            )
        except ValueError as exc:
            return json_response(self, 400, {"ok": False, "error": str(exc)})
        return json_response(self, 200, {"ok": True, "user": user})

    def _api_loader_link(self):
        payload = read_json(self)
        telegram_id = str(payload.get("telegram_id") or "").strip()
        device_id = str(payload.get("device_id") or "").strip()
        if not telegram_id:
            return json_response(self, 400, {"ok": False, "error": "telegram_id is required"})
        user = storage.get_user_by_telegram_id(telegram_id)
        if not is_subscription_active(user):
            return json_response(self, 403, {"ok": False, "error": "Active subscription is required"})
        loader_source = storage.get_loader_source()
        if not loader_source or not loader_source.get("source_url"):
            return json_response(self, 404, {"ok": False, "error": "Loader source is not configured"})
        token_info = storage.create_download_token(
            telegram_id=telegram_id,
            resource_type="loader",
            file_name=loader_source.get("file_name") or "OwnageLoader.exe",
            ttl_seconds=300,
            device_id=device_id or None,
        )
        download_url = f"{self._request_base_url()}/api/download/loader?token={token_info['token']}"
        if device_id:
            download_url += f"&device_id={quote(device_id)}"
        return json_response(
            self,
            200,
            {
                "ok": True,
                "download_url": download_url,
                "issued_at": token_info["created_at"],
                "expires_at": token_info["expires_at"],
                "expires_at_text": "5 минут с момента выдачи ссылки",
                "expires_at_utc": token_info["expires_at"],
                "ttl_seconds": 300,
                "file_name": loader_source.get("file_name") or "OwnageLoader.exe",
            },
        )

    def _api_mod_link(self):
        payload = read_json(self)
        license_key = str(payload.get("key") or "").strip()
        device_name = str(payload.get("device_name") or "").strip()
        device_id = str(payload.get("device_id") or "").strip()
        if not license_key or not device_name or not device_id:
            return json_response(
                self,
                400,
                {"ok": False, "error": "key, device_name and device_id are required"},
            )
        user, error_text = storage.validate_license(
            license_key=license_key,
            device_name=device_name,
            device_id=device_id,
        )
        if error_text:
            return json_response(self, 403, {"ok": False, "error": error_text})
        mod_source = get_effective_mod_source()
        if not mod_source_is_configured(mod_source):
            return json_response(self, 404, {"ok": False, "error": "Mod source is not configured"})
        blob_token_info = storage.create_download_token(
            telegram_id=user["telegram_id"],
            resource_type="mod_blob",
            file_name=mod_source.get("download_name") or "ownage-client.enc",
            ttl_seconds=300,
            device_id=device_id,
        )
        key_token_info = storage.create_download_token(
            telegram_id=user["telegram_id"],
            resource_type="mod_key",
            file_name=mod_source.get("file_name") or "ownage-client.jar",
            ttl_seconds=300,
            device_id=device_id,
        )
        download_url = f"{self._request_base_url()}/api/download/mod?token={blob_token_info['token']}&device_id={quote(device_id)}"
        return json_response(
            self,
            200,
            {
                "ok": True,
                "download_url": download_url,
                "issued_at": blob_token_info["created_at"],
                "expires_at": blob_token_info["expires_at"],
                "ttl_seconds": 300,
                "key_token": key_token_info["token"],
                "file_name": mod_source.get("file_name") or "ownage-client.jar",
                "ciphertext_sha256": mod_source.get("ciphertext_sha256"),
                "plaintext_sha256": mod_source.get("plaintext_sha256"),
                "ciphertext_size": mod_source.get("ciphertext_size"),
                "plaintext_size": mod_source.get("plaintext_size"),
            },
        )

    def _api_mod_key(self):
        payload = read_json(self)
        license_key = str(payload.get("key") or "").strip()
        device_name = str(payload.get("device_name") or "").strip()
        device_id = str(payload.get("device_id") or "").strip()
        key_token = str(payload.get("key_token") or "").strip()
        ciphertext_sha256 = str(payload.get("ciphertext_sha256") or "").strip()
        if not license_key or not device_name or not device_id or not key_token or not ciphertext_sha256:
            return json_response(
                self,
                400,
                {
                    "ok": False,
                    "error": "key, device_name, device_id, key_token and ciphertext_sha256 are required",
                },
            )
        user, error_text = storage.validate_license(
            license_key=license_key,
            device_name=device_name,
            device_id=device_id,
        )
        if error_text:
            return json_response(self, 403, {"ok": False, "error": error_text})
        try:
            normalized_ciphertext_sha256 = normalize_sha256_hex(ciphertext_sha256, "ciphertext_sha256")
        except ValueError as exc:
            return json_response(self, 400, {"ok": False, "error": str(exc)})

        token_row = storage.consume_download_token(
            key_token,
            "mod_key",
            client_ip=self._client_ip(),
            device_id=device_id,
        )
        if not token_row:
            return json_response(self, 403, {"ok": False, "error": "Key token is invalid or expired"})
        if str(token_row.get("telegram_id") or "").strip() != str(user.get("telegram_id") or "").strip():
            return json_response(self, 403, {"ok": False, "error": "Key token does not belong to this user"})

        mod_source = get_effective_mod_source()
        if not mod_source_is_configured(mod_source):
            return json_response(self, 404, {"ok": False, "error": "Mod source is not configured"})
        if normalized_ciphertext_sha256 != mod_source.get("ciphertext_sha256"):
            return json_response(self, 409, {"ok": False, "error": "Encrypted mod hash mismatch"})

        return json_response(
            self,
            200,
            {
                "ok": True,
                "algorithm": mod_source.get("algorithm") or "aes-256-gcm",
                "file_name": mod_source.get("file_name") or "ownage-client.jar",
                "key_b64": mod_source.get("key_b64"),
                "nonce_b64": mod_source.get("nonce_b64"),
                "plaintext_sha256": mod_source.get("plaintext_sha256"),
                "plaintext_size": mod_source.get("plaintext_size"),
            },
        )

    def _api_download_loader(self, parsed):
        query = parse_qs(parsed.query)
        token = query.get("token", [""])[0].strip()
        device_id = query.get("device_id", [""])[0].strip()
        if not token:
            return json_response(self, 400, {"ok": False, "error": "token is required"})
        token_row = storage.consume_download_token(
            token,
            "loader",
            client_ip=self._client_ip(),
            device_id=device_id or None,
            bind_client=True,
        )
        if not token_row:
            return json_response(self, 403, {"ok": False, "error": "Download token is invalid or expired"})
        loader_source = storage.get_loader_source()
        if not loader_source or not loader_source.get("source_url"):
            return json_response(self, 404, {"ok": False, "error": "Loader source is not configured"})

        file_name = str(token_row.get("file_name") or loader_source.get("file_name") or "OwnageLoader.exe").strip() or "OwnageLoader.exe"
        try:
            payload, content_type = fetch_loader_binary(loader_source["source_url"])
        except RuntimeError as exc:
            try:
                payload, content_type = load_local_loader_binary()
            except RuntimeError as fallback_exc:
                return json_response(
                    self,
                    502,
                    {
                        "ok": False,
                        "error": f"{exc}. Local fallback also failed: {fallback_exc}",
                    },
                )

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{file_name.replace(chr(34), "")}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _api_download_mod(self, parsed):
        query = parse_qs(parsed.query)
        token = query.get("token", [""])[0].strip()
        device_id = query.get("device_id", [""])[0].strip()
        if not token:
            return json_response(self, 400, {"ok": False, "error": "token is required"})
        token_row = storage.consume_download_token(
            token,
            "mod_blob",
            client_ip=self._client_ip(),
            device_id=device_id or None,
        )
        if not token_row:
            return json_response(self, 403, {"ok": False, "error": "Download token is invalid or expired"})
        mod_source = get_effective_mod_source()
        if not mod_source_is_configured(mod_source):
            return json_response(self, 404, {"ok": False, "error": "Mod source is not configured"})
        file_name = str(token_row.get("file_name") or mod_source.get("download_name") or "ownage-client.enc").strip() or "ownage-client.enc"
        local_path = str(mod_source.get("local_path") or "").strip()
        if local_path:
            blob_path = Path(local_path)
            if not blob_path.is_file():
                return json_response(self, 404, {"ok": False, "error": "Local mod blob is missing"})
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{file_name.replace(chr(34), "")}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(blob_path.stat().st_size))
            self.end_headers()
            with blob_path.open("rb") as blob_file:
                while True:
                    chunk = blob_file.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            return

        request = Request(
            str(mod_source["source_url"]).strip(),
            headers={"User-Agent": "OwnageBackend/1.0"},
        )
        try:
            upstream = urlopen(request, timeout=90)
        except HTTPError as exc:
            return json_response(self, 502, {"ok": False, "error": f"Upstream mod host returned HTTP {exc.code}"})
        except URLError as exc:
            return json_response(self, 502, {"ok": False, "error": f"Failed to reach mod host: {exc.reason}"})

        content_type = upstream.headers.get("Content-Type") or "application/octet-stream"
        content_length = upstream.headers.get("Content-Length")

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{file_name.replace(chr(34), "")}"')
        self.send_header("Cache-Control", "no-store")
        if content_length:
            self.send_header("Content-Length", content_length)
        self.end_headers()
        try:
            while True:
                chunk = upstream.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        finally:
            upstream.close()

    def _request_base_url(self):
        forwarded_proto = str(self.headers.get("X-Forwarded-Proto") or "").strip()
        if not forwarded_proto:
            forwarded_proto = "https" if self.headers.get("CF-Visitor") else "http"
        host = str(self.headers.get("Host") or "").strip()
        return f"{forwarded_proto}://{host}" if host else f"{forwarded_proto}://localhost:{API_PORT}"

    def _client_ip(self):
        cf_ip = str(self.headers.get("CF-Connecting-IP") or "").strip()
        if cf_ip:
            return cf_ip
        forwarded_for = str(self.headers.get("X-Forwarded-For") or "").strip()
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()
        return str(self.client_address[0] if self.client_address else "").strip() or None

    def _is_admin_telegram(self, telegram_id):
        return str(telegram_id or "").strip() in {str(item) for item in ADMIN_TELEGRAM_IDS}

    def _is_admin_request(self, payload):
        return self._is_admin_telegram(payload.get("admin_telegram_id"))


def run():
    server = ThreadingHTTPServer((API_HOST, API_PORT), OwnageHandler)
    print(f"Ownage backend listening on http://{API_HOST}:{API_PORT}")
    server.serve_forever()


if __name__ == "__main__":
    run()
