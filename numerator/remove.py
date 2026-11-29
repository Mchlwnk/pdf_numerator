"""Usuwanie stron z dokumentu PDF."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .core import NumberingResult, _open_pdf, _save_atomically, number_pdf
from .options import NumberOptions, OptionsError, parse_page_ranges
from .paths import ensure_pdf_source, resolve_output

REMOVE_MODES = ("selected", "every")
REMOVED_SUFFIX = "_bez-stron"


class RemoveError(RuntimeError):
    """Nie udało się usunąć stron."""


@dataclass(frozen=True)
class RemoveOptions:
    """Które strony usunąć.

    ``selected`` - strony według numerów, np. ``3,5-7``,
    ``every``    - każda X-ta strona (X >= 2).
    """

    mode: str = "selected"
    pages: str = ""
    every: int = 2

    def __post_init__(self) -> None:
        if self.mode not in REMOVE_MODES:
            raise RemoveError(f"Nieznany tryb usuwania: {self.mode!r}.")
        if not isinstance(self.pages, str):
            raise RemoveError("Numery stron muszą być tekstem, np. 3,5-7.")
        if not isinstance(self.every, int) or isinstance(self.every, bool):
            raise RemoveError("Liczba stron musi być liczbą całkowitą.")
        if self.every < 2:
            raise RemoveError("„Co X stron” wymaga liczby większej od 1.")


@dataclass
class RemoveResult:
    output_path: Path
    page_count_before: int
    page_count_after: int
    removed_pages: list[int]
    numbered: NumberingResult | None = None

    def describe(self) -> str:
        numbering = (
            f"numeracja {self.numbered.first_number}-{self.numbered.last_number}"
            if self.numbered is not None
            else "bez numeracji"
        )
        return (
            f"Zapisano {self.output_path.name}: usunięto {len(self.removed_pages)} stron, "
            f"zostało {self.page_count_after} ({numbering})."
        )


def _pages_to_remove(total: int, options: RemoveOptions) -> list[int]:
    if options.mode == "every":
        return list(range(options.every, total + 1, options.every))

    try:
        ranges = parse_page_ranges(options.pages)
    except OptionsError as exc:
        raise RemoveError(str(exc)) from exc
    if not ranges:
        raise RemoveError("Podaj numery stron do usunięcia, np. 3,5-7.")

    pages: set[int] = set()
    for start, end in ranges:
        if start > total:
            raise RemoveError(
                f"Zakres od strony {start} jest poza dokumentem (dokument ma {total} stron)."
            )
        if end is not None and end > total:
            raise RemoveError(
                f"Zakres {start}-{end} jest poza dokumentem (dokument ma {total} stron)."
            )
        finish = total if end is None else end
        pages.update(range(start, finish + 1))
    return sorted(pages)


def remove_pages(
    source: str | Path,
    options: RemoveOptions | None = None,
    number: bool = False,
    number_options: NumberOptions | None = None,
    destination: str | Path | None = None,
) -> RemoveResult:
    """Usuwa wskazane strony, zapisując kopię obok oryginału (lub pod wskazaną nazwą)."""
    options = options or RemoveOptions()
    number_options = number_options or NumberOptions()
    source_path = ensure_pdf_source(Path(source))

    doc = _open_pdf(source_path)
    temp_path: Path | None = None
    try:
        total = doc.page_count
        removed = _pages_to_remove(total, options)
        if not removed:
            raise RemoveError("Nie ma żadnych stron do usunięcia.")
        if len(removed) >= total:
            raise RemoveError(
                "Nie można usunąć wszystkich stron dokumentu - zostaw przynajmniej jedną."
            )

        removed_set = set(removed)
        kept = [index for index in range(total) if (index + 1) not in removed_set]
        doc.select(kept)
        remaining = doc.page_count

        if number:
            handle, name = tempfile.mkstemp(prefix="pdfnum-remove-", suffix=".pdf")
            os.close(handle)
            temp_path = Path(name)
            doc.save(str(temp_path))
            output = resolve_output(
                source_path,
                suffix=number_options.suffix,
                destination=Path(destination) if destination else None,
                overwrite=number_options.overwrite,
            )
            numbered = number_pdf(temp_path, number_options, destination=output)
            output_path = numbered.output_path
        else:
            output_path = resolve_output(
                source_path,
                suffix=REMOVED_SUFFIX,
                destination=Path(destination) if destination else None,
                overwrite=number_options.overwrite,
            )
            _save_atomically(doc, output_path)
            numbered = None
    finally:
        doc.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    return RemoveResult(
        output_path=output_path,
        page_count_before=total,
        page_count_after=remaining,
        removed_pages=removed,
        numbered=numbered,
    )
