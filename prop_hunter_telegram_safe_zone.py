"""Preserve every pixel of an approved owner card in Telegram's chat preview.

Telegram draws message time/edit metadata over the bottom-right of photo
thumbnails. Append a metadata-only gutter UNDER the completed original card;
never resize, crop, repaint or move any of the owner's card pixels. The gutter
is a solid dark metadata area, never a stretched stadium scanline.
This is independent of device-specific Telegram UI geometry.
"""
from __future__ import annotations

import io

from PIL import Image, ImageChops

PNG = b"\x89PNG\r\n\x1a\n"
METADATA_RGB = (3, 15, 29)


def margin_height(body_height: int) -> int:
    if body_height < 400:
        raise ValueError("Owner card too short for Telegram-safe preview")
    # Minimal Telegram metadata room: about 36px in a 354px-wide
    # Android chat thumbnail (rather than the former ~70px black band).
    # Keep the actual artwork pixel-exact; never move the original footer.
    return max(112, round(body_height * 0.075))


def append_owner_margin(png: bytes) -> bytes:
    """Protect the original footer with an entirely separate bottom image band."""
    if not isinstance(png, (bytes, bytearray)) or not png.startswith(PNG):
        raise ValueError("Owner Telegram card must be a real PNG")
    with Image.open(io.BytesIO(png)) as source:
        if source.format != "PNG" or source.width != 1080:
            raise ValueError("Owner Telegram card needs its full 1080px original")
        original = source.convert("RGB")
    width, height = original.size
    gap = margin_height(height)
    # Preserve the rendered owner image EXACTLY. Only the extra, empty area
    # uses a plain metadata background; never stretch arena artwork.
    result = Image.new("RGB", (width, height + gap), METADATA_RGB)
    result.paste(original, (0, 0))
    output = io.BytesIO()
    result.save(output, "PNG", optimize=True)
    return output.getvalue()


def split_owner_margin(img: Image.Image, body_heights: tuple[int, ...]):
    """Verify the metadata area contains no labels, artwork or substituted card.

    Returns (exact unmodified body, has_margin). Old, unpadded QA fixtures are
    still allowed outside production. Any forged or corrupt appended strip is
    rejected before Telegram publication.
    """
    source = img.convert("RGB")
    for height in body_heights:
        if source.height == height:
            return source, False
        if source.height != height + margin_height(height):
            continue
        gap = source.height - height
        expected = Image.new("RGB", (source.width, gap), METADATA_RGB)
        actual = source.crop((0, height, source.width, source.height))
        if ImageChops.difference(expected, actual).getbbox() is not None:
            raise ValueError("Telegram margin has nonempty or altered content")
        return source.crop((0, 0, source.width, height)), True
    raise ValueError("Telegram owner card has invalid full-height geometry")
