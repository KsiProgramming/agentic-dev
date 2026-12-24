"""Characters and comments a person reading a text would not see (15.5, 15.9)."""

import re
from typing import Final

HIDDEN_TEXT: Final = re.compile(
    "<!--|[\u0000\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
    "\U000e0000-\U000e007f]"
)
"""What a person reading a text would not see and an agent would: HTML comments, and the
invisible, direction and tag characters. (`U+200D` joins emoji and is left alone.)"""


def has_hidden_text(text: str) -> bool:
    return HIDDEN_TEXT.search(text) is not None
