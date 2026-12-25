#!/usr/bin/env python3
"""python3 test_ay2midi.py: the tool on made up music (no files needed), under a second"""
import argparse, collections, os, struct, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ay2midi as A

CLOCK = 1773400


def period(n):
    return round(CLOCK / 16 / (440 * 2 ** ((n - 69) / 12)))


def psg(frames):
    out, regs = b'PSG\x1a' + bytes(12), [None] * 13
    for f in frames:
        out += b'\xff' + b''.join(bytes((i, v)) for i, v in enumerate(f[:13]) if v != regs[i]) + (bytes((13, f[13])) if f[13] is not None else b'')
        regs = list(f[:13])
    return out + b'\xfd'


def made(rows=128, n=6):
    """a bass, a chord as an arpeggio, a tune with drums over it"""
    out, tune = [], [72, 74, 76, 79]
    for s in range(rows):
        root = (36, 41, 43, 36)[s // 16 % 4]
        for i in range(n):
            a, b, c = period(root), period(root + 24 + (0, 4, 7)[i % 3]), period(tune[s // 4 % 4])
            mix, noise, va, vb, vc = 0o70, 0, 13 - i if s % 2 == 0 or s % 8 == 7 else 0, 10, 14 - (s % 4) * 2 - i // 3
            if s % 8 == 0:                            # a kick instead of the bass
                a, va = period(64 - 7 * i), 15 - i
            if s % 8 == 4:                            # a snare
                mix, noise, va = 0o61, 9, 15 - i
            out.append((a & 255, a >> 8, b & 255, b >> 8, c & 255, c >> 8, noise, mix, va, vb, max(vc, 1), 0, 0, None))
    return out


def pt3():
    """a module of one pattern of 16 rows, delay 4: the scale of C from C-4 in voice A, C-3 held in B, nothing in C"""
    head = bytearray(b'ProTracker 3.6 compilation of '.ljust(30) + b'A SCALE'.ljust(36) + b'NOBODY'.ljust(33))
    head += bytes((2, 4, 1, 0)) + bytes(2 + 64 + 32) + bytes((0, 255))
    assert len(head) == 203, len(head)
    sample, orn = bytes((0, 1, 1, 0x8F, 0, 0)), bytes((0, 1, 0))
    at = len(head)
    ptr = at + 6
    a = bytes((0xD1, 0xCF)) + b''.join(bytes((0xB1, 2, 0x50 + 36 + k)) for k in (0, 2, 4, 5, 7, 9, 11, 12)) + b'\0'
    b = bytes((0xD1, 0xCC, 0xB1, 16, 0x50 + 24)) + b'\0'
    c = bytes((0xB1, 16, 0xC0)) + b'\0'
    pa, pb, pc = ptr, ptr + len(a), ptr + len(a) + len(b)
    ps = pc + len(c)
    struct.pack_into('<H', head, 103, at)
    struct.pack_into('<H', head, 107, ps)
    struct.pack_into('<H', head, 169, ps + 6)
    return bytes(head) + struct.pack('<3H', pa, pb, pc) + a + b + c + sample + orn


def load(path):
    with open(path, 'rb') as f:
        return f.read()


def save(path, d):
    with open(path, 'wb') as f:
        f.write(d)


def events(path):
    d = load(path)
    assert d[:4] == b'MThd'
    i, out = 14, []
    while i < len(d):
        n = struct.unpack('>I', d[i + 4:i + 8])[0]
        j, t, i = i + 8, 0, i + 8 + n
        while j < i:
            v = 0
            while True:
                v = v << 7 | d[j] & 127
                j += 1
                if d[j - 1] < 128:
                    break
            t += v
            s = d[j]
            if s == 255:
                j += 3 + d[j + 2]
            else:
                k = 2 if s >> 4 in (12, 13) else 3
                out.append((t, d[j:j + k]))
                j += k
    return out


def options(**k):
    return argparse.Namespace(**dict(dict(clock=CLOCK, fps=50, tune=None, row=None, rows=None, bar=None), **k))


class Test(unittest.TestCase):
    def test_psg(self):
        f = made()
        self.assertEqual(A.read_psg(psg(f)).chips[0], f)
        d = b'PSG\x1a' + bytes(12) + b'\xff\x08\x0f\xfe\x02\x08\x00\xff\xff\xff\xfd'
        self.assertEqual([r[8] for r in A.read_psg(d).chips[0]], [15] * 8 + [0] * 4)

    def test_listen(self):
        t = A.listen(A.read_psg(psg(made())), options(rows='0-'))
        self.assertEqual((set(t.ms), t.bar, t.beat), ({120.0}, 16, 4))
        self.assertEqual(t.tok[0][:9], ['k', '.', 'C2', '.', 's', '.', 'C2', 'C2', 'k'])
        self.assertEqual(t.tok[1][:3], ['C4/E4/G4', '-', '-'])
        self.assertEqual([x for x in t.tok[2][:16] if x != '-'], ['C5', 'D5', 'E5', 'G5'])

    def test_loop(self):
        t = A.listen(A.read_psg(psg(made(192))), options())
        self.assertEqual(len(t.ms), 64)

    def test_pt3(self):
        p = A.Pt3(pt3())
        f, rows, trig, loop, bars = p.play()
        self.assertEqual((len(f), len(rows) - 1, len(trig[0]), len(trig[1]), loop), (64, 16, 8, 1, 0))
        t = A.listen(A.read_pt3(pt3()), options())
        self.assertEqual(t.title, 'A SCALE by NOBODY')
        self.assertEqual([x.partition(':')[0] for x in t.tok[0] if x != '-'], ['C4', 'D4', 'E4', 'F4', 'G4', 'A4', 'B4', 'C5'])

    def test_text(self):
        t = A.listen(A.read_psg(psg(made())), options())
        with tempfile.TemporaryDirectory() as d:
            A.write_text(t, d + '/a.txt')
            u = A.read_text(load(d + '/a.txt'))
        self.assertEqual((t.tok, t.ms, t.rows, t.bar, t.beat), (u.tok, u.ms, u.rows, u.bar, u.beat))
        self.assertRaises(A.Fail, A.read_text, b'time 0 100\nA0 C4 H9\norder\nA0\n')

    def test_styles(self):
        t = A.listen(A.read_psg(psg(made())), options())
        with tempfile.TemporaryDirectory() as d:
            for s in A.STYLES:
                for single in (False, True):
                    song = A.Song(t, s)
                    song.midi(d + '/a.mid', single)
                    on = collections.Counter()
                    tune = set()
                    for at, m in sorted(events(d + '/a.mid'), key=lambda e: (e[0], e[1][0] >> 4 != 8)):
                        self.assertTrue(all(x < 128 for x in m[1:]))
                        k = m[0] & 15, m[1]
                        if m[0] >> 4 == 9:
                            on[k] += 1
                            self.assertEqual(on[k], 1, (s, at, k))
                            if m[0] == 0x93:
                                tune.add((at, m[1] % 12))
                        elif m[0] >> 4 == 8:
                            on[k] -= 1
                    self.assertFalse(+on, s)
                    for i in range(0, 64, 4):         # every note of the tune, at its time
                        self.assertIn((i * 120, (0, 2, 4, 7)[i // 4 % 4]), tune, s)

    def test_command(self):
        with tempfile.TemporaryDirectory() as d:
            save(d + '/x.pt3', pt3())
            tool = [sys.executable, '-B', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ay2midi.py')]
            subprocess.run(tool + [d + '/x.pt3', '-s', 'plain'], check=True, stdout=subprocess.DEVNULL)
            first = load(d + '/x.mid')
            subprocess.run(tool + [d + '/x.txt', '-s', 'plain', '-o', d + '/y.mid'], check=True, stdout=subprocess.DEVNULL)
            self.assertEqual(first, load(d + '/y.mid'))
            save(d + '/z.pt3', b'nothing')
            self.assertNotEqual(subprocess.run(tool + [d + '/z.pt3'], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL).returncode, 0)


if __name__ == '__main__':
    unittest.main()
