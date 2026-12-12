"""Build small synthetic GRC SWLPACK v2 / format 23 archives for tests.

The writer mirrors grc.py and grc_history.py. It produces no real customer data.
"""
from grc import checksum, decoder


def _inverse(table):
    result = bytearray(256)
    for plain, coded in enumerate(table):
        result[coded] = plain
    return bytes(result)


def varint(value):
    out = bytearray()
    while True:
        byte = value & 127
        value >>= 7
        if value:
            out.append(byte | 128)
        else:
            out.append(byte)
            return bytes(out)


def text(value):
    data = value.encode("cp932")
    return varint(len(data)) + data


EMPTY_VECTOR = b"\x02\x00"


def normal_item(item_id, site, url, query, points, created=1_600_000_000):
    out = bytearray(b"\x3f" + item_id.to_bytes(4, "little"))
    out += text(site) + text(url) + text(query)
    out += created.to_bytes(4, "little") + created.to_bytes(4, "little")
    out += text("") + bytes(18) + text("") * 3
    out += b"\x00"  # normal search item
    out += bytes(2) + text("") * 9 + bytes(7) + b"\x01" + EMPTY_VECTOR
    out += bytes(8) + b"\x03" + bytes(7) + bytes(14)
    out += b"\x02" + EMPTY_VECTOR + EMPTY_VECTOR * 4  # URL dictionary v2
    out += bytes(11) + text("") + bytes(8) + text("") + bytes(4) + EMPTY_VECTOR + bytes(13)
    out += b"\x02" + varint(len(points))
    for stamp, *ranks in points:
        out += b"\x08" + stamp.to_bytes(4, "little")
        for rank in ranks:
            out += varint((rank + 2) & 0xFFFF)
    return bytes(out)


def special_item(item_id, site, url, query, created=1_600_000_000):
    out = bytearray(b"\x3f" + item_id.to_bytes(4, "little"))
    out += text(site) + text(url) + text(query)
    out += created.to_bytes(4, "little") + created.to_bytes(4, "little")
    out += text("") + bytes(18) + text("") * 3
    out += b"\x05" + bytes(16)
    return bytes(out)


def catalog(items, declared=None):
    body = b"\x17\x03GRC" + (declared or len(items)).to_bytes(4, "little")
    return body + b"".join(items) + b"\x00"


def main_file(payload, key=b"\x11\x22\x33\x44"):
    total = sum(key) & 255
    table = decoder(*(((byte ^ total) + total) & 255 for byte in key))
    return b"SWLSTRM\x09CArray\x00" + key + payload.translate(_inverse(table))


def _string(value):
    data = value.encode("cp932")
    return len(data).to_bytes(4, "little") + data


def pack(main, extra_files=(), version="5.68", corrupt=False, label=""):
    files = [("GRC.dat", main), *extra_files]
    body = bytearray(b"\x02" + _string(f"1,GRC,{version}") + _string(label))
    body += len(files).to_bytes(4, "little") + sum(len(d) for _, d in files).to_bytes(8, "little")
    for name, data in files:
        body += b"PCKFS" + b"F" + _string(name) + bytes(8)
        value = checksum(data) ^ (1 if corrupt else 0)
        body += len(data).to_bytes(4, "little") + data + value.to_bytes(4, "little") + b"PCKFE"
    body += b"PCKFZ"
    return b"SWLPACK" + bytes(body).translate(_inverse(decoder(0x50, 0x41, 0x43, 0x4B)))


DAY = 86400
BASE = 1_700_000_000  # 2023-11-14 22:13 UTC


def sample_items():
    return [
        normal_item(101, "ネオハート", "https://neoheart.jp/", "パソコン修理",
                    [(BASE, 3, 5, 7), (BASE + DAY, 2, -1, 8), (BASE + 2 * DAY, 1, 4, 0)]),
        normal_item(102, "ネオハート", "https://neoheart.jp/data/", "データ復旧",
                    [(BASE, 12, 15, -1)]),
        special_item(103, "ネオハート", "https://neoheart.jp/", "競合"),
        normal_item(104, "ネオハート", "https://neoheart.jp/data/", "パソコン修理",
                    [(BASE, 9, 9, 9)]),
    ]


def sample_dat(**kwargs):
    return pack(main_file(catalog(sample_items())), **kwargs)
