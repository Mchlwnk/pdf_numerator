"""Dzielenie jednego PDF-a na kilka plików."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .core import _open_pdf, _save_atomically
from .options import OptionsError, parse_page_ranges
from .paths import ensure_pdf_source

SPLIT_MODES = ("pages", "chunk", "ranges")
MAX_PARTS = 200


class SplitError(RuntimeError):
    """Nie udało się podzielić dokumentu."""


@dataclass(frozen=True)
class SplitOptions:
    """Jak podzielić dokument.

    ``pages``  - każda strona osobno,
    ``chunk``  - po ``chunk_size`` stron,
    ``ranges`` - według numerów stron, np. ``1-3,4-6,7-9`` (każdy zakres = plik).
    """

    mode: str = "pages"
    chunk_size: int = 10
    ranges: str = ""

    def __post_init__(self) -> None:
        if self.mode not in SPLIT_MODES:
            raise SplitError(f"Nieznany tryb dzielenia: {self.mode!r}.")
        if not isinstance(self.chunk_size, int) or isinstance(self.chunk_size, bool):
            raise SplitError("Liczba stron w pliku musi być liczbą całkowitą.")
        if self.chunk_size < 1:
            raise SplitError("Liczba stron w pliku musi być większa od zera.")
        if not isinstance(self.ranges, str):
            raise SplitError("Numery stron muszą być tekstem, np. 1-3,4-6.")


@dataclass
class SplitPart:
    path: Path
    from_page: int
    to_page: int

    @property
    def label(self) -> str:
        if self.from_page == self.to_page:
            return f"strona {self.from_page}"
        return f"strony {self.from_page}-{self.to_page}"


@dataclass
class SplitResult:
    source: Path
    page_count: int
    parts: list[SplitPart]

    def describe(self) -> str:
        return (
            f"Podzielono {self.source.name} ({self.page_count} stron) "
            f"na {len(self.parts)} plik(ów)."
        )


def _page_groups(total: int, options: SplitOptions) -> list[tuple[int, int]]:
    if options.mode == "pages":
        return [(number, number) for number in range(1, total + 1)]

    if options.mode == "chunk":
        step = options.chunk_size
        return [
            (start, min(start + step - 1, total))
            for start in range(1, total + 1, step)
        ]

    try:
        ranges = parse_page_ranges(options.ranges)
    except OptionsError as exc:
        raise SplitError(str(exc)) from exc
    if not ranges:
        raise SplitError("Podaj numery stron, np. 1-3,4-6.")

    groups: list[tuple[int, int]] = []
    for start, end in ranges:
        if start > total:
            raise SplitError(
                f"Zakres od strony {start} jest poza dokumentem (dokument ma {total} stron)."
            )
        if end is None:
            finish = total
        elif end > total:
            raise SplitError(
                f"Zakres {start}-{end} jest poza dokumentem (dokument ma {total} stron)."
            )
        else:
            finish = end
        groups.append((start, finish))
    return groups


def _output_path(source: Path, start: int, end: int) -> Path:
    stem = f"{source.stem}_strony-{start}" if start == end else f"{source.stem}_strony-{start}-{end}"
    candidate = source.with_name(f"{stem}.pdf")
    index = 1
    while candidate.exists():
        index += 1
        candidate = source.with_name(f"{stem} ({index}).pdf")
    return candidate


def split_pdf(source: str | Path, options: SplitOptions | None = None) -> SplitResult:
    """Dzieli dokument na osobne pliki zapisywane obok oryginału."""
    options = options or SplitOptions()
    source_path = ensure_pdf_source(Path(source))

    doc = _open_pdf(source_path)
    try:
        total = doc.page_count
        groups = _page_groups(total, options)
        if not groups:
            raise SplitError("Nie wybrano żadnych stron do podziału.")
        if len(groups) > MAX_PARTS:
            raise SplitError(
                f"Powstałoby {len(groups)} plików, a limit to {MAX_PARTS}. "
                "Użyj trybu „co X stron”."
            )
        metadata = doc.metadata or {}
        parts: list[SplitPart] = []
        for start, end in groups:
            part_doc = pymupdf.open()
            try:
                try:
                    part_doc.insert_pdf(doc, from_page=start - 1, to_page=end - 1)
                except Exception as exc:  # noqa: BLE001
                    raise SplitError(
                        f"Nie mogę odczytać stron {start}-{end} z pliku "
                        f"„{source_path.name}” - plik wygląda na uszkodzony ({exc})."
                    ) from exc
                if metadata:
                    part_doc.set_metadata(metadata)
                output = _output_path(source_path, start, end)
                _save_atomically(part_doc, output)
            finally:
                part_doc.close()
            parts.append(SplitPart(path=output, from_page=start, to_page=end))
    finally:
        doc.close()

    return SplitResult(source=source_path, page_count=total, parts=parts)
