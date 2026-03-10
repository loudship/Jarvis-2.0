from __future__ import annotations

import io
import logging
import time
from dataclasses import dataclass
from typing import Literal, Optional, Tuple

try:
    import mss  # type: ignore
except Exception:
    mss = None  # type: ignore

try:
    from PIL import Image, ImageGrab  # type: ignore
except Exception:
    Image = None  # type: ignore
    ImageGrab = None  # type: ignore

logger = logging.getLogger("Vision_ScreenCapture")

ReturnType = Literal["pil", "bytes"]


@dataclass
class CaptureResult:
    width: int
    height: int
    mode: str
    timestamp: float
    image: Optional["Image.Image"]
    png_bytes: bytes


class ScreenCaptureError(RuntimeError):
    pass


def _capture_with_mss() -> "Image.Image":
    if mss is None or Image is None:
        raise ScreenCaptureError("mss/PIL capture path unavailable")

    with mss.mss() as sct:
        if len(sct.monitors) < 2:
            monitor = sct.monitors[0]
        else:
            # mss index 1 is the primary display; index 0 is the virtual bounding box.
            monitor = sct.monitors[1]

        grab = sct.grab(monitor)
        image = Image.frombytes("RGB", grab.size, grab.rgb)
        return image


def _capture_with_imagegrab() -> "Image.Image":
    if ImageGrab is None:
        raise ScreenCaptureError("PIL.ImageGrab unavailable")

    image = ImageGrab.grab(all_screens=False)
    if image is None:
        raise ScreenCaptureError("ImageGrab returned no image")
    return image.convert("RGB")


def _preprocess_cpu(
    image: "Image.Image",
    grayscale: bool,
    resize: Optional[Tuple[int, int]],
) -> "Image.Image":
    # PIL operations run on CPU and keep VRAM usage at 0MB.
    out = image
    if grayscale:
        out = out.convert("L")
    if resize:
        out = out.resize(resize, Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS)
    return out


def capture_primary_display(
    return_type: ReturnType = "pil",
    grayscale: bool = False,
    resize: Optional[Tuple[int, int]] = (1024, 576),
) -> CaptureResult:
    """
    Capture the primary display and return a PIL image and/or PNG bytes.

    All preprocessing (grayscale + resize) runs on CPU for VRAM safety.
    """
    if Image is None:
        raise ScreenCaptureError("Pillow is required for screen capture output")

    capture_exc = None
    image: Optional["Image.Image"] = None

    try:
        image = _capture_with_mss()
    except Exception as exc:
        capture_exc = exc
        logger.debug("mss capture failed, attempting ImageGrab fallback: %s", exc)

    if image is None:
        try:
            image = _capture_with_imagegrab()
        except Exception as fallback_exc:
            raise ScreenCaptureError(
                f"Primary screen capture failed (mss and ImageGrab unavailable): {fallback_exc}; first fault: {capture_exc}"
            )

    processed = _preprocess_cpu(image=image, grayscale=grayscale, resize=resize)

    buffer = io.BytesIO()
    processed.save(buffer, format="PNG", optimize=True)
    png_payload = buffer.getvalue()

    if return_type == "bytes":
        pil_image: Optional["Image.Image"] = None
    else:
        pil_image = processed

    return CaptureResult(
        width=processed.width,
        height=processed.height,
        mode=processed.mode,
        timestamp=time.time(),
        image=pil_image,
        png_bytes=png_payload,
    )


__all__ = ["CaptureResult", "ScreenCaptureError", "capture_primary_display"]
