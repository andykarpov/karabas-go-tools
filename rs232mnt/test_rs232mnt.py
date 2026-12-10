"""The protocol of rs232mnt.py against requests made as rsemu.asm makes them."""
import io
import unittest

from rs232mnt import Mounter, xor

SECTOR = 256


def request(drive, op, track, sector):
    r = bytes((0xAA, 0x55, drive, op, track, sector))
    return r + bytes((xor(r),))


def image(tracks=160):
    """An image whose every sector holds its number."""
    return io.BytesIO(b''.join(bytes([(t * 16 + s) & 255]) * SECTOR
                               for t in range(tracks) for s in range(16)))


class Rs232Mount(unittest.TestCase):
    def setUp(self):
        self.img = image()
        self.log = []
        self.m = Mounter([self.img, None, None, None], log=self.log.append)

    def test_read(self):
        out = self.m.feed(request(0, 5, 3, 7))
        data = bytes([3 * 16 + 7]) * SECTOR
        self.assertEqual(out, b'\xCC\xEE' + data + bytes((xor(data, 0xCC ^ 0xEE),)))

    def test_read_bytes_one_by_one_after_noise(self):
        out = b''
        for b in b'\x00\xAA\x13\x55' + request(0, 5, 1, 2):
            out += self.m.feed(bytes((b,)))
        self.assertEqual(out[2:2 + SECTOR], bytes([18]) * SECTOR)

    def test_read_no_image_and_past_end(self):
        self.assertEqual(self.m.feed(request(1, 5, 0, 0))[2:-1], bytes(SECTOR))
        self.assertEqual(self.m.feed(request(0, 5, 200, 0))[2:-1], bytes(SECTOR))

    def test_bad_request(self):
        r = bytearray(request(0, 5, 1, 1))
        r[-1] ^= 1
        self.assertEqual(self.m.feed(bytes(r)), b'')
        self.assertEqual(self.m.feed(request(0, 5, 0, 16)), b'')   # sector > 15
        self.assertEqual(len(self.m.feed(request(0, 5, 1, 1))), SECTOR + 3)

    def test_write(self):
        data = bytes(range(256))
        self.assertEqual(self.m.feed(request(0, 6, 2, 5) + data + bytes((xor(data),))), b'')
        self.assertEqual(self.img.getvalue()[(2 * 16 + 5) * SECTOR:][:SECTOR], data)
        self.assertEqual(self.m.feed(request(0, 5, 2, 5))[2:-1], data)

    def test_write_bad_crc_and_read_only(self):
        before = self.img.getvalue()
        data = bytes(range(256))
        self.m.feed(request(0, 6, 2, 5) + data + bytes((xor(data) ^ 1,)))
        self.assertEqual(self.img.getvalue(), before)
        ro = Mounter([self.img, None, None, None], read_only=True, log=self.log.append)
        ro.feed(request(0, 6, 2, 5) + data + bytes((xor(data),)))
        self.assertEqual(self.img.getvalue(), before)

    def test_bytes_lost_in_a_write(self):
        """A write that lost bytes is dropped, the write after it is not."""
        d1, d2 = bytes([1]) * SECTOR, bytes([2]) * SECTOR
        w1 = request(0, 6, 1, 0) + d1 + bytes((xor(d1),))
        w2 = request(0, 6, 1, 1) + d2 + bytes((xor(d2),))
        out = self.m.feed(w1[:100] + w1[124:] + w2 + request(0, 5, 1, 1))
        self.assertEqual(out[2:-1], d2)
        self.assertEqual(self.img.getvalue()[16 * SECTOR:17 * SECTOR], bytes([16]) * SECTOR)
        self.assertEqual(self.img.getvalue()[17 * SECTOR:18 * SECTOR], d2)

    def test_lost_zero_bytes(self):
        """Zeros lost from a write: its XOR is still right, the request after it is found."""
        d1, d2 = bytes(SECTOR), bytes([2]) * SECTOR
        w1 = request(0, 6, 1, 0) + d1 + bytes((xor(d1),))
        w2 = request(0, 6, 1, 1) + d2 + bytes((xor(d2),))
        self.m.feed(w1[:50] + w1[70:] + w2)
        self.assertEqual(self.img.getvalue()[16 * SECTOR:17 * SECTOR], bytes([16]) * SECTOR)
        self.assertEqual(self.img.getvalue()[17 * SECTOR:18 * SECTOR], d2)
        self.assertEqual(self.m.stats['write'], 1)

    def test_write_data_with_token_bytes(self):
        bad = bytearray(request(0, 5, 0, 0))
        bad[-1] ^= 1                                    # AA 55 but not a request
        data = (b'\xAA\x55' + bytes(bad)) * 28 + bytes(4)
        self.assertEqual(len(data), SECTOR)
        self.assertEqual(self.m.feed(request(0, 6, 0, 1) + data + bytes((xor(data),))), b'')
        self.assertEqual(self.img.getvalue()[SECTOR:2 * SECTOR], data)


if __name__ == '__main__':
    unittest.main()
