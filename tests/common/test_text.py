# Display.text() with a scale or a font, and text_width(): drawn into the buffer, then a line of
# each size refreshed onto SimPanel's glass on the unix port and onto the unit's panel.
import gc
import sys
import unittest

import framebuf
import reterminal_sticky
from panel_log import leave_white, paper
from fonts.atkinson import bold24 as f24
from fonts.atkinson import bold32 as f32
from fonts.atkinson import bold48 as f48
from fonts.atkinson import bold64 as f64
from sticky.display import BLACK, WHITE, Display

BOARD = sys.platform == "esp32"
if not BOARD:
    from sticky_sim import SimPanel


class Unrefreshed:
    width = 800
    height = 480


def lit(font, ch, gx, gy):
    glyph, _, w = font.get_ch(ch)
    return glyph[gy * ((w + 7) // 8) + gx // 8] >> (7 - gx % 8) & 1


def flipped(byte):
    out = 0
    for i in range(8):
        out = out << 1 | byte >> i & 1
    return out


class Reversed:
    """A font as font_to_py -x -r makes it: each byte's bits in the other order."""

    def __init__(self, font):
        self.font = font

    def hmap(self):
        return True

    def reverse(self):
        return True

    def get_ch(self, ch):
        glyph, h, w = self.font.get_ch(ch)
        return bytes(flipped(b) for b in glyph), h, w


class Vertical(Reversed):
    def hmap(self):
        return False


# The fonts package is installed whole, so importing one font must load no other into RAM.
class TestFontsPackage(unittest.TestCase):
    def test_one_font_loads_alone(self):
        for name in list(sys.modules):
            if name.startswith("fonts"):
                del sys.modules[name]
        from fonts.atkinson import bold24  # noqa: F401

        loaded = sorted(name for name in sys.modules if name.startswith("fonts"))
        self.assertEqual(loaded, ["fonts", "fonts.atkinson", "fonts.atkinson.bold24"])


class TestText(unittest.TestCase):
    def setUp(self):
        self.d = Display(Unrefreshed())

    def test_scale_one_is_framebuffers(self):
        buf = bytearray(len(self.d.buffer))
        ref = framebuf.FrameBuffer(buf, 800, 480, framebuf.MONO_HLSB)
        ref.fill(WHITE)
        ref.text("Hi!", 3, 5, BLACK)
        self.d.text("Hi!", 3, 5)
        self.assertEqual(self.d.buffer, buf)

    # Scaled text is the built-in's own drawing of s, each pixel a block scale wide.
    def assert_scaled(self, s, x, y, scale):
        w = max(8, len(s.encode()) * 8)
        small = framebuf.FrameBuffer(bytearray(w), w, 8, framebuf.MONO_HLSB)
        small.text(s, 0, 0, 1)
        self.d.text(s, x, y, scale=scale)
        for gy in range(8):
            for gx in range(w):
                want = BLACK if small.pixel(gx, gy) else WHITE
                for i in range(scale * scale):
                    px, py = x + gx * scale + i % scale, y + gy * scale + i // scale
                    self.assertEqual(self.d.pixel(px, py), want, (s, gx, gy))

    def test_scaled_is_blocks_of_the_built_in_glyphs(self):
        self.assert_scaled("Hi", 10, 20, 3)
        self.assertEqual(self.d.pixel(9, 20), WHITE)

    # The built-in draws a cell for each UTF-8 byte, and stops at a NUL.
    def test_scaled_and_measured_as_the_built_in_draws(self):
        for s in ("é", "a\0b", "naïve"):
            self.d.fill(WHITE)
            self.assert_scaled(s, 4, 4, 2)
        self.assertEqual(self.d.text_width("é"), 16)
        self.assertEqual(self.d.text_width("a\0b", scale=2), 16)

    def test_scale_is_a_whole_number_from_1(self):
        for scale in (0, -1, 1.5):
            with self.assertRaises(ValueError):
                self.d.text("Hi", 0, 0, scale=scale)
            with self.assertRaises(ValueError):
                self.d.text_width("Hi", scale=scale)

    def test_empty_and_long_scaled_text(self):
        self.d.text("", 0, 0, scale=2)
        self.assertEqual(self.d.text_width("", scale=2), 0)
        ref = Display(Unrefreshed())
        ref.text("x" * 50, 0, 0, scale=2)  # to the right edge
        self.d.text("x" * 9000, 0, 0, scale=2)  # wider than a FrameBuffer can be
        self.assertEqual(self.d.buffer, ref.buffer)

    def test_a_fonts_glyph(self):
        _, h, w = f24.get_ch("A")
        self.d.text("A", 7, 11, font=f24)
        for gy in range(h):
            for gx in range(w):
                want = BLACK if lit(f24, "A", gx, gy) else WHITE
                self.assertEqual(self.d.pixel(7 + gx, 11 + gy), want, (gx, gy))

    # Unlit pixels keep their colour, whichever it is.
    def test_the_space_between_strokes_is_left(self):
        _, h, w = f32.get_ch("g")
        for y in range(h):
            self.d.hline(0, y, w, y & 1)
        self.d.text("g", 0, 0, BLACK, font=f32)
        for gy in range(h):
            for gx in range(w):
                want = BLACK if lit(f32, "g", gx, gy) else gy & 1
                self.assertEqual(self.d.pixel(gx, gy), want, (gx, gy))

    def test_white_on_black(self):
        _, h, w = f24.get_ch("Q")
        self.d.fill(BLACK)
        self.d.text("Q", 0, 0, WHITE, font=f24)
        for gy in range(h):
            for gx in range(w):
                self.assertEqual(self.d.pixel(gx, gy), lit(f24, "Q", gx, gy), (gx, gy))

    def test_each_glyph_after_the_last(self):
        ref = Display(Unrefreshed())
        ref.text("A", 5, 5, font=f48)
        ref.text("V", 5 + ref.text_width("A", font=f48), 5, font=f48)
        self.d.text("AV", 5, 5, font=f48)
        self.assertEqual(self.d.buffer, ref.buffer)

    def test_widths(self):
        d = self.d
        self.assertEqual(d.text_width("Hi"), 16)
        self.assertEqual(d.text_width("Hi", scale=3), 48)
        self.assertEqual(d.text_width("", font=f64), 0)
        widths = [f64.get_ch(ch)[2] for ch in "Wi"]
        self.assertEqual(d.text_width("Wi", font=f64), sum(widths))

    def test_a_character_the_font_lacks_draws_its_question_mark(self):
        ref = Display(Unrefreshed())
        ref.text("?", 0, 0, font=f24)
        self.d.text("é", 0, 0, font=f24)
        self.assertEqual(self.d.buffer, ref.buffer)

    def test_a_bit_reversed_font(self):
        ref = Display(Unrefreshed())
        ref.text("Ag", 3, 3, font=f24)
        self.d.text("Ag", 3, 3, font=Reversed(f24))
        self.assertEqual(self.d.buffer, ref.buffer)

    def test_a_vertically_mapped_font_refused(self):
        with self.assertRaises(ValueError):
            self.d.text("A", 0, 0, font=Vertical(f24))

    def test_scale_with_a_font_refused(self):
        with self.assertRaises(ValueError):
            self.d.text("Hi", 0, 0, scale=2, font=f24)
        with self.assertRaises(ValueError):
            self.d.text_width("Hi", scale=2, font=f24)

    def test_clipped_at_the_edges(self):
        self.d.text("Wide", 780, 460, font=f64)
        self.d.text("Hi", -5, -3, scale=4)
        want = BLACK if lit(f64, "W", 19, 19) else WHITE
        self.assertEqual(self.d.pixel(799, 479), want)


class TestOnGlass(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        leave_white()

    def test_a_line_of_each_size(self):
        gc.collect()
        if BOARD:
            try:
                panel = reterminal_sticky.panel()
            except NotImplementedError as e:
                self.skipTest(str(e))
        else:
            panel = SimPanel()
        d = Display(panel)
        ink = paper() ^ 1
        d.fill(ink ^ 1)
        y = 8
        for font in (f24, f32, f48, f64):
            d.text("Python on Hardware", 16, y, ink, font=font)
            y += font.height() + 8
        d.text("Python on Hardware", 16, y, ink, scale=4)
        try:
            d.show()
            if not BOARD:
                self.assertEqual(panel.glass, d.buffer)
        finally:
            d.sleep()
