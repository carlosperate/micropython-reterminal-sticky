# The frame buffer programmes draw into, which pixels each refresh drives, and when to turn off
# the high voltage a refresh leaves on. asyncio is imported by the _async calls only, so the
# plain ones never load it.

import framebuf
from micropython import const

# The Sticky's, for buffers sized before a display exists; a Display takes its panel's.
WIDTH = const(800)
HEIGHT = const(480)
# The panel's own: 1 is white.
BLACK = const(0)
WHITE = const(1)


def _check_scale(scale, font):
    if font:
        if scale != 1:
            raise ValueError("scale is for the built-in font; pick a font of the size instead")
    elif not isinstance(scale, int) or scale < 1:
        raise ValueError("scale must be a whole number from 1")


def _drawn(s):
    # What FrameBuffer.text() draws: up to a NUL, a cell for each of a character's UTF-8 bytes.
    return s.split("\0", 1)[0]


def _glyph_format(font):
    # font_to_py's -x maps rows to bytes; its -r puts each byte's leftmost pixel in bit 0.
    if not font.hmap():
        raise ValueError("the font must be made with font_to_py -x")
    return framebuf.MONO_HMSB if font.reverse() else framebuf.MONO_HLSB


class Display(framebuf.FrameBuffer):
    """Draw with FrameBuffer's methods, then show(). text() draws in BLACK unless told otherwise.

    show(), show_grey() and sleep() wait for the panel and leave its high voltage off. Under
    asyncio, show_async() and show_grey_async() return while the refresh runs instead, and
    wait_async() and sleep_async() wait without blocking other tasks.
    """

    def __init__(self, panel, *, idle_ms=1000):
        self.panel = panel
        self.width = panel.width
        self.height = panel.height
        self.idle_ms = idle_ms
        self.partials = 0  # since the last full refresh
        self._idle = None
        self.buffer = bytearray(self.width * self.height // 8)
        self._glass = bytearray(len(self.buffer))
        self._known = False  # whether _glass is what the glass shows
        super().__init__(self.buffer, self.width, self.height, framebuf.MONO_HLSB)
        self.fill(WHITE)

    def text(self, s, x, y, c=BLACK, *, scale=1, font=None):
        """Draw s from its top left at x, y, leaving the pixels between strokes as they were.

        font is a module made by font_to_py with -x, whose height() is the line's. Without one,
        FrameBuffer's 8 px font, scale (a whole number) times as big.
        """
        _check_scale(scale, font)
        if font:
            form = _glyph_format(font)
            # The palette maps a glyph's lit bits to c and the rest to the key, which blit skips.
            palette = (b"\x40" if c else b"\x80", 2, 1, framebuf.MONO_HLSB)
            for ch in s:
                glyph, h, w = font.get_ch(ch)
                self.blit((glyph, w, h, form), x, y, c ^ 1, palette)
                x += w
        elif scale == 1:
            super().text(s, x, y, c)
        elif -8 * scale < y < self.height:
            # A character at a time, as the built-in draws it, through a buffer of 4 cells.
            cell = framebuf.FrameBuffer(bytearray(32), 32, 8, framebuf.MONO_HLSB)
            for ch in _drawn(s):
                w = len(ch.encode()) * 8
                if x >= self.width:
                    break
                if x + w * scale > 0:
                    cell.fill(0)
                    cell.text(ch, 0, 0, 1)
                    for gy in range(8):
                        for gx in range(w):
                            if cell.pixel(gx, gy):
                                self.fill_rect(x + gx * scale, y + gy * scale, scale, scale, c)
                x += w * scale

    def text_width(self, s, *, scale=1, font=None):
        """How wide text() draws s, to centre or align it."""
        _check_scale(scale, font)
        if font:
            return sum(font.get_ch(ch)[2] for ch in s)
        return len(_drawn(s).encode()) * 8 * scale

    def show(self, full=False):
        """Refresh to the frame, wait for it, and turn the high voltage off.

        Only pixels that changed are driven, unless full is set or nothing is known of the glass
        (the first refresh, or one after greys, sleep or a failure): then every pixel is. Keep
        full ones rare: a pixel driven the same way again and again charges the glass, which
        brings old pictures back. An unchanged frame isn't sent. It returns as the power-down
        starts (about 140 ms); the next call waits that out.
        """
        self._stop_idle()
        try:
            self._wait()
            if self._changed(full):
                self._send(full)
                self._wait()
        finally:
            # Also after an _async refresh, which leaves it on for the idle task.
            self.panel.power_off()

    def show_grey(self, frame, clean=False):
        """As show_grey_async(), but waits for each refresh, then turns the high voltage off."""
        self._stop_idle()
        try:
            self._check_grey(frame)
            # The driver waits out a running refresh before each of these.
            self._known = False
            if clean:
                for white in (False, True):
                    self.panel.clean(white)
            self.panel.show_grey(frame)
            self._wait()
        finally:
            self.panel.power_off()

    def sleep(self):
        """Power the panel down once the refresh ends; the image stays. The next show() is full."""
        self._stop_idle()
        # Powered down even if the wait fails: 0x22 FC leaves the analog supply on.
        try:
            self._wait()
        finally:
            self._known = False
            self.panel.sleep()

    async def show_async(self, full=False):
        """Start a refresh once the last one ends, and return without waiting for it.

        The panel has the frame by then, so drawing the next one can start at once. The idle
        power-off needs the event loop to keep running: once asyncio.run() returns, close().
        """
        import asyncio

        if not self._changed(full):
            # Still a yield, so a scene looping on a still frame lets the link run.
            await asyncio.sleep_ms(0)
            return
        self._stop_idle()
        try:
            await self.wait_async()
            self._send(full)
        finally:
            # Even cut short or timed out: the last refresh may have left the supply on.
            self._idle = asyncio.create_task(self._power_off_when_idle())

    async def show_grey_async(self, frame, clean=False):
        """Refresh to a four-grey frame once the last refresh ends, and return without waiting.

        frame is the caller's GS2_HMSB buffer at the display's size (width * height // 4 bytes,
        0 black to 3 white), read only until this returns. Drawing on the display itself stays
        black and white. The glass then holds greys, so the next show() is full.

        clean first flashes the glass black, then white, with the controller's own waveform
        (about 3.6 s): a picture held for long otherwise shows through the greys more.
        """
        import asyncio

        self._check_grey(frame)
        self._stop_idle()
        try:
            await self.wait_async()
            # Before the panel's RAM changes, and left so: no partial may follow the greys.
            self._known = False
            if clean:
                for white in (False, True):
                    self.panel.clean(white)
                    await self.wait_async()
            self.panel.show_grey(frame)
        finally:
            # The grey waveform turns the supply off itself, but one cut short before it may
            # leave the last refresh's on. Turning off a supply that's off does nothing.
            self._idle = asyncio.create_task(self._power_off_when_idle())

    async def sleep_async(self):
        """As sleep(), letting other tasks run while the refresh ends."""
        self._stop_idle()
        try:
            await self.wait_async()
        finally:
            self._known = False
            self.panel.sleep()

    async def wait_async(self):
        """Wait for the refresh to end. A timeout leaves the glass uncertain: the next is full."""
        try:
            await self.panel.wait_async()
        except OSError:
            self._known = False
            raise

    def close(self):
        """Turn the high voltage off once the refresh ends, without the event loop: for `with`
        and clean-up. Draw and show again afterwards as usual; the next refresh turns it on."""
        try:
            # A timeout leaves the frame uncertain. Unknown already after greys, whose waveform
            # turns the supply off itself, so nothing to wait for.
            if self._known:
                self._wait()
        except OSError:
            pass  # a hung panel still gets its power-off
        finally:
            self.panel.power_off()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _changed(self, full):
        return full or not self._known or self.buffer != self._glass

    # Until the panel has the frame: Ctrl-C mid-transfer leaves the glass uncertain.
    def _send(self, full):
        full = full or not self._known
        self._known = False
        self.panel.show(self.buffer, None if full else self._glass)
        self._glass[:] = self.buffer
        self._known = True
        self.partials = 0 if full else self.partials + 1

    def _check_grey(self, frame):
        if len(frame) != self.width * self.height // 4:
            raise ValueError("frame size")

    def _wait(self):
        try:
            self.panel.wait()
        except OSError:
            self._known = False
            raise

    def _stop_idle(self):
        if self._idle:
            self._idle.cancel()

    # A panel left at high voltage for long is damaged; a burst keeps it on between frames.
    async def _power_off_when_idle(self):
        import asyncio

        await asyncio.sleep_ms(self.idle_ms)
        try:
            await self.wait_async()
        except OSError:
            pass  # the driver's own waits are capped, so it still turns the high voltage off
        self.panel.power_off()
