# Ressourcenmonitor (desktop_monitor.py)

Ein kleines, randloses Panel für den Desktop, das die Auslastung des Rechners live anzeigt. Unter Windows liegt das Fenster immer **hinter** allen anderen Fenstern und wirkt dadurch wie ein Teil des Desktop-Hintergrunds.

Unterstützt den **Thermal Grizzly WireView Pro II**: Leistung, Strom je Ader und Temperaturen am 12V-2x6-Stecker der Grafikkarte direkt auf dem Desktop (siehe [WireView Pro II](#wireview-pro-ii)).

Geschrieben für Windows 10/11, läuft aber auch unter macOS, dort mit Einschränkungen (siehe [macOS](#macos)).

<img src="docs/screenshot.png" width="340" alt="Panel mit CPU, GPU, WireView Pro II, Arbeitsspeicher, Laufwerken, Netzwerk und Laufzeit">

## Angezeigte Werte

- **CPU:** Name des Prozessors, Gesamtauslastung (Balken + Verlaufsgraph der letzten 60 s) und Auslastung je Kern, optional mit Taktfrequenz
- **CPU-Temperatur:** in der Zeile mit dem Prozessornamen direkt hinter dem Prozentwert, farbig (grün / gelb ab 70 °C / rot ab 85 °C)
- **GPU:** Auslastung, Grafikspeicher (VRAM), bei NVIDIA zusätzlich Temperatur und Leistung
- **[WireView Pro II](#wireview-pro-ii)** (falls angeschlossen): Leistung, Strom und Spannung am Stromstecker der Grafikkarte, Strom je Ader (gelb ab 8,5 A / rot ab 9,5 A), Temperaturen und Warnungen des Geräts
- **Arbeitsspeicher (RAM):** belegt / gesamt und Prozent
- **Laufwerke:** Belegung jedes festen Laufwerks (C:, D:, …) sowie Lese- und Schreibrate
- **Netzwerk:** Download und Upload pro Sekunde
- **Laufzeit:** Zeit seit dem letzten Systemstart

## Voraussetzungen

- Windows 10 oder 11, oder macOS
- Python 3.8 oder neuer (https://www.python.org, unter Windows bei der Installation "Add to PATH" anhaken)
- Für GPU-Werte: NVIDIA-Treiber mit `nvidia-smi` (optional). Ohne NVIDIA werden die Windows-Leistungsindikatoren genutzt.
- Für die WireView-Anzeige (optional): Thermal Grizzly WireView Pro II, per USB angeschlossen. Die Originalsoftware muss weder installiert sein noch laufen, darf aber gleichzeitig laufen. Ein eigener Treiber ist nicht nötig, Windows 10/11 bringt ihn mit. Das Gerät wird nur ausgelesen, seine Einstellungen bleiben unverändert.
- Für die CPU-Temperatur (optional): [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) bis Version 0.9.4 im Hintergrund laufen lassen (neuere Versionen stellen die Werte nicht mehr per WMI bereit). Windows selbst liefert die CPU-Temperatur nicht zuverlässig. Ohne LibreHardwareMonitor wird die ACPI-Thermalzone versucht; das klappt nur mit Admin-Rechten und ist oft ungenau. Gibt es keine Quelle, wird keine Temperatur angezeigt.

## Download (Windows, ohne Python)

Die fertige Version für Windows 10/11 (64 Bit) gibt es unter [Releases](https://github.com/Hobbymaker-de/Ressourcenmonitor/releases/latest): ZIP herunterladen, vollständig entpacken und `desktop_monitor.exe` starten. Die EXE ist nicht signiert, deshalb kann Windows SmartScreen beim ersten Start warnen.

## Installation (mit Python)

Im Projektordner ausführen:

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

macOS (Terminal):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Benötigte Fremdpakete stehen in `requirements.txt`:

| Paket   | Version | Zweck                                   |
|---------|---------|-----------------------------------------|
| psutil  | 7.2.2   | Auslesen von CPU, RAM, Datenträgern, Netzwerk und Laufzeit |
| pyserial | 3.5    | Auslesen des WireView Pro II über USB (ohne das Paket entfällt nur diese Anzeige) |

Alle übrigen Module (`tkinter`, `ctypes`, `subprocess`, `threading`, …) gehören zur Python-Standardbibliothek und müssen nicht installiert werden.

## Starten

```powershell
pythonw desktop_monitor.py
```

`pythonw` startet ohne Konsolenfenster. Mit `python desktop_monitor.py` läuft das Programm mit Konsole, was zum Testen nützlich ist.

Unter macOS:

```bash
python3 desktop_monitor.py
```

### Autostart einrichten

```powershell
python desktop_monitor.py --autostart
```

Legt die Datei `desktop_monitor.bat` im Autostart-Ordner an. Zum Entfernen diese Datei einfach löschen. (Nur Windows.)

## Bedienung

- **Linke Maustaste gedrückt halten und ziehen:** Panel verschieben
- **Rechtsklick:** Menü mit dem Eintrag "Beenden"

## WireView Pro II

Der [Thermal Grizzly WireView Pro II](https://www.thermal-grizzly.com) sitzt zwischen Netzteilkabel und Grafikkarte und misst dort den Strom jeder einzelnen Ader. So fällt eine ungleiche Verteilung auf, bevor ein Kontakt zu heiß wird.

**Einrichten:** Gerät per USB anschließen und das Panel starten. Das fertige Windows-Programm enthält alles Nötige; nur wer das Python-Skript direkt startet, braucht zusätzlich `pyserial` (in `requirements.txt` enthalten). Der Anschluss wird automatisch gefunden. Ohne Gerät bleibt der Abschnitt ausgeblendet.

| Anzeige | Bedeutung |
|---------|-----------|
| Leistung | aktuelle Leistung in Watt; der Balken bezieht sich auf die Leistungsklasse, die das Gerät meldet (z. B. 600 W) |
| Strom / Spannung | Gesamtstrom und Spannung am Stecker |
| Strom je Ader | ein Balken pro Ader: grün, gelb ab 8,5 A, rot ab 9,5 A |
| Temp Eingang / Ausgang | eingebaute Temperatursensoren |
| Temp Fühler 1 / 2 | externe Fühler, nur wenn angeschlossen |
| Warnung / Früher | gerade aktive und früher aufgetretene Fehlermeldungen des Geräts |

**Keine Anzeige oder „Keine Verbindung zum Gerät“?** USB-Kabel prüfen (das Gerät muss zusätzlich zum Grafikkartenstecker per USB-Datenkabel mit dem PC verbunden sein) und den Anschluss notfalls mit `wireview` in `CONFIG` fest vorgeben, zum Beispiel `COM3` (steht im Geräte-Manager).

Das Panel ersetzt nicht die Schutzfunktionen des Geräts: Es zeigt nur an und schaltet nichts ab. Getestet mit dem WireView Pro II unter Windows 11. Die Noctua Edition, der WireView II und dessen Phanteks Edition werden ebenfalls unterstützt, sind aber nicht am Gerät getestet. Das Protokoll folgt dem [Python-Beispiel](https://github.com/ElmorLabs-ThermalGrizzly/WireViewPro2-Python) und der [Gerätebibliothek](https://github.com/ElmorLabs-ThermalGrizzly/WireViewDeviceLib) des Herstellers.

## macOS

Das Programm startet unter macOS und zeigt CPU (gesamt, je Kern, Takt), Arbeitsspeicher, Laufwerke, Datenträger-I/O, Netzwerk und Laufzeit an. Einige Funktionen gibt es dort aber nicht:

- **Fenster liegt nicht hinter anderen Fenstern:** Das Panel verhält sich wie ein normales Fenster ohne Rahmen.
- **Keine GPU-Anzeige:** `nvidia-smi` und die Windows-Leistungsindikatoren gibt es unter macOS nicht. Der GPU-Abschnitt wird ausgeblendet.
- **Keine CPU-Temperatur:** psutil kann unter macOS keine Temperatursensoren lesen.
- **Laufwerksliste:** Neben dem eigentlichen Laufwerk erscheinen auch die APFS-Systemvolumes (`/System/Volumes/…`) und eingebundene Disk-Images (`/Volumes/…`).
- **Kein Autostart:** `--autostart` funktioniert nur unter Windows.
- Statt Segoe UI und Consolas verwendet Tk die Standardschriften des Systems.

## Anpassen

Alle Einstellungen stehen im Dictionary `CONFIG` am Anfang von `desktop_monitor.py`, zum Beispiel:

- `corner`: Ecke des Bildschirms (`top-left`, `top-right`, `bottom-left`, `bottom-right`)
- `update_ms`: Aktualisierungsintervall in Millisekunden
- `alpha`: Deckkraft des Panels
- `gpu_backend`: `auto`, `nvidia`, `windows` oder `off`
- `wireview`: `auto`, `off` oder ein fester Anschluss wie `COM3`
- `wireview_pin_warn_a`, `wireview_pin_crit_a`: Schwellen für den Strom je Ader in Ampere
- Farben und Schriftarten

## Funktionsweise

1. Beim Start werden die DPI-Einstellungen gesetzt, das Fenster aufgebaut und hinter alle anderen Fenster gelegt.
2. Jede Sekunde werden die Messwerte über `psutil` gesammelt und das Panel neu gezeichnet.
3. Die GPU-Werte kommen aus einem dauerhaft laufenden Hilfsprozess (`nvidia-smi` oder PowerShell), damit nicht jede Sekunde ein neuer Prozess gestartet werden muss.
4. Der WireView Pro II wird jede Sekunde über USB (serieller Anschluss) abgefragt, ausschließlich mit Lesebefehlen.

## Lizenz

Der Ressourcenmonitor steht unter der [MIT-Lizenz](LICENSE): Nutzen, ändern und weitergeben ist erlaubt, solange der Lizenztext dabei bleibt. Die Nutzung erfolgt ohne Gewähr.

Verwendete Software anderer Autoren:

| Software | Lizenz | Verwendung |
|----------|--------|------------|
| [WireViewPro2-Python](https://github.com/ElmorLabs-ThermalGrizzly/WireViewPro2-Python) | MIT | Vorlage für das Protokoll des WireView Pro II |
| [psutil](https://github.com/giampaolo/psutil) | BSD-3-Clause | Systemwerte auslesen |
| [pyserial](https://github.com/pyserial/pyserial) | BSD-3-Clause | WireView Pro II über USB auslesen |

Die Lizenztexte stehen in [THIRD-PARTY-LICENSES.txt](THIRD-PARTY-LICENSES.txt). Das ZIP für Windows enthält zusätzlich Python und dessen Bibliotheken; deren Lizenztexte liegen dort im Ordner `LICENSES`.

Dies ist ein unabhängiges Projekt ohne Verbindung zu Thermal Grizzly oder ElmorLabs.
