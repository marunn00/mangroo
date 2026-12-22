"""Pure stdlib HWPX (~40-line core) text and table extractor with ZIP-bomb defense."""

from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from mangroo.config import MAX_HWPX_BYTES, MAX_HWPX_UNCOMPRESSED_BYTES
from mangroo.security import sanitize_untrusted_text


class HwpxSecurityError(ValueError):
    """Raised when an HWPX archive violates size or ZIP-bomb decompression limits."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def extract_hwpx_text(
    source: str | Path | bytes,
    *,
    max_bytes: int = MAX_HWPX_BYTES,
    max_uncompressed: int = MAX_HWPX_UNCOMPRESSED_BYTES,
) -> str:
    """Extract paragraph and table text from Contents/section*.xml inside a .hwpx archive."""
    if isinstance(source, bytes):
        raw = source
        if len(raw) > max_bytes:
            raise HwpxSecurityError(f"HWPX bytes exceed {max_bytes} bytes compressed limit")
    else:
        path = Path(source)
        if path.stat().st_size > max_bytes:
            raise HwpxSecurityError(f"HWPX file exceeds {max_bytes} bytes compressed limit")
        raw = path.read_bytes()
    lines: list[str] = []
    total_out = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        sections = sorted(
            (i for i in zf.infolist() if i.filename.startswith("Contents/section") and i.filename.endswith(".xml")),
            key=lambda i: i.filename,
        )
        for info in sections:
            if info.file_size > max_uncompressed:
                raise HwpxSecurityError(f"ZIP bomb header detected: {info.filename} ({info.file_size} bytes)")
            chunks: list[bytes] = []
            with zf.open(info, "r") as stream:
                while chunk := stream.read(65536):
                    total_out += len(chunk)
                    if total_out > max_uncompressed:
                        raise HwpxSecurityError(f"ZIP bomb detected: decompressed > {max_uncompressed} bytes")
                    chunks.append(chunk)
            root = ET.fromstring(b"".join(chunks))
            for elem in root:
                tag = _local(elem.tag)
                if tag == "tbl":
                    for tr in elem:
                        if _local(tr.tag) == "tr":
                            cells = [" ".join("".join(tc.itertext()).split()) for tc in tr if _local(tc.tag) == "tc"]
                            if any(cells):
                                lines.append(" | ".join(cells))
                else:
                    text = " ".join("".join(elem.itertext()).split())
                    if text:
                        lines.append(text)
    return sanitize_untrusted_text("\n".join(lines))
