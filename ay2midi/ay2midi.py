#!/usr/bin/env python3
"""AY-3-8910 / YM2149 music -> General MIDI: the tune is taken off the chip's registers and arranged anew.

  ay2midi.py TUNE.pt3                 -> TUNE.mid (and TUNE.txt, the tune by steps, for editing)
  ay2midi.py LOG.psg --style chill
  ay2midi.py TUNE.txt -o NEW.mid      the edited text again

Only the standard library. How it works, the options, the text format: README.md beside this file."""
import argparse, collections, math, os, re, statistics, struct, subprocess, sys, tempfile

NAMES = 'C C# D D# E F F# G G# A A# B'.split()
SEMI = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}


def name(n):
    return '%s%d' % (NAMES[n % 12], n // 12 - 1)


def number(s):
    m = re.fullmatch(r'([A-G])(#?)(-?\d)', s)
    if not m:
        raise ValueError('not a note: ' + s)
    return SEMI[m[1]] + (m[2] == '#') + 12 * (int(m[3]) + 1)


class Fail(Exception):
    pass


# ================================================================ the inputs: registers by frames
class Log:
    """What the chips were told. chips: of each chip a list of frames (R0..R12, R13 or None when it was not written);
    rows: at which frame each row of the tune begins (None: to be found), trig: of each voice the frames where a note begins (None: to be found);
    table: the periods of the tracker's notes from C1 up"""

    def __init__(self, chips, rows=None, trig=None, title='', bar=None, table=None):
        self.chips, self.rows, self.trig, self.title, self.bar, self.table = chips, rows, trig, title, bar, table


def read_psg(d):
    """PSG: 16 bytes of header, then <register> <value>; FF: the next frame; FE n: 4 n frames; FD: the end"""
    regs, out, i, shape = [0] * 13, [], 16, None

    def frame():
        out.append(tuple(regs) + (shape,))

    began = False
    while i < len(d):
        c = d[i]
        i += 1
        if c == 0xFF or c == 0xFE:
            n = 1 if c == 0xFF else 4 * d[i] if i < len(d) else 0
            i += c == 0xFE
            if began:                                # what was written belongs to the frame that the mark before it opened
                frame()
                shape = None
                n -= 1
            for _ in range(n if began else n - 1):
                frame()
            began = True
        elif c == 0xFD:
            break
        elif i < len(d):
            if c < 13:
                regs[c] = d[i]
            elif c == 13:
                shape = d[i]
            i += 1
            began = True
    frame()
    if len(out) < 10:
        raise Fail('no music in this PSG')
    return Log([out])


class Pt3:
    """The player of ProTracker 3 modules, after the Z80 player of S.V.Bulba (Vortex Tracker II, r.7): the same registers, frame by frame"""
    # the periods of the first octave: of tables 1, 2, 3 / 0 and the new 2, one after another as in the player
    T1 = ([0xEF8, 0xE10, 0xD60, 0xC80, 0xBD8, 0xB28, 0xA88, 0x9F0, 0x960, 0x8E0, 0x858, 0x7E0]
          + [0xD3E, 0xC80, 0xBCC, 0xB22, 0xA82, 0x9EC, 0x95C, 0x8D6, 0x858, 0x7E0, 0x76E, 0x704]
          + [0xCDA, 0xC22, 0xB73, 0xACF, 0xA33, 0x9A1, 0x917, 0x894, 0x819, 0x7A4, 0x737, 0x6CF, 0x66D]
          + [0xD10, 0xC55, 0xBA4, 0xAFC, 0xA5F, 0x9CA, 0x93D, 0x8B8, 0x83B, 0x7C5, 0x755, 0x6EC])
    # (table, a module older than 3.4) -> its beginning in T1, rounded, what the authors' table has one less (-) or more (+): byte offsets
    TAB = {(0, 0): (25, 1, '-1C -20 -22 -26 -2A -2C -30 -54 -BC -BE'), (0, 1): (25, 0, '-00 -04 -08 -0A -0C -0E -12 -14 -18 -24 -3C'),
           (1, 0): (0, 0, '-5C'), (1, 1): (0, 0, '-5C'), (2, 0): (37, 1, '-1A -20 -24 -28 -2A -3A -4C -5E -BA -BC -BE'),
           (2, 1): (12, 1, '-30 -36 -4C -52 -5E -70 +82 +8C +9C +9E +A0 +A6 +A8 +AA +AC +AE +AE'),
           (3, 0): (24, 1, '-56 -1E -22 -24 -28 -2C -2E -32 -BE'), (3, 1): (24, 1, '-1E -22 -24 -28 -2C -2E -32 -BE')}

    def __init__(self, d, at=0):
        self.m, self.at = d, at
        v = self.b(13) - 48
        self.version = v if 0 <= v <= 9 else 6
        t, by = (re.sub(r'\s+', ' ', d[at + a:at + a + 32].decode('latin1')).strip(' \0') for a in (0x1E, 0x42))
        self.title = t + (' by ' if t and by else '') + by
        first, rounded, fix = self.TAB[self.b(99) & 3, int(self.version < 4)]
        self.notes = []
        for o in range(8):
            for p in self.T1[first:first + 12]:
                self.notes.append(((p << 1) >> (o + 1)) + (rounded and (p << 1) >> o & 1))
        if first == 0:
            self.notes[0x17] = self.notes[0x17] & 0xFF00 | 0xFD
        for x in fix.split():
            k = int(x[1:], 16) >> 1
            self.notes[k] = self.notes[k] & 0xFF00 | (self.notes[k] + (1 if x[0] == '+' else -1)) & 0xFF
        self.vol = [[0] * 16]
        step = 0
        for _ in range(15):
            step += 0x11 if self.version >= 5 else 0x10
            if self.version < 5 and step == 0x10:    # the old table is k * a / 16 of 2..16
                step = 0x20
            self.vol.append([(a * step + (0x80 if self.version >= 5 else 0)) >> 8 for a in range(16)])
            if step == 0x77:
                step = 0x78

    def b(self, a):
        a += self.at
        return self.m[a] if 0 <= a < len(self.m) else 0

    def w(self, a):
        return self.b(a) | self.b(a + 1) << 8

    class Chan:
        def __init__(self):
            self.reset()
            self.off_on = self.orn = self.sam = self.note = self.to = self.env = self.on = self.gliss = self.sl_dl = self.step = self.delta = self.nskip = 0
            self.skip, self.volume, self.ptr = 1, 15, 0

        def reset(self):
            self.p_orn = self.p_sam = self.am = self.ns = self.en = self.sl_cnt = self.slide = self.acc = self.c_onoff = self.on_off = 0

    @staticmethod
    def s16(v):
        v &= 0xFFFF
        return v - 65536 if v > 32767 else v

    @staticmethod
    def s8(v):
        v &= 255
        return v - 256 if v > 127 else v

    def decode(self, c):
        """a row of a voice; True: a note begins"""
        b, a = self.b, c.ptr
        before, slid, cmds, hit = c.note, c.slide, [], False

        def envelope(shape):
            nonlocal a
            c.env, self.shape, self.env_base = 16, shape, b(a) << 8 | b(a + 1)
            c.p_orn = self.e_del = self.e_slide = 0
            a += 2

        def ornament(n):
            c.p_orn, c.orn = 0, self.w(169 + 2 * n)

        while True:
            x = b(a)
            a += 1
            if x >= 0xF0:
                c.env = 0
                ornament(x - 0xF0)
                c.sam = self.w(105 + (b(a) & 0xFE))
                a += 1
            elif x > 0xD0:
                c.sam = self.w(105 + 2 * (x - 0xD0))
            elif x == 0xD0:
                break
            elif x > 0xC0:
                c.volume = x - 0xC0
            elif x == 0xC0:
                c.on = 0
                c.reset()
                break
            elif x > 0xB1:
                envelope(x - 0xB1)
            elif x == 0xB1:
                c.nskip = b(a)
                a += 1
            elif x == 0xB0:
                c.env = c.p_orn = 0
            elif x >= 0x50:
                c.note, c.on, hit = x - 0x50, 1, True
                c.reset()
                break
            elif x >= 0x40:
                ornament(x - 0x40)
            elif x >= 0x20:
                self.ns_base = x - 0x20
            elif x >= 0x10:
                c.env = c.p_orn = 0
                if x > 0x10:
                    envelope(x - 0x10)
                c.sam = self.w(105 + (b(a) & 0xFE))
                a += 1
            else:
                cmds.append(x)
        c.skip = c.nskip
        for x in reversed(cmds):
            if x == 1:                               # a slide
                c.gliss, c.sl_dl = 1, b(a)
                c.sl_cnt = b(a) or int(self.version >= 7)
                c.step, c.c_onoff = self.s16(self.w(a + 1)), 0
                a += 3
            elif x == 2:                             # a slide to a note
                c.gliss, c.sl_dl, c.sl_cnt, c.to = 0, b(a), b(a), c.note
                target, c.note = c.note, before
                c.delta = self.s16(self.notes[target] - self.notes[before])
                if self.version >= 6:
                    c.slide = slid
                d, lo, hi = c.slide, b(a + 3), b(a + 4)
                if self.s16(d - c.delta if hi else c.delta - d) < 0:
                    hi, lo = ~hi & 255, -lo & 255
                c.step, c.c_onoff = self.s16(hi << 8 | lo), 0
                a += 5
            elif x == 3:
                c.p_sam = b(a)
                a += 1
            elif x == 4:
                c.p_orn = b(a)
                a += 1
            elif x == 5:
                c.on_off = c.c_onoff = b(a)
                c.off_on = b(a + 1)
                c.sl_cnt = c.slide = 0
                a += 2
            elif x == 8:
                self.env_del = self.e_del = b(a)
                self.e_add = self.w(a + 1)
                a += 3
            elif x == 9:
                self.delay = b(a)
                a += 1
        c.ptr = a
        return hit

    def tone(self, c, was):
        """a frame of a voice: (period, amplitude, its bits of the mixer)"""
        amp = mix = 0
        if c.on:
            b, o = self.b, c.orn
            shift = b(o + 2 + c.p_orn) if o else 0
            c.p_orn += 1
            if c.p_orn >= (b(o + 1) if o else 1):
                c.p_orn = b(o) if o else 0
            n = min(max(self.s8(c.note + shift), 0), 95)
            s = c.sam
            c0, c1 = (b(s + 2 + 4 * c.p_sam), b(s + 3 + 4 * c.p_sam)) if s else (0, 0x90)
            off = self.w(s + 4 + 4 * c.p_sam) if s else 0
            c.p_sam += 1
            if c.p_sam >= (b(s + 1) if s else 1):
                c.p_sam = b(s) if s else 0
            t = off + c.acc
            if c1 & 0x40:
                c.acc = t & 0xFFFF
            was = (self.notes[n] + t + c.slide) & 0xFFFF
            if c.sl_cnt:
                c.sl_cnt -= 1
                if not c.sl_cnt:
                    c.sl_cnt = c.sl_dl
                    c.slide = self.s16(c.slide + c.step)
                    if not c.gliss and self.s16(c.delta - c.slide if c.step & 0xFF00 else c.slide - c.delta) >= 0:
                        c.note = c.to
                        c.sl_cnt = c.slide = 0
            if c0 & 0x80:
                c.am = min(c.am + 1, 15) if c0 & 0x40 else max(c.am - 1, -15)
            amp = self.vol[c.volume][min(max((c1 & 15) + c.am, 0), 15)]
            if not c0 & 1:
                amp |= c.env
            if c1 & 0x80:
                e = (c0 >> 1 & 31) - (32 if c0 & 32 else 0) + c.en
                if c1 & 0x20:
                    c.en = self.s8(e)
                self.add_en = self.add_en + e & 255
            else:
                self.add_ns = (c0 >> 1) + c.ns & 255
                if c1 & 0x20:
                    c.ns = self.add_ns
            mix = c1 >> 1 & 0x48
        if c.c_onoff:
            c.c_onoff -= 1
            if not c.c_onoff:
                c.on ^= 1
                c.c_onoff = c.on_off if c.on else c.off_on
        return was, amp, mix

    def play(self, limit=0):
        """to the end, once -> frames, rows, trig, where the loop goes back to (a frame). limit: so many frames, on through the loop"""
        ch = [self.Chan() for _ in range(3)]
        self.delay, self.e_del, self.e_slide, self.env_base, self.ns_base, self.add_ns, self.env_del, self.e_add, self.shape = self.b(100), 0, 0, 0, 0, 0, 0, 0, None
        per, frames, rows, trig, count, pos, starts, bars = [0] * 3, [], [], [[], [], []], 1, -1, {}, []
        while True:
            self.add_en, self.shape = 0, None
            count = count - 1 & 255
            if not count:
                turned = False
                for i, c in enumerate(ch):
                    c.skip = c.skip - 1 & 255
                    if c.skip:
                        continue
                    if i == 0 and (pos < 0 or not self.b(c.ptr)):
                        self.ns_base = 0
                        pos += 1
                        if self.b(201 + pos) == 255:
                            turned, pos = True, self.b(102)
                            if not limit:
                                break
                        starts.setdefault(pos, len(frames))
                        bars.append(len(rows))
                        p = self.w(103) + 2 * self.b(201 + pos)
                        for k in range(3):
                            ch[k].ptr = self.w(p + 2 * k)
                    if self.decode(c):
                        trig[i].append(len(frames))
                if turned and not limit:
                    break
                rows.append(len(frames))
                count = self.delay
            mixer = 0
            amps = []
            for i, c in enumerate(ch):
                per[i], a, m = self.tone(c, per[i])
                mixer = (mixer | m) >> 1 | ((mixer | m) & 1) << 7
                amps.append(a)
            env = self.env_base + self.s8(self.add_en) + self.e_slide & 0xFFFF
            if self.e_del:
                self.e_del -= 1
                if not self.e_del:
                    self.e_del = self.env_del
                    self.e_slide = self.e_slide + self.e_add & 0xFFFF
            r = []
            for p in per:
                r += [p & 255, p >> 8]
            frames.append(tuple(r + [self.ns_base + self.add_ns & 255, mixer] + amps + [env & 255, env >> 8, self.shape]))
            if len(frames) == limit or len(frames) > 60 * 60 * 50:
                break
        rows.append(len(frames))
        return frames, rows, trig, starts.get(self.b(102), 0), bars


def read_pt3(d):
    if len(d) < 220 or not (d[:13] == b'ProTracker 3.' or d[:14] == b'Vortex Tracker'):
        raise Fail('not a ProTracker 3 module')
    parts = [0]
    if d[-4:] == b'02TS' and len(d) > 32:             # TurboSound: two modules one after another
        t1, l1, t2, l2 = struct.unpack('<4sH4sH', d[-16:-4])
        if t1 == t2 == b'PT3!':
            parts = [0, l1]
    chips, trig, rows, bars = [], [], None, []
    for a in parts:
        p = Pt3(d, a)
        f, r, t, _, b = p.play()
        if rows is None or len(f) > rows[-1]:
            rows, bars = r, b
        chips.append(f)
        trig += t
        if a == 0:
            title, table = p.title, p.notes
    if len(chips) == 2:                               # the shorter one is silent after its end
        n = max(map(len, chips))
        for f in chips:
            f += [(0,) * 7 + (63, 0, 0, 0, 0, 0, None)] * (n - len(f))
    size = collections.Counter(b - a for a, b in zip(bars, bars[1:] + [len(rows) - 1])).most_common(1)[0][0]
    return Log(chips, rows, trig, title, size, table)


# ================================================================ registers -> the tune by steps
Snd = collections.namedtuple('Snd', 'pitch noise level env')   # of a voice in a frame; pitch: a float or None


def voices(log, clock, fps=50, tune=None):
    """-> of each voice its frames, and how far the tune is from A = 440 Hz (in semitones)"""
    def pitch(p, div):
        return 69 + 12 * math.log2(clock / div / p / 440) if p else None
    out = []
    for f in log.chips:
        for c in range(3):
            v, shape, since = [], 0, 0
            for i, r in enumerate(f):
                if r[13] is not None:
                    shape, since = r[13] & 15, i
                a, tone, noise = r[8 + c], not r[7] >> c & 1, not r[7] >> c + 3 & 1
                per = r[2 * c] | (r[2 * c + 1] & 15) << 8
                if not a & 31:
                    v.append(None)
                    continue
                p = pitch(per, 16) if tone and per > 4 else None
                p = None if p and p > 101 else p      # too high for a note: a drum's click, or a way to switch the tone off
                e = None
                if a & 16:                           # the envelope: a wave (8, 10, 12, 14), else it rises or falls once
                    ep, a = r[11] | r[12] << 8, 15
                    if shape in (8, 10, 12, 14):
                        e = pitch(ep, 256 if shape in (8, 12) else 512)
                        e = e if e and 22 <= e <= 100 else None
                    elif shape not in (11, 13):
                        a = round(15 * (1 - (i - since) / max(1, ep * 256 / clock * fps)))
                        if a <= 0:
                            v.append(None)
                            continue
                buzz = e is not None and (p is None or e < p + .5)
                p = e if buzz else p
                v.append(Snd(p, noise, a & 15, buzz) if p or noise else None)
            out.append(v)
    if tune is None and log.table:                    # as the musician wrote them, whatever the tracker's table is tuned to
        tune = middle([pitch(p, 16) - i for i, p in enumerate(log.table[:60])])
        tune -= round(tune)
    if tune is None:
        x = y = 0
        for v in out:
            for s in v:
                if s and s.pitch and s.pitch < 90:
                    x += math.cos(2 * math.pi * s.pitch)
                    y += math.sin(2 * math.pi * s.pitch)
        tune = math.atan2(y, x) / 2 / math.pi if x or y else 0
    return [[s and s._replace(pitch=s.pitch - tune if s.pitch is not None else None) for s in v] for v in out], tune


def attacks(v, shapes):
    """where a voice begins to sound anew, seen from the registers alone"""
    out = []
    for f, s in enumerate(v):
        if not s:
            continue
        p = v[f - 1] if f else None
        if not p or s.level > p.level + 1 or s.noise and not p.noise and s.level >= p.level or s.env and f in shapes and not (p.env and f - 1 in shapes):
            out.append(f)
    return out


def grid(att, n):
    """a log has no rows: the frames a row that most of the attacks fall on -> rows"""
    c = collections.Counter(f for a in att for f in set(a))
    total = sum(c.values()) or 1
    best, phases = None, {}
    for k in range(24, 2, -1):
        ph = phases[k] = collections.Counter()
        for f, m in c.items():
            ph[f % k] += m
    fit = {k: max(ph.values()) / total for k, ph in phases.items() if ph}
    for k in fit:                                     # the longest row that fits: notes off a too long row are lost, a short one only makes more rows
        if fit[k] >= .7 and all(fit[d] - fit[k] < .03 for d in fit if k % d == 0):
            best = (k,), phases[k].most_common(1)[0][0]
            break
    for k, ph in phases.items() if best is None else ():                      # a row of two lengths by turns
        (p, m), *more = ph.most_common(2)
        d = (more[0][0] - p) % k if more else 0
        if k >= 5 and .35 <= d / k <= .65 and (m + more[0][1]) / total >= .85:
            best = (d, k - d), p
            break
    if best is None:
        k = max(range(3, 13), key=lambda k: max(sum(m for f, m in c.items() if f % k == p) for p in range(k)) / total - 1.3 / k)
        best = (k,), max(range(k), key=lambda p: sum(m for f, m in c.items() if f % k == p))
        print('! no clear grid of rows: %d frames a row is a guess, see --row' % k, file=sys.stderr)
    return rows_of(best[0], best[1], c, n)


def rows_of(cycle, phase, c, n):
    first = min(c) if c else 0
    while phase + sum(cycle) <= first:
        phase += sum(cycle)
    rows, i = [phase], 0
    while rows[-1] < n:
        rows.append(rows[-1] + cycle[i % len(cycle)])
        i += 1
    return rows


def middle(ps):
    return statistics.median(ps)


def falls(ps):
    """a drum's tone: it only goes down, and far. -> where it stops, or None"""
    if len(ps) < 3 or ps[0] - min(ps) < 5:
        return None
    k = 1
    while k < len(ps) and ps[k] <= ps[k - 1] + .3:
        k += 1
    low = ps[k - 1]
    if ps[0] - low < 5 or len({round(p) for p in ps[:k]}) < 3 or k < 3:
        return None
    return next(i for i in range(k) if ps[i] <= low + .6)


def look(win):
    """the sound that begins with these frames -> (drum, notes, buzz)"""
    snd = [s for s in win if s]
    if not snd:
        return '', [], False
    nz = 0
    for s in snd:
        if s.noise and s.level > 3:
            nz += 1
        elif nz:
            break
    tone = [s for s in snd if s.pitch is not None]
    clear = [s for s in tone if not s.noise]
    if len(clear) > 1:                                # under the noise: a click far from the note, or a note of its chord
        m = middle([s.pitch for s in clear])
        tone = [s for s in tone if not s.noise or abs(s.pitch - m) < 12]
    ps = [s.pitch for s in tone]
    buzz = sum(s.env for s in tone) * 2 > len(tone)
    drum = ''
    end = None if buzz else falls(ps)
    if end is not None:
        rest = ps[end:]
        drum = 's' if nz >= 4 else 'k' if rest[0] < 53 else 't'
        if drum == 't':
            return 't', [round(rest[0])], False
        ps = rest if len(rest) >= 5 and max(rest) - min(rest) < .8 and tone[-1].level >= 7 else []
    elif nz >= 4 and (len(ps) <= nz or not ps):
        after = [s.pitch for s in snd[nz:] if s.pitch is not None]
        drum, ps = 's', after if len(after) >= 5 else []
    elif nz:
        drum = 's' if nz >= 6 else 'h'
    if not ps:
        return drum, [], False
    if max(ps) - min(ps) < 1.6:
        return drum, [round(middle(ps))], buzz
    cnt = collections.Counter(round(p) for p in ps)
    seen = [round(p) for p in ps]
    core = [p for p, k in cnt.items() if k > 1]
    if len(core) < 2 and len(ps) <= 6 and len(cnt) == len(ps):          # a short note: the chord goes round once
        core = sorted(cnt)
    core = core or [round(middle(ps[-3:]))]
    turns = sum(a != b for a, b in zip(seen, seen[1:]))
    runs = [p for i, p in enumerate(seen) if i == 0 or p != seen[i - 1]]
    again = len(runs) > len(set(runs)) or len(seen) <= 6 and len(runs) * 2 > len(seen)     # a chord goes round; a slide does not
    if len(core) > 1 and max(core) - min(core) <= 2 or turns < len(core) - 1 or not again:   # a vibrato; an attack that settles
        core = [round(middle(ps[len(ps) // 2:]))]
    core.sort()
    return drum, core[:5], buzz


def steps(v, rows, trig, shapes):
    """a voice -> its tokens, one a row"""
    N = len(rows) - 1
    hit = [False] * N
    starts = trig if trig is not None else attacks(v, shapes)
    k = 0
    at = [None] * N
    for f in starts:
        while k < N and rows[k + 1] <= f:
            k += 1
        if k < N and f >= rows[0] and not hit[k]:
            hit[k], at[k] = True, f
    nxt, after = len(v), [0] * N
    for s in range(N - 1, -1, -1):
        after[s] = nxt
        if hit[s]:
            nxt = at[s]
    top = max([s.level for s in v if s] or [15])
    out, cur, cdrum = [], None, False
    for s in range(N):
        a, b = rows[s], rows[s + 1]
        row = v[a:b]
        if not any(row):
            out.append('.')
            cur, cdrum = None, False
            continue
        f = at[s] if hit[s] else a
        win = v[f:max(min(after[s], f + max(b - a, 12)), f + 1)]
        while win and win[-1] is None:
            win.pop()
        if not hit[s] and (cdrum or cur is not None):
            ps = [x.pitch for x in v[a:max(b, min(a + 6, after[s]))] if x and x.pitch is not None]
            same = cdrum and not cur or not ps or max(ps) - min(ps) > .8 and len({round(p) for p in ps}) != len(cur or [])
            if same or all(min(abs(p - q) for q in cur or [p]) < .8 for p in ps):
                out.append('-')
                continue
        d, notes, buzz = look(win)
        if not d and not notes:
            out.append('-' if cur else '.')
            continue
        lv = max(x.level for x in win if x)
        t = d + '/'.join(map(name, notes)) + ('e' if buzz else '')
        if notes and lv < top * .7:
            t += ':%d' % max(1, round(lv * 15 / top))
        out.append(t)
        cur, cdrum = notes, bool(d) and not notes
    return out


def looped(tok, bar):
    """a log that goes round: how many rows are the tune once, with what is before its loop"""
    n = len(tok[0])
    col = list(zip(*tok))
    for lag in range(4 * bar, n - 2 * bar, bar):
        same = [col[i] == col[i + lag] for i in range(n - lag)]
        tail = same[len(same) // 3:]
        if len(tail) >= 2 * bar and sum(tail) / len(tail) > .93:
            a = len(same)
            miss = 0
            while a and miss < 3:
                a -= 1
                miss = 0 if same[a] else miss + 1
            return min(n, (0 if a == 0 else math.ceil((a + 3) / bar) * bar) + lag)
    return n


class Tune:
    """voices: of each voice its tokens; ms: how long every row is; rows, bar, beat: rows a bar, steps a bar, steps a beat (a step is the arranger's 1/16)"""

    def __init__(self, tok, ms, rows, bar, beat, title=''):
        self.tok, self.ms, self.rows, self.bar, self.beat, self.title = tok, ms, rows, bar, beat, title


def measure(ms, size, bar=None):
    """how the rows go into bars: (rows a bar, steps, steps a beat)"""
    ms = statistics.mean(ms)
    three = bar == 12 or bar is None and size and size % 16 and size % 12 == 0
    steps_, beat = (12, 3) if three else (16, 4)
    want = min((.5, 1, 2, 4), key=lambda k: abs(math.log2(ms * k / (135 if three else 120))) + (.25 if k != 1 else 0))
    return round(steps_ * want), steps_, beat


def listen(log, a):
    """registers -> Tune"""
    v, off = voices(log, a.clock, a.fps, a.tune)
    shapes = [{f for f, r in enumerate(c) if r[13] is not None} for c in log.chips]
    n = len(v[0])
    rows = log.rows
    if a.row or rows is None:
        att = [attacks(x, shapes[i // 3]) for i, x in enumerate(v)]
        if a.row:
            cyc = [int(x) for x in a.row.split(',')]
            c = collections.Counter(f for x in att for f in x)
            k = sum(cyc)
            edge = {sum(cyc[:i]) for i in range(len(cyc))}
            rows = rows_of(cyc, max(range(k), key=lambda p: sum(m for f, m in c.items() if (f - p) % k in edge)), c, n)
        else:
            rows = grid(att, n)
    tok = [steps(x, rows, log.trig[i] if log.trig else None, shapes[i // 3]) for i, x in enumerate(v)]
    ms = [(b - q) * 1000 / a.fps for q, b in zip(rows, rows[1:])]
    R, W, B = measure(ms, log.bar, a.bar)
    if log.trig is None and not a.rows:
        cut = looped(tok, R)
        if cut < len(ms):
            print('  the log goes round: %d rows of %d are taken' % (cut, len(ms)))
        tok, ms = [x[:cut] for x in tok], ms[:cut]
    lo, hi = 0, len(ms)
    if a.rows:
        q = a.rows.split('-')
        lo, hi = int(q[0] or 0), int(q[1]) if len(q) > 1 and q[1] else hi
    if log.trig is None:                              # silence at the end of a log
        while hi > lo + R and all(x[hi - 1] in '.-' for x in tok):
            hi -= 1
    tok, ms = [x[lo:hi] for x in tok], ms[lo:hi]
    if not ms:
        raise Fail('no rows are left')
    for x in tok:
        if x[0] == '-':
            x[0] = '.'
    while len(tok) > 1 and all(t == '.' for t in tok[-1]):
        tok.pop()
    print('  %d voices, %d rows of %s ms, tuned %+.0f cents' % (len(tok), len(ms), '/'.join('%g' % x for x in dict.fromkeys(ms[:64])), off * 100))
    return Tune(tok, ms, R, W, B, log.title)


# ---------------------------------------------------------------- the text
def write_text(t, path):
    R, n = t.rows, len(t.ms)
    bars = (n + R - 1) // R
    tok = [x + ['.'] * (bars * R - n) for x in t.tok]
    ms = t.ms + [t.ms[-1]] * (bars * R - n)
    pats, order = [{} for _ in tok], []
    for b in range(bars):
        order.append('/'.join('ABCDEF'[c] + str(pats[c].setdefault(tuple(x[b * R:b * R + R]), len(pats[c]))) for c, x in enumerate(tok)))
    out = ['# ' + (t.title or 'a tune') + ' (ay2midi: the format is in README.md)', 'bar %d %d %d' % (R, t.bar, t.beat)]
    last = None
    for b in range(bars):
        x = ms[b * R:b * R + R]
        k = next(k for k in range(1, R + 1) if R % k == 0 and all(x[i] == x[i % k] for i in range(R)))
        if x[:k] != last:
            last = x[:k]
            out.append('time %d %s' % (b, ' '.join('%g' % round(y, 3) for y in last)))
    for c, p in enumerate(pats):
        out += ['%-4s' % ('ABCDEF'[c] + str(k)) + ' '.join(v) for v, k in p.items()]
    out.append('order')
    out += ['  '.join(order[i:i + 8]) for i in range(0, bars, 8)]
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out) + '\n')


TOKEN = re.compile(r'[-.]|[ksht]?((?:[A-G]#?-?\d)(?:/[A-G]#?-?\d)*)?(e?)(?::(\d+))?')


def read_text(d, ms=None):
    pat, order, times, inorder, bar, title = {}, [], {}, False, None, ''
    for i, l in enumerate(d.decode('utf-8').splitlines(), 1):
        w = l.split()
        if not w or l[0] == '#':
            if i == 1 and w:
                title = l[1:].split(' (ay2midi')[0].strip()
        elif w[0] == 'bar' and len(w) == 4:
            bar = tuple(map(int, w[1:]))
        elif w[0] == 'time':
            times[int(w[1])] = [float(x) for x in w[2:]]
        elif w == ['order']:
            inorder = True
        elif inorder:
            order += [x.split('/') for x in w]
        else:
            for t in w[1:]:
                if not TOKEN.fullmatch(t) or not t:
                    raise Fail('line %d: what is "%s"?' % (i, t))
            pat[w[0]] = w[1:]
    if not order:
        raise Fail('no order in this text')
    R = len(pat[order[0][0]]) if order[0][0] in pat else 0
    bar = bar or (R, R, 3 if R == 12 else 4)
    for b in order:
        for k in b:
            if k not in pat or len(pat[k]) != bar[0]:
                raise Fail('%s: %s' % (k, 'no such line' if k not in pat else '%d steps in it, not %d' % (len(pat[k]), bar[0])))
    if ms:
        times = {0: [ms]}
    if 0 not in times:
        raise Fail('no time of a row: a line "time 0 <ms>" or --ms')
    rows, cur = [], None
    for b in range(len(order)):
        cur = times.get(b, cur)
        rows += [cur[i % len(cur)] for i in range(bar[0])]
    return Tune([[t for b in order for t in pat[b[c]]] for c in range(len(order[0]))], rows, *bar, title)


# ================================================================ the arrangement
KICK, SNARE, CLAP, HAT, PEDAL, OPEN, CRASH, RIDE, SHAKER = 36, 40, 39, 42, 44, 46, 49, 51, 70
#             channel, program (0..127), volume, pan, reverb, chorus
SOUND = {'bass': (0, 38, 112, 64, 6, 0), 'sub': (1, 39, 72, 64, 10, 0), 'gate': (2, 90, 66, 40, 60, 50), 'lead': (3, 81, 78, 60, 88, 52),
         'high': (4, 80, 50, 76, 98, 60), 'riff': (5, 81, 80, 50, 56, 44), 'five': (6, 90, 62, 82, 60, 50), 'pad': (7, 89, 80, 64, 98, 60),
         'glass': (8, 98, 68, 92, 108, 50), 'str': (11, 50, 58, 72, 98, 50), 'rev': (10, 119, 88, 64, 60, 0)}
# arp: which notes of the chord run; rounds: the tune is played so many times, each its own way; four: a straight kick under the full bars; low: a buzz
# below this note is a riff, not the tune; half: a slow song, half the hats; phrase: the tune is moved by octaves a phrase at a time; double: long notes
# of the tune an octave lower too; only: nothing but these instruments; bare: no drums but the tune's own; rock: a wall of two guitars
STYLES = {
    'electro': dict(arp=(0, 1, 2, 3, 1, 2, 3, 2, 0, 1, 2, 3, 4, 3, 2, 1), rounds=2, four=1, low=60, phrase=1,
                    sound=dict(lead=(3, 81, 76, 60, 92, 56), glass=(8, 98, 74, 90, 114, 50))),
    'brass': dict(arp=(0, 2, 1, 2, 3, 2, 1, 2) * 2, low=58, double=1,
                  sound=dict(gate=(2, 62, 58, 42, 56, 30), riff=(5, 87, 62, 50, 50, 30), lead=(3, 80, 80, 60, 80, 50))),
    'chill': dict(arp=(0, 2, 4, 3, 1, 3, 2, 4) * 2, low=60, half=1,
                  sound=dict(bass=(0, 39, 108, 64, 10, 0), lead=(3, 82, 72, 60, 100, 56), gate=(2, 88, 72, 44, 90, 50), glass=(8, 11, 70, 88, 112, 40))),
    'dance': dict(arp=(0, 1, 2, 1, 3, 1, 2, 1) * 2, four=1, low=69, double=1, sound=dict(riff=(5, 81, 74, 48, 46, 40), gate=(2, 90, 62, 42, 60, 50))),
    'bright': dict(arp=(0, 2, 1, 3, 2, 4, 3, 1) * 2, four=1, low=69, sound=dict(riff=(5, 87, 66, 46, 50, 30), high=(4, 80, 44, 78, 100, 60))),
    'square': dict(arp=(0, 3, 1, 3, 2, 3, 1, 4) * 2, rounds=2, four=2, low=99,
                   sound=dict(lead=(3, 80, 82, 60, 90, 54), gate=(2, 81, 54, 40, 50, 40), glass=(8, 98, 66, 92, 112, 50))),
    'trance': dict(arp=(0, 1, 2, 3, 2, 1, 3, 4) * 2, four=1, low=60, sound=dict(riff=(5, 81, 80, 50, 60, 44), glass=(8, 98, 64, 92, 112, 50))),
    'triplet': dict(arp=(0, 1, 2, 3, 2, 1, 0, 2, 4, 3, 2, 1), four=1, low=54, double=1,
                    sound=dict(lead=(3, 82, 74, 60, 92, 54), riff=(5, 81, 74, 50, 60, 44), str=(11, 50, 52, 72, 100, 50))),
    'rock': dict(arp=(0,), low=50, phrase=1, rock=1, only=('bass', 'gate', 'five', 'lead', 'riff'),
                 sound=dict(bass=(0, 34, 122, 64, 8, 0), gate=(2, 30, 96, 26, 22, 0), five=(6, 29, 84, 102, 22, 0), lead=(3, 29, 118, 58, 54, 10), riff=(5, 29, 100, 84, 54, 10))),
    'plain': dict(arp=(0,), low=0, phrase=1, bare=1, only=('bass', 'gate', 'lead'), sound=dict(lead=(3, 80, 92, 64, 60, 30), gate=(2, 81, 74, 50, 50, 30))),
}
SHAPE = {'': (0, 4, 7), 'm': (0, 3, 7), '5': (0, 7, 12), 's': (0, 5, 7)}


class Song:
    """arrange() fills on (notes of the instruments) and drums; times are steps, floats"""

    def __init__(self, tune, style, rounds=None, calm=()):
        C = self.C = STYLES[style]
        self.W, self.B = tune.bar, tune.beat
        self.sub = tune.rows / tune.bar               # rows a step
        self.bars = math.ceil(len(tune.ms) / tune.rows)
        self.rounds = rounds or C.get('rounds', 1)
        self.end = self.bars * self.rounds * self.W
        self.ins = {k: v for k, v in dict(SOUND, **C['sound']).items() if k in C.get('only', SOUND)}
        self.on, self.drums, self.tune, self.calm = collections.defaultdict(list), {}, tune, calm
        self.arrange()

    def note(self, ins, st, ln, p, v):
        if st < self.end and ins in self.ins:
            while p > 108:
                p -= 12
            while p < 20:
                p += 12
            self.on[ins, p].append([st, st + ln, int(min(127, max(1, v)))])

    def drum(self, st, p, v):
        if st < self.end:
            self.drums[st, p] = max(int(min(127, max(1, v))), self.drums.get((st, p), 0))

    def voice(self, toks):
        """tokens -> [step, length, notes, drum, buzz, how loud 0..1]"""
        r, k = [], 1 / self.sub
        for i, t in enumerate(toks):
            if t == '-':
                if r and r[-1][0] + r[-1][1] == i and r[-1][2]:
                    r[-1][1] += 1
            elif t != '.':
                t, _, lv = t.partition(':')
                d = t[0] if t[0] in 'ksht' else ''
                q = t[len(d):]
                e = q.endswith('e')
                q = q.rstrip('e')
                r.append([i, 1, sorted(number(x) for x in q.split('/')) if q else [], d, e, int(lv) / 15 if lv else 1])
        for n in r:
            n[0] = n[0] * k if self.sub != int(self.sub) or n[0] % self.sub else int(n[0] // self.sub)
            n[1] = n[1] * k if self.sub != int(self.sub) or n[1] % self.sub else int(n[1] // self.sub)
        return r

    def role(self, n):
        """what a note of a voice is"""
        ps = n[2]
        pcs = {p % 12 for p in ps}
        if not ps:
            return ''
        if len(pcs) > 1 and not (len(pcs) == 2 and max(ps) - min(ps) > 19):
            return 'chord'
        if max(ps) <= 51:
            return 'bass'
        if n[4] and max(ps) < self.C['low']:
            return 'riff'
        return 'tune'

    def phrases(self):
        """the tune is moved by octaves a whole phrase at a time (a rest of a bar ends one): one note alone moved falls out of the line and is heard as lost"""
        self.move = {}
        for v in self.roles:
            ph = []
            for n in [n for r, n in v if r == 'tune'] + [None]:
                if ph and (n is None or n[0] - ph[-1][0] - ph[-1][1] >= self.W):
                    ps = [x[2][-1] for x in ph]
                    k = min((-36, -24, -12, 0, 12, 24, 36), key=lambda k: (sum(max(0, 64 - p - k) + max(0, p + k - 91) for p in ps), abs(k)))
                    for x in ph:
                        self.move[id(x)] = (k, max(ps) + k > 84)
                    ph = []
                if n:
                    ph.append(n)

    def harmony(self):
        """the chord of each half of a bar, by what sounds in it"""
        H = self.H = self.W // 2
        key = collections.Counter()
        for v in self.roles:
            for r, n in v:
                for p in n[2]:
                    key[p % 12] += n[1]
        scale = {p for p, _ in key.most_common(7)}
        out, last = [], None
        weight = {'chord': 3, 'bass': 2.2, 'riff': 1.2, 'tune': .7}
        sums = [collections.Counter() for _ in range(self.bars * 2)]
        lows = [None] * len(sums)
        for v in self.roles:
            for r, n in v:
                if not n[2]:
                    continue
                for h in range(int(n[0] // H), min(len(sums), math.ceil((n[0] + n[1]) / H))):
                    a = min(n[0] + n[1], (h + 1) * H) - max(n[0], h * H)
                    for p in {x % 12 for x in n[2]}:
                        sums[h][p] += a * weight[r]
                    if r == 'bass' and (lows[h] is None or n[0] % H == 0 and n[0] >= h * H):
                        lows[h] = min(n[2]) % 12
        for w, low in zip(sums, lows):
            if not w:
                out.append(last)
                continue
            best = None
            for root in range(12):
                for q, sh in SHAPE.items():
                    pc = {(root + x) % 12 for x in sh}
                    s = sum(w[p] for p in pc) - .55 * sum(v for p, v in w.items() if p not in pc) + (6 if root == low else 0) + (1.2 if q in ('', 'm') else 0)
                    s -= sum(2.5 for p in pc if p not in scale)
                    s += 1 if last and last[0] == root else 0
                    if best is None or s > best[0]:
                        best = (s, root, q)
            last = (best[1], best[2])
            out.append(last)
        first = next((c for c in out if c), (0, '5'))
        self.chords = [c or first for c in out]

    def spans(self, b):
        """of a bar: (from, how long, the chord)"""
        x, y = self.chords[2 * b:2 * b + 2]
        return [(0, self.W, x)] if x == y else [(0, self.H, x), (self.H, self.H, y)]

    def chord_at(self, b, i):
        return self.chords[2 * b + (i >= self.H)]

    @staticmethod
    def notes(c):
        """a chord near the middle, six notes of it for the runs"""
        s = sorted({55 + ((c[0] + x) % 12 - 55) % 12 for x in SHAPE[c[1]]})
        return (s + [p + 12 for p in s] + [p + 24 for p in s])[:6]

    def arrange(self):
        C, W, B = self.C, self.W, self.B
        ONE = self.bars
        self.roles = [[(self.role(n), n) for n in self.voice(t)] for t in self.tune.tok]
        self.phrases()
        self.harmony()
        kicked, snared, has = [0] * ONE, [0] * ONE, [set() for _ in range(ONE)]
        for v in self.roles:
            for r, n in v:
                b = int(n[0] // W)
                kicked[b] += n[3] == 'k'
                snared[b] += n[3] == 's'
                for q in range(b, min(ONE, math.ceil((n[0] + n[1]) / W))):
                    has[q].add(r)
        full = [kicked[b] + snared[b] > 1 or bool(snared[b]) for b in range(ONE)]
        for b in range(1, ONE - 1):
            full[b] = full[b] or (full[b - 1] and full[b + 1])
        if not any(kicked) and not any(snared) and not C.get('bare'):       # a tune without drums: ours come in with its bass
            full = ['bass' in x or 'riff' in x for x in has]
        calm = {b for a, z in self.calm for b in range(a, z)}
        self.level = level = [0 if not full[b] else 1 if 'bass' not in has[b] or b in calm else 2 for b in range(ONE)]
        new = {b for b in range(ONE) if b % 4 == 0 and (b == 0 or full[b] != full[b - 1] or level[b] != level[b - 1]
                                                        or has[b] ^ has[b - 1] & {'tune', 'chord', 'riff'} and b % 8 == 0)}
        self.full = full
        for rd in range(self.rounds):
            self.theirs(rd, full)
            if C.get('rock'):
                self.wall(rd, full, has, new, snared, kicked)
            elif not C.get('bare'):
                self.ours(rd, full, level, has, new, snared)

    def theirs(self, rd, full):
        """the voices of the tune, every note of them"""
        C, W, B, note, drum = self.C, self.W, self.B, self.note, self.drum
        R, second, quiet, bare, rock = rd * self.bars * W, rd > 0 or self.rounds == 1, C.get('half'), C.get('bare'), C.get('rock')
        for v in self.roles:
            for r, n in v:
                st, ln, ps, d, e, loud = n
                g = .4 + .6 * loud
                s, b, i = R + st, int(st // W), st % W
                acc, on = i % B == 0, full[b]
                if d == 'k':
                    drum(s, KICK, 118 if acc else 104)
                if d == 's':
                    drum(s, SNARE, 112 if i % (2 * B) == B or ln > 1 else 92)
                    if on and i % (2 * B) == B and not bare and not rock:
                        drum(s, CLAP, 84)
                if d == 't':
                    drum(s, 50 if ps[-1] >= 55 else 47 if ps[-1] >= 51 else 45 if ps[-1] >= 47 else 43, 104 if acc else 92) if ps else None
                    continue
                if d == 'h' and (on and not quiet or bare):
                    drum(s, HAT, 50 if acc else 34)
                if r == 'bass':
                    p = ps[0] - (12 if ps[0] > 47 else 0)
                    note('bass', s, min(ln, 6) * .88 if not bare else ln * .92, p, (114 if acc else 98) * g)
                    if on and second:
                        note('sub', s, min(ln, 2) * .7, p + 12, (84 if i % B == B // 2 else 62) * g)
                elif r == 'chord':
                    top = [p for p in ps if p >= 52] or ps
                    top = sorted({p - 12 if p > 79 else p for p in top})[:4]
                    if rock:                          # a triad through a distortion is a mess: the chord's root and fifth
                        c = self.chord_at(b, i)[0]
                        top = [40 + (c - 40) % 12, 47 + (c - 40) % 12, 52 + (c - 40) % 12]
                        for p in top[1:]:
                            note('five', s, ln * .9, p, 96 * g)
                    if ln < 4 or bare or rock:
                        for p in top:
                            note('gate', s, ln * (.92 if bare or rock else .7), p, (92 if acc else 74) * g)
                        if len(ps) == 2 and on and not rock:
                            note('five', s, ln * .6, top[-1], (58 if acc else 46) * g)
                    else:
                        for p in top:
                            note('str', s, ln * .96, p, 74 * g)
                            note('gate', s, min(ln, 3) * .8, p, 84 * g)
                elif r == 'riff':
                    p = ps[-1]
                    note('riff', s, ln * .82, p, (106 if acc else 90) * g)
                    note('five', s, ln * .7, p + 12, (72 if acc else 58) * g) if not rock else None
                elif r == 'tune':
                    p, tall = self.move[id(n)] if C.get('phrase') else (0, 0)
                    p += ps[-1]
                    lo, hi = (60, 92) if C.get('phrase') else (64, 88)
                    while p < lo:
                        p += 12
                    while p > hi:
                        p -= 12
                    v_ = 106 if acc else 96
                    note('lead', s, ln - .12 if ln > 1 else .85 * ln, p, v_ * g)
                    note('high', s, ln - .14 if ln > 1 else .7 * ln, (p - 12 if tall else p + 12) if C.get('phrase') else p + 12 if p < 79 else p,
                         (v_ - (30 if not second else 24)) * g)
                    if ln >= 4:                       # its echo
                        for k in (1, 2, 3):
                            if 3 * k < ln:
                                note('glass', s + 3 * k - (0 if B == 3 else .5), .45, p + (12 if p < 80 else 0), (76 - k * 16) * g)
                    if ln >= 2 and on and C.get('double'):
                        note('five', s, ln * .8, p - 12, 66 * g)

    def ours(self, rd, full, level_, has, new, snared):
        """what the tune does not have: chords under it, runs, the drums' sheen, how a part goes over into the next one"""
        C, W, B, note, drum, ONE = self.C, self.W, self.B, self.note, self.drum, self.bars
        R, second, quiet, swing, arp = rd * ONE * W, rd > 0 or self.rounds == 1, C.get('half'), B == 3, C['arp']
        for b in range(ONE):
            s0, on = R + b * W, full[b]
            level = level_[b] if b > 3 or rd else min(1, level_[b])
            roomy, soft, nxt, late = 'tune' not in has[b], not on, (b + 1) % ONE, b % 16 >= 8
            turn = nxt in new or b % 8 == 7 or level_[nxt] > level_[b]
            for a, ln, c in self.spans(b):
                c = self.notes(c)
                for p in c[:3]:
                    note('pad', s0 + a, ln * .97, p, 74 if on else 84)
                if soft or second and late:
                    note('str', s0 + a, ln * .97, c[2] + 12, 54)
            if 'bass' not in has[b]:
                for q in (0, 1):
                    note('bass', s0 + q * self.H, self.H * .9, 28 + (self.chord_at(b, q * self.H)[0] - 28) % 12, 82 if soft else 96)
            lead8 = b // 8 % 2
            for i in range(W):                        # the run: more of it where nothing is sung
                p = self.notes(self.chord_at(b, i))[arp[i % len(arp)]] + 12
                if roomy or soft:
                    note('glass', s0 + i, .8, p, (78 if i % B == 0 else 56) - (12 if 'chord' in has[b] and on else 0))
                elif lead8 and i % 2 == 0 and not quiet:
                    note('glass', s0 + i, .8, p, 48)
                elif quiet and i % 2 == 0:
                    note('glass', s0 + i, 1.6, p, 52)
            if level > 1 and 'chord' not in has[b] and not quiet:            # the chords breathe between the beats
                for i in range(W):
                    if i % B:
                        for p in self.notes(self.chord_at(b, i))[:3]:
                            note('gate', s0 + i, .5, p + (12 if p < 60 else 0), {1: 44, 2: 78, 3: 58}[i % B])
            if on:
                for i in range(0, W, B):
                    if C.get('four') and level > 1 and not (C['four'] == 2 and rd == 0):
                        drum(s0 + i, KICK, 118)
                for i in range(W):
                    m = i % B
                    if level < 2 and (m or swing and i % 6):
                        continue
                    if swing:
                        drum(s0 + i, (HAT, PEDAL, OPEN)[m], (56, 26, 66)[m])
                    elif quiet:
                        if i % 2 == 0:
                            drum(s0 + i, RIDE if second and late else HAT, 48 if m == 0 else 34)
                    elif m == 2:
                        drum(s0 + i, OPEN if C.get('four') or lead8 else HAT, 74)
                    else:
                        drum(s0 + i, HAT, 52 if m == 0 else 34)
                    if not swing and not quiet and second and late and i % 2:
                        drum(s0 + i, SHAKER, 40)
                if level > 1 and snared[b] == 0 and not (turn and nxt in new):
                    for i in range(B, W, 2 * B):
                        drum(s0 + i, SNARE, 104)
                        drum(s0 + i, CLAP, 80)
            elif b % ONE > 1 or rd:
                for i in range(0, W, B):
                    drum(s0 + i, RIDE, 46)
                for i in range(B // 2, W, B):
                    drum(s0 + i, PEDAL, 36)
            if turn and on and b % 8 == 7:
                for k, p in enumerate((50, 48, 45, 43)):
                    drum(s0 + W - 2 + k / 2, p, 88 + k * 6)
            if turn and not on and full[nxt]:         # the drums run in
                for i in range(W // 2):
                    drum(s0 + W // 2 + i, SNARE, 44 + i * (64 // (W // 2)))
            if turn and nxt in new:
                note('rev', s0 + W - 6 if W > 12 else s0 + 7, 5, 60, 92)
            if b in new and (b or rd):
                drum(s0, CRASH, 104)
            elif b % 8 == 0 and on and b:
                drum(s0, CRASH, 84)

    def wall(self, rd, full, has, new, snared, kicked):
        """a rock band: two guitars of fifths where the tune has no chords, a plain kit; nothing sustained under it"""
        W, B, ONE = self.W, self.B, self.bars
        for b in range(ONE):
            s0 = (rd * ONE + b) * W
            if 'chord' not in has[b] and full[b]:
                for a, ln, c in self.spans(b):
                    root = 40 + (c[0] - 40) % 12
                    for i in range(0, ln, B // 2 or 1):
                        long_ = i % (2 * B) == 0
                        for k, p in enumerate((root, root + 7, root + 12)):
                            if long_ or k < 2:
                                self.note('gate', s0 + a + i, 1.7 if long_ else .5, p, 100 if long_ else 74)
                                self.note('five', s0 + a + i, 1.7 if long_ else .5, p, 94 if long_ else 66)
            if 'bass' not in has[b]:
                for q in (0, 1):
                    self.note('bass', s0 + q * self.H, self.H * .9, 28 + (self.chord_at(b, q * self.H)[0] - 28) % 12, 100)
            if not full[b]:
                continue
            for i in range(0, W, B // 2 if B != 3 else 3):
                self.drum(s0 + i, RIDE if b // 8 % 2 else HAT, 80 if i % B == 0 else 58)
            if not kicked[b]:
                for i in range(0, W, 2 * B):
                    self.drum(s0 + i, KICK, 116)
            if not snared[b]:
                for i in range(B, W, 2 * B):
                    self.drum(s0 + i, SNARE, 114)
            if b % 8 == 7:
                for k, p in enumerate((50, 48, 45, 43)):
                    self.drum(s0 + W - 4 + k, p, 100 + k * 6)
            if b % 8 == 0:
                self.drum(s0, CRASH, 108)

    # ---------------------------------------------------------------- the file
    PPQ = 480

    def midi(self, path, single=False):
        tps = self.PPQ // self.B                      # a beat is a quarter

        def var(n):
            b = bytes((n & 127,))
            while n > 127:
                n >>= 7
                b = bytes((n & 127 | 128,)) + b
            return b

        def track(ev, nm=None):
            out, t = b'', 0
            if nm:
                out += b'\0\xff\x03' + var(len(nm.encode())) + nm.encode()
            for a, _, m in sorted(ev, key=lambda e: e[:2]):
                out += var(a - t) + m
                t = a
            out += var(max(0, end - t)) + b'\xff\x2f\0'
            return b'MTrk' + struct.pack('>I', len(out)) + out

        end = self.end * tps
        ms = self.tune.ms + [self.tune.ms[-1]] * (self.bars * self.tune.rows - len(self.tune.ms))
        head, last = [(0, -2, b'\xff\x58\x04' + bytes((self.W // self.B, 2, 24, 8)))], None
        for k in range(self.rounds):
            for i, d in enumerate(ms):
                q = round(d * 1000 * self.B * self.sub)
                if q != last:
                    head.append((round((k * self.bars * self.W + i / self.sub) * tps), -1, b'\xff\x51\x03' + min(q, 0xFFFFFF).to_bytes(3, 'big')))
                    last = q
        parts, self.count = {}, {}
        for nm, (c, prog, vol, pan, rev, cho) in self.ins.items():
            parts[nm] = [(0, -1, bytes((0xC0 | c, prog)))] + [(0, -1, bytes((0xB0 | c, k, v))) for k, v in ((7, vol), (10, pan), (91, rev), (93, cho), (11, 127))]
        for (nm, p), l in self.on.items():
            c, m = self.ins[nm][0], []
            for a, z, v in sorted(l):                 # the same key again: the note before ends first; twice at once: the louder one
                a = round(a * tps)
                z = min(max(round(z * tps) - 2, a + 10), end - 1)
                if m and m[-1][0] == a:
                    m[-1][1:] = [max(m[-1][1], z), max(m[-1][2], v)]
                    continue
                if m and m[-1][1] >= a:
                    m[-1][1] = a - 1
                m.append([a, z, v])
            for a, z, v in m:
                parts[nm] += [(a, 1, bytes((0x90 | c, p, v))), (max(z, a + 1), 0, bytes((0x80 | c, p, 0)))]
            self.count[nm] = self.count.get(nm, 0) + len(m)
        kit = [(0, -1, bytes((0xB9, 7, 112))), (0, -1, bytes((0xB9, 91, 46)))]
        for (a, p), v in self.drums.items():
            a = round(a * tps)
            kit += [(a, 1, bytes((0x99, p, v))), (min(a + tps // 2, end), 0, bytes((0x89, p, 0)))]
        self.count['drums'] = len(self.drums)
        parts['drums'] = kit
        title = self.tune.title or 'ay2midi'
        used = {k: v for k, v in parts.items() if self.count.get(k)}
        if single:
            tracks = [track(head + [e for v in used.values() for e in v], title)]
        else:
            tracks = [track(head, title)] + [track(v, k) for k, v in used.items()]
        with open(path, 'wb') as f:
            f.write(b'MThd' + struct.pack('>IHHH', 6, 0 if single else 1, len(tracks), self.PPQ) + b''.join(tracks))
        self.seconds = sum(ms) * self.rounds / 1000

    def sketch(self):
        ch = ['/'.join(dict.fromkeys(NAMES[c[0]] + c[1].replace('s', 'sus') for c in self.chords[2 * b:2 * b + 2])) for b in range(self.bars)]
        return ('  %d bars x %d, %d:%02d; %s\n  drums in the bars: %s\n  chords: %s%s' % (
            self.bars, self.rounds, self.seconds // 60, self.seconds % 60, ', '.join('%s %d' % x for x in self.count.items() if x[1]),
            ''.join('.-#'[x] for x in self.level), ' '.join(ch[:32]), ' ...' if len(ch) > 32 else ''))


def keep(path):
    if os.path.exists(path):                          # it may have been edited by hand
        os.replace(path, path + '.bak')


def render(a, mid):
    print('  ' + mid)
    if a.wav:
        subprocess.run(['fluidsynth', '-ni', '-g', '0.35', '-F', os.path.splitext(mid)[0] + '.wav', a.sf2, mid], check=True, stdout=subprocess.DEVNULL)


def scored(a, base, score, tune=None):
    """a score: written by Claude (--ai), changed by it, or only played"""
    sys.modules.setdefault('ay2midi', sys.modules[__name__])
    import ay2midi_ai as ai
    if a.ai:
        if tune:
            with tempfile.TemporaryDirectory() as t:
                write_text(tune, t + '/t')
                with open(t + '/t', encoding='utf-8') as f:
                    text = f.read()
        song = ai.arrange(text if tune else '', a, tune, score)
        path = a.input if score else base + '-ai.txt'
        keep(path)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(song.text.rstrip() + '\n')
        print('  the score: ' + path)
    else:
        song = ai.Score(score, a.ms)
        if song.wrong:
            raise Fail('; '.join(song.wrong[:9]))
    mid = a.out or base + ('.mid' if score else '-ai.mid')
    song.midi(mid, a.single)
    print(song.sketch())
    for x in song.remarks(tune):
        print('  ? ' + x)
    render(a, mid)


def main():
    p = argparse.ArgumentParser(description='AY / YM music (PT3, PSG) -> General MIDI: the tune off the registers, arranged anew. See README.md.')
    p.add_argument('input', help='.pt3 (TurboSound too), .psg, or the .txt this tool wrote')
    p.add_argument('-o', '--out', help='the MIDI file (the name of the input with .mid)')
    p.add_argument('-s', '--style', choices=sorted(STYLES), help='electro; triplet where a bar is 12 steps')
    p.add_argument('--all', action='store_true', help='every style: NAME-<style>.mid')
    p.add_argument('--text', help='where the tune by steps goes (NAME.txt; an existing one is kept as NAME.txt.bak); "none": nowhere')
    p.add_argument('--ai', action='store_true', help='Claude arranges it (needs Claude Code): NAME-ai.txt, a score to edit, and NAME-ai.mid; of a score: changes it')
    p.add_argument('--wish', default='', help='--ai: what you want, in your words, any language')
    p.add_argument('--model', default='claude-opus-5-6', help='--ai: the model')
    p.add_argument('--effort', default='high', choices=('low', 'medium', 'high', 'xhigh', 'max'), help='--ai: how long it thinks')
    p.add_argument('--budget', type=float, default=5, help='--ai: at most so many dollars (list price) for each of up to three answers')
    p.add_argument('--rounds', type=int, help='play the tune so many times')
    p.add_argument('--calm', default='', help='bars with fewer drums: 24-28,56-60 (from 0, the last not included)')
    p.add_argument('--rows', help='only these rows: 64-512')
    p.add_argument('--row', help='PSG: frames a row, 6 or, of two lengths by turns, 4,3')
    p.add_argument('--bar', type=int, choices=(12, 16), help='steps a bar')
    p.add_argument('--ms', type=float, help='.txt: a row in milliseconds')
    p.add_argument('--clock', type=float, default=1773400, help="the chip's clock in Hz (1773400: ZX Spectrum 128; Pentagon 1750000, Atari ST 2000000, CPC 1000000)")
    p.add_argument('--fps', type=float, default=50, help='frames a second (50)')
    p.add_argument('--tune', type=float, help='how far the tune is from A = 440 Hz, in semitones (found by itself)')
    p.add_argument('--single', action='store_true', help='one track (format 0), for simple players')
    p.add_argument('--wav', action='store_true', help='render with fluidsynth too')
    p.add_argument('--sf2', default='/usr/share/sounds/sf2/FluidR3_GM.sf2')
    a = p.parse_args()
    base = os.path.splitext(a.out or a.input)[0]
    try:
        with open(a.input, 'rb') as f:
            d = f.read()
        print(os.path.basename(a.input))
        calm = [tuple(map(int, x.split('-'))) for x in a.calm.split(',') if x]
        if a.wish and not a.ai:
            raise Fail('--wish goes with --ai')
        if re.search(rb'(?m)^part ', d) and a.input.lower().endswith('.txt'):
            return scored(a, base, d.decode('utf-8'))
        if d[:4] == b'PSG\x1a':
            tune = listen(read_psg(d), a)
        elif a.input.lower().endswith('.txt'):
            tune = read_text(d, a.ms)
        else:
            tune = listen(read_pt3(d), a)
        if not a.input.lower().endswith('.txt') and a.text != 'none':
            path = a.text or base + '.txt'
            keep(path)
            write_text(tune, path)
            print('  the tune: ' + path)
        if a.ai:
            return scored(a, base, None, tune)
        style = a.style or ('triplet' if tune.beat == 3 else 'electro')
        for s in sorted(STYLES) if a.all else [style]:
            out = '%s-%s.mid' % (base, s) if a.all else a.out or base + '.mid'
            song = Song(tune, s, a.rounds, calm)
            song.midi(out, a.single)
            print('%s: %s' % (s, out) if a.all else song.sketch() + '\n  %s: %s' % (s, out))
            if a.wav:
                subprocess.run(['fluidsynth', '-ni', '-g', '0.35', '-F', os.path.splitext(out)[0] + '.wav', a.sf2, out], check=True, stdout=subprocess.DEVNULL)
    except (Fail, OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit('ay2midi: %s' % e)


if __name__ == '__main__':
    main()
