"""
WifiMic Studio — Apple-Inspired Light & Dark UI (Windows Desktop App)
---------------------------------------------------------------------
Preserves 100% of the working WiFi + Bluetooth + VB-CABLE backend logic
(audio_engine.py and network_server.py untouched) while upgrading the UI:
- Portrait 9:16-inspired layout matching the WifiMic Studio Control Center design
- Working Light Mode (white/silver/cobalt blue) & Dark Mode (deep navy/blue) toggle
- Flowing blue wave hero backdrop + glowing circular mic button + live soundwave bars
- 32-bar capsule blue-gradient live VU level meter
- Working dropdowns for Mic Boost & Latency Buffer + iOS-style pill toggle switches
- Rounded cards for Virtual Microphone Output & Wireless Connection Hub (WiFi + BT + QR)
"""

import ctypes
import math
import sys
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from audio_engine import (
    AudioOutputEngine,
    find_default_vbcable_device,
    list_output_devices,
)
from network_server import WifiMicNetworkServer

try:
    import qrcode
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
except ImportError:
    qrcode = None
    Image = None
    ImageDraw = None
    ImageFilter = None
    ImageTk = None


LIGHT_THEME = {
    "mode": "light",
    "bg": "#EAF2FF",
    "card": "#F8FBFF",
    "card_border": "#D6E4FA",
    "surface": "#EDF4FF",
    "pill": "#E2EEFF",
    "pill_green": "#DCFCE7",
    "pill_green_text": "#15803D",
    "text": "#0F172A",
    "muted": "#526582",
    "accent": "#1D63ED",
    "accent_light": "#38BDF8",
    "accent_dark": "#1546B8",
    "red": "#E11D48",
    "amber": "#D97706",
    "toggle_off": "#CBD5E1",
    "vu_off": "#DCE6F5",
    "wave_top": (234, 242, 255),
    "wave_mid": (191, 219, 254),
    "wave_deep": (37, 99, 235),
    "hero_btn_top": (56, 148, 255),
    "hero_btn_bot": (20, 72, 214),
    "hero_stop_top": (37, 99, 235),
    "hero_stop_bot": (17, 56, 178),
}

DARK_THEME = {
    "mode": "dark",
    "bg": "#0A1224",
    "card": "#121E36",
    "card_border": "#223458",
    "surface": "#0D172B",
    "pill": "#182847",
    "pill_green": "#103528",
    "pill_green_text": "#4ADE80",
    "text": "#F1F5F9",
    "muted": "#8FA6C9",
    "accent": "#3B82F6",
    "accent_light": "#38BDF8",
    "accent_dark": "#1D4ED8",
    "red": "#F43F5E",
    "amber": "#FBBF24",
    "toggle_off": "#334155",
    "vu_off": "#1B2A47",
    "wave_top": (10, 18, 36),
    "wave_mid": (21, 44, 86),
    "wave_deep": (29, 78, 216),
    "hero_btn_top": (59, 130, 246),
    "hero_btn_bot": (29, 78, 216),
    "hero_stop_top": (37, 99, 235),
    "hero_stop_bot": (23, 55, 168),
}


def set_windows_titlebar_mode(root: tk.Tk, dark: bool) -> None:
    """Switch Windows 10/11 title bar between Light and Dark mode."""
    if sys.platform != "win32":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def open_windows_firewall_ports() -> None:
    """Ask Windows UAC once to open WifiMic's UDP/TCP ports."""
    if sys.platform != "win32":
        messagebox.showinfo("Firewall", "Firewall helper is only needed on Windows.")
        return
    cmd = (
        '/c netsh advfirewall firewall delete rule name="WifiMic Audio UDP" & '
        'netsh advfirewall firewall delete rule name="WifiMic Discovery UDP" & '
        'netsh advfirewall firewall delete rule name="WifiMic WebMic HTTPS" & '
        'netsh advfirewall firewall add rule name="WifiMic Audio UDP" dir=in action=allow protocol=UDP localport=5555 & '
        'netsh advfirewall firewall add rule name="WifiMic Discovery UDP" dir=in action=allow protocol=UDP localport=5556 & '
        'netsh advfirewall firewall add rule name="WifiMic WebMic HTTPS" dir=in action=allow protocol=TCP localport=8443'
    )
    try:
        ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", cmd, None, 0)
        messagebox.showinfo(
            "Firewall Updated",
            "Windows Firewall ports 5555/UDP, 5556/UDP, and 8443/TCP are now open for WifiMic!",
        )
    except Exception as exc:
        messagebox.showerror("Firewall Error", f"Could not update firewall: {exc}")


def make_hero_wave_image(width: int, height: int, theme: dict):
    """Render a smooth Apple-style flowing blue wave backdrop using Pillow."""
    if Image is None:
        return None
    img = Image.new("RGB", (width, height), theme["wave_top"])
    draw = ImageDraw.Draw(img)

    # Soft upper wave
    pts1 = [(0, height)]
    for x in range(0, width + 10, 8):
        y = int(height * 0.42 + math.sin(x / 72.0) * 22 + math.cos(x / 130.0) * 14)
        pts1.append((x, y))
    pts1.append((width, height))
    draw.polygon(pts1, fill=theme["wave_mid"])

    # Lower cobalt wave
    pts2 = [(0, height)]
    for x in range(0, width + 10, 8):
        y = int(height * 0.68 + math.sin(x / 62.0 + 1.4) * 24 + math.cos(x / 110.0) * 12)
        pts2.append((x, y))
    pts2.append((width, height))
    draw.polygon(pts2, fill=theme["wave_deep"])

    img = img.filter(ImageFilter.GaussianBlur(radius=6))
    return ImageTk.PhotoImage(img)


def make_app_badge_image(size: int = 38):
    """Render crisp blue rounded-square mic badge for the top-left header."""
    if Image is None:
        return None
    scale = 2
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, s - 3, s - 3), radius=18, fill=(29, 99, 237, 255))
    cx, cy = s // 2, s // 2
    d.rounded_rectangle((cx - 8, cy - 19, cx + 8, cy + 1), radius=8, fill=(255, 255, 255, 255))
    d.arc((cx - 15, cy - 11, cx + 15, cy + 12), start=0, end=180, fill=(255, 255, 255, 255), width=4)
    d.line((cx, cy + 12, cx, cy + 20), fill=(255, 255, 255, 255), width=4)
    d.line((cx - 8, cy + 20, cx + 8, cy + 20), fill=(255, 255, 255, 255), width=4)
    img = img.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(img)


class PillSwitch(tk.Canvas):
    """Smooth iOS-style rounded pill toggle switch."""

    def __init__(self, parent, variable: tk.BooleanVar, theme: dict, command=None):
        super().__init__(
            parent,
            width=48,
            height=26,
            bg=theme["card"],
            highlightthickness=0,
            cursor="hand2",
        )
        self.var = variable
        self.theme = theme
        self.command = command
        self.bind("<Button-1>", self._toggle)
        self.redraw()

    def _toggle(self, _event=None) -> None:
        self.var.set(not self.var.get())
        self.redraw()
        if self.command:
            self.command()

    def redraw(self) -> None:
        self.delete("all")
        on = bool(self.var.get())
        fill = self.theme["accent"] if on else self.theme["toggle_off"]
        # Pill track
        self.create_oval(1, 1, 25, 25, fill=fill, outline="")
        self.create_oval(23, 1, 47, 25, fill=fill, outline="")
        self.create_rectangle(13, 1, 35, 25, fill=fill, outline="")
        # White knob
        kx = 24 if on else 3
        self.create_oval(kx, 3, kx + 20, 23, fill="#FFFFFF", outline="")


class RoundedPanel(tk.Frame):
    """Clean frosted-style card matching the reference Control Center."""

    def __init__(self, parent, theme: dict, pad_x: int = 16, pad_y: int = 12):
        super().__init__(
            parent,
            bg=theme["card"],
            highlightbackground=theme["card_border"],
            highlightthickness=1,
            padx=pad_x,
            pady=pad_y,
        )


class WifiMicApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("WifiMic Studio — Wireless Android Microphone")
        self.root.geometry("490x820")
        self.root.resizable(False, False)

        # Start in Apple-inspired Light Mode (can toggle to Dark Mode anytime)
        self.t = LIGHT_THEME

        # Exact same working WiFi + Bluetooth + VB-CABLE backend engine
        self.audio = AudioOutputEngine(target_latency_ms=30)
        self.server = WifiMicNetworkServer(
            on_audio=self.audio.push_audio,
            on_client_change=self._on_client_change,
            enable_bluetooth=True,
        )

        self.devices = []
        self.running = False
        self.connected = False
        self.connected_label = ""
        self.qr_photo = None
        self.wave_photo = None
        self.badge_photo = make_app_badge_image(36)
        self.vu_bars = []
        self.anim_phase = 0.0

        self.device_var = tk.StringVar()
        self.gain_var = tk.StringVar(value="1.0x")
        self.latency_var = tk.StringVar(value="30 ms")
        self.gate_var = tk.BooleanVar(value=True)
        self.mute_var = tk.BooleanVar(value=False)

        self._build_ui()
        set_windows_titlebar_mode(self.root, dark=False)
        self._refresh_devices()
        self._poll_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _set_theme(self, mode: str) -> None:
        target = DARK_THEME if mode == "dark" else LIGHT_THEME
        if target is self.t:
            return
        self.t = target
        saved_dev = self.device_var.get()
        for child in self.root.winfo_children():
            child.destroy()
        self._build_ui()
        set_windows_titlebar_mode(self.root, dark=(mode == "dark"))
        self._refresh_devices(preferred_label=saved_dev)
        if self.running:
            self.device_combo.config(state="disabled")
            self._update_qr_display()
            self._sync_status_visuals()

    def _build_ui(self) -> None:
        t = self.t
        self.root.configure(bg=t["bg"])

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Studio.TCombobox",
            fieldbackground=t["surface"],
            background=t["pill"],
            foreground=t["text"],
            arrowcolor=t["accent"],
            bordercolor=t["card_border"],
            lightcolor=t["card_border"],
            darkcolor=t["card_border"],
            padding=5,
        )
        style.map(
            "Studio.TCombobox",
            fieldbackground=[("readonly", t["surface"]), ("disabled", t["bg"])],
            foreground=[("readonly", t["text"]), ("disabled", t["muted"])],
        )

        # ── Top Header Row ────────────────────────────────────────────────────
        header = tk.Frame(self.root, bg=t["bg"])
        header.pack(fill="x", padx=18, pady=(12, 6))

        left_brand = tk.Frame(header, bg=t["bg"])
        left_brand.pack(side="left")

        if self.badge_photo is not None:
            tk.Label(left_brand, image=self.badge_photo, bg=t["bg"]).pack(side="left", padx=(0, 10))

        title_stack = tk.Frame(left_brand, bg=t["bg"])
        title_stack.pack(side="left")
        tk.Label(
            title_stack,
            text="WifiMic Studio",
            font=("Segoe UI", 16, "bold"),
            fg=t["text"],
            bg=t["bg"],
        ).pack(anchor="w")
        tk.Label(
            title_stack,
            text="Wireless Android Microphone",
            font=("Segoe UI", 9),
            fg=t["muted"],
            bg=t["bg"],
        ).pack(anchor="w")

        # ── Sub-Header: Light/Dark Pill Toggle + Live Status Pill ─────────────
        sub_bar = tk.Frame(self.root, bg=t["bg"])
        sub_bar.pack(fill="x", padx=18, pady=(0, 6))

        self.status_pill = tk.Label(
            sub_bar,
            text="●  STOPPED",
            font=("Segoe UI", 9, "bold"),
            fg=t["muted"],
            bg=t["pill"],
            padx=12,
            pady=5,
        )
        self.status_pill.pack(side="right")

        toggle_box = tk.Frame(
            sub_bar,
            bg=t["card"],
            highlightbackground=t["card_border"],
            highlightthickness=1,
            padx=3,
            pady=3,
        )
        toggle_box.pack(side="right", padx=(0, 10))

        is_light = t["mode"] == "light"
        tk.Button(
            toggle_box,
            text="☀ Light",
            font=("Segoe UI", 8, "bold"),
            bg=t["accent"] if is_light else t["card"],
            fg="#FFFFFF" if is_light else t["muted"],
            activebackground=t["accent"],
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=3,
            command=lambda: self._set_theme("light"),
        ).pack(side="left")

        tk.Button(
            toggle_box,
            text="☾ Dark",
            font=("Segoe UI", 8, "bold"),
            bg=t["accent"] if not is_light else t["card"],
            fg="#FFFFFF" if not is_light else t["muted"],
            activebackground=t["accent"],
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=3,
            command=lambda: self._set_theme("dark"),
        ).pack(side="left")

        # ── Hero Wave Canvas with Glowing Center Button & Soundwave Bars ──────
        self.hero_w = 490
        self.hero_h = 186
        self.wave_photo = make_hero_wave_image(self.hero_w, self.hero_h, t)

        self.hero_canvas = tk.Canvas(
            self.root,
            width=self.hero_w,
            height=self.hero_h,
            bg=t["bg"],
            highlightthickness=0,
            cursor="hand2",
        )
        self.hero_canvas.pack(fill="x", pady=(0, 8))
        self.hero_canvas.bind("<Button-1>", lambda _e: self._toggle_running())
        self._draw_hero(level=0.0)

        # ── Card 1: LIVE MICROPHONE LEVEL ─────────────────────────────────────
        card1 = RoundedPanel(self.root, t, pad_x=16, pad_y=12)
        card1.pack(fill="x", padx=18, pady=(0, 10))

        c1_top = tk.Frame(card1, bg=t["card"])
        c1_top.pack(fill="x")
        tk.Label(
            c1_top,
            text="LIVE MICROPHONE LEVEL",
            font=("Segoe UI", 9, "bold"),
            fg=t["text"],
            bg=t["card"],
        ).pack(side="left")

        self.client_label = tk.Label(
            c1_top,
            text="Waiting for phone...",
            font=("Segoe UI", 8, "bold"),
            fg=t["muted"],
            bg=t["card"],
        )
        self.client_label.pack(side="right")

        # 32-bar blue capsule VU meter
        self.vu_canvas = tk.Canvas(
            card1,
            height=30,
            bg=t["card"],
            highlightthickness=0,
        )
        self.vu_canvas.pack(fill="x", pady=(8, 10))
        self.vu_bars = []
        self.root.after(20, self._init_vu_bars)

        # Mic Boost & Latency Buffer Dropdown Row
        ctrl_row = tk.Frame(card1, bg=t["card"])
        ctrl_row.pack(fill="x", pady=(2, 10))

        boost_col = tk.Frame(ctrl_row, bg=t["card"])
        boost_col.pack(side="left", fill="x", expand=True, padx=(0, 8))
        tk.Label(
            boost_col, text="Mic Boost", font=("Segoe UI", 9, "bold"), fg=t["text"], bg=t["card"]
        ).pack(side="left")
        self.gain_combo = ttk.Combobox(
            boost_col,
            textvariable=self.gain_var,
            values=["0.5x", "0.8x", "1.0x", "1.3x", "1.6x", "2.0x", "2.5x", "3.0x"],
            state="readonly",
            style="Studio.TCombobox",
            width=6,
            font=("Segoe UI", 9, "bold"),
        )
        self.gain_combo.pack(side="right")
        self.gain_combo.bind("<<ComboboxSelected>>", self._on_gain_change)

        buf_col = tk.Frame(ctrl_row, bg=t["card"])
        buf_col.pack(side="left", fill="x", expand=True, padx=(8, 0))
        tk.Label(
            buf_col, text="Latency Buffer", font=("Segoe UI", 9, "bold"), fg=t["text"], bg=t["card"]
        ).pack(side="left")
        self.lat_combo = ttk.Combobox(
            buf_col,
            textvariable=self.latency_var,
            values=["15 ms", "20 ms", "30 ms", "40 ms", "50 ms", "60 ms", "80 ms"],
            state="readonly",
            style="Studio.TCombobox",
            width=7,
            font=("Segoe UI", 9, "bold"),
        )
        self.lat_combo.pack(side="right")
        self.lat_combo.bind("<<ComboboxSelected>>", self._on_latency_change)

        # Separator line
        tk.Frame(card1, bg=t["card_border"], height=1).pack(fill="x", pady=(0, 8))

        # Noise Gate Row with PillSwitch
        gate_row = tk.Frame(card1, bg=t["card"])
        gate_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            gate_row,
            text="Noise Gate (clean background)",
            font=("Segoe UI", 9),
            fg=t["text"],
            bg=t["card"],
        ).pack(side="left")
        self.gate_switch = PillSwitch(gate_row, self.gate_var, t, command=self._on_toggle_change)
        self.gate_switch.pack(side="right")

        # Mute Mic Row with PillSwitch
        mute_row = tk.Frame(card1, bg=t["card"])
        mute_row.pack(fill="x")
        tk.Label(
            mute_row,
            text="Mute Mic",
            font=("Segoe UI", 9),
            fg=t["text"],
            bg=t["card"],
        ).pack(side="left")
        self.mute_switch = PillSwitch(mute_row, self.mute_var, t, command=self._on_toggle_change)
        self.mute_switch.pack(side="right")

        # ── Card 2: VIRTUAL MICROPHONE OUTPUT ─────────────────────────────────
        card2 = RoundedPanel(self.root, t, pad_x=16, pad_y=12)
        card2.pack(fill="x", padx=18, pady=(0, 10))

        c2_top = tk.Frame(card2, bg=t["card"])
        c2_top.pack(fill="x")
        tk.Label(
            c2_top,
            text="VIRTUAL MICROPHONE OUTPUT",
            font=("Segoe UI", 9, "bold"),
            fg=t["text"],
            bg=t["card"],
        ).pack(side="left")

        c2_btns = tk.Frame(c2_top, bg=t["card"])
        c2_btns.pack(side="right")
        tk.Button(
            c2_btns,
            text="Open Firewall",
            font=("Segoe UI", 8, "bold"),
            bg=t["pill"],
            fg=t["accent"],
            activebackground=t["card_border"],
            activeforeground=t["text"],
            relief="flat",
            cursor="hand2",
            padx=9,
            pady=3,
            command=open_windows_firewall_ports,
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            c2_btns,
            text="Refresh",
            font=("Segoe UI", 8, "bold"),
            bg=t["pill"],
            fg=t["text"],
            activebackground=t["card_border"],
            activeforeground=t["text"],
            relief="flat",
            cursor="hand2",
            padx=9,
            pady=3,
            command=self._refresh_devices,
        ).pack(side="left")

        self.device_combo = ttk.Combobox(
            card2,
            textvariable=self.device_var,
            state="readonly",
            style="Studio.TCombobox",
            font=("Segoe UI", 9),
        )
        self.device_combo.pack(fill="x", pady=(8, 8))

        self.vbcable_hint = tk.Label(
            card2,
            text="✔  Output device ready.",
            font=("Segoe UI", 8, "bold"),
            fg=t["pill_green_text"],
            bg=t["pill_green"],
            anchor="w",
            padx=10,
            pady=5,
            cursor="hand2",
        )
        self.vbcable_hint.pack(fill="x")

        # ── Card 3: WIRELESS CONNECTION HUB ───────────────────────────────────
        card3 = RoundedPanel(self.root, t, pad_x=16, pad_y=12)
        card3.pack(fill="both", expand=True, padx=18, pady=(0, 14))

        tk.Label(
            card3,
            text="WIRELESS CONNECTION HUB",
            font=("Segoe UI", 9, "bold"),
            fg=t["text"],
            bg=t["card"],
        ).pack(anchor="w")

        hub_body = tk.Frame(card3, bg=t["card"])
        hub_body.pack(fill="both", expand=True, pady=(8, 0))

        # Left QR frame
        qr_wrap = tk.Frame(
            hub_body,
            bg="#FFFFFF",
            highlightbackground=t["accent_light"],
            highlightthickness=2,
            padx=4,
            pady=4,
        )
        qr_wrap.pack(side="left", padx=(0, 12), anchor="n")
        self.qr_label = tk.Label(
            qr_wrap,
            text="Press\nSTART",
            font=("Segoe UI", 9, "bold"),
            fg="#1E293B",
            bg="#FFFFFF",
            width=14,
            height=6,
        )
        self.qr_label.pack()

        # Right stacked info pills
        pills = tk.Frame(hub_body, bg=t["card"])
        pills.pack(side="left", fill="both", expand=True)

        self.wifi_pill = tk.Label(
            pills,
            text="WiFi IP: Ready when started",
            font=("Segoe UI", 8, "bold"),
            fg=t["text"],
            bg=t["surface"],
            anchor="w",
            padx=10,
            pady=5,
        )
        self.wifi_pill.pack(fill="x", pady=(0, 5))

        self.bt_pill = tk.Label(
            pills,
            text="Bluetooth: Stopped",
            font=("Segoe UI", 8, "bold"),
            fg=t["muted"],
            bg=t["surface"],
            anchor="w",
            padx=10,
            pady=5,
        )
        self.bt_pill.pack(fill="x", pady=(0, 5))

        self.stats_pill = tk.Label(
            pills,
            text="Packets: 0  •  Buffer: 0 ms",
            font=("Segoe UI", 8),
            fg=t["text"],
            bg=t["surface"],
            anchor="w",
            padx=10,
            pady=5,
        )
        self.stats_pill.pack(fill="x", pady=(0, 5))

        tk.Label(
            pills,
            text="Discord / Zoom / Chrome / OBS Input:\nCABLE Output (VB-Audio Virtual Cable)",
            font=("Segoe UI", 8),
            fg=t["muted"],
            bg=t["surface"],
            justify="left",
            anchor="w",
            padx=10,
            pady=5,
        ).pack(fill="x")

    def _draw_hero(self, level: float = 0.0) -> None:
        t = self.t
        c = self.hero_canvas
        c.delete("all")

        if self.wave_photo is not None:
            c.create_image(0, 0, anchor="nw", image=self.wave_photo)

        cx, cy = self.hero_w // 2, self.hero_h // 2

        # Symmetric animated soundwave bars on left & right of center button
        base_heights = [12, 22, 34, 46, 36, 24]
        for idx, bh in enumerate(base_heights):
            boost = int(level * 26 * (0.6 + 0.4 * math.sin(self.anim_phase + idx))) if self.running else 0
            h = min(56, bh + boost)
            dist = 92 + idx * 14
            bar_color = t["accent_light"] if (self.running and idx % 2 == 0) else t["accent"]
            # Left bar
            c.create_line(cx - dist, cy - h // 2, cx - dist, cy + h // 2, fill=bar_color, width=5, capstyle="round")
            # Right bar
            c.create_line(cx + dist, cy - h // 2, cx + dist, cy + h // 2, fill=bar_color, width=5, capstyle="round")

        # Outer glowing halo ring
        glow_r = 72 + int(min(10, level * 14)) if self.running else 70
        halo_col = "#93C5FD" if t["mode"] == "light" else "#1E40AF"
        c.create_oval(
            cx - glow_r, cy - glow_r, cx + glow_r, cy + glow_r,
            fill="", outline=halo_col, width=4,
        )

        # Main cobalt-blue circular button
        btn_r = 62
        btn_fill = t["accent_dark"] if self.running else t["accent"]
        ring_col = "#60A5FA" if self.running else "#93C5FD"
        c.create_oval(
            cx - btn_r, cy - btn_r, cx + btn_r, cy + btn_r,
            fill=btn_fill, outline=ring_col, width=3,
        )

        # Crisp white microphone glyph
        fg = "#FFFFFF"
        c.create_oval(cx - 8, cy - 36, cx + 8, cy - 22, fill=fg, outline="")
        c.create_rectangle(cx - 8, cy - 29, cx + 8, cy - 16, fill=fg, outline="")
        c.create_oval(cx - 8, cy - 23, cx + 8, cy - 9, fill=fg, outline="")
        c.create_arc(cx - 14, cy - 25, cx + 14, cy - 3, start=180, extent=180, style="arc", outline=fg, width=3)
        c.create_line(cx, cy - 3, cx, cy + 5, fill=fg, width=3)
        c.create_line(cx - 7, cy + 5, cx + 7, cy + 5, fill=fg, width=3)

        # Button labels
        main_txt = "STOP" if self.running else "START"
        sub_txt = "LIVE MIC" if self.connected else ("LISTENING" if self.running else "RECEIVER")
        c.create_text(cx, cy + 22, text=main_txt, fill=fg, font=("Segoe UI", 13, "bold"))
        c.create_text(cx, cy + 38, text=sub_txt, fill="#DBEAFE", font=("Segoe UI", 8, "bold"))

    def _init_vu_bars(self) -> None:
        self.vu_canvas.delete("all")
        self.vu_bars = []
        w = max(360, self.vu_canvas.winfo_width())
        n = 32
        gap = 5
        bar_w = max(6, (w - gap * (n + 1)) / n)
        for i in range(n):
            x = gap + i * (bar_w + gap) + bar_w / 2
            line = self.vu_canvas.create_line(
                x, 6, x, 24,
                fill=self.t["vu_off"],
                width=int(max(5, bar_w)),
                capstyle="round",
            )
            self.vu_bars.append(line)

    def _update_vu_bars(self, level: float) -> None:
        if not self.vu_bars:
            return
        t = self.t
        n = len(self.vu_bars)
        lit = int(round(min(1.0, max(0.0, level)) * n))
        for i, line in enumerate(self.vu_bars):
            if i < lit:
                ratio = i / float(n)
                if ratio < 0.45:
                    color = "#0EA5E9"
                elif ratio < 0.80:
                    color = t["accent"]
                else:
                    color = "#6366F1"
            else:
                color = t["vu_off"]
            self.vu_canvas.itemconfig(line, fill=color)

    def _refresh_devices(self, preferred_label: str = "") -> None:
        self.devices = list_output_devices()
        labels = [d["label"] for d in self.devices]
        self.device_combo["values"] = labels

        if preferred_label and preferred_label in labels:
            self.device_var.set(preferred_label)
            self.vbcable_hint.config(
                text="✔  Output device ready.",
                fg=self.t["pill_green_text"],
                bg=self.t["pill_green"],
            )
            return

        vbcable = find_default_vbcable_device()
        if vbcable:
            self.device_var.set(vbcable["label"])
            self.vbcable_hint.config(
                text="✔  Output device ready.",
                fg=self.t["pill_green_text"],
                bg=self.t["pill_green"],
            )
            self.vbcable_hint.unbind("<Button-1>")
        elif labels:
            self.device_var.set(labels[0])
            self.vbcable_hint.config(
                text="⚠  VB-CABLE not found — click here to download free driver.",
                fg=self.t["amber"],
                bg=self.t["surface"],
            )
            self.vbcable_hint.bind("<Button-1>", lambda _e: webbrowser.open("https://vb-audio.com/Cable/"))
        else:
            self.device_var.set("")
            self.vbcable_hint.config(text="✖  No audio output devices found.", fg=self.t["red"], bg=self.t["surface"])

    def _selected_device_index(self):
        chosen = self.device_var.get()
        for d in self.devices:
            if d["label"] == chosen:
                return d["index"]
        return None

    def _toggle_running(self) -> None:
        if not self.running:
            dev_idx = self._selected_device_index()
            if dev_idx is None:
                messagebox.showerror("No Output Device", "Please select an audio output device (VB-CABLE Input).")
                return
            try:
                self.audio.start(device_index=dev_idx)
                self.server.start()
            except Exception as exc:
                self.audio.stop()
                self.server.stop()
                messagebox.showerror("Start Failed", str(exc))
                return

            self.running = True
            self.connected = False
            self.device_combo.config(state="disabled")
            self._update_qr_display()
            self._sync_status_visuals()
        else:
            self.server.stop()
            self.audio.stop()
            self.running = False
            self.connected = False
            self.connected_label = ""
            self.device_combo.config(state="readonly")
            self.wifi_pill.config(text="WiFi IP: Ready when started")
            self.bt_pill.config(text="Bluetooth: Stopped", fg=self.t["muted"], bg=self.t["surface"])
            self.qr_label.config(image="", text="Press\nSTART", width=14, height=6)
            self._sync_status_visuals()

    def _sync_status_visuals(self) -> None:
        t = self.t
        if self.connected:
            self.status_pill.config(text="●  LIVE MIC", fg=t["pill_green_text"], bg=t["pill_green"])
            self.client_label.config(text=f"Connected: {self.connected_label}", fg=t["pill_green_text"])
        elif self.running:
            self.status_pill.config(text="●  LISTENING", fg=t["accent"], bg=t["pill"])
            self.client_label.config(text="Waiting for phone...", fg=t["muted"])
        else:
            self.status_pill.config(text="●  STOPPED", fg=t["muted"], bg=t["pill"])
            self.client_label.config(text="Waiting for phone...", fg=t["muted"])
        self._draw_hero(level=0.0)

    def _update_qr_display(self) -> None:
        url = self.server.web_url
        self.wifi_pill.config(text=f"WiFi IP: {self.server.lan_ip}  (Port {self.server.udp_audio_port})")
        if qrcode is not None and ImageTk is not None:
            qr = qrcode.QRCode(box_size=4, border=1)
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF").resize((112, 112))
            self.qr_photo = ImageTk.PhotoImage(img)
            self.qr_label.config(image=self.qr_photo, text="", width=112, height=112)
        else:
            self.qr_label.config(text="QR Ready", width=14, height=6)

    def _on_client_change(self, connected: bool, label: str) -> None:
        def _apply():
            self.connected = connected
            self.connected_label = label
            self._sync_status_visuals()

        self.root.after(0, _apply)

    def _on_gain_change(self, _event=None) -> None:
        try:
            val = float(self.gain_var.get().replace("x", "").strip())
            self.audio.gain = val
        except ValueError:
            pass

    def _on_latency_change(self, _event=None) -> None:
        try:
            val = int(self.latency_var.get().replace("ms", "").strip())
            self.audio.jitter.set_latency_ms(val)
        except ValueError:
            pass

    def _on_toggle_change(self) -> None:
        self.audio.noise_gate_enabled = bool(self.gate_var.get())
        self.audio.muted = bool(self.mute_var.get())

    def _poll_ui(self) -> None:
        level = self.audio.current_level if self.running else 0.0
        self._update_vu_bars(level)
        if self.running:
            self.anim_phase += 0.35
            self._draw_hero(level=level)
            buf_ms = self.audio.jitter.buffered_ms
            pkts = self.server.packets_received
            self.stats_pill.config(text=f"Packets: {pkts}  •  Buffer: {buf_ms:.0f} ms")
            if self.server.bt_enabled:
                self.bt_pill.config(
                    text=f"Bluetooth: {self.server.bt_status}",
                    fg=self.t["pill_green_text"],
                    bg=self.t["pill_green"],
                )
            else:
                self.bt_pill.config(
                    text=f"Bluetooth: {self.server.bt_status}",
                    fg=self.t["amber"],
                    bg=self.t["surface"],
                )

        self.root.after(45, self._poll_ui)

    def _on_close(self) -> None:
        self.server.stop()
        self.audio.stop()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    WifiMicApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
