"""AtomFast F1 W38: signed factory image and Wi-Fi validation."""
from hashlib import sha256
import re
from struct import pack
from zlib import crc32

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

# W38 RC4 working bootloader + S1 partition table, then working signing key block.
BOOT_TABLE = "d90e5bcbef23e2aeb54ccfc34352cbecbcc7533c1255457c5abd061bb2eec255"
WORK_KEY = "3625bbd9b1ab39e9b5dc342bae2f59f50a1d28401952f1d0eb7013a673928a9d"


def validate_wifi(ssid: str, password: str) -> None:
    if not 1 <= len(ssid.encode("utf-8")) <= 32 or "\0" in ssid:
        raise ValueError("Имя сети должно занимать от 1 до 32 байт UTF-8 без нулевого байта.")
    if password and not re.fullmatch(r"[ -~]{8,63}|[0-9a-fA-F]{64}", password):
        raise ValueError("Допустимы 8–63 печатных символа ASCII или 64 шестнадцатеричных знака. "
                         "Для открытой сети оставьте пароль пустым.")


def _crc(data: bytes) -> bytes:
    value = 0xffffffff
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x82f63b78 if value & 1 else 0)
    return pack("<I", value ^ 0xffffffff)


def verify_factory(data: bytes) -> None:
    # NVS is the only mutable region. All other gaps must be erased.
    if not 0x41000 < len(data) <= 0x540000 or len(data) % 4096:
        raise ValueError("W38 factory size")
    if sha256(data[:0x9000]).hexdigest() != BOOT_TABLE:
        raise ValueError("W38 boot or S1 partition table")
    app = data[0x40000:]
    image, signature = app[:-4096], app[-4096:]
    if (image[80:112] != b"af-f1-s1-n32".ljust(32, b"\0")
            or signature[:4] != b"\xe7\x02\0\0"
            or signature[4:36] != sha256(image).digest()
            or sha256(signature[36:812]).hexdigest() != WORK_KEY
            or signature[1196:1200] != pack("<I", crc32(signature[:1196]))
            or signature[1200:] != bytes(16) + b"\xff" * (4096 - 1216)):
        raise ValueError("W38 app signature block")
    key = rsa.RSAPublicNumbers(int.from_bytes(signature[420:424], "little"),
                               int.from_bytes(signature[36:420], "little")).public_key()
    try:
        key.verify(signature[812:1196][::-1], image,
                   padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
    except InvalidSignature:
        raise ValueError("W38 app signature") from None
    # otadata::initial(slot 0, VALID) and update_log::initialize, S1 operation 0.
    digest = sha256(app).digest()
    ota = bytearray(pack("<I4sQ4sII", 1, b"M1S1", 0, _crc(digest), 0, 2))
    ota[20:24] = _crc(ota)
    ota += pack("<I", crc32(ota[:4], 0xffffffff))
    record = pack("<8s32sQQ4s32s32x", b"M1UJ01S1", b"af-f1-s1-n32", 1, 0, b"A\0\xff\0", digest)
    record += _crc(record) + b"M1UPDATE-COMMIT!"
    expected = bytearray(b"\xff" * (0x40000 - 0xf000))
    expected[0x1000:0x1000 + len(ota)] = ota
    expected[0x14000:0x14000 + len(record)] = record
    if data[0xf000:0x40000] != expected:
        raise ValueError("W38 initial data or application selection")
