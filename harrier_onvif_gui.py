#!/usr/bin/env python3
"""
Harrier IP – ONVIF DeviceIO + VISCA GUI controller
- Connect via ONVIF DeviceIO
- Read and display current VISCA settings (latency-related)
- Apply low-latency preset
- Toggle individual features

Dependencies:
    pip install pyqt5 zeep requests
"""

import sys
import time
from dataclasses import dataclass

from PyQt5 import QtWidgets, QtCore

from zeep import Client
from zeep.transports import Transport
from requests import Session
from requests.auth import HTTPDigestAuth


# ========================= VISCA / Harrier bits =========================

CAM_ADDR = 0x81  # Camera 1

def visca_addr(payload):
    """Prepend VISCA camera address (0x81)."""
    return bytes([CAM_ADDR] + list(payload))


@dataclass
class CamStatus:
    ae_mode: str = "Unknown"
    slow_shutter: str = "Unknown"
    wdr: str = "Unknown"
    ace: str = "Unknown"
    defog: str = "Unknown"
    dnr: str = "Unknown"
    stabilizer: str = "Unknown"
    freeze: str = "Unknown"
    shutter_raw: str = "Unknown"


# ========================= ONVIF DeviceIO client =========================

class DeviceIOViscaClient:
    def __init__(self, ip, port, user="", password="", log_cb=None):
        self.ip = ip
        self.port = port
        self.user = user
        self.password = password
        self.log_cb = log_cb or (lambda msg: None)

        self.device_client = None
        self.deviceio_client = None
        self.deviceio_tf = None
        self.serial_token = None

    def log(self, msg):
        self.log_cb(msg)

    def _build_zeep_client(self, wsdl_url, xaddr, namespace, binding):
        session = Session()
        if self.user:
            session.auth = HTTPDigestAuth(self.user, self.password)
        transport = Transport(session=session, timeout=5)
        client = Client(wsdl=wsdl_url, transport=transport)
        service = client.create_service(
            f"{{{namespace}}}{binding}",
            xaddr
        )
        return client, service

    def connect(self):
        """
        Connect to Device Management and DeviceIO using ONVIF WSDL.
        NOTE: XAddrs may need tweaking depending on Harrier firmware.
        """
        # Device Management – used only as sanity check here.
        dev_wsdl = "https://www.onvif.org/ver10/device/wsdl/devicemgmt.wsdl"
        dev_xaddr = f"http://{self.ip}:{self.port}/onvif/device_service"
        dev_ns = "http://www.onvif.org/ver10/device/wsdl"
        dev_binding = "DeviceBinding"

        self.log(f"Connecting DeviceManagement at {dev_xaddr}")
        dev_client, dev_service = self._build_zeep_client(
            dev_wsdl, dev_xaddr, dev_ns, dev_binding
        )
        self.device_client = (dev_client, dev_service)

        # DeviceIO – this is where we send VISCA via serial bridge.
        dio_wsdl = "https://www.onvif.org/ver10/deviceio.wsdl"
        # XAddr: on many cameras DeviceIO shares device_service base;
        # if this fails, try a different path (e.g. /onvif/device_io).
        dio_xaddr = f"http://{self.ip}:{self.port}/onvif/device_service"
        dio_ns = "http://www.onvif.org/ver10/deviceIO/wsdl"
        dio_binding = "DeviceIOBinding"

        self.log(f"Connecting DeviceIO at {dio_xaddr}")
        dio_client, dio_service = self._build_zeep_client(
            dio_wsdl, dio_xaddr, dio_ns, dio_binding
        )
        self.deviceio_client = dio_service
        self.deviceio_tf = dio_client.type_factory(dio_ns)

        # Get serial ports
        self.log("Querying serial ports via DeviceIO.GetSerialPorts()")
        ports = self.deviceio_client.GetSerialPorts()
        if not ports:
            raise RuntimeError("No ONVIF DeviceIO serial ports reported by camera")

        self.log("Available ONVIF serial ports:")
        for p in ports:
            self.log(f"  token={p.token}, baud={getattr(p, 'BaudRate', 'n/a')}")

        # Assume first serial port is the one bridged to the block camera
        self.serial_token = ports[0].token
        self.log(f"Using serial port token: {self.serial_token}")

    def send_visca(self, cmd_bytes, timeout="PT0M2S"):
        """
        Send VISCA bytes and print any reply.
        """
        if not self.deviceio_client or not self.serial_token:
            raise RuntimeError("DeviceIO not connected")

        self.log(f"SEND: {cmd_bytes.hex(' ')}")

        serial_data = self.deviceio_tf.SerialData(Binary=cmd_bytes)
        try:
            resp = self.deviceio_client.SendReceiveSerialCommand(
                Token=self.serial_token,
                SerialData=serial_data,
                TimeOut=timeout,
                DataLength="100",
                Delimiter=""
            )
        except Exception as e:
            self.log(f"Error in SendReceiveSerialCommand: {e}")
            return b""

        data = b""
        if resp and hasattr(resp, "Binary") and resp.Binary is not None:
            data = resp.Binary
            self.log(f"RECV: {data.hex(' ')}")
        else:
            self.log("RECV: <no data>")
        return data

    # ---------- High-level VISCA helpers ----------

    # AE Mode (Full Auto / Manual)
    def set_ae_manual(self):
        # 8x 01 04 39 03 FF
        self.send_visca(visca_addr([0x01, 0x04, 0x39, 0x03, 0xFF]))

    def set_ae_auto(self):
        # 8x 01 04 39 00 FF
        self.send_visca(visca_addr([0x01, 0x04, 0x39, 0x00, 0xFF]))

    # Slow shutter (DSS) auto/off
    def set_slow_shutter(self, enable_auto: bool):
        # Auto: 8x 01 04 5A 02 FF
        # Off : 8x 01 04 5A 03 FF
        val = 0x02 if enable_auto else 0x03
        self.send_visca(visca_addr([0x01, 0x04, 0x5A, val, 0xFF]))

    # WDR
    def set_wdr(self, on: bool):
        # On : 8x 01 04 3D 02 FF
        # Off: 8x 01 04 3D 03 FF
        val = 0x02 if on else 0x03
        self.send_visca(visca_addr([0x01, 0x04, 0x3D, val, 0xFF]))

    # ACE
    def set_ace(self, on: bool):
        # On : 8x 01 04 1A 02 FF
        # Off: 8x 01 04 1A 03 FF
        val = 0x02 if on else 0x03
        self.send_visca(visca_addr([0x01, 0x04, 0x1A, val, 0xFF]))

    # Defog
    def set_defog(self, on: bool):
        # On : 8x 01 04 65 02 FF
        # Off: 8x 01 04 65 03 FF
        val = 0x02 if on else 0x03
        self.send_visca(visca_addr([0x01, 0x04, 0x65, val, 0xFF]))

    # DNR (0=Off, 1–3=Manual, 4=Auto)
    def set_dnr(self, level: int):
        if level < 0: level = 0
        if level > 4: level = 4
        self.send_visca(visca_addr([0x01, 0x04, 0x53, level, 0xFF]))

    # Stabilizer (DIS)
    def set_stabilizer(self, on: bool):
        # On : 8x 01 04 34 02 FF
        # Off: 8x 01 04 34 03 FF
        val = 0x02 if on else 0x03
        self.send_visca(visca_addr([0x01, 0x04, 0x34, val, 0xFF]))

    # Freeze
    def set_freeze(self, on: bool):
        # On : 8x 01 04 62 02 FF
        # Off: 8x 01 04 62 03 FF
        val = 0x02 if on else 0x03
        self.send_visca(visca_addr([0x01, 0x04, 0x62, val, 0xFF]))

    # Shutter direct position (p,q raw)
    def set_shutter_raw(self, p: int, q: int):
        # 8x 01 04 4A 00 00 0p 0q FF
        self.send_visca(visca_addr([0x01, 0x04, 0x4A, 0x00, 0x00,
                                    p & 0xFF, q & 0xFF, 0xFF]))

    # Bulk low-latency preset
    def apply_low_latency_preset(self):
        self.log("Applying low-latency preset")
        self.set_ae_manual()
        self.set_slow_shutter(False)
        self.set_wdr(False)
        self.set_ace(False)
        self.set_defog(False)
        self.set_dnr(0)
        self.set_stabilizer(False)
        self.set_freeze(False)

    # ---------- VISCA inquiries → CamStatus ----------

    def _inq_simple_flag(self, payload, mapping):
        """
        Send an inquiry and map the single status byte to a string.
        mapping: dict(byte_val -> string)
        Returns mapped string or 'Unknown'.
        """
        resp = self.send_visca(visca_addr(payload), timeout="PT0M2S")
        if len(resp) < 5:
            return "Unknown"
        # Response format: y0 50 ... <value> FF or similar
        val = resp[-2]
        return mapping.get(val, f"Unknown(0x{val:02X})")

    def read_status(self) -> CamStatus:
        st = CamStatus()
        self.log("Reading current settings via VISCA inquiries...")

        # AE mode: 8x 09 04 39 FF → y0 50 00/03 FF
        st.ae_mode = self._inq_simple_flag(
            [0x09, 0x04, 0x39, 0xFF],
            {
                0x00: "Full Auto",
                0x03: "Manual",
                0x0A: "Shutter Priority",
                0x0B: "Iris Priority",
                0x0D: "Bright"
            }
        )

        # Slow shutter mode: 8x 09 04 5A FF → 02/03
        st.slow_shutter = self._inq_simple_flag(
            [0x09, 0x04, 0x5A, 0xFF],
            {
                0x02: "Auto",
                0x03: "Off",
            }
        )

        # WDR: 8x 09 04 3D FF → 02 (On) / 03 (Off)
        st.wdr = self._inq_simple_flag(
            [0x09, 0x04, 0x3D, 0xFF],
            {
                0x02: "On",
                0x03: "Off",
            }
        )

        # ACE: 8x 09 04 1A FF → 02/03
        st.ace = self._inq_simple_flag(
            [0x09, 0x04, 0x1A, 0xFF],
            {
                0x02: "On",
                0x03: "Off",
            }
        )

        # Defog: 8x 09 04 65 FF → 02/03
        st.defog = self._inq_simple_flag(
            [0x09, 0x04, 0x65, 0xFF],
            {
                0x02: "On",
                0x03: "Off",
            }
        )

        # DNR: 8x 09 04 53 FF → p
        resp_dnr = self.send_visca(visca_addr([0x09, 0x04, 0x53, 0xFF]))
        if len(resp_dnr) >= 5:
            val = resp_dnr[-2]
            st.dnr = {
                0x00: "Off",
                0x01: "Manual 1",
                0x02: "Manual 2",
                0x03: "Manual 3",
                0x04: "Auto",
            }.get(val, f"Unknown(0x{val:02X})")

        # Stabilizer: 8x 09 04 34 FF → 02/03/00
        st.stabilizer = self._inq_simple_flag(
            [0x09, 0x04, 0x34, 0xFF],
            {
                0x02: "On",
                0x03: "Off",
                0x00: "Hold",
            }
        )

        # Freeze: 8x 09 04 62 FF → 02/03
        st.freeze = self._inq_simple_flag(
            [0x09, 0x04, 0x62, 0xFF],
            {
                0x02: "On",
                0x03: "Off",
            }
        )

        # Shutter position: 8x 09 04 4A FF → 00 00 0p 0q
        resp_sh = self.send_visca(visca_addr([0x09, 0x04, 0x4A, 0xFF]))
        if len(resp_sh) >= 7:
            p = resp_sh[-3]
            q = resp_sh[-2]
            st.shutter_raw = f"{p:02X} {q:02X}"
        else:
            st.shutter_raw = "Unknown"

        return st


# ========================= Qt GUI =========================

class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Harrier IP ONVIF/VISCA Control – Low-Latency Lab")
        self.resize(800, 600)

        self.client = None

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)

        # --- Connection panel ---
        conn_group = QtWidgets.QGroupBox("Connection")
        conn_layout = QtWidgets.QHBoxLayout(conn_group)

        self.ip_edit = QtWidgets.QLineEdit("192.168.1.100")
        self.port_edit = QtWidgets.QLineEdit("8000")
        self.user_edit = QtWidgets.QLineEdit("")
        self.pass_edit = QtWidgets.QLineEdit("")
        self.pass_edit.setEchoMode(QtWidgets.QLineEdit.Password)

        conn_layout.addWidget(QtWidgets.QLabel("IP:"))
        conn_layout.addWidget(self.ip_edit)
        conn_layout.addWidget(QtWidgets.QLabel("Port:"))
        conn_layout.addWidget(self.port_edit)
        conn_layout.addWidget(QtWidgets.QLabel("User:"))
        conn_layout.addWidget(self.user_edit)
        conn_layout.addWidget(QtWidgets.QLabel("Password:"))
        conn_layout.addWidget(self.pass_edit)

        self.connect_btn = QtWidgets.QPushButton("Connect & Read Settings")
        self.connect_btn.clicked.connect(self.on_connect)

        conn_layout.addWidget(self.connect_btn)

        layout.addWidget(conn_group)

        # --- Status panel ---
        status_group = QtWidgets.QGroupBox("Current Camera Settings")
        status_form = QtWidgets.QFormLayout(status_group)

        self.lbl_ae = QtWidgets.QLabel("—")
        self.lbl_ss = QtWidgets.QLabel("—")
        self.lbl_wdr = QtWidgets.QLabel("—")
        self.lbl_ace = QtWidgets.QLabel("—")
        self.lbl_defog = QtWidgets.QLabel("—")
        self.lbl_dnr = QtWidgets.QLabel("—")
        self.lbl_stab = QtWidgets.QLabel("—")
        self.lbl_freeze = QtWidgets.QLabel("—")
        self.lbl_shutter = QtWidgets.QLabel("—")

        status_form.addRow("AE Mode:", self.lbl_ae)
        status_form.addRow("Slow Shutter:", self.lbl_ss)
        status_form.addRow("WDR:", self.lbl_wdr)
        status_form.addRow("ACE:", self.lbl_ace)
        status_form.addRow("Defog:", self.lbl_defog)
        status_form.addRow("DNR:", self.lbl_dnr)
        status_form.addRow("Stabilizer:", self.lbl_stab)
        status_form.addRow("Freeze:", self.lbl_freeze)
        status_form.addRow("Shutter (raw):", self.lbl_shutter)

        layout.addWidget(status_group)

        # --- Controls panel ---
        ctrl_group = QtWidgets.QGroupBox("Controls")
        ctrl_layout = QtWidgets.QGridLayout(ctrl_group)

        self.btn_low_lat = QtWidgets.QPushButton("Apply Low-Latency Preset")
        self.btn_low_lat.clicked.connect(self.on_apply_low_latency)

        self.btn_ae_auto = QtWidgets.QPushButton("AE: Auto")
        self.btn_ae_manual = QtWidgets.QPushButton("AE: Manual")
        self.btn_ss_toggle = QtWidgets.QPushButton("Toggle Slow Shutter Auto/Off")
        self.btn_wdr_toggle = QtWidgets.QPushButton("Toggle WDR")
        self.btn_ace_toggle = QtWidgets.QPushButton("Toggle ACE")
        self.btn_defog_toggle = QtWidgets.QPushButton("Toggle Defog")
        self.btn_dnr_off = QtWidgets.QPushButton("DNR Off")
        self.btn_dnr_auto = QtWidgets.QPushButton("DNR Auto")
        self.btn_stab_toggle = QtWidgets.QPushButton("Toggle Stabilizer")
        self.btn_freeze_toggle = QtWidgets.QPushButton("Toggle Freeze")

        self.btn_ae_auto.clicked.connect(self.on_ae_auto)
        self.btn_ae_manual.clicked.connect(self.on_ae_manual)
        self.btn_ss_toggle.clicked.connect(self.on_ss_toggle)
        self.btn_wdr_toggle.clicked.connect(self.on_wdr_toggle)
        self.btn_ace_toggle.clicked.connect(self.on_ace_toggle)
        self.btn_defog_toggle.clicked.connect(self.on_defog_toggle)
        self.btn_dnr_off.clicked.connect(self.on_dnr_off)
        self.btn_dnr_auto.clicked.connect(self.on_dnr_auto)
        self.btn_stab_toggle.clicked.connect(self.on_stab_toggle)
        self.btn_freeze_toggle.clicked.connect(self.on_freeze_toggle)

        row = 0
        ctrl_layout.addWidget(self.btn_low_lat, row, 0, 1, 3)
        row += 1
        ctrl_layout.addWidget(self.btn_ae_auto, row, 0)
        ctrl_layout.addWidget(self.btn_ae_manual, row, 1)
        row += 1
        ctrl_layout.addWidget(self.btn_ss_toggle, row, 0, 1, 2)
        row += 1
        ctrl_layout.addWidget(self.btn_wdr_toggle, row, 0)
        ctrl_layout.addWidget(self.btn_ace_toggle, row, 1)
        ctrl_layout.addWidget(self.btn_defog_toggle, row, 2)
        row += 1
        ctrl_layout.addWidget(self.btn_dnr_off, row, 0)
        ctrl_layout.addWidget(self.btn_dnr_auto, row, 1)
        row += 1
        ctrl_layout.addWidget(self.btn_stab_toggle, row, 0)
        ctrl_layout.addWidget(self.btn_freeze_toggle, row, 1)

        layout.addWidget(ctrl_group)

        # --- Raw shutter & raw VISCA ---
        extra_group = QtWidgets.QGroupBox("Advanced / Raw")
        extra_layout = QtWidgets.QHBoxLayout(extra_group)

        self.shutter_p = QtWidgets.QLineEdit("00")
        self.shutter_q = QtWidgets.QLineEdit("0A")
        self.btn_set_shutter = QtWidgets.QPushButton("Set Shutter Raw (p,q hex)")

        self.raw_visca_edit = QtWidgets.QLineEdit("81 01 04 3D 03 FF")
        self.btn_send_raw = QtWidgets.QPushButton("Send Raw VISCA")

        self.btn_set_shutter.clicked.connect(self.on_set_shutter)
        self.btn_send_raw.clicked.connect(self.on_send_raw)

        extra_layout.addWidget(QtWidgets.QLabel("Shutter p:"))
        extra_layout.addWidget(self.shutter_p)
        extra_layout.addWidget(QtWidgets.QLabel("q:"))
        extra_layout.addWidget(self.shutter_q)
        extra_layout.addWidget(self.btn_set_shutter)
        extra_layout.addSpacing(30)
        extra_layout.addWidget(QtWidgets.QLabel("Raw VISCA:"))
        extra_layout.addWidget(self.raw_visca_edit)
        extra_layout.addWidget(self.btn_send_raw)

        layout.addWidget(extra_group)

        # --- Log window ---
        self.log_edit = QtWidgets.QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        layout.addWidget(self.log_edit, 1)

        self._cached_status = CamStatus()

    # ---------- Logging ----------
    def log(self, msg):
        self.log_edit.appendPlainText(msg)
        # Auto-scroll
        self.log_edit.verticalScrollBar().setValue(
            self.log_edit.verticalScrollBar().maximum()
        )

    # ---------- Connection & status ----------
    def on_connect(self):
        ip = self.ip_edit.text().strip()
        port = int(self.port_edit.text().strip() or "8000")
        user = self.user_edit.text().strip()
        pwd = self.pass_edit.text().strip()

        self.log(f"Connecting to {ip}:{port}")
        try:
            self.client = DeviceIOViscaClient(ip, port, user, pwd, log_cb=self.log)
            self.client.connect()
            self.log("Connected. Reading current settings...")
            self.read_and_update_status()
            QtWidgets.QMessageBox.information(self, "Connected", "Connected and settings read.")
        except Exception as e:
            self.log(f"Connection error: {e}")
            QtWidgets.QMessageBox.critical(self, "Error", str(e))

    def read_and_update_status(self):
        if not self.client:
            return
        st = self.client.read_status()
        self._cached_status = st
        self.lbl_ae.setText(st.ae_mode)
        self.lbl_ss.setText(st.slow_shutter)
        self.lbl_wdr.setText(st.wdr)
        self.lbl_ace.setText(st.ace)
        self.lbl_defog.setText(st.defog)
        self.lbl_dnr.setText(st.dnr)
        self.lbl_stab.setText(st.stabilizer)
        self.lbl_freeze.setText(st.freeze)
        self.lbl_shutter.setText(st.shutter_raw)

    # ---------- Button handlers (bulk & individual) ----------
    def _ensure_client(self):
        if not self.client:
            QtWidgets.QMessageBox.warning(self, "Not connected", "Connect to the camera first.")
            return False
        return True

    def on_apply_low_latency(self):
        if not self._ensure_client():
            return
        self.client.apply_low_latency_preset()
        self.read_and_update_status()

    def on_ae_auto(self):
        if not self._ensure_client():
            return
        self.client.set_ae_auto()
        self.read_and_update_status()

    def on_ae_manual(self):
        if not self._ensure_client():
            return
        self.client.set_ae_manual()
        self.read_and_update_status()

    def on_ss_toggle(self):
        if not self._ensure_client():
            return
        # Toggle based on cached status
        current = self._cached_status.slow_shutter
        enable_auto = (current != "Auto")
        self.client.set_slow_shutter(enable_auto)
        self.read_and_update_status()

    def on_wdr_toggle(self):
        if not self._ensure_client():
            return
        on = (self._cached_status.wdr != "On")
        self.client.set_wdr(on)
        self.read_and_update_status()

    def on_ace_toggle(self):
        if not self._ensure_client():
            return
        on = (self._cached_status.ace != "On")
        self.client.set_ace(on)
        self.read_and_update_status()

    def on_defog_toggle(self):
        if not self._ensure_client():
            return
        on = (self._cached_status.defog != "On")
        self.client.set_defog(on)
        self.read_and_update_status()

    def on_dnr_off(self):
        if not self._ensure_client():
            return
        self.client.set_dnr(0)
        self.read_and_update_status()

    def on_dnr_auto(self):
        if not self._ensure_client():
            return
        self.client.set_dnr(4)
        self.read_and_update_status()

    def on_stab_toggle(self):
        if not self._ensure_client():
            return
        on = (self._cached_status.stabilizer != "On")
        self.client.set_stabilizer(on)
        self.read_and_update_status()

    def on_freeze_toggle(self):
        if not self._ensure_client():
            return
        on = (self._cached_status.freeze != "On")
        self.client.set_freeze(on)
        self.read_and_update_status()

    def on_set_shutter(self):
        if not self._ensure_client():
            return
        try:
            p = int(self.shutter_p.text().strip(), 16)
            q = int(self.shutter_q.text().strip(), 16)
        except ValueError:
            QtWidgets.QMessageBox.warning(self, "Input error", "Enter shutter p and q as hex bytes.")
            return
        self.client.set_shutter_raw(p, q)
        self.read_and_update_status()

    def on_send_raw(self):
        if not self._ensure_client():
            return
        text = self.raw_visca_edit.text().strip()
        try:
            parts = text.replace("0x", "").split()
            data = bytes(int(x, 16) for x in parts)
        except ValueError:
            QtWidgets.QMessageBox.warning(self, "Input error", "Enter raw VISCA bytes as hex.")
            return
        self.client.send_visca(data)
        self.read_and_update_status()


# ========================= main =========================

def main():
    app = QtWidgets.QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

