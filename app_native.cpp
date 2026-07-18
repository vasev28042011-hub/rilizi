#include <windows.h>
#include <bcrypt.h>
#include <wincrypt.h>
#include <wincred.h>
#include <windowsx.h>
#include <winhttp.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <mutex>
#include <map>
#include <sstream>
#include <string>
#include <thread>
#include <vector>
#include <filesystem>
#include <TlHelp32.h>

#include "resource.h"

#pragma comment(lib, "winhttp.lib")
#pragma comment(lib, "bcrypt.lib")
#pragma comment(lib, "crypt32.lib")
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "shell32.lib")

namespace {

constexpr int IDC_KEY_EDIT = 1001;
constexpr int IDC_LOGIN_BUTTON = 1002;
constexpr int IDC_EXIT_BUTTON = 1003;
constexpr int IDC_LOGOUT_BUTTON = 1004;
constexpr int IDC_TAB_MAIN = 1005;
constexpr int IDC_TAB_CLIENT = 1006;
constexpr int IDC_PREPARE_BUTTON = 1007;
constexpr int IDC_LINKNAME_EDIT = 1008;
constexpr int IDC_CLOSE_BUTTON = 1009;
constexpr UINT WM_APP_RESTORE_SESSION = WM_APP + 1;
constexpr UINT WM_APP_SET_STATUS = WM_APP + 2;

constexpr COLORREF BG = RGB(7, 7, 7);
constexpr COLORREF PANEL = RGB(14, 14, 16);
constexpr COLORREF CARD = RGB(19, 19, 22);
constexpr COLORREF CARD_ALT = RGB(22, 22, 27);
constexpr COLORREF BORDER = RGB(48, 48, 54);
constexpr COLORREF SOFT = RGB(154, 154, 160);
constexpr COLORREF TEXT = RGB(243, 243, 245);
constexpr wchar_t DEFAULT_PUBLIC_API_BASE_URL[] = L"https://backendownage.onrender.com";
constexpr COLORREF PRESS = RGB(32, 32, 38);
constexpr COLORREF HOVER = RGB(42, 42, 48);
constexpr COLORREF SUCCESS = RGB(125, 183, 132);
constexpr COLORREF ERROR_COLOR = RGB(217, 138, 138);
constexpr COLORREF ACCENT = RGB(201, 216, 246);
constexpr COLORREF CONTENT_BG = RGB(10, 10, 12);

constexpr int WINDOW_WIDTH = 980;
constexpr int WINDOW_HEIGHT = 680;
constexpr int MIN_WIDTH = 920;
constexpr int MIN_HEIGHT = 620;
constexpr int SHELL_PAD = 8;
constexpr int TITLEBAR_HEIGHT = 58;
constexpr int ROOT_PAD_X = 18;
constexpr int ROOT_PAD_BOTTOM = 18;

const wchar_t* kWindowClass = L"OwnageLoaderNativeWindow";
const wchar_t* kWindowTitle = L"Ownage Loader";
const wchar_t* kCredentialTarget = L"OwnageLoader.Session";

enum class ViewMode { Login, AppMain, AppClient };

enum class ButtonKind {
    Primary,
    Secondary,
    Danger,
    TabActive,
    TabInactive,
    Close
};

struct ButtonStyle {
    ButtonKind kind = ButtonKind::Primary;
};

struct AppState {
    HWND hwnd = nullptr;
    HWND keyEdit = nullptr;
    HWND linkNameEdit = nullptr;
    HWND loginButton = nullptr;
    HWND exitButton = nullptr;
    HWND closeButton = nullptr;
    HWND logoutButton = nullptr;
    HWND tabMain = nullptr;
    HWND tabClient = nullptr;
    HWND prepareButton = nullptr;
    std::wstring keyValue;
    std::wstring linkFileName = L"runtime-helper.jar";
    std::wstring telegramId = L"-";
    std::wstring telegramUsername = L"-";
    std::wstring expiresAt = L"-";
    std::wstring statusText;
    COLORREF statusColor = SOFT;
    ViewMode view = ViewMode::Login;
    RECT shellRect{};
    RECT titleBarRect{};
    RECT rootRect{};
    RECT loginCardRect{};
    RECT headerRect{};
    RECT tabsRect{};
    RECT contentRect{};
    RECT inputOuterRect{};
    RECT inputInnerRect{};
    RECT mainLeftCardRect{};
    RECT linkNameOuterRect{};
    RECT linkNameInnerRect{};
    RECT mainRightCardRect{};
    RECT clientUserCardRect{};
    RECT clientExpiryCardRect{};
    HWND hoveredButton = nullptr;
};

AppState g_state;
std::map<HWND, ButtonStyle> g_buttonStyles;
std::map<HWND, WNDPROC> g_buttonWndProcs;
std::mutex g_installMutex;
std::atomic<bool> g_installWatcherActive = false;
std::atomic<bool> g_cancelInstallWatcher = false;

struct PreparedClientState {
    std::wstring tempDir;
    std::wstring tempJarPath;
    std::vector<std::wstring> modLinkPaths;
};

PreparedClientState g_preparedClient;

struct StatusPayload {
    std::wstring text;
    COLORREF color = SOFT;
};

HFONT g_fontTitleLarge = nullptr;
HFONT g_fontTitle = nullptr;
HFONT g_fontBody = nullptr;
HFONT g_fontSmall = nullptr;
HFONT g_fontValue = nullptr;
HFONT g_fontButton = nullptr;
HFONT g_fontClose = nullptr;

std::wstring Utf8ToWide(const std::string& input) {
    if (input.empty()) return L"";
    const int size = MultiByteToWideChar(CP_UTF8, 0, input.c_str(), -1, nullptr, 0);
    if (size <= 0) return L"";
    std::wstring output(static_cast<size_t>(size - 1), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, input.c_str(), -1, output.data(), size);
    return output;
}

std::string WideToUtf8(const std::wstring& input) {
    if (input.empty()) return "";
    const int size = WideCharToMultiByte(CP_UTF8, 0, input.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return "";
    std::string output(static_cast<size_t>(size - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, input.c_str(), -1, output.data(), size, nullptr, nullptr);
    return output;
}

std::wstring GetEnvVar(const wchar_t* name) {
    const DWORD needed = GetEnvironmentVariableW(name, nullptr, 0);
    if (needed == 0) return L"";
    std::wstring value(static_cast<size_t>(needed - 1), L'\0');
    GetEnvironmentVariableW(name, value.data(), needed);
    return value;
}

std::wstring Trim(const std::wstring& input) {
    const auto start = input.find_first_not_of(L" \t\r\n");
    if (start == std::wstring::npos) return L"";
    const auto end = input.find_last_not_of(L" \t\r\n");
    return input.substr(start, end - start + 1);
}

std::wstring ToUpperCopy(std::wstring value) {
    std::transform(value.begin(), value.end(), value.begin(), [](wchar_t ch) {
        return static_cast<wchar_t>(towupper(ch));
    });
    return value;
}

std::wstring SanitizeJarFileName(const std::wstring& value) {
    std::wstring trimmed = Trim(value);
    std::wstring sanitized;
    sanitized.reserve(trimmed.size());
    for (wchar_t ch : trimmed) {
        if ((ch >= L'a' && ch <= L'z') || (ch >= L'A' && ch <= L'Z') ||
            (ch >= L'0' && ch <= L'9') || ch == L'.' || ch == L'_' || ch == L'-') {
            sanitized.push_back(ch);
        } else if (ch == L' ') {
            sanitized.push_back(L'-');
        }
    }
    while (!sanitized.empty() && (sanitized.back() == L'.' || sanitized.back() == L' ')) {
        sanitized.pop_back();
    }
    if (sanitized.empty()) {
        sanitized = L"runtime-helper";
    }

    std::wstring lower = sanitized;
    std::transform(lower.begin(), lower.end(), lower.begin(), [](wchar_t ch) {
        return static_cast<wchar_t>(towlower(ch));
    });
    if (lower.size() < 4 || lower.substr(lower.size() - 4) != L".jar") {
        sanitized += L".jar";
    }
    return sanitized;
}

std::wstring ReplaceOrAppendExtension(const std::wstring& path, const std::wstring& extension) {
    std::filesystem::path fsPath(path);
    if (fsPath.has_extension()) {
        fsPath.replace_extension(extension);
    } else {
        fsPath += extension;
    }
    return fsPath.wstring();
}

std::string ToLowerAscii(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return value;
}

std::wstring EscapeJsonString(const std::wstring& input) {
    std::wstring output;
    for (wchar_t ch : input) {
        switch (ch) {
        case L'\\': output += L"\\\\"; break;
        case L'"': output += L"\\\""; break;
        case L'\n': output += L"\\n"; break;
        case L'\r': output += L"\\r"; break;
        case L'\t': output += L"\\t"; break;
        default: output.push_back(ch); break;
        }
    }
    return output;
}
std::wstring GetTempPathStr() {
    wchar_t temp[MAX_PATH];
    GetTempPathW(MAX_PATH, temp);
    return std::wstring(temp);
}

std::wstring GetAppDataPath() {
    wchar_t appdata[MAX_PATH];
    DWORD size = GetEnvironmentVariableW(L"APPDATA", appdata, MAX_PATH);
    if (size > 0 && size < MAX_PATH) {
        return std::wstring(appdata);
    }
    return L"";
}

std::wstring GetLegacyLauncherGamePath() {
    const std::wstring overridePath = Trim(GetEnvVar(L"OWNAGE_LEGACY_GAME_DIR"));
    if (!overridePath.empty()) return overridePath;
    const std::wstring appData = GetAppDataPath();
    if (appData.empty()) return L"";
    const std::vector<std::wstring> candidates = {
        appData + L"\\.tlauncher\\legacy\\Minecraft\\game",
        appData + L"\\.tlauncher\\legacy\\Minecraft",
        appData + L"\\.minecraft"
    };
    std::error_code error;
    for (const auto& candidate : candidates) {
        if (std::filesystem::exists(candidate, error) && std::filesystem::is_directory(candidate, error)) {
            return candidate;
        }
        error.clear();
    }
    return candidates.front();
}


std::string JsonStringValue(const std::string& source, const std::string& key) {
    const std::string token = "\"" + key + "\"";
    size_t pos = source.find(token);
    if (pos == std::string::npos) return "";
    pos = source.find(':', pos + token.size());
    if (pos == std::string::npos) return "";
    pos = source.find('"', pos);
    if (pos == std::string::npos) return "";
    ++pos;
    std::string value;
    bool escaped = false;
    for (; pos < source.size(); ++pos) {
        const char ch = source[pos];
        if (escaped) {
            switch (ch) {
            case '"': case '\\': case '/': value.push_back(ch); break;
            case 'b': value.push_back('\b'); break;
            case 'f': value.push_back('\f'); break;
            case 'n': value.push_back('\n'); break;
            case 'r': value.push_back('\r'); break;
            case 't': value.push_back('\t'); break;
            default: value.push_back(ch); break;
            }
            escaped = false;
            continue;
        }
        if (ch == '\\') { escaped = true; continue; }
        if (ch == '"') break;
        value.push_back(ch);
    }
    return value;
}

std::string JsonObjectValue(const std::string& source, const std::string& key) {
    const std::string token = "\"" + key + "\"";
    size_t pos = source.find(token);
    if (pos == std::string::npos) return "";
    pos = source.find(':', pos + token.size());
    if (pos == std::string::npos) return "";
    pos = source.find('{', pos);
    if (pos == std::string::npos) return "";

    size_t start = pos;
    int depth = 0;
    bool inString = false;
    bool escaped = false;
    for (; pos < source.size(); ++pos) {
        const char ch = source[pos];
        if (inString) {
            if (escaped) {
                escaped = false;
                continue;
            }
            if (ch == '\\') {
                escaped = true;
                continue;
            }
            if (ch == '"') {
                inString = false;
            }
            continue;
        }
        if (ch == '"') {
            inString = true;
            continue;
        }
        if (ch == '{') {
            ++depth;
            continue;
        }
        if (ch == '}') {
            --depth;
            if (depth == 0) {
                return source.substr(start, pos - start + 1);
            }
        }
    }
    return "";
}

bool JsonBoolValue(const std::string& source, const std::string& key, bool fallback = false) {
    const std::string token = "\"" + key + "\"";
    size_t pos = source.find(token);
    if (pos == std::string::npos) return fallback;
    pos = source.find(':', pos + token.size());
    if (pos == std::string::npos) return fallback;
    const std::string tail = ToLowerAscii(source.substr(pos + 1, 8));
    if (tail.find("true") != std::string::npos) return true;
    if (tail.find("false") != std::string::npos) return false;
    return fallback;
}

bool Base64Decode(const std::string& base64, std::vector<unsigned char>& output, std::wstring& errorText) {
    DWORD required = 0;
    if (!CryptStringToBinaryA(base64.c_str(), static_cast<DWORD>(base64.size()), CRYPT_STRING_BASE64, nullptr, &required, nullptr, nullptr)) {
        errorText = L"Invalid base64 payload from server";
        return false;
    }
    output.assign(required, 0);
    if (!CryptStringToBinaryA(
            base64.c_str(),
            static_cast<DWORD>(base64.size()),
            CRYPT_STRING_BASE64,
            output.data(),
            &required,
            nullptr,
            nullptr)) {
        errorText = L"Cannot decode base64 payload";
        return false;
    }
    output.resize(required);
    return true;
}

std::string BytesToHexLower(const unsigned char* data, size_t size) {
    static const char* kHex = "0123456789abcdef";
    std::string output(size * 2, '\0');
    for (size_t i = 0; i < size; ++i) {
        output[i * 2] = kHex[(data[i] >> 4) & 0x0f];
        output[i * 2 + 1] = kHex[data[i] & 0x0f];
    }
    return output;
}

std::string ComputeSha256Hex(const std::vector<unsigned char>& data, std::wstring& errorText) {
    BCRYPT_ALG_HANDLE algorithm = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    std::vector<unsigned char> objectBuffer;
    std::vector<unsigned char> hashBuffer;
    DWORD objectSize = 0;
    DWORD hashSize = 0;
    DWORD cbResult = 0;
    std::string result;

    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) {
        errorText = L"Cannot initialize SHA-256 provider";
        goto cleanup;
    }
    if (BCryptGetProperty(algorithm, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&objectSize), sizeof(objectSize), &cbResult, 0) < 0) {
        errorText = L"Cannot query SHA-256 state size";
        goto cleanup;
    }
    if (BCryptGetProperty(algorithm, BCRYPT_HASH_LENGTH, reinterpret_cast<PUCHAR>(&hashSize), sizeof(hashSize), &cbResult, 0) < 0) {
        errorText = L"Cannot query SHA-256 length";
        goto cleanup;
    }
    objectBuffer.assign(objectSize, 0);
    hashBuffer.assign(hashSize, 0);
    if (BCryptCreateHash(algorithm, &hash, objectBuffer.data(), objectSize, nullptr, 0, 0) < 0) {
        errorText = L"Cannot create SHA-256 hash";
        goto cleanup;
    }
    if (!data.empty() && BCryptHashData(hash, const_cast<PUCHAR>(reinterpret_cast<const unsigned char*>(data.data())), static_cast<ULONG>(data.size()), 0) < 0) {
        errorText = L"Cannot hash encrypted data";
        goto cleanup;
    }
    if (BCryptFinishHash(hash, hashBuffer.data(), hashSize, 0) < 0) {
        errorText = L"Cannot finalize SHA-256 hash";
        goto cleanup;
    }
    result = BytesToHexLower(hashBuffer.data(), hashBuffer.size());

cleanup:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return result;
}

bool Aes256GcmDecrypt(
    const std::vector<unsigned char>& encryptedBlob,
    const std::vector<unsigned char>& key,
    const std::vector<unsigned char>& nonce,
    std::vector<unsigned char>& plaintext,
    std::wstring& errorText) {
    if (key.size() != 32) {
        errorText = L"Invalid AES-256 key length";
        return false;
    }
    if (nonce.size() != 12 && nonce.size() != 16) {
        errorText = L"Invalid AES-GCM nonce length";
        return false;
    }
    if (encryptedBlob.size() <= 16) {
        errorText = L"Encrypted mod is too small";
        return false;
    }

    BCRYPT_ALG_HANDLE algorithm = nullptr;
    BCRYPT_KEY_HANDLE keyHandle = nullptr;
    std::vector<unsigned char> keyObject;
    std::vector<unsigned char> workingCiphertext(encryptedBlob.begin(), encryptedBlob.end() - 16);
    std::vector<unsigned char> tag(encryptedBlob.end() - 16, encryptedBlob.end());
    DWORD objectSize = 0;
    DWORD cbResult = 0;
    ULONG plaintextSize = 0;
    BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO authInfo;
    BCRYPT_INIT_AUTH_MODE_INFO(authInfo);

    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_AES_ALGORITHM, nullptr, 0) < 0) {
        errorText = L"Cannot initialize AES provider";
        goto cleanup;
    }
    if (BCryptSetProperty(
            algorithm,
            BCRYPT_CHAINING_MODE,
            reinterpret_cast<PUCHAR>(const_cast<wchar_t*>(BCRYPT_CHAIN_MODE_GCM)),
            static_cast<ULONG>((wcslen(BCRYPT_CHAIN_MODE_GCM) + 1) * sizeof(wchar_t)),
            0) < 0) {
        errorText = L"Cannot enable AES-GCM mode";
        goto cleanup;
    }
    if (BCryptGetProperty(algorithm, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&objectSize), sizeof(objectSize), &cbResult, 0) < 0) {
        errorText = L"Cannot query AES state size";
        goto cleanup;
    }
    keyObject.assign(objectSize, 0);
    if (BCryptGenerateSymmetricKey(
            algorithm,
            &keyHandle,
            keyObject.data(),
            objectSize,
            const_cast<PUCHAR>(reinterpret_cast<const unsigned char*>(key.data())),
            static_cast<ULONG>(key.size()),
            0) < 0) {
        errorText = L"Cannot create AES key";
        goto cleanup;
    }

    authInfo.pbNonce = const_cast<PUCHAR>(reinterpret_cast<const unsigned char*>(nonce.data()));
    authInfo.cbNonce = static_cast<ULONG>(nonce.size());
    authInfo.pbTag = tag.data();
    authInfo.cbTag = static_cast<ULONG>(tag.size());

    if (BCryptDecrypt(
            keyHandle,
            workingCiphertext.data(),
            static_cast<ULONG>(workingCiphertext.size()),
            &authInfo,
            nullptr,
            0,
            nullptr,
            0,
            &plaintextSize,
            0) < 0) {
        errorText = L"Cannot determine decrypted mod size";
        goto cleanup;
    }

    plaintext.assign(plaintextSize, 0);
    if (BCryptDecrypt(
            keyHandle,
            workingCiphertext.data(),
            static_cast<ULONG>(workingCiphertext.size()),
            &authInfo,
            nullptr,
            0,
            plaintext.data(),
            plaintextSize,
            &plaintextSize,
            0) < 0) {
        errorText = L"Encrypted mod authentication failed";
        goto cleanup;
    }
    plaintext.resize(plaintextSize);

    if (keyHandle) BCryptDestroyKey(keyHandle);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return true;

cleanup:
    if (keyHandle) BCryptDestroyKey(keyHandle);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    plaintext.clear();
    return false;
}

bool WriteBytesToFile(const std::wstring& outputPath, const std::vector<unsigned char>& data, std::wstring& errorText) {
    HANDLE file = CreateFileW(outputPath.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        errorText = L"Cannot create downloaded mod file";
        return false;
    }
    DWORD written = 0;
    const BOOL ok = data.empty() ? TRUE : WriteFile(file, data.data(), static_cast<DWORD>(data.size()), &written, nullptr);
    CloseHandle(file);
    if (!ok || static_cast<size_t>(written) != data.size()) {
        DeleteFileW(outputPath.c_str());
        errorText = L"Cannot save decrypted mod";
        return false;
    }
    return true;
}

std::wstring FriendlyApiError(const std::wstring& message) {
    const std::string lowered = ToLowerAscii(WideToUtf8(message));
    if (lowered.find("error code: 1010") != std::string::npos || lowered.find("access denied") != std::string::npos)
        return L"Доступ к серверу отклонен. Проверьте публичный адрес backend.";
    if (lowered.find("forbidden") != std::string::npos)
        return L"Сервер отклонил запрос. Проверьте адрес backend и настройки доступа.";
    if (lowered.find("connection refused") != std::string::npos)
        return L"Backend недоступен. Проверьте, что backend запущен локально или указан публичный URL.";
    if (lowered.find("timed out") != std::string::npos)
        return L"Сервер не ответил вовремя. Проверьте адрес backend и доступность хоста.";
    return message.empty() ? L"Не удалось подключиться к серверу" : message;
}

std::wstring FormatDateTime(const std::string& value) {
    if (value.empty()) return L"-";
    auto format_system_time = [](const SYSTEMTIME& st) {
        wchar_t buffer[64] = {};
        std::swprintf(buffer, std::size(buffer), L"%02u.%02u.%04u | %02u:%02u", st.wDay, st.wMonth, st.wYear, st.wHour, st.wMinute);
        return std::wstring(buffer);
    };
    if (value.size() < 19) return Utf8ToWide(value);
    auto parse_int = [&value](size_t start, size_t len) -> int {
        if (start + len > value.size()) return -1;
        int out = 0;
        for (size_t i = start; i < start + len; ++i) { if (value[i] < '0' || value[i] > '9') return -1; out = out * 10 + (value[i] - '0'); }
        return out;
    };
    const int year = parse_int(0, 4), month = parse_int(5, 2), day = parse_int(8, 2), hour = parse_int(11, 2), minute = parse_int(14, 2), second = parse_int(17, 2);
    if (year < 0 || month < 0 || day < 0 || hour < 0 || minute < 0 || second < 0) return Utf8ToWide(value);
    SYSTEMTIME parsed{};
    parsed.wYear = static_cast<WORD>(year); parsed.wMonth = static_cast<WORD>(month); parsed.wDay = static_cast<WORD>(day);
    parsed.wHour = static_cast<WORD>(hour); parsed.wMinute = static_cast<WORD>(minute); parsed.wSecond = static_cast<WORD>(second);
    size_t tzPos = std::string::npos;
    bool hasTimezone = false;
    int offsetMinutes = 0;
    if (!value.empty() && value.back() == 'Z') hasTimezone = true;
    else {
        const size_t plusPos = value.find('+', 19), minusPos = value.find('-', 19);
        tzPos = plusPos != std::string::npos ? plusPos : minusPos;
        if (tzPos != std::string::npos) {
            hasTimezone = true;
            const int sign = value[tzPos] == '-' ? -1 : 1;
            const int tzHour = parse_int(tzPos + 1, 2), tzMinute = parse_int(tzPos + 4, 2);
            if (tzHour < 0 || tzMinute < 0) return Utf8ToWide(value);
            offsetMinutes = sign * (tzHour * 60 + tzMinute);
        }
    }
    if (!hasTimezone) return format_system_time(parsed);
    FILETIME utcFileTime{};
    if (!SystemTimeToFileTime(&parsed, &utcFileTime)) return Utf8ToWide(value);
    if (offsetMinutes != 0) {
        ULARGE_INTEGER ticks{};
        ticks.LowPart = utcFileTime.dwLowDateTime; ticks.HighPart = utcFileTime.dwHighDateTime;
        const LONGLONG offsetTicks = static_cast<LONGLONG>(offsetMinutes) * 60LL * 10000000LL;
        ticks.QuadPart -= offsetTicks;
        utcFileTime.dwLowDateTime = ticks.LowPart; utcFileTime.dwHighDateTime = ticks.HighPart;
    }
    SYSTEMTIME utcSystemTime{}, localSystemTime{};
    if (!FileTimeToSystemTime(&utcFileTime, &utcSystemTime)) return Utf8ToWide(value);
    if (!SystemTimeToTzSpecificLocalTime(nullptr, &utcSystemTime, &localSystemTime)) return format_system_time(utcSystemTime);
    return format_system_time(localSystemTime);
}

std::wstring JoinUrl(const std::wstring& base, const std::wstring& path) {
    if (base.empty()) return path;
    if (base.back() == L'/' && !path.empty() && path.front() == L'/') return base.substr(0, base.size() - 1) + path;
    if (base.back() != L'/' && !path.empty() && path.front() != L'/') return base + L"/" + path;
    return base + path;
}

std::wstring GetExeDir() {
    wchar_t path[MAX_PATH] = {};
    GetModuleFileNameW(nullptr, path, MAX_PATH);
    std::wstring full(path);
    const size_t slash = full.find_last_of(L"\\/");
    if (slash == std::wstring::npos) return L".";
    return full.substr(0, slash);
}

std::wstring GetComputerNameString() {
    wchar_t buffer[MAX_COMPUTERNAME_LENGTH + 1] = {};
    DWORD size = MAX_COMPUTERNAME_LENGTH + 1;
    if (GetComputerNameW(buffer, &size)) return std::wstring(buffer, size);
    return L"UnknownDevice";
}

std::wstring HexFromUint64(unsigned long long value) {
    wchar_t buffer[17] = {};
    std::swprintf(buffer, std::size(buffer), L"%016llX", value);
    return buffer;
}

unsigned long long Fnv1a64(const std::string& value) {
    unsigned long long hash = 1469598103934665603ull;
    for (unsigned char ch : value) {
        hash ^= ch;
        hash *= 1099511628211ull;
    }
    return hash;
}

std::wstring ReadMachineGuid() {
    HKEY key = nullptr;
    if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\Microsoft\\Cryptography", 0, KEY_READ | KEY_WOW64_64KEY, &key) != ERROR_SUCCESS) {
        return L"";
    }
    wchar_t buffer[256] = {};
    DWORD bufferSize = sizeof(buffer);
    const LONG result = RegQueryValueExW(key, L"MachineGuid", nullptr, nullptr, reinterpret_cast<LPBYTE>(buffer), &bufferSize);
    RegCloseKey(key);
    if (result != ERROR_SUCCESS || buffer[0] == L'\0') return L"";
    return buffer;
}

std::wstring GetSystemDriveRoot() {
    wchar_t windowsDir[MAX_PATH] = {};
    if (GetWindowsDirectoryW(windowsDir, MAX_PATH) == 0) return L"C:\\";
    std::wstring path(windowsDir);
    if (path.size() >= 3 && path[1] == L':' && (path[2] == L'\\' || path[2] == L'/')) {
        return path.substr(0, 3);
    }
    return L"C:\\";
}

std::wstring GetSystemVolumeSerial() {
    DWORD serialNumber = 0;
    if (!GetVolumeInformationW(GetSystemDriveRoot().c_str(), nullptr, 0, &serialNumber, nullptr, nullptr, nullptr, 0)) {
        return L"";
    }
    wchar_t buffer[16] = {};
    std::swprintf(buffer, std::size(buffer), L"%08X", serialNumber);
    return buffer;
}

std::wstring GetDeviceId() {
    const std::wstring fingerprint = GetComputerNameString() + L"|" + ReadMachineGuid() + L"|" + GetSystemVolumeSerial();
    return HexFromUint64(Fnv1a64(WideToUtf8(fingerprint)));
}

void PostStatus(const std::wstring& text, COLORREF color) {
    if (!g_state.hwnd) return;
    auto* payload = new StatusPayload{text, color};
    PostMessageW(g_state.hwnd, WM_APP_SET_STATUS, reinterpret_cast<WPARAM>(payload), 0);
}

HWND FindMinecraftWindow() {
    HWND hwnd = FindWindowW(L"GLFW30", nullptr);
    if (!hwnd) hwnd = FindWindowW(L"LWJGL", nullptr);
    return hwnd;
}

bool EnsureDirectoryExists(const std::wstring& path) {
    if (path.empty()) return false;
    std::error_code error;
    if (std::filesystem::exists(path, error)) return std::filesystem::is_directory(path, error);
    return std::filesystem::create_directories(path, error);
}

bool FileExists(const std::wstring& path) {
    if (path.empty()) return false;
    std::error_code error;
    return std::filesystem::exists(path, error) && std::filesystem::is_regular_file(path, error);
}

bool WriteBytesToFile(const std::wstring& path, const void* data, size_t size) {
    std::ofstream file(path, std::ios::binary | std::ios::trunc);
    if (!file) return false;
    file.write(static_cast<const char*>(data), static_cast<std::streamsize>(size));
    return file.good();
}

std::vector<std::wstring> CollectLegacyLauncherModsDirs() {
    std::vector<std::wstring> modsDirs;
    const std::wstring gamePath = GetLegacyLauncherGamePath();
    if (gamePath.empty()) return modsDirs;

    auto pushUnique = [&modsDirs](const std::wstring& path) {
        if (!path.empty() && std::find(modsDirs.begin(), modsDirs.end(), path) == modsDirs.end()) {
            modsDirs.push_back(path);
        }
    };

    pushUnique(gamePath + L"\\mods");

    const std::filesystem::path homePath = std::filesystem::path(gamePath) / "home";
    std::error_code error;
    if (std::filesystem::exists(homePath, error) && std::filesystem::is_directory(homePath, error)) {
        for (const auto& entry : std::filesystem::directory_iterator(homePath, error)) {
            if (error || !entry.is_directory()) continue;
            const std::wstring versionName = entry.path().filename().wstring();
            std::wstring lower = versionName;
            std::transform(lower.begin(), lower.end(), lower.begin(), [](wchar_t ch) {
                return static_cast<wchar_t>(towlower(ch));
            });
            if (lower.find(L"fabric") == std::wstring::npos) continue;
            pushUnique((entry.path() / "mods").wstring());
        }
        error.clear();
    }

    return modsDirs;
}

bool ExtractBundledBootstrapJar(const std::wstring& outputPath) {
    HRSRC resource = FindResourceW(nullptr, MAKEINTRESOURCEW(IDR_BOOTSTRAP_JAR), RT_RCDATA);
    if (!resource) return false;
    const DWORD resourceSize = SizeofResource(nullptr, resource);
    if (resourceSize == 0) return false;
    HGLOBAL loadedResource = LoadResource(nullptr, resource);
    if (!loadedResource) return false;
    const void* resourceBytes = LockResource(loadedResource);
    if (!resourceBytes) return false;
    return WriteBytesToFile(outputPath, resourceBytes, static_cast<size_t>(resourceSize));
}

void DeleteBootstrapArtifactsInDirectory(const std::wstring& directoryPath) {
    if (directoryPath.empty()) return;
    const std::filesystem::path directory(directoryPath);
    std::error_code error;
    if (!std::filesystem::exists(directory, error) || !std::filesystem::is_directory(directory, error)) return;

    DeleteFileW((directory / L"bootstrap-status.json").wstring().c_str());
    DeleteFileW((directory / L"bootstrap-manifest.json").wstring().c_str());

    const std::filesystem::path parent = directory.parent_path();
    if (!parent.empty()) {
        DeleteFileW((parent / L"bootstrap-status.json").wstring().c_str());
        DeleteFileW((parent / L"bootstrap-manifest.json").wstring().c_str());
    }
}

bool CleanupPreparedClientLocked() {
    bool cleaned = false;
    for (const auto& modLinkPath : g_preparedClient.modLinkPaths) {
        if (!modLinkPath.empty()) {
            const std::filesystem::path linkPath(modLinkPath);
            DeleteBootstrapArtifactsInDirectory(linkPath.parent_path().wstring());
            if (DeleteFileW(modLinkPath.c_str())) cleaned = true;
        }
    }
    DeleteBootstrapArtifactsInDirectory(g_preparedClient.tempDir);
    if (!g_preparedClient.tempJarPath.empty() && DeleteFileW(g_preparedClient.tempJarPath.c_str())) cleaned = true;
    if (!g_preparedClient.tempDir.empty() && RemoveDirectoryW(g_preparedClient.tempDir.c_str())) cleaned = true;
    g_preparedClient = {};
    return cleaned;
}

bool CleanupPreparedClient() {
    std::lock_guard<std::mutex> lock(g_installMutex);
    return CleanupPreparedClientLocked();
}

void StartInstallWatcher() {
    g_cancelInstallWatcher = false;
    g_installWatcherActive = true;
    std::thread([] {
        PostStatus(L"Client prepared. Launch Minecraft with Fabric.", SOFT);

        while (!g_cancelInstallWatcher.load()) {
            if (FindMinecraftWindow()) break;
            std::this_thread::sleep_for(std::chrono::milliseconds(1000));
        }

        if (g_cancelInstallWatcher.load()) {
            CleanupPreparedClient();
            g_installWatcherActive = false;
            PostStatus(L"Prepared client removed.", SOFT);
            return;
        }

        PostStatus(L"Minecraft detected. Temp mod is active.", SUCCESS);

        std::this_thread::sleep_for(std::chrono::milliseconds(12000));
        {
            std::lock_guard<std::mutex> lock(g_installMutex);
            for (const auto& modLinkPath : g_preparedClient.modLinkPaths) {
                if (!modLinkPath.empty()) DeleteFileW(modLinkPath.c_str());
            }
        }

        while (!g_cancelInstallWatcher.load()) {
            if (!FindMinecraftWindow()) break;
            std::this_thread::sleep_for(std::chrono::milliseconds(1000));
        }

        CleanupPreparedClient();
        const bool cancelled = g_cancelInstallWatcher.load();
        g_installWatcherActive = false;
        PostStatus(cancelled ? L"Prepared client removed." : L"Minecraft closed. Temp mod removed.", cancelled ? SOFT : SUCCESS);
    }).detach();
}

std::vector<std::wstring> IterBackendBases() {
    const std::wstring apiHost = Trim(GetEnvVar(L"OWNAGE_API_HOST"));
    const std::wstring apiPort = Trim(GetEnvVar(L"OWNAGE_API_PORT"));
    const std::wstring publicUrl = Trim(GetEnvVar(L"OWNAGE_PUBLIC_API_BASE_URL"));
    const std::wstring explicitBase = Trim(GetEnvVar(L"OWNAGE_API_BASE_URL"));
    const std::wstring workerUrl = Trim(GetEnvVar(L"OWNAGE_API_WORKER_BASE_URL"));
    const std::wstring fallback = ToUpperCopy(Trim(GetEnvVar(L"OWNAGE_API_ALLOW_WORKER_FALLBACK")));
    const std::wstring localUrl = L"http://" + (apiHost.empty() ? L"127.0.0.1" : apiHost) + L":" + (apiPort.empty() ? L"8787" : apiPort);
    const std::wstring defaultPublicUrl = publicUrl.empty() ? std::wstring(DEFAULT_PUBLIC_API_BASE_URL) : publicUrl;
    const std::wstring apiBase = explicitBase.empty() ? defaultPublicUrl : explicitBase;
    std::vector<std::wstring> bases;
    auto push_unique = [&bases](const std::wstring& value) {
        if (!value.empty() && std::find(bases.begin(), bases.end(), value) == bases.end()) bases.push_back(value);
    };
    push_unique(apiBase);
    if (!apiHost.empty() || !apiPort.empty()) push_unique(localUrl);
    if (fallback == L"1" || fallback == L"TRUE" || fallback == L"YES") push_unique(workerUrl);
    return bases;
}

bool HttpPostJson(const std::wstring& url, const std::string& body, DWORD& statusCode, std::string& responseBody, std::wstring& errorText) {
    URL_COMPONENTS components{};
    components.dwStructSize = sizeof(components);
    wchar_t host[256] = {}, path[2048] = {};
    components.lpszHostName = host;
    components.dwHostNameLength = static_cast<DWORD>(std::size(host));
    components.lpszUrlPath = path;
    components.dwUrlPathLength = static_cast<DWORD>(std::size(path));
    if (!WinHttpCrackUrl(url.c_str(), 0, 0, &components)) { errorText = L"Неверный URL backend."; return false; }
    const bool secure = components.nScheme == INTERNET_SCHEME_HTTPS;
    HINTERNET session = WinHttpOpen(L"OwnageLoaderNative/1.0", WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!session) { errorText = L"Не удалось открыть WinHTTP сессию."; return false; }
    WinHttpSetTimeouts(session, 60000, 60000, 60000, 60000);
    HINTERNET connection = WinHttpConnect(session, std::wstring(components.lpszHostName, components.dwHostNameLength).c_str(), components.nPort, 0);
    if (!connection) { errorText = L"Не удалось подключиться к backend."; WinHttpCloseHandle(session); return false; }
    const std::wstring requestPath = std::wstring(components.lpszUrlPath, components.dwUrlPathLength);
    HINTERNET request = WinHttpOpenRequest(connection, L"POST", requestPath.c_str(), nullptr, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, secure ? WINHTTP_FLAG_SECURE : 0);
    if (!request) { errorText = L"Не удалось создать HTTP запрос."; WinHttpCloseHandle(connection); WinHttpCloseHandle(session); return false; }
    const wchar_t* headers = L"Content-Type: application/json\r\n";
    const BOOL sent = WinHttpSendRequest(request, headers, static_cast<DWORD>(wcslen(headers)), const_cast<char*>(body.data()), static_cast<DWORD>(body.size()), static_cast<DWORD>(body.size()), 0);
    if (!sent || !WinHttpReceiveResponse(request, nullptr)) {
        wchar_t buffer[128] = {};
        std::swprintf(buffer, std::size(buffer), L"Ошибка сети: %lu", GetLastError());
        errorText = buffer;
        WinHttpCloseHandle(request); WinHttpCloseHandle(connection); WinHttpCloseHandle(session);
        return false;
    }
    DWORD statusSize = sizeof(statusCode);
    WinHttpQueryHeaders(request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &statusCode, &statusSize, WINHTTP_NO_HEADER_INDEX);
    responseBody.clear();
    while (true) {
        DWORD available = 0;
        if (!WinHttpQueryDataAvailable(request, &available) || available == 0) break;
        std::string chunk(static_cast<size_t>(available), '\0');
        DWORD read = 0;
        if (!WinHttpReadData(request, chunk.data(), available, &read) || read == 0) break;
        chunk.resize(read);
        responseBody += chunk;
    }
    WinHttpCloseHandle(request); WinHttpCloseHandle(connection); WinHttpCloseHandle(session);
    return true;
}

bool HttpGetBinary(const std::wstring& url, DWORD& statusCode, std::vector<char>& responseBody, std::wstring& errorText) {
    URL_COMPONENTS components{};
    components.dwStructSize = sizeof(components);
    wchar_t host[256] = {}, path[2048] = {};
    components.lpszHostName = host;
    components.dwHostNameLength = static_cast<DWORD>(std::size(host));
    components.lpszUrlPath = path;
    components.dwUrlPathLength = static_cast<DWORD>(std::size(path));
    if (!WinHttpCrackUrl(url.c_str(), 0, 0, &components)) { errorText = L"Invalid download URL."; return false; }
    const bool secure = components.nScheme == INTERNET_SCHEME_HTTPS;
    HINTERNET session = WinHttpOpen(L"OwnageLoaderNative/1.0", WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!session) { errorText = L"Cannot open WinHTTP session."; return false; }
    WinHttpSetTimeouts(session, 60000, 60000, 60000, 120000);
    HINTERNET connection = WinHttpConnect(session, std::wstring(components.lpszHostName, components.dwHostNameLength).c_str(), components.nPort, 0);
    if (!connection) { errorText = L"Cannot connect to download host."; WinHttpCloseHandle(session); return false; }
    const std::wstring requestPath = std::wstring(components.lpszUrlPath, components.dwUrlPathLength) +
        (components.dwExtraInfoLength ? std::wstring(components.lpszExtraInfo, components.dwExtraInfoLength) : L"");
    HINTERNET request = WinHttpOpenRequest(connection, L"GET", requestPath.c_str(), nullptr, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, secure ? WINHTTP_FLAG_SECURE : 0);
    if (!request) { errorText = L"Cannot create download request."; WinHttpCloseHandle(connection); WinHttpCloseHandle(session); return false; }
    const BOOL sent = WinHttpSendRequest(request, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0);
    if (!sent || !WinHttpReceiveResponse(request, nullptr)) {
        wchar_t buffer[128] = {};
        std::swprintf(buffer, std::size(buffer), L"Download failed: %lu", GetLastError());
        errorText = buffer;
        WinHttpCloseHandle(request); WinHttpCloseHandle(connection); WinHttpCloseHandle(session);
        return false;
    }
    DWORD statusSize = sizeof(statusCode);
    WinHttpQueryHeaders(request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &statusCode, &statusSize, WINHTTP_NO_HEADER_INDEX);
    responseBody.clear();
    while (true) {
        DWORD available = 0;
        if (!WinHttpQueryDataAvailable(request, &available) || available == 0) break;
        const size_t offset = responseBody.size();
        responseBody.resize(offset + static_cast<size_t>(available));
        DWORD read = 0;
        if (!WinHttpReadData(request, responseBody.data() + offset, available, &read) || read == 0) {
            responseBody.resize(offset);
            break;
        }
        responseBody.resize(offset + static_cast<size_t>(read));
    }
    WinHttpCloseHandle(request); WinHttpCloseHandle(connection); WinHttpCloseHandle(session);
    return true;
}

struct LoginResult {
    bool ok = false;
    std::wstring error;
    std::wstring telegramId = L"-";
    std::wstring telegramUsername = L"-";
    std::wstring expiresAt = L"-";
};

struct ModLinkResult {
    bool ok = false;
    std::wstring error;
    std::wstring downloadUrl;
    std::wstring keyToken;
    std::wstring ciphertextSha256;
    std::wstring plaintextSha256;
    std::wstring fileName;
};

struct ModKeyResult {
    bool ok = false;
    std::wstring error;
    std::wstring algorithm;
    std::wstring fileName;
    std::wstring keyB64;
    std::wstring nonceB64;
    std::wstring plaintextSha256;
};

LoginResult AttemptLoginRequest(const std::wstring& key) {
    LoginResult result;
    const std::wstring payloadWide =
        L"{\"key\":\"" + EscapeJsonString(key) +
        L"\",\"device_name\":\"" + EscapeJsonString(GetComputerNameString()) +
        L"\",\"device_id\":\"" + EscapeJsonString(GetDeviceId()) + L"\"}";
    const std::string payload = WideToUtf8(payloadWide);
    std::wstring lastError;
    for (const auto& base : IterBackendBases()) {
        DWORD statusCode = 0;
        std::string body;
        std::wstring errorText;
        if (!HttpPostJson(JoinUrl(base, L"/api/login"), payload, statusCode, body, errorText)) {
            lastError = FriendlyApiError(errorText);
            continue;
        }
        if (statusCode >= 400) {
            const std::wstring apiError = Utf8ToWide(JsonStringValue(body, "error"));
            if (statusCode == 403 || statusCode == 404 || statusCode == 429 || statusCode == 500 || statusCode == 502 || statusCode == 503 || statusCode == 504) {
                lastError = FriendlyApiError(apiError.empty() ? L"HTTP error" : apiError);
                continue;
            }
            result.error = apiError.empty() ? L"Ошибка входа" : apiError;
            return result;
        }
        if (!JsonBoolValue(body, "ok", false)) {
            result.error = Utf8ToWide(JsonStringValue(body, "error"));
            if (result.error.empty()) result.error = L"Ошибка входа";
            return result;
        }
        const std::string userBody = JsonObjectValue(body, "user");
        result.ok = true;
        result.telegramId = Utf8ToWide(JsonStringValue(userBody, "telegram_id"));
        result.telegramUsername = Utf8ToWide(JsonStringValue(userBody, "telegram_username"));
        result.expiresAt = FormatDateTime(JsonStringValue(userBody, "expires_at"));
        if (result.telegramId.empty()) result.telegramId = L"-";
        if (result.telegramUsername.empty()) result.telegramUsername = L"-";
        if (result.expiresAt.empty()) result.expiresAt = L"-";
        return result;
    }
    result.error = lastError.empty() ? L"Не удалось подключиться к серверу" : lastError;
    return result;
}

ModLinkResult AttemptModLinkRequest(const std::wstring& key) {
    ModLinkResult result;
    const std::wstring payloadWide =
        L"{\"key\":\"" + EscapeJsonString(key) +
        L"\",\"device_name\":\"" + EscapeJsonString(GetComputerNameString()) +
        L"\",\"device_id\":\"" + EscapeJsonString(GetDeviceId()) + L"\"}";
    const std::string payload = WideToUtf8(payloadWide);
    std::wstring lastError;
    for (const auto& base : IterBackendBases()) {
        DWORD statusCode = 0;
        std::string body;
        std::wstring errorText;
        if (!HttpPostJson(JoinUrl(base, L"/api/mod-link"), payload, statusCode, body, errorText)) {
            lastError = FriendlyApiError(errorText);
            continue;
        }
        if (statusCode >= 400) {
            const std::wstring apiError = Utf8ToWide(JsonStringValue(body, "error"));
            if (statusCode == 403 || statusCode == 404 || statusCode == 429 || statusCode == 500 || statusCode == 502 || statusCode == 503 || statusCode == 504) {
                lastError = FriendlyApiError(apiError.empty() ? L"HTTP error" : apiError);
                continue;
            }
            result.error = apiError.empty() ? L"Cannot request mod link" : apiError;
            return result;
        }
        if (!JsonBoolValue(body, "ok", false)) {
            result.error = Utf8ToWide(JsonStringValue(body, "error"));
            if (result.error.empty()) result.error = L"Cannot request mod link";
            return result;
        }
        result.ok = true;
        result.downloadUrl = Utf8ToWide(JsonStringValue(body, "download_url"));
        result.keyToken = Utf8ToWide(JsonStringValue(body, "key_token"));
        result.ciphertextSha256 = Utf8ToWide(JsonStringValue(body, "ciphertext_sha256"));
        result.plaintextSha256 = Utf8ToWide(JsonStringValue(body, "plaintext_sha256"));
        result.fileName = Utf8ToWide(JsonStringValue(body, "file_name"));
        if (result.downloadUrl.empty()) {
            result.ok = false;
            result.error = L"Backend returned an empty mod link";
        } else if (result.keyToken.empty() || result.ciphertextSha256.empty() || result.plaintextSha256.empty()) {
            result.ok = false;
            result.error = L"Backend returned incomplete mod metadata";
        }
        return result;
    }
    result.error = lastError.empty() ? L"Cannot connect to the server" : lastError;
    return result;
}

ModKeyResult AttemptModKeyRequest(const std::wstring& key, const std::wstring& keyToken, const std::wstring& ciphertextSha256) {
    ModKeyResult result;
    const std::wstring payloadWide =
        L"{\"key\":\"" + EscapeJsonString(key) +
        L"\",\"device_name\":\"" + EscapeJsonString(GetComputerNameString()) +
        L"\",\"device_id\":\"" + EscapeJsonString(GetDeviceId()) +
        L"\",\"key_token\":\"" + EscapeJsonString(keyToken) +
        L"\",\"ciphertext_sha256\":\"" + EscapeJsonString(ciphertextSha256) + L"\"}";
    const std::string payload = WideToUtf8(payloadWide);
    std::wstring lastError;
    for (const auto& base : IterBackendBases()) {
        DWORD statusCode = 0;
        std::string body;
        std::wstring errorText;
        if (!HttpPostJson(JoinUrl(base, L"/api/mod-key"), payload, statusCode, body, errorText)) {
            lastError = FriendlyApiError(errorText);
            continue;
        }
        if (statusCode >= 400) {
            const std::wstring apiError = Utf8ToWide(JsonStringValue(body, "error"));
            if (statusCode == 403 || statusCode == 404 || statusCode == 429 || statusCode == 500 || statusCode == 502 || statusCode == 503 || statusCode == 504) {
                lastError = FriendlyApiError(apiError.empty() ? L"HTTP error" : apiError);
                continue;
            }
            result.error = apiError.empty() ? L"Cannot request mod decryption key" : apiError;
            return result;
        }
        if (!JsonBoolValue(body, "ok", false)) {
            result.error = Utf8ToWide(JsonStringValue(body, "error"));
            if (result.error.empty()) result.error = L"Cannot request mod decryption key";
            return result;
        }
        result.ok = true;
        result.algorithm = Utf8ToWide(JsonStringValue(body, "algorithm"));
        result.fileName = Utf8ToWide(JsonStringValue(body, "file_name"));
        result.keyB64 = Utf8ToWide(JsonStringValue(body, "key_b64"));
        result.nonceB64 = Utf8ToWide(JsonStringValue(body, "nonce_b64"));
        result.plaintextSha256 = Utf8ToWide(JsonStringValue(body, "plaintext_sha256"));
        if (result.keyB64.empty() || result.nonceB64.empty() || result.plaintextSha256.empty()) {
            result.ok = false;
            result.error = L"Backend returned incomplete decryption metadata";
        }
        return result;
    }
    result.error = lastError.empty() ? L"Cannot connect to the server" : lastError;
    return result;
}

bool DownloadFileToPath(const std::wstring& url, const std::wstring& outputPath, std::wstring& errorText) {
    DWORD statusCode = 0;
    std::vector<char> responseBody;
    if (!HttpGetBinary(url, statusCode, responseBody, errorText)) return false;
    if (statusCode >= 400) {
        wchar_t buffer[128] = {};
        std::swprintf(buffer, std::size(buffer), L"Mod download failed: HTTP %lu", statusCode);
        errorText = buffer;
        return false;
    }
    HANDLE file = CreateFileW(outputPath.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        errorText = L"Cannot create downloaded mod file";
        return false;
    }
    DWORD written = 0;
    const BOOL ok = responseBody.empty() ? TRUE : WriteFile(file, responseBody.data(), static_cast<DWORD>(responseBody.size()), &written, nullptr);
    CloseHandle(file);
    if (!ok || static_cast<size_t>(written) != responseBody.size()) {
        DeleteFileW(outputPath.c_str());
        errorText = L"Cannot save downloaded mod";
        return false;
    }
    return true;
}

void SaveSession(const std::wstring& key) {
    CREDENTIALW credential{};
    credential.Type = CRED_TYPE_GENERIC;
    credential.TargetName = const_cast<LPWSTR>(kCredentialTarget);
    credential.Persist = CRED_PERSIST_LOCAL_MACHINE;
    credential.CredentialBlobSize = static_cast<DWORD>((key.size() + 1) * sizeof(wchar_t));
    credential.CredentialBlob = reinterpret_cast<LPBYTE>(const_cast<wchar_t*>(key.c_str()));
    credential.UserName = const_cast<LPWSTR>(L"OwnageLoader");
    CredWriteW(&credential, 0);
}

std::wstring LoadSessionKey() {
    PCREDENTIALW credential = nullptr;
    if (!CredReadW(kCredentialTarget, CRED_TYPE_GENERIC, 0, &credential)) return L"";
    std::wstring key;
    if (credential->CredentialBlobSize >= sizeof(wchar_t) && credential->CredentialBlob != nullptr) {
        const wchar_t* blob = reinterpret_cast<const wchar_t*>(credential->CredentialBlob);
        const size_t charCount = credential->CredentialBlobSize / sizeof(wchar_t);
        key.assign(blob, blob + charCount);
        if (!key.empty() && key.back() == L'\0') key.pop_back();
    }
    CredFree(credential);
    return ToUpperCopy(Trim(key));
}

void DeleteSession() { CredDeleteW(kCredentialTarget, CRED_TYPE_GENERIC, 0); }

RECT RectWH(int x, int y, int w, int h) { RECT rect{x, y, x + w, y + h}; return rect; }

COLORREF ParentColorForButton(HWND button) {
    if (button == g_state.loginButton || button == g_state.exitButton) return CARD;
    if (button == g_state.tabMain || button == g_state.tabClient) return CARD;
    if (button == g_state.prepareButton) return CARD_ALT;
    if (button == g_state.logoutButton) return CARD;
    if (button == g_state.closeButton) return PANEL;
    return PANEL;
}

void FillRoundRect(HDC hdc, const RECT& rect, int radius, COLORREF color, COLORREF borderColor, int borderWidth) {
    HPEN pen = CreatePen(PS_SOLID, borderWidth, borderColor);
    HBRUSH brush = CreateSolidBrush(color);
    HPEN oldPen = static_cast<HPEN>(SelectObject(hdc, pen));
    HBRUSH oldBrush = static_cast<HBRUSH>(SelectObject(hdc, brush));
    RoundRect(hdc, rect.left, rect.top, rect.right, rect.bottom, radius, radius);
    SelectObject(hdc, oldBrush); SelectObject(hdc, oldPen);
    DeleteObject(brush); DeleteObject(pen);
}

void FillSolidRectColor(HDC hdc, const RECT& rect, COLORREF color) {
    HBRUSH brush = CreateSolidBrush(color);
    FillRect(hdc, &rect, brush);
    DeleteObject(brush);
}

void DrawTextLine(HDC hdc, const std::wstring& text, RECT rect, HFONT font, COLORREF color, UINT format) {
    HFONT oldFont = static_cast<HFONT>(SelectObject(hdc, font));
    SetBkMode(hdc, TRANSPARENT);
    SetTextColor(hdc, color);
    DrawTextW(hdc, text.c_str(), -1, &rect, format);
    SelectObject(hdc, oldFont);
}

void ApplyRoundedRegion(HWND hwnd, int radius) {
    RECT rect{};
    GetClientRect(hwnd, &rect);
    HRGN region = CreateRoundRectRgn(rect.left, rect.top, rect.right + 1, rect.bottom + 1, radius, radius);
    SetWindowRgn(hwnd, region, TRUE);
}

void RegisterButton(HWND hwnd, ButtonKind kind, HFONT font) {
    g_buttonStyles[hwnd] = ButtonStyle{kind};
    SendMessageW(hwnd, WM_SETFONT, reinterpret_cast<WPARAM>(font), TRUE);
}

void SetHoveredButton(HWND button) {
    if (g_state.hoveredButton == button) return;
    HWND previous = g_state.hoveredButton;
    g_state.hoveredButton = button;
    if (previous) InvalidateRect(previous, nullptr, TRUE);
    if (button) InvalidateRect(button, nullptr, TRUE);
}

LRESULT CALLBACK ButtonProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
    case WM_MOUSEMOVE: {
        TRACKMOUSEEVENT tme{};
        tme.cbSize = sizeof(tme); tme.dwFlags = TME_LEAVE; tme.hwndTrack = hwnd;
        TrackMouseEvent(&tme);
        SetHoveredButton(hwnd);
        break;
    }
    case WM_MOUSELEAVE:
        if (g_state.hoveredButton == hwnd) SetHoveredButton(nullptr);
        return 0;
    case WM_ERASEBKGND: {
        RECT rect{};
        GetClientRect(hwnd, &rect);
        FillSolidRectColor(reinterpret_cast<HDC>(wParam), rect, ParentColorForButton(hwnd));
        return 1;
    }
    }
    const auto it = g_buttonWndProcs.find(hwnd);
    return CallWindowProcW(it == g_buttonWndProcs.end() ? DefWindowProcW : it->second, hwnd, msg, wParam, lParam);
}

void SetButtonText(HWND hwnd, const wchar_t* text) { SetWindowTextW(hwnd, text); InvalidateRect(hwnd, nullptr, TRUE); }

void UpdateStatus(const std::wstring& text, COLORREF color) {
    g_state.statusText = text;
    g_state.statusColor = color;
    InvalidateRect(g_state.hwnd, nullptr, FALSE);
}

#if 0
void HandleInjectClient() {
    if (g_state.keyValue.empty()) {
        UpdateStatus(L"Сначала войдите в аккаунт", ERROR_COLOR);
        return;
    }
    UpdateStatus(L"Поиск Minecraft...", SOFT);
    UpdateWindow(g_state.hwnd);
    
    DWORD pid = 0;
    HWND mcHwnd = FindWindowW(L"GLFW30", nullptr);
    if (!mcHwnd) mcHwnd = FindWindowW(L"LWJGL", nullptr);
    if (mcHwnd) GetWindowThreadProcessId(mcHwnd, &pid);
    
    if (pid == 0) {
        UpdateStatus(L"Minecraft не запущен!", ERROR_COLOR);
        return;
    }
    
    UpdateStatus(L"Инжект...", SOFT);
    UpdateWindow(g_state.hwnd);
    
    std::wstring tempDir = GetTempPathStr() + L"jc_" + std::to_wstring(GetTickCount64());
    CreateDirectoryW(tempDir.c_str(), nullptr);
    
    std::wstring exeDir = GetExeDir();
    std::wstring agentPath = tempDir + L"\\agent.jar";
    std::wstring cheatPath = tempDir + L"\\cheat.jar";
    
    if (!CopyFileW((exeDir + L"\\agent.jar").c_str(), agentPath.c_str(), FALSE) ||
        !CopyFileW((exeDir + L"\\cheat.jar").c_str(), cheatPath.c_str(), FALSE)) {
        DeleteFileW(agentPath.c_str());
        DeleteFileW(cheatPath.c_str());
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(L"agent.jar или cheat.jar не найдены!", ERROR_COLOR);
        return;
    }
    
    std::wstring cmdLine = L"java -jar \"" + agentPath + L"\" " + std::to_wstring(pid);
    
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi{};
    
    if (CreateProcessW(nullptr, cmdLine.data(), nullptr, nullptr, FALSE,
                       CREATE_NO_WINDOW, nullptr, tempDir.c_str(), &si, &pi)) {
        WaitForSingleObject(pi.hProcess, 30000);
        CloseHandle(pi.hProcess);
        CloseHandle(pi.hThread);
        UpdateStatus(L"Инжект выполнен!", SUCCESS);
    } else {
        UpdateStatus(L"Ошибка запуска Java", ERROR_COLOR);
    }
    
    // НЕ удаляем tempDir - agent.jar ещё работает
}

void HandleClearClient() {
    UpdateStatus(L"Очистка...", SOFT);
    UpdateWindow(g_state.hwnd);
    
    std::wstring mcPath = GetMinecraftPath();
    bool cleaned = false;
    
    if (!mcPath.empty()) {
        if (DeleteFileW((mcPath + L"\\mods\\ownage-client.jar").c_str())) cleaned = true;
        if (DeleteFileW((mcPath + L"\\config\\ownage-config.json").c_str())) cleaned = true;
    }
    
    UpdateStatus(cleaned ? L"Клиент удален!" : L"Нечего очищать", cleaned ? SUCCESS : SOFT);
}

#endif
void HandlePrepareClient() {
    if (g_state.keyValue.empty()) {
        UpdateStatus(L"Login first", ERROR_COLOR);
        return;
    }

    std::lock_guard<std::mutex> lock(g_installMutex);
    if (g_installWatcherActive.load()) {
        UpdateStatus(L"Client is already prepared", SOFT);
        return;
    }

    if (FindMinecraftWindow()) {
        UpdateStatus(L"Close Minecraft first, then prepare the client", ERROR_COLOR);
        return;
    }

    const std::vector<std::wstring> modsDirs = CollectLegacyLauncherModsDirs();
    if (modsDirs.empty()) {
        UpdateStatus(L"Cannot locate Legacy Launcher folders", ERROR_COLOR);
        return;
    }

    const std::wstring tempDir = GetTempPathStr() + L"ownage-loader-" + std::to_wstring(GetTickCount64());
    if (!CreateDirectoryW(tempDir.c_str(), nullptr)) {
        UpdateStatus(L"Cannot create temp directory", ERROR_COLOR);
        return;
    }

    std::wstring runtimeFileName = L"ownage-client.jar";
    const ModLinkResult modLink = AttemptModLinkRequest(g_state.keyValue);
    if (!modLink.ok) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(modLink.error.empty() ? L"Cannot request mod link" : modLink.error, ERROR_COLOR);
        return;
    }
    if (!modLink.fileName.empty()) {
        runtimeFileName = SanitizeJarFileName(modLink.fileName);
    }
    const std::wstring tempJarPath = tempDir + L"\\" + runtimeFileName;

    DWORD downloadStatus = 0;
    std::vector<char> encryptedBody;
    std::wstring downloadError;
    if (!HttpGetBinary(modLink.downloadUrl, downloadStatus, encryptedBody, downloadError)) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(downloadError.empty() ? L"Cannot download encrypted mod" : downloadError, ERROR_COLOR);
        return;
    }
    if (downloadStatus >= 400) {
        wchar_t buffer[128] = {};
        std::swprintf(buffer, std::size(buffer), L"Mod download failed: HTTP %lu", downloadStatus);
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(buffer, ERROR_COLOR);
        return;
    }

    std::vector<unsigned char> encryptedBytes(encryptedBody.begin(), encryptedBody.end());
    std::wstring hashError;
    const std::string encryptedHash = ComputeSha256Hex(encryptedBytes, hashError);
    if (encryptedHash.empty()) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(hashError.empty() ? L"Cannot verify encrypted mod" : hashError, ERROR_COLOR);
        return;
    }
    if (_wcsicmp(Utf8ToWide(encryptedHash).c_str(), modLink.ciphertextSha256.c_str()) != 0) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(L"Encrypted mod hash mismatch", ERROR_COLOR);
        return;
    }

    const ModKeyResult modKey = AttemptModKeyRequest(g_state.keyValue, modLink.keyToken, modLink.ciphertextSha256);
    if (!modKey.ok) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(modKey.error.empty() ? L"Cannot request mod decryption key" : modKey.error, ERROR_COLOR);
        return;
    }

    std::vector<unsigned char> keyBytes;
    std::vector<unsigned char> nonceBytes;
    if (!Base64Decode(WideToUtf8(modKey.keyB64), keyBytes, hashError) || !Base64Decode(WideToUtf8(modKey.nonceB64), nonceBytes, hashError)) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(hashError.empty() ? L"Cannot decode mod decryption key" : hashError, ERROR_COLOR);
        return;
    }

    std::vector<unsigned char> plaintextBytes;
    std::wstring decryptError;
    if (!Aes256GcmDecrypt(encryptedBytes, keyBytes, nonceBytes, plaintextBytes, decryptError)) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(decryptError.empty() ? L"Cannot decrypt runtime mod" : decryptError, ERROR_COLOR);
        return;
    }

    const std::string plaintextHash = ComputeSha256Hex(plaintextBytes, hashError);
    if (plaintextHash.empty()) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(hashError.empty() ? L"Cannot verify decrypted mod" : hashError, ERROR_COLOR);
        return;
    }

    const std::wstring expectedPlaintextHash = modKey.plaintextSha256.empty() ? modLink.plaintextSha256 : modKey.plaintextSha256;
    if (_wcsicmp(Utf8ToWide(plaintextHash).c_str(), expectedPlaintextHash.c_str()) != 0) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(L"Decrypted mod hash mismatch", ERROR_COLOR);
        return;
    }

    if (!WriteBytesToFile(tempJarPath, plaintextBytes, downloadError)) {
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(downloadError.empty() ? L"Cannot save decrypted mod" : downloadError, ERROR_COLOR);
        return;
    }

    std::vector<std::wstring> createdLinks;
    for (const auto& modsDir : modsDirs) {
        if (!EnsureDirectoryExists(modsDir)) continue;
        DeleteBootstrapArtifactsInDirectory(modsDir);
        const std::wstring modLinkPath = modsDir + L"\\" + SanitizeJarFileName(g_state.linkFileName);
        if (FileExists(modLinkPath) && !DeleteFileW(modLinkPath.c_str())) continue;

        if (CreateHardLinkW(modLinkPath.c_str(), tempJarPath.c_str(), nullptr) != 0) {
            createdLinks.push_back(modLinkPath);
        }
    }

    if (createdLinks.empty()) {
        DeleteFileW(tempJarPath.c_str());
        RemoveDirectoryW(tempDir.c_str());
        UpdateStatus(L"Cannot place runtime mod into Legacy Launcher mods", ERROR_COLOR);
        return;
    }

    g_preparedClient.tempDir = tempDir;
    g_preparedClient.tempJarPath = tempJarPath;
    g_preparedClient.modLinkPaths = std::move(createdLinks);
    StartInstallWatcher();
}

void SetView(ViewMode view) {
    g_state.view = view;
    ShowWindow(g_state.keyEdit, view == ViewMode::Login ? SW_SHOW : SW_HIDE);
    ShowWindow(g_state.loginButton, view == ViewMode::Login ? SW_SHOW : SW_HIDE);
    ShowWindow(g_state.exitButton, view == ViewMode::Login ? SW_SHOW : SW_HIDE);
    const bool appVisible = view != ViewMode::Login;
    ShowWindow(g_state.logoutButton, appVisible ? SW_SHOW : SW_HIDE);
    ShowWindow(g_state.tabMain, appVisible ? SW_SHOW : SW_HIDE);
    ShowWindow(g_state.tabClient, appVisible ? SW_SHOW : SW_HIDE);
    ShowWindow(g_state.linkNameEdit, view == ViewMode::AppMain ? SW_SHOW : SW_HIDE);
    ShowWindow(g_state.prepareButton, view == ViewMode::AppMain ? SW_SHOW : SW_HIDE);
    g_buttonStyles[g_state.tabMain].kind = view == ViewMode::AppMain ? ButtonKind::TabActive : ButtonKind::TabInactive;
    g_buttonStyles[g_state.tabClient].kind = view == ViewMode::AppClient ? ButtonKind::TabActive : ButtonKind::TabInactive;
    InvalidateRect(g_state.hwnd, nullptr, TRUE);
}

void LayoutControls(HWND hwnd) {
    RECT client{};
    GetClientRect(hwnd, &client);
    g_state.shellRect = RectWH(SHELL_PAD, SHELL_PAD, client.right - SHELL_PAD * 2, client.bottom - SHELL_PAD * 2);
    g_state.titleBarRect = RectWH(g_state.shellRect.left + 22, g_state.shellRect.top + 14, g_state.shellRect.right - g_state.shellRect.left - 40, 36);
    g_state.rootRect = RectWH(g_state.shellRect.left + ROOT_PAD_X, g_state.titleBarRect.bottom + 8, g_state.shellRect.right - g_state.shellRect.left - ROOT_PAD_X * 2, g_state.shellRect.bottom - g_state.titleBarRect.bottom - 8 - ROOT_PAD_BOTTOM);
    g_state.loginCardRect = RectWH(g_state.rootRect.left + (g_state.rootRect.right - g_state.rootRect.left - 420) / 2, g_state.rootRect.top + (g_state.rootRect.bottom - g_state.rootRect.top - 420) / 2, 420, 420);
    g_state.inputOuterRect = RectWH(g_state.loginCardRect.left + 28, g_state.loginCardRect.top + 128, 364, 44);
    g_state.inputInnerRect = RectWH(g_state.inputOuterRect.left + 12, g_state.inputOuterRect.top + 8, 340, 28);
    g_state.headerRect = RectWH(g_state.rootRect.left, g_state.rootRect.top, g_state.rootRect.right - g_state.rootRect.left, 88);
    g_state.tabsRect = RectWH(g_state.rootRect.left, g_state.headerRect.bottom + 16, 338, 72);
    g_state.contentRect = RectWH(g_state.rootRect.left, g_state.tabsRect.bottom + 16, g_state.rootRect.right - g_state.rootRect.left, g_state.rootRect.bottom - (g_state.tabsRect.bottom + 16));
    const int contentWidth = g_state.contentRect.right - g_state.contentRect.left;
    const int innerGap = 20;
    const int cardWidth = (contentWidth - 18 - 18 - innerGap) / 2;
    g_state.mainLeftCardRect = RectWH(g_state.contentRect.left + 18, g_state.contentRect.top + 18, contentWidth - 36, 252);
    g_state.mainRightCardRect = RectWH(g_state.mainLeftCardRect.right + innerGap, g_state.contentRect.top + 18, cardWidth, 210);
    g_state.clientUserCardRect = RectWH(g_state.contentRect.left + 18, g_state.contentRect.top + 18, cardWidth, 150);
    g_state.clientExpiryCardRect = RectWH(g_state.clientUserCardRect.right + innerGap, g_state.contentRect.top + 18, cardWidth, 150);
    g_state.linkNameOuterRect = RectWH(g_state.mainLeftCardRect.left + 22, g_state.mainLeftCardRect.top + 112, g_state.mainLeftCardRect.right - g_state.mainLeftCardRect.left - 44, 44);
    g_state.linkNameInnerRect = RectWH(g_state.linkNameOuterRect.left + 12, g_state.linkNameOuterRect.top + 8, g_state.linkNameOuterRect.right - g_state.linkNameOuterRect.left - 24, 28);
    MoveWindow(g_state.closeButton, g_state.shellRect.right - 62, g_state.shellRect.top + 14, 44, 36, TRUE);
    MoveWindow(g_state.keyEdit, g_state.inputInnerRect.left, g_state.inputInnerRect.top, g_state.inputInnerRect.right - g_state.inputInnerRect.left, g_state.inputInnerRect.bottom - g_state.inputInnerRect.top, TRUE);
    MoveWindow(g_state.loginButton, g_state.loginCardRect.left + 28, g_state.loginCardRect.top + 228, 364, 42, TRUE);
    MoveWindow(g_state.exitButton, g_state.loginCardRect.left + 28, g_state.loginCardRect.top + 280, 364, 42, TRUE);
    MoveWindow(g_state.logoutButton, g_state.headerRect.right - 130, g_state.headerRect.top + 25, 110, 38, TRUE);
    MoveWindow(g_state.tabMain, g_state.tabsRect.left + 14, g_state.tabsRect.top + 14, 150, 42, TRUE);
    MoveWindow(g_state.tabClient, g_state.tabsRect.left + 174, g_state.tabsRect.top + 14, 150, 42, TRUE);
    MoveWindow(g_state.linkNameEdit, g_state.linkNameInnerRect.left, g_state.linkNameInnerRect.top, g_state.linkNameInnerRect.right - g_state.linkNameInnerRect.left, g_state.linkNameInnerRect.bottom - g_state.linkNameInnerRect.top, TRUE);
    MoveWindow(g_state.prepareButton, g_state.mainLeftCardRect.left + 20, g_state.mainLeftCardRect.top + 182, g_state.mainLeftCardRect.right - g_state.mainLeftCardRect.left - 40, 48, TRUE);
    ApplyRoundedRegion(g_state.closeButton, 12);
    ApplyRoundedRegion(g_state.loginButton, 12); ApplyRoundedRegion(g_state.exitButton, 12);
    ApplyRoundedRegion(g_state.logoutButton, 12);
    ApplyRoundedRegion(g_state.tabMain, 14); ApplyRoundedRegion(g_state.tabClient, 14);
    ApplyRoundedRegion(g_state.linkNameEdit, 10);
    ApplyRoundedRegion(g_state.prepareButton, 14);
}

void RenderMainView() {
    std::wstring username = g_state.telegramUsername;
    if (username != L"-" && !username.empty() && username.front() != L'@') username = L"@" + username;
    g_state.telegramUsername = username;
    SetView(ViewMode::AppMain);
}

void Logout() {
    g_state.keyValue.clear();
    g_state.telegramId = L"-"; g_state.telegramUsername = L"-"; g_state.expiresAt = L"-";
    SetWindowTextW(g_state.keyEdit, L"");
    DeleteSession();
    UpdateStatus(L"Сессия очищена", SOFT);
    SetView(ViewMode::Login);
    SetFocus(g_state.keyEdit);
}

void AttemptLogin(bool silent) {
    wchar_t buffer[256] = {};
    GetWindowTextW(g_state.keyEdit, buffer, static_cast<int>(std::size(buffer)));
    std::wstring key = ToUpperCopy(Trim(buffer));
    SetWindowTextW(g_state.keyEdit, key.c_str());
    if (key.empty()) { if (!silent) UpdateStatus(L"Вставьте ключ из тг бота", ERROR_COLOR); return; }
    UpdateStatus(L"Проверка ключа...", SOFT);
    UpdateWindow(g_state.hwnd);
    const LoginResult result = AttemptLoginRequest(key);
    if (!result.ok) { UpdateStatus(silent ? L"" : result.error, silent ? SOFT : ERROR_COLOR); return; }
    g_state.keyValue = key;
    g_state.telegramId = result.telegramId; g_state.telegramUsername = result.telegramUsername; g_state.expiresAt = result.expiresAt;
    SaveSession(key);
    UpdateStatus(L"Вход выполнен", SUCCESS);
    RenderMainView();
}

void RestoreSession() {
    const std::wstring key = LoadSessionKey();
    if (key.empty()) { SetFocus(g_state.keyEdit); return; }
    SetWindowTextW(g_state.keyEdit, key.c_str());
    AttemptLogin(true);
}

void InitFonts() {
    LOGFONTW lf{};
    wcscpy_s(lf.lfFaceName, L"Segoe UI");
    lf.lfQuality = CLEARTYPE_QUALITY;
    lf.lfHeight = -24; lf.lfWeight = FW_BOLD; g_fontTitleLarge = CreateFontIndirectW(&lf);
    lf.lfHeight = -21; g_fontTitle = CreateFontIndirectW(&lf);
    lf.lfHeight = -16; lf.lfWeight = FW_NORMAL; g_fontBody = CreateFontIndirectW(&lf);
    lf.lfHeight = -14; g_fontSmall = CreateFontIndirectW(&lf);
    lf.lfHeight = -20; lf.lfWeight = FW_BOLD; g_fontValue = CreateFontIndirectW(&lf);
    lf.lfHeight = -15; g_fontButton = CreateFontIndirectW(&lf);
    lf.lfHeight = -15; g_fontClose = CreateFontIndirectW(&lf);
}

void FreeFonts() {
    DeleteObject(g_fontTitleLarge); DeleteObject(g_fontTitle);
    DeleteObject(g_fontBody); DeleteObject(g_fontSmall);
    DeleteObject(g_fontValue); DeleteObject(g_fontButton); DeleteObject(g_fontClose);
}

HWND CreateButton(HWND parent, int id, const wchar_t* text) {
    HWND hwnd = CreateWindowExW(0, L"BUTTON", text, WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_OWNERDRAW, 0, 0, 10, 10, parent, reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), GetModuleHandleW(nullptr), nullptr);
    g_buttonWndProcs[hwnd] = reinterpret_cast<WNDPROC>(SetWindowLongPtrW(hwnd, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(ButtonProc)));
    return hwnd;
}

void CreateUi(HWND hwnd) {
    g_state.hwnd = hwnd;
    g_state.keyEdit = CreateWindowExW(0, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL, 0, 0, 10, 10, hwnd, reinterpret_cast<HMENU>(static_cast<INT_PTR>(IDC_KEY_EDIT)), GetModuleHandleW(nullptr), nullptr);
    g_state.linkNameEdit = CreateWindowExW(0, L"EDIT", g_state.linkFileName.c_str(), WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL, 0, 0, 10, 10, hwnd, reinterpret_cast<HMENU>(static_cast<INT_PTR>(IDC_LINKNAME_EDIT)), GetModuleHandleW(nullptr), nullptr);
    SendMessageW(g_state.keyEdit, WM_SETFONT, reinterpret_cast<WPARAM>(g_fontBody), TRUE);
    SendMessageW(g_state.keyEdit, EM_SETLIMITTEXT, 128, 0);
    SendMessageW(g_state.linkNameEdit, WM_SETFONT, reinterpret_cast<WPARAM>(g_fontBody), TRUE);
    SendMessageW(g_state.linkNameEdit, EM_SETLIMITTEXT, 80, 0);
    g_state.loginButton = CreateButton(hwnd, IDC_LOGIN_BUTTON, L"Войти");
    g_state.exitButton = CreateButton(hwnd, IDC_EXIT_BUTTON, L"Выход");
    g_state.closeButton = CreateButton(hwnd, IDC_CLOSE_BUTTON, L"X");
    g_state.logoutButton = CreateButton(hwnd, IDC_LOGOUT_BUTTON, L"Выйти");
    g_state.tabMain = CreateButton(hwnd, IDC_TAB_MAIN, L"Main");
    g_state.tabClient = CreateButton(hwnd, IDC_TAB_CLIENT, L"Client");
    g_state.prepareButton = CreateButton(hwnd, IDC_PREPARE_BUTTON, L"Inject Client");
    RegisterButton(g_state.loginButton, ButtonKind::Primary, g_fontButton);
    RegisterButton(g_state.exitButton, ButtonKind::Secondary, g_fontButton);
    RegisterButton(g_state.closeButton, ButtonKind::Close, g_fontClose);
    RegisterButton(g_state.logoutButton, ButtonKind::Primary, g_fontButton);
    RegisterButton(g_state.tabMain, ButtonKind::TabActive, g_fontButton);
    RegisterButton(g_state.tabClient, ButtonKind::TabInactive, g_fontButton);
    RegisterButton(g_state.prepareButton, ButtonKind::Primary, g_fontButton);
    LayoutControls(hwnd);
    SetView(ViewMode::Login);
}

void PaintShell(HDC hdc) {
    FillRoundRect(hdc, g_state.shellRect, 26, PANEL, BORDER, 1);
    RECT titleRect = RectWH(g_state.headerRect.left + 18, g_state.titleBarRect.top, 300, 36);
    DrawTextLine(hdc, L"Ownage Loader", titleRect, g_fontTitle, ACCENT, DT_LEFT | DT_VCENTER | DT_SINGLELINE);
}

void PaintLogin(HDC hdc) {
    FillRoundRect(hdc, g_state.loginCardRect, 24, CARD, BORDER, 1);
    RECT rect = RectWH(g_state.loginCardRect.left + 28, g_state.loginCardRect.top + 34, 300, 32);
    DrawTextLine(hdc, L"Ownage Loader", rect, g_fontTitleLarge, TEXT, DT_LEFT | DT_SINGLELINE);
    rect = RectWH(g_state.loginCardRect.left + 28, g_state.loginCardRect.top + 78, 320, 40);
    DrawTextLine(hdc, L"Используйте ключ из Telegram бота", rect, g_fontBody, SOFT, DT_LEFT | DT_WORDBREAK);
    FillRoundRect(hdc, g_state.inputOuterRect, 12, PRESS, BORDER, 1);
    RECT statusRect = RectWH(g_state.loginCardRect.left + 28, g_state.loginCardRect.top + 184, 364, 30);
    DrawTextLine(hdc, g_state.statusText, statusRect, g_fontSmall, g_state.statusColor, DT_LEFT | DT_WORDBREAK);
}

void PaintAppHeader(HDC hdc) {
    FillRoundRect(hdc, g_state.headerRect, 22, CARD, BORDER, 1);
    FillRoundRect(hdc, g_state.tabsRect, 20, CARD, BORDER, 1);
    FillRoundRect(hdc, g_state.contentRect, 24, CONTENT_BG, BORDER, 1);
    RECT titleRect = RectWH(g_state.headerRect.left + 22, g_state.headerRect.top + 18, 260, 24);
    DrawTextLine(hdc, L"Ownage Client", titleRect, g_fontTitle, ACCENT, DT_LEFT | DT_SINGLELINE);
    const std::wstring subtitle = L"Telegram ID: " + g_state.telegramId + L"    Устройство: " + GetComputerNameString();
    RECT subtitleRect = RectWH(g_state.headerRect.left + 22, g_state.headerRect.top + 45, 620, 20);
    DrawTextLine(hdc, subtitle, subtitleRect, g_fontSmall, SOFT, DT_LEFT | DT_SINGLELINE);
}

void PaintActionCard(HDC hdc, const RECT& rect, const std::wstring& title, const std::wstring& description) {
    FillRoundRect(hdc, rect, 20, CARD_ALT, BORDER, 1);
    RECT titleRect = RectWH(rect.left + 22, rect.top + 22, rect.right - rect.left - 44, 24);
    DrawTextLine(hdc, title, titleRect, g_fontTitle, TEXT, DT_LEFT | DT_SINGLELINE);
    RECT descRect = RectWH(rect.left + 22, rect.top + 56, rect.right - rect.left - 44, 50);
    DrawTextLine(hdc, description, descRect, g_fontSmall, SOFT, DT_LEFT | DT_WORDBREAK);
}

void PaintInfoCard(HDC hdc, const RECT& rect, const std::wstring& title, const std::wstring& value) {
    FillRoundRect(hdc, rect, 20, CARD_ALT, BORDER, 1);
    RECT titleRect = RectWH(rect.left + 20, rect.top + 22, rect.right - rect.left - 40, 18);
    DrawTextLine(hdc, title, titleRect, g_fontSmall, SOFT, DT_LEFT | DT_SINGLELINE);
    RECT valueRect = RectWH(rect.left + 20, rect.top + 54, rect.right - rect.left - 40, 30);
    DrawTextLine(hdc, value, valueRect, g_fontValue, TEXT, DT_LEFT | DT_SINGLELINE);
}

void PaintAppContent(HDC hdc) {
    if (g_state.view == ViewMode::AppMain) {
        PaintActionCard(hdc, g_state.mainLeftCardRect, L"Inject Client", L"Prepare the temporary Fabric mod before the next Minecraft launch.");
        RECT labelRect = RectWH(g_state.linkNameOuterRect.left, g_state.linkNameOuterRect.top - 24, 280, 18);
    DrawTextLine(hdc, L"Bootstrap file name", labelRect, g_fontSmall, SOFT, DT_LEFT | DT_SINGLELINE);
        FillRoundRect(hdc, g_state.linkNameOuterRect, 12, PRESS, BORDER, 1);
    } else {
        PaintInfoCard(hdc, g_state.clientUserCardRect, L"Username", g_state.telegramUsername.empty() ? L"-" : g_state.telegramUsername);
        PaintInfoCard(hdc, g_state.clientExpiryCardRect, L"Subscription Until", g_state.expiresAt.empty() ? L"-" : g_state.expiresAt);
    }
    if (!g_state.statusText.empty()) {
        RECT statusRect = RectWH(g_state.contentRect.left + 22, g_state.contentRect.bottom - 38, g_state.contentRect.right - g_state.contentRect.left - 44, 20);
        DrawTextLine(hdc, g_state.statusText, statusRect, g_fontSmall, g_state.statusColor, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);
    }
}

void PaintAll(HWND hwnd) {
    PAINTSTRUCT ps{};
    HDC hdc = BeginPaint(hwnd, &ps);
    RECT client{};
    GetClientRect(hwnd, &client);
    HDC memDc = CreateCompatibleDC(hdc);
    HBITMAP memBmp = CreateCompatibleBitmap(hdc, client.right, client.bottom);
    HGDIOBJ oldBmp = SelectObject(memDc, memBmp);
    FillSolidRectColor(memDc, client, BG);
    PaintShell(memDc);
    if (g_state.view == ViewMode::Login) PaintLogin(memDc);
    else { PaintAppHeader(memDc); PaintAppContent(memDc); }
    BitBlt(hdc, 0, 0, client.right, client.bottom, memDc, 0, 0, SRCCOPY);
    SelectObject(memDc, oldBmp); DeleteObject(memBmp); DeleteDC(memDc);
    EndPaint(hwnd, &ps);
}

LRESULT DrawButton(const DRAWITEMSTRUCT* dis) {
    const auto it = g_buttonStyles.find(dis->hwndItem);
    const ButtonKind kind = it == g_buttonStyles.end() ? ButtonKind::Primary : it->second.kind;
    RECT rect = dis->rcItem;
    const bool selected = (dis->itemState & ODS_SELECTED) != 0;
    const bool hot = g_state.hoveredButton == dis->hwndItem;
    COLORREF fill = PRESS, border = BORDER, textColor = TEXT;
    int radius = 14;
    switch (kind) {
    case ButtonKind::Primary: fill = selected ? HOVER : PRESS; break;
    case ButtonKind::Secondary: fill = selected ? PRESS : PANEL; textColor = SOFT; break;
    case ButtonKind::Danger: fill = selected ? RGB(70, 40, 40) : RGB(50, 28, 28); border = RGB(88, 54, 54); break;
    case ButtonKind::TabActive: fill = selected ? HOVER : PRESS; break;
    case ButtonKind::TabInactive: fill = selected ? HOVER : CARD; textColor = SOFT; break;
    case ButtonKind::Close: fill = selected ? HOVER : PRESS; radius = 12; break;
    }
    if (hot && !selected) fill = HOVER;
    FillSolidRectColor(dis->hDC, rect, ParentColorForButton(dis->hwndItem));
    FillRoundRect(dis->hDC, rect, radius, fill, border, 1);
    wchar_t text[128] = {};
    GetWindowTextW(dis->hwndItem, text, static_cast<int>(std::size(text)));
    HFONT font = kind == ButtonKind::Close ? g_fontClose : g_fontButton;
    DrawTextLine(dis->hDC, text, rect, font, textColor, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    return TRUE;
}

LRESULT CALLBACK WindowProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
    case WM_CREATE:
        CreateUi(hwnd);
        PostMessageW(hwnd, WM_APP_RESTORE_SESSION, 0, 0);
        return 0;
    case WM_APP_RESTORE_SESSION:
        RestoreSession();
        return 0;
    case WM_APP_SET_STATUS: {
        auto* payload = reinterpret_cast<StatusPayload*>(wParam);
        if (payload) {
            UpdateStatus(payload->text, payload->color);
            delete payload;
        }
        return 0;
    }
    case WM_SIZE:
        LayoutControls(hwnd);
        InvalidateRect(hwnd, nullptr, TRUE);
        return 0;
    case WM_GETMINMAXINFO: {
        auto* info = reinterpret_cast<MINMAXINFO*>(lParam);
        info->ptMinTrackSize.x = MIN_WIDTH;
        info->ptMinTrackSize.y = MIN_HEIGHT;
        return 0;
    }
    case WM_NCHITTEST: {
        const LRESULT hit = DefWindowProcW(hwnd, msg, wParam, lParam);
        if (hit != HTCLIENT) return hit;
        RECT title = g_state.titleBarRect;
        MapWindowPoints(hwnd, nullptr, reinterpret_cast<POINT*>(&title), 2);
        RECT closeRect{};
        GetWindowRect(g_state.closeButton, &closeRect);
        POINT pt{GET_X_LPARAM(lParam), GET_Y_LPARAM(lParam)};
        if (PtInRect(&title, pt) && !PtInRect(&closeRect, pt)) return HTCAPTION;
        return HTCLIENT;
    }
    case WM_CTLCOLORSTATIC:
    case WM_CTLCOLOREDIT: {
        HDC hdc = reinterpret_cast<HDC>(wParam);
        SetTextColor(hdc, TEXT);
        SetBkColor(hdc, PRESS);
        static HBRUSH editBrush = CreateSolidBrush(PRESS);
        return reinterpret_cast<LRESULT>(editBrush);
    }
    case WM_DRAWITEM:
        return DrawButton(reinterpret_cast<DRAWITEMSTRUCT*>(lParam));
    case WM_COMMAND: {
        const int id = LOWORD(wParam);
        const int code = HIWORD(wParam);
        if (id == IDC_LOGIN_BUTTON && code == BN_CLICKED) { AttemptLogin(false); return 0; }
        if (id == IDC_EXIT_BUTTON && code == BN_CLICKED) { DestroyWindow(hwnd); return 0; }
        if (id == IDC_CLOSE_BUTTON && code == BN_CLICKED) { DestroyWindow(hwnd); return 0; }
        if (id == IDC_LOGOUT_BUTTON && code == BN_CLICKED) { Logout(); return 0; }
        if (id == IDC_TAB_MAIN && code == BN_CLICKED) { SetView(ViewMode::AppMain); return 0; }
        if (id == IDC_TAB_CLIENT && code == BN_CLICKED) { SetView(ViewMode::AppClient); return 0; }
        if (id == IDC_PREPARE_BUTTON && code == BN_CLICKED) { HandlePrepareClient(); return 0; }
        if (id == IDC_KEY_EDIT && code == EN_UPDATE) {
            wchar_t text[256] = {};
            GetWindowTextW(g_state.keyEdit, text, static_cast<int>(std::size(text)));
            std::wstring upper = ToUpperCopy(text);
            if (upper != text) {
                DWORD start = 0, end = 0;
                SendMessageW(g_state.keyEdit, EM_GETSEL, reinterpret_cast<WPARAM>(&start), reinterpret_cast<LPARAM>(&end));
                SetWindowTextW(g_state.keyEdit, upper.c_str());
                SendMessageW(g_state.keyEdit, EM_SETSEL, start, end);
            }
            return 0;
        }
        if (id == IDC_LINKNAME_EDIT && code == EN_UPDATE) {
            wchar_t text[256] = {};
            GetWindowTextW(g_state.linkNameEdit, text, static_cast<int>(std::size(text)));
            g_state.linkFileName = text;
            return 0;
        }
        break;
    }
    case WM_KEYDOWN:
        if (wParam == VK_RETURN && GetFocus() == g_state.keyEdit) { AttemptLogin(false); return 0; }
        break;
    case WM_PAINT:
        PaintAll(hwnd);
        return 0;
    case WM_DESTROY:
        g_cancelInstallWatcher = true;
        g_state.hwnd = nullptr;
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wParam, lParam);
}

void CenterWindow(HWND hwnd) {
    RECT windowRect{};
    GetWindowRect(hwnd, &windowRect);
    const int width = windowRect.right - windowRect.left;
    const int height = windowRect.bottom - windowRect.top;
    RECT work{};
    SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0);
    const int x = work.left + (work.right - work.left - width) / 2;
    const int y = work.top + (work.bottom - work.top - height) / 2;
    SetWindowPos(hwnd, nullptr, x, y, 0, 0, SWP_NOZORDER | SWP_NOSIZE);
}

}  // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int showCmd) {
    InitFonts();
    WNDCLASSW wc{};
    wc.lpfnWndProc = WindowProc;
    wc.hInstance = instance;
    wc.lpszClassName = kWindowClass;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.hbrBackground = CreateSolidBrush(BG);
    RegisterClassW(&wc);
    HWND hwnd = CreateWindowExW(0, kWindowClass, kWindowTitle, WS_POPUP | WS_MINIMIZEBOX | WS_SYSMENU, CW_USEDEFAULT, CW_USEDEFAULT, WINDOW_WIDTH, WINDOW_HEIGHT, nullptr, nullptr, instance, nullptr);
    if (!hwnd) { FreeFonts(); return 1; }
    CenterWindow(hwnd);
    ShowWindow(hwnd, showCmd);
    UpdateWindow(hwnd);
    MSG msg{};
    while (GetMessageW(&msg, nullptr, 0, 0)) { TranslateMessage(&msg); DispatchMessageW(&msg); }
    FreeFonts();
    return static_cast<int>(msg.wParam);
}
