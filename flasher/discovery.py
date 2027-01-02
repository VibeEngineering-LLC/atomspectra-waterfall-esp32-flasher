"""IP discovery after a successful flash. Never forward UART text."""
from __future__ import annotations

from ipaddress import IPv4Address
import re
import socket
from threading import Event, Lock, Thread
from time import monotonic

import serial

from .projects import W38

RADEX = {"radex-usb", "radex-gateway"}
# Radex v1.14.6 improv_serial.c: GET_CURRENT_STATE is 03, not IDENTIFY (02).
GET_STATE = bytes.fromhex("494d50524f56 01 03 02 0300 e6 0a")


def base_mac(line: str) -> str | None:
    match = re.fullmatch(r"(?:BASE )?MAC: ((?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2})", line)
    if match:
        mac = match[1].replace(":", "").lower()
        if int(mac, 16) and not int(mac[:2], 16) & 1:
            return mac
    return None


def valid_ip(value: str) -> bool:
    try:
        ip = IPv4Address(value)
    except ValueError:
        return False
    return (0 < ip.packed[0] < 224 and not ip.is_loopback
            and not ip.is_link_local and not ip.is_reserved)


def reports(chunks, w38=False):
    # Keep a bounded prefix. Never interpret a valid-looking tail of a long line.
    pending = b""
    for chunk in chunks:
        *lines, tail = (pending + chunk).split(b"\n")
        pending = tail[:64]
        for raw in lines:
            line = raw.removesuffix(b"\r")
            match = re.fullmatch(rb"ASNET/1 (WIFI|LAN) (DOWN|[0-9.]{7,15})", line)
            if match:
                iface, value = (part.decode("ascii") for part in match.groups())
                if value == "DOWN":
                    yield iface, None
                    continue
            elif w38 and (legacy := re.fullmatch(rb"BLE IP STA ([0-9.]{7,15})", line)):
                iface, value = "WIFI", legacy[1].decode("ascii")
            else:
                continue
            if valid_ip(value):
                yield iface, value


class ImprovReply:
    """One GET_CURRENT_STATE exchange. Binary payload and checksum may contain LF."""
    def __init__(self):
        self.buffer = b""
        self.connected = False

    def feed(self, chunk):
        self.buffer += chunk
        while True:
            start = self.buffer.find(b"IMPROV")
            if start < 0:
                self.buffer = self.buffer[-5:]
                return None
            self.buffer = self.buffer[start:]
            if len(self.buffer) < 9:
                return None
            length = self.buffer[8]
            size = 11 + length
            if len(self.buffer) < size:
                return None
            frame = self.buffer[:size]
            self.buffer = self.buffer[size:]
            connected, self.connected = self.connected, False
            if (frame[6] != 1 or frame[-1] != 10 or sum(frame[:-2]) % 256 != frame[-2]):
                continue
            payload = frame[9:-2]
            if frame[7] == 1:
                self.connected = payload == b"\x04"
            elif (connected and frame[7] == 4 and 18 <= length <= 26
                  and payload[:3] == bytes((3, length - 2, length - 3))):
                match = re.fullmatch(rb"http://([0-9.]{7,15})/", payload[3:])
                if match and valid_ip(ip := match[1].decode("ascii")):
                    return ip


class Search:
    """One session owns its port and snapshot. Late resolver results stay local."""
    def __init__(self, port, mac, profile):
        self._stop = Event()
        self._lock = Lock()
        self._values = {}
        self._offline = False
        self.deadline = monotonic() + 60
        self._reader = Thread(target=self._listen, args=(port, profile), daemon=True)
        self._reader.start()
        if mac and profile not in RADEX:
            try:
                Thread(target=self._resolve, args=(mac,), daemon=True).start()
            except RuntimeError:
                pass  # No optional resolver thread. The UART reader still owns the port.

    def snapshot(self):
        with self._lock:
            return self._values.copy(), self._offline

    def stop(self):
        self._stop.set()
        self._reader.join(0.2)
        return not self._reader.is_alive()

    def _active(self):
        return not self._stop.is_set() and monotonic() < self.deadline

    def _chunks(self, port):
        while self._active():
            chunk = port.read(1024)
            if chunk and self._active():
                yield chunk

    def _radex(self, port):
        next_query = 0
        while self._active():
            if monotonic() >= next_query:
                reply = ImprovReply()
                if port.write(GET_STATE) != len(GET_STATE):
                    raise OSError("incomplete state request")
                next_query = monotonic() + 5
            if (ip := reply.feed(port.read(1024))) and self._active():
                with self._lock:
                    self._values["WIFI"] = (ip, "COM")
                    self.deadline = monotonic()
                return

    def _listen(self, port, profile):
        while self._active():
            try:
                uart = serial.Serial(port=None, baudrate=115200, bytesize=8, parity="N",
                                     stopbits=1, timeout=0.05, write_timeout=0.1)
                try:
                    uart.dtr = uart.rts = False
                    uart.port = port
                    if not self._active():
                        return
                    uart.open()
                    with self._lock:
                        self._offline = False
                    if profile in RADEX:
                        return self._radex(uart)
                    for iface, ip in reports(self._chunks(uart), profile == W38):
                        with self._lock:
                            self._values[iface] = (ip, "COM")
                finally:
                    uart.close()
            except (OSError, ValueError):
                with self._lock:
                    self._offline = True
                self._stop.wait(1)

    def _resolve(self, mac):
        # The system resolver may block beyond cancellation. It never owns COM.
        while self._active() and not self._stop.wait(5):
            for iface in ("WIFI", "LAN"):
                if not self._active():
                    return
                with self._lock:
                    if self._values.get(iface, (None, None))[1] == "COM":
                        continue
                try:
                    name = f"as-{mac}-{iface.lower()}.local."
                    answers = socket.getaddrinfo(name, None, socket.AF_INET)
                except OSError:
                    continue
                ips = {row[4][0] for row in answers if valid_ip(row[4][0])}
                if self._active():
                    with self._lock:
                        if self._values.get(iface, (None, None))[1] == "COM":
                            continue
                        if len(ips) == 1:
                            self._values[iface] = (ips.pop(), "mDNS")
                        else:
                            self._values.pop(iface, None)
