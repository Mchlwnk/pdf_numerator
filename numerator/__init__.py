"""Publiczne API pakietu numerator."""

from .assemble import AssembleError, SpliceOperation, SpliceResult, splice_pdfs
from .split import SplitError, SplitOptions, SplitPart, SplitResult, split_pdf
from .core import (
    LabelPlan,
    NumberingError,
    NumberingResult,
    PdfInfo,
    PreviewImage,
    build_plan,
    inspect_pdf,
    number_pdf,
    render_label_sample,
    render_preview,
)
from .options import (
    NUMBER_STYLES,
    POSITIONS,
    NumberOptions,
    OptionsError,
    format_label,
    format_number,
    page_indices,
    parse_hex_color,
    parse_page_ranges,
    to_alpha,
    to_roman,
)
from .paths import PathError, resolve_output

__all__ = [
    "AssembleError",
    "LabelPlan",
    "NUMBER_STYLES",
    "POSITIONS",
    "NumberOptions",
    "NumberingError",
    "NumberingResult",
    "OptionsError",
    "PathError",
    "PdfInfo",
    "PreviewImage",
    "SpliceOperation",
    "SpliceResult",
    "SplitError",
    "SplitOptions",
    "SplitPart",
    "SplitResult",
    "build_plan",
    "format_label",
    "format_number",
    "inspect_pdf",
    "number_pdf",
    "page_indices",
    "parse_hex_color",
    "parse_page_ranges",
    "render_label_sample",
    "render_preview",
    "resolve_output",
    "splice_pdfs",
    "split_pdf",
    "to_alpha",
    "to_roman",
]

__version__ = "0.6.0"
