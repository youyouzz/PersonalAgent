"""Pass the canonical BV number and part to the text-only OpenCLI reader."""

from core.opencli_text import Reader

_reader = Reader("bilibili", "captions.mjs", "part")
available = _reader.available
fetch = _reader.fetch
