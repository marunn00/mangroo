"""4-stage hybrid intelligence engine: merger, diff/X-Ray, FIRE+DeepTRACE verifier, lens runner."""

from mangroo.engine.diff_xray import build_revision_diff, build_xray_card
from mangroo.engine.lens_runner import (
    LensCartridge,
    LensTokenLimitError,
    ModelNeutralAdapter,
    estimate_tokens,
    load_lens,
    score_event_for_lens,
)
from mangroo.engine.merger import EventMerger
from mangroo.engine.verifier import FIREVerifier, VerificationResult

__all__ = [
    "EventMerger",
    "FIREVerifier",
    "LensCartridge",
    "LensTokenLimitError",
    "ModelNeutralAdapter",
    "VerificationResult",
    "build_revision_diff",
    "build_xray_card",
    "estimate_tokens",
    "load_lens",
    "score_event_for_lens",
]
