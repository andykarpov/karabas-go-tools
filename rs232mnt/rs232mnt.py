#!/usr/bin/env python3
"""RS-232 Mounter, the PC side: TRD images on drives A..D of the vDOS of TR-DOS Mounter.

The TR-DOS Mounter plugin of Wild Commander ("Mount RS-232") puts a vDOS in the
TS-Conf machine that asks this script for each sector over its RS-232 port (the
16550 at #F8EF..#FFEF). On the Karabas Go / Mini / Mini G that port is the core
serial port of the board's USB (CDC 1, /dev/serial/by-id/usb-Karabas_Go_*-if02).

The protocol (vdos_sjasmplus/rsemu.asm of the plugin, rs232mnt.cpp of zx-evo
pentevo/tools/rs232mnt, both of TS-Labs and Alex Rider):
  request  AA 55 drive op track sector crc   op 5 = read, 6 = write;
                                             crc = XOR of the 6 bytes before it
  read     answer CC EE data[256] crc        crc = CC ^ EE ^ XOR of the data
  write    data[256] crc after the request   crc = XOR of the data; no answer
The sector is at (track * 16 + sector) * 256 of the image. A drive without an
image reads zeros. Writes go into the image file at once (-ro: not at all).
A write is not answered, so a sector whose bytes were lost on the way is
dropped: its CRC is wrong, or (the XOR does not see lost zero bytes) the next
request is inside its 256 bytes; the requests after it are found again there.
A sector whose data holds a whole valid request is dropped too (rare).

Only the standard library on Linux / macOS (termios); on Windows pyserial.
"""
import argparse
import glob
import os
import sys
import time

TOKEN = b'\xAA\x55'
ANSWER = b'\xCC\xEE'
OP_RD, OP_WR = 5, 6
SECTOR = 256
DEFAULT_GLOB = '/dev/serial/by-id/usb-Karabas_Go_*-if02'


def xor(data, start=0):
    for b in data:
        start ^= b
    return start


class Mounter:
    """The protocol, without the port: feed() takes the bytes received, returns those to send."""

    def __init__(self, images, read_only=False, log=print, verbose=False):
        self.images = images            # 4 x (file object or None)
        self.read_only = read_only
        self.verbose = verbose
        self.log = log
        self.buf = bytearray()
        self.write_req = None           # (drive, track, sector) waiting for its data
        self.stats = {'read': 0, 'write': 0, 'bad request': 0, 'bad data': 0}

    def offset(self, track, sector):
        return (track * 16 + sector) * SECTOR

    def read_sector(self, drive, track, sector):
        f = self.images[drive] if drive < 4 else None
        if f is None:
            return bytes(SECTOR)
        f.seek(self.offset(track, sector))
        data = f.read(SECTOR)
        if len(data) < SECTOR:
            self.log('drive %s: track %d sector %d is past the end of the image'
                     % ('ABCD'[drive], track, sector))
        return data + bytes(SECTOR - len(data))

    def write_sector(self, drive, track, sector, data):
        f = self.images[drive] if drive < 4 else None
        if f is None or self.read_only:
            return
        f.seek(self.offset(track, sector))
        f.write(data)
        f.flush()

    @staticmethod
    def is_request(b):
        return (len(b) >= 7 and b[0] == 0xAA and b[1] == 0x55 and xor(b[:6]) == b[6]
                and b[3] in (OP_RD, OP_WR) and b[2] <= 3 and b[5] <= 15)

    def request_at(self, data):
        """The offset of a whole request in data, -1 if none."""
        i = data.find(TOKEN)
        while 0 <= i <= len(data) - 7:
            if self.is_request(data[i:i + 7]):
                return i
            i = data.find(TOKEN, i + 1)
        return -1

    def feed(self, data):
        self.buf += data
        out = bytearray()
        while True:
            if self.write_req:
                if len(self.buf) < SECTOR + 1:
                    break
                data, crc = bytes(self.buf[:SECTOR]), self.buf[SECTOR]
                drive, track, sector = self.write_req
                self.write_req = None
                # Bytes lost on the way: a wrong CRC, or (XOR does not see lost zero
                # bytes, and a request XORs to 0) the next request inside the data.
                # The 257 bytes are then searched again for that request.
                if xor(data) != crc or self.request_at(data) >= 0:
                    self.stats['bad data'] += 1
                    self.log('write %s:%d:%d: bytes lost, not written' % ('ABCD'[drive], track, sector))
                    continue
                del self.buf[:SECTOR + 1]
                self.write_sector(drive, track, sector, data)
                self.stats['write'] += 1
                continue
            i = self.buf.find(TOKEN)
            if i < 0:                   # keep a last AA: it may be the start of a token
                del self.buf[:max(0, len(self.buf) - 1)]
                break
            del self.buf[:i]
            if len(self.buf) < 7:
                break
            drive, op, track, sector = self.buf[2:6]
            if not self.is_request(self.buf[:7]):
                self.stats['bad request'] += 1
                del self.buf[:1]        # not a request: look for the next token
                continue
            del self.buf[:7]
            if self.verbose:
                self.log('%s %s: track %3d sector %2d' % ('read ' if op == OP_RD else 'write',
                                                         'ABCD'[drive], track, sector))
            if op == OP_RD:
                data = self.read_sector(drive, track, sector)
                out += ANSWER + data + bytes((xor(data, ANSWER[0] ^ ANSWER[1]),))
                self.stats['read'] += 1
            else:
                self.write_req = (drive, track, sector)
        return bytes(out)


class PosixPort:
    def __init__(self, path, baud):
        import termios
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
        a = termios.tcgetattr(self.fd)
        a[0] = a[1] = a[3] = 0
        a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        speed = getattr(termios, 'B%d' % baud, termios.B115200)
        a[4] = a[5] = speed
        a[6][termios.VMIN] = 0
        a[6][termios.VTIME] = 1         # 0.1 s
        termios.tcsetattr(self.fd, termios.TCSANOW, a)

    def read(self):
        return os.read(self.fd, 4096)

    def write(self, data):
        while data:
            n = os.write(self.fd, data)
            data = data[n:]


class SerialPort:
    def __init__(self, path, baud):
        import serial                   # pyserial, only on Windows
        self.p = serial.Serial(path, baud, timeout=0.1)

    def read(self):
        return self.p.read(max(1, self.p.in_waiting))

    def write(self, data):
        self.p.write(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0],
                                 formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    for d in 'abcd':
        ap.add_argument('-' + d, metavar='IMAGE.TRD', help='image on drive ' + d.upper())
    ports = sorted(glob.glob(DEFAULT_GLOB))
    ap.add_argument('-com', '--com', default=ports[0] if ports else None,
                    help='serial port (default: the core port of a Karabas Go board)')
    ap.add_argument('-baud', '--baud', type=int, default=115200,
                    help='baud rate (the plugin option -rs232=115200 / 230400)')
    ap.add_argument('-ro', '--ro', action='store_true', help='read only: writes are dropped')
    ap.add_argument('-slowpoke', '--slowpoke', action='store_true',
                    help='send the answers in pieces of 16 bytes with 3 ms pauses')
    ap.add_argument('-log', '--log', action='store_true', help='a line per sector')
    args = ap.parse_args()
    names = [args.a, args.b, args.c, args.d]
    if not any(names):
        ap.error('no image: give at least one of -a -b -c -d')
    if not args.com:
        ap.error('no port found: give -com')
    images = []
    for n in names:
        images.append(open(n, 'rb' if args.ro else 'r+b') if n else None)
        if n:
            print('%s: %s' % ('ABCD'[len(images) - 1], n))
    port = SerialPort(args.com, args.baud) if os.name == 'nt' else PosixPort(args.com, args.baud)
    print('%s, %d baud%s. Ctrl+C to stop.' % (args.com, args.baud, ', read only' if args.ro else ''))
    m = Mounter(images, args.ro, verbose=args.log)
    last = dict(m.stats)
    try:
        while True:
            out = m.feed(port.read())
            if out:
                if args.slowpoke:
                    for i in range(0, len(out), 16):
                        port.write(out[i:i + 16])
                        time.sleep(0.003)
                else:
                    port.write(out)
            if m.stats != last and not args.log:
                last = dict(m.stats)
                sys.stdout.write('  '.join('%s %d' % kv for kv in last.items()) + '\r')
                sys.stdout.flush()
    except KeyboardInterrupt:
        print()
    finally:
        for f in images:
            if f:
                f.close()


if __name__ == '__main__':
    main()
