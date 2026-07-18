# Ownage Loader

Project layout:

- `app_native.cpp` - native C++ loader for Windows
- `backend.py` - backend with keys, device binding, and admin panel
- `bot.py` - Telegram bot for key distribution
- `host_app.py` - combined entrypoint for Amvera
- `amvera.yaml` - deploy config
- `cloudflare_worker.js` - Cloudflare Worker webhook bot for Telegram
- `wrangler.toml.example` - example Cloudflare Worker config
- `build_native_exe.bat` - native loader build script

## Loader Flow

The loader no longer injects into an already running Minecraft process.

Current flow:

1. User logs into the native loader with a license key.
2. Backend validates the key and binds it to a single device ID.
3. Loader asks the backend for a one-time download link to the encrypted mod blob plus a separate one-time key token.
4. Backend validates the device again, creates both short-lived tokens, downloads the configured encrypted mod source, and streams it through the one-time link.
5. Loader verifies the encrypted blob SHA-256, requests the AES-256-GCM key and nonce through the one-time key token, decrypts locally, verifies the plaintext SHA-256, and only then restores the runtime jar in `%TEMP%`.
6. The temporary jar is linked into `.minecraft\\mods`.
7. Loader waits for the next Minecraft launch.
8. After Minecraft closes, the temporary runtime mod is removed.

## Device Binding

`backend.py` stores:

- `bound_device_id`
- `bound_device_name`
- `last_device_id`
- `last_device_name`

A key is bound on first successful login and cannot be reused on another device ID.

## Environment Variables

- `OWNAGE_API_BASE_URL` - backend or worker base URL for the loader
- `OWNAGE_API_HOST` - optional local backend host override
- `OWNAGE_API_PORT` - optional local backend port override
- `OWNAGE_PUBLIC_API_BASE_URL` - public fallback API base URL
- `OWNAGE_API_ALLOW_WORKER_FALLBACK` - `0` or `1`
- `OWNAGE_BOT_TOKEN` - Telegram bot token
- `OWNAGE_ADMIN_IDS` - comma-separated Telegram admin IDs
- `OWNAGE_CARD_NUMBER` - payment card number
- `OWNAGE_CARD_HOLDER` - payment receiver name
- `OWNAGE_PAYMENT_INSTRUCTIONS` - payment instructions text
- `OWNAGE_ADMIN_PASSWORD` - admin panel password
- `OWNAGE_DB_PATH` - SQLite database path
- `OWNAGE_DATA_DIR` - persistent storage directory
- `OWNAGE_BOT_STORAGE_DIR` - directory for distributed loader files
- `OWNAGE_TELEGRAM_PROXY_URL` - optional Telegram proxy URL for `bot.py`
- `OWNAGE_BACKEND_PROXY_MODE` - set to `worker` to route `bot.py` backend requests through Cloudflare Worker
- `OWNAGE_BACKEND_PROXY_SECRET` - optional shared secret for the worker backend proxy
- `PORT` - port assigned by Amvera

Recommended Amvera values:

- `OWNAGE_DATA_DIR=/data`
- `OWNAGE_API_ALLOW_WORKER_FALLBACK=0`

## Local Run

Backend:

```bat
python backend.py
```

Bot:

```bat
python bot.py
```

If Telegram is blocked in your country and you still want to run `bot.py` directly, set `OWNAGE_TELEGRAM_PROXY_URL` first.

Examples:

```bat
set OWNAGE_TELEGRAM_PROXY_URL=http://127.0.0.1:8080
python bot.py
```

```bat
set OWNAGE_TELEGRAM_PROXY_URL=socks5://127.0.0.1:1080
python bot.py
```

```bat
set OWNAGE_TELEGRAM_PROXY_URL=socks5://login:password@127.0.0.1:1080
python bot.py
```

Notes:

- `http://` and `https://` work through Python's standard proxy handler
- `socks5://` and `socks5h://` require `PySocks`, which is already listed in `requirements.txt`
- Telegram client MTProto proxy settings are not reused automatically by `bot.py`; you must provide the proxy URL explicitly
- On PythonAnywhere Free, Telegram can work through `http://proxy.server:3128`, but direct access to your custom backend may still be blocked. In that case, use the Cloudflare Worker proxy mode below.

## Cloudflare Bot Deploy

`bot.py` is a polling bot for local servers and Python hosting.

For Cloudflare, use the webhook worker in [cloudflare_worker.js](C:/Users/dark2/Desktop/OwnageLoader/cloudflare_worker.js) with:

- `KV` for pending chat actions
- `Render backend` as the source of subscription and key data
- external direct file storage for the loader and encrypted mod sources, for example Yandex Disk direct download URLs

Admin flow:

- `/setloader` stores the loader source URL in the backend
- `/setmod` stores the encrypted mod source URL and decryption metadata in the backend
- the backend keeps both raw source URLs hidden from users
- when a subscribed user asks for the loader, the bot requests a short-lived one-time backend link
- the backend downloads the loader from the configured source and streams it to the user through the temporary link
- when the loader logs in, it requests a short-lived one-time mod link and a separate short-lived decryption token instead of carrying the mod inside `loader.exe`

### Encrypting The Mod

Use [tools/encrypt_mod.py](C:/Users/dark2/Desktop/OwnageLoader/tools/encrypt_mod.py) to turn a plain `.jar` into an encrypted blob before uploading it to Yandex Disk:

```bat
python tools\encrypt_mod.py "C:\path\to\OwnageMod.jar" --source-url "https://downloader.disk.yandex.ru/your-direct-link"
```

The script prints:

- the encrypted output file path
- `key_b64` and `nonce_b64`
- plaintext and ciphertext SHA-256 hashes
- sizes for both files
- a ready-to-paste `/setmod` payload line

Upload the generated `.enc` file to Yandex Disk, get its direct link, then either rerun the script with `--source-url` or assemble the admin payload manually.

`/setmod` now expects 8 fields separated by `|`:

```text
SOURCE_URL | FILE_NAME | KEY_B64 | NONCE_B64 | PLAINTEXT_SHA256 | CIPHERTEXT_SHA256 | PLAINTEXT_SIZE | CIPHERTEXT_SIZE
```

Example:

```text
https://downloader.disk.yandex.ru/example | ownage-client.jar | BASE64_KEY | BASE64_NONCE | PLAINTEXT_SHA256 | CIPHERTEXT_SHA256 | 123456 | 123472
```

### 1. Install Wrangler

```bat
npm install -g wrangler
wrangler login
```

### 2. Create Cloudflare storage

```bat
wrangler kv namespace create OWNAGE_BOT_STATE
```

Copy the returned KV namespace id into `wrangler.toml` based on [wrangler.toml.example](C:/Users/dark2/Desktop/OwnageLoader/wrangler.toml.example).

### 3. Create `wrangler.toml`

Copy `wrangler.toml.example` to `wrangler.toml` and set:

- `name`
- `OWNAGE_WORKER_URL`
- `OWNAGE_API_BASE_URL`
- `OWNAGE_ADMIN_IDS`
- your real KV namespace id

### 4. Set secrets

```bat
wrangler secret put OWNAGE_BOT_TOKEN
wrangler secret put TELEGRAM_WEBHOOK_SECRET
wrangler secret put OWNAGE_WEBHOOK_SETUP_SECRET
```

Optional:

```bat
wrangler secret put OWNAGE_CARD_NUMBER
wrangler secret put OWNAGE_CARD_HOLDER
wrangler secret put OWNAGE_PAYMENT_INSTRUCTIONS
wrangler secret put OWNAGE_BACKEND_PROXY_SECRET
```

### 5. Deploy the worker

```bat
wrangler deploy
```

### 6. Set Telegram webhook

After deploy, call the worker endpoint once:

```bat
curl -X POST "https://ownage-cloudflare-bot.vasev28042011.workers.dev/telegram/set-webhook" ^
  -H "x-ownage-admin-secret: YOUR_SETUP_SECRET"
```

If you set `TELEGRAM_WEBHOOK_SECRET`, the worker will also verify Telegram webhook requests automatically.

### PythonAnywhere Backend Proxy

If PythonAnywhere can reach Telegram but cannot reach your Render backend, run `bot.py` through the worker proxy:

```bash
export OWNAGE_TELEGRAM_PROXY_URL=http://proxy.server:3128
export OWNAGE_API_BASE_URL=https://ownage-cloudflare-bot.vasev28042011.workers.dev
export OWNAGE_BACKEND_PROXY_MODE=worker
export OWNAGE_BACKEND_PROXY_SECRET=your_shared_secret
python bot.py
```

Set the same secret in Cloudflare:

```bat
wrangler secret put OWNAGE_BACKEND_PROXY_SECRET
```

## Why Keys Disappear After Restart

This is not caused by the Telegram bot code.

`backend.py` stores license keys in local `SQLite`:

- `OWNAGE_DB_PATH`
- or `OWNAGE_DATA_DIR/ownage.db`

If your backend runs on `Render Free`, Render uses an ephemeral filesystem. After restart, redeploy, or idle spin-down, local files are lost, including `ownage.db`.

To keep the keys database:

1. Move the backend to a paid Render web service.
2. Attach a persistent disk.
3. Mount it to `/data`.
4. Set `OWNAGE_DATA_DIR=/data`.

If the backend stays on `Render Free`, the key database will reset after restarts and no bot-side patch will stop that.

## Build Native Loader

```bat
build_native_exe.bat
```

Before building, install Python dependencies if you plan to use the encryption tool:

```bat
pip install -r requirements.txt
```

## Deploy

1. Push the repository.
2. Connect it in `Amvera`.
3. Set environment variables.
4. Let `Amvera` start `host_app.py` through `amvera.yaml`.

## Updating

For backend and bot updates:

1. Change code locally.
2. Commit changes.
3. Push changes.
4. Let the platform redeploy.

If you need to update the distributed loader binary, upload the new build to your external storage and run `/setloader` with the new direct URL.
