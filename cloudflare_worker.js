const USER_KEYBOARD = {
  keyboard: [[{ text: "Купить" }, { text: "Статус" }], [{ text: "Лоудер" }, { text: "Активировать ключ" }]],
  resize_keyboard: true,
};

const START_TEXT =
  "Ownage - перспективный гост клиент для легитной игры. Здесь можно активировать ключ, проверить статус и получить актуальный лоудер.";

function tariffsText(env) {
  return (
    env.OWNAGE_PAYMENT_INSTRUCTIONS ||
    "На данный момент оплата принимается только на FunPay.\n\n" +
      "Тарифы Ownage:\n" +
      "30 days - 249р\n" +
      "90 days - 499р\n" +
      "180 days - 799р\n\n" +
      "https://funpay.com/lots/offer?id=73138979 - на 30 дней\n\n" +
      "https://funpay.com/lots/offer?id=73138991 - 90 дней\n\n" +
      "https://funpay.com/lots/offer?id=73139000 - 180 дней"
  ).trim();
}

export default {
  async fetch(request, env, ctx) {
    try {
      const url = new URL(request.url);
      if (request.method === "GET" && url.pathname === "/health") {
        return json({ ok: true, service: "ownage-cloudflare-bot" });
      }
      if (request.method === "POST" && url.pathname === "/backend-proxy") {
        return handleBackendProxy(request, env);
      }
      if (request.method === "POST" && url.pathname === "/telegram/webhook") {
        return handleWebhook(request, env, ctx);
      }
      if (request.method === "POST" && url.pathname === "/telegram/set-webhook") {
        return handleSetWebhook(request, env);
      }
      return json({ ok: false, error: "Not found" }, 404);
    } catch (error) {
      return json({ ok: false, error: String(error?.message || error) }, 500);
    }
  },
};

async function handleWebhook(request, env) {
  validateWebhookSecret(request, env);
  const update = await request.json();
  const message = update?.message;
  if (!message) {
    return json({ ok: true, ignored: true });
  }
  await processMessage(message, env);
  return json({ ok: true });
}

async function handleSetWebhook(request, env) {
  const auth = request.headers.get("x-ownage-admin-secret") || "";
  if (!auth || auth !== (env.OWNAGE_WEBHOOK_SETUP_SECRET || "")) {
    return json({ ok: false, error: "Forbidden" }, 403);
  }
  const baseUrl = (env.OWNAGE_WORKER_URL || "").trim().replace(/\/+$/, "");
  if (!baseUrl) {
    return json({ ok: false, error: "OWNAGE_WORKER_URL is not configured" }, 500);
  }
  const webhookUrl = `${baseUrl}/telegram/webhook`;
  const payload = {
    url: webhookUrl,
    allowed_updates: ["message"],
  };
  if (env.TELEGRAM_WEBHOOK_SECRET) {
    payload.secret_token = env.TELEGRAM_WEBHOOK_SECRET;
  }
  const result = await telegramCall(env, "setWebhook", payload);
  return json(result);
}

async function handleBackendProxy(request, env) {
  const expectedSecret = String(env.OWNAGE_BACKEND_PROXY_SECRET || "").trim();
  if (expectedSecret) {
    const actualSecret = String(request.headers.get("x-ownage-backend-proxy-secret") || "").trim();
    if (actualSecret !== expectedSecret) {
      return json({ ok: false, error: "Forbidden" }, 403);
    }
  }

  const body = await request.json();
  const path = String(body?.path || "").trim();
  const payload = body?.payload || {};
  if (!path || !path.startsWith("/api/")) {
    return json({ ok: false, error: "Invalid backend path" }, 400);
  }

  const result = await backendCall(env, path, payload);
  return json(result);
}

function validateWebhookSecret(request, env) {
  const expected = (env.TELEGRAM_WEBHOOK_SECRET || "").trim();
  if (!expected) {
    return;
  }
  const actual = request.headers.get("x-telegram-bot-api-secret-token") || "";
  if (actual !== expected) {
    throw new Error("Invalid Telegram webhook secret");
  }
}

async function processMessage(message, env) {
  const chatId = String(message?.chat?.id || "");
  const telegramId = String(message?.from?.id || "");
  const telegramUsername = String(message?.from?.username || "");
  const text = normalizeText(message?.text);
  const document = message?.document || null;

  if (!chatId || !telegramId) {
    return;
  }

  try {
    await backendSyncUser(env, telegramId, telegramUsername);
  } catch (error) {
    console.log(`Backend sync failed for ${telegramId}: ${error.message}`);
  }

  if (await processPendingAction(chatId, telegramId, telegramUsername, text, document, message, env)) {
    return;
  }

  if (document && isAdmin(env, telegramId)) {
    await sendMessage(
      env,
      chatId,
      "Файл получен, но для обновления лоудера сначала используй /setloader.",
      USER_KEYBOARD,
    );
    return;
  }

  if (!text) {
    return;
  }

  const command = text.split(/\s+/)[0].toLowerCase();
  if (command === "/start") {
    await clearPendingAction(env, chatId);
    await sendMessage(env, chatId, START_TEXT, USER_KEYBOARD);
    return;
  }
  if (command === "/admin") {
    await clearPendingAction(env, chatId);
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await sendMessage(env, chatId, adminCommandsText(), USER_KEYBOARD);
    return;
  }
  if (command === "/lookup") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await setPendingAction(env, chatId, { type: "admin_lookup" });
    await sendMessage(env, chatId, "Отправь Telegram ID или @username пользователя.", USER_KEYBOARD);
    return;
  }
  if (command === "/activate") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await setPendingAction(env, chatId, { type: "admin_activate" });
    await sendMessage(
      env,
      chatId,
      "Отправь в одном сообщении: <id или @username> <срок>\nПример: @dark2 1d",
      USER_KEYBOARD,
    );
    return;
  }
  if (command === "/createkeys") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await setPendingAction(env, chatId, { type: "admin_create_keys" });
    await sendMessage(
      env,
      chatId,
      "Отправь в одном сообщении: <количество> <срок>\nПример: 20 1d",
      USER_KEYBOARD,
    );
    return;
  }
  if (command === "/revoke") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await setPendingAction(env, chatId, { type: "admin_revoke" });
    await sendMessage(env, chatId, "Отправь Telegram ID или @username, у кого нужно отозвать доступ.", USER_KEYBOARD);
    return;
  }
  if (command === "/backupusers") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await clearPendingAction(env, chatId);
    try {
      const result = await backendAdminExportSnapshot(env, telegramId);
      const code = await saveBackupSnapshot(env, result.snapshot || {}, telegramId);
      await sendMessage(
        env,
        chatId,
        "Снимок сохранен.\n" +
          `Код: ${code}\n` +
          `Для восстановления: /restoreusers ${code}`,
        USER_KEYBOARD,
      );
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return;
  }
  if (command === "/restoreusers") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    const parts = text.split(/\s+/, 2);
    if (parts.length === 2) {
      const backup = await loadBackupSnapshot(env, parts[1]);
      if (!backup) {
        await sendMessage(env, chatId, "Снимок не найден. Проверь код.", USER_KEYBOARD);
        return;
      }
      try {
        const result = await backendAdminImportSnapshot(env, telegramId, backup.snapshot || {});
        await clearPendingAction(env, chatId);
        await sendMessage(
          env,
          chatId,
          "Снимок восстановлен.\n" +
            `Users: ${result.restored_users || 0}\n` +
            `Keys: ${result.restored_keys || 0}`,
          USER_KEYBOARD,
        );
      } catch (error) {
        await sendMessage(env, chatId, error.message, USER_KEYBOARD);
      }
      return;
    }
    await setPendingAction(env, chatId, { type: "admin_restore_users" });
    await sendMessage(env, chatId, "Отправь код снимка вида SNAP-XXXXXXXX.", USER_KEYBOARD);
    return;
  }
  if (command === "/userlist") {
    await clearPendingAction(env, chatId);
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    try {
      const result = await backendAdminUsers(env, telegramId, "");
      const users = result.users || [];
      if (!users.length) {
        await sendMessage(env, chatId, "Пользователей нет.", USER_KEYBOARD);
        return;
      }
      const lines = users.slice(0, 100).map((user) => {
        let username = String(user.telegram_username || "").trim();
        if (!username) username = "@unknown";
        if (!username.startsWith("@")) username = `@${username}`;
        return `${username} | ${String(user.telegram_id || "-")} (id)`;
      });
      await sendMessage(env, chatId, lines.join("\n"), USER_KEYBOARD);
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return;
  }
  if (command === "/setloader") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await setPendingAction(env, chatId, { type: "admin_setloader" });
    await sendMessage(
      env,
      chatId,
      "Отправь прямую http/https ссылку на loader.exe. Можно добавить имя через |, например:\nhttps://example.com/loader.exe | Inject Client.exe",
      USER_KEYBOARD,
    );
    return;
  }
  if (command === "/setmod") {
    if (!isAdmin(env, telegramId)) {
      await sendMessage(env, chatId, "Доступ администратора запрещен.", USER_KEYBOARD);
      return;
    }
    await setPendingAction(env, chatId, { type: "admin_setmod" });
    await sendMessage(
      env,
      chatId,
      "Отправь прямую http/https ссылку на encrypted mod .jar. Можно добавить имя через |, например:\nhttps://example.com/ownage-client.jar | ownage-client.jar",
      USER_KEYBOARD,
    );
    return;
  }
  if (command === "/loader" || text === "Лоудер") {
    await handleLoader(env, chatId, telegramId, telegramUsername);
    return;
  }
  if (text === "Купить") {
    await clearPendingAction(env, chatId);
    await sendMessage(env, chatId, tariffsText(env), USER_KEYBOARD);
    return;
  }
  if (text === "Статус") {
    await handleStatus(env, chatId, telegramId, telegramUsername);
    return;
  }
  if (text === "Активировать ключ") {
    await clearPendingAction(env, chatId);
    await setPendingAction(env, chatId, { type: "user_activate_key" });
    await sendMessage(env, chatId, "Отправь ключ одним сообщением для активации.", USER_KEYBOARD);
    return;
  }
  if (command === "/cancel") {
    await clearPendingAction(env, chatId);
    await sendMessage(env, chatId, "Текущее действие отменено.", USER_KEYBOARD);
    return;
  }

  await sendMessage(env, chatId, "Неизвестная команда. Используй /start, чтобы открыть кнопки.", USER_KEYBOARD);
}

async function processPendingAction(chatId, telegramId, telegramUsername, text, document, message, env) {
  const action = await getPendingAction(env, chatId);
  if (!action) {
    return false;
  }

  if (text === "/cancel") {
    await clearPendingAction(env, chatId);
    await sendMessage(env, chatId, "Текущее действие отменено.", USER_KEYBOARD);
    return true;
  }

  if (action.type === "admin_lookup") {
    await clearPendingAction(env, chatId);
    try {
      const result = await backendAdminLookup(env, telegramId, text);
      await sendMessage(env, chatId, formatUserCard(result.user, result.latest_payment), USER_KEYBOARD);
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return true;
  }

  if (action.type === "admin_activate") {
    const parts = text.split(/\s+/, 2);
    if (parts.length !== 2) {
      await sendMessage(env, chatId, "Используй формат: <id или @username> <срок>", USER_KEYBOARD);
      return true;
    }
    try {
      const activation = await backendAdminActivate(env, telegramId, parts[0], parts[1]);
      const lookup = await backendAdminLookup(env, telegramId, parts[0]);
      await clearPendingAction(env, chatId);
      await sendMessage(
        env,
        chatId,
        "Доступ выдан.\n" +
          `Ключ: ${activation.license_key || "-"}\n` +
          `Пользователь: ${lookup.user?.telegram_id || "-"}\n` +
          `Подписка до: ${formatDate(lookup.user?.expires_at)}`,
        USER_KEYBOARD,
      );
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return true;
  }

  if (action.type === "admin_create_keys") {
    const parts = text.split(/\s+/, 2);
    if (parts.length !== 2) {
      await sendMessage(env, chatId, "Используй формат: <количество> <срок>", USER_KEYBOARD);
      return true;
    }
    try {
      const result = await backendAdminCreateKeys(env, telegramId, parts[0], parts[1]);
      await clearPendingAction(env, chatId);
      const keys = result.keys || [];
      const lines = [
        `Создано ключей: ${keys.length}`,
        result.expires_at ? `Срок: до ${formatDate(result.expires_at)}` : "Срок: без даты окончания",
        "",
        ...keys,
      ];
      await sendMessage(env, chatId, lines.join("\n"), USER_KEYBOARD);
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return true;
  }

  if (action.type === "admin_restore_users") {
    const backup = await loadBackupSnapshot(env, text);
    if (!backup) {
      await sendMessage(env, chatId, "Снимок не найден. Проверь код.", USER_KEYBOARD);
      return true;
    }
    try {
      const result = await backendAdminImportSnapshot(env, telegramId, backup.snapshot || {});
      await clearPendingAction(env, chatId);
      await sendMessage(
        env,
        chatId,
        "Снимок восстановлен.\n" +
          `Users: ${result.restored_users || 0}\n` +
          `Keys: ${result.restored_keys || 0}`,
        USER_KEYBOARD,
      );
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return true;
  }

  if (action.type === "admin_revoke") {
    await clearPendingAction(env, chatId);
    try {
      await backendAdminRevoke(env, telegramId, text);
      await sendMessage(env, chatId, "Доступ отозван.", USER_KEYBOARD);
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return true;
  }

  if (action.type === "admin_setloader") {
    const loaderSource = parseLoaderSourceInput(text);
    if (!loaderSource) {
      await sendMessage(
        env,
        chatId,
        "Нужна прямая http/https ссылка. Можно так:\nhttps://example.com/loader.exe | Inject Client.exe",
        USER_KEYBOARD,
      );
      return true;
    }
    try {
      const result = await backendAdminSetLoaderSource(
        env,
        telegramId,
        loaderSource.sourceUrl,
        loaderSource.fileName,
      );
      await clearPendingAction(env, chatId);
      const configuredName = result?.loader_source?.file_name || loaderSource.fileName || "OwnageLoader.exe";
      await sendMessage(env, chatId, `Источник лоудера сохранен.\nИмя: ${configuredName}`, USER_KEYBOARD);
    } catch (error) {
      await sendMessage(env, chatId, `Не удалось сохранить источник лоудера: ${error.message}`, USER_KEYBOARD);
    }
    return true;
  }

  if (action.type === "admin_setmod") {
    const modSource = parseModSourceInput(text);
    if (!modSource) {
      await sendMessage(
        env,
        chatId,
        "Нужна прямая http/https ссылка на .jar. Можно так:\nhttps://example.com/ownage-client.jar | ownage-client.jar",
        USER_KEYBOARD,
      );
      return true;
    }
    try {
      const result = await backendAdminSetModSource(
        env,
        telegramId,
        modSource.sourceUrl,
        modSource.fileName,
        modSource.keyB64,
        modSource.nonceB64,
        modSource.plaintextSha256,
        modSource.ciphertextSha256,
        modSource.plaintextSize,
        modSource.ciphertextSize,
      );
      await clearPendingAction(env, chatId);
      const configuredName = result?.mod_source?.file_name || modSource.fileName || "ownage-client.jar";
      await sendMessage(env, chatId, `Источник мода сохранен.\nИмя: ${configuredName}`, USER_KEYBOARD);
    } catch (error) {
      await sendMessage(env, chatId, `Не удалось сохранить источник мода: ${error.message}`, USER_KEYBOARD);
    }
    return true;
  }

  if (action.type === "user_activate_key") {
    try {
      const result = await backendClaimKey(env, telegramId, telegramUsername, text);
      const user = result.user || {};
      await clearPendingAction(env, chatId);
      await sendMessage(
        env,
        chatId,
        "Ключ активирован.\n" +
          `Ключ: ${user.license_key || "-"}\n` +
          `Подписка до: ${formatDate(user.expires_at)}`,
        USER_KEYBOARD,
      );
    } catch (error) {
      await sendMessage(env, chatId, error.message, USER_KEYBOARD);
    }
    return true;
  }

  return false;
}

async function handleStatus(env, chatId, telegramId, telegramUsername) {
  await clearPendingAction(env, chatId);
  try {
    await backendSyncUser(env, telegramId, telegramUsername);
    const status = await backendUserStatus(env, telegramId);
    await sendMessage(env, chatId, formatUserCard(status.user, status.latest_payment), USER_KEYBOARD);
  } catch (error) {
    await sendMessage(env, chatId, `Не удалось получить статус: ${error.message}`, USER_KEYBOARD);
  }
}

async function handleLoader(env, chatId, telegramId, telegramUsername) {
  await clearPendingAction(env, chatId);
  try {
    await backendSyncUser(env, telegramId, telegramUsername);
    const status = await backendUserStatus(env, telegramId);
    if (!isActiveSubscription(status.user)) {
      await sendMessage(env, chatId, "Лоудер доступен только при активной подписке.", USER_KEYBOARD);
      return;
    }
    const link = await backendLoaderLink(env, telegramId);
    if (!link?.download_url) {
      await sendMessage(env, chatId, "Лоудер пока не настроен администратором.", USER_KEYBOARD);
      return;
    }
    await sendMessage(
      env,
      chatId,
      `Твоя одноразовая ссылка на лоудер:\n${link.download_url}\n\nСсылка действует до: ${formatDate(link.expires_at)}`,
      USER_KEYBOARD,
    );
  } catch (error) {
    await sendMessage(env, chatId, `Не удалось проверить подписку: ${error.message}`, USER_KEYBOARD);
  }
}

async function backendCall(env, path, payload) {
  const baseUrl = String(env.OWNAGE_API_BASE_URL || "").trim().replace(/\/+$/, "");
  if (!baseUrl) {
    throw new Error("OWNAGE_API_BASE_URL is not configured");
  }
  const response = await fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "user-agent": "OwnageCloudflareBot/1.0",
    },
    body: JSON.stringify(payload),
  });
  const text = await response.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    throw new Error("Backend returned invalid JSON");
  }
  if (!response.ok || !data.ok) {
    throw new Error(String(data.error || text || response.statusText));
  }
  return data;
}

function backendUserStatus(env, telegramId) {
  return backendCall(env, "/api/user-status", { telegram_id: String(telegramId) });
}

function backendSyncUser(env, telegramId, telegramUsername) {
  return backendCall(env, "/api/sync-user", {
    telegram_id: String(telegramId),
    telegram_username: String(telegramUsername || "").trim(),
  });
}

function backendAdminLookup(env, adminTelegramId, target) {
  return backendCall(env, "/api/admin/user", {
    admin_telegram_id: String(adminTelegramId),
    target: String(target || "").trim(),
  });
}

function backendAdminActivate(env, adminTelegramId, target, duration) {
  const normalized = String(target || "").trim();
  const payload = {
    admin_telegram_id: String(adminTelegramId),
    target: normalized,
    duration: String(duration || "").trim(),
  };
  if (normalized.startsWith("@")) {
    payload.telegram_username = normalized;
  } else {
    payload.telegram_id = normalized;
  }
  return backendCall(env, "/api/admin/activate-user", payload);
}

function backendAdminCreateKeys(env, adminTelegramId, count, duration) {
  return backendCall(env, "/api/admin/create-keys", {
    admin_telegram_id: String(adminTelegramId),
    count: String(count || "").trim(),
    duration: String(duration || "").trim(),
  });
}

function backendAdminRevoke(env, adminTelegramId, target) {
  return backendCall(env, "/api/admin/revoke-user", {
    admin_telegram_id: String(adminTelegramId),
    target: String(target || "").trim(),
  });
}

function backendAdminUsers(env, adminTelegramId, query) {
  return backendCall(env, "/api/admin/users", {
    admin_telegram_id: String(adminTelegramId),
    query: String(query || "").trim(),
  });
}

function backendAdminExportSnapshot(env, adminTelegramId) {
  return backendCall(env, "/api/admin/export-snapshot", {
    admin_telegram_id: String(adminTelegramId),
  });
}

function backendAdminImportSnapshot(env, adminTelegramId, snapshot) {
  return backendCall(env, "/api/admin/import-snapshot", {
    admin_telegram_id: String(adminTelegramId),
    snapshot: snapshot || {},
  });
}

function backendAdminSetLoaderSource(env, adminTelegramId, sourceUrl, fileName) {
  return backendCall(env, "/api/admin/set-loader-source", {
    admin_telegram_id: String(adminTelegramId),
    source_url: String(sourceUrl || "").trim(),
    file_name: String(fileName || "").trim(),
  });
}

function backendAdminSetModSource(
  env,
  adminTelegramId,
  sourceUrl,
  fileName,
  keyB64,
  nonceB64,
  plaintextSha256,
  ciphertextSha256,
  plaintextSize,
  ciphertextSize,
) {
  return backendCall(env, "/api/admin/set-mod-source", {
    admin_telegram_id: String(adminTelegramId),
    source_url: String(sourceUrl || "").trim(),
    file_name: String(fileName || "").trim(),
    key_b64: String(keyB64 || "").trim(),
    nonce_b64: String(nonceB64 || "").trim(),
    plaintext_sha256: String(plaintextSha256 || "").trim().toLowerCase(),
    ciphertext_sha256: String(ciphertextSha256 || "").trim().toLowerCase(),
    plaintext_size: Number(plaintextSize || 0),
    ciphertext_size: Number(ciphertextSize || 0),
  });
}

function backendLoaderLink(env, telegramId) {
  return backendCall(env, "/api/loader-link", {
    telegram_id: String(telegramId || "").trim(),
  });
}

function backendClaimKey(env, telegramId, telegramUsername, licenseKey) {
  return backendCall(env, "/api/claim-key", {
    telegram_id: String(telegramId),
    telegram_username: String(telegramUsername || "").trim(),
    license_key: String(licenseKey || "").trim(),
  });
}

function isAdmin(env, telegramId) {
  const admins = String(env.OWNAGE_ADMIN_IDS || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  return admins.includes(String(telegramId || "").trim());
}

async function getPendingAction(env, chatId) {
  const raw = await env.OWNAGE_BOT_STATE.get(`pending:${chatId}`);
  return raw ? JSON.parse(raw) : null;
}

async function setPendingAction(env, chatId, action) {
  await env.OWNAGE_BOT_STATE.put(`pending:${chatId}`, JSON.stringify(action), { expirationTtl: 3600 });
}

async function clearPendingAction(env, chatId) {
  await env.OWNAGE_BOT_STATE.delete(`pending:${chatId}`);
}

function generateBackupCode() {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  let suffix = "";
  for (let index = 0; index < 8; index += 1) {
    suffix += alphabet[Math.floor(Math.random() * alphabet.length)];
  }
  return `SNAP-${suffix}`;
}

async function saveBackupSnapshot(env, snapshot, createdBy) {
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const code = generateBackupCode();
    const key = `backup:${code}`;
    const existing = await env.OWNAGE_BOT_STATE.get(key);
    if (existing) {
      continue;
    }
    const payload = {
      code,
      created_at: new Date().toISOString(),
      created_by: String(createdBy || ""),
      snapshot: snapshot || {},
    };
    await env.OWNAGE_BOT_STATE.put(key, JSON.stringify(payload));
    return code;
  }
  throw new Error("Не удалось создать код снимка");
}

async function loadBackupSnapshot(env, code) {
  const normalized = String(code || "").trim().toUpperCase();
  if (!normalized) {
    return null;
  }
  const raw = await env.OWNAGE_BOT_STATE.get(`backup:${normalized}`);
  return raw ? JSON.parse(raw) : null;
}

async function telegramCall(env, method, payload) {
  const token = String(env.OWNAGE_BOT_TOKEN || "").trim();
  if (!token) {
    throw new Error("OWNAGE_BOT_TOKEN is not configured");
  }
  const response = await fetch(`https://api.telegram.org/bot${token}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok || !data.ok) {
    throw new Error(String(data.description || response.statusText));
  }
  return data;
}

async function sendMessage(env, chatId, text, replyMarkup) {
  const payload = { chat_id: String(chatId), text: String(text || "") };
  if (replyMarkup) {
    payload.reply_markup = replyMarkup;
  }
  await telegramCall(env, "sendMessage", payload);
}

function normalizeText(text) {
  return String(text || "").trim();
}

function parseLoaderSourceInput(text) {
  const raw = String(text || "").trim();
  if (!raw) {
    return null;
  }
  const parts = raw.split("|");
  const sourceUrl = String(parts[0] || "").trim();
  if (!/^https?:\/\//i.test(sourceUrl)) {
    return null;
  }
  let fileName = "";
  if (parts.length > 1) {
    fileName = String(parts.slice(1).join("|") || "")
      .trim()
      .replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_")
      .slice(0, 120);
  }
  if (fileName && !fileName.toLowerCase().endsWith(".exe")) {
    fileName += ".exe";
  }
  return { sourceUrl, fileName: fileName || null };
}

function parseModSourceInput(text) {
  const raw = String(text || "").trim();
  if (!raw) {
    return null;
  }
  const parts = raw.split("|").map((part) => String(part || "").trim());
  if (parts.length !== 8) {
    return null;
  }
  const sourceUrl = String(parts[0] || "").trim();
  if (!/^https?:\/\//i.test(sourceUrl)) {
    return null;
  }
  let fileName = String(parts[1] || "")
    .trim()
    .replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_")
    .slice(0, 120);
  if (fileName && !fileName.toLowerCase().endsWith(".jar")) {
    fileName += ".jar";
  }
  const keyB64 = String(parts[2] || "").trim();
  const nonceB64 = String(parts[3] || "").trim();
  const plaintextSha256 = String(parts[4] || "").trim().toLowerCase();
  const ciphertextSha256 = String(parts[5] || "").trim().toLowerCase();
  const plaintextSize = Number.parseInt(String(parts[6] || "").trim(), 10);
  const ciphertextSize = Number.parseInt(String(parts[7] || "").trim(), 10);
  const sha256Pattern = /^[0-9a-f]{64}$/;
  const base64Pattern = /^[A-Za-z0-9+/=]+$/;
  if (!fileName || !keyB64 || !nonceB64) {
    return null;
  }
  if (!sha256Pattern.test(plaintextSha256) || !sha256Pattern.test(ciphertextSha256)) {
    return null;
  }
  if (!base64Pattern.test(keyB64) || !base64Pattern.test(nonceB64)) {
    return null;
  }
  if (!Number.isFinite(plaintextSize) || plaintextSize <= 0) {
    return null;
  }
  if (!Number.isFinite(ciphertextSize) || ciphertextSize <= 16) {
    return null;
  }
  return {
    sourceUrl,
    fileName,
    keyB64,
    nonceB64,
    plaintextSha256,
    ciphertextSha256,
    plaintextSize,
    ciphertextSize,
  };
}

function formatDate(value) {
  if (!value) {
    return "без срока";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  }).format(date).replace(",", " |");
}

function isActiveSubscription(user) {
  if (!user || user.license_status !== "active") {
    return false;
  }
  if (!user.expires_at) {
    return true;
  }
  const expiresAt = new Date(user.expires_at);
  return !Number.isNaN(expiresAt.getTime()) && expiresAt.getTime() > Date.now();
}

function formatUserCard(user, latestPayment) {
  if (!user) {
    return "Пользователь не найден.";
  }
  const lines = [
    `Telegram ID: ${user.telegram_id || "-"}`,
    user.telegram_username ? `Username: @${String(user.telegram_username).replace(/^@/, "")}` : "Username: -",
    `Статус: ${user.license_status || "-"}`,
    `Ключ: ${user.license_key || "-"}`,
    `Подписка до: ${formatDate(user.expires_at)}`,
    `Последний вход: ${user.last_login_at ? formatDate(user.last_login_at) : "-"}`,
    `Устройство: ${user.last_device_name || "-"}`,
  ];
  if (latestPayment) {
    lines.push(
      `Последняя заявка: #${latestPayment.id} ${latestPayment.amount} [${latestPayment.status}]`,
    );
  }
  return lines.join("\n");
}

function adminCommandsText() {
  return (
    "Команды админа:\n" +
    "/lookup - найти пользователя по ID или @username\n" +
    "/activate - выдать или продлить подписку\n" +
    "/createkeys - создать неактивированные ключи\n" +
    "/revoke - отозвать доступ\n" +
    "/backupusers - сохранить снимок базы\n" +
    "/restoreusers - восстановить снимок по коду\n" +
    "/userlist - список пользователей\n" +
    "/setloader - задать ссылку на exe лоудер\n" +
    "/setmod - задать ссылку на зашифрованный мод\n" +
    "/cancel - выйти из текущего шага\n\n" +
    "Формат выдачи подписки:\n" +
    "<id или @username> <срок>\n" +
    "Примеры:\n" +
    "8319635290 1m\n" +
    "@dark2 1d\n" +
    "@dark2 1h\n" +
    "@dark2 1min\n\n" +
    "Формат создания ключей:\n" +
    "<количество> <срок>\n" +
    "Примеры:\n" +
    "10 1d\n" +
    "50 1m"
  );
}

function json(payload, status = 200) {
  return new Response(JSON.stringify(payload, null, 2), {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
  });
}
