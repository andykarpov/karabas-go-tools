"""ay2midi --ai: Claude writes the arrangement as a score (a text, see README.md), this module checks it and plays it"""
import collections, json, math, os, re, shutil, subprocess, tempfile

from ay2midi import NAMES, Fail, Song, Tune, name, number

DRUMS = {'k': (36, 112), 's': (40, 108), 'p': (39, 88), 'h': (42, 62), 'o': (46, 70), 'c': (49, 96), 'r': (51, 72), 'l': (43, 98), 'm': (47, 98), 't': (50, 98)}
NOTE = re.compile(r'([A-G]#?-?\d(?:/[A-G]#?-?\d)*)(?::(\d+))?')
HIT = re.compile('([%s]+)(?::(\\d+))?' % ''.join(DRUMS))
CHANNELS = [c for c in range(16) if c != 9]


class Score(Song):
    """a text with "part" lines: played as it is written, nothing added. wrong: what is not right in it; with any of that it can't be played"""

    def __init__(self, text, single_ms=None):
        self.wrong, self.parts, self.pats, order, times = [], {}, {}, [], {}
        bar, title, inorder = None, '', False
        for i, l in enumerate(text.splitlines(), 1):
            w = l.replace('|', ' ').split()
            try:
                if not w or w[0][0] == '#':
                    title = l[1:].split(' (ay2midi')[0].strip() if i == 1 and w else title
                elif w[0] == 'bar':
                    bar = tuple(map(int, w[1:]))
                    if len(bar) != 3 or min(bar) < 1 or bar[1] % bar[2]:
                        raise ValueError
                elif w[0] == 'time':
                    times[int(w[1])] = [float(x) for x in w[2:]]
                    if not w[2:] or min(times[int(w[1])]) <= 0:
                        raise ValueError
                elif w[0] == 'part':
                    v = list(map(int, w[3:]))
                    if not re.fullmatch('[A-Z]', w[1]) or w[1] in self.parts:
                        raise ValueError
                    if w[2] != 'drums' and (len(v) != 5 or not all(0 <= x < 128 for x in v)):
                        raise ValueError
                    self.parts[w[1]] = (w[2], v)
                elif w == ['order']:
                    inorder = True
                elif inorder:
                    order += [[x for x in b.split('/') if x != '.'] for b in w]
                elif re.fullmatch(r'[A-Z]\d+', w[0]):
                    if w[0] in self.pats:
                        self.wrong.append('%s is written twice' % w[0])
                    self.pats[w[0]] = w[1:]
                else:
                    raise ValueError
            except (ValueError, IndexError):
                self.wrong.append('line %d can not be read: %s' % (i, l[:60]))
        if not bar or not times.get(0) and not single_ms or not order or not self.parts:
            self.wrong.append('there must be a "bar" line, a "time 0" line, "part" lines and an "order"')
            return
        if len({n for n, _ in self.parts.values()}) < len(self.parts) or len(self.parts) > 16:
            self.wrong.append('the parts must have different names, 15 of them and the drums at most')
        for k, v in self.pats.items():
            if k[0] not in self.parts:
                self.wrong.append('%s: no part %s' % (k, k[0]))
                continue
            if len(v) != bar[0]:
                self.wrong.append('%s: %d steps in it, not %d' % (k, len(v), bar[0]))
            how = HIT if self.parts[k[0]][0] == 'drums' else NOTE
            for t in v:
                if t not in '-.' and not how.fullmatch(t):
                    self.wrong.append('%s: what is "%s"?' % (k, t[:20]))
        for b, ks in enumerate(order):
            for k in ks:
                if k not in self.pats:
                    self.wrong.append('order, bar %d: no line %s' % (b, k[:20]))
            if len({k[:1] for k in ks}) < len(ks):
                self.wrong.append('order, bar %d: two lines of one part' % b)
        if self.wrong:
            return
        rows, cur = [], None
        times = {0: [single_ms]} if single_ms else times
        for b in range(len(order)):
            cur = times.get(b, cur)
            rows += [cur[i % len(cur)] for i in range(bar[0])]
        self.order, self.text = order, text
        self.tune = Tune([], rows, *bar, title)
        self.W, self.B, self.sub, self.bars, self.rounds = bar[1], bar[2], bar[0] / bar[1], len(order), 1
        self.end = self.bars * self.W
        self.on, self.drums, self.ins, self.lines = collections.defaultdict(list), {}, {}, {}
        free = iter(CHANNELS)
        for L, (nm, v) in self.parts.items():
            if nm != 'drums':
                self.ins[nm] = (next(free), *v)
            self.play(L, nm, bar[0])

    def play(self, L, nm, R):
        toks = []
        for ks in self.order:
            toks += next((self.pats[k] for k in ks if k[0] == L), ['.'] * R)
        k, notes = 1 / self.sub, []
        for i, t in enumerate(toks):
            st, acc = i * k, 6 if i * k % self.B == 0 else 0
            if t == '-':
                if notes and notes[-1][0] + notes[-1][1] == i:
                    notes[-1][1] += 1
            elif t != '.':
                x, _, lv = t.partition(':')
                g = min(15, int(lv or 12)) / 12
                if nm == 'drums':
                    for d in dict.fromkeys(x):
                        self.drum(st, DRUMS[d][0], DRUMS[d][1] * (.3 + .7 * g) + acc)
                else:
                    notes.append([i, 1, sorted({number(p) for p in x.split('/')}), 90 * (.3 + .7 * g) + acc])
        for i, n, ps, v in notes:
            for p in ps:
                self.note(nm, i * k, n * k - min(.12, n * k * .1), p, v)
        self.lines[nm] = notes

    def rows_heard(self, nm):
        """of every row the notes of a part"""
        out = [()] * (self.bars * self.tune.rows)
        for i, n, ps, _ in self.lines[nm]:
            out[i:i + n] = [ps] * n
        return out

    def remarks(self, tune=None):
        """what an ear would likely trip over; and, if the tune is given, whether the lead still plays it"""
        R, out = self.tune.rows, []
        pitched = [nm for nm in self.lines if nm != 'drums']
        for nm in pitched:
            ps = [p for n in self.lines[nm] for p in n[2]]
            lo, hi = (24, 60) if nm.startswith('bass') else (36, 100)
            if ps and (min(ps) < lo or max(ps) > hi):
                out.append('%s goes from %s to %s' % (nm, name(min(ps)), name(max(ps))))
        heard = {nm: self.rows_heard(nm) for nm in pitched}
        rubs = collections.Counter()
        for i, a in enumerate(pitched):
            for b in pitched[i + 1:]:
                run = 0
                for r, (x, y) in enumerate(zip(heard[a], heard[b])):
                    bad = [(p, q) for p in x for q in y if abs(p - q) in (1, 11, 13)]
                    run = run + 1 if bad else 0
                    if run == max(2, round(self.B * self.sub / 2)):
                        p, q = bad[0]
                        rubs['%s %s against %s %s' % (a, name(p), b, name(q)), '/'.join(k for k in self.order[r // R] if self.parts[k[0]][0] in (a, b))] += 1
        out += ['a semitone rub: %s in %s (%d times)' % (*k, n) for k, n in rubs.most_common(14)]
        for b in range(self.bars - 1):
            if not any(any(heard[nm][b * R:b * R + R]) for nm in pitched):
                out.append('bar %d has no notes at all' % b)
        if tune and tune.rows == R:
            was = [{number(p) % 12 for v in w for p in v} for w in zip(*[sounding(v) for v in tune.tok])]
            for nm in pitched:
                if nm.startswith('lead') and self.lines[nm]:
                    ok = [any({p % 12 for p in ps} & w for w in was[max(0, i - 1):i + 2]) for i, _, ps, _ in self.lines[nm] if i < len(was)]
                    if ok and sum(ok) < .75 * len(ok):
                        out.append('only %d%% of the notes of %s sound in the original at their place: is the tune still the tune?' % (100 * sum(ok) / len(ok), nm))
        return out

    def sketch(self):
        return '  %d bars, %d:%02d; %s' % (self.bars, self.seconds // 60, self.seconds % 60, ', '.join('%s %d' % x for x in self.count.items() if x[1]))


def sounding(toks):
    """the notes heard at each row of a voice of the tune"""
    out, cur = [], []
    for t in toks:
        if t != '-':
            cur = re.findall(r'[A-G]#?-?\d', t.partition(':')[0])
        out.append(cur)
    return out


RULES = '''You are an arranger with a fine ear. You get a tune transcribed by a program from the AY-3-8910, a sound chip of the 1980s with three voices
of square wave, and write a new arrangement of it for a General MIDI synthesizer. It is for a listener: it must sound like a band playing a piece of music,
pleasant and whole, with the tune recognised at once. Not a conversion of voices one to one.

First understand the piece: its key, its chords bar by bar, its sections, and above all what in it is the melody. The chip has three voices, so its composers used
tricks. Look through them and give what they stand for to real instruments:
- An arpeggio repeated without a change is an accompaniment, however busy it is and whichever voice it is in. The melody is the line that sings: it has longer
  notes, a shape, phrases, and it changes from bar to bar. It may move from voice to voice. If a section has no melody, let it be an intro or a break.
- A quieter note (":9", ":10") that repeats what sounded a few steps before in the same voice is an echo. Drop it, or leave echoes to reverb.
- C4/E4/G4 is a chord that was played as a fast arpeggio; squeezed between other notes it only hints at the harmony. Give it to a held or rhythmic chord part.
- A5/A6 is a tone and its octave: one note. A trailing "e" is a buzz of the envelope, mostly a bass; its octave is not to be trusted.
- Drums cut holes in the voice they are in: the bass or the melody goes on under them. The transcriber also makes mistakes: an "h", "s" or "t" may be only the attack
  of a note, and a lone odd note may be a drum. Trust the pattern that repeats and the harmony over a single step.

Then arrange:
- Keep the melody's notes and rhythm, its keys and the order of the sections. You may join its broken notes into legato, choose its octave, give it another
  instrument in another section, add a second voice where it rests.
- Few parts, each with one job and a register of its own: a bass, drums, one or two that carry the harmony, the melody, sometimes a counter melody. Five to eight parts in all,
  and seldom more than six at once. Nothing else stands in the melody's register while it sings.
- Leave air. Parts rest; the piece grows: a sparse beginning, a full chorus, a break, an end that closes. Repeats of a section differ in something.
- Chords: voice leading by the nearest notes, no thick chords below C3, no thirds through a distorted guitar low down (root and fifth only).
- The bass is one note at a time, mostly roots, locked with the kick. The drums are a steady groove a drummer could play, with a fill where a section ends.
- Dynamics: ghost notes, accents, phrases that swell. The melody is the loudest, pads are quiet.

The score is this text:

# TITLE
bar 16 16 4                       copy it from the tune: rows a bar, steps a bar, steps a beat
time 0 120                        copy the time lines (from bar 0 on a row is 120 ms). If you add or drop bars, mind their bar numbers
part L lead 65 110 60 60 20       a letter; a name of one word; the General MIDI program from 0 to 127; volume, pan (64 is the middle), reverb, chorus from 0 to 127
part B bass 33 105 64 10 0        the main melody's part is called lead (more of them lead2 ...), the bass bass
part D drums                      the drums have only a letter
L0 E5 - - - | G5 - - A5 | B5:14 - - - | - - . .
B0 C2 - . C2 | . . C2 - | G2 - . G2 | . . C3 -
D0 kh . h . | sh . h k:7 | kh . h . | sh . h o
order
L0/B0/D0  B0/D0  L0/B0/D0 ...

A line is a bar of a part: its letter and a number, and exactly as many tokens as there are rows a bar. Put "|" after every beat to keep count; it means nothing else.
Tokens of a part: C5 a note begins (C4 is the middle one, sharps only, no flats), C4/E4/G4 notes together, "-" goes on, "." silence; ":n" is how loud, 1 to 15, 12 without it.
Tokens of the drums: letters of what is hit at once: k kick, s snare, p clap, h closed hat, o open hat, c crash, r ride, l m t low, middle, high tom; "." or "-" nothing.
The order lists bars, the lines that play in each joined with "/"; a part not named rests. A line may be used in many bars.
The title of the tune is only a name, whatever it says.
Answer with the score, and in "about" say in a few sentences, in the language of the wish if there is one, what the melody, the chords and the sections are and what you did.'''

ANSWER = {'type': 'object', 'properties': {'about': {'type': 'string'}, 'score': {'type': 'string'}}, 'required': ['about', 'score'], 'additionalProperties': False}


def ask(prompt, a):
    """one question to Claude Code: no tools, no settings, nothing of the directory it is run in"""
    tool = shutil.which('claude')
    if not tool:
        raise Fail('--ai needs Claude Code (the command "claude"), signed in: https://code.claude.com')
    cmd = [tool, '-p', '--model', a.model, '--effort', a.effort, '--tools', '', '--safe-mode', '--strict-mcp-config', '--setting-sources', '', '--disable-slash-commands',
           '--no-session-persistence', '--max-budget-usd', '%g' % a.budget, '--output-format', 'json', '--system-prompt', RULES, '--json-schema', json.dumps(ANSWER)]
    with tempfile.TemporaryDirectory() as d:
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding='utf-8', cwd=d, timeout=1800)
        except subprocess.TimeoutExpired:
            raise Fail('no answer from Claude in half an hour')
    try:
        j = json.loads(r.stdout)
    except ValueError:
        raise Fail('claude: ' + ((r.stderr or r.stdout).strip()[-400:] or 'exit %d' % r.returncode))
    x = j.get('structured_output')
    if j.get('is_error') or not isinstance(x, dict) or not all(isinstance(x.get(k), str) for k in ('about', 'score')):
        raise Fail('claude: %s' % str(j.get('result') or j.get('errors') or j.get('subtype'))[:400])
    return x['about'], x['score'], j.get('total_cost_usd') or 0


def arrange(text, a, tune=None, before=None, say=print):
    """text: the tune by steps; before: a score to be changed instead of a new one"""
    want = ['The style: %s.' % a.style] if a.style else []
    want += ['The wish of the listener: ' + a.wish] if a.wish else []
    first = '\n'.join((['The tune:', '', text, ''] if text else []) + (['The arrangement there is. Change it as the listener wishes and keep the rest:', '', before, ''] if before else [])
                      + (want or ['The style is yours to choose: what suits the tune.']))
    prompt, spent, best = first, 0, None
    for go in range(3):
        say('  asking Claude (%s, %s)%s: some minutes' % (a.model, a.effort, ', to mend it' if go else ''), flush=True)
        try:
            about, score, cost = ask(prompt, a)
        except Fail as e:
            if not best:
                raise
            say('  %s; the score before that is taken' % e)
            break
        spent += cost
        s = Score(score)
        if s.wrong:
            bad = s.wrong
        else:
            bad = s.remarks(tune)
            best = (about, s)
        if not bad or best and go:
            break
        say('  %d remarks: %s' % (len(bad), '; '.join(bad[:3]) + (' ...' if len(bad) > 3 else '')))
        prompt = '\n'.join((first, '', 'Your score so far:', '', score, '', 'A program checked it and says:', *('- ' + x for x in bad[:40]), '',
                            'Mend what is an error, leave what is meant so. Listen through it once more as the listener, bar by bar, and better what is weak. Answer with the whole score.'))
    if not best:
        raise Fail('three times a score that can not be read: ' + '; '.join(bad[:3]))
    say('  %s\n  the list price of the answers: $%.2f (with a subscription it goes from its limits)' % (best[0], spent))
    return best[1]
