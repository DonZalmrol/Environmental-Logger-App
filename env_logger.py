"""
Environmental Logger - Desktop Companion v1.0.0
Connects to an ESP32 Environmental Logger over WiFi,
displays live sensor data, charts, and optional CSV logging.
"""
import sys
import os
import csv
from datetime import datetime
from collections import deque

import requests
from PySide6.QtCore import (
    Qt, QTimer, QThread, Signal, QSettings, QSize, QStandardPaths,
)
from PySide6.QtGui import (
    QIcon, QAction, QFont, QColor, QPixmap, QPainter,
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QGridLayout, QLabel, QLineEdit, QPushButton, QGroupBox, QDialog,
    QFormLayout, QComboBox, QSpinBox, QFileDialog, QMessageBox,
    QFrame, QTabWidget, QScrollArea, QToolBar, QCheckBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QSplitter,
    QTreeWidget, QTreeWidgetItem, QListWidget,
)
import pyqtgraph as pg


# === Constants ===============================================================
APP_NAME    = "Environmental Logger"
APP_VERSION = "1.1.0"
ORG_NAME    = "EnvironmentalLogger"
MAX_POINTS  = 600          # 10 min at 1 s polling

POLL_OPTIONS = [
    ("1 s", 1), ("2 s", 2), ("5 s", 5),
    ("10 s", 10), ("30 s", 30), ("60 s", 60),
]
IAQ_LABELS = ["Stabilizing", "Uncertain", "Calibrating", "Calibrated"]

CSV_COLUMNS = [
    "timestamp", "epoch", "cpm", "cpm1", "cpm2", "dose_usv",
    "tube1_cps", "tube2_cps", "tube_hv", "temperature", "pressure_hpa",
    "humidity", "iaq", "iaq_accuracy", "co2_ppm", "voc_ohm", "hcho_ppm",
    "pm01", "pm25", "pm10", "luminosity", "free_heap_bytes",
    "cpu0_pct", "cpu1_pct", "wifi_rssi",
]


# === Colour helpers ==========================================================
def dose_colour(usv):
    if usv < 0.1:  return "#4caf50"
    if usv < 0.5:  return "#ffc107"
    if usv < 1.0:  return "#ff9800"
    return "#f44336"


def iaq_colour(iaq):
    if iaq < 51:   return "#4caf50"
    if iaq < 101:  return "#8bc34a"
    if iaq < 151:  return "#ffc107"
    if iaq < 201:  return "#ff9800"
    if iaq < 301:  return "#f44336"
    return "#9c27b0"


# =============================================================================
#  Background HTTP poller (keeps the UI responsive)
# =============================================================================
class Poller(QThread):
    data_ready = Signal(dict)
    error      = Signal(str)

    def __init__(self, ip, timeout=4):
        super().__init__()
        self._ip      = ip
        self._timeout = timeout

    def run(self):
        try:
            r = requests.get(
                f"http://{self._ip}/json", timeout=self._timeout
            )
            r.raise_for_status()
            self.data_ready.emit(r.json())
        except Exception as exc:
            self.error.emit(str(exc))


# =============================================================================
#  Metric card - a single sensor value display
# =============================================================================
class MetricCard(QFrame):
    def __init__(self, title, unit="", big=False):
        super().__init__()
        self.setObjectName("metricCard")
        lo = QVBoxLayout(self)
        lo.setContentsMargins(10, 8, 10, 8)
        lo.setSpacing(2)

        self._title_lbl = QLabel(title)
        self._title_lbl.setObjectName("cardTitle")
        lo.addWidget(self._title_lbl)

        self._value_lbl = QLabel("\u2014")
        self._value_lbl.setObjectName("cardValueBig" if big else "cardValue")
        lo.addWidget(self._value_lbl)

        self._unit_lbl = QLabel(unit)
        self._unit_lbl.setObjectName("cardUnit")
        lo.addWidget(self._unit_lbl)

        # Gauge bar (hidden by default)
        self._gauge_bg = QFrame()
        self._gauge_bg.setFixedHeight(5)
        self._gauge_bg.setObjectName("gaugeBg")
        self._gauge_fill = QFrame(self._gauge_bg)
        self._gauge_fill.setFixedHeight(5)
        self._gauge_fill.setObjectName("gaugeFill")
        lo.addWidget(self._gauge_bg)
        self._gauge_bg.hide()

    def set_title(self, text):
        self._title_lbl.setText(text)

    def set_value(self, text, colour=None):
        self._value_lbl.setText(str(text))
        self._value_lbl.setStyleSheet(f"color:{colour};" if colour else "")

    def set_gauge(self, pct, colour="#58a6ff"):
        self._gauge_bg.show()
        pct = max(0, min(100, int(pct)))
        w = max(0, int(self._gauge_bg.width() * pct / 100))
        self._gauge_fill.setFixedWidth(w)
        self._gauge_fill.setStyleSheet(
            f"background:{colour};border-radius:2px;"
        )


# =============================================================================
#  Live chart (pyqtgraph rolling plot)
# =============================================================================
class LiveChart(pg.PlotWidget):
    def __init__(self, title, series, parent=None):
        super().__init__(parent, background="#1c2733", title=title)
        self.setMinimumHeight(150)
        self.showGrid(x=True, y=True, alpha=0.12)
        self.addLegend(offset=(10, 5))
        self.curves  = []
        self.buffers = []
        for label, colour in series:
            self.buffers.append(deque(maxlen=MAX_POINTS))
            self.curves.append(
                self.plot(pen=pg.mkPen(colour, width=2), name=label)
            )

    def append(self, values):
        for buf, val in zip(self.buffers, values):
            buf.append(val)
        for curve, buf in zip(self.curves, self.buffers):
            curve.setData(list(buf))


# =============================================================================
#  Static chart (for history tab — not rolling, shows full dataset)
# =============================================================================
class StaticChart(pg.PlotWidget):
    def __init__(self, title, parent=None):
        super().__init__(parent, background="#1c2733", title=title)
        self.setMinimumHeight(180)
        self.showGrid(x=True, y=True, alpha=0.12)
        self.addLegend(offset=(10, 5))

    def set_data(self, series):
        """series: list of (label, colour, y_values)"""
        self.clear()
        self.addLegend(offset=(10, 5))
        for label, colour, ys in series:
            self.plot(ys, pen=pg.mkPen(colour, width=2), name=label)


# =============================================================================
#  History tab — load and visualise previously saved CSV logs
# =============================================================================
class HistoryTab(QWidget):
    """Open a CSV log file, show summary stats, data table, and charts."""

    # Column definitions: (csv_col, display_label, format, chart_group)
    # chart_group: None = not charted
    COL_DEFS = [
        ("timestamp",    "Timestamp",     "s",   None),
        ("dose_usv",     "Dose \u00b5Sv/h", ".4f", "dose"),
        ("cpm",          "CPM",            ".0f", "dose"),
        ("cpm1",         "Tube 1 CPM",     ".0f", None),
        ("cpm2",         "Tube 2 CPM",     ".0f", None),
        ("tube1_cps",    "Tube 1 CPS",     ".0f", None),
        ("tube2_cps",    "Tube 2 CPS",     ".0f", None),
        ("tube_hv",      "Tube HV (V)",    ".1f", None),
        ("temperature",  "Temp \u00b0C",   ".1f", "env"),
        ("pressure_hpa", "Pressure hPa",   ".1f", None),
        ("humidity",     "Humidity %",     ".1f", "env"),
        ("iaq",          "IAQ",            ".1f", "air"),
        ("co2_ppm",      "CO\u2082 ppm",   ".0f", "air"),
        ("hcho_ppm",     "HCHO ppm",       ".3f", None),
        ("pm01",         "PM 1.0",         ".0f", "pm"),
        ("pm25",         "PM 2.5",         ".0f", "pm"),
        ("pm10",         "PM 10",          ".0f", "pm"),
        ("luminosity",   "Luminosity lux", ".0f", None),
    ]

    def __init__(self, log_dir=None, parent=None):
        super().__init__(parent)
        self._rows = []       # list of dicts
        self._header = []     # CSV header names
        self._log_dir = log_dir
        lo = QHBoxLayout(self)
        lo.setContentsMargins(8, 8, 8, 4)

        # -- Left panel: log file tree ----------------------------------------
        left = QVBoxLayout()
        left_lbl = QLabel("\U0001f4c1  Recorded Logs")
        left_lbl.setStyleSheet("font-weight:700; font-size:12px; color:#1a73e8;")
        left.addWidget(left_lbl)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Date", "Rows", "Size"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setFixedWidth(310)
        self.tree.setStyleSheet(
            "QTreeWidget { background:white; border:1px solid #d0d4da;"
            " border-radius:6px; font-size:12px; }"
            "QTreeWidget::item { padding:4px; }"
            "QTreeWidget::item:selected { background:#58a6ff; color:white; }"
            "QHeaderView::section { background:#e8ebef; padding:5px;"
            " border:1px solid #d0d4da; font-weight:600; font-size:11px; }"
        )
        self.tree.itemClicked.connect(self._tree_item_clicked)
        left.addWidget(self.tree, 1)

        # Empty-state label (shown when no logs exist)
        self.empty_lbl = QLabel(
            "\u26a0  No logs recorded yet.\n\n"
            "Connect to an ESP32 logger\n"
            "and data will be saved here\nautomatically."
        )
        self.empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_lbl.setStyleSheet(
            "color:#9ca3af; font-size:12px; padding:20px;"
            " background:white; border:1px solid #d0d4da; border-radius:6px;"
        )
        self.empty_lbl.setFixedWidth(310)
        left.addWidget(self.empty_lbl)
        self.empty_lbl.hide()

        btn_row = QHBoxLayout()
        refresh_btn = QPushButton("\U0001f504  Refresh")
        refresh_btn.clicked.connect(self.refresh_file_list)
        btn_row.addWidget(refresh_btn)
        self.open_btn = QPushButton("\U0001f4c2  Open Other\u2026")
        self.open_btn.clicked.connect(self._open_file)
        btn_row.addWidget(self.open_btn)
        left.addLayout(btn_row)
        lo.addLayout(left)

        # -- Right panel: detail view -----------------------------------------
        right = QVBoxLayout()

        self.file_lbl = QLabel("Select a log file from the list")
        self.file_lbl.setStyleSheet(
            "color:#6b7280; font-size:12px; font-style:italic; padding:4px;"
        )
        right.addWidget(self.file_lbl)

        # -- Summary cards ----------------------------------------------------
        self.summary_group = QGroupBox("\U0001f4ca  Summary")
        sg = QGridLayout(self.summary_group)
        self.s_rows     = MetricCard("Rows", "data points")
        self.s_duration = MetricCard("Duration", "")
        self.s_range    = MetricCard("Time Range", "")
        self.s_dose_avg = MetricCard("Avg Dose", "\u00b5Sv/h")
        self.s_dose_max = MetricCard("Max Dose", "\u00b5Sv/h")
        self.s_temp_avg = MetricCard("Avg Temp", "\u00b0C")
        self.s_hum_avg  = MetricCard("Avg Humidity", "% RH")
        self.s_cpm_avg  = MetricCard("Avg CPM", "counts/min")
        for i, c in enumerate([
            self.s_rows, self.s_duration, self.s_range, self.s_dose_avg,
            self.s_dose_max, self.s_temp_avg, self.s_hum_avg, self.s_cpm_avg,
        ]):
            sg.addWidget(c, i // 4, i % 4)
        right.addWidget(self.summary_group)

        # -- Splitter: table above, charts below ------------------------------
        splitter = QSplitter(Qt.Orientation.Vertical)

        # Table
        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            "QTableWidget { background:white; alternate-background-color:#f8f9fb;"
            " gridline-color:#e5e7eb; border:1px solid #d0d4da; border-radius:6px; }"
            "QHeaderView::section { background:#e8ebef; padding:6px;"
            " border:1px solid #d0d4da; font-weight:600; font-size:11px; }"
        )
        splitter.addWidget(self.table)

        # Charts (in a scroll area)
        chart_scroll = QScrollArea()
        chart_scroll.setWidgetResizable(True)
        chart_inner = QWidget()
        self._chart_lo = QVBoxLayout(chart_inner)

        self.hc_dose = StaticChart("Dose \u00b5Sv/h & CPM")
        self.hc_env  = StaticChart("Temperature & Humidity")
        self.hc_air  = StaticChart("IAQ & CO\u2082")
        self.hc_pm   = StaticChart("Particulate Matter")
        for ch in [self.hc_dose, self.hc_env, self.hc_air, self.hc_pm]:
            self._chart_lo.addWidget(ch)
        self._chart_lo.addStretch()

        chart_scroll.setWidget(chart_inner)
        splitter.addWidget(chart_scroll)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)

        right.addWidget(splitter, 1)
        lo.addLayout(right, 1)

        # Auto-populate file list on startup
        if self._log_dir:
            QTimer.singleShot(200, self.refresh_file_list)

    # -- File tree -------------------------------------------------------------
    def refresh_file_list(self):
        """Scan log_dir and populate the tree widget."""
        self.tree.clear()
        files = []
        if self._log_dir and os.path.isdir(self._log_dir):
            files = sorted(
                [f for f in os.listdir(self._log_dir)
                 if f.startswith("env_log_") and f.endswith(".csv")],
                reverse=True,
            )
        if not files:
            self.tree.hide()
            self.empty_lbl.show()
            return
        self.tree.show()
        self.empty_lbl.hide()
        for fname in files:
            path = os.path.join(self._log_dir, fname)
            # Extract date from filename  env_log_YYYY-MM-DD.csv
            date_part = fname.replace("env_log_", "").replace(".csv", "")
            # Count rows and file size
            try:
                size_bytes = os.path.getsize(path)
                if size_bytes < 1024:
                    size_str = f"{size_bytes} B"
                elif size_bytes < 1048576:
                    size_str = f"{size_bytes / 1024:.1f} KB"
                else:
                    size_str = f"{size_bytes / 1048576:.1f} MB"
                with open(path, "r", encoding="utf-8") as f:
                    row_count = max(0, sum(1 for _ in f) - 1)  # minus header
            except Exception:
                row_count = 0
                size_str = "?"
            item = QTreeWidgetItem([date_part, str(row_count), size_str])
            item.setData(0, Qt.ItemDataRole.UserRole, path)
            self.tree.addTopLevelItem(item)
        self.tree.resizeColumnToContents(0)
        self.tree.resizeColumnToContents(1)
        self.tree.resizeColumnToContents(2)
        # Auto-select the first (newest) log
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._tree_item_clicked(self.tree.topLevelItem(0), 0)

    def _tree_item_clicked(self, item, column):
        if not item:
            return
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path and os.path.exists(path):
            self._load_csv(path)

    # -- Open external file ---------------------------------------------------
    def _open_file(self):
        start_dir = self._log_dir or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "Open CSV Log", start_dir,
            "CSV Files (*.csv);;All Files (*)",
        )
        if not path:
            return
        self._load_csv(path)

    def load_file(self, path):
        """Public method so the main window can trigger a load."""
        self._load_csv(path)

    def _load_csv(self, path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                self._header = reader.fieldnames or []
                self._rows = list(reader)
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Could not read file:\n{e}")
            return

        if not self._rows:
            QMessageBox.information(self, "Empty", "The CSV file has no data rows.")
            return

        self.file_lbl.setText(
            f"{os.path.basename(path)}  \u2014  {len(self._rows)} rows"
        )
        self._populate_table()
        self._populate_summary()
        self._populate_charts()

    # -- Table ----------------------------------------------------------------
    def _populate_table(self):
        display_cols = [
            (cd[0], cd[1]) for cd in self.COL_DEFS if cd[0] in self._header
        ]
        self.table.setRowCount(len(self._rows))
        self.table.setColumnCount(len(display_cols))
        self.table.setHorizontalHeaderLabels([dc[1] for dc in display_cols])

        for r, row in enumerate(self._rows):
            for c, (key, _) in enumerate(display_cols):
                val = row.get(key, "")
                item = QTableWidgetItem(str(val))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, c, item)

        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.scrollToTop()

    # -- Summary stats --------------------------------------------------------
    def _float_col(self, key):
        """Extract a column as floats, skipping blanks."""
        vals = []
        for row in self._rows:
            v = row.get(key, "")
            try:
                vals.append(float(v))
            except (ValueError, TypeError):
                pass
        return vals

    def _populate_summary(self):
        n = len(self._rows)
        self.s_rows.set_value(str(n))

        # Time range
        first_ts = self._rows[0].get("timestamp", "")
        last_ts  = self._rows[-1].get("timestamp", "")
        self.s_range.set_value(f"{first_ts[:16]}")
        self.s_range._unit_lbl.setText(f"to {last_ts[:16]}")

        # Duration
        try:
            fmt = "%Y-%m-%d %H:%M:%S"
            t0 = datetime.strptime(first_ts, fmt)
            t1 = datetime.strptime(last_ts, fmt)
            delta = t1 - t0
            total_s = int(delta.total_seconds())
            hours = total_s // 3600
            mins  = (total_s % 3600) // 60
            secs  = total_s % 60
            self.s_duration.set_value(
                f"{hours}h {mins:02d}m {secs:02d}s"
            )
        except (ValueError, TypeError):
            self.s_duration.set_value("\u2014")

        # Dose
        dose = self._float_col("dose_usv")
        if dose:
            self.s_dose_avg.set_value(f"{sum(dose)/len(dose):.4f}")
            mx = max(dose)
            self.s_dose_max.set_value(f"{mx:.4f}", dose_colour(mx))
        else:
            self.s_dose_avg.set_value("\u2014")
            self.s_dose_max.set_value("\u2014")

        # Temp
        temp = self._float_col("temperature")
        if temp:
            self.s_temp_avg.set_value(f"{sum(temp)/len(temp):.1f}")
        else:
            self.s_temp_avg.set_value("\u2014")

        # Humidity
        hum = self._float_col("humidity")
        if hum:
            self.s_hum_avg.set_value(f"{sum(hum)/len(hum):.1f}")
        else:
            self.s_hum_avg.set_value("\u2014")

        # CPM
        cpm = self._float_col("cpm")
        if cpm:
            self.s_cpm_avg.set_value(f"{sum(cpm)/len(cpm):.0f}")
        else:
            self.s_cpm_avg.set_value("\u2014")

    # -- Charts ---------------------------------------------------------------
    def _populate_charts(self):
        dose = self._float_col("dose_usv")
        cpm  = self._float_col("cpm")
        self.hc_dose.set_data([
            ("\u00b5Sv/h", "#f44336", dose),
        ])
        # CPM on a separate axis would be ideal, but for simplicity
        # we plot dose only (CPM scale is very different)

        temp = self._float_col("temperature")
        hum  = self._float_col("humidity")
        self.hc_env.set_data([
            ("Temp \u00b0C",  "#ef5350", temp),
            ("Humidity %", "#42a5f5", hum),
        ])

        iaq = self._float_col("iaq")
        co2 = self._float_col("co2_ppm")
        self.hc_air.set_data([
            ("IAQ",        "#ab47bc", iaq),
            ("CO\u2082 ppm", "#26a69a", co2),
        ])

        pm01 = self._float_col("pm01")
        pm25 = self._float_col("pm25")
        pm10 = self._float_col("pm10")
        self.hc_pm.set_data([
            ("PM1.0", "#aed581", pm01),
            ("PM2.5", "#ffca28", pm25),
            ("PM10",  "#ef5350", pm10),
        ])


# =============================================================================
#  Settings dialog  (File -> Settings)
# =============================================================================
class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connection Settings")
        self.setFixedSize(480, 420)
        self.s = QSettings(ORG_NAME, APP_NAME)

        lo   = QVBoxLayout(self)
        form = QFormLayout()

        # --- IP address list -------------------------------------------------
        ip_group = QGroupBox("ESP32 IP Addresses")
        ip_lo = QVBoxLayout(ip_group)
        self.ip_list = QListWidget()
        self.ip_list.setMaximumHeight(100)
        saved_ips = self.s.value("ip_list", [])
        if isinstance(saved_ips, str):
            saved_ips = [saved_ips] if saved_ips else []
        if not saved_ips:
            saved_ips = [self.s.value("ip", "192.168.1.100")]
        for ip in saved_ips:
            if ip:
                self.ip_list.addItem(ip)
        ip_lo.addWidget(self.ip_list)

        ip_row = QHBoxLayout()
        self.ip_input = QLineEdit()
        self.ip_input.setPlaceholderText("e.g. 192.168.1.100")
        ip_row.addWidget(self.ip_input, 1)
        add_btn = QPushButton("+ Add")
        add_btn.clicked.connect(self._add_ip)
        ip_row.addWidget(add_btn)
        rm_btn = QPushButton("\u2212 Remove")
        rm_btn.clicked.connect(self._remove_ip)
        ip_row.addWidget(rm_btn)
        ip_lo.addLayout(ip_row)
        lo.addWidget(ip_group)

        self.poll_cb = QComboBox()
        for label, val in POLL_OPTIONS:
            self.poll_cb.addItem(label, val)
        saved = int(self.s.value("poll", 1))
        idx = next(
            (i for i, (_, v) in enumerate(POLL_OPTIONS) if v == saved), 0
        )
        self.poll_cb.setCurrentIndex(idx)
        form.addRow("Poll Interval:", self.poll_cb)

        self.timeout_sb = QSpinBox()
        self.timeout_sb.setRange(1, 30)
        self.timeout_sb.setValue(int(self.s.value("timeout", 4)))
        self.timeout_sb.setSuffix(" sec")
        form.addRow("Connection Timeout:", self.timeout_sb)

        self.auto_cb = QCheckBox("Connect automatically on startup")
        self.auto_cb.setChecked(self.s.value("auto_connect") == "true")
        form.addRow(self.auto_cb)

        lo.addLayout(form)
        lo.addSpacing(10)

        # Test connection
        row = QHBoxLayout()
        self.test_btn = QPushButton("Test Connection")
        self.test_btn.clicked.connect(self._test)
        self.test_lbl = QLabel("")
        row.addWidget(self.test_btn)
        row.addWidget(self.test_lbl, 1)
        lo.addLayout(row)
        lo.addSpacing(10)

        # Save / Cancel
        btns = QHBoxLayout()
        btns.addStretch()
        save_btn = QPushButton("Save && Close")
        save_btn.clicked.connect(self._save)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(save_btn)
        btns.addWidget(cancel_btn)
        lo.addLayout(btns)

    def _add_ip(self):
        ip = self.ip_input.text().strip()
        if not ip:
            return
        # Avoid duplicates
        existing = [self.ip_list.item(i).text()
                    for i in range(self.ip_list.count())]
        if ip not in existing:
            self.ip_list.addItem(ip)
        self.ip_input.clear()

    def _remove_ip(self):
        row = self.ip_list.currentRow()
        if row >= 0:
            self.ip_list.takeItem(row)

    def _test(self):
        sel = self.ip_list.currentItem()
        ip = sel.text() if sel else self.ip_input.text().strip()
        if not ip:
            self.test_lbl.setText("Select or enter an IP first.")
            self.test_lbl.setStyleSheet("color:red;")
            return
        self.test_btn.setEnabled(False)
        self.test_lbl.setText("Testing\u2026")
        self.test_lbl.setStyleSheet("color:gray;")
        QApplication.processEvents()
        try:
            r = requests.get(
                f"http://{ip}/json", timeout=self.timeout_sb.value()
            )
            r.raise_for_status()
            d    = r.json()
            name = d.get("stationName", "Unknown")
            fw   = d.get("firmwareVersion", "?")
            self.test_lbl.setText(f"\u2713 Connected \u2014 {name} ({fw})")
            self.test_lbl.setStyleSheet("color:green;")
        except Exception as e:
            self.test_lbl.setText(f"\u2717 {e}")
            self.test_lbl.setStyleSheet("color:red;")
        self.test_btn.setEnabled(True)

    def _save(self):
        ips = [self.ip_list.item(i).text()
               for i in range(self.ip_list.count())]
        self.s.setValue("ip_list", ips)
        if ips:
            self.s.setValue("ip", ips[0])
        self.s.setValue("poll",         self.poll_cb.currentData())
        self.s.setValue("timeout",      self.timeout_sb.value())
        self.s.setValue(
            "auto_connect",
            "true" if self.auto_cb.isChecked() else "false",
        )
        self.accept()


# =============================================================================
#  CSV logger
# =============================================================================
class AutoCsvLogger:
    """Automatically logs to daily-rotating CSV files in a fixed folder."""

    def __init__(self):
        self._file   = None
        self._writer = None
        self._current_date = None
        self.log_dir = os.path.join(
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DocumentsLocation
            ),
            "EnvironmentalLogger",
        )
        os.makedirs(self.log_dir, exist_ok=True)

    @property
    def current_path(self):
        if self._current_date:
            return os.path.join(
                self.log_dir, f"env_log_{self._current_date}.csv"
            )
        return None

    def _ensure_file(self):
        today = datetime.now().strftime("%Y-%m-%d")
        if today == self._current_date and self._file:
            return
        # Close previous day's file
        self.close()
        self._current_date = today
        path = os.path.join(self.log_dir, f"env_log_{today}.csv")
        is_new = not os.path.exists(path)
        self._file = open(path, "a", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        if is_new:
            self._writer.writerow(CSV_COLUMNS)
            self._file.flush()

    def write(self, d):
        self._ensure_file()
        self._writer.writerow([
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            d.get("unixTime", ""),
            d.get("totalcpm", ""),  d.get("cpm1", ""),  d.get("cpm2", ""),
            f'{d.get("outputSieverts", 0):.6f}',
            d.get("tube1", ""),     d.get("tube2", ""),
            f'{d.get("tubeVoltage", 0):.1f}',
            f'{d.get("temperature", 0):.2f}',
            f'{d.get("pressure", 0):.2f}',
            f'{d.get("humidity", 0):.2f}',
            f'{d.get("iaq", 0):.1f}', d.get("iaqAccuracy", ""),
            f'{d.get("co2", 0):.1f}',
            f'{d.get("voc", 0):.1f}',
            f'{d.get("hcho", 0):.4f}',
            d.get("pm01", ""),  d.get("pm25", ""),  d.get("pm10", ""),
            d.get("luminosity", ""),
            d.get("freeHeapBytes", ""),
            f'{d.get("cpuLoadCore0Pct", 0):.1f}',
            f'{d.get("cpuLoadCore1Pct", 0):.1f}',
            d.get("wifiRssiDbm", ""),
        ])
        self._file.flush()

    def close(self):
        if self._file:
            self._file.close()
        self._file = self._writer = None

    def list_files(self):
        """Return list of log filenames (newest first)."""
        if not os.path.isdir(self.log_dir):
            return []
        return sorted(
            [f for f in os.listdir(self.log_dir)
             if f.startswith("env_log_") and f.endswith(".csv")],
            reverse=True,
        )


# =============================================================================
#  Stylesheet
# =============================================================================
STYLESHEET = """
QMainWindow, QDialog { background: #f5f6f8; }
QMenuBar { background: #e8ebef; }
QMenuBar::item:selected { background: #58a6ff; color: white; }
QMenu { background: #fff; border: 1px solid #d0d4da; }
QMenu::item:selected { background: #58a6ff; color: white; }
QToolBar { background: #e8ebef; border-bottom: 1px solid #d0d4da;
           spacing: 6px; padding: 4px; }
QStatusBar { background: #e8ebef; font-size: 12px; }

QGroupBox { font-weight: bold; border: 1px solid #d0d4da;
            border-radius: 8px; margin-top: 12px; padding-top: 16px;
            background: white; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; color: #1a73e8; }

#metricCard { background: white; border: 1px solid #e0e3e8;
              border-radius: 8px; }
#cardTitle    { font-size: 10px; color: #6b7280; text-transform: uppercase;
                letter-spacing: 0.5px; }
#cardValue    { font-size: 20px; font-weight: 700; color: #1f2937; }
#cardValueBig { font-size: 32px; font-weight: 800; color: #1f2937; }
#cardUnit     { font-size: 10px; color: #6b7280; }
#gaugeBg      { background: #e5e7eb; border-radius: 2px; }
#gaugeFill    { background: #58a6ff; border-radius: 2px; }

QPushButton          { background: #58a6ff; color: white; border: none;
                       border-radius: 6px; padding: 6px 14px;
                       font-weight: 600; }
QPushButton:hover    { background: #3d8bfd; }
QPushButton:pressed  { background: #2563eb; }
QPushButton:disabled { background: #c0c8d4; }
#stopBtn             { background: #ef4444; }
#stopBtn:hover       { background: #dc2626; }
#logBtn              { background: #10b981; }
#logBtn:hover        { background: #059669; }
#logBtnActive        { background: #ef4444; }
#logBtnActive:hover  { background: #dc2626; }

QLineEdit, QComboBox, QSpinBox {
    border: 1px solid #d0d4da; border-radius: 6px;
    padding: 6px 10px; background: white; }
QLineEdit:focus, QComboBox:focus { border-color: #58a6ff; }

QTabWidget::pane { border: 1px solid #d0d4da; border-radius: 6px;
                   background: #f5f6f8; }
QTabBar::tab { background: #e8ebef; padding: 8px 18px;
               border-top-left-radius: 6px; border-top-right-radius: 6px;
               margin-right: 2px; }
QTabBar::tab:selected { background: #58a6ff; color: white; }
QScrollArea { border: none; }
"""


# =============================================================================
#  Main window
# =============================================================================
class MainWindow(QMainWindow):

    # -- init -----------------------------------------------------------------
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}  v{APP_VERSION}")
        self.setMinimumSize(960, 700)
        self.resize(1120, 800)

        self.settings    = QSettings(ORG_NAME, APP_NAME)
        self.auto_logger = AutoCsvLogger()
        self.connected   = False
        self._poller    = None

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._do_poll)

        # Restore saved window geometry
        geo = self.settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)

        self._build_menu()
        self._build_toolbar()
        self._build_central()
        self._build_statusbar()

        # Auto-connect on startup if enabled
        if self.settings.value("auto_connect") == "true":
            QTimer.singleShot(500, self._connect)

    # -- Menu -----------------------------------------------------------------
    def _build_menu(self):
        mb     = self.menuBar()
        file_m = mb.addMenu("&File")

        act = QAction("\u2699  &Settings\u2026", self, shortcut="Ctrl+,")
        act.triggered.connect(self._open_settings)
        file_m.addAction(act)
        file_m.addSeparator()

        log_folder_act = QAction(
            "\U0001f4c1  Open &Log Folder", self, shortcut="Ctrl+L"
        )
        log_folder_act.triggered.connect(self._open_log_folder)
        file_m.addAction(log_folder_act)
        file_m.addSeparator()

        open_hist_act = QAction(
            "\U0001f4c2  Open &History CSV\u2026", self, shortcut="Ctrl+H"
        )
        open_hist_act.triggered.connect(self._open_history_file)
        file_m.addAction(open_hist_act)
        file_m.addSeparator()

        file_m.addAction(
            QAction("Exit", self, shortcut="Alt+F4", triggered=self.close)
        )

        help_m = mb.addMenu("&Help")
        help_m.addAction(
            QAction("About\u2026", self, triggered=self._show_about)
        )

    # -- Toolbar --------------------------------------------------------------
    def _build_toolbar(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setIconSize(QSize(16, 16))
        self.addToolBar(tb)

        tb.addWidget(QLabel("  IP: "))
        self.tb_ip = QComboBox()
        self.tb_ip.setEditable(True)
        self.tb_ip.setFixedWidth(180)
        self.tb_ip.lineEdit().setPlaceholderText("ESP32 IP address")
        self.tb_ip.lineEdit().returnPressed.connect(self._connect)
        self._load_ip_combo()
        tb.addWidget(self.tb_ip)
        tb.addSeparator()

        self.conn_btn = QPushButton("\u25b6  Connect")
        self.conn_btn.clicked.connect(self._toggle_connection)
        tb.addWidget(self.conn_btn)

        self.logs_btn = QPushButton("\U0001f4c1  Open Logs")
        self.logs_btn.clicked.connect(self._open_log_folder)
        tb.addWidget(self.logs_btn)

        tb.addSeparator()
        tb.addWidget(QLabel("  Poll: "))
        self.tb_poll = QComboBox()
        for label, val in POLL_OPTIONS:
            self.tb_poll.addItem(label, val)
        saved = int(self.settings.value("poll", 1))
        idx = next(
            (i for i, (_, v) in enumerate(POLL_OPTIONS) if v == saved), 0
        )
        self.tb_poll.setCurrentIndex(idx)
        self.tb_poll.currentIndexChanged.connect(self._poll_changed)
        tb.addWidget(self.tb_poll)

    # -- Central widget -------------------------------------------------------
    def _build_central(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 4)

        tabs = QTabWidget()
        root.addWidget(tabs)

        # ===== DASHBOARD TAB =================================================
        dash_scroll = QScrollArea()
        dash_scroll.setWidgetResizable(True)
        dash_inner = QWidget()
        dlo = QVBoxLayout(dash_inner)

        # -- Radiation --------------------------------------------------------
        g  = QGroupBox("\u2622  Radiation")
        gl = QGridLayout(g)
        self.c_dose = MetricCard("Dose Rate", "\u00b5Sv/h", big=True)
        self.c_cpm  = MetricCard("CPM (combined)", "counts/min", big=True)
        self.c_t1   = MetricCard("Tube 1 CPS", "counts/s")
        self.c_t2   = MetricCard("Tube 2 CPS", "counts/s")
        self.c_cpm1 = MetricCard("Tube 1 CPM", "counts/min")
        self.c_cpm2 = MetricCard("Tube 2 CPM", "counts/min")
        self.c_hv   = MetricCard("Tube HV", "V")
        self.c_hvdr = MetricCard("HV Drive", "% est.")
        gl.addWidget(self.c_dose, 0, 0, 1, 2)
        gl.addWidget(self.c_cpm,  0, 2, 1, 2)
        gl.addWidget(self.c_t1,   1, 0)
        gl.addWidget(self.c_t2,   1, 1)
        gl.addWidget(self.c_cpm1, 1, 2)
        gl.addWidget(self.c_cpm2, 1, 3)
        gl.addWidget(self.c_hv,   2, 0, 1, 2)
        gl.addWidget(self.c_hvdr, 2, 2, 1, 2)
        dlo.addWidget(g)

        # -- Air Quality ------------------------------------------------------
        g  = QGroupBox("\U0001f33f  Air Quality")
        gl = QGridLayout(g)
        self.c_iaq  = MetricCard("IAQ", "/ 500")
        self.c_co2  = MetricCard("CO\u2082", "ppm")
        self.c_voc  = MetricCard("VOC", "k\u03a9")
        self.c_hcho = MetricCard("HCHO", "ppm")
        self.c_pm01 = MetricCard("PM 1.0", "\u00b5g/m\u00b3")
        self.c_pm25 = MetricCard("PM 2.5", "\u00b5g/m\u00b3")
        self.c_pm10 = MetricCard("PM 10", "\u00b5g/m\u00b3")
        for i, c in enumerate([
            self.c_iaq, self.c_co2, self.c_voc, self.c_hcho,
            self.c_pm01, self.c_pm25, self.c_pm10,
        ]):
            gl.addWidget(c, i // 4, i % 4)
        dlo.addWidget(g)

        # -- Environment ------------------------------------------------------
        g  = QGroupBox("\U0001f321  Environment")
        gl = QGridLayout(g)
        self.c_temp = MetricCard("Temperature", "\u00b0C")
        self.c_pres = MetricCard("Pressure", "hPa")
        self.c_hum  = MetricCard("Humidity", "% RH")
        self.c_lux  = MetricCard("Luminosity", "lux")
        gl.addWidget(self.c_temp, 0, 0)
        gl.addWidget(self.c_pres, 0, 1)
        gl.addWidget(self.c_hum,  0, 2)
        gl.addWidget(self.c_lux,  0, 3)
        dlo.addWidget(g)

        # -- Resources --------------------------------------------------------
        g  = QGroupBox("\u2699  Device Resources")
        gl = QGridLayout(g)
        self.c_cpu0 = MetricCard("CPU Core 0", "% busy")
        self.c_cpu1 = MetricCard("CPU Core 1", "% busy")
        self.c_heap = MetricCard("Free Heap", "kB")
        self.c_wifi = MetricCard("WiFi", "dBm")
        self.c_up   = MetricCard("Uptime", "")
        self.c_cyc  = MetricCard("Cycle", "/ 60")
        for i, c in enumerate([
            self.c_cpu0, self.c_cpu1, self.c_heap,
            self.c_wifi, self.c_up, self.c_cyc,
        ]):
            gl.addWidget(c, i // 4, i % 4)
        dlo.addWidget(g)
        dlo.addStretch()

        dash_scroll.setWidget(dash_inner)
        tabs.addTab(dash_scroll, "Dashboard")

        # ===== CHARTS TAB ====================================================
        chart_scroll = QScrollArea()
        chart_scroll.setWidgetResizable(True)
        chart_inner = QWidget()
        clo = QVBoxLayout(chart_inner)

        self.ch_dose = LiveChart(
            "Dose \u00b5Sv/h", [("\u00b5Sv/h", "#f44336")]
        )
        self.ch_cpm = LiveChart(
            "CPM",
            [("Combined", "#ff9800"), ("Tube 1", "#ce93d8"),
             ("Tube 2", "#80cbc4")],
        )
        self.ch_th = LiveChart(
            "Temp / Humidity / Pressure\u00f710",
            [("Temp \u00b0C", "#ef5350"), ("Humidity %", "#42a5f5"),
             ("Pressure\u00f710", "#26c6da")],
        )
        self.ch_iaq = LiveChart(
            "IAQ & CO\u2082\u00f710",
            [("IAQ", "#ab47bc"), ("CO\u2082\u00f710", "#26a69a")],
        )
        self.ch_pm = LiveChart(
            "Particulate Matter \u00b5g/m\u00b3",
            [("PM1.0", "#aed581"), ("PM2.5", "#ffca28"),
             ("PM10", "#ef5350")],
        )

        for ch in [self.ch_dose, self.ch_cpm, self.ch_th,
                    self.ch_iaq, self.ch_pm]:
            clo.addWidget(ch)
        clo.addStretch()

        chart_scroll.setWidget(chart_inner)
        tabs.addTab(chart_scroll, "Live Charts")

        # ===== HISTORY TAB ====================================================
        self.history_tab = HistoryTab(log_dir=self.auto_logger.log_dir)
        tabs.addTab(self.history_tab, "History")

        # -- Footer -----------------------------------------------------------
        year_now = datetime.now().year
        year_str = "2026" if year_now == 2026 else f"2026-{year_now}"
        footer = QLabel(
            f'<span style="color:#6b7280; font-size:11px;">'
            f'\u00a9 {year_str} by '
            f'<a href="https://www.don-zalmrol.be" '
            f'style="color:#58a6ff;">Don Zalmrol</a> | '
            f'<a href="https://github.com/DonZalmrol/Environmental-Logger-App" '
            f'style="color:#58a6ff;">GitHub</a></span>'
        )
        footer.setOpenExternalLinks(True)
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setContentsMargins(0, 2, 0, 2)
        root.addWidget(footer)

    # -- Status bar -----------------------------------------------------------
    def _build_statusbar(self):
        sb = self.statusBar()
        self.st_conn = QLabel("\u26aa Disconnected")
        self.st_log  = QLabel("")
        self.st_last = QLabel("")
        sb.addWidget(self.st_conn)
        sb.addPermanentWidget(self.st_log)
        sb.addPermanentWidget(self.st_last)

    # -- Connection -----------------------------------------------------------
    def _load_ip_combo(self):
        """Populate the toolbar IP combo from saved settings."""
        self.tb_ip.blockSignals(True)
        current = self.tb_ip.currentText()
        self.tb_ip.clear()
        ips = self.settings.value("ip_list", [])
        if isinstance(ips, str):
            ips = [ips] if ips else []
        if not ips:
            default = self.settings.value("ip", "192.168.1.100")
            if default:
                ips = [default]
        for ip in ips:
            if ip:
                self.tb_ip.addItem(ip)
        # Restore previous selection or select the active IP
        active = self.settings.value("ip", "")
        idx = self.tb_ip.findText(current or active)
        if idx >= 0:
            self.tb_ip.setCurrentIndex(idx)
        self.tb_ip.blockSignals(False)

    def _toggle_connection(self):
        if self.connected:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        ip = self.tb_ip.currentText().strip()
        if not ip:
            self.st_conn.setText("\u26aa Enter an IP address")
            return
        self.settings.setValue("ip", ip)
        # Save IP to list if new
        ips = self.settings.value("ip_list", [])
        if isinstance(ips, str):
            ips = [ips] if ips else []
        if ip not in ips:
            ips.append(ip)
            self.settings.setValue("ip_list", ips)
            self._load_ip_combo()
        self.connected = True
        self.conn_btn.setText("\u23f9  Disconnect")
        self.conn_btn.setObjectName("stopBtn")
        self.conn_btn.style().unpolish(self.conn_btn)
        self.conn_btn.style().polish(self.conn_btn)
        self.st_conn.setText("\U0001f7e1 Connecting\u2026")
        ms = self.tb_poll.currentData() * 1000
        self.poll_timer.start(ms)
        self._do_poll()

    def _disconnect(self):
        self.poll_timer.stop()
        if self._poller is not None and self._poller.isRunning():
            self._poller.wait()
        self.connected = False
        self.conn_btn.setText("\u25b6  Connect")
        self.conn_btn.setObjectName("")
        self.conn_btn.style().unpolish(self.conn_btn)
        self.conn_btn.style().polish(self.conn_btn)
        self.st_conn.setText("\u26aa Disconnected")
        self.st_log.setText("")

    def _poll_changed(self):
        self.settings.setValue("poll", self.tb_poll.currentData())
        if self.connected:
            self.poll_timer.start(self.tb_poll.currentData() * 1000)

    def _do_poll(self):
        if self._poller is not None and self._poller.isRunning():
            return  # previous poll still in progress
        ip      = self.tb_ip.currentText().strip()
        timeout = int(self.settings.value("timeout", 4))
        p = Poller(ip, timeout)
        p.data_ready.connect(self._on_data)
        p.error.connect(self._on_error)
        p.finished.connect(self._on_poll_finished)
        self._poller = p
        p.start()

    def _on_poll_finished(self):
        if self._poller is not None:
            self._poller.deleteLater()
            self._poller = None

    def _on_data(self, d):
        self.st_conn.setText("\U0001f7e2 Connected")
        self.st_last.setText(
            f"Last: {datetime.now().strftime('%H:%M:%S')}"
        )
        self._update_cards(d)
        self._update_charts(d)
        self.auto_logger.write(d)
        self.st_log.setText(
            f"\U0001f4dd \u2192 {os.path.basename(self.auto_logger.current_path or '')}"
        )

    def _on_error(self, msg):
        self.st_conn.setText(f"\U0001f534 {msg[:80]}")

    # -- Update cards ---------------------------------------------------------
    def _update_cards(self, d):
        usv = d.get("outputSieverts", 0)
        cpm = d.get("totalcpm", 0)
        fs  = d.get("cpmGaugeFullScale", 600)
        dc  = dose_colour(usv)
        self.c_dose.set_value(f"{usv:.4f}", dc)
        self.c_dose.set_gauge(cpm * 100 / fs if fs else 0, dc)
        self.c_cpm.set_value(str(round(cpm)))
        self.c_t1.set_value(str(round(d.get("tube1", 0))))
        self.c_t2.set_value(str(round(d.get("tube2", 0))))
        self.c_cpm1.set_value(str(round(d.get("cpm1", 0))))
        self.c_cpm2.set_value(str(round(d.get("cpm2", 0))))

        hv = d.get("tubeVoltage", 0)
        hc = "#4caf50" if 380 <= hv <= 440 else "#ff9800"
        self.c_hv.set_value(f"{hv:.1f}", hc)
        self.c_hv.set_gauge(hv * 100 / 500, hc)
        hvdr = d.get(
            "estimatedHvDrivePct",
            max(0, min(100, (hv - 350) * 100 / 125)),
        )
        self.c_hvdr.set_value(f"{hvdr:.1f}")

        iaq   = d.get("iaq", 0)
        acc   = d.get("iaqAccuracy", 0)
        acc_s = IAQ_LABELS[acc] if 0 <= acc <= 3 else "?"
        ic    = iaq_colour(iaq)
        self.c_iaq.set_title(f"IAQ \u2014 {acc_s}")
        self.c_iaq.set_value(f"{iaq:.1f}", ic)
        self.c_iaq.set_gauge(iaq * 100 / 500, ic)

        co2 = d.get("co2", 0)
        self.c_co2.set_value(f"{co2:.0f}")
        self.c_co2.set_gauge(max(0, (co2 - 400) * 100 / 4600), "#ff9800")
        self.c_voc.set_value(f"{d.get('voc', 0) / 1000:.1f}")
        self.c_hcho.set_value(f"{d.get('hcho', 0):.3f}")
        self.c_pm01.set_value(str(round(d.get("pm01", 0))))
        self.c_pm25.set_value(str(round(d.get("pm25", 0))))
        self.c_pm10.set_value(str(round(d.get("pm10", 0))))

        self.c_temp.set_value(f"{d.get('temperature', 0):.1f}")
        self.c_pres.set_value(f"{d.get('pressure', 0):.1f}")
        hum = d.get("humidity", 0)
        self.c_hum.set_value(f"{hum:.1f}")
        self.c_hum.set_gauge(hum, "#64b5f6")
        self.c_lux.set_value(str(round(d.get("luminosity", 0))))

        fh = d.get("freeHeapBytes", 0)
        self.c_heap.set_value(f"{fh / 1024:.1f}")
        self.c_cpu0.set_value(f"{d.get('cpuLoadCore0Pct', 0):.1f}")
        self.c_cpu1.set_value(f"{d.get('cpuLoadCore1Pct', 0):.1f}")
        self.c_wifi.set_value(
            str(d.get("wifiRssiDbm", "\u2014"))
            if d.get("wifiConnected") else "off"
        )
        up = d.get("uptimeSeconds", 0)
        dd = up // 86400
        hh = up % 86400 // 3600
        mm = up % 3600 // 60
        self.c_up.set_value(f"{dd}d {hh:02d}:{mm:02d}")
        self.c_cyc.set_value(str(d.get("cycle", 0)))

    # -- Update charts --------------------------------------------------------
    def _update_charts(self, d):
        self.ch_dose.append([d.get("outputSieverts", 0)])
        self.ch_cpm.append([
            d.get("totalcpm", 0), d.get("cpm1", 0), d.get("cpm2", 0),
        ])
        self.ch_th.append([
            d.get("temperature", 0),
            d.get("humidity", 0),
            d.get("pressure", 0) / 10,
        ])
        self.ch_iaq.append([d.get("iaq", 0), d.get("co2", 0) / 10])
        self.ch_pm.append([
            d.get("pm01", 0), d.get("pm25", 0), d.get("pm10", 0),
        ])

    # -- Log folder -----------------------------------------------------------
    def _open_log_folder(self):
        os.startfile(self.auto_logger.log_dir)

    # -- History --------------------------------------------------------------
    def _open_history_file(self):
        docs = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "Open CSV Log", docs,
            "CSV Files (*.csv);;All Files (*)",
        )
        if path:
            self.history_tab.load_file(path)
            # Switch to the History tab
            central = self.centralWidget()
            tabs = central.findChild(QTabWidget)
            if tabs:
                tabs.setCurrentWidget(self.history_tab)

    # -- Dialogs --------------------------------------------------------------
    def _open_settings(self):
        dlg = SettingsDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._load_ip_combo()
            poll = int(self.settings.value("poll", 1))
            vals = [v for _, v in POLL_OPTIONS]
            self.tb_poll.setCurrentIndex(
                vals.index(poll) if poll in vals else 0
            )

    def _show_about(self):
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<h2>\u2622 {APP_NAME}</h2>"
            f"<p>Version {APP_VERSION}</p>"
            f"<p>Desktop companion for the ESP32 Environmental Stationary "
            f"Logger by Don Zalmrol.</p>"
            f"<p>Connects over WiFi to the device\u2019s <code>/json</code> "
            f"endpoint and displays live data with optional CSV logging.</p>"
            f'<p><a href="https://github.com/DonZalmrol/'
            f'Environmental-Logger-with-ESP32">Hardware GitHub</a> | '
            f'<a href="https://github.com/DonZalmrol/'
            f'Environmental-Logger-App">App GitHub</a></p>',
        )

    # -- Close ----------------------------------------------------------------
    def closeEvent(self, event):
        self.settings.setValue("geometry", self.saveGeometry())
        self.poll_timer.stop()
        if self._poller is not None and self._poller.isRunning():
            self._poller.wait()
        self.auto_logger.close()
        event.accept()


# =============================================================================
#  App icon (generated in memory - no .ico file needed at runtime)
# =============================================================================
def make_app_icon():
    pm = QPixmap(64, 64)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#ffc107"))
    p.drawEllipse(2, 2, 60, 60)
    p.setPen(QColor("#1f2937"))
    p.setFont(QFont("Segoe UI", 36, QFont.Weight.Bold))
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "\u2622")
    p.end()
    return QIcon(pm)


# =============================================================================
#  Entry point
# =============================================================================
def main():
    # Set AppUserModelID so Windows taskbar/pin uses our icon, not Python's
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            f"{ORG_NAME}.{APP_NAME}.{APP_VERSION}"
        )

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)

    # Use .ico file if present (better taskbar/pin support), else generated icon
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
    if os.path.isfile(icon_path):
        app.setWindowIcon(QIcon(icon_path))
    else:
        app.setWindowIcon(make_app_icon())

    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
