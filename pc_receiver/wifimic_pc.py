"""
WifiMic PC Receiver — Modern Studio UI (Windows Desktop App)
------------------------------------------------------------
Same rock-solid WiFi + Bluetooth + VB-CABLE audio engine, upgraded with:
- Windows 11 Dark Title Bar (DWM immersive dark mode)
- Phone-matching circular glowing Power Button with live voice pulse ring
- 28-segment Studio LED VU Meter with peak-hold indicator
- 1-click Theme Switcher (Midnight Cyan / Studio Emerald / Neon Violet)
- Rounded card layout, live WiFi + Bluetooth status pills, and 1-click Firewall button
"""

import ctypes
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
    from PIL import ImageTk
except ImportError:
    qrcode = None
    ImageTk = None


THEMES = {
    "Midnight": {
        "bg": "#080D1A",
        "card": "#111A2E",
        "card_border": "#1F2D4A",
        "surface": "#0B1324",
        "text": "#F8FAFC",
        "muted": "#8FA3BF",
        "primary": "#38BDF8",
        "green": "#22C55E",
        "green_glow": "#154632",
        "red": "#F43F5E",
        "red_glow": "#4C1524",
        "amber": "#F59E0B",
        "pill_bg": "#18243E",
    },
    "Emerald": {
        "bg": "#071311",
        "card": "#0E201D",
        "card_border": "#1C3B35",
        "surface": "#091815",
        "text": "#F0FDF9",
        "muted": "#84AFA6",
        "primary": "#34D399",
        "green": "#10B981",
        "green_glow": "#113D31",
        "red": "#FB7185",
        "red_glow": "#4B1825",
        "amber": "#FBBF24",
        "pill_bg": "#132D28",
    },
    "Violet": {
        "bg": "#0D0A1A",
        "card": "#17122D",
        "card_border": "#2D2454",
        "surface": "#110D22",
        "text": "#F5F3FF",
        "muted": "#9E95C2",
        "primary": "#A78BFA",
        "green": "#22C55E",
        "green_glow": "#163F30",
        "red": "#F43F5E",
        "red_glow": "#4C1524",
        "amber": "#F59E0B",
        "pill_bg": "#211A40",
    },
}


def enable_windows_dark_titlebar(root: tk.Tk) -> None:
    """Enable native Windows 10/11 dark title bar so the window frame matches the dark UI."""
    if sys.platform != "win32":
        return
    try:
        root.update()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Windows 11 & Win10 20H1+)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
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


class RoundedCard(tk.Frame):
    """Subtle bordered modern dark card container."""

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
        self.root.title("WifiMic Studio — Wireless PC Microphone")
        self.root.geometry("540x765")
        self.root.resizable(False, False)

        self.theme_names = list(THEMES.keys())
        self.theme_idx = 0
        self.t = THEMES[self.theme_names[self.theme_idx]]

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
        self.peak_hold = 0.0
        self.peak_hold_ticks = 0
        self.vu_bars = []

        self.device_var = tk.StringVar()
        self.gain_var = tk.DoubleVar(value=1.0)
        self.latency_var = tk.IntVar(value=30)
        self.gate_var = tk.BooleanVar(value=True)
        self.mute_var = tk.BooleanVar(value=False)

        self._build_ui()
        enable_windows_dark_titlebar(self.root)
        self._refresh_devices()
        self._poll_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _cycle_theme(self) -> None:
        self.theme_idx = (self.theme_idx + 1) % len(self.theme_names)
        self.t = THEMES[self.theme_names[self.theme_idx]]
        saved_dev = self.device_var.get()
        for child in self.root.winfo_children():
            child.destroy()
        self._build_ui()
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
            background=t["pill_bg"],
            foreground=t["text"],
            arrowcolor=t["primary"],
            bordercolor=t["card_border"],
            lightcolor=t["card_border"],
            darkcolor=t["card_border"],
            padding=6,
        )
        style.map(
            "Studio.TCombobox",
            fieldbackground=[("readonly", t["surface"]), ("disabled", t["bg"])],
            foreground=[("readonly", t["text"]), ("disabled", t["muted"])],
        )

        # Top Header Bar
        header = tk.Frame(self.root, bg=t["bg"])
        header.pack(fill="x", padx=22, pady=(16, 4))

        brand_col = tk.Frame(header, bg=t["bg"])
        brand_col.pack(side="left")

        title_row = tk.Frame(brand_col, bg=t["bg"])
        title_row.pack(anchor="w")
        tk.Label(
            title_row,
            text="WifiMic",
            font=("Segoe UI", 21, "bold"),
            fg=t["text"],
            bg=t["bg"],
        ).pack(side="left")
        tk.Label(
            title_row,
            text=" STUDIO",
            font=("Segoe UI", 10, "bold"),
            fg=t["primary"],
            bg=t["bg"],
            pady=6,
        ).pack(side="left", padx=(4, 0))

        tk.Label(
            brand_col,
            text="Wireless Android Microphone  •  WiFi & Bluetooth",
            font=("Segoe UI", 9),
            fg=t["muted"],
            bg=t["bg"],
        ).pack(anchor="w")

        right_header = tk.Frame(header, bg=t["bg"])
        right_header.pack(side="right", pady=4)

        self.theme_btn = tk.Button(
            right_header,
            text=f"Theme: {self.theme_names[self.theme_idx]}",
            font=("Segoe UI", 8, "bold"),
            bg=t["pill_bg"],
            fg=t["primary"],
            activebackground=t["card_border"],
            activeforeground=t["text"],
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=5,
            command=self._cycle_theme,
        )
        self.theme_btn.pack(side="left", padx=(0, 8))

        self.status_badge = tk.Label(
            right_header,
            text="● STOPPED",
            font=("Segoe UI", 8, "bold"),
            fg=t["muted"],
            bg=t["pill_bg"],
            padx=10,
            pady=5,
        )
        self.status_badge.pack(side="left")

        # Hero Center Circular Power Button + Voice Pulse Ring
        hero_wrap = tk.Frame(self.root, bg=t["bg"])
        hero_wrap.pack(fill="x", pady=(6, 4))

        self.hero_canvas = tk.Canvas(
            hero_wrap,
            width=210,
            height=176,
            bg=t["bg"],
            highlightthickness=0,
            cursor="hand2",
        )
        self.hero_canvas.pack()
        self.hero_canvas.bind("<Button-1>", lambda _e: self._toggle_running())
        self._draw_hero_button(level=0.0)

        # Card 1: Studio Audio Meter & Controls
        meter_card = RoundedCard(self.root, t, pad_x=16, pad_y=12)
        meter_card.pack(fill="x", padx=22, pady=(4, 10))

        m_top = tk.Frame(meter_card, bg=t["card"])
        m_top.pack(fill="x")
        tk.Label(
            m_top,
            text="LIVE MICROPHONE LEVEL",
            font=("Segoe UI", 8, "bold"),
            fg=t["muted"],
            bg=t["card"],
        ).pack(side="left")

        self.client_label = tk.Label(
            m_top,
            text="Waiting for phone...",
            font=("Segoe UI", 9, "bold"),
            fg=t["muted"],
            bg=t["card"],
        )
        self.client_label.pack(side="right")

        # 28-segment LED VU Meter
        self.vu_canvas = tk.Canvas(
            meter_card,
            height=22,
            bg=t["surface"],
            highlightthickness=0,
        )
        self.vu_canvas.pack(fill="x", pady=(8, 12))
        self.vu_bars = []
        self.root.after(20, self._init_vu_segments)

        # Sliders row
        sliders = tk.Frame(meter_card, bg=t["card"])
        sliders.pack(fill="x")

        left_s = tk.Frame(sliders, bg=t["card"])
        left_s.pack(side="left", fill="x", expand=True, padx=(0, 12))
        ls_top = tk.Frame(left_s, bg=t["card"])
        ls_top.pack(fill="x")
        tk.Label(ls_top, text="Mic Boost", font=("Segoe UI", 9), fg=t["text"], bg=t["card"]).pack(side="left")
        self.gain_val_label = tk.Label(
            ls_top, text=f"{self.gain_var.get():.1f}x", font=("Segoe UI", 9, "bold"), fg=t["primary"], bg=t["card"]
        )
        self.gain_val_label.pack(side="right")
        tk.Scale(
            left_s,
            from_=0.5,
            to=3.0,
            resolution=0.1,
            orient="horizontal",
            variable=self.gain_var,
            showvalue=False,
            bg=t["card"],
            fg=t["primary"],
            troughcolor=t["surface"],
            activebackground=t["primary"],
            highlightthickness=0,
            bd=0,
            sliderrelief="flat",
            command=self._on_gain_change,
        ).pack(fill="x", pady=(2, 0))

        right_s = tk.Frame(sliders, bg=t["card"])
        right_s.pack(side="left", fill="x", expand=True, padx=(12, 0))
        rs_top = tk.Frame(right_s, bg=t["card"])
        rs_top.pack(fill="x")
        tk.Label(rs_top, text="Latency Buffer", font=("Segoe UI", 9), fg=t["text"], bg=t["card"]).pack(side="left")
        self.lat_val_label = tk.Label(
            rs_top, text=f"{self.latency_var.get()} ms", font=("Segoe UI", 9, "bold"), fg=t["primary"], bg=t["card"]
        )
        self.lat_val_label.pack(side="right")
        tk.Scale(
            right_s,
            from_=15,
            to=80,
            resolution=5,
            orient="horizontal",
            variable=self.latency_var,
            showvalue=False,
            bg=t["card"],
            fg=t["primary"],
            troughcolor=t["surface"],
            activebackground=t["primary"],
            highlightthickness=0,
            bd=0,
            sliderrelief="flat",
            command=self._on_latency_change,
        ).pack(fill="x", pady=(2, 0))

        # Toggle buttons row
        toggles = tk.Frame(meter_card, bg=t["card"])
        toggles.pack(fill="x", pady=(10, 0))

        tk.Checkbutton(
            toggles,
            text="Noise Gate (clean background)",
            variable=self.gate_var,
            command=self._on_toggle_change,
            bg=t["card"],
            fg=t["text"],
            selectcolor=t["surface"],
            activebackground=t["card"],
            activeforeground=t["text"],
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="left")

        tk.Checkbutton(
            toggles,
            text="Mute Mic",
            variable=self.mute_var,
            command=self._on_toggle_change,
            bg=t["card"],
            fg=t["amber"],
            selectcolor=t["surface"],
            activebackground=t["card"],
            activeforeground=t["amber"],
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

        # Card 2: Virtual Mic Output
        dev_card = RoundedCard(self.root, t, pad_x=16, pad_y=11)
        dev_card.pack(fill="x", padx=22, pady=(0, 10))

        d_top = tk.Frame(dev_card, bg=t["card"])
        d_top.pack(fill="x")
        tk.Label(
            d_top,
            text="VIRTUAL MICROPHONE OUTPUT",
            font=("Segoe UI", 8, "bold"),
            fg=t["muted"],
            bg=t["card"],
        ).pack(side="left")

        btn_row = tk.Frame(d_top, bg=t["card"])
        btn_row.pack(side="right")
        tk.Button(
            btn_row,
            text="Open Firewall",
            font=("Segoe UI", 8, "bold"),
            bg=t["pill_bg"],
            fg=t["primary"],
            activebackground=t["card_border"],
            activeforeground=t["text"],
            relief="flat",
            cursor="hand2",
            padx=8,
            pady=2,
            command=open_windows_firewall_ports,
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            btn_row,
            text="Refresh",
            font=("Segoe UI", 8),
            bg=t["pill_bg"],
            fg=t["text"],
            activebackground=t["card_border"],
            activeforeground=t["text"],
            relief="flat",
            cursor="hand2",
            padx=8,
            pady=2,
            command=self._refresh_devices,
        ).pack(side="left")

        self.device_combo = ttk.Combobox(
            dev_card,
            textvariable=self.device_var,
            state="readonly",
            style="Studio.TCombobox",
            font=("Segoe UI", 9),
        )
        self.device_combo.pack(fill="x", pady=(8, 4))

        self.vbcable_hint = tk.Label(
            dev_card,
            text="",
            font=("Segoe UI", 8),
            fg=t["green"],
            bg=t["card"],
            anchor="w",
            cursor="hand2",
        )
        self.vbcable_hint.pack(fill="x")

        # Card 3: Wireless Connection Hub (WiFi + Bluetooth + QR)
        conn_card = RoundedCard(self.root, t, pad_x=16, pad_y=12)
        conn_card.pack(fill="both", expand=True, padx=22, pady=(0, 16))

        tk.Label(
            conn_card,
            text="WIRELESS CONNECTION HUB",
            font=("Segoe UI", 8, "bold"),
            fg=t["muted"],
            bg=t["card"],
        ).pack(anchor="w")

        conn_body = tk.Frame(conn_card, bg=t["card"])
        conn_body.pack(fill="both", expand=True, pady=(8, 0))

        # Left: QR Box
        qr_frame = tk.Frame(conn_body, bg="#FFFFFF", padx=4, pady=4)
        qr_frame.pack(side="left", padx=(0, 14), anchor="n")
        self.qr_label = tk.Label(
            qr_frame,
            text="Press\nSTART",
            font=("Segoe UI", 9, "bold"),
            fg="#0F172A",
            bg="#FFFFFF",
            width=14,
            height=6,
        )
        self.qr_label.pack()

        # Right: Live WiFi + Bluetooth Telemetry
        info_col = tk.Frame(conn_body, bg=t["card"])
        info_col.pack(side="left", fill="both", expand=True)

        self.wifi_pill = tk.Label(
            info_col,
            text="WiFi: Ready when started",
            font=("Consolas", 9, "bold"),
            fg=t["primary"],
            bg=t["surface"],
            anchor="w",
            padx=10,
            pady=5,
        )
        self.wifi_pill.pack(fill="x", pady=(0, 6))

        self.bt_pill = tk.Label(
            info_col,
            text="Bluetooth: Stopped",
            font=("Segoe UI", 9, "bold"),
            fg=t["muted"],
            bg=t["surface"],
            anchor="w",
            padx=10,
            pady=5,
        )
        self.bt_pill.pack(fill="x", pady=(0, 6))

        self.stats_label = tk.Label(
            info_col,
            text="Packets: 0   •   Buffer: 0 ms",
            font=("Segoe UI", 9),
            fg=t["muted"],
            bg=t["card"],
            anchor="w",
        )
        self.stats_label.pack(fill="x", pady=(2, 6))

        tk.Label(
            info_col,
            text="Discord / Zoom / Chrome / OBS Input:\nCABLE Output (VB-Audio Virtual Cable)",
            font=("Segoe UI", 8),
            fg=t["text"],
            bg=t["card"],
            justify="left",
            anchor="w",
        ).pack(fill="x")

    def _draw_hero_button(self, level: float = 0.0) -> None:
        t = self.t
        c = self.hero_canvas
        c.delete("all")
        cx, cy = 105, 88

        # Outer reactive glow ring
        ring_r = 66 + int(min(18, level * 22)) if self.running else 64
        ring_fill = t["red_glow"] if self.running else t["green_glow"]
        ring_outline = t["red"] if self.running else t["green"]
        c.create_oval(
            cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r,
            fill=ring_fill, outline=ring_outline, width=2,
        )

        # Main circular button
        btn_r = 56
        btn_fill = t["red"] if self.running else t["green"]
        fg_col = "#FFFFFF" if self.running else "#041A10"
        c.create_oval(
            cx - btn_r, cy - btn_r, cx + btn_r, cy + btn_r,
            fill=btn_fill, outline="",
        )

        # Vector microphone glyph inside button
        c.create_oval(cx - 8, cy - 31, cx + 8, cy - 17, fill=fg_col, outline="")
        c.create_rectangle(cx - 8, cy - 24, cx + 8, cy - 11, fill=fg_col, outline="")
        c.create_oval(cx - 8, cy - 18, cx + 8, cy - 4, fill=fg_col, outline="")
        c.create_arc(cx - 14, cy - 20, cx + 14, cy + 2, start=180, extent=180, style="arc", outline=fg_col, width=3)
        c.create_line(cx, cy + 2, cx, cy + 9, fill=fg_col, width=3)
        c.create_line(cx - 7, cy + 9, cx + 7, cy + 9, fill=fg_col, width=3)

        # Label
        btn_text = "STOP" if self.running else "START"
        sub_text = "LIVE MIC" if self.connected else ("LISTENING" if self.running else "RECEIVER")
        c.create_text(cx, cy + 24, text=btn_text, fill=fg_col, font=("Segoe UI", 12, "bold"))
        c.create_text(cx, cy + 39, text=sub_text, fill=fg_col, font=("Segoe UI", 8, "bold"))

    def _init_vu_segments(self) -> None:
        self.vu_canvas.delete("all")
        self.vu_bars = []
        w = max(320, self.vu_canvas.winfo_width())
        n = 28
        gap = 4
        seg_w = max(6, (w - gap * (n + 1)) / n)
        for i in range(n):
            x1 = gap + i * (seg_w + gap)
            x2 = x1 + seg_w
            rect = self.vu_canvas.create_rectangle(x1, 4, x2, 18, fill=self.t["pill_bg"], width=0)
            self.vu_bars.append(rect)

    def _update_vu_segments(self, level: float) -> None:
        if not self.vu_bars:
            return
        t = self.t
        n = len(self.vu_bars)
        lit = int(round(min(1.0, max(0.0, level)) * n))

        if level >= self.peak_hold:
            self.peak_hold = level
            self.peak_hold_ticks = 14
        elif self.peak_hold_ticks > 0:
            self.peak_hold_ticks -= 1
        else:
            self.peak_hold = max(0.0, self.peak_hold - 0.04)

        peak_idx = int(round(self.peak_hold * (n - 1))) if self.peak_hold > 0.03 else -1

        for i, rect in enumerate(self.vu_bars):
            if i < lit or i == peak_idx:
                ratio = i / float(n)
                if ratio < 0.62:
                    color = t["green"]
                elif ratio < 0.84:
                    color = t["amber"]
                else:
                    color = t["red"]
            else:
                color = t["pill_bg"]
            self.vu_canvas.itemconfig(rect, fill=color)

    def _refresh_devices(self, preferred_label: str = "") -> None:
        self.devices = list_output_devices()
        labels = [d["label"] for d in self.devices]
        self.device_combo["values"] = labels

        if preferred_label and preferred_label in labels:
            self.device_var.set(preferred_label)
            self.vbcable_hint.config(text="● Output device ready.", fg=self.t["green"])
            return

        vbcable = find_default_vbcable_device()
        if vbcable:
            self.device_var.set(vbcable["label"])
            self.vbcable_hint.config(
                text="● VB-CABLE detected automatically — ready to act as a real PC mic.",
                fg=self.t["green"],
            )
            self.vbcable_hint.unbind("<Button-1>")
        elif labels:
            self.device_var.set(labels[0])
            self.vbcable_hint.config(
                text="● VB-CABLE not found — click here to download free VB-CABLE driver.",
                fg=self.t["amber"],
            )
            self.vbcable_hint.bind("<Button-1>", lambda _e: webbrowser.open("https://vb-audio.com/Cable/"))
        else:
            self.device_var.set("")
            self.vbcable_hint.config(text="● No audio output devices found.", fg=self.t["red"])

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
            self.wifi_pill.config(text="WiFi: Ready when started", fg=self.t["primary"])
            self.bt_pill.config(text="Bluetooth: Stopped", fg=self.t["muted"])
            self.qr_label.config(image="", text="Press\nSTART", width=14, height=6)
            self._sync_status_visuals()

    def _sync_status_visuals(self) -> None:
        t = self.t
        if self.connected:
            self.status_badge.config(text="● LIVE MIC", fg="#041A10", bg=t["primary"])
            self.client_label.config(text=f"Connected: {self.connected_label}", fg=t["green"])
        elif self.running:
            self.status_badge.config(text="● LISTENING", fg="#041A10", bg=t["green"])
            self.client_label.config(text="Waiting for phone...", fg=t["muted"])
        else:
            self.status_badge.config(text="● STOPPED", fg=t["muted"], bg=t["pill_bg"])
            self.client_label.config(text="Waiting for phone...", fg=t["muted"])
        self._draw_hero_button(level=0.0)

    def _update_qr_display(self) -> None:
        url = self.server.web_url
        self.wifi_pill.config(text=f"WiFi IP: {self.server.lan_ip}  (Port {self.server.udp_audio_port})")
        if qrcode is not None and ImageTk is not None:
            qr = qrcode.QRCode(box_size=4, border=1)
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="#080D1A", back_color="#FFFFFF").resize((114, 114))
            self.qr_photo = ImageTk.PhotoImage(img)
            self.qr_label.config(image=self.qr_photo, text="", width=114, height=114)
        else:
            self.qr_label.config(text="QR Ready", width=14, height=6)

    def _on_client_change(self, connected: bool, label: str) -> None:
        def _apply():
            self.connected = connected
            self.connected_label = label
            self._sync_status_visuals()

        self.root.after(0, _apply)

    def _on_gain_change(self, _val=None) -> None:
        val = float(self.gain_var.get())
        self.audio.gain = val
        self.gain_val_label.config(text=f"{val:.1f}x")

    def _on_latency_change(self, _val=None) -> None:
        val = int(self.latency_var.get())
        self.audio.jitter.set_latency_ms(val)
        self.lat_val_label.config(text=f"{val} ms")

    def _on_toggle_change(self) -> None:
        self.audio.noise_gate_enabled = bool(self.gate_var.get())
        self.audio.muted = bool(self.mute_var.get())

    def _poll_ui(self) -> None:
        level = self.audio.current_level if self.running else 0.0
        self._update_vu_segments(level)
        if self.running:
            self._draw_hero_button(level=level)
            buf_ms = self.audio.jitter.buffered_ms
            pkts = self.server.packets_received
            self.stats_label.config(text=f"Packets: {pkts}   •   Buffer: {buf_ms:.0f} ms")
            bt_color = self.t["green"] if self.server.bt_enabled else self.t["amber"]
            self.bt_pill.config(text=f"Bluetooth: {self.server.bt_status}", fg=bt_color)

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
