import unittest

from govee_local_api.ble import ble_address, build_query, decode_segments, is_reply

# Replies captured from an H619A (fw 2.07.01) over BLE.
H619A_MODE = bytes.fromhex("aa051501" + "00" * 15 + "bb")
H619A_PAGES = [
    bytes.fromhex(frame)
    for frame in (
        "aaa50164ffff0064ffff0064ff00000000000095",
        "aaa50264ffff0064ffff0064ffff000000000069",
        "aaa50364ff000064ff000064ffff000000000068",
        "aaa50464ffff0064ffff0064ffff00000000006f",
    )
]
YELLOW = (100, (255, 255, 0))
RED = (100, (255, 0, 0))


class TestFrames(unittest.TestCase):
    def test_build_query_pads_and_checksums(self):
        assert build_query(0xA5, 0x01) == bytes.fromhex("aaa501" + "00" * 16 + "0e")
        assert build_query(0x05, 0x01) == bytes.fromhex("aa0501" + "00" * 16 + "ae")

    def test_real_replies_match_their_queries(self):
        assert is_reply(H619A_MODE, build_query(0x05, 0x01), match=2)
        for page, frame in enumerate(H619A_PAGES, start=1):
            assert is_reply(frame, build_query(0xA5, page), match=3)

    def test_invalid_replies_are_rejected(self):
        page_1 = build_query(0xA5, 1)
        assert not is_reply(H619A_PAGES[1], page_1, match=3)  # other page
        assert not is_reply(H619A_PAGES[0][:-1] + b"\x00", page_1, match=3)
        assert not is_reply(H619A_PAGES[0][:19], page_1, match=3)

    def test_decode_h619a_ten_segments(self):
        assert decode_segments(H619A_PAGES, 10) == [
            YELLOW,
            YELLOW,
            RED,
            YELLOW,
            YELLOW,
            YELLOW,
            RED,
            RED,
            YELLOW,
            YELLOW,
        ]

    def test_too_few_pages_raises(self):
        with self.assertRaises(ValueError):
            decode_segments(H619A_PAGES[:2], 10)


class TestBleAddress(unittest.TestCase):
    def test_last_six_bytes_of_fingerprint(self):
        assert ble_address("ce:96:d4:ad:fc:c2:65:8b") == "D4:AD:FC:C2:65:8B"

    def test_invalid_fingerprint_raises(self):
        with self.assertRaises(ValueError):
            ble_address("not-an-id")
