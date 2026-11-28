"""
WifiMic PC Receiver — Standalone Windows Desktop App (WifiMic.exe)
------------------------------------------------------------------
Connects with the WifiMic Android App over WiFi OR Bluetooth (no cable needed!)
and routes live audio directly into VB-CABLE so Discord, Zoom, Google Meet,
Chrome, OBS, and games see your phone as a real PC microphone.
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


BG_DARK = "#0B1120"
BG_CARD = "#162032"
BG_INPUT = "#0F172A"
TEXT_MAIN = "#F8FAFC"
TEXT_MUTED = "#94A3B8"
ACCENT_GREEN = "#22C55E"
ACCENT_BLUE = "#38BDF8"
ACCENT_RED = "#EF4444"
ACCENT_AMBER = "#F59E0B"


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


class WifiMicApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("WifiMic — WiFi & Bluetooth PC Receiver")
        self.root.geometry("515x725")
        self.root.resizable(False, False)
        self.root.configure(bg=BG_DARK)

        self.audio = AudioOutputEngine(target_latency_ms=30)
        self.server = WifiMicNetworkServer(
            on_audio=self.audio.push_audio,
            on_client_change=self._on_client_change,
            enable_bluetooth=True,
        )

        self.devices = []
        self.running = False
        self.qr_photo = None

        self._build_ui()
        self._refresh_devices()
        self._poll_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            fieldbackground=BG_CARD,
            background=BG_CARD,
            foreground=TEXT_MAIN,
            arrowcolor=TEXT_MAIN,
        )

        # Header
        header = tk.Frame(self.root, bg=BG_DARK)
        header.pack(fill="x", padx=22, pady=(18, 6))

        tk.Label(
            header,
            text="WifiMic PC",
            font=("Segoe UI", 22, "bold"),
            fg=TEXT_MAIN,
            bg=BG_DARK,
        ).pack(side="left")

        self.status_badge = tk.Label(
            header,
            text="  STOPPED  ",
            font=("Segoe UI", 9, "bold"),
            fg=BG_DARK,
            bg=TEXT_MUTED,
            padx=10,
            pady=4,
        )
        self.status_badge.pack(side="right", pady=6)

        tk.Label(
            self.root,
            text="Wireless Android microphone via WiFi OR Bluetooth (no cable needed)",
            font=("Segoe UI", 10),
            fg=TEXT_MUTED,
            bg=BG_DARK,
            anchor="w",
        ).pack(fill="x", padx=22, pady=(0, 12))

        # Big One-Button Start/Stop
        self.power_btn = tk.Button(
            self.root,
            text="START RECEIVER",
            font=("Segoe UI", 14, "bold"),
            bg=ACCENT_GREEN,
            fg=BG_DARK,
            activebackground="#16A34A",
            activeforeground=TEXT_MAIN,
            relief="flat",
            cursor="hand2",
            height=2,
            command=self._toggle_running,
        )
        self.power_btn.pack(fill="x", padx=22, pady=(0, 12))

        # Virtual Mic Output Card
        dev_card = tk.Frame(self.root, bg=BG_CARD, padx=14, pady=12)
        dev_card.pack(fill="x", padx=22, pady=(0, 12))

        top_row = tk.Frame(dev_card, bg=BG_CARD)
        top_row.pack(fill="x")
        tk.Label(
            top_row,
            text="Virtual Microphone Output (select CABLE Input)",
            font=("Segoe UI", 9, "bold"),
            fg=TEXT_MAIN,
            bg=BG_CARD,
        ).pack(side="left")

        btn_row = tk.Frame(top_row, bg=BG_CARD)
        btn_row.pack(side="right")

        tk.Button(
            btn_row,
            text="Open Firewall",
            font=("Segoe UI", 8),
            bg="#1D4ED8",
            fg=TEXT_MAIN,
            relief="flat",
            cursor="hand2",
            padx=6,
            command=open_windows_firewall_ports,
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            btn_row,
            text="Refresh",
            font=("Segoe UI", 8),
            bg="#334155",
            fg=TEXT_MAIN,
            relief="flat",
            cursor="hand2",
            padx=6,
            command=self._refresh_devices,
        ).pack(side="left")

        self.device_var = tk.StringVar()
        self.device_combo = ttk.Combobox(
            dev_card,
            textvariable=self.device_var,
            state="readonly",
            font=("Segoe UI", 9),
        )
        self.device_combo.pack(fill="x", pady=(8, 4))

        self.vbcable_hint = tk.Label(
            dev_card,
            text="",
            font=("Segoe UI", 8),
            fg=ACCENT_GREEN,
            bg=BG_CARD,
            anchor="w",
            cursor="hand2",
        )
        self.vbcable_hint.pack(fill="x")

        # Live Mic Meter & Controls Card
        meter_card = tk.Frame(self.root, bg=BG_CARD, padx=14, pady=12)
        meter_card.pack(fill="x", padx=22, pady=(0, 12))

        meter_top = tk.Frame(meter_card, bg=BG_CARD)
        meter_top.pack(fill="x")
        tk.Label(
            meter_top,
            text="Live Phone Mic Level",
            font=("Segoe UI", 9, "bold"),
            fg=TEXT_MAIN,
            bg=BG_CARD,
        ).pack(side="left")

        self.client_label = tk.Label(
            meter_top,
            text="Waiting for phone...",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.client_label.pack(side="right")

        self.meter_canvas = tk.Canvas(
            meter_card,
            height=16,
            bg=BG_INPUT,
            highlightthickness=0,
        )
        self.meter_canvas.pack(fill="x", pady=(8, 10))
        self.meter_bar = self.meter_canvas.create_rectangle(0, 0, 0, 16, fill=ACCENT_GREEN, width=0)

        controls = tk.Frame(meter_card, bg=BG_CARD)
        controls.pack(fill="x")

        tk.Label(controls, text="Mic Boost:", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD).grid(
            row=0, column=0, sticky="w"
        )
        self.gain_var = tk.DoubleVar(value=1.0)
        tk.Scale(
            controls,
            from_=0.5,
            to=3.0,
            resolution=0.1,
            orient="horizontal",
            variable=self.gain_var,
            bg=BG_CARD,
            fg=TEXT_MAIN,
            troughcolor=BG_INPUT,
            highlightthickness=0,
            length=140,
            command=self._on_gain_change,
        ).grid(row=0, column=1, padx=(6, 14))

        tk.Label(controls, text="Buffer (ms):", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD).grid(
            row=0, column=2, sticky="w"
        )
        self.latency_var = tk.IntVar(value=30)
        tk.Scale(
            controls,
            from_=15,
            to=80,
            resolution=5,
            orient="horizontal",
            variable=self.latency_var,
            bg=BG_CARD,
            fg=TEXT_MAIN,
            troughcolor=BG_INPUT,
            highlightthickness=0,
            length=120,
            command=self._on_latency_change,
        ).grid(row=0, column=3, padx=(6, 0))

        toggles = tk.Frame(meter_card, bg=BG_CARD)
        toggles.pack(fill="x", pady=(8, 0))

        self.gate_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            toggles,
            text="Noise Gate (reduces room hiss)",
            variable=self.gate_var,
            command=self._on_toggle_change,
            bg=BG_CARD,
            fg=TEXT_MAIN,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=TEXT_MAIN,
            font=("Segoe UI", 9),
        ).pack(side="left")

        self.mute_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            toggles,
            text="Mute Mic",
            variable=self.mute_var,
            command=self._on_toggle_change,
            bg=BG_CARD,
            fg=ACCENT_AMBER,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=ACCENT_AMBER,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="right")

        # Connection Card (WiFi + Bluetooth)
        qr_card = tk.Frame(self.root, bg=BG_CARD, padx=14, pady=12)
        qr_card.pack(fill="both", expand=True, padx=22, pady=(0, 18))

        tk.Label(
            qr_card,
            text="Connect Phone — WiFi or Bluetooth",
            font=("Segoe UI", 10, "bold"),
            fg=TEXT_MAIN,
            bg=BG_CARD,
        ).pack(anchor="w")

        tk.Label(
            qr_card,
            text="• WiFi: Open WifiMic Android App & tap CONNECT (auto-finds PC).\n"
            "• Bluetooth: Pair phone with PC once, pick Bluetooth tab & tap CONNECT.",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            justify="left",
        ).pack(anchor="w", pady=(4, 8))

        qr_body = tk.Frame(qr_card, bg=BG_CARD)
        qr_body.pack(fill="both", expand=True)

        self.qr_label = tk.Label(qr_body, bg=BG_CARD)
        self.qr_label.pack(side="left", padx=(4, 14))

        info_col = tk.Frame(qr_body, bg=BG_CARD)
        info_col.pack(side="left", fill="both", expand=True)

        self.url_label = tk.Label(
            info_col,
            text="Click START RECEIVER\nto enable WiFi & Bluetooth",
            font=("Consolas", 9, "bold"),
            fg=ACCENT_BLUE,
            bg=BG_CARD,
            anchor="w",
            justify="left",
        )
        self.url_label.pack(anchor="w", pady=(4, 4))

        self.bt_label = tk.Label(
            info_col,
            text="Bluetooth: Stopped",
            font=("Segoe UI", 9, "bold"),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            anchor="w",
        )
        self.bt_label.pack(anchor="w", pady=(2, 4))

        self.stats_label = tk.Label(
            info_col,
            text="Packets: 0 | Buffer: 0 ms",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            anchor="w",
        )
        self.stats_label.pack(anchor="w", pady=(2, 6))

        tk.Label(
            info_col,
            text="In Discord / Zoom / Chrome / OBS:\nSelect 'CABLE Output (VB-Audio\nVirtual Cable)' as Microphone.",
            font=("Segoe UI", 9),
            fg=TEXT_MAIN,
            bg=BG_CARD,
            justify="left",
        ).pack(anchor="w")

    def _refresh_devices(self) -> None:
        self.devices = list_output_devices()
        labels = [d["label"] for d in self.devices]
        self.device_combo["values"] = labels

        vbcable = find_default_vbcable_device()
        if vbcable:
            self.device_var.set(vbcable["label"])
            self.vbcable_hint.config(
                text="VB-CABLE detected automatically! Ready to act as a real PC mic.",
                fg=ACCENT_GREEN,
            )
            self.vbcable_hint.unbind("<Button-1>")
        elif labels:
            self.device_var.set(labels[0])
            self.vbcable_hint.config(
                text="VB-CABLE not found — click here to download free VB-CABLE driver.",
                fg=ACCENT_AMBER,
            )
            self.vbcable_hint.bind("<Button-1>", lambda _e: webbrowser.open("https://vb-audio.com/Cable/"))
        else:
            self.device_var.set("")
            self.vbcable_hint.config(text="No audio output devices found.", fg=ACCENT_RED)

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
            self.power_btn.config(text="STOP RECEIVER", bg=ACCENT_RED, fg=TEXT_MAIN)
            self.status_badge.config(text="  LISTENING  ", bg=ACCENT_GREEN, fg=BG_DARK)
            self.device_combo.config(state="disabled")
            self._update_qr_display()
        else:
            self.server.stop()
            self.audio.stop()
            self.running = False
            self.power_btn.config(text="START RECEIVER", bg=ACCENT_GREEN, fg=BG_DARK)
            self.status_badge.config(text="  STOPPED  ", bg=TEXT_MUTED, fg=BG_DARK)
            self.device_combo.config(state="readonly")
            self.client_label.config(text="Waiting for phone...", fg=TEXT_MUTED)
            self.bt_label.config(text="Bluetooth: Stopped", fg=TEXT_MUTED)

    def _update_qr_display(self) -> None:
        url = self.server.web_url
        self.url_label.config(text=f"WiFi IP: {self.server.lan_ip}\nUDP Port: {self.server.udp_audio_port}\n{url}")
        if qrcode is not None and ImageTk is not None:
            qr = qrcode.QRCode(box_size=4, border=2)
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white").resize((128, 128))
            self.qr_photo = ImageTk.PhotoImage(img)
            self.qr_label.config(image=self.qr_photo, text="")
        else:
            self.qr_label.config(text="[QR unavailable]", fg=TEXT_MUTED)

    def _on_client_change(self, connected: bool, label: str) -> None:
        def _apply():
            if connected:
                self.client_label.config(text=f"Connected: {label}", fg=ACCENT_GREEN)
                self.status_badge.config(text="  LIVE MIC  ", bg=ACCENT_BLUE, fg=BG_DARK)
            elif self.running:
                self.client_label.config(text="Waiting for phone...", fg=TEXT_MUTED)
                self.status_badge.config(text="  LISTENING  ", bg=ACCENT_GREEN, fg=BG_DARK)

        self.root.after(0, _apply)

    def _on_gain_change(self, _val=None) -> None:
        self.audio.gain = float(self.gain_var.get())

    def _on_latency_change(self, _val=None) -> None:
        self.audio.jitter.set_latency_ms(int(self.latency_var.get()))

    def _on_toggle_change(self) -> None:
        self.audio.noise_gate_enabled = bool(self.gate_var.get())
        self.audio.muted = bool(self.mute_var.get())

    def _poll_ui(self) -> None:
        width = max(1, self.meter_canvas.winfo_width())
        level = self.audio.current_level if self.running else 0.0
        bar_w = int(width * min(1.0, max(0.0, level)))
        color = ACCENT_GREEN if level < 0.75 else (ACCENT_AMBER if level < 0.92 else ACCENT_RED)
        self.meter_canvas.coords(self.meter_bar, 0, 0, bar_w, 16)
        self.meter_canvas.itemconfig(self.meter_bar, fill=color)

        if self.running:
            buf_ms = self.audio.jitter.buffered_ms
            pkts = self.server.packets_received
            self.stats_label.config(text=f"Packets: {pkts} | Buffer: {buf_ms:.0f} ms")
            bt_color = ACCENT_GREEN if self.server.bt_enabled else ACCENT_AMBER
            self.bt_label.config(text=f"Bluetooth: {self.server.bt_status}", fg=bt_color)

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
