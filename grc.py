"""Read-only migration for the observed GRC SWLPACK v2 / CArray v9 variant."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from grc_history import decode_catalog

MAX_BYTES = 128 * 1024 * 1024


def decoder(first, second, third, fourth):
    return bytes(
        (((((byte - fourth) & 255) ^ third) - second) & 255) ^ first
        for byte in range(256)
    )


class Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.offset = 0

    def take(self, size):
        end = self.offset + size
        if size < 0 or end > len(self.data):
            raise ValueError("DATが途中で切れているか長さ情報が不正です。")
        part = self.data[self.offset:end]
        self.offset = end
        return part

    def number(self, size=4):
        return int.from_bytes(self.take(size), "little")

    def expect(self, signature):
        if self.take(len(signature)) != signature:
            raise ValueError("DAT内の区切りが一致しません。")

    def string(self):
        length = self.number()
        if length > 4096:
            raise ValueError("DAT内の文字列が長すぎます。")
        return bytes(self.take(length)).decode("cp932")


def checksum(data):
    result = 0
    for byte in data:
        result = (result * 3 + (result >> 1) + byte) & 0xFFFFFFFF
    return result


@dataclass(frozen=True)
class Preview:
    digest: str
    version: str
    files: int
    folders: int
    items: tuple
    without_keyword: int
    file_name: str
    main_digest: str
    series: tuple
    skipped_types: int
    unknown_items: int
    point_count: int


def decode_payload(data):
    if not data.startswith(b"SWLSTRM\x09CArray\x00") or len(data) < 50:
        raise ValueError("対応するGRC主データ形式ではありません。")
    key = data[15:19]
    total = sum(key) & 255
    return data[19:].translate(decoder(*(((byte ^ total) + total) & 255 for byte in key)))


def inspect(path, decoded_cache=None):
    with Path(path).open("rb") as file:
        raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES or not raw.startswith(b"SWLPACK"):
        raise ValueError("SWLPACK形式のGRC引越しDATを指定してください（128 MiBまで）。")
    reader = Reader(raw[7:].translate(decoder(0x50, 0x41, 0x43, 0x4B)))
    if reader.number(1) != 2:
        raise ValueError("対応していないSWLPACK版です。")
    header = reader.string().split(",")
    if len(header) < 3 or header[:2] != ["1", "GRC"]:
        raise ValueError("GRCの移転ファイルを確認できません。")
    reader.string()
    count, total = reader.number(), reader.number(8)
    if not 1 <= count <= 10000 or total > MAX_BYTES:
        raise ValueError("DATの件数または容量が対応範囲を超えています。")
    files = folders = consumed = 0
    main = None
    seen = set()
    for _ in range(count):
        reader.expect(b"PCKFS")
        kind = reader.number(1)
        name = reader.string().replace("\\", "/").casefold()
        if name in seen:
            raise ValueError("DAT内に同名の項目があります。")
        seen.add(name)
        reader.take(8)
        if kind == ord("F"):
            files += 1
            length = reader.number()
            payload = reader.take(length)
            consumed += length
            expected = reader.number()
            if checksum(payload) != expected:
                raise ValueError("DAT内ファイルの検査値が一致しません。")
            if name == "grc.dat":
                main = bytes(payload)
        elif kind == ord("D"):
            folders += 1
        else:
            raise ValueError("DAT内の項目種別を確認できません。")
        reader.expect(b"PCKFE")
    reader.expect(b"PCKFZ")
    if main is None or consumed != total or reader.offset != len(reader.data):
        raise ValueError("DAT全体の件数・容量を確認できません。")
    main_digest = sha256(main).hexdigest()
    decoded = decoded_cache.get(main_digest) if decoded_cache is not None else None
    if decoded is None:
        decoded = decode_catalog(decode_payload(main))
        if decoded_cache is not None:
            decoded_cache[main_digest] = decoded
    items, blank, series, skipped, unknown, points = decoded
    return Preview(sha256(raw).hexdigest(), header[2], files, folders, items, blank,
                   Path(path).name, main_digest, series, skipped, unknown, points)


def inspect_many(paths):
    decoded_cache = {}
    return tuple(inspect(path, decoded_cache) for path in paths)

