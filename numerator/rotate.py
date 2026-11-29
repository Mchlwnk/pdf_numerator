"""Obracanie stron dokumentu PDF."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .core import _open_pdf, _save_atomically
from .options import OptionsError, parse_page_ranges
from .paths import ensure_pdf_source, resolve_output

ROTATE_SUFFIX = "_obrocony"
ROTATE_ANGLES = (90, 180, 270)
ROTATE_MODES = ("all", "selected")


class RotateError(RuntimeError):
    """Nie udało się obrócić stron."""


@dataclass(frozen=True)
class RotateOptions:
    """Jak obrócić strony.

    ``angle`` - 90, 180 lub 270 stopni zgodnie z ruchem wskazówek zegara,
    ``mode``  - ``all`` (wszystkie strony) albo ``selected`` (zakresy w ``pages``).
    """

    angle: int = 90
    mode: str = "all"
    pages: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.angle, int) or isinstance(self.angle, bool):
            raise RotateError("Kąt obrotu musi być liczbą całkowitą.")
        if self.angle not in ROTATE_ANGLES:
            raise RotateError(
                f"Nieznany kąt obrotu: {self.angle}. Dozwolone: 90, 180, 270."
            )
        if self.mode not in ROTATE_MODES:
            raise RotateError(f"Nieznany tryb obracania: {self.mode!r}.")
        if not isinstance(self.pages, str):
            raise RotateError("Numery stron muszą być tekstem, np. 1, 3-5.")


@dataclass
class RotateResult:
    output_path: Path
    page_count: int
    rotated_pages: list[int]
    angle: int

    def describe(self) -> str:
        return (
            f"Zapisano {self.output_path.name}: obrócono "
            f"{len(self.rotated_pages)} z {self.page_count} stron o {self.angle}°."
        )


def _pages_to_rotate(total: int, options: RotateOptions) -> list[int]:
    if options.mode == "all":
        return list(range(1, total + 1))

    try:
        ranges = parse_page_ranges(options.pages)
    except OptionsError as exc:
        raise RotateError(str(exc)) from exc
    if not ranges:
        raise RotateError("Podaj numery stron do obrócenia, np. 1, 3-5.")

    pages: set[int] = set()
    for start, end in ranges:
        if start > total:
            raise RotateError(
                f"Zakres od strony {start} jest poza dokumentem (dokument ma {total} stron)."
            )
        if end is not None and end > total:
            raise RotateError(
                f"Zakres {start}-{end} jest poza dokumentem (dokument ma {total} stron)."
            )
        finish = total if end is None else end
        pages.update(range(start, finish + 1))
    return sorted(pages)


def rotate_pages(
    source: str | Path,
    options: RotateOptions | None = None,
    destination: str | Path | None = None,
) -> RotateResult:
    """Obraca wskazane strony, zapisując kopię obok oryginału."""
    options = options or RotateOptions()
    source_path = ensure_pdf_source(Path(source))

    doc = _open_pdf(source_path)
    try:
        total = doc.page_count
        pages = _pages_to_rotate(total, options)
        if not pages:
            raise RotateError("Nie ma żadnych stron do obrócenia.")

        for page_number in pages:
            page = doc[page_number - 1]
            page.set_rotation((page.rotation + options.angle) % 360)

        output_path = resolve_output(
            source_path,
            suffix=ROTATE_SUFFIX,
            destination=Path(destination) if destination else None,
        )
        _save_atomically(doc, output_path)
    finally:
        doc.close()

    return RotateResult(
        output_path=output_path,
        page_count=total,
        rotated_pages=pages,
        angle=options.angle,
    )
