# Larger text: the built-in font scaled up, and Atkinson Hyperlegible Bold from the fonts
# package, which isn't frozen: install it, or run this mounted from the repository.
import reterminal_sticky
from fonts.atkinson import bold32 as small
from fonts.atkinson import bold64 as big
from sticky.display import BLACK, WHITE

display = reterminal_sticky.display()
display.text("the 8 px font, scaled: blocky", 24, 24, scale=2)
display.text("reTerminal", 24, 64, scale=6)
display.text("smooth, any size", 24, 170, font=small)
title = "reTerminal Sticky"
x = (display.width - display.text_width(title, font=big)) // 2
display.fill_rect(0, 240, display.width, big.height() + 32, BLACK)
display.text(title, x, 256, WHITE, font=big)  # centred, white on black
display.show()
display.sleep()
