"""Dzielenie jednego PDF-a na kilka plików."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .core import _open_pdf, _save_atomically
from .options import OptionsError, parse_page_ranges
from .paths import ensure_pdf_source, is_writable_directory

SPLIT_MODES = ("after", "pages", "chunk", "ranges")
MAX_PARTS = 200


class SplitError(RuntimeError):
    """Nie udało się podzielić dokumentu."""


@dataclass(frozen=True)
class SplitOptions:
    """Jak podzielić dokument.

    ``after``  - po podanych stronach, np. ``5`` lub ``5,10`` (domyślne),
    ``pages``  - każda strona osobno,
    ``chunk``  - po ``chunk_size`` stron,
    ``ranges`` - według numerów stron, np. ``1-3,4-6,7-9`` (każdy zakres = plik).
    """

    mode: str = "after"
    chunk_size: int = 10
    ranges: str = ""
    cuts: str = ""

    def __post_init__(self) -> None:
        if self.mode not in SPLIT_MODES:
            raise SplitError(f"Nieznany tryb dzielenia: {self.mode!r}.")
        if not isinstance(self.chunk_size, int) or isinstance(self.chunk_size, bool):
            raise SplitError("Liczba stron w pliku musi być liczbą całkowitą.")
        if self.chunk_size < 1:
            raise SplitError("Liczba stron w pliku musi być większa od zera.")
        if not isinstance(self.ranges, str):
            raise SplitError("Numery stron muszą być tekstem, np. 1-3,4-6.")
        if not isinstance(self.cuts, str):
            raise SplitError("Numery stron muszą być tekstem, np. 5,10.")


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
    directory: Path
    page_count: int
    parts: list[SplitPart]

    def describe(self) -> str:
        return (
            f"Podzielono {self.source.name} ({self.page_count} stron) "
            f"na {len(self.parts)} plik(ów)."
        )


def _parse_cuts(text: str, total: int) -> list[int]:
    numbers: list[int] = []
    for raw in str(text or "").replace(";", ",").split(","):
        chunk = raw.strip()
        if not chunk:
            continue
        if not chunk.isdigit():
            raise SplitError(f"Niepoprawny numer strony: {chunk!r}.")
        value = int(chunk)
        if not 1 <= value < total:
            raise SplitError(
                f"Numer strony {value} musi mieścić się w zakresie 1-{total - 1}."
            )
        numbers.append(value)
    if not numbers:
        raise SplitError("Podaj numery stron, po których podzielić, np. 5 lub 5,10.")
    return sorted(set(numbers))


def _page_groups(total: int, options: SplitOptions) -> list[tuple[int, int]]:
    if options.mode == "after":
        groups: list[tuple[int, int]] = []
        start = 1
        for cut in _parse_cuts(options.cuts, total):
            groups.append((start, cut))
            start = cut + 1
        groups.append((start, total))
        return groups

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

    groups = []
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


def _output_path(directory: Path, source: Path, start: int, end: int) -> Path:
    prefix = f"{start}" if start == end else f"{start}-{end}"
    candidate = directory / f"{prefix}_{source.stem}.pdf"
    index = 1
    while candidate.exists():
        index += 1
        candidate = directory / f"{prefix}_{source.stem} ({index}).pdf"
    return candidate


def split_pdf(
    source: str | Path,
    options: SplitOptions | None = None,
    destination: str | Path | None = None,
) -> SplitResult:
    """Dzieli dokument na pliki zapisywane obok oryginału (lub we wskazanym katalogu)."""
    options = options or SplitOptions()
    source_path = ensure_pdf_source(Path(source))
    directory = Path(destination).expanduser() if destination else source_path.parent
    if not directory.is_dir():
        raise SplitError(f"Nie ma takiego katalogu: {directory}")
    if not is_writable_directory(directory):
        raise SplitError(f"Brak prawa zapisu w katalogu: {directory}")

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
                output = _output_path(directory, source_path, start, end)
                _save_atomically(part_doc, output)
            finally:
                part_doc.close()
            parts.append(SplitPart(path=output, from_page=start, to_page=end))
    finally:
        doc.close()

    return SplitResult(
        source=source_path, directory=directory, page_count=total, parts=parts
    )
