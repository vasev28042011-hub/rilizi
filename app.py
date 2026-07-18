import ctypes
import json
import os
import socket
import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path
from urllib import error, request

import customtkinter as ctk


BG = "#070707"
PANEL = "#0E0E10"
CARD = "#131316"
CARD_ALT = "#16161B"
BORDER = "#303036"
SOFT = "#9A9AA0"
TEXT = "#F3F3F5"
PRESS = "#202026"
HOVER = "#2A2A30"
SUCCESS = "#7DB784"
ERROR = "#D98A8A"
ACCENT = "#C9D8F6"

BASE_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
SESSION_PATH = Path(os.getenv("OWNAGE_SESSION_PATH", BASE_DIR / "session.json"))

API_HOST = os.getenv("OWNAGE_API_HOST", "127.0.0.1").strip()
API_PORT = int(os.getenv("OWNAGE_API_PORT", "8787").strip())
LOCAL_API_URL = f"http://{API_HOST}:{API_PORT}".rstrip("/")
PUBLIC_API_URL = os.getenv("OWNAGE_PUBLIC_API_BASE_URL", "").strip().rstrip("/")
API_BASE_URL = os.getenv("OWNAGE_API_BASE_URL", PUBLIC_API_URL or LOCAL_API_URL).rstrip("/")
API_WORKER_BASE_URL = os.getenv("OWNAGE_API_WORKER_BASE_URL", "").strip().rstrip("/")
API_ALLOW_WORKER_FALLBACK = (
    os.getenv("OWNAGE_API_ALLOW_WORKER_FALLBACK", "0").strip().lower() in {"1", "true", "yes"}
)

APP_ID = "ownage.loader.app"
WINDOW_WIDTH = 980
WINDOW_HEIGHT = 680
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
GCLP_HICON = -14
GCLP_HICONSM = -34


def iter_backend_bases():
    seen = set()
    preferred = [API_BASE_URL]
    if API_BASE_URL != LOCAL_API_URL:
        preferred.append(LOCAL_API_URL)
    if API_ALLOW_WORKER_FALLBACK and API_WORKER_BASE_URL:
        preferred.append(API_WORKER_BASE_URL)

    for candidate in preferred:
        normalized = (candidate or "").rstrip("/")
        if normalized and normalized not in seen:
            seen.add(normalized)
            yield normalized


def friendly_api_error(message):
    text = str(message or "").strip()
    lowered = text.lower()

    if "error code: 1010" in lowered or "access denied" in lowered:
        return "Доступ к серверу отклонен. Проверьте публичный адрес backend."
    if "forbidden" in lowered:
        return "Сервер отклонил запрос. Проверьте адрес backend и настройки доступа."
    if "connection refused" in lowered or "подключение не установлено" in lowered:
        return "Backend недоступен. Проверьте, что backend запущен локально или указан публичный URL."
    if "timed out" in lowered or "превышен интервал ожидания" in lowered:
        return "Сервер не ответил вовремя. Проверьте адрес backend и доступность хоста."
    return text or "Не удалось подключиться к серверу"


def api_post(path, payload):
    data = json.dumps(payload).encode("utf-8")
    last_error = None

    for base_url in iter_backend_bases():
        req = request.Request(
            f"{base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=8) as response:
                return json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = {"ok": False, "error": body or f"HTTP {exc.code}"}

            if exc.code in {403, 404, 429, 500, 502, 503, 504}:
                last_error = friendly_api_error(parsed.get("error") or f"HTTP {exc.code}")
                continue
            return parsed
        except error.URLError as exc:
            last_error = friendly_api_error(exc.reason)
            continue

    return {"ok": False, "error": friendly_api_error(last_error)}


def format_datetime(value):
    if not value:
        return "-"

    try:
        normalized = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone()
        return parsed.strftime("%d.%m.%Y | %H:%M")
    except ValueError:
        return str(value)


def icon_search_roots():
    roots = [BASE_DIR, RUNTIME_DIR]
    if getattr(sys, "frozen", False):
        roots.insert(0, Path(sys.executable).resolve().parent)
    return roots


def locate_icon(*names):
    for root in icon_search_roots():
        for name in names:
            path = root / name
            if path.exists():
                return path
    return None


class OwnageApp(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        super().__init__()

        self.user_data = None
        self.key_value = ""
        self._drag_start_x = 0
        self._drag_start_y = 0
        self._icon_image = None
        self._win32_icons = []
        self._set_windows_app_id()
        self.geometry(self._center_geometry(WINDOW_WIDTH, WINDOW_HEIGHT))
        self.minsize(920, 620)
        self.title("Ownage Loader")
        self.configure(fg_color=BG)
        self.overrideredirect(True)

        self._apply_icon()
        self._build_ui()

        self.after(50, self._force_taskbar_window)
        self.after(100, self._restore_session)

    def _set_windows_app_id(self):
        if os.name != "nt":
            return
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass

    def _apply_icon(self):
        ico_path = locate_icon("default_loader_icon.ico")
        png_path = locate_icon("default_loader_icon.png")

        try:
            if ico_path:
                ico_value = str(ico_path)
                self.iconbitmap(default=ico_value)
                self.wm_iconbitmap(ico_value)
                self._apply_windows_icon(ico_value)
        except Exception:
            pass

        try:
            if png_path:
                self._icon_image = tk.PhotoImage(file=str(png_path))
                self.iconphoto(True, self._icon_image)
        except Exception:
            pass

    def _apply_windows_icon(self, ico_path):
        if os.name != "nt":
            return

        try:
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
            load_image = ctypes.windll.user32.LoadImageW
            send_message = ctypes.windll.user32.SendMessageW
            set_class_long = getattr(ctypes.windll.user32, "SetClassLongPtrW", None)
            if set_class_long is None:
                set_class_long = ctypes.windll.user32.SetClassLongW

            big_icon = load_image(
                0,
                ico_path,
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            small_icon = load_image(
                0,
                ico_path,
                IMAGE_ICON,
                16,
                16,
                LR_LOADFROMFILE,
            )

            if big_icon:
                send_message(hwnd, WM_SETICON, ICON_BIG, big_icon)
                set_class_long(hwnd, GCLP_HICON, big_icon)
                self._win32_icons.append(big_icon)
            if small_icon:
                send_message(hwnd, WM_SETICON, ICON_SMALL, small_icon)
                set_class_long(hwnd, GCLP_HICONSM, small_icon)
                self._win32_icons.append(small_icon)
        except Exception:
            pass

    def _force_taskbar_window(self):
        if os.name != "nt":
            return

        try:
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            style = style & ~0x00000080
            style = style | 0x00040000
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, style)
            self.withdraw()
            self.after(10, self.deiconify)
            self.after(20, self._apply_icon)
        except Exception:
            pass

    def _center_geometry(self, width, height):
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        pos_x = max((screen_w - width) // 2, 40)
        pos_y = max((screen_h - height) // 2, 40)
        return f"{width}x{height}+{pos_x}+{pos_y}"

    def _build_ui(self):
        self.shell = ctk.CTkFrame(
            self,
            fg_color=PANEL,
            corner_radius=26,
            border_width=1,
            border_color=BORDER,
        )
        self.shell.pack(fill="both", expand=True, padx=8, pady=8)

        self.titlebar = ctk.CTkFrame(self.shell, fg_color="transparent")
        self.titlebar.pack(fill="x", padx=18, pady=(14, 8))
        self.titlebar.grid_columnconfigure(0, weight=1)
        self.titlebar.bind("<ButtonPress-1>", self._start_move)
        self.titlebar.bind("<B1-Motion>", self._on_move)

        self.title_label = ctk.CTkLabel(
            self.titlebar,
            text="Ownage Loader",
            text_color=ACCENT,
            font=ctk.CTkFont(size=21, weight="bold"),
        )
        self.title_label.grid(row=0, column=0, sticky="w")
        self.title_label.bind("<ButtonPress-1>", self._start_move)
        self.title_label.bind("<B1-Motion>", self._on_move)

        self.close_button = ctk.CTkButton(
            self.titlebar,
            text="X",
            width=44,
            height=36,
            corner_radius=12,
            fg_color=PRESS,
            hover_color=HOVER,
            text_color=TEXT,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self.destroy,
        )
        self.close_button.grid(row=0, column=1, sticky="e")

        self.root_frame = ctk.CTkFrame(self.shell, fg_color="transparent")
        self.root_frame.pack(fill="both", expand=True, padx=18, pady=(0, 18))

        self.login_page = ctk.CTkFrame(self.root_frame, fg_color="transparent")
        self.app_page = ctk.CTkFrame(self.root_frame, fg_color="transparent")

        self._build_login_page()
        self._build_app_page()
        self._show_page(self.login_page)

    def _build_login_page(self):
        wrapper = ctk.CTkFrame(self.login_page, fg_color="transparent")
        wrapper.pack(fill="both", expand=True)

        card = ctk.CTkFrame(
            wrapper,
            width=420,
            height=420,
            fg_color=CARD,
            corner_radius=24,
            border_width=1,
            border_color=BORDER,
        )
        card.place(relx=0.5, rely=0.5, anchor="center")
        card.pack_propagate(False)

        title = ctk.CTkLabel(
            card,
            text="Ownage Loader",
            text_color=TEXT,
            font=ctk.CTkFont(size=24, weight="bold"),
        )
        title.pack(anchor="w", padx=28, pady=(34, 8))

        description = ctk.CTkLabel(
            card,
            text="Используйте ключ из Telegram бота",
            justify="left",
            text_color=SOFT,
            font=ctk.CTkFont(size=14),
        )
        description.pack(anchor="w", padx=28)

        self.key_entry = ctk.CTkEntry(
            card,
            height=44,
            corner_radius=12,
            border_width=1,
            border_color=BORDER,
            fg_color=PRESS,
            text_color=TEXT,
            placeholder_text="XXXXX-XXXXX-XXXXX-XXXXX",
            font=ctk.CTkFont(size=16),
        )
        self.key_entry.pack(fill="x", padx=28, pady=(24, 10))
        self._bind_entry_shortcuts(self.key_entry)

        self.status_label = ctk.CTkLabel(
            card,
            text="",
            text_color=SOFT,
            anchor="w",
            justify="left",
            font=ctk.CTkFont(size=13),
        )
        self.status_label.pack(fill="x", padx=28, pady=(0, 18))

        login_button = ctk.CTkButton(
            card,
            text="Войти",
            height=42,
            corner_radius=12,
            fg_color=PRESS,
            hover_color=HOVER,
            text_color=TEXT,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._handle_login,
        )
        login_button.pack(fill="x", padx=28, pady=(0, 10))

        exit_button = ctk.CTkButton(
            card,
            text="Выход",
            height=42,
            corner_radius=12,
            fg_color=PANEL,
            hover_color=PRESS,
            border_width=1,
            border_color=BORDER,
            text_color=SOFT,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self.destroy,
        )
        exit_button.pack(fill="x", padx=28)

        self.key_entry.bind("<Return>", lambda _event: self._handle_login())

    def _build_app_page(self):
        self.app_page.grid_columnconfigure(0, weight=1)
        self.app_page.grid_rowconfigure(2, weight=1)

        self.header = ctk.CTkFrame(
            self.app_page,
            fg_color=CARD,
            corner_radius=22,
            border_width=1,
            border_color=BORDER,
            height=88,
        )
        self.header.grid(row=0, column=0, sticky="ew")
        self.header.grid_columnconfigure(0, weight=1)
        self.header.grid_propagate(False)

        header_left = ctk.CTkFrame(self.header, fg_color="transparent")
        header_left.grid(row=0, column=0, sticky="w", padx=22, pady=18)

        header_title = ctk.CTkLabel(
            header_left,
            text="Ownage Client",
            text_color=ACCENT,
            font=ctk.CTkFont(size=18, weight="bold"),
        )
        header_title.pack(anchor="w")

        self.subtitle_label = ctk.CTkLabel(
            header_left,
            text="",
            text_color=SOFT,
            font=ctk.CTkFont(size=13),
        )
        self.subtitle_label.pack(anchor="w", pady=(3, 0))

        logout_button = ctk.CTkButton(
            self.header,
            text="Выйти",
            width=110,
            height=38,
            corner_radius=12,
            fg_color=PRESS,
            hover_color=HOVER,
            text_color=TEXT,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._logout,
        )
        logout_button.grid(row=0, column=1, sticky="e", padx=20, pady=20)

        self.tabs_frame = ctk.CTkFrame(
            self.app_page,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
            width=338,
            height=72,
        )
        self.tabs_frame.grid(row=1, column=0, sticky="w", pady=(16, 16))
        self.tabs_frame.grid_propagate(False)

        self.main_tab_button = ctk.CTkButton(
            self.tabs_frame,
            text="Main",
            width=150,
            height=42,
            corner_radius=14,
            fg_color=PRESS,
            hover_color=HOVER,
            text_color=TEXT,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=lambda: self._switch_page("main"),
        )
        self.main_tab_button.place(x=14, y=14)

        self.client_tab_button = ctk.CTkButton(
            self.tabs_frame,
            text="Client",
            width=150,
            height=42,
            corner_radius=14,
            fg_color="transparent",
            hover_color=PRESS,
            text_color=SOFT,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=lambda: self._switch_page("client"),
        )
        self.client_tab_button.place(x=174, y=14)

        self.content_frame = ctk.CTkFrame(
            self.app_page,
            fg_color="#0A0A0C",
            corner_radius=24,
            border_width=1,
            border_color=BORDER,
        )
        self.content_frame.grid(row=2, column=0, sticky="nsew")
        self.content_frame.grid_columnconfigure(0, weight=1)
        self.content_frame.grid_rowconfigure(0, weight=1)

        self.main_page = ctk.CTkFrame(self.content_frame, fg_color="transparent")
        self.client_page = ctk.CTkFrame(self.content_frame, fg_color="transparent")

        self._build_main_content()
        self._build_client_content()
        self._switch_page("main")

    def _build_main_content(self):
        self.main_page.grid_columnconfigure(0, weight=1)
        self.main_page.grid_columnconfigure(1, weight=1)

        left_card = self._create_action_card(
            self.main_page,
            title="Inject Client",
            description="Внедрить клиент в майнкрафт.",
            button_text="Inject Client",
            command=lambda: self._show_notice("Запуск клиента пока не подключен", success=False),
        )
        right_card = self._create_action_card(
            self.main_page,
            title="Clear Client",
            description="Полностью убрать клиент из майнкрафта.",
            button_text="Clear Client",
            command=lambda: self._show_notice("Открытие загрузчика пока не подключено", success=False),
        )

        left_card.grid(row=0, column=0, sticky="nsew", padx=(18, 10), pady=18)
        right_card.grid(row=0, column=1, sticky="nsew", padx=(10, 18), pady=18)

    def _build_client_content(self):
        self.client_page.grid_columnconfigure(0, weight=1)
        self.client_page.grid_columnconfigure(1, weight=1)
        self.client_page.grid_rowconfigure(0, minsize=150)

        username_card, self.username_value = self._create_info_card(self.client_page, "Username")
        expiry_card, self.expires_value = self._create_info_card(self.client_page, "Subscription Until")

        username_card.grid(row=0, column=0, sticky="nsew", padx=(4, 8), pady=18)
        expiry_card.grid(row=0, column=1, sticky="nsew", padx=(8, 4), pady=18)

    def _create_action_card(self, parent, title, description, button_text, command):
        card = ctk.CTkFrame(
            parent,
            height=210,
            fg_color=CARD_ALT,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        card.grid_propagate(False)
        card.grid_columnconfigure(0, weight=1)

        title_label = ctk.CTkLabel(
            card,
            text=title,
            text_color=TEXT,
            anchor="w",
            font=ctk.CTkFont(size=18, weight="bold"),
        )
        title_label.grid(row=0, column=0, sticky="w", padx=22, pady=(22, 8))

        description_label = ctk.CTkLabel(
            card,
            text=description,
            text_color=SOFT,
            justify="left",
            anchor="w",
            font=ctk.CTkFont(size=13),
        )
        description_label.grid(row=1, column=0, sticky="nw", padx=22)

        button = ctk.CTkButton(
            card,
            text=button_text,
            height=48,
            corner_radius=14,
            fg_color=PRESS,
            hover_color=HOVER,
            text_color=TEXT,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=command,
        )
        button.grid(row=2, column=0, sticky="ew", padx=20, pady=(20, 22))
        return card

    def _create_info_card(self, parent, title):
        card = ctk.CTkFrame(
            parent,
            height=150,
            fg_color=CARD_ALT,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        card.grid_propagate(False)

        title_label = ctk.CTkLabel(
            card,
            text=title,
            text_color=SOFT,
            anchor="w",
            font=ctk.CTkFont(size=13),
        )
        title_label.pack(anchor="w", padx=20, pady=(22, 8))
        value_widget = ctk.CTkLabel(
            card,
            text="-",
            text_color=TEXT,
            anchor="w",
            font=ctk.CTkFont(size=20, weight="bold"),
        )
        value_widget.pack(anchor="w", padx=20)
        return card, value_widget

    def _bind_entry_shortcuts(self, entry):
        raw = entry._entry
        raw.bind("<Control-v>", lambda event: self._paste_into_entry(event.widget))
        raw.bind("<Control-V>", lambda event: self._paste_into_entry(event.widget))
        raw.bind("<Control-c>", lambda event: self._copy_from_entry(event.widget))
        raw.bind("<Control-C>", lambda event: self._copy_from_entry(event.widget))
        raw.bind("<Control-x>", lambda event: self._cut_from_entry(event.widget))
        raw.bind("<Control-X>", lambda event: self._cut_from_entry(event.widget))

    def _paste_into_entry(self, widget):
        try:
            clipboard_text = self.clipboard_get()
        except tk.TclError:
            return "break"

        if not clipboard_text:
            return "break"

        try:
            if widget.selection_present():
                start = widget.index("sel.first")
                end = widget.index("sel.last")
                widget.delete(start, end)
                insert_at = start
            else:
                insert_at = widget.index("insert")
        except tk.TclError:
            insert_at = widget.index("insert")

        widget.insert(insert_at, clipboard_text)
        widget.icursor(insert_at + len(clipboard_text))
        return "break"

    def _copy_from_entry(self, widget):
        try:
            selected_text = widget.selection_get()
        except tk.TclError:
            return "break"

        self.clipboard_clear()
        self.clipboard_append(selected_text)
        return "break"

    def _cut_from_entry(self, widget):
        try:
            start = widget.index("sel.first")
            end = widget.index("sel.last")
            selected_text = widget.get()[start:end]
        except tk.TclError:
            return "break"

        self.clipboard_clear()
        self.clipboard_append(selected_text)
        widget.delete(start, end)
        widget.icursor(start)
        return "break"

    def _show_page(self, page):
        self.login_page.pack_forget()
        self.app_page.pack_forget()
        page.pack(fill="both", expand=True)

    def _switch_page(self, page_name):
        self.main_page.grid_forget()
        self.client_page.grid_forget()

        is_main = page_name == "main"
        if is_main:
            self.main_page.grid(row=0, column=0, sticky="nsew")
        else:
            self.client_page.grid(row=0, column=0, sticky="nsew")

        self.main_tab_button.configure(
            fg_color=PRESS if is_main else "transparent",
            text_color=TEXT if is_main else SOFT,
        )
        self.client_tab_button.configure(
            fg_color=PRESS if not is_main else "transparent",
            text_color=TEXT if not is_main else SOFT,
        )

    def _set_status(self, text, color):
        self.status_label.configure(text=text, text_color=color)

    def _show_notice(self, text, success=True):
        self._set_status(text, SUCCESS if success else ERROR)

    def _handle_login(self):
        key = self.key_entry.get().strip().upper()
        if not key:
            self._set_status("Вставьте ключ из тг бота", ERROR)
            return
        self._attempt_login(key, silent=False)

    def _attempt_login(self, key, silent):
        self._set_status("Проверка ключа...", SOFT)
        self.update_idletasks()

        response = api_post(
            "/api/login",
            {
                "key": key,
                "device_name": socket.gethostname(),
            },
        )

        if not response.get("ok"):
            message = response.get("error") or "Ошибка входа"
            self._set_status("" if silent else message, ERROR if not silent else SOFT)
            return

        self.key_value = key
        self.user_data = response["user"]
        self._save_session()
        self._render_main_view()
        self._set_status("Вход выполнен", SUCCESS)

    def _render_main_view(self):
        telegram_id = self.user_data.get("telegram_id") or "-"
        telegram_username = self.user_data.get("telegram_username") or "-"
        if telegram_username != "-" and not str(telegram_username).startswith("@"):
            telegram_username = f"@{telegram_username}"

        self.username_value.configure(text=telegram_username)
        self.expires_value.configure(text=format_datetime(self.user_data.get("expires_at")))
        self.subtitle_label.configure(
            text=f"Telegram ID: {telegram_id}    Устройство: {socket.gethostname()}"
        )
        self._show_page(self.app_page)
        self._switch_page("main")

    def _restore_session(self):
        self.key_entry.focus_set()
        if not SESSION_PATH.exists():
            return

        try:
            session = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        key = (session.get("key") or "").strip().upper()
        if not key:
            return

        self.key_entry.insert(0, key)
        self._attempt_login(key, silent=True)

    def _logout(self):
        self.user_data = None
        self.key_value = ""
        self.key_entry.delete(0, "end")
        self._show_page(self.login_page)
        self._set_status("Сессия очищена", SOFT)

        try:
            SESSION_PATH.unlink(missing_ok=True)
        except OSError:
            pass

        self.key_entry.focus_set()

    def _save_session(self):
        payload = {"key": self.key_value}
        try:
            SESSION_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError:
            self._set_status("Вход выполнен, но сессию не удалось сохранить", ERROR)

    def _start_move(self, event):
        self._drag_start_x = event.x_root
        self._drag_start_y = event.y_root

    def _on_move(self, event):
        delta_x = event.x_root - self._drag_start_x
        delta_y = event.y_root - self._drag_start_y
        new_x = self.winfo_x() + delta_x
        new_y = self.winfo_y() + delta_y
        self.geometry(f"+{new_x}+{new_y}")
        self._drag_start_x = event.x_root
        self._drag_start_y = event.y_root


if __name__ == "__main__":
    app = OwnageApp()
    app.mainloop()
