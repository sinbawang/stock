"""
Chanlun (缠论) stock analysis framework.

spec_id: SPEC.CHANLUN.THEORY / SPEC.CHANLUN.RULE。

Core modules for Chan theory structure identification:
- models: Data structures
- normalize: Bar inclusion handling
- fractal: Fractal (分型) detection
- bi: Stroke (笔) identification
- zhongshu: Center (中枢) detection
"""

__version__ = "0.1.0"

from .models import (
    Bar,
    NormalizedBar,
    Fractal,
    Bi,
    BiStructure,
    FrozenBreakSnapshot,
    FrozenBreakExtremeCandidate,
    FrozenBoundaryEvent,
    Segment,
    Zhongshu,
    FractalType,
    BiDirection,
)
from .segment import identify_segments

__all__ = [
    "Bar",
    "NormalizedBar",
    "Fractal",
    "Bi",
    "BiStructure",
    "FrozenBreakSnapshot",
    "FrozenBreakExtremeCandidate",
    "FrozenBoundaryEvent",
    "Segment",
    "Zhongshu",
    "FractalType",
    "BiDirection",
    "identify_segments",
]
