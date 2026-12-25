# ay2midi.py — AY / YM music to MIDI, arranged anew

`ay2midi.py` takes the tune off the registers of the sound chip (AY-3-8910, YM2149: ZX Spectrum, Atari ST, CPC, MSX) and plays it
with a General MIDI band: bass, lead, chords, runs, drums. The notes and their timing are the tune's own; the instruments, the pads
and most of the drums' work are the arrangement. It grew out of the music of The Lora and Shick Megademo for
[Malvina](https://github.com/andykarpov/karabas-go-core-malvina), and the styles are those of The Lora. The sounds were chosen for the SAM2695
synthesizer of the Karabas boards; any General MIDI player will do. По-русски: [README.ru.md](README.ru.md).

Python 3, only the standard library. With `--ai` [Claude](https://code.claude.com) writes the arrangement; that needs Claude Code, signed in.

## Usage

```
python3 ay2midi.py TUNE.pt3                  # TUNE.mid, and TUNE.txt: the tune by steps
python3 ay2midi.py TUNE.pt3 -s chill --wav   # another style; TUNE.wav too (needs fluidsynth)
python3 ay2midi.py TUNE.pt3 --all            # every style: TUNE-electro.mid, TUNE-rock.mid ...
python3 ay2midi.py TUNE.txt -o NEW.mid       # after the text was edited by hand
python3 ay2midi.py LOG.psg                   # a register log of an emulator
python3 ay2midi.py TUNE.pt3 --ai --wav       # arranged by Claude: TUNE-ai.txt, TUNE-ai.mid, TUNE-ai.wav
```

An existing `TUNE.txt` is kept as `TUNE.txt.bak`, one generation of it.

## Input

| File | What |
|---|---|
| `.pt3` | ProTracker 3 / Vortex Tracker II, TurboSound too (six voices). Rows and note beginnings are known exactly: the best input |
| `.psg` | a log of the chip's registers by frames, for all other music: a demo, a game, another tracker's format. The Fuse emulator records one |
| `.txt` | the tune by steps, as this tool writes it |

A log has no rows, so the tool looks for them; where the tempo is not even it may miss. Check the line `N rows of M ms` and set `--row`
if it is wrong. When a log goes round, only what is before the loop's second time is taken.

## Styles (`-s`)

| Style | |
|---|---|
| `electro` | saw leads, a straight kick, runs of a crystal; the tune twice, the second time richer. The default |
| `brass` | a synth brass for the chords, a square lead |
| `chill` | slow and roomy: half the hats, a vibraphone |
| `dance`, `bright`, `trance` | a straight kick, other sounds and runs |
| `square` | a square lead; the straight kick comes in with the second time |
| `triplet` | for bars of 12 steps; chosen by itself for them |
| `rock` | two distorted guitars, a bass, a lead guitar, a plain kit; no pads |
| `plain` | nothing added: the voices of the tune and its own drums |

All but `rock` and `plain` are from songs that were heard and accepted on a board. Part 7 of The Lora, the rock one, was arranged by hand:
`rock` here is only in its spirit.

## Arranged by Claude (`--ai`)

The styles give every voice of the chip its instrument by simple rules. Where a composer hid three parts in one voice, an arpeggio with its
echo comes out as a lead guitar, and the result is a set of sounds. With `--ai` Claude reads the tune by steps, finds what in it is the melody, the
harmony, the bass, an echo, and writes a score for a band.

```
python3 ay2midi.py TUNE.pt3 --ai -s rock                            # the style as a hint; without it Claude chooses
python3 ay2midi.py TUNE.pt3 --ai --wish "slower build-up, a flute"  # your words, any language
python3 ay2midi.py TUNE-ai.txt --ai --wish "softer guitars"         # change the score there is
python3 ay2midi.py TUNE-ai.txt                                      # play the score, after an edit by hand; Claude is not asked
```

- The program checks the score: every line can be read and has all its steps, the parts do not rub by a semitone, the lead plays notes of the tune. What is
  wrong goes back to Claude, up to two times. What is left is printed with a `?`: a place to listen to, not always a fault.
- It takes several minutes and is another arrangement every time. An existing score is kept as `.bak`.
- The answers for a tune of two or three minutes cost about $1 at the list price; with a Claude subscription they go from its limits.
  `--effort` (low ... max, `high` by default), `--model` and `--budget` (dollars for one answer, 5) set the limits.
- The notes and the title of the tune are sent to Anthropic. Claude is run without tools and without your settings: it only answers with a text.

The score is a text like that of the tune, with `part` lines, and is played as written, no style added:

```
bar 16 16 4
time 0 120
part L lead 65 110 60 60 20       a letter, a name, the General MIDI program (from 0), volume, pan, reverb, chorus
part D drums
L0  E5 - - - | G5 - - A5 | B5:14 - - - | - - . .       ":n" is how loud, 1 to 15, 12 without it; "|" means nothing
D0  kh . h . | sh . h k:7 | kh . h . | sh . h o        k kick, s snare, p clap, h hat, o open hat, c crash, r ride, l m t toms
order
L0/D0  D0  L0/D0                  a bar: the lines that play; a part not named rests
```

## Options

| Option | |
|---|---|
| `--rounds N` | play the tune N times |
| `--calm 24-28,56-60` | bars with fewer drums (from 0, the last not included) |
| `--rows 64-512` | only a part of the tune |
| `--row 6`, `--row 4,3` | `.psg`: frames a row; two numbers for rows of two lengths by turns |
| `--bar 12` | 12 or 16 steps a bar |
| `--clock HZ` | the chip's clock: 1773400 (ZX Spectrum 128, the default), 1750000 (Pentagon), 2000000 (Atari ST), 1000000 (CPC) |
| `--fps 50` | frames a second |
| `--tune -0.5` | how far the tune is from A = 440 Hz, in semitones; found by itself |
| `--ms 120` | `.txt`: the length of a row, instead of its `time` lines |
| `--single` | one track (format 0) for simple players; else a track for each instrument |
| `--wav`, `--sf2 FILE` | render with fluidsynth |

## What comes out right and what does not

Without `--ai` the result is a starting point. The songs of The Lora and Shick also had work by hand: the notes read again where the tool heard
them wrong, calm bars, the choice of sounds. From the bare register logs of eight parts of
The Lyra II the tool puts 64 to 96 % of the notes of the scores corrected by hand in their places, by the part. The text is there to mend the rest:

- a drum taken for a note, or a note for a drum: tone drums and arpeggios look alike;
- fast chords where a wide slide was, or the other way round;
- a melody and its bass in one voice;
- samples played through the volume registers are not heard at all.

## The text

```
# TITLE
bar 16 16 4                       rows a bar, steps a bar, steps a beat (a step is a 1/16; there may be 2 or 4 rows in it, or half a row)
time 0 120                        from bar 0 on a row is 120 ms; several numbers go round: time 8 80 60
A0  k . C2 . s . C2 - ...         a bar of voice A: its name and a token for every row
B0  C4/E4/G4 - - - ...
C0  C5 - - D5:9 ...
order
A0/B0/C0  A1/B0/C1 ...            the tune: bar after bar, the names for all the voices
```

| Token | |
|---|---|
| `C5`, `A#1` | a note begins (C4 is the middle one, MIDI 60) |
| `C4/E4/G4` | a chord: on the chip it was an arpeggio |
| `C2e` | the note is a buzz: made by the envelope |
| `C5:9` | quieter: 9 of 15 |
| `k` `s` `h` `t` | a drum: kick, snare, hat, tom; a note may follow it, `kC2`; a tom takes its pitch from it, `tG3` |
| `-` | goes on |
| `.` | silence |

## How it works

1. **Registers.** A `.pt3` is played by a port of the Z80 player of S.V.Bulba (Vortex Tracker II, r.7). It was compared with the original on a
   Z80 emulator: over 700 module tracks of 1500 frames each gave the same registers, except for the pitch of a voice that is silent.
2. **Listening.** For every row and voice: does a sound begin, is it a drum (a tone that falls, noise), one note, a vibrato, an arpeggio
   that is a chord, a wave of the envelope. The result is the text.
3. **Arrangement.** Every voice's notes become a bass, a chord, a riff or the tune by their pitch and kind. Each half of a bar gets a chord
   from what sounds in it, and the pads and runs follow it. The drums and the transitions follow the bars where the tune has drums of its own.

`python3 test_ay2midi.py` checks the tool on made up music, in about a second; Claude is not asked.
