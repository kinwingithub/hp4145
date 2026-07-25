#!/usr/bin/env python3
"""
hp4145_dat_to_csv.py  (v2)
--------------------------
Convert an HP 4145B measurement data file (e.g. w.dat, retrieved from the
instrument's floppy disc image) into a CSV file that can be opened in Excel.

File format (reverse-engineered from w.dat / openv.dat / openi.dat):
  * The file contains a setup/header section followed by one data block per
    stored channel.
  * Each data block begins with the 4-byte marker 80 00 FF FF and is followed
    by 4-byte data records, terminated by FF FF FF FF filler.
  * Each 4-byte data record is:
        byte 0    : status byte
                      - low 4 bits = channel ID (0 = I1, 1 = V2, 2 = V3, ...)
                      - upper bits = status flags (e.g. 0x40 seen when the
                        source is at compliance; 0x20 also observed, meaning
                        not yet identified)
        byte 1    : signed 8-bit exponent (power of two)
        bytes 2-3 : signed 16-bit big-endian mantissa
    value = (mantissa / 32768) * 2**exponent
  * IMPORTANT: not every measurement stores every channel. The channel ID in
    the status byte, not the block's position in the file, identifies which
    channel a block contains. (e.g. openi.dat stores only V2 and V3, and its
    *first* block is V2, not I1.)
  * If both V2 and V3 are present, the script also writes a computed
    V2-V3 column (the user function displayed on the 4145B screen).
  * The VAR1 sweep setup is stored in the header at fixed offsets using a
    different 4-byte number format: [signed 8-bit exp][signed 24-bit BE
    mantissa], value = mantissa/2**23 * 2**exp:
        0x2D3 start, 0x2D7 stop, 0x2DB step, 0x2DF N (u16 BE),
        0x2E1 compliance
    The sweep parameters are printed to the console. If the swept source
    channel (I1, channel ID 0) was not stored in the data blocks -- which
    happens for current sweeps -- the script reconstructs the swept values
    from start/step and writes them as an extra column so the CSV still has
    an x-axis.

Usage:
    python hp4145_dat_to_csv.py w.dat            -> writes w.csv
    python hp4145_dat_to_csv.py w.dat out.csv    -> writes out.csv
"""

import csv
import struct
import sys
from pathlib import Path

BLOCK_MARKER = b"\x80\x00\xff\xff"
FILLER = b"\xff\xff\xff\xff"

# Channel ID (low 4 bits of the status byte) -> column name.
# Mapping confirmed against w.dat / openv.dat / openi.dat; extend or edit
# if your setup stores other channels.
CHANNEL_ID_NAMES = {
    0: "I1 (A)",
    1: "V2 (V)",
    2: "V3 (V)",
}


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


def read_sweep(raw: bytes):
    """Decode the VAR1 sweep setup (start, stop, step, N, compliance)."""
    def f24(b):
        exp = struct.unpack("b", b[0:1])[0]
        mant = int.from_bytes(b[1:4], "big", signed=True)
        return (mant / 8388608.0) * (2.0 ** exp)

    try:
        start = f24(raw[0x2D3:0x2D7])
        stop = f24(raw[0x2D7:0x2DB])
        step = f24(raw[0x2DB:0x2DF])
        n = struct.unpack(">H", raw[0x2DF:0x2E1])[0]
        comp = f24(raw[0x2E1:0x2E5])
    except (struct.error, IndexError):
        return None
    # sanity check: the three values and N must be mutually consistent
    if n < 2 or step == 0 or abs(start + (n - 1) * step - stop) > abs(step) / 2:
        return None
    return start, stop, step, n, comp


def channel_name(block):
    """Name a block from the channel ID carried in its status bytes."""
    ids = {status & 0x0F for status, _ in block}
    if len(ids) != 1:
        return None  # mixed IDs -> fall back to generic name
    (cid,) = ids
    return cid, CHANNEL_ID_NAMES.get(cid, f"CH{cid}")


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

    # Identify each block by the channel ID embedded in its status bytes
    names, ids = [], []
    for bi, blk in enumerate(blocks):
        info = channel_name(blk)
        if info is None:
            names.append(f"BLOCK{bi}")
            ids.append(None)
        else:
            cid, name = info
            names.append(name)
            ids.append(cid)

    sweep = read_sweep(raw)
    if sweep:
        start, stop, step, n_sweep, comp = sweep
        print(
            f"VAR1 sweep: start={start:g}, stop={stop:g}, step={step:g}, "
            f"N={n_sweep}, compliance={comp:g}"
        )
        if n_sweep != n_points:
            print("Warning: sweep N does not match stored point count")

    # If the swept source (channel 0 = I1) was not stored, reconstruct it
    swept_col = None
    if sweep and 0 not in ids:
        swept_col = [sweep[0] + i * sweep[2] for i in range(n_points)]
        print("Channel I1 not stored; reconstructing swept values as 'I1 swept (A)'")

    # Compute V2-V3 only if both channels are actually present
    try:
        v2_idx, v3_idx = ids.index(1), ids.index(2)
        have_v2v3 = True
    except ValueError:
        have_v2v3 = False

    with out_path.open("w", newline="") as f:
        w = csv.writer(f)
        header = ["Point"]
        if swept_col is not None:
            header.append("I1 swept (A)")
        header += names
        if have_v2v3:
            header.append("V2-V3 (V)")
        header += [f"Status {n.split()[0]}" for n in names]
        w.writerow(header)

        for i in range(n_points):
            statuses = [blk[i][0] for blk in blocks]
            values = [blk[i][1] for blk in blocks]
            row = [i + 1]
            if swept_col is not None:
                row.append(f"{swept_col[i]:.6e}")
            row += [f"{v:.6e}" for v in values]
            if have_v2v3:
                row.append(f"{values[v2_idx] - values[v3_idx]:.6e}")
            row += [f"0x{s:02X}" for s in statuses]
            w.writerow(row)

    print(f"Decoded {len(blocks)} channel(s): {', '.join(names)}; {n_points} points each")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
