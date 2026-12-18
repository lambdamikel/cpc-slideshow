#!/usr/bin/env python3
"""Build slideshow discs for the Amstrad CPC -- or the Amstrad PCW.  GPL-3.

    tools/build.py                        the playlist in slides.txt
    tools/build.py my-playlist.txt        another playlist
    tools/build.py ~/Pictures/show        every picture in a directory, in
                                          file-name order (or that directory's
                                          own slides.txt, if it has one)

    -o build/slideshow   where the discs go (default)
    --secs 10            seconds per picture   } defaults for every picture;
    --mode auto          0, 1, 2 or auto       } a playlist line can still
    --fit                letterbox, don't crop } say otherwise
    --dither fs          fs, bayer or none     }

A DATA disc holds ten pictures. More than that are split over as many discs
as they need -- slideshow-1.dsk, slideshow-2.dsk, ... -- each one complete,
with its own viewer and its share of the playlist. Every disc comes as .dsk
(emulators, real drives) and .hfe (Gotek, HxC). What the CPC will show goes
to build/preview/.

On the CPC:  RUN"SLIDES

    --pcw                discs for the Amstrad PCW 8256/8512 (Schneider
                         Joyce) instead: build/slideshow-pcw.dsk, seven
                         pictures a disc, each 720 x 256 dots; the disc
                         starts by itself (SHIFT+EXTRA+EXIT, or power on)
    --effect cycle       the PCW's transitions: scroll, open, wipe, dissolve,
                         blinds, cut, or cycle (through the first five)
"""
import argparse, os, re, shlex, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import pic2cpc, mkcpcdisk                                    # noqa: E402
import pic2pcw, mkpcwdisk                                    # noqa: E402

RASM = os.environ.get('RASM') or next(
    (p for p in [os.popen('command -v rasm').read().strip(),
                 os.path.expanduser('~/claude/midi80/toolchain/rasm/rasm')]
     if p and os.access(p, os.X_OK)), 'rasm')

BAS_HEAD = """\
10 ' Picture slideshow -- made by tools/build.py
20 BORDER 0:FOR i=0 TO 15:INK i,0:NEXT:MODE 1
30 MEMORY &3FFF:LOAD"VIEW.BIN",&8000
40 POKE &BE78,&FF:' AMSDOS errors: no messages, no Retry/Ignore/Cancel
50 CALL &8000
60 RESTORE 1000
70 READ f$,s:IF f$="*" THEN 60
80 CALL &8003,@f$,s:GOTO 70
"""


def new_slide(src, defaults, where):
    return {'src': src, 'secs': defaults.secs, 'mode': defaults.mode,
            'opts': list(defaults.opts), 'name': None, 'where': where,
            'effect': defaults.effect}


def parse_playlist(path, defaults):
    """Lines of:  picture  [seconds]  [mode]  [option ...]  -- see slides.txt."""
    slides = []
    base = os.path.dirname(os.path.abspath(path))
    for n, line in enumerate(open(path), 1):
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        words = shlex.split(line)
        where = f'{path}:{n}'
        s = new_slide(os.path.join(base, os.path.expanduser(words[0])), defaults, where)
        rest = words[1:]
        if rest and re.fullmatch(r'\d+', rest[0]):
            s['secs'] = int(rest.pop(0))
        if rest and rest[0] in ('0', '1', '2', 'auto'):
            s['mode'] = rest.pop(0)
        for w in rest:
            if w == 'fit':
                s['opts'].append('--fit')
            elif w in ('bayer', 'none', 'fs', 'atkinson'):
                s['opts'] += ['--dither', w]
            elif w == 'noblack':
                s['opts'].append('--no-black')
            elif w == 'invert':
                s['opts'].append('--invert')
            elif w.startswith('name='):
                s['name'] = w[5:]
            elif w.startswith('effect='):
                s['effect'] = w[7:]
                if s['effect'] not in PCW_EFFECTS and s['effect'] != 'cycle':
                    sys.exit(f'{where}: no such effect {s["effect"]!r}')
            elif '=' in w:
                k, v = w.split('=', 1)
                s['opts'] += ['--' + k, v]
            else:
                sys.exit(f'{where}: unknown option {w!r}')
        if not os.path.isfile(s['src']):
            sys.exit(f'{where}: no such picture {words[0]}')
        slides.append(s)
    return slides


def scan_directory(path, defaults):
    playlist = os.path.join(path, 'slides.txt')
    if os.path.isfile(playlist):
        print(f'using {playlist}')
        return parse_playlist(playlist, defaults)
    return [new_slide(p, defaults, p) for p in pic2cpc.list_pictures(path)]


def assemble(src, out, inc=None):
    sym = out + '.sym'
    log = subprocess.run([RASM, src, '-ob', out, '-s', '-sa', '-os', sym]
                         + (['-I', inc] if inc else []),
                         capture_output=True, text=True)
    # rasm reports a failed assembly on stdout and still exits 0.
    if log.returncode or re.search(r'error', log.stdout + log.stderr, re.I) or not os.path.exists(out):
        sys.exit(log.stdout + log.stderr)
    return open(out, 'rb').read()


def blocks(nbytes):
    return (nbytes + mkcpcdisk.BLOCK - 1) // mkcpcdisk.BLOCK


def basic(slides):
    lines = [f'{1000 + 10 * i} DATA "{s["disc"]}",{s["secs"]}' for i, s in enumerate(slides)]
    lines.append(f'{1000 + 10 * len(slides)} DATA "*",0')
    return BAS_HEAD + '\n'.join(lines) + '\n'


def split_discs(slides, viewer_bytes):
    """Fill discs in playlist order. A disc's own SLIDES.BAS grows with its
    share of the playlist, so it is costed with the pictures already on it."""
    room = mkcpcdisk.TOTAL_BLOCKS - mkcpcdisk.DIR_BLOCKS
    discs, cur = [], []
    for s in slides:
        trial = cur + [s]
        need = (blocks(len(basic(trial).replace('\n', '\r\n'))) + blocks(viewer_bytes)
                + sum(blocks(128 + 0x4000) for _ in trial))
        if need > room and cur:
            discs.append(cur)
            cur = [s]
        else:
            cur = trial
    discs.append(cur)
    return discs


# --- the PCW ------------------------------------------------------------------

PCW_EFFECTS = {'cut': 0, 'scroll': 1, 'wipe': 2, 'blinds': 3, 'dissolve': 4, 'open': 5}
PCW_CYCLE = ['scroll', 'open', 'wipe', 'dissolve', 'blinds']
PCW_PER_DISC = mkpcwdisk.FREE // mkpcwdisk.Disc.blocks_for(pic2pcw.SIZE)    # 7


def cpc_opts(opts):
    """The PCW's own options left out, for a playlist that serves both."""
    out, i = [], 0
    while i < len(opts):
        if opts[i] == '--invert':
            i += 1
        elif opts[i] == '--dither':
            out += ['--dither', 'fs' if opts[i + 1] == 'atkinson' else opts[i + 1]]
            i += 2
        else:
            out.append(opts[i])
            i += 1
    return out


def playlist_inc(share):
    lines = [f'pl_count:   db {len(share)}', 'pl_entries:']
    for s in share:
        base, ext = s['disc'].split('.')
        lines += [f'    db "{base:8}{ext:3}"', f'    dw {s["secs"]}',
                  f'    db {PCW_EFFECTS[s["fx"]]}                    ; {s["fx"]}']
    return '\n'.join(lines) + '\n'


def build_pcw(slides, a, build, stem):
    work = os.path.join(build, 'pcw-disc')
    prev = os.path.join(build, 'preview-pcw')
    for d in (work, prev):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    for f in os.listdir(build):                       # discs from a bigger set
        if re.fullmatch(re.escape(stem) + r'(-\d+)?\.dsk', f):
            os.remove(os.path.join(build, f))

    taken = set()
    for i, s in enumerate(slides):
        s['disc'] = pic2cpc.disc_name(s['name'] or os.path.splitext(os.path.basename(s['src']))[0],
                                      taken) + '.SPC'
        args = pic2pcw.parser().parse_args([s['src'], s['disc']] + s['opts'])
        s['bytes'] = pic2pcw.convert(s['src'], args)
        s['fx'] = PCW_CYCLE[i % len(PCW_CYCLE)] if s['effect'] == 'cycle' else s['effect']
        pic2pcw.render_screen(s['bytes']).save(os.path.join(prev, s['disc'][:-4].lower() + '.png'))
        print(f"  {s['disc']:13} {s['secs']:5} s  {s['fx']:9} {os.path.basename(s['src'])}")

    discs = [slides[i:i + PCW_PER_DISC] for i in range(0, len(slides), PCW_PER_DISC)]
    for n, share in enumerate(discs, 1):
        out = os.path.join(build, stem if len(discs) == 1 else f'{stem}-{n}')
        here = os.path.join(work, os.path.basename(out))
        os.makedirs(here)
        open(os.path.join(here, 'playlist.inc'), 'w').write(playlist_inc(share))
        code = assemble(os.path.join(ROOT, 'src', 'pcwview.asm'),
                        os.path.join(here, 'pcwview.bin'), inc=here)
        disc = mkpcwdisk.Disc()
        disc.boot(code)
        for s in share:
            disc.add(s['disc'], s['bytes'])
        open(out + '.dsk', 'wb').write(disc.dsk())
        used = sum(mkpcwdisk.Disc.blocks_for(len(s['bytes'])) for s in share)
        print(f'{out}.dsk: {len(share)} pictures, {used} of {mkpcwdisk.FREE} KB')
    print(f'PCWVIEW.BIN: {len(code)} bytes.  On the PCW: the disc in, SHIFT+EXTRA+EXIT')


def main():
    ap = argparse.ArgumentParser(description='Build slideshow discs for the Amstrad CPC or PCW.')
    ap.add_argument('source', nargs='?', default=os.path.join(ROOT, 'slides.txt'),
                    help='a playlist, or a directory of pictures')
    ap.add_argument('-o', '--out', default=os.path.join(ROOT, 'build', 'slideshow'))
    ap.add_argument('--secs', type=int, default=10, help='seconds per picture (default 10)')
    ap.add_argument('--mode', default='auto', choices=('0', '1', '2', 'auto'))
    ap.add_argument('--fit', action='store_true', help='letterbox instead of crop')
    ap.add_argument('--dither', default='fs', choices=('fs', 'bayer', 'none', 'atkinson'),
                    help='atkinson: the PCW only')
    ap.add_argument('--pcw', action='store_true', help='discs for the Amstrad PCW')
    ap.add_argument('--effect', default='cycle', choices=['cycle'] + list(PCW_EFFECTS),
                    help="the PCW's transition between pictures")
    a = ap.parse_args()
    if a.pcw and a.out == ap.get_default('out'):
        a.out += '-pcw'
    a.opts = (['--fit'] if a.fit else []) + ['--dither', a.dither]

    src = os.path.expanduser(a.source)
    if os.path.isdir(src):
        slides = scan_directory(src, a)
    elif os.path.isfile(src):
        slides = parse_playlist(src, a)
    else:
        sys.exit(f'{a.source}: neither a playlist nor a directory')
    if not slides:
        sys.exit(f'{a.source}: no pictures')
    for s in slides:
        if not 1 <= s['secs'] <= 32767:
            sys.exit(f"{s['where']}: seconds must be 1..32767")

    build = os.path.dirname(os.path.abspath(a.out))
    stem = os.path.basename(a.out)
    os.makedirs(build, exist_ok=True)
    if a.pcw:
        return build_pcw(slides, a, build, stem)
    work = os.path.join(build, 'disc')
    prev = os.path.join(build, 'preview')
    for d in (work, prev):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    for f in os.listdir(build):                       # discs from a bigger set
        if re.fullmatch(re.escape(stem) + r'(-\d+)?\.(dsk|hfe)', f):
            os.remove(os.path.join(build, f))

    code = assemble(os.path.join(ROOT, 'src', 'view.asm'), os.path.join(build, 'view.bin'))
    viewer = pic2cpc.amsdos_header('VIEW.BIN', 0x8000, len(code), 0x8000) + code

    taken = {'SLIDES', 'VIEW'}
    for s in slides:
        s['disc'] = pic2cpc.disc_name(s['name'] or os.path.splitext(os.path.basename(s['src']))[0],
                              taken) + '.SCR'
        args = pic2cpc.parser().parse_args([s['src'], s['disc'], '--mode', str(s['mode'])]
                                           + cpc_opts(s['opts']))
        scr, pal, mode = pic2cpc.convert(s['src'], args.mode, args.fit, args.dither,
                                         args.strength, args.black, args)
        s['bytes'] = pic2cpc.amsdos_header(s['disc'], 0xC000, len(scr)) + scr
        pic2cpc.render_screen(scr).save(os.path.join(prev, s['disc'][:-4].lower() + '.png'))
        print(f"  {s['disc']:13} {s['secs']:5} s  mode {mode}  {os.path.basename(s['src'])}")

    discs = split_discs(slides, len(viewer))
    for n, share in enumerate(discs, 1):
        out = os.path.join(build, stem if len(discs) == 1 else f'{stem}-{n}')
        here = os.path.join(work, os.path.basename(out))
        os.makedirs(here, exist_ok=True)
        files = []
        for name, data in [('SLIDES.BAS', basic(share).encode()), ('VIEW.BIN', viewer)] + \
                          [(s['disc'], s['bytes']) for s in share]:
            path = os.path.join(here, name)
            open(path, 'wb').write(data)
            files.append(path)
        image = mkcpcdisk.build_filesystem(files)
        mkcpcdisk.write_dsk(image, out + '.dsk')
        mkcpcdisk.write_hfe(image, out + '.hfe')
        used = sum(blocks(os.path.getsize(f) + (f.endswith('.BAS') and open(f).read().count('\n')))
                   for f in files)
        print(f'{out}.dsk/.hfe: {len(share)} pictures, {used} of '
              f'{mkcpcdisk.TOTAL_BLOCKS - mkcpcdisk.DIR_BLOCKS} KB')
    print(f'VIEW.BIN {len(code)} bytes.  On the CPC: RUN"SLIDES')


if __name__ == '__main__':
    main()
