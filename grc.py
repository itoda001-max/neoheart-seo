"""Read-only migration for the observed GRC SWLPACK v2 / CArray v9 variant."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
import struct

from core import site_url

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


def item_text(data, offset):
    length = data[offset]
    end = offset + 1 + length
    text = data[offset + 1:end].decode("cp932")
    if end > len(data) or any(ord(ch) < 32 for ch in text):
        raise ValueError("不正な項目文字列")
    return text, end


def decode_items(data):
    if not data.startswith(b"SWLSTRM\x09CArray\x00") or len(data) < 50:
        raise ValueError("対応するGRC主データ形式ではありません。")
    key = data[15:19]
    total = sum(key) & 255
    payload = data[19:].translate(decoder(*(((byte ^ total) + total) & 255 for byte in key)))
    if not payload.startswith(b"\x17\x03GRC"):
        raise ValueError("GRC主データの形式を確認できません。")
    rows = {}
    for match in re.finditer(rb"\x3f(.{4})", payload, re.S):
        item_id = int.from_bytes(match[1], "little")
        if not 1 <= item_id <= 10_000_000:
            continue
        offset = match.end()
        try:
            site, offset = item_text(payload, offset)
            if not site or payload[offset+1:offset+8] not in (b"http://", b"https:/"):
                continue
            url, offset = item_text(payload, offset)
            site_url(url)
            query, offset = item_text(payload, offset)
            created, modified = struct.unpack_from("<II", payload, offset)
            if not all(946684800 <= x < 4102444800 for x in (created, modified)):
                continue
            if modified < created:
                continue
        except (ValueError, IndexError, struct.error):
            continue
        row = (site, url, query, "")
        if item_id in rows and rows[item_id] != row:
            raise ValueError("同じGRC項目IDに異なる内容があり、自動取込を停止しました。")
        rows[item_id] = row
    if not rows:
        raise ValueError("対応するGRC登録項目を確認できませんでした。")
    return tuple(row for row in rows.values() if row[2]), sum(not r[2] for r in rows.values())


def inspect(path):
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
    items, blank = decode_items(main)
    return Preview(sha256(raw).hexdigest(), header[2], files, folders, items, blank)

