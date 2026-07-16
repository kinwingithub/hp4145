#!/usr/bin/env python3
"""
hp4145_dat_to_csv.py
--------------------
Convert an HP 4145B measurement data file (e.g. w.dat, retrieved from the
instrument's floppy disc image) into a CSV file that can be opened in Excel.

File format (reverse-engineered from w.dat):
  * The file contains a setup/header section followed by one data block per
    recorded channel.
  * Each data block begins with the 4-byte marker 80 00 FF FF and is followed
    by a sequence of 4-byte data records, terminated by FF FF FF FF filler.
  * Each 4-byte data record is:
        byte 0 : status byte (low bits = channel index; bit 0x40 is a
                 status flag, e.g. source at compliance / range flag)
        byte 1 : signed 8-bit exponent  (power of two)
        bytes 2-3 : signed 16-bit big-endian mantissa
    value = (mantissa / 32768) * 2**exponent
  * For this measurement the three blocks are, in order:
        block 0 -> I1      (SMU1 current, A)
        block 1 -> V2      (SMU2 voltage, V)
        block 2 -> V3      (SMU3 voltage, V)
    The curve displayed on the 4145B screen is the user function
    V2-V3 (y-axis) versus I1 (x-axis), so the script also writes a
    computed V2-V3 column.

Usage:
    python hp4145_dat_to_csv.py w.dat            -> writes w.csv
    python hp4145_dat_to_csv.py w.dat out.csv    -> writes out.csv

If your file has a different number of channels, the script still works: it
decodes every block it finds and labels any extras generically.
"""

import csv
import struct
import sys
from pathlib import Path

BLOCK_MARKER = b"\x80\x00\xff\xff"
FILLER = b"\xff\xff\xff\xff"

# Column names for the data blocks, in the order they appear in the file.
# Edit this list if your measurement records different channels.
CHANNEL_NAMES = ["I1 (A)", "V2 (V)", "V3 (V)"]


def decode_record(rec: bytes):
    """Decode one 4-byte HP 4145B data record -> (status, value)."""
    status = rec[0]
    exponent = struct.unpack("b", rec[1:2])[0]        # signed 8-bit
    mantissa = struct.unpack(">h", rec[2:4])[0]       # signed 16-bit, big-endian
    value = (mantissa / 32768.0) * (2.0 ** exponent)
    return status, value


def read_blocks(raw: bytes):
    """Find every data block and decode its records."""
    blocks = []
    pos = 0
    while (start := raw.find(BLOCK_MARKER, pos)) >= 0:
        p = start + len(BLOCK_MARKER)
        records = []
        while p + 4 <= len(raw):
            rec = raw[p : p + 4]
            if rec == FILLER:
                break
            records.append(decode_record(rec))
            p += 4
        blocks.append(records)
        pos = p
    return blocks


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    in_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else in_path.with_suffix(".csv")

    raw = in_path.read_bytes()
    blocks = read_blocks(raw)
    if not blocks:
        sys.exit(f"No data blocks (marker {BLOCK_MARKER.hex()}) found in {in_path}")

    n_points = min(len(b) for b in blocks)
    if len({len(b) for b in blocks}) > 1:
        print(f"Warning: blocks have unequal lengths; using first {n_points} points")

    # Column names: use CHANNEL_NAMES, fall back to generic names for extras
    names = [
        CHANNEL_NAMES[i] if i < len(CHANNEL_NAMES) else f"CH{i} "
        for i in range(len(blocks))
    ]

    have_v2v3 = len(blocks) >= 3  # can compute the V2-V3 user function

    with out_path.open("w", newline="") as f:
        w = csv.writer(f)
        header = ["Point"] + names
        if have_v2v3:
            header.append("V2-V3 (V)")
        header += [f"Status {n.split()[0]}" for n in names]
        w.writerow(header)

        for i in range(n_points):
            statuses = [blocks[c][i][0] for c in range(len(blocks))]
            values = [blocks[c][i][1] for c in range(len(blocks))]
            row = [i + 1] + [f"{v:.6e}" for v in values]
            if have_v2v3:
                row.append(f"{values[1] - values[2]:.6e}")
            row += [f"0x{s:02X}" for s in statuses]
            w.writerow(row)

    print(f"Decoded {len(blocks)} channel(s), {n_points} points each")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
