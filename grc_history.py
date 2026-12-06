"""Verified layout of normal-search history in GRC CArray format 23.

Offsets refer to the GRC 5.68 executable, not offsets into a DAT.
The reader for item format 63 (0x5356CC) and the rank list (0x547A85)
describe the supported layout. Specialized item types are skipped.
"""
from dataclasses import dataclass
import re
import struct

from core import site_url

MIN_TIMESTAMP = 315532800  # 1980
MAX_TIMESTAMP = 4102444800  # 2100
MAX_ITEMS = 20_000
MAX_SERIES_POINTS = 200_000
MAX_TOTAL_POINTS = 2_000_000
ENGINE_NAMES = ("Google", "Yahoo! JAPAN", "Bing")


@dataclass(frozen=True)
class Series:
    item_id: int
    site: str
    url: str
    query: str
    points: tuple


def varint(reader, maximum=0xFFFFFFFF):
    value = 0
    for shift in range(0, 35, 7):
        byte = reader.number(1)
        value |= (byte & 127) << shift
        if byte < 128:
            if value <= maximum:
                return value
            break
    raise ValueError("GRC内部の可変長整数が対応範囲外です。")


def text_bytes(reader):
    return bytes(reader.take(varint(reader, 1024 * 1024)))


def skip_text(reader, count=1):
    for _ in range(count):
        reader.take(varint(reader, 1024 * 1024))


def vector_count(reader, maximum=MAX_SERIES_POINTS):
    version = reader.number(1)
    if version == 2:
        return varint(reader, maximum)
    if version == 1:
        count = reader.number()
        if count <= maximum:
            return count
    raise ValueError("GRC内部の配列形式が対応範囲外です。")


def skip_shorts(reader):
    reader.take(2 * vector_count(reader))


def skip_url_dictionary(reader):
    # 0x4F7B60. The base URL dictionary has two compact numbers and text
    # per entry. Its auxiliary tables link URL parts by integer indices.
    version = reader.number(1)
    if version not in (1, 2):
        raise ValueError("GRCのURL辞書形式が対応範囲外です。")
    for _ in range(vector_count(reader)):
        reader.expect(b"\x01")
        varint(reader, 65535)
        varint(reader, 65535)
        skip_text(reader)
    for _ in range(3 if version == 1 else 4):
        for _ in range(vector_count(reader)):
            reader.expect(b"\x01")
            reader.take(4)
            varint(reader, 65535)


def fields_before_history(reader):
    # Up to and including the item kind (0x535782–0x535835).
    reader.expect(b"\x3f")
    item_id = reader.number()
    site, url, query = (text_bytes(reader).decode("cp932") for _ in range(3))
    if any(ord(char) < 32 for char in site + url + query):
        raise ValueError("GRCの項目文字列が不正です。")
    reader.take(8)
    skip_text(reader)
    reader.take(18)
    skip_text(reader, 3)
    kind = reader.number(1)
    return item_id, site, url, query, kind


def skip_rank_metadata(reader):
    # Remaining common metadata (0x53583D–0x535A96).
    reader.take(2)
    skip_text(reader, 9)
    reader.take(7)
    reader.expect(b"\x01")
    skip_shorts(reader)
    reader.take(8)
    layout = reader.number(1)
    if layout not in (3, 6):
        raise ValueError("GRCの計測条件形式が対応範囲外です。")
    reader.take(7 if layout == 3 else 5)
    reader.take(14)
    skip_url_dictionary(reader)
    reader.take(11)
    skip_text(reader)
    reader.take(8)
    skip_text(reader)
    reader.take(4)
    skip_shorts(reader)
    reader.take(13)


def read_rank_value(reader):
    # GRC stores the 16-bit signed rank biased by +2.
    value = varint(reader, 65535) - 2
    return value - 65536 if value > 32767 else value


def read_rank_points(reader):
    # 0x547CDC–0x547D05: v8 serializes three shorts following time_t.
    points = []
    for _ in range(vector_count(reader)):
        entry_version = reader.number(1)
        if entry_version not in (8, 11):
            raise ValueError(f"GRC順位履歴コード {entry_version} は未対応です。")
        stamp = reader.number()
        if not MIN_TIMESTAMP <= stamp < MAX_TIMESTAMP:
            raise ValueError("GRC順位履歴の計測時刻が対応範囲外です。")
        ranks = tuple(read_rank_value(reader) for _ in range(3))
        if any(rank < -2 or rank > 10000 for rank in ranks):
            raise ValueError("GRC順位履歴の順位が対応範囲外です。")
        points.append((stamp, *ranks))
    return tuple(points)


def candidate_offsets(payload):
    for match in re.finditer(rb"\x3f(.{4})", payload, re.S):
        item_id = int.from_bytes(match[1], "little")
        if not 1 <= item_id <= 10_000_000:
            continue
        # The catalog fields use adjacent length-prefixed strings, followed
        # by two timestamps. They also anchor history after specialized items.
        start = match.end()
        try:
            reader = _reader(payload, start)
            site = text_bytes(reader).decode("cp932")
            if not site or len(site) > 200:
                continue
            url = text_bytes(reader).decode("cp932")
            if not url.startswith(("http://", "https://")):
                continue
            site_url(url)
            query = text_bytes(reader).decode("cp932")
            if len(query) > 500 or any(ord(ch) < 32 for ch in site + url + query):
                continue
            created, modified = struct.unpack("<II", reader.take(8))
            if not MIN_TIMESTAMP <= created <= modified < MAX_TIMESTAMP:
                continue
        except (ValueError, struct.error):
            continue
        yield match.start()


def _reader(payload, position):
    # Late import keeps the envelope reader in one place.
    from grc import Reader
    reader = Reader(payload)
    reader.offset = position
    return reader


def decode_catalog(payload):
    if not payload.startswith(b"\x17\x03GRC") or len(payload) < 9:
        raise ValueError("GRC主データの形式を確認できません。")
    expected = int.from_bytes(payload[5:9], "little")
    if not 0 < expected <= MAX_ITEMS:
        raise ValueError("GRC主データの登録項目数が対応範囲を超えています。")
    offsets = list(candidate_offsets(payload))
    catalog, series, skipped, point_count = {}, [], 0, 0
    for index, position in enumerate(offsets):
        reader = _reader(payload, position)
        item_id, site, url, query, kind = fields_before_history(reader)
        if item_id in catalog:
            raise ValueError("同一のGRC項目IDが複数あり、履歴の取込を停止しました。")
        catalog[item_id] = (site, url, query, "")
        if kind != 0 or not query:
            skipped += 1
            continue
        skip_rank_metadata(reader)
        points = read_rank_points(reader)
        next_offset = offsets[index+1] if index+1 < len(offsets) else len(payload)
        if reader.offset > next_offset or payload[reader.offset:reader.offset+1] not in (b"\x3f", b"\0"):
            raise ValueError(f"GRC通常順位の境界を確認できません（項目 {item_id}）。")
        point_count += len(points)
        if point_count > MAX_TOTAL_POINTS:
            raise ValueError("順位履歴が一度に解析できる件数を超えています。")
        if points:
            series.append(Series(item_id, site, url, query, points))
    if not catalog or len(catalog) > expected:
        raise ValueError("GRC登録項目数と主データが一致しません。")
    items = tuple(row for row in catalog.values() if row[2])
    return (items, len(catalog) - len(items), tuple(series),
            skipped, expected - len(catalog), point_count)

