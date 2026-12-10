# rs232mnt

The PC side of "Mount RS-232" of TR-DOS Mounter, the plugin of Wild Commander
(TS-Conf core): TRD images of the PC on drives A..D of TR-DOS, read and written
sector by sector over the RS-232 port of the machine. On the Karabas Go / Mini /
Mini G that port is the core serial port of the board's USB (the second CDC
port, `/dev/serial/by-id/usb-Karabas_Go_*-if02` on Linux, the second COM port
on Windows).

    python3 rs232mnt.py -a game.trd [-b other.trd ...] [-com PORT] [-baud 115200] [-ro] [-log]

- `-a` .. `-d`: the images (TRD only). Writes of TR-DOS go into the file at once;
  `-ro` drops them. A drive without an image reads zeros.
- `-com`: by default the core port of the first Karabas Go board found.
- `-baud`: the `-rs232=` option of MOUNTER in `WC/wc.ini` (115200 or 230400).
  Over the USB of the board it does not matter.
- `-log`: a line per sector; otherwise a line of counters.

In Wild Commander: start TR-DOS Mounter from the F10 menu (or Enter on a TRD),
choose Mount RS-232, then reset into TR-DOS as with an image of the SD card.

A write is not answered by the PC, so a sector whose bytes were lost on the way
cannot be sent again: it is dropped with a "bytes lost" line (the XOR of the
protocol misses lost zero bytes; the script also takes a request inside the data
of a write as lost bytes). Writes need the TS-Conf core of 26121001 or later:
before it the RS-232 transmitter did not wait for the queue to the MCU and
saved sectors lost bytes (reads were fine).

The protocol is that of `rsemu.asm` (the vDOS of the plugin, by Alex Rider) and
`rs232mnt.cpp` (zx-evo `pentevo/tools/rs232mnt`); it is described at the top of
`rs232mnt.py`. `test_rs232mnt.py` checks it. Linux / macOS need only Python 3;
Windows needs pyserial (`pip install pyserial`).
