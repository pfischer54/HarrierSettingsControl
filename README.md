# Harrier Settings Control

A PyQt5-based GUI application for controlling Harrier IP cameras via ONVIF DeviceIO and VISCA protocol.

## Features

- Connect to Harrier IP cameras via ONVIF DeviceIO
- Read and display current VISCA settings (latency-related)
- Apply low-latency preset configurations
- Toggle individual camera features including:
  - AE Mode
  - Slow Shutter
  - WDR (Wide Dynamic Range)
  - ACE (Auto Contrast Enhancement)
  - Defog
  - DNR (Digital Noise Reduction)
  - Stabilizer
  - Freeze

## Requirements

- Python 3.x
- PyQt5
- zeep
- requests

## Installation

```bash
pip install pyqt5 zeep requests
```

## Usage

Run the application:

```bash
python harrier_onvif_gui.py
```

1. Enter the camera IP address and port
2. Provide ONVIF credentials (username/password)
3. Click "Connect" to establish connection
4. Use the GUI to read current settings or apply low-latency presets
5. Toggle individual features as needed

## Author

Patrick Fischer (pfischer@hotmail.co.uk)

## License

See LICENSE file for details.
