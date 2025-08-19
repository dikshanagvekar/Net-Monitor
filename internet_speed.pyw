"""
NetMonitor — Cross-compatible PyQt5 / PyQt6 floating network monitor
- Works with PyQt6 or PyQt5 (auto-detects)
- Fixes DPI attribute naming differences
- Uses QRectF for QPainterPath.addRoundedRect
- Uses correct mouse global position API for each Qt version
- Features:
  * Floating, draggable always-on-top widget
  * Compact / full mode with animation
  * Wi-Fi info via pywifi with netsh/nmcli/airport fallbacks
  * Network Rx/Tx realtime graph (pyqtgraph when available; painter fallback otherwise)
  * **DL/UL labels show real-time throughput (Mbps) using psutil**
  * Optional background speedtests (if `speedtest-cli` present) — shown as "Max DL/UL"
  * CSV logging (configurable)
  * Session + daily data usage tracking (persistent)
  * Autorun helper (Windows registry)

Requirements (typical):
    pip install psutil pywifi
    pip install PyQt6   OR   pip install PyQt5
Optional:
    pip install pyqtgraph         # prettier graph
    pip install speedtest-cli     # optional background speedtests

If you use Windows autorun helper you may want pywin32 (optional)
"""
import sys
import os
import platform
import time
import json
import csv
import threading
import subprocess
from pathlib import Path
from datetime import datetime, date

# ---- Try PyQtGraph (optional, with clean fallback) ----
HAS_PG = False
pg = None
try:
    import pyqtgraph as pg  # noqa: F401
    HAS_PG = True
except Exception:
    HAS_PG = False

# ---- Qt import compatibility (PyQt6 preferred, fallback to PyQt5) ----
IS_PYQT6 = False
try:
    from PyQt6 import QtWidgets, QtGui, QtCore
    IS_PYQT6 = True
except Exception:
    try:
        from PyQt5 import QtWidgets, QtGui, QtCore
        IS_PYQT6 = False
    except Exception as e:
        print("ERROR: PyQt5 or PyQt6 is required. Install with `pip install PyQt6` or `pip install PyQt5`.")
        raise e

# Try to enable High DPI scaling in a cross-version way
try:
    # PyQt6 style
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.EnableHighDpiScaling, True)
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.UseHighDpiPixmaps, True)
except Exception:
    try:
        # PyQt5 style names
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    except Exception:
        # environment fallback
        os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
        os.environ.setdefault("QT_SCALE_FACTOR", "1")

# ---- other libs ----
try:
    import psutil
except Exception as e:
    print("Install psutil: pip install psutil"); raise e
try:
    import speedtest  # from speedtest-cli (optional)
except Exception:
    speedtest = None

# pywifi optional
try:
    import pywifi
    from pywifi import PyWiFi
    PYWIFI_AVAILABLE = True
except Exception:
    PYWIFI_AVAILABLE = False

# ---- Config & persistence ----
HOME = Path.home()
CFG_PATH = HOME / ".netmonitor_cfg.json"
DEFAULT_CFG = {
    "update_interval": 1.0,               # seconds between psutil polls
    "speedtest_interval": 300,            # seconds between background tests
    "enable_speedtest": True if speedtest else False,
    "compact_on_start": False,
    "csv_logging": True,
    "csv_path": str(HOME / "netmonitor_log.csv"),
    "graph_points": 120,
    "daily_bytes": 0,
    "last_daily_date": str(date.today()),
    "use_dark_colors": True
}


def load_cfg():
    try:
        if CFG_PATH.exists():
            with open(CFG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            for k, v in DEFAULT_CFG.items():
                cfg.setdefault(k, v)
            return cfg
    except Exception:
        pass
    return DEFAULT_CFG.copy()


def save_cfg(cfg):
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception as e:
        print("Failed to save config:", e)


cfg = load_cfg()

# ---- Utilities ----
SI = 1000.0  # use SI for Mbps

def human_bytes(n):
    if n is None:
        return "N/A"
    sign = "" if n >= 0 else "-"
    n = abs(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{sign}{n:3.2f} {unit}"
        n /= 1024.0
    return f"{sign}{n:.2f} PB"


# Wi-Fi info: try pywifi, then OS fallbacks
# NOTE: We keep Windows-only CREATE_NO_WINDOW guarded.
CREATE_NO_WINDOW = 0x08000000 if platform.system() == "Windows" else 0

def get_wifi_info():
    info = {"ssid": "N/A", "signal": "N/A", "bssid": "N/A", "iface": "N/A"}
    system = platform.system()
    # pywifi attempt (best effort)
    if PYWIFI_AVAILABLE:
        try:
            wifi = PyWiFi()
            ifaces = wifi.interfaces()
            if ifaces:
                iface = ifaces[0]
                info["iface"] = iface.name()
                try:
                    # scan_results can be heavy; prefer current connection
                    profiles = iface.network_profiles()
                    if profiles:
                        ss = profiles[0].ssid
                        if ss:
                            info["ssid"] = ss
                except Exception:
                    pass
        except Exception:
            pass
    # OS fallback
    try:
        if system == "Windows":
            out = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                errors="ignore",
                creationflags=CREATE_NO_WINDOW,
            ).stdout
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("SSID") and "BSSID" not in line:
                    parts = line.split(":", 1)
                    if len(parts) > 1:
                        info["ssid"] = parts[1].strip()
                if line.startswith("Signal"):
                    parts = line.split(":", 1)
                    if len(parts) > 1:
                        info["signal"] = parts[1].strip()
                if line.startswith("BSSID"):
                    parts = line.split(":", 1)
                    if len(parts) > 1:
                        info["bssid"] = parts[1].strip()
        elif system == "Linux":
            try:
                out = subprocess.run(
                    ["nmcli", "-t", "-f", "active,ssid,signal,bssid", "dev", "wifi"],
                    capture_output=True,
                    text=True,
                    errors="ignore",
                ).stdout
                for l in out.splitlines():
                    if l.startswith("yes:"):
                        parts = l.split(":")
                        if len(parts) >= 4:
                            info["ssid"], info["signal"], info["bssid"] = parts[1], parts[2] + "%", parts[3]
                            break
            except Exception:
                pass
        elif system == "Darwin":
            try:
                out = subprocess.run(
                    ["/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport", "-I"],
                    capture_output=True,
                    text=True,
                    errors="ignore",
                ).stdout
                for line in out.splitlines():
                    line = line.strip()
                    if line.startswith("SSID:"):
                        info["ssid"] = line.split(":", 1)[1].strip()
                    if line.startswith("agrCtlRSSI:"):
                        info["signal"] = line.split(":", 1)[1].strip() + " dBm"
            except Exception:
                pass
    except Exception:
        pass
    return info


# ---- CSV Logger ----
class CSVLogger:
    def __init__(self, path, enabled=True):
        self.path = Path(path)
        self.enabled = enabled
        self._ensure_header()

    def _ensure_header(self):
        if not self.path.exists():
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["timestamp", "bytes_sent_per_s", "bytes_recv_per_s", "rt_ul_mbps", "rt_dl_mbps", "ssid", "signal", "st_ul_mbps", "st_dl_mbps"])
            except Exception as e:
                print("CSV header create failed:", e)

    def log(self, sent_bps, recv_bps, rt_ul_mbps, rt_dl_mbps, ssid, signal, st_ul_mbps, st_dl_mbps):
        if not self.enabled:
            return
        try:
            with open(self.path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(
                    [
                        datetime.now().isoformat(),
                        f"{sent_bps:.2f}",
                        f"{recv_bps:.2f}",
                        f"{rt_ul_mbps:.2f}",
                        f"{rt_dl_mbps:.2f}",
                        ssid,
                        signal,
                        f"{st_ul_mbps:.2f}" if st_ul_mbps is not None else "",
                        f"{st_dl_mbps:.2f}" if st_dl_mbps is not None else "",
                    ]
                )
        except Exception as e:
            print("CSV log error:", e)


# ---- Worker (background loop + optional speedtest thread) ----
class WorkerSignals(QtCore.QObject):
    update = QtCore.pyqtSignal(dict)


class NetWorker(QtCore.QObject):
    def __init__(self, signals):
        super().__init__()
        self.signals = signals
        self._running = True
        self.old_counters = psutil.net_io_counters()
        self.current_st_dl = None  # Mbps
        self.current_st_ul = None  # Mbps

    def stop(self):
        self._running = False

    def run(self):
        while self._running:
            try:
                cur = psutil.net_io_counters()
                sent = cur.bytes_sent - self.old_counters.bytes_sent
                recv = cur.bytes_recv - self.old_counters.bytes_recv
                self.old_counters = cur
                sent_bps = sent / cfg["update_interval"]
                recv_bps = recv / cfg["update_interval"]
                wifi = get_wifi_info()
                payload = {
                    "sent_bps": sent_bps,
                    "recv_bps": recv_bps,
                    "wifi": wifi,
                    "st_dl": self.current_st_dl,
                    "st_ul": self.current_st_ul,
                }
                self.signals.update.emit(payload)
            except Exception as e:
                # keep running
                print("Worker loop error:", e)
            time.sleep(cfg["update_interval"])

    def speedtest_loop(self):
        if not speedtest or not cfg.get("enable_speedtest", False):
            return
        while self._running and cfg.get("enable_speedtest", False):
            try:
                st = speedtest.Speedtest()
                st.get_best_server()
                dl = st.download() / 1e6  # Mbps (SI)
                ul = st.upload(pre_allocate=False) / 1e6
                self.current_st_dl = dl
                self.current_st_ul = ul
            except Exception as e:
                print("Speedtest error:", e)
            # wait with small sleeps so we can stop promptly
            interval = max(30, int(cfg.get("speedtest_interval", 300)))
            for _ in range(int(interval // 5)):
                if not self._running:
                    break
                time.sleep(5)


# ---- Fallback Graph Widget (if pyqtgraph is missing) ----
class MiniGraph(QtWidgets.QWidget):
    """
    Lightweight scrolling graph drawn with QPainter if pyqtgraph isn't present.
    - Call push(value) with bytes/sec values (float).
    - It auto-scales to the max seen in the window, with a gentle decay for scale.
    - Two series supported: rx, tx.
    """

    def __init__(self, points=120, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(100)
        self.setMaximumHeight(120)
        self.points = max(30, int(points))
        self.rx = [0.0] * self.points
        self.tx = [0.0] * self.points
        self._max_seen = 1.0
        self._tick = 0

    def set_points(self, n):
        n = max(30, int(n))
        if n == self.points:
            return
        if n > self.points:
            diff = n - self.points
            self.rx = [0.0] * diff + self.rx
            self.tx = [0.0] * diff + self.tx
        else:
            self.rx = self.rx[-n:]
            self.tx = self.tx[-n:]
        self.points = n
        self.update()

    def push(self, rx_bps, tx_bps):
        self.rx = self.rx[1:] + [float(rx_bps)]
        self.tx = self.tx[1:] + [float(tx_bps)]
        # update max with decay so scale adapts smoothly
        current_max = max(max(self.rx), max(self.tx), 1.0)
        self._max_seen = max(current_max, self._max_seen * 0.98)
        self._tick = (self._tick + 1) % 8
        self.update()

    def paintEvent(self, e):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(8, 8, -8, -8)

        # background
        bg1 = QtGui.QColor(28, 30, 36, 180)
        bg2 = QtGui.QColor(18, 20, 24, 200)
        grad = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0, bg1)
        grad.setColorAt(1, bg2)
        painter.fillRect(r, grad)

        # border
        pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 30))
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawRoundedRect(r, 8, 8)

        if self._max_seen <= 0:
            return

        # axes/guide lines
        guide_pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 35))
        painter.setPen(guide_pen)
        for i in range(1, 4):
            y = r.top() + int(i * r.height() / 4)
            painter.drawLine(r.left() + 4, y, r.right() - 4, y)

        # scale text
        small_font = painter.font()
        small_font.setPointSizeF(max(6.0, small_font.pointSizeF() - 1))
        painter.setFont(small_font)
        painter.setPen(QtGui.QColor(220, 235, 255, 120))
        max_label = human_bytes(self._max_seen) + "/s"
        painter.drawText(r.adjusted(6, 2, -6, -2), QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop, max_label)

        # draw lines
        def to_points(series):
            pts = []
            for i, v in enumerate(series):
                x = r.left() + int(i * (r.width() / max(1, (self.points - 1))))
                h = int((v / self._max_seen) * (r.height() - 12))
                y = r.bottom() - 6 - h
                pts.append(QtCore.QPoint(x, y))
            return pts

        rx_pts = to_points(self.rx)
        tx_pts = to_points(self.tx)

        # RX line
        rx_pen = QtGui.QPen(QtGui.QColor(100, 200, 250, 220))
        rx_pen.setWidth(2)
        painter.setPen(rx_pen)
        for i in range(1, len(rx_pts)):
            painter.drawLine(rx_pts[i - 1], rx_pts[i])

        # TX line (dashed)
        tx_pen = QtGui.QPen(QtGui.QColor(200, 150, 255, 200))
        tx_pen.setWidth(1)
        tx_pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        painter.setPen(tx_pen)
        for i in range(1, len(tx_pts)):
            painter.drawLine(tx_pts[i - 1], tx_pts[i])


# ---- Main Window UI ----
class NetMonitorWindow(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        # window flags: frameless, always on top, tool window (no taskbar)
        flags = QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.WindowStaysOnTopHint
        try:
            # PyQt5: Qt.Tool to keep off taskbar (works sometimes)
            flags |= QtCore.Qt.Tool
        except Exception:
            pass
        self.setWindowFlags(flags)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)

        self._drag_pos = None
        self.compact = cfg.get("compact_on_start", False)

        # session/daily tracking
        self.session_start_bytes = psutil.net_io_counters().bytes_recv + psutil.net_io_counters().bytes_sent
        self._ensure_daily_reset()

        # csv logger
        self.csv_logger = CSVLogger(cfg.get("csv_path", str(HOME / "netmonitor_log.csv")), enabled=cfg.get("csv_logging", True))

        # graph history
        self.graph_points = cfg.get("graph_points", 120)
        self.rx_history = [0.0] * self.graph_points
        self.tx_history = [0.0] * self.graph_points

        # UI build
        self._build_ui()

        # background worker
        self.signals = WorkerSignals()
        self.signals.update.connect(self._on_update)
        self.worker = NetWorker(self.signals)
        self.worker_thread = threading.Thread(target=self.worker.run, daemon=True)
        self.worker_thread.start()
        if cfg.get("enable_speedtest", False) and speedtest:
            self.speed_thread = threading.Thread(target=self.worker.speedtest_loop, daemon=True)
            self.speed_thread.start()

        self.show()
        if self.compact:
            self.apply_compact(True, instant=True)

    def _ensure_daily_reset(self):
        today = date.today()
        last = date.fromisoformat(cfg.get("last_daily_date", str(today)))
        if last < today:
            cfg["daily_bytes"] = 0
            cfg["last_daily_date"] = str(today)
            save_cfg(cfg)

    def _build_ui(self):
        self.setWindowTitle("NetMonitor")
        self.resize(440, 250)
        layout = QtWidgets.QVBoxLayout()
        layout.setContentsMargins(10, 10, 10, 10)
        self.setLayout(layout)

        # top controls
        top = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel("NetMonitor")
        self.title.setStyleSheet("font-weight:600; font-size:13px;")
        top.addWidget(self.title)
        top.addStretch()

        self.btn_compact = QtWidgets.QPushButton("\u25A3")
        self.btn_compact.setFixedSize(26, 22)
        self.btn_compact.clicked.connect(self.toggle_compact)
        top.addWidget(self.btn_compact)

        self.btn_settings = QtWidgets.QPushButton("\u2699")
        self.btn_settings.setFixedSize(26, 22)
        self.btn_settings.clicked.connect(self.open_settings)
        top.addWidget(self.btn_settings)

        self.btn_close = QtWidgets.QPushButton("\u2715")
        self.btn_close.setFixedSize(26, 22)
        self.btn_close.clicked.connect(self.close_app)
        top.addWidget(self.btn_close)

        layout.addLayout(top)

        # info grid
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        self.lbl_wifi = QtWidgets.QLabel("Wi-Fi: —")
        self.lbl_signal = QtWidgets.QLabel("Signal: —")
        # Real-time throughput labels
        self.lbl_dl = QtWidgets.QLabel("DL: —")
        self.lbl_ul = QtWidgets.QLabel("UL: —")
        # Optional background speedtest results
        self.lbl_st = QtWidgets.QLabel("Max DL/UL: — / — Mbps")
        self.lbl_session = QtWidgets.QLabel("Since start: 0")
        self.lbl_daily = QtWidgets.QLabel("Today: 0")
        grid.addWidget(self.lbl_wifi, 0, 0)
        grid.addWidget(self.lbl_signal, 0, 1)
        grid.addWidget(self.lbl_dl, 1, 0)
        grid.addWidget(self.lbl_ul, 1, 1)
        grid.addWidget(self.lbl_st, 2, 0, 1, 2)
        grid.addWidget(self.lbl_session, 3, 0)
        grid.addWidget(self.lbl_daily, 3, 1)
        layout.addLayout(grid)

        # graph
        if HAS_PG:
            self.plot_container = self._build_pg_plot()
        else:
            self.plot_container = self._build_fallback_plot()

        layout.addWidget(self.plot_container)

        # tray icon
        self.tray = QtWidgets.QSystemTrayIcon(self)
        icon = QtGui.QIcon.fromTheme("network-workgroup")
        if icon.isNull():
            pix = QtGui.QPixmap(16, 16)
            pix.fill(QtGui.QColor("white"))
            icon = QtGui.QIcon(pix)
        self.tray.setIcon(icon)
        menu = QtWidgets.QMenu()
        menu.addAction("Show", self.showNormal)
        menu.addAction("Hide", self.hide)
        menu.addSeparator()
        menu.addAction("Enable autorun (Windows)", self.enable_autorun)
        menu.addSeparator()
        menu.addAction("Quit", self.close_app)
        self.tray.setContextMenu(menu)
        self.tray.show()

        # stylesheet
        self.setStyleSheet(
            """
            QWidget { color: #e8f0ff; background: rgba(18,20,24,220); border-radius:10px; }
            QLabel { font-size:12px; }
            QPushButton { background:transparent; color:#dbe9ff; border:none; }
            QPushButton:hover { color:#fff; }
        """
        )

    def _build_pg_plot(self):
        # Build a pyqtgraph plot widget container (only if HAS_PG)
        plot = pg.PlotWidget(background=None)
        plot.setFixedHeight(110)
        try:
            plot.hideAxis("bottom")
            plot.hideAxis("left")
        except Exception:
            pass
        plot.setMenuEnabled(False)
        try:
            plot.setMouseEnabled(x=False, y=False)
        except Exception:
            pass

        # lines
        self.rx_curve = plot.plot(pen=pg.mkPen(width=2))
        dash = QtCore.Qt.PenStyle.DashLine
        self.tx_curve = plot.plot(pen=pg.mkPen(width=1, style=dash))
        return plot

    def _build_fallback_plot(self):
        # Lightweight painter graph
        self.fallback_graph = MiniGraph(points=cfg.get("graph_points", 120))
        return self.fallback_graph

    # custom paint (rounded gradient background)
    def paintEvent(self, ev):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = self.rect()
        try:
            rectf = QtCore.QRectF(r)
            path = QtGui.QPainterPath()
            path.addRoundedRect(rectf, 12.0, 12.0)
            grad = QtGui.QLinearGradient(0, 0, 0, self.height())
            grad.setColorAt(0, QtGui.QColor(28, 30, 36, 240))
            grad.setColorAt(1, QtGui.QColor(18, 20, 24, 220))
            painter.fillPath(path, QtGui.QBrush(grad))
        except Exception:
            brush = QtGui.QBrush(QtGui.QColor(20, 22, 26, 220))
            painter.setBrush(brush)
            painter.setPen(QtGui.QPen(QtCore.Qt.GlobalColor.transparent))
            painter.drawRoundedRect(self.rect(), 10, 10)
        super().paintEvent(ev)

    # cross-version mouse position extraction
    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.MouseButton.LeftButton:
            try:
                if IS_PYQT6:
                    self._drag_pos = ev.globalPosition().toPoint() - self.frameGeometry().topLeft()
                else:
                    self._drag_pos = ev.globalPos() - self.frameGeometry().topLeft()
            except Exception:
                try:
                    self._drag_pos = ev.globalPos() - self.frameGeometry().topLeft()
                except Exception:
                    self._drag_pos = None
            ev.accept()

    def mouseMoveEvent(self, ev):
        if self._drag_pos is not None and (ev.buttons() & QtCore.Qt.MouseButton.LeftButton):
            try:
                if IS_PYQT6:
                    newpos = ev.globalPosition().toPoint() - self._drag_pos
                else:
                    newpos = ev.globalPos() - self._drag_pos
                self.move(newpos)
            except Exception:
                pass
            ev.accept()

    def mouseReleaseEvent(self, ev):
        self._drag_pos = None

    def toggle_compact(self):
        self.apply_compact(not self.compact)

    def apply_compact(self, enable=True, instant=False):
        self.compact = enable
        cfg["compact_on_start"] = bool(enable)
        save_cfg(cfg)
        if enable:
            if HAS_PG:
                self.plot_container.hide()
            else:
                self.plot_container.hide()
            self.title.hide()
            self.btn_settings.hide()
            self.btn_compact.setText("\u25A2")
            end_size = QtCore.QSize(260, 110)
        else:
            self.plot_container.show()
            self.title.show()
            self.btn_settings.show()
            self.btn_compact.setText("\u25A3")
            end_size = QtCore.QSize(440, 250)
        try:
            anim = QtCore.QPropertyAnimation(self, b"size")
            anim.setDuration(0 if instant else 280)
            anim.setStartValue(self.size())
            anim.setEndValue(end_size)
            anim.start()
            self._anim = anim
        except Exception:
            self.resize(end_size)

    def open_settings(self):
        dlg = SettingsDialog(self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.graph_points = cfg.get("graph_points", 120)
            self._ensure_history_len()
            self.csv_logger.path = Path(cfg.get("csv_path", self.csv_logger.path))
            self.csv_logger.enabled = cfg.get("csv_logging", True)
            if not HAS_PG and hasattr(self, "fallback_graph"):
                self.fallback_graph.set_points(self.graph_points)

    def _ensure_history_len(self):
        desired = cfg.get("graph_points", 120)
        if desired != len(self.rx_history):
            if desired > len(self.rx_history):
                diff = desired - len(self.rx_history)
                self.rx_history = [0.0] * diff + self.rx_history
                self.tx_history = [0.0] * diff + self.tx_history
            else:
                self.rx_history = self.rx_history[-desired:]
                self.tx_history = self.tx_history[-desired:]

    def enable_autorun(self):
        if platform.system() != "Windows":
            QtWidgets.QMessageBox.information(self, "Autorun", "Autorun helper implemented for Windows only.")
            return
        try:
            import winreg  # type: ignore
            exe = sys.executable
            script = os.path.abspath(sys.argv[0])
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE
            )
            val = f"\"{exe}\" \"{script}\""
            winreg.SetValueEx(key, "NetMonitor", 0, winreg.REG_SZ, val)
            winreg.CloseKey(key)
            QtWidgets.QMessageBox.information(self, "Autorun", "Enabled autorun for current user.")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Autorun", f"Failed to enable autorun: {e}")

    def close_app(self):
        self.worker.stop()
        QtWidgets.QApplication.quit()

    @QtCore.pyqtSlot(dict)
    def _on_update(self, payload):
        sent_bps = float(payload.get("sent_bps", 0.0))
        recv_bps = float(payload.get("recv_bps", 0.0))
        wifi = payload.get("wifi", {})
        st_dl = payload.get("st_dl")  # Mbps
        st_ul = payload.get("st_ul")

        # update histories
        self.tx_history = self.tx_history[1:] + [sent_bps]
        self.rx_history = self.rx_history[1:] + [recv_bps]
        if len(self.tx_history) > cfg.get("graph_points", self.graph_points):
            q = cfg.get("graph_points")
            self.tx_history = self.tx_history[-q:]
            self.rx_history = self.rx_history[-q:]

        # labels (Wi-Fi)
        self.lbl_wifi.setText(f"Wi-Fi: {wifi.get('ssid', 'N/A')}")
        self.lbl_signal.setText(f"Signal: {wifi.get('signal', 'N/A')}")

        # ---- REAL-TIME THROUGHPUT (always visible) ----
        # Convert bytes/sec to Mbps (SI: 1e6 bits)
        rt_dl_mbps = (recv_bps * 8.0) / 1e6
        rt_ul_mbps = (sent_bps * 8.0) / 1e6
        self.lbl_dl.setText(f"DL: {rt_dl_mbps:.2f} Mbps")
        self.lbl_ul.setText(f"UL: {rt_ul_mbps:.2f} Mbps")

        # Optional background speedtest results
        if st_dl is not None and st_ul is not None:
            self.lbl_st.setText(f"Max DL/UL: {st_dl:.2f} / {st_ul:.2f} Mbps")
        else:
            self.lbl_st.setText("Max DL/UL: — / — Mbps")

        # daily + session counters
        total_bytes = psutil.net_io_counters().bytes_recv + psutil.net_io_counters().bytes_sent
        session_used = total_bytes - self.session_start_bytes
        cfg["daily_bytes"] = int(cfg.get("daily_bytes", 0) + (sent_bps + recv_bps) * cfg["update_interval"])
        cfg["last_daily_date"] = str(date.today())
        if int(time.time()) % 30 == 0:
            save_cfg(cfg)

        self.lbl_session.setText(f"Since start: {human_bytes(session_used)}")
        self.lbl_daily.setText(f"Today: {human_bytes(cfg.get('daily_bytes', 0))}")

        # update curves / fallback graph
        if HAS_PG:
            try:
                self.rx_curve.setData(self.rx_history)
                self.tx_curve.setData(self.tx_history)
            except Exception:
                pass
        else:
            if hasattr(self, "fallback_graph"):
                self.fallback_graph.push(rx_bps=recv_bps, tx_bps=sent_bps)

        # csv logging
        self.csv_logger.log(sent_bps, recv_bps, rt_ul_mbps, rt_dl_mbps, wifi.get("ssid"), wifi.get("signal"), st_ul, st_dl)


# ---- Settings Dialog ----
class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings - NetMonitor")
        self.setModal(True)
        self._build()

    def _build(self):
        layout = QtWidgets.QFormLayout()

        self.spin_update = QtWidgets.QDoubleSpinBox()
        self.spin_update.setRange(0.2, 10)
        self.spin_update.setSingleStep(0.1)
        self.spin_update.setValue(cfg.get("update_interval", 1.0))
        layout.addRow("Update interval (s)", self.spin_update)

        self.spin_speed = QtWidgets.QSpinBox()
        self.spin_speed.setRange(30, 3600)
        self.spin_speed.setValue(cfg.get("speedtest_interval", 300))
        layout.addRow("Speedtest interval (s)", self.spin_speed)

        self.cb_speed = QtWidgets.QCheckBox("Enable background speedtests (requires speedtest-cli)")
        self.cb_speed.setChecked(cfg.get("enable_speedtest", False))
        layout.addRow(self.cb_speed)

        self.spin_graph = QtWidgets.QSpinBox()
        self.spin_graph.setRange(30, 1000)
        self.spin_graph.setValue(cfg.get("graph_points", 120))
        layout.addRow("Graph points", self.spin_graph)

        self.cb_compact = QtWidgets.QCheckBox("Start in compact mode")
        self.cb_compact.setChecked(cfg.get("compact_on_start", False))
        layout.addRow(self.cb_compact)

        self.cb_csv = QtWidgets.QCheckBox("Enable CSV logging")
        self.cb_csv.setChecked(cfg.get("csv_logging", True))
        layout.addRow(self.cb_csv)

        self.csv_path = QtWidgets.QLineEdit(cfg.get("csv_path", str(HOME / "netmonitor_log.csv")))
        browse = QtWidgets.QPushButton("Browse")
        browse.clicked.connect(self._browse)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(self.csv_path)
        h.addWidget(browse)
        layout.addRow("CSV file", h)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.on_ok)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.setLayout(layout)

    def _browse(self):
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "CSV file",
            cfg.get("csv_path", str(HOME / "netmonitor_log.csv")),
            "CSV Files (*.csv);;All Files (*)",
        )
        if p:
            self.csv_path.setText(p)

    def on_ok(self):
        cfg["update_interval"] = float(self.spin_update.value())
        cfg["speedtest_interval"] = int(self.spin_speed.value())
        cfg["enable_speedtest"] = bool(self.cb_speed.isChecked())
        cfg["graph_points"] = int(self.spin_graph.value())
        cfg["compact_on_start"] = bool(self.cb_compact.isChecked())
        cfg["csv_logging"] = bool(self.cb_csv.isChecked())
        cfg["csv_path"] = str(self.csv_path.text()) or cfg["csv_path"]
        save_cfg(cfg)
        self.accept()


# ---- Entry point ----
def main():
    app = QtWidgets.QApplication(sys.argv)
    # enable high DPI attributes if needed (again)
    try:
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.EnableHighDpiScaling, True)
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.UseHighDpiPixmaps, True)
    except Exception:
        pass

    if not HAS_PG:
        print("PyQtGraph not installed. Using built-in lightweight graph. Install with `pip install pyqtgraph` for richer graphs.")

    w = NetMonitorWindow()
    # PyQt6: app.exec(), PyQt5: app.exec_()
    try:
        code = app.exec()
    except AttributeError:
        code = app.exec_()
    sys.exit(code)


if __name__ == "__main__":
    main()
