#!/usr/bin/env python3
"""Amstrad PCW discs: a bootable 180K disc with files on it.  GPL-3.

    mkpcwdisk.py -o show.dsk --boot PCWVIEW.BIN FILE[:NAME]...
    mkpcwdisk.py --list show.dsk

The disc is the PCW 8256's own, 180 KB: one side, 40 tracks of nine
sectors of 512 bytes (numbered 1-9, interleaved as CP/M has them), the
format in the first sector's first 16 bytes.  Track 0 is reserved: sector
1 the boot sector -- its bytes must add up to &FF, which byte 15 is set
here to make --, sectors 2-9 what it loads (PCWVIEW.BIN's rest: 4 KB at
most).  Then CP/M's file system: 1 KB blocks, the directory in blocks 0
and 1 (64 entries), each file in one piece.  CP/M reads such a disc too
(DIR lists the pictures).

The image is an EXTENDED CPC DSK, as emulators (ZEsarUX, JOYCE) and a
Gotek (FlashFloppy) take it; PCWCOPY (in CPC Lisp's discs/pcw) writes it
to a real 3" disc from a CPC.  From CPC Lisp's tools/pcw/mkdisk.py.
"""
import argparse, os, sys

SPT, SECSIZE, TRACKS = 9, 512, 40
ORDER = [1, 6, 2, 7, 3, 8, 4, 9, 5]     # the sectors along a track
SPEC = bytes([0, 0, 40, 9, 2, 1, 3, 2, 0x2A, 0x52, 0, 0, 0, 0, 0, 0])
BLS = 1024
DIRBLOCKS = 2
RESERVED = 1                           # tracks
BLOCKS = (TRACKS - RESERVED) * SPT * SECSIZE // BLS     # 175
FREE = BLOCKS - DIRBLOCKS                               # 173 KB for files


class Disc:
    def __init__(self):
        self.sec = [bytearray(b'\xE5' * SECSIZE) for _ in range(TRACKS * SPT)]
        self.sec[0][:16] = SPEC

    @staticmethod
    def blocks_for(nbytes):
        return (nbytes + BLS - 1) // BLS

    def block(self, b):
        first = RESERVED * SPT + b * (BLS // SECSIZE)
        return range(first, first + BLS // SECSIZE)

    def write_block(self, b, data):
        data = data.ljust(BLS, b'\0')
        for i, ls in enumerate(self.block(b)):
            self.sec[ls][:] = data[i * SECSIZE:(i + 1) * SECSIZE]

    def read_block(self, b):
        return b''.join(bytes(self.sec[ls]) for ls in self.block(b))

    def directory(self):
        d = b''.join(self.read_block(b) for b in range(DIRBLOCKS))
        return [bytearray(d[i:i + 32]) for i in range(0, len(d), 32)]

    def put_directory(self, ents):
        d = b''.join(bytes(e) for e in ents)
        for b in range(DIRBLOCKS):
            self.write_block(b, d[b * BLS:(b + 1) * BLS])

    def used(self):
        u = set(range(DIRBLOCKS))
        for e in self.directory():
            if e[0] < 16:
                u |= {b for b in e[16:32] if b}
        return u

    def boot(self, code):
        """The boot sector and what it loads: track 0."""
        assert len(code) <= SPT * SECSIZE, len(code)
        code = bytearray(code.ljust(SPT * SECSIZE, b'\0'))
        assert code[:15] == SPEC[:15], code[:16].hex()
        code[15] = 0
        code[15] = (0xFF - sum(code[:SECSIZE])) & 0xFF
        assert sum(code[:SECSIZE]) & 0xFF == 0xFF
        for i in range(SPT):
            self.sec[i][:] = code[i * SECSIZE:(i + 1) * SECSIZE]

    def add(self, name, data):
        recs = (len(data) + 127) // 128
        data = data.ljust(recs * 128, b'\0')
        used = self.used()
        nb = self.blocks_for(len(data))
        start = DIRBLOCKS                      # one piece: the first run free
        while any(b in used for b in range(start, start + nb)):
            start += 1
        if start + nb > BLOCKS:
            sys.exit(f'mkpcwdisk.py: the disc is full ({name})')
        blocks = list(range(start, start + nb))
        for i, b in enumerate(blocks):
            self.write_block(b, data[i * BLS:(i + 1) * BLS])
        ents = self.directory()
        k = 0
        while True:
            free = next((i for i, e in enumerate(ents) if e[0] == 0xE5), None)
            if free is None:
                sys.exit(f'mkpcwdisk.py: the directory is full ({name})')
            e = bytearray(32)
            e[1:12] = cpm_name(name)
            e[12] = k & 31
            e[14] = k >> 5
            e[15] = min(128, recs - 128 * k)
            for i, b in enumerate(blocks[k * 16:(k + 1) * 16]):
                e[16 + i] = b
            ents[free] = e
            k += 1
            if 128 * k >= recs:
                break
        self.put_directory(ents)

    def files(self):
        out = {}
        for e in self.directory():
            if e[0] == 0:
                nm = bytes(c & 0x7F for c in e[1:12])
                out.setdefault(nm, []).append((e[12] & 31 | e[14] << 5, e))
        return out

    def get(self, name):
        exts = self.files().get(cpm_name(name))
        if not exts:
            return None
        data = b''
        for _, e in sorted(exts, key=lambda x: x[0]):
            part = b''.join(self.read_block(b) for b in e[16:32] if b)
            data += part[:e[15] * 128]
        return data

    def dsk(self):
        h = bytearray(256)
        h[0:34] = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n'
        h[0x22:0x30] = b'CPC Slideshow '
        h[0x30] = TRACKS
        h[0x31] = 1
        size = 256 + SPT * SECSIZE
        for t in range(TRACKS):
            h[0x34 + t] = size // 256
        out = bytes(h)
        for t in range(TRACKS):
            ti = bytearray(256)
            ti[0:12] = b'Track-Info\r\n'
            ti[0x10], ti[0x11], ti[0x14], ti[0x15], ti[0x16], ti[0x17] = t, 0, 2, SPT, 0x4E, 0xE5
            data = b''
            for i, s in enumerate(ORDER):
                ti[0x18 + 8 * i:0x20 + 8 * i] = bytes([t, 0, s, 2, 0, 0, SECSIZE & 255, SECSIZE >> 8])
                data += bytes(self.sec[t * SPT + s - 1])
            out += bytes(ti) + data
        return out

    @classmethod
    def load(cls, path):
        d = open(path, 'rb').read()
        disc = cls()
        ext = d[:8] == b'EXTENDED'
        off, t = 256, 0
        while off < len(d) and t < TRACKS:
            size = d[0x34 + t] * 256 if ext else d[0x32] | d[0x33] << 8
            ti = d[off:off + size]
            for i in range(ti[0x15]):
                s = ti[0x18 + 8 * i + 2]
                if 1 <= s <= SPT:
                    disc.sec[t * SPT + s - 1][:] = ti[256 + SECSIZE * i:256 + SECSIZE * (i + 1)]
            off += size
            t += 1
        return disc


def cpm_name(name):
    name = os.path.basename(name).upper()
    base, _, ext = name.partition('.')
    assert 0 < len(base) <= 8 and len(ext) <= 3, name
    return (base.ljust(8) + ext.ljust(3)).encode('ascii')


def main():
    ap = argparse.ArgumentParser(description='Make or list an Amstrad PCW 180K disc.')
    ap.add_argument('-o', '--out')
    ap.add_argument('--boot', help='the boot sector and what it loads (PCWVIEW.BIN)')
    ap.add_argument('--list', metavar='DSK')
    ap.add_argument('files', nargs='*', help='FILE or FILE:NAME')
    a = ap.parse_args()
    if a.list:
        d = Disc.load(a.list)
        for nm, exts in sorted(d.files().items()):
            print('%s.%s %7d' % (nm[:8].decode(), nm[8:].decode(), sum(e[15] for _, e in exts) * 128))
        print('%dK free' % (BLOCKS - len(d.used())))
        return
    if not a.out:
        ap.error('-o is needed')
    disc = Disc()
    if a.boot:
        disc.boot(open(a.boot, 'rb').read())
    for f in a.files:
        path, _, name = f.partition(':')
        disc.add(name or os.path.basename(path), open(path, 'rb').read())
    open(a.out, 'wb').write(disc.dsk())


if __name__ == '__main__':
    main()
