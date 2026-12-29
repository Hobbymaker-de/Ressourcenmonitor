"""
desktop_monitor.py – Live-Anzeige der PC-Auslastung auf dem Windows-11-Desktop
================================================================================

Was macht das Programm?
    Es zeigt ein kleines, randloses Panel in einer Bildschirmecke an. Das Panel
    liegt immer HINTER allen anderen Fenstern und wirkt dadurch wie ein Teil
    des Desktop-Hintergrunds.

    Angezeigt werden:
      • CPU gesamt (Balken + Verlaufsgraph der letzten 60 s) und je Kern,
        dazu die CPU-Temperatur (sofern eine Quelle verfügbar ist)
      • Arbeitsspeicher (RAM)
      • Belegung jedes festen Laufwerks (C:, D:, …)
      • Datenträger-I/O (Lesen/Schreiben pro Sekunde)
      • GPU: Auslastung, Grafikspeicher (VRAM), bei NVIDIA auch Temperatur + Leistung
      • WireView Pro II (falls angeschlossen): Leistung, Strom je Ader, Temperaturen
      • Netzwerk (Download/Upload pro Sekunde)
      • Laufzeit seit dem letzten Start

Ablauf (Prozess-Sicht):
    1. Start  -> DPI-Awareness setzen, Fenster bauen, Fenster nach hinten legen
    2. Schleife (alle UPDATE_MS Millisekunden):
         a) Collector.sample()   -> Messwerte von psutil holen, Raten berechnen
         b) Panel.draw(werte)    -> Canvas komplett neu zeichnen
         c) Fenster wieder ganz nach hinten schieben
    3. Rechtsklick -> Menü "Beenden"

Bedienung:
    • Linke Maustaste gedrückt halten und ziehen -> Panel verschieben
    • Rechtsklick                               -> Menü (Beenden)

Voraussetzungen:
    • Python 3.8+  (https://www.python.org, beim Installieren "Add to PATH" anhaken)
    • psutil:      pip install psutil
    • pyserial:    pip install pyserial   (nur für den WireView, sonst entbehrlich)

Starten:
    pythonw desktop_monitor.py              (ohne Konsolenfenster)
    python  desktop_monitor.py --autostart  (legt einen Autostart-Eintrag an)
"""

import base64
import ctypes
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import deque
from contextlib import contextmanager

try:
    import psutil
except ImportError:
    print("Das Paket 'psutil' fehlt. Bitte installieren mit:  pip install psutil")
    sys.exit(1)

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None       # ohne pyserial gibt es nur keine WireView-Anzeige


# =============================================================================
# KONFIGURATION – hier kannst du alles nach Geschmack anpassen
# =============================================================================
CONFIG = {
    "corner": "top-right",      # top-left | top-right | bottom-left | bottom-right
    "margin_x": 30,             # Abstand zum Bildschirmrand (Pixel)
    "margin_y": 30,
    "width": 340,               # Breite des Panels (Pixel)
    "update_ms": 1000,          # Aktualisierungsintervall in Millisekunden
    "history_len": 60,          # Anzahl Werte im CPU-Verlaufsgraph
    "alpha": 0.82,              # Deckkraft des Panels: 0.0 = unsichtbar, 1.0 = voll

    # GPU-Anzeige
    #   "auto"    -> nvidia-smi, falls vorhanden, sonst Windows-Leistungsindikatoren
    #   "nvidia"  -> nur nvidia-smi
    #   "windows" -> nur Windows-Leistungsindikatoren (AMD, Intel, NVIDIA)
    #   "off"     -> keine GPU-Anzeige
    "gpu_backend": "auto",
    "gpu_interval_s": 2,        # GPU-Abfrage seltener als 1 s spart Rechenzeit

    # CPU-Temperatur (Windows: LibreHardwareMonitor/OpenHardwareMonitor oder ACPI)
    "cpu_temp": True,           # False -> keine Temperaturanzeige
    "cpu_temp_interval_s": 2,
    "temp_warn_at": 70,         # ab hier gelb (°C)
    "temp_crit_at": 85,         # ab hier rot (°C)

    # WireView Pro II (Messadapter am Stromstecker der Grafikkarte)
    #   "auto" -> automatisch suchen; ohne Gerät wird nichts angezeigt
    #   "COM3" -> fester Anschluss
    #   "off"  -> keine WireView-Anzeige
    "wireview": "auto",
    "wireview_interval_s": 1,
    "wireview_pin_warn_a": 8.5,  # Strom je Ader: ab hier gelb (A)
    "wireview_pin_crit_a": 9.5,  # ab hier rot (A), Nennstrom je Kontakt bei 12V-2x6

    # Farben
    "bg": "#12161c",            # Hintergrund
    "fg": "#e6e6e6",            # normaler Text
    "fg_dim": "#8a94a3",        # Beschriftungen
    "bar_bg": "#2a313b",        # leerer Teil eines Balkens
    "ok": "#4cc38a",            # Auslastung niedrig
    "warn": "#f0b429",          # Auslastung mittel
    "crit": "#ef5350",          # Auslastung hoch
    "accent": "#5aa9e6",        # Netzwerk / Graph

    # Schwellen für die Farbumschaltung (in Prozent)
    "warn_at": 60,
    "crit_at": 85,

    # Schriften
    "font_title": ("Segoe UI Semibold", 11),
    "font_label": ("Segoe UI", 9),
    "font_value": ("Consolas", 9),
}


# =============================================================================
# HILFSFUNKTIONEN
# =============================================================================
def fmt_bytes(n: float, suffix: str = "") -> str:
    """Wandelt eine Byte-Zahl in eine lesbare Einheit um (z. B. 1536 -> '1.5 KB')."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:5.1f} {unit}{suffix}"
        n /= 1024
    return f"{n:5.1f} PB{suffix}"


def fmt_uptime(seconds: float) -> str:
    """Sekunden -> 'Xd HH:MM'."""
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    return f"{days}d {hours:02d}:{minutes:02d}" if days else f"{hours:02d}:{minutes:02d} h"


def level_color(percent: float) -> str:
    """Wählt grün / gelb / rot passend zur Auslastung."""
    if percent >= CONFIG["crit_at"]:
        return CONFIG["crit"]
    if percent >= CONFIG["warn_at"]:
        return CONFIG["warn"]
    return CONFIG["ok"]


# =============================================================================
# WINDOWS-SPEZIFISCHES (über ctypes, keine Zusatzpakete nötig)
# =============================================================================
IS_WINDOWS = sys.platform == "win32"

# Konstanten aus der Win32-API
HWND_BOTTOM = 1                 # "ganz nach hinten" in der Fensterreihenfolge
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080   # nicht in Alt+Tab / Taskleiste
WS_EX_NOACTIVATE = 0x08000000   # bekommt beim Klick keinen Fokus


def enable_dpi_awareness() -> None:
    """Sorgt für gestochen scharfe Schrift bei Skalierung > 100 %."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_hwnd(root: tk.Tk) -> int:
    """Liefert das echte Fenster-Handle des Tk-Hauptfensters."""
    return ctypes.windll.user32.GetParent(root.winfo_id())


def make_tool_window(hwnd: int) -> None:
    """Versteckt das Fenster aus Alt+Tab und verhindert Fokus-Klau."""
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)


def push_to_bottom(hwnd: int) -> None:
    """Schiebt das Fenster hinter alle anderen Fenster (bleibt aber über dem Hintergrundbild)."""
    ctypes.windll.user32.SetWindowPos(
        hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    )


def install_autostart() -> None:
    """
    Legt im Autostart-Ordner eine .bat-Datei an, die das Skript
    mit pythonw.exe (ohne Konsolenfenster) startet.
    """
    startup = os.path.join(
        os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup"
    )
    # pythonw.exe liegt neben python.exe
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    script = os.path.abspath(__file__)
    bat_path = os.path.join(startup, "desktop_monitor.bat")
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write(f'@echo off\nstart "" "{pythonw}" "{script}"\n')
    print(f"Autostart eingerichtet: {bat_path}")
    print("Zum Entfernen diese Datei einfach löschen.")


# =============================================================================
# GPU-ÜBERWACHUNG
# =============================================================================
# psutil kennt keine GPU. Deshalb startet diese Klasse EINEN dauerhaft
# laufenden Hilfsprozess, der regelmäßig eine Zeile mit Messwerten ausgibt:
#
#     Hilfsprozess (nvidia-smi oder PowerShell)
#           │  schreibt alle N Sekunden eine Zeile auf stdout
#           ▼
#     Lese-Thread  ──parst──►  self._data  (mit Lock geschützt)
#                                   │
#     GUI-Thread  ◄──snapshot()─────┘  (holt nur den letzten Stand ab)
#
# Warum nicht jede Sekunde einen neuen Prozess starten?
#   Ein Prozessstart (v. a. PowerShell) kostet spürbar CPU-Zeit und würde die
#   Messung verfälschen. Ein Dauerprozess ist viel sparsamer.

# Windows-Flag: Kindprozess ohne Konsolenfenster starten (wichtig bei pythonw)
CREATE_NO_WINDOW = 0x08000000

# PowerShell-Skript für AMD/Intel/NVIDIA über die Windows-GPU-Leistungsindikatoren.
# Die WMI-Klassennamen sind – anders als die Indikator-Namen – NICHT übersetzt
# und funktionieren daher auch auf deutschem Windows.
PS_GPU_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
# Name der Grafikkarte einmalig ausgeben (Microsoft-Basistreiber überspringen)
$gpu = Get-CimInstance Win32_VideoController |
       Where-Object { $_.Name -notlike '*Basic*' } | Select-Object -First 1
Write-Output ("NAME;" + $gpu.Name)
while ($true) {
    # Auslastung der 3D-Engines aller Prozesse aufsummieren (wie Task-Manager "3D")
    $util = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine |
             Where-Object { $_.Name -like '*engtype_3D*' } |
             Measure-Object -Property UtilizationPercentage -Sum).Sum
    # belegter dedizierter Grafikspeicher in Bytes
    $mem  = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory |
             Measure-Object -Property DedicatedUsage -Sum).Sum
    Write-Output ("DATA;" + [int]$util + ";" + [int64]$mem)
    Start-Sleep -Seconds __INTERVAL__
}
"""


def _to_float(text: str):
    """Wandelt nvidia-smi-Werte in float um; '[N/A]' o. Ä. -> None."""
    try:
        return float(text.strip())
    except (ValueError, AttributeError):
        return None


class GpuMonitor:
    """Liest GPU-Werte im Hintergrund. snapshot() liefert eine Liste von GPUs."""

    def __init__(self) -> None:
        self.backend = self._choose_backend()
        self._data = {}             # Schlüssel: GPU-Index -> dict mit Messwerten
        self._lock = threading.Lock()
        self._proc = None
        if self.backend:
            self._start()

    # ---------- Auswahl der Datenquelle ----------
    @staticmethod
    def _choose_backend():
        wanted = CONFIG["gpu_backend"]
        if wanted == "off":
            return None
        has_nvidia = shutil.which("nvidia-smi") is not None
        if wanted in ("auto", "nvidia") and has_nvidia:
            return "nvidia"
        if wanted in ("auto", "windows") and IS_WINDOWS:
            return "windows"
        return None

    # ---------- Hilfsprozess starten ----------
    def _start(self) -> None:
        interval = max(1, int(CONFIG["gpu_interval_s"]))
        if self.backend == "nvidia":
            # -l N: nvidia-smi gibt selbst alle N Sekunden neue Werte aus
            cmd = [
                "nvidia-smi",
                "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,"
                "temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
                f"-l", str(interval),
            ]
        else:
            # Skript als Base64 übergeben -> keine Probleme mit Anführungszeichen
            script = PS_GPU_SCRIPT.replace("__INTERVAL__", str(interval))
            encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
            cmd = ["powershell", "-NoProfile", "-NonInteractive",
                   "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,                                   # zeilenweise lesen
                creationflags=CREATE_NO_WINDOW if IS_WINDOWS else 0,
            )
        except OSError:
            self.backend = None
            return

        threading.Thread(target=self._reader, daemon=True).start()

    # ---------- Lese-Thread ----------
    def _reader(self) -> None:
        """Liest Zeile für Zeile und legt den neuesten Stand in self._data ab."""
        name = "GPU"
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            if self.backend == "nvidia":
                self._parse_nvidia(line)
            else:
                if line.startswith("NAME;"):
                    name = line[5:] or "GPU"
                elif line.startswith("DATA;"):
                    self._parse_windows(line, name)

    def _parse_nvidia(self, line: str) -> None:
        # Format: index, name, util %, mem used MiB, mem total MiB, temp °C, power W
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 7:
            return
        mib = 1024 * 1024
        used, total = _to_float(parts[3]), _to_float(parts[4])
        entry = {
            "name": parts[1],
            "util": _to_float(parts[2]) or 0.0,
            "mem_used": used * mib if used is not None else None,
            "mem_total": total * mib if total is not None else None,
            "temp": _to_float(parts[5]),
            "power": _to_float(parts[6]),
        }
        with self._lock:
            self._data[parts[0]] = entry

    def _parse_windows(self, line: str, name: str) -> None:
        # Format: DATA;<auslastung %>;<vram bytes>
        _, util, mem = (line.split(";") + ["", ""])[:3]
        entry = {
            "name": name,
            # Summe über mehrere Prozesse kann > 100 ergeben -> begrenzen
            "util": min(_to_float(util) or 0.0, 100.0),
            "mem_used": _to_float(mem),
            "mem_total": None,          # über diesen Weg nicht zuverlässig ermittelbar
            "temp": None,
            "power": None,
        }
        with self._lock:
            self._data["0"] = entry

    # ---------- Schnittstelle für die GUI ----------
    def snapshot(self) -> list:
        """Kopie der aktuellen Werte, nach GPU-Index sortiert."""
        with self._lock:
            return [dict(self._data[k]) for k in sorted(self._data)]

    def stop(self) -> None:
        """Hilfsprozess beim Beenden sauber abräumen."""
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()


# =============================================================================
# CPU-TEMPERATUR
# =============================================================================
# Windows stellt die CPU-Temperatur nicht direkt bereit (psutil kann sie dort
# nicht lesen). Quellen, in dieser Reihenfolge:
#   1. LibreHardwareMonitor / OpenHardwareMonitor (muss im Hintergrund laufen,
#      stellt die Sensoren per WMI bereit) -> echte CPU-Package-Temperatur
#   2. ACPI-Thermalzone (MSAcpi_ThermalZoneTemperature) -> braucht Admin-Rechte
#      und liefert je nach Mainboard nur einen groben Wert
# Wie bei der GPU läuft dafür EIN dauerhafter PowerShell-Hilfsprozess.
PS_CPU_TEMP_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$inv = [System.Globalization.CultureInfo]::InvariantCulture
while ($true) {
    $t = $null
    foreach ($ns in 'root/LibreHardwareMonitor', 'root/OpenHardwareMonitor') {
        $s = Get-CimInstance -Namespace $ns -ClassName Sensor |
             Where-Object { $_.SensorType -eq 'Temperature' -and $_.Identifier -match 'cpu' }
        if ($s) {
            $pick = $s | Where-Object { $_.Name -match 'Package|Tctl|Tdie' } | Select-Object -First 1
            if (-not $pick) { $pick = $s | Sort-Object Value -Descending | Select-Object -First 1 }
            $t = [double]$pick.Value
            break
        }
    }
    if ($null -eq $t) {
        $z = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature |
             Measure-Object -Property CurrentTemperature -Maximum
        if ($z.Maximum) { $t = $z.Maximum / 10.0 - 273.15 }
    }
    if ($null -eq $t) { Write-Output 'TEMP;' }
    else { Write-Output ('TEMP;' + ([math]::Round($t, 1)).ToString($inv)) }
    Start-Sleep -Seconds __INTERVAL__
}
"""


class CpuTempMonitor:
    """Liest die CPU-Temperatur im Hintergrund. current() liefert °C oder None."""

    def __init__(self) -> None:
        self._value = None
        self._proc = None
        self.active = bool(CONFIG["cpu_temp"])
        if self.active and IS_WINDOWS:
            self._start_windows()

    def _start_windows(self) -> None:
        interval = max(1, int(CONFIG["cpu_temp_interval_s"]))
        script = PS_CPU_TEMP_SCRIPT.replace("__INTERVAL__", str(interval))
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        try:
            self._proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive",
                 "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError:
            self.active = False
            return
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        for line in self._proc.stdout:
            line = line.strip()
            if line.startswith("TEMP;"):
                # Einzelne float-Zuweisung ist in CPython atomar -> kein Lock nötig
                self._value = _to_float(line[5:])

    @staticmethod
    def _read_psutil():
        """Linux/BSD: psutil kann die Sensoren direkt lesen."""
        if not hasattr(psutil, "sensors_temperatures"):
            return None
        try:
            sensors = psutil.sensors_temperatures()
        except Exception:
            return None
        for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
            entries = sensors.get(key)
            if entries:
                # "Package"/"Tctl" bevorzugen, sonst höchster Wert
                for e in entries:
                    if e.label.startswith(("Package", "Tctl", "Tdie")):
                        return e.current
                return max(e.current for e in entries)
        return None

    def current(self):
        if not self.active:
            return None
        if IS_WINDOWS:
            return self._value
        return self._read_psutil()

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()


def temp_color(celsius: float) -> str:
    """Grün / gelb / rot passend zur Temperatur."""
    if celsius >= CONFIG["temp_crit_at"]:
        return CONFIG["crit"]
    if celsius >= CONFIG["temp_warn_at"]:
        return CONFIG["warn"]
    return CONFIG["ok"]


# =============================================================================
# WIREVIEW PRO II / WIREVIEW II (Messadapter am 12V-2x6-Stecker der Grafikkarte)
# =============================================================================
# Das Gerät meldet sich per USB als serieller Anschluss. Auf ein Befehlsbyte
# antwortet es mit einem Datenblock fester Länge. Es werden nur Lesebefehle
# gesendet, die Einstellungen des Geräts bleiben unverändert.
# Protokoll nach dem Beispiel des Herstellers (MIT-Lizenz):
#   https://github.com/ElmorLabs-ThermalGrizzly/WireViewPro2-Python
# Datenformate des WireView II nach:
#   https://github.com/ElmorLabs-ThermalGrizzly/WireViewDeviceLib
#
# Der Anschluss wird für jede Abfrage nur kurz geöffnet und dabei über dieselbe
# systemweite Sperre geschützt wie in der Originalsoftware. Deshalb können beide
# Programme gleichzeitig laufen.
WV_USB_ID = (0x0483, 0x5740)
WV_VENDOR_ID = 0xEF
# Pro II, Pro II Noctua Edition, WireView II, WireView II Phanteks Edition
WV_PRODUCT_IDS = (0x05, 0x06, 0x07, 0x08)
WV_CMD_VENDOR = 0x01
WV_CMD_SENSORS = 0x04
# Der Sensorblock beginnt mit den Temperaturen und endet immer gleich:
# 6x (mV, mA, mW) | Summen, Netzteilklasse, Fehlerbits
WV_READINGS = struct.Struct("<" + "hxxII" * 6 + "IIHBxHH")
# Länge des Sensorblocks -> Anzahl der Temperaturfühler. Je nach Modell und Firmware:
# 100 = Pro II, 104 = WireView II, 96 = WireView II ohne Lüfterwerte (Phanteks)
WV_BLOCK_TEMPS = {100: 4, 104: 2, 96: 2}
WV_PSU_WATTS = {0: 600, 1: 450, 2: 300, 3: 150}
WV_FAULTS = ("Übertemperatur Chip", "Übertemperatur Fühler", "Überstrom gesamt",
             "Überstrom Einzelader", "Überlast", "Ungleiche Stromverteilung")
WV_LOCK_NAME = r"Global\Access_USB_Sensors"
WV_RETRY_S = 5                      # Wartezeit, wenn kein Gerät antwortet


@contextmanager
def wireview_lock():
    """Systemweite Sperre der Originalsoftware (nur Windows)."""
    if not IS_WINDOWS:
        yield
        return
    k32 = ctypes.WinDLL("kernel32")
    k32.CreateMutexW.restype = k32.OpenMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    k32.WaitForSingleObject.restype = ctypes.c_uint32
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.ReleaseMutex.argtypes = k32.CloseHandle.argtypes = [ctypes.c_void_p]

    handle = k32.CreateMutexW(None, False, WV_LOCK_NAME)
    if not handle:
        # Ein Programm mit Admin-Rechten hat die Sperre angelegt. Dann ist kein
        # Vollzugriff erlaubt, Warten (SYNCHRONIZE) aber meistens schon.
        handle = k32.OpenMutexW(0x00100000, False, WV_LOCK_NAME)
    if not handle:
        # Ganz ohne Zugriff geht es auch ohne Sperre: Windows lässt ohnehin nur
        # ein Programm gleichzeitig an den Anschluss.
        yield
        return
    try:
        # 0 = erhalten, 0x80 = Vorbesitzer wurde beendet, ohne freizugeben
        if k32.WaitForSingleObject(handle, 2000) not in (0, 0x80):
            raise OSError("WireView ist durch ein anderes Programm belegt")
        try:
            yield
        finally:
            k32.ReleaseMutex(handle)
    finally:
        k32.CloseHandle(handle)


class WireViewMonitor:
    """
    Liest den WireView im Hintergrund. snapshot() liefert
        None         -> noch nie ein Gerät gefunden (Abschnitt ausblenden)
        {}           -> Gerät war da, antwortet aber nicht mehr
        {"power": …} -> aktuelle Messwerte
    """

    def __init__(self) -> None:
        self._data = None
        self._port = None
        self._size = 0          # Länge des Sensorblocks, wird beim Suchen ermittelt
        self._stop = threading.Event()
        if CONFIG["wireview"] != "off" and serial is not None:
            threading.Thread(target=self._reader, daemon=True).start()

    # ---------- Lese-Thread ----------
    def _reader(self) -> None:
        wait = 0
        while not self._stop.wait(wait):
            try:
                if self._port is None:
                    self._port = self._find_port()
                raw = self._query(self._port, WV_CMD_SENSORS, self._size)
                self._data = self._parse(raw)       # Zuweisung ist atomar -> kein Lock nötig
                wait = CONFIG["wireview_interval_s"]
            except Exception:                       # abgezogen, belegt, unvollständige Antwort
                self._port = None
                if self._data is not None:
                    self._data = {}
                wait = WV_RETRY_S

    def _find_port(self) -> str:
        """Sucht den Anschluss, an dem wirklich ein WireView antwortet."""
        wanted = CONFIG["wireview"]
        if wanted == "auto":
            ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == WV_USB_ID]
        else:
            ports = [wanted]
        for port in ports:
            try:
                vendor, product, _firmware = self._query(port, WV_CMD_VENDOR, 3)
                if vendor != WV_VENDOR_ID or product not in WV_PRODUCT_IDS:
                    continue
                # Einmal mehr anfordern, als kommen kann: So zeigt sich die Blocklänge
                size = len(self._query(port, WV_CMD_SENSORS, 128, exact=False))
            except OSError:
                continue
            if size in WV_BLOCK_TEMPS:
                self._size = size
                return port
        raise OSError("Kein WireView gefunden")

    @staticmethod
    def _query(port: str, command: int, size: int, exact: bool = True) -> bytes:
        """Sendet ein Befehlsbyte und liest die Antwort (exact=False: höchstens size Bytes)."""
        with wireview_lock():
            con = serial.Serial(baudrate=115200, timeout=1, write_timeout=1)
            # RTS/DTR aus, sonst schickt das Gerät zusätzlich seinen Begrüßungstext
            con.port, con.rts, con.dtr = port, False, False
            try:
                con.open()
                con.reset_input_buffer()
                con.write(bytes([command]))
                data = con.read(size)
            finally:
                con.close()
        if exact and len(data) != size:
            raise OSError("Unvollständige Antwort")
        return data

    @staticmethod
    def _parse(raw: bytes) -> dict:
        v = WV_READINGS.unpack(raw[-WV_READINGS.size:])
        power, current, voltage, psu, active, logged = v[18:]
        count = WV_BLOCK_TEMPS[len(raw)]
        # Nicht angeschlossene Fühler melden unplausible Werte -> None
        temps = [t / 10 if -400 < t < 1500 else None for t in struct.unpack_from(f"<{count}h", raw)]
        temps += [None] * (4 - count)
        return {
            "power": power / 1000,
            "current": current / 1000,
            "voltage": voltage / 1000,
            "pins": [ma / 1000 for ma in v[1:18:3]],    # Strom je Ader in A
            "temps": temps,                             # Eingang, Ausgang, Fühler 1, Fühler 2
            "psu_watts": WV_PSU_WATTS.get(psu),
            "faults": [n for i, n in enumerate(WV_FAULTS) if active >> i & 1],
            "faults_old": [n for i, n in enumerate(WV_FAULTS) if (logged & ~active) >> i & 1],
        }

    # ---------- Schnittstelle für die GUI ----------
    def snapshot(self):
        return self._data

    def stop(self) -> None:
        self._stop.set()


def pin_color(ampere: float) -> str:
    """Grün / gelb / rot passend zum Strom einer einzelnen Ader."""
    if ampere >= CONFIG["wireview_pin_crit_a"]:
        return CONFIG["crit"]
    if ampere >= CONFIG["wireview_pin_warn_a"]:
        return CONFIG["warn"]
    return CONFIG["ok"]


def cpu_name() -> str:
    """Kurzer Prozessorname, z. B. "Core Ultra 9 285K"; "Gesamt", wenn unbekannt."""
    try:
        if IS_WINDOWS:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
        else:
            name = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"],
                                           text=True, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return "Gesamt"
    # Beiwerk entfernen, damit der Name neben die Messwerte passt
    name = re.sub(r"\((R|TM)\)|@.*|\b(Intel|AMD|CPU|Processor|\d+-Core|\d+th Gen)\b|with Radeon.*",
                  " ", name, flags=re.IGNORECASE)
    return " ".join(name.split())[:22] or "Gesamt"


# =============================================================================
# DATENSAMMLUNG
# =============================================================================
class Collector:
    """
    Holt bei jedem Aufruf von sample() die aktuellen Messwerte.

    Für Raten (Netzwerk, Datenträger) merkt sich die Klasse den letzten
    Zählerstand und den Zeitpunkt: Rate = (neu - alt) / vergangene Zeit.
    """

    def __init__(self) -> None:
        # Erster cpu_percent-Aufruf liefert immer 0 -> einmal "vorwärmen"
        psutil.cpu_percent(percpu=True)
        self.cpu_history = deque([0.0] * CONFIG["history_len"], maxlen=CONFIG["history_len"])
        self.last_time = time.monotonic()
        self.last_net = psutil.net_io_counters()
        self.last_disk = psutil.disk_io_counters()
        self.drives = self._find_fixed_drives()
        self.cpu_name = cpu_name()      # ändert sich nicht, einmal lesen genügt
        self.gpu = GpuMonitor()
        self.cpu_temp = CpuTempMonitor()
        self.wireview = WireViewMonitor()

    @staticmethod
    def _find_fixed_drives() -> list:
        """Nur feste Laufwerke (keine CD-Laufwerke, keine leeren Kartenleser)."""
        drives = []
        for part in psutil.disk_partitions(all=False):
            if IS_WINDOWS and "fixed" not in part.opts:
                continue
            drives.append(part.mountpoint)
        return drives

    def sample(self) -> dict:
        now = time.monotonic()
        dt = max(now - self.last_time, 1e-3)   # Division durch 0 vermeiden
        self.last_time = now

        # --- CPU ---
        per_core = psutil.cpu_percent(percpu=True)
        cpu_total = sum(per_core) / len(per_core)
        self.cpu_history.append(cpu_total)
        freq = psutil.cpu_freq()

        # --- RAM ---
        mem = psutil.virtual_memory()

        # --- Laufwerke ---
        drives = []
        for mount in self.drives:
            try:
                u = psutil.disk_usage(mount)
                drives.append((mount.rstrip("\\"), u.percent, u.used, u.total))
            except (PermissionError, OSError):
                pass  # z. B. Laufwerk wurde entfernt

        # --- Datenträger-I/O (Rate) ---
        disk = psutil.disk_io_counters()
        if disk and self.last_disk:
            read_rate = (disk.read_bytes - self.last_disk.read_bytes) / dt
            write_rate = (disk.write_bytes - self.last_disk.write_bytes) / dt
        else:
            read_rate = write_rate = 0.0
        self.last_disk = disk

        # --- Netzwerk (Rate) ---
        net = psutil.net_io_counters()
        down_rate = (net.bytes_recv - self.last_net.bytes_recv) / dt
        up_rate = (net.bytes_sent - self.last_net.bytes_sent) / dt
        self.last_net = net

        return {
            "cpu_name": self.cpu_name,
            "cpu_total": cpu_total,
            "cpu_cores": per_core,
            "cpu_freq": freq.current if freq else None,
            "cpu_temp": self.cpu_temp.current(),
            "cpu_history": list(self.cpu_history),
            "ram_percent": mem.percent,
            "ram_used": mem.used,
            "ram_total": mem.total,
            "drives": drives,
            "disk_read": read_rate,
            "disk_write": write_rate,
            "net_down": down_rate,
            "net_up": up_rate,
            "gpu_active": self.gpu.backend is not None,
            "gpus": self.gpu.snapshot(),
            "wireview": self.wireview.snapshot(),
            "uptime": time.time() - psutil.boot_time(),
        }


# =============================================================================
# DARSTELLUNG
# =============================================================================
class Panel:
    """Zeichnet alle Werte auf ein Canvas. Jede Aktualisierung zeichnet komplett neu."""

    PAD = 14         # Innenabstand
    ROW_GAP = 6      # Abstand zwischen Zeilen
    BAR_H = 8        # Höhe eines Balkens

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.w = CONFIG["width"]
        self.canvas = tk.Canvas(root, width=self.w, height=100,
                                bg=CONFIG["bg"], highlightthickness=0)
        self.canvas.pack()
        self.y = 0   # aktuelle Zeichenposition (wandert beim Zeichnen nach unten)

    # ---------- kleine Zeichenbausteine ----------
    def _title(self, text: str, right: str = "", right_color: str = None) -> None:
        """Abschnittsüberschrift; optional ein Wert rechtsbündig in derselben Zeile."""
        self.y += 4
        self.canvas.create_text(self.PAD, self.y, text=text, anchor="nw",
                                fill=CONFIG["fg"], font=CONFIG["font_title"])
        if right:
            self.canvas.create_text(self.w - self.PAD, self.y, text=right, anchor="ne",
                                    fill=right_color or CONFIG["fg"],
                                    font=CONFIG["font_title"])
        self.y += 22

    def _label_value(self, label: str, value: str) -> None:
        """Eine Zeile: Beschriftung links, Wert rechtsbündig."""
        self.canvas.create_text(self.PAD, self.y, text=label, anchor="nw",
                                fill=CONFIG["fg_dim"], font=CONFIG["font_label"])
        self.canvas.create_text(self.w - self.PAD, self.y, text=value, anchor="ne",
                                fill=CONFIG["fg"], font=CONFIG["font_value"])
        self.y += 17

    def _label_segments(self, label: str, segments: list) -> None:
        """
        Wie _label_value, aber der Wert besteht aus mehreren Teilen mit eigener
        Farbe: segments = [(text, farbe), …] von links nach rechts. Gezeichnet
        wird von rechts nach links, jeder Teil links neben den vorherigen.
        """
        self.canvas.create_text(self.PAD, self.y, text=label, anchor="nw",
                                fill=CONFIG["fg_dim"], font=CONFIG["font_label"])
        x = self.w - self.PAD
        for text, color in reversed(segments):
            if not text:
                continue
            item = self.canvas.create_text(x, self.y, text=text, anchor="ne",
                                           fill=color or CONFIG["fg"],
                                           font=CONFIG["font_value"])
            x = self.canvas.bbox(item)[0]
        self.y += 17

    def _bar(self, percent: float, x0=None, x1=None, height=None, advance=True) -> None:
        """Fortschrittsbalken; Farbe hängt von der Auslastung ab."""
        x0 = self.PAD if x0 is None else x0
        x1 = self.w - self.PAD if x1 is None else x1
        h = height or self.BAR_H
        self.canvas.create_rectangle(x0, self.y, x1, self.y + h,
                                     fill=CONFIG["bar_bg"], width=0)
        fill_x = x0 + (x1 - x0) * min(max(percent, 0), 100) / 100
        if fill_x > x0:
            self.canvas.create_rectangle(x0, self.y, fill_x, self.y + h,
                                         fill=level_color(percent), width=0)
        if advance:
            self.y += h + self.ROW_GAP

    def _history_graph(self, values: list, height: int = 40) -> None:
        """Liniendiagramm des CPU-Verlaufs (0–100 %)."""
        x0, x1 = self.PAD, self.w - self.PAD
        y0, y1 = self.y, self.y + height
        self.canvas.create_rectangle(x0, y0, x1, y1, fill=CONFIG["bar_bg"], width=0)
        if len(values) > 1:
            step = (x1 - x0) / (len(values) - 1)
            points = []
            for i, v in enumerate(values):
                points += [x0 + i * step, y1 - (y1 - y0) * v / 100]
            # gefüllte Fläche unter der Kurve + Linie obendrauf
            self.canvas.create_polygon([x0, y1] + points + [x1, y1],
                                       fill="#1f3a52", outline="")
            self.canvas.create_line(points, fill=CONFIG["accent"], width=1.5)
        self.y = y1 + self.ROW_GAP

    def _core_grid(self, cores: list) -> None:
        """Pro CPU-Kern ein kleiner senkrechter Balken nebeneinander."""
        n = len(cores)
        gap = 2
        avail = self.w - 2 * self.PAD
        bar_w = max((avail - gap * (n - 1)) / n, 2)
        h = 24
        for i, p in enumerate(cores):
            x = self.PAD + i * (bar_w + gap)
            self.canvas.create_rectangle(x, self.y, x + bar_w, self.y + h,
                                         fill=CONFIG["bar_bg"], width=0)
            top = self.y + h - h * p / 100
            self.canvas.create_rectangle(x, top, x + bar_w, self.y + h,
                                         fill=level_color(p), width=0)
        self.y += h + self.ROW_GAP

    def _separator(self) -> None:
        self.y += 4
        self.canvas.create_line(self.PAD, self.y, self.w - self.PAD, self.y,
                                fill=CONFIG["bar_bg"])
        self.y += 8

    def _draw_gpus(self, gpus: list) -> None:
        """GPU-Abschnitt: pro Grafikkarte Auslastung, VRAM, Temperatur, Leistung."""
        self._title("GPU")
        if not gpus:
            # Der Hilfsprozess braucht beim Start 1–3 Sekunden
            self._label_value("Werte werden geladen …", "")
            return
        for g in gpus:
            # Kartenname kürzen, damit er neben den Prozentwert passt
            name = g["name"].replace("NVIDIA ", "").replace("GeForce ", "")[:30]
            self._label_value(name, f"{g['util']:5.1f} %")
            self._bar(g["util"])

            # VRAM: mit Balken, wenn die Gesamtgröße bekannt ist (NVIDIA)
            if g["mem_used"] is not None and g["mem_total"]:
                pct = 100 * g["mem_used"] / g["mem_total"]
                self._label_value(
                    f"VRAM {fmt_bytes(g['mem_used']).strip()} / "
                    f"{fmt_bytes(g['mem_total']).strip()}",
                    f"{pct:5.1f} %",
                )
                self._bar(pct)
            elif g["mem_used"] is not None:
                self._label_value("VRAM belegt", fmt_bytes(g["mem_used"]))

            # Temperatur und Leistung (nur NVIDIA)
            extras = []
            if g["temp"] is not None:
                extras.append(f"{g['temp']:.0f} °C")
            if g["power"] is not None:
                extras.append(f"{g['power']:.0f} W")
            if extras:
                self._label_value("Temp / Leistung", "  ".join(extras))

    def _pin_grid(self, pins: list) -> None:
        """Pro Ader ein senkrechter Balken (voll = Grenzwert), darunter der Strom in A."""
        gap, h = 6, 24
        bar_w = (self.w - 2 * self.PAD - gap * (len(pins) - 1)) / len(pins)
        for i, ampere in enumerate(pins):
            x = self.PAD + i * (bar_w + gap)
            bottom = self.y + h
            self.canvas.create_rectangle(x, self.y, x + bar_w, bottom,
                                         fill=CONFIG["bar_bg"], width=0)
            top = bottom - h * min(ampere / CONFIG["wireview_pin_crit_a"], 1)
            self.canvas.create_rectangle(x, top, x + bar_w, bottom,
                                         fill=pin_color(ampere), width=0)
            self.canvas.create_text(x + bar_w / 2, bottom + 2, text=f"{ampere:.1f}", anchor="n",
                                    fill=CONFIG["fg"], font=CONFIG["font_value"])
        self.y += h + 19

    def _draw_wireview(self, wv: dict) -> None:
        """WireView-Abschnitt: Leistung, Strom je Ader, Temperaturen, Warnungen."""
        self._title("WireView")
        if not wv:
            self._label_value("Keine Verbindung zum Gerät", "")
            return
        limit = wv["psu_watts"]
        self._label_value("Leistung", f"{wv['power']:.1f} W")
        if limit:
            self._bar(100 * wv["power"] / limit)
        self._label_value("Strom / Spannung", f"{wv['current']:.1f} A  {wv['voltage']:.2f} V")
        self._label_value("Strom je Ader (A)", "")
        self._pin_grid(wv["pins"])

        t = wv["temps"]
        for label, pair in (("Temp Eingang / Ausgang", t[:2]), ("Temp Fühler 1 / 2", t[2:])):
            if any(c is not None for c in pair):
                self._label_segments(label, [
                    ("  –" if c is None else f"  {c:.0f} °C", None if c is None else temp_color(c))
                    for c in pair
                ])
        for name in wv["faults"]:
            self._label_segments("Warnung", [(name, CONFIG["crit"])])
        for name in wv["faults_old"]:
            self._label_segments("Früher", [(name, CONFIG["warn"])])

    # ---------- Gesamtlayout ----------
    def draw(self, d: dict) -> int:
        """Zeichnet alles neu und gibt die benötigte Höhe zurück."""
        self.canvas.delete("all")
        self.y = self.PAD

        # CPU
        freq = f"  {d['cpu_freq'] / 1000:.2f} GHz" if d["cpu_freq"] else ""
        temp = d["cpu_temp"]
        self._title("CPU")
        # Temperatur direkt hinter dem Prozentwert, farbig nach temp_color()
        self._label_segments(d["cpu_name"], [
            (f"{d['cpu_total']:5.1f} %", None),
            (f"  {temp:.0f} °C" if temp is not None else "",
             temp_color(temp) if temp is not None else None),
            (freq, None),
        ])
        self._bar(d["cpu_total"])
        self._history_graph(d["cpu_history"])
        self._core_grid(d["cpu_cores"])
        self._separator()

        # GPU (nur wenn eine Datenquelle gefunden wurde)
        if d["gpu_active"]:
            self._draw_gpus(d["gpus"])
            self._separator()

        # WireView (nur wenn ein Gerät gefunden wurde)
        if d["wireview"] is not None:
            self._draw_wireview(d["wireview"])
            self._separator()

        # RAM
        self._title("Arbeitsspeicher")
        self._label_value(
            f"{fmt_bytes(d['ram_used']).strip()} / {fmt_bytes(d['ram_total']).strip()}",
            f"{d['ram_percent']:5.1f} %",
        )
        self._bar(d["ram_percent"])
        self._separator()

        # Laufwerke
        self._title("Laufwerke")
        for name, pct, used, total in d["drives"]:
            self._label_value(f"{name}  {fmt_bytes(used).strip()} / {fmt_bytes(total).strip()}",
                              f"{pct:5.1f} %")
            self._bar(pct)
        self._label_value("Lesen", fmt_bytes(d["disk_read"], "/s"))
        self._label_value("Schreiben", fmt_bytes(d["disk_write"], "/s"))
        self._separator()

        # Netzwerk
        self._title("Netzwerk")
        self._label_value("↓ Download", fmt_bytes(d["net_down"], "/s"))
        self._label_value("↑ Upload", fmt_bytes(d["net_up"], "/s"))
        self._separator()

        # Fußzeile
        self._label_value("Laufzeit", fmt_uptime(d["uptime"]))

        height = int(self.y + self.PAD - 6)
        self.canvas.config(height=height)
        return height


# =============================================================================
# HAUPTPROGRAMM
# =============================================================================
class App:
    def __init__(self) -> None:
        enable_dpi_awareness()

        self.root = tk.Tk()
        self.root.title("Desktop Monitor")
        self.root.overrideredirect(True)                 # kein Rahmen, keine Titelleiste
        self.root.attributes("-alpha", CONFIG["alpha"])  # Halbtransparenz
        self.root.configure(bg=CONFIG["bg"])

        self.collector = Collector()
        self.panel = Panel(self.root)
        self.position = None   # wird beim ersten Zeichnen berechnet
        self.hwnd = None

        self._setup_mouse()

        # Fenster muss existieren, bevor wir das Handle holen
        self.root.update_idletasks()
        if IS_WINDOWS:
            self.hwnd = get_hwnd(self.root)
            make_tool_window(self.hwnd)

        self.tick()

    # ---------- Maus: Ziehen + Rechtsklickmenü ----------
    def _setup_mouse(self) -> None:
        self._drag_start = (0, 0)
        c = self.panel.canvas
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", lambda e: self._to_bottom())

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Beenden", command=self.quit)
        c.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))

    def _on_press(self, e) -> None:
        self._drag_start = (e.x, e.y)

    def _on_drag(self, e) -> None:
        x = self.root.winfo_x() + e.x - self._drag_start[0]
        y = self.root.winfo_y() + e.y - self._drag_start[1]
        self.position = (x, y)
        self.root.geometry(f"+{x}+{y}")

    # ---------- Position ----------
    def _initial_position(self, height: int) -> tuple:
        """Berechnet die Startposition aus der gewählten Ecke."""
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        mx, my = CONFIG["margin_x"], CONFIG["margin_y"]
        corner = CONFIG["corner"]
        x = sw - CONFIG["width"] - mx if "right" in corner else mx
        y = sh - height - my - 48 if "bottom" in corner else my   # 48 ≈ Taskleiste
        return x, y

    def _to_bottom(self) -> None:
        if self.hwnd:
            push_to_bottom(self.hwnd)

    # ---------- Hauptschleife ----------
    def tick(self) -> None:
        data = self.collector.sample()          # 1. messen
        height = self.panel.draw(data)          # 2. zeichnen
        if self.position is None:
            self.position = self._initial_position(height)
        x, y = self.position
        self.root.geometry(f"{CONFIG['width']}x{height}+{x}+{y}")
        self._to_bottom()                       # 3. wieder nach hinten
        self.root.after(CONFIG["update_ms"], self.tick)   # 4. nächste Runde planen

    def quit(self) -> None:
        """Beenden: erst den GPU-Hilfsprozess stoppen, dann das Fenster schließen."""
        self.collector.gpu.stop()
        self.collector.cpu_temp.stop()
        self.collector.wireview.stop()
        self.root.destroy()

    def run(self) -> None:
        try:
            self.root.mainloop()
        finally:
            self.collector.gpu.stop()   # auch bei unerwartetem Ende aufräumen
            self.collector.cpu_temp.stop()
            self.collector.wireview.stop()


if __name__ == "__main__":
    if "--autostart" in sys.argv:
        install_autostart()
    else:
        App().run()
