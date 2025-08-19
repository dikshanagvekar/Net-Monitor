# NetMonitor

NetMonitor is a lightweight network monitoring tool for Windows, built with Python and PyQt. It displays real-time upload/download speeds, daily usage, and Wi-Fi signal info. Optional graphs are provided via PyQtGraph.

---

## Features

- Real-time monitoring of network upload/download speeds
- Daily and session usage tracking
- Displays connected Wi-Fi SSID and signal strength
- Optional PyQtGraph live charts
- Compact and regular UI modes
- CSV logging for historical data
- System tray icon with quick access

---
## Requirements

- Python 3.9+
- [PyQt5](https://pypi.org/project/PyQt5/) or [PyQt6](https://pypi.org/project/PyQt6/)
- [psutil](https://pypi.org/project/psutil/)
- Optional: [pyqtgraph](https://pypi.org/project/pyqtgraph/) for graphs

Install dependencies via:

```bash
pip install -r requirements.txt

###Running from Source

1) Clone the repository:
git clone https://github.com/<username>/NetMonitor.git
cd NetMonitor

2) Install dependencies:
pip install -r requirements.txt

3) Run the app:
python main.py

###Building Executable (Windows)
NetMonitor can be packaged as a standalone EXE using PyInstaller:
(pyinstaller --onefile --noconsole --icon=assets/netmonitor.ico main.py)
The output will appear in dist/netmonitor.exe.

Optional: Use the provided Inno Setup script (NetMonitorInstaller.iss) to create an installer.

Author:-
Diksha Nagavekar
