import pytest

from flasher import discovery as d


def test_reports():
    chunks = [b"ASNET/1 WIFI 192.0.", b"2.1\r", b"\nASNET/1 LAN 192.0.2.2\n",
              b"ASNET/1 WIFI DOWN\nASNET/1 LAN 192.0.2.3\nASNET/1 LAN DOWN"]
    assert list(d.reports(chunks)) == [
        ("WIFI", "192.0.2.1"), ("LAN", "192.0.2.2"), ("WIFI", None), ("LAN", "192.0.2.3")]
    w38 = [b"BLE IP STA 198.51.100.1\r\n"]
    assert not list(d.reports(w38))
    assert list(d.reports(w38, True)) == [("WIFI", "198.51.100.1")]


def test_strict_lines():
    for prefix in (b"x" * 5000, b"\xff", b"\x00", b" ", b"LOG "):
        assert not list(d.reports([prefix, b"ASNET/1 LAN 192.0.2.2\n"]))
    assert not list(d.reports([b"ASNET/1 AP 192.0.2.1\nASNET/1 LAN DOWN \nBLE IP AP 192.0.2.1\n"], True))


@pytest.mark.parametrize("bad", ["0.0.0.0", "127.0.0.1", "224.0.0.1", "255.255.255.255",
                                 "169.254.1.1", "01.2.3.4", "256.0.0.1", "192.0.2.1:80",
                                 "192.0.2.1 ", "192.0.2.1\r\r", "192.0.2.1/"])
def test_bad_addresses(bad):
    assert not list(d.reports([f"ASNET/1 WIFI {bad}\n".encode()]))


def test_mac():
    for label in ("BASE MAC", "MAC"):
        assert d.base_mac(label + ": 02:ab:CD:00:11:22") == "02abcd001122"
    for line in ("MAC: 00:00:00:00:00:00", "MAC: ff:ff:ff:ff:ff:ff",
                 "MAC: 02:ab:CD:00:11:22:33:44", "BLE MAC: 02:ab:CD:00:11:22"):
        assert d.base_mac(line) is None


@pytest.mark.parametrize("late", [None, "203.0.113.4"])
def test_serial_wins_over_late_mdns(monkeypatch, late):
    monkeypatch.setattr(d.Search, "_listen", lambda *args: None)
    search = d.Search("MOCK", None, False)
    waits = iter([False, True])
    monkeypatch.setattr(search._stop, "wait", lambda _: next(waits))
    queries = []

    def resolve(name, port, family):
        queries.append(name)
        if name.endswith("-wifi.local."):
            with search._lock:
                search._values["WIFI"] = (late, "COM")
        return [(family, None, None, None, ("203.0.113.5", 0))]

    monkeypatch.setattr(d.socket, "getaddrinfo", resolve)
    search._resolve("021234567890")
    assert queries == ["as-021234567890-wifi.local.", "as-021234567890-lan.local."]
    assert search.snapshot()[0] == {"WIFI": (late, "COM"), "LAN": ("203.0.113.5", "mDNS")}
    assert search.stop()


def frame(kind, payload):
    data = b"IMPROV" + bytes([1, kind, len(payload)]) + payload
    return data + bytes([sum(data) % 256, 10])


def reply(url=b"http://192.0.2.3/", command=3, total=0, size=0):
    return frame(4, bytes([command, len(url) + 1 + total, len(url) + size]) + url)


CONNECTED = frame(1, b"\x04")


def test_improv_frames_and_checksum():
    stream = b"log\n" + CONNECTED + b"wifi log\n" + reply()
    for split in range(len(stream)):
        decoder = d.ImprovReply()
        assert decoder.feed(stream[:split]) is None
        assert decoder.feed(stream[split:]) == "192.0.2.3"
    together = CONNECTED + reply()
    assert d.ImprovReply().feed(together) == "192.0.2.3"
    for index in range(len(together)):
        broken = bytearray(together)
        broken[index] ^= 1
        assert d.ImprovReply().feed(bytes(broken)) is None


@pytest.mark.parametrize("bad", [
    reply(), frame(1, b"\x02") + reply(), frame(1, b"\x04\x04") + reply(),
    CONNECTED + frame(1, b"\x02") + reply(), CONNECTED + reply(command=2),
    CONNECTED + reply(total=1), CONNECTED + reply(size=-1),
    CONNECTED + reply(b"http://127.0.0.1/"), CONNECTED + reply(b"http://192.0.2.3"),
    CONNECTED + reply(b"https://192.0.2.3/"), CONNECTED + reply(b"http://192.0.2.3/a"),
    CONNECTED + reply(b"http://x@192.0.2.3/"), CONNECTED + reply(b"http://192.0.2.3:80/"),
    CONNECTED + reply(b"http://host.local/"), CONNECTED + reply(b"http://192.0.2.\xff/"),
    CONNECTED + b"IP http://192.0.2.3/\n", frame(4, CONNECTED + reply()),
])
def test_reject_wrong_improv_exchange(bad):
    assert d.ImprovReply().feed(bad) is None


@pytest.mark.parametrize("profile", ["radex-usb", "radex-gateway", d.W38, "other"])
def test_profile_protocol(monkeypatch, profile):
    clock = [100]
    sent, resolved = [], []
    radex = profile in ("radex-usb", "radex-gateway")

    class Port:
        def __init__(self, **kwargs):
            self.reads = iter([b"ASNET/1 LAN 192.0.2.4\n", frame(1, b"\x02"), CONNECTED + reply()])

        def open(self):
            pass

        def write(self, data):
            sent.append((clock[0], data))
            return len(data)

        def read(self, size):
            clock[0] += 2.5
            return next(self.reads, b"")

        def close(self):
            pass

    monkeypatch.setattr(d, "monotonic", lambda: clock[0])
    monkeypatch.setattr(d.serial, "Serial", Port)
    monkeypatch.setattr(d.Search, "_resolve", lambda self, mac: resolved.append(mac))
    search = d.Search("MOCK", "021234567890" if radex else None, profile)
    search._reader.join(1)
    assert not search._reader.is_alive() and not resolved
    request = bytes.fromhex("494d50524f560103020300e60a")
    assert sent == ([(100, request), (105, request)] if radex else [])
    if radex:
        assert search.snapshot()[0] == {"WIFI": ("192.0.2.3", "COM")}
    else:
        assert search.snapshot()[0] == {"LAN": ("192.0.2.4", "COM")}
