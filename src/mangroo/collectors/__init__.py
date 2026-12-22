"""Primary-source collectors with SourceReceipt graceful degradation and HWPX parsing."""

from mangroo.collectors.base import SourceReceipt, run_with_receipt
from mangroo.collectors.dart import collect_dart
from mangroo.collectors.hwpx_parser import HwpxSecurityError, extract_hwpx_text
from mangroo.collectors.koneps import collect_koneps, join_koneps_3stage, split_date_chunks
from mangroo.collectors.rss import collect_rss

__all__ = [
    "HwpxSecurityError",
    "SourceReceipt",
    "collect_dart",
    "collect_koneps",
    "collect_rss",
    "extract_hwpx_text",
    "join_koneps_3stage",
    "run_with_receipt",
    "split_date_chunks",
]
