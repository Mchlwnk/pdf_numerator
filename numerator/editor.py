"""Prosty edytor tekstu w PDF: poprawianie fragmentów i dodawanie napisów.

Edytor pracuje na kopii dokumentu w katalogu tymczasowym. Podmiana tekstu korzysta
z redakcji (tekst naprawdę znika z warstwy tekstowej), a linie i obrazy w tle
zostają nietknięte. Oryginał nigdy nie jest modyfikowany - zapis tworzy nowy plik
z końcówką ``_edytowany``.
"""

from __future__ import annotations

import base64
import math
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .core import NumberingError, _open_pdf
from .fonts import fits_winansi, font_candidates
from .options import OptionsError, parse_hex_color
from .paths import PathError, ensure_pdf_source, resolve_output

EDITOR_SUFFIX = "_edytowany"
MAX_UNDO = 30
MAX_TEXT_LENGTH = 2000
MIN_FONT_SIZE = 4.0
MAX_FONT_SIZE = 200.0
MAX_RENDER_WIDTH = 1100
MAX_RENDER_HEIGHT = 1500
MAX_ZOOM = 2.0
MAX_IMAGE_BYTES = 20 << 20  # 20 MB
MAX_IMAGE_SIDE = 12_000
MAX_IMAGE_PIXELS = 25_000_000
MIN_IMAGE_WIDTH = 5.0
MAX_IMAGE_WIDTH = 2_000.0
MIN_BACKGROUND_PADDING = 0.0
MAX_BACKGROUND_PADDING = 100.0
DEFAULT_BACKGROUND_PADDING = 2.0
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")
ELEMENT_KINDS = ("text", "image", "drawing")

# Czcionki bazowe PDF (bez osadzania) - rodzina + pogrubienie/kursywa.
_BASE14 = {
    ("helv", False, False): "helv",
    ("helv", True, False): "hebo",
    ("helv", False, True): "heit",
    ("helv", True, True): "hebi",
    ("tiro", False, False): "tiro",
    ("tiro", True, False): "tibo",
    ("tiro", False, True): "tiit",
    ("tiro", True, True): "tibi",
    ("cour", False, False): "cour",
    ("cour", True, False): "cobo",
    ("cour", False, True): "coit",
    ("cour", True, True): "cobi",
}

_FONT_CACHE: dict[str, pymupdf.Font] = {}
_FONT_LOCK = threading.Lock()
_DEJAVU_CACHE: list[Path | None] = []


class EditorError(RuntimeError):
    """Nie udało się wykonać operacji edycyjnej."""


@dataclass(frozen=True)
class EditorSpan:
    """Fragment tekstu na stronie, ze współrzędnymi w układzie wyświetlania."""

    text: str
    bbox: tuple[float, float, float, float]
    origin: tuple[float, float]
    size: float
    color: str
    font: str
    bold: bool = False
    italic: bool = False


@dataclass
class EditorPage:
    page_number: int
    page_count: int
    width: float
    height: float
    width_px: int
    height_px: int
    image: str  # PNG zakodowany w base64 (gotowy do data:image/png;base64,...)
    spans: list[EditorSpan]
    can_undo: bool


@dataclass
class EditorResult:
    output_path: Path
    page_count: int
    edits: int

    def describe(self) -> str:
        return (
            f"Zapisano {self.output_path.name} "
            f"({self.page_count} stron, zmiany: {self.edits})."
        )


@dataclass(frozen=True)
class EditorImage:
    """Obraz przygotowany do wstawienia (logo, podpis, pieczątka)."""

    id: str
    name: str
    width: int
    height: int
    size_bytes: int


@dataclass(frozen=True)
class EditorElement:
    """Element znaleziony na stronie: tekst, obraz albo grafika."""

    kind: str
    bbox: tuple[float, float, float, float]
    label: str
    detail: str


@dataclass
class EditorSession:
    """Jedna sesja edycji - kopia robocza, stos cofania i zapis wyniku."""

    source: Path
    page_count: int = 0
    directory: Path = field(init=False)
    working: Path = field(init=False)
    edits: int = 0
    _undo: list[Path] = field(default_factory=list, init=False)
    _counter: int = field(default=0, init=False)
    _images: dict[str, tuple[Path, EditorImage]] = field(default_factory=dict, init=False)
    _image_counter: int = field(default=0, init=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False)
    _closed: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        try:
            self.source = ensure_pdf_source(Path(self.source))
        except PathError as exc:
            raise EditorError(str(exc)) from exc

        doc = self._open(self.source)
        try:
            self.page_count = doc.page_count
        finally:
            doc.close()

        self.directory = Path(tempfile.mkdtemp(prefix="pdfnum-edit-"))
        self.working = self.directory / "working.pdf"
        shutil.copyfile(self.source, self.working)

    # -- cykl życia -----------------------------------------------------------

    def __enter__(self) -> "EditorSession":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._clear_undo()
            shutil.rmtree(self.directory, ignore_errors=True)

    @property
    def can_undo(self) -> bool:
        with self._lock:
            return bool(self._undo)

    # -- odczyt strony --------------------------------------------------------

    def render_page(self, page_number: int,
                    max_width: int = MAX_RENDER_WIDTH,
                    max_height: int = MAX_RENDER_HEIGHT) -> EditorPage:
        """Renderuje stronę do PNG i zwraca jej fragmenty tekstu."""
        with self._lock:
            self._ensure_open()
            doc = self._open(self.working)
            try:
                total = doc.page_count
                index = _page_index(page_number, total)
                page = doc[index]
                return self._render(page, index + 1, total, max_width, max_height)
            finally:
                doc.close()

    def _render(self, page: pymupdf.Page, page_number: int, total: int,
                max_width: int, max_height: int) -> EditorPage:
        width = max(float(page.rect.width), 1.0)
        height = max(float(page.rect.height), 1.0)
        zoom = min(max_width / width, max_height / height, MAX_ZOOM)
        zoom = max(zoom, 0.2)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return EditorPage(
            page_number=page_number,
            page_count=total,
            width=width,
            height=height,
            width_px=pix.width,
            height_px=pix.height,
            image=base64.b64encode(pix.tobytes("png")).decode("ascii"),
            spans=_page_spans(page),
            can_undo=self.can_undo,
        )

    # -- edycja ---------------------------------------------------------------

    def replace_text(
        self,
        page_number: int,
        *,
        rect: tuple[float, float, float, float] | list[float],
        origin: tuple[float, float] | list[float],
        text: str,
        font_size: float,
        color: str = "#000000",
        font: str = "",
        bold: bool = False,
        italic: bool = False,
        fit_width: bool = True,
    ) -> None:
        """Usuwa tekst w prostokącie i wstawia w jego miejsce nowy napis."""
        text = _clean_text(text)
        box = _rect(rect)
        point = _point(origin)
        size = _font_size(font_size)
        rgb = _rgb(color)
        font_name = (font or "").lower()
        bold = bool(bold) or "bold" in font_name or "black" in font_name
        italic = (bool(italic) or "italic" in font_name or "oblique" in font_name)

        def mutate(doc: pymupdf.Document) -> None:
            page = doc[_page_index(page_number, doc.page_count)]
            display_box = pymupdf.Rect(*box) & pymupdf.Rect(0, 0, page.rect.width,
                                                           page.rect.height)
            if display_box.is_empty:
                raise EditorError("Zaznaczony fragment leży poza stroną.")

            redact_rect = display_box * page.derotation_matrix
            page.add_redact_annot(redact_rect)
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )

            if text:
                render_size = size
                if fit_width and box[2] > box[0]:
                    width = _text_width(text, size, font, bold, italic)
                    available = box[2] - box[0]
                    if width > available > 0:
                        render_size = max(MIN_FONT_SIZE, size * available / width)
                anchor = _insert_anchor(point, box, page.rotation)
                insert = pymupdf.Point(*anchor) * page.derotation_matrix
                _insert_text(page, insert, text, render_size, rgb, font, bold, italic)

        self._mutate(mutate)

    def add_text(
        self,
        page_number: int,
        *,
        x: float,
        y: float,
        text: str,
        font_size: float = 12.0,
        color: str = "#000000",
        font: str = "",
        bold: bool = False,
        italic: bool = False,
        background: bool = False,
        background_color: str = "#ffffff",
        background_padding: float = DEFAULT_BACKGROUND_PADDING,
    ) -> None:
        """Wstawia napis; ``x, y`` to lewy górny róg tekstu w układzie wyświetlania."""
        text = _clean_text(text)
        if not text.strip():
            raise EditorError("Wpisz tekst do dodania.")
        size = _font_size(font_size)
        rgb = _rgb(color)
        start_x = _finite(x, "Położenie X")
        start_y = _finite(y, "Położenie Y")
        background_settings = _background_settings(
            background, background_color, background_padding
        )

        def mutate(doc: pymupdf.Document) -> None:
            page = doc[_page_index(page_number, doc.page_count)]
            width = float(page.rect.width)
            height = float(page.rect.height)
            left = min(max(start_x, 0.0), max(width - 1.0, 0.0))
            top = min(max(start_y, 0.0), max(height - 1.0, 0.0))
            ascent = _ascent(text, font, bold, italic) * size
            line_height = size * 1.25

            lines = []
            max_width = 0.0
            last_index = 0
            for line_number, line in enumerate(text.split("\n")):
                if not line:
                    continue
                lines.append((line_number, line))
                max_width = max(max_width, _text_width(line, size, font, bold, italic))
                last_index = line_number

            if background_settings is not None:
                background_rgb, padding = background_settings
                descent = _descent(text, font, bold, italic) * size
                box = pymupdf.Rect(
                    left - padding,
                    top - padding,
                    left + max_width + padding,
                    top + ascent + last_index * line_height + descent + padding,
                )
                _draw_background(page, box, background_rgb)

            for line_number, line in lines:
                baseline_y = top + ascent + line_number * line_height
                if baseline_y > height + line_height:
                    break
                point = pymupdf.Point(left, baseline_y) * page.derotation_matrix
                _insert_text(page, point, line, size, rgb, font, bold, italic)

        self._mutate(mutate)

    # -- obrazy ---------------------------------------------------------------

    def store_image(self, name: str, data: bytes) -> EditorImage:
        """Zapisuje obraz w katalogu sesji i zwraca jego metadane."""
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise EditorError("Nie otrzymałem obrazu.")
        data = bytes(data)
        if len(data) > MAX_IMAGE_BYTES:
            raise EditorError(
                f"Obraz jest za duży (limit {MAX_IMAGE_BYTES // (1024 * 1024)} MB)."
            )
        with self._lock:
            self._ensure_open()
            try:
                pixmap = pymupdf.Pixmap(data)
            except Exception as exc:  # noqa: BLE001 - różne błędy dekodowania
                raise EditorError(
                    "Nie mogę odczytać tego obrazu. Obsługiwane są PNG, JPEG, "
                    "BMP, GIF, TIFF i WebP."
                ) from exc
            width, height = pixmap.width, pixmap.height
            if width < 1 or height < 1:
                raise EditorError("Obraz nie ma poprawnych wymiarów.")
            if width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE:
                raise EditorError(
                    f"Obraz jest zbyt duży (limit {MAX_IMAGE_SIDE} px na bok)."
                )
            if width * height > MAX_IMAGE_PIXELS:
                raise EditorError(
                    "Obraz ma za dużo pikseli (limit 25 megapikseli)."
                )

            safe_name = Path(str(name or "obraz.png")).name or "obraz.png"
            suffix = Path(safe_name).suffix.lower()
            if suffix not in IMAGE_SUFFIXES:
                suffix = ".img"
            self._image_counter += 1
            image_id = f"img-{self._image_counter:04d}"
            path = self.directory / f"{image_id}{suffix}"
            path.write_bytes(data)
            info = EditorImage(
                id=image_id,
                name=safe_name,
                width=width,
                height=height,
                size_bytes=len(data),
            )
            self._images[image_id] = (path, info)
            return info

    def add_image(
        self,
        page_number: int,
        *,
        x: float,
        y: float,
        width: float,
        image_id: str,
        background: bool = False,
        background_color: str = "#ffffff",
        background_padding: float = DEFAULT_BACKGROUND_PADDING,
    ) -> None:
        """Wstawia obraz; ``x, y`` to lewy górny róg, ``width`` - szerokość w punktach."""
        start_x = _finite(x, "Położenie X")
        start_y = _finite(y, "Położenie Y")
        requested = _finite(width, "Szerokość obrazu")
        if not MIN_IMAGE_WIDTH <= requested <= MAX_IMAGE_WIDTH:
            raise EditorError(
                f"Szerokość obrazu musi mieścić się w zakresie "
                f"{MIN_IMAGE_WIDTH:g}-{MAX_IMAGE_WIDTH:g} pt."
            )
        if not isinstance(image_id, str) or not image_id:
            raise EditorError("Najpierw wybierz obraz do wstawienia.")
        background_settings = _background_settings(
            background, background_color, background_padding
        )

        with self._lock:
            self._ensure_open()
            stored = self._images.get(image_id)
            if stored is None:
                raise EditorError("Ten obraz nie jest już dostępny - wybierz go ponownie.")
            path, info = stored
            data = path.read_bytes()

        def mutate(doc: pymupdf.Document) -> None:
            page = doc[_page_index(page_number, doc.page_count)]
            page_width = float(page.rect.width)
            page_height = float(page.rect.height)

            image_width = min(requested, page_width)
            image_height = image_width * info.height / max(info.width, 1)
            if image_height > page_height:
                image_height = page_height
                image_width = image_height * info.width / max(info.height, 1)

            left = min(max(start_x, 0.0), max(page_width - image_width, 0.0))
            top = min(max(start_y, 0.0), max(page_height - image_height, 0.0))
            if background_settings is not None:
                background_rgb, padding = background_settings
                _draw_background(page, pymupdf.Rect(
                    left - padding,
                    top - padding,
                    left + image_width + padding,
                    top + image_height + padding,
                ), background_rgb)
            first = pymupdf.Point(left, top) * page.derotation_matrix
            second = pymupdf.Point(left + image_width,
                                   top + image_height) * page.derotation_matrix
            target = pymupdf.Rect(first, second).normalize()
            page.insert_image(
                target,
                stream=data,
                keep_proportion=True,
                rotate=page.rotation,
                overlay=True,
            )

        self._mutate(mutate)

    # -- usuwanie elementów ---------------------------------------------------

    def find_element(self, page_number: int, *, x: float, y: float) -> EditorElement | None:
        """Znajduje element pod punktem: tekst, obraz albo grafikę."""
        point = pymupdf.Point(_finite(x, "Położenie X"), _finite(y, "Położenie Y"))
        with self._lock:
            self._ensure_open()
            doc = self._open(self.working)
            try:
                page = doc[_page_index(page_number, doc.page_count)]
                return _find_element(page, point)
            finally:
                doc.close()

    def delete_element(
        self,
        page_number: int,
        *,
        kind: str,
        bbox: tuple[float, float, float, float] | list[float],
    ) -> None:
        """Usuwa wskazany element, nie ruszając pozostałych warstw strony."""
        if kind not in ELEMENT_KINDS:
            raise EditorError("Nieznany typ elementu do usunięcia.")
        box = _rect(bbox)

        def mutate(doc: pymupdf.Document) -> None:
            page = doc[_page_index(page_number, doc.page_count)]
            redact_box = pymupdf.Rect(*box)
            if kind == "drawing":
                # Cienkie linie mają zerową wysokość - dodajemy margines.
                redact_box = redact_box + (-0.75, -0.75, 0.75, 0.75)
            display_box = redact_box & page.rect
            if display_box.is_empty:
                raise EditorError("Zaznaczony element leży poza stroną.")
            redact_rect = display_box * page.derotation_matrix
            page.add_redact_annot(redact_rect)
            page.apply_redactions(
                images=(pymupdf.PDF_REDACT_IMAGE_REMOVE if kind == "image"
                        else pymupdf.PDF_REDACT_IMAGE_NONE),
                graphics=(pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED
                          if kind == "drawing"
                          else pymupdf.PDF_REDACT_LINE_ART_NONE),
                text=(pymupdf.PDF_REDACT_TEXT_REMOVE if kind == "text"
                      else pymupdf.PDF_REDACT_TEXT_NONE),
            )

        self._mutate(mutate)

    def undo(self) -> bool:
        """Przywraca poprzedni stan. Zwraca False, gdy nie ma czego cofać."""
        with self._lock:
            self._ensure_open()
            if not self._undo:
                return False
            snapshot = self._undo.pop()
            try:
                _copy_atomically(snapshot, self.working)
            finally:
                snapshot.unlink(missing_ok=True)
            self.edits = max(0, self.edits - 1)
            return True

    def reset(self) -> None:
        """Odrzuca wszystkie zmiany - wraca do stanu z chwili otwarcia."""
        with self._lock:
            self._ensure_open()
            _copy_atomically(self.source, self.working)
            self._clear_undo()
            self.edits = 0

    # -- zapis ----------------------------------------------------------------

    def save(self, destination: str | Path | None = None) -> EditorResult:
        """Zapisuje kopię roboczą jako nowy plik (nigdy nie nadpisuje oryginału)."""
        with self._lock:
            self._ensure_open()
            try:
                output = resolve_output(
                    self.source,
                    suffix=EDITOR_SUFFIX,
                    destination=Path(destination) if destination else None,
                )
            except PathError as exc:
                raise EditorError(str(exc)) from exc

            output.parent.mkdir(parents=True, exist_ok=True)
            temp = output.with_name(output.name + ".part")
            try:
                shutil.copyfile(self.working, temp)
                with pymupdf.open(temp) as check:
                    if check.page_count != self.page_count:
                        raise EditorError(
                            "Zapisany plik ma inną liczbę stron niż oryginał."
                        )
                os.replace(temp, output)
            except EditorError:
                temp.unlink(missing_ok=True)
                raise
            except Exception as exc:  # noqa: BLE001
                temp.unlink(missing_ok=True)
                raise EditorError(f"Nie udało się zapisać pliku: {exc}") from exc

            return EditorResult(
                output_path=output,
                page_count=self.page_count,
                edits=self.edits,
            )

    # -- pomocnicze -----------------------------------------------------------

    @staticmethod
    def _open(path: Path) -> pymupdf.Document:
        try:
            return _open_pdf(path)
        except NumberingError as exc:
            raise EditorError(str(exc)) from exc

    def _ensure_open(self) -> None:
        if self._closed:
            raise EditorError("Sesja edycji została już zamknięta.")

    def _snapshot(self) -> None:
        self._counter += 1
        snapshot = self.directory / f"undo-{self._counter:04d}.pdf"
        shutil.copyfile(self.working, snapshot)
        self._undo.append(snapshot)
        if len(self._undo) > MAX_UNDO:
            oldest = self._undo.pop(0)
            oldest.unlink(missing_ok=True)

    def _clear_undo(self) -> None:
        for snapshot in self._undo:
            snapshot.unlink(missing_ok=True)
        self._undo.clear()

    def _mutate(self, action) -> None:
        """Wykonuje zmianę na kopii roboczej z możliwością cofnięcia."""
        with self._lock:
            self._ensure_open()
            self._snapshot()
            document: pymupdf.Document | None = None
            temp = self.working.with_name("working.next.pdf")
            try:
                document = self._open(self.working)
                action(document)
                document.save(str(temp), garbage=3, deflate=True)
                document.close()
                document = None
                os.replace(temp, self.working)
            except Exception:
                if document is not None:
                    document.close()
                temp.unlink(missing_ok=True)
                snapshot = self._undo.pop() if self._undo else None
                if snapshot is not None:
                    snapshot.unlink(missing_ok=True)
                raise
            self.edits += 1


# -- funkcje pomocnicze -------------------------------------------------------


def _copy_atomically(source: Path, target: Path) -> None:
    """Podmienia plik dopiero po skopiowaniu całości (bez ryzyka części zapisu)."""
    temp = target.with_name(target.name + ".next")
    try:
        shutil.copyfile(source, temp)
        os.replace(temp, target)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def _page_index(page_number: int, total: int) -> int:
    if isinstance(page_number, bool) or not isinstance(page_number, int):
        raise EditorError("Numer strony musi być liczbą całkowitą.")
    if not 1 <= page_number <= total:
        raise EditorError(
            f"Strona {page_number} nie istnieje (dokument ma {total} stron)."
        )
    return page_number - 1


def _clean_text(text: str) -> str:
    if not isinstance(text, str):
        raise EditorError("Tekst musi być zwykłym tekstem.")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if len(text) > MAX_TEXT_LENGTH:
        raise EditorError(
            f"Tekst jest za długi (limit {MAX_TEXT_LENGTH} znaków)."
        )
    return text


def _finite(value, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise EditorError(f"{label} musi być liczbą.") from exc
    if not math.isfinite(number):
        raise EditorError(f"{label} musi być liczbą.")
    return number


def _rect(values) -> tuple[float, float, float, float]:
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        raise EditorError("Prostokąt tekstu musi mieć cztery współrzędne.")
    x0, y0, x1, y1 = (_finite(value, "Współrzędna prostokąta") for value in values)
    if x1 < x0 or y1 < y0:
        raise EditorError("Prostokąt tekstu ma odwrócone współrzędne.")
    return x0, y0, x1, y1


def _point(values) -> tuple[float, float]:
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        raise EditorError("Punkt wstawienia musi mieć dwie współrzędne.")
    return (_finite(values[0], "Współrzędna X"),
            _finite(values[1], "Współrzędna Y"))


def _font_size(value) -> float:
    size = _finite(value, "Rozmiar czcionki")
    if not MIN_FONT_SIZE <= size <= MAX_FONT_SIZE:
        raise EditorError(
            f"Rozmiar czcionki musi mieścić się w zakresie "
            f"{MIN_FONT_SIZE:g}-{MAX_FONT_SIZE:g} pt."
        )
    return size


def _rgb(value: str) -> tuple[float, float, float]:
    try:
        return parse_hex_color(value)
    except (OptionsError, AttributeError) as exc:
        raise EditorError(str(exc)) from exc


def _background_settings(background: bool, color: str,
                         padding: float) -> tuple[tuple[float, float, float], float] | None:
    if not background:
        return None
    rgb = _rgb(color or "#ffffff")
    pad = _finite(padding, "Margines tła")
    if not MIN_BACKGROUND_PADDING <= pad <= MAX_BACKGROUND_PADDING:
        raise EditorError(
            f"Margines tła musi mieścić się w zakresie "
            f"{MIN_BACKGROUND_PADDING:g}-{MAX_BACKGROUND_PADDING:g} pt."
        )
    return rgb, pad


def _draw_background(page: pymupdf.Page, display_rect: pymupdf.Rect,
                     rgb: tuple[float, float, float]) -> None:
    target = pymupdf.Rect(display_rect) * page.derotation_matrix
    page.draw_rect(target, color=None, fill=rgb, width=0, overlay=True)


def _color_hex(value: int) -> str:
    return f"#{(value >> 16) & 0xFF:02x}{(value >> 8) & 0xFF:02x}{value & 0xFF:02x}"


def _span_family(font: str) -> str:
    name = (font or "").lower()
    if "courier" in name or "mono" in name or "consol" in name:
        return "cour"
    if any(key in name for key in ("times", "serif", "georgia", "garamond",
                                   "book", "roman")):
        return "tiro"
    return "helv"


def _base14(font: str, bold: bool, italic: bool) -> str:
    return _BASE14[(_span_family(font), bool(bold), bool(italic))]


def _dejavu_path() -> Path | None:
    if not _DEJAVU_CACHE:
        path = next((candidate for candidate in font_candidates()
                     if candidate.is_file()), None)
        _DEJAVU_CACHE.append(path)
    return _DEJAVU_CACHE[0]


def _load_font(name: str) -> pymupdf.Font:
    with _FONT_LOCK:
        font = _FONT_CACHE.get(name)
        if font is None:
            font = pymupdf.Font(name)
            _FONT_CACHE[name] = font
        return font


def _load_unicode_font(path: Path) -> pymupdf.Font:
    key = f"file:{path}"
    with _FONT_LOCK:
        font = _FONT_CACHE.get(key)
        if font is None:
            font = pymupdf.Font(fontfile=str(path))
            _FONT_CACHE[key] = font
        return font


def _text_font(text: str, font: str, bold: bool, italic: bool):
    """Zwraca (nazwa, ścieżka, obiekt Font) dla podanego tekstu."""
    if fits_winansi(text):
        name = _base14(font, bold, italic)
        return name, None, _load_font(name)
    path = _dejavu_path()
    if path is None:
        raise EditorError(
            "Ten tekst zawiera znaki spoza podstawowego zestawu, a nie znalazłem "
            "czcionki Unicode (DejaVu Sans)."
        )
    return "PDFNumeratorEdit", path, _load_unicode_font(path)


def _insert_anchor(origin: tuple[float, float],
                   box: tuple[float, float, float, float],
                   rotation: int) -> tuple[float, float]:
    """Punkt początkowy napisu w układzie wyświetlania (zależny od obrotu strony).

    ``Page.insert_text(rotate=...)`` zaczyna pisać od lewej krawędzi tekstu
    w układzie wyświetlania, ale współrzędna ``origin`` ze słownika tekstu
    wskazuje początek linii w układzie strony. Przy obrocie 180° trzeba ją
    przesunąć na drugi koniec ramki.
    """
    turn = rotation % 360
    if turn == 90:
        return origin[0], box[1]
    if turn == 180:
        return box[0], origin[1]
    if turn == 270:
        return origin[0], box[3]
    return origin[0], origin[1]


def _text_width(text: str, size: float, font: str, bold: bool, italic: bool) -> float:
    _, _, loaded = _text_font(text, font, bold, italic)
    return loaded.text_length(text, fontsize=size)


def _ascent(text: str, font: str, bold: bool, italic: bool) -> float:
    _, _, loaded = _text_font(text, font, bold, italic)
    return loaded.ascender


def _descent(text: str, font: str, bold: bool, italic: bool) -> float:
    _, _, loaded = _text_font(text, font, bold, italic)
    return max(0.0, -loaded.descender)


def _insert_text(page: pymupdf.Page, point: pymupdf.Point, text: str, size: float,
                 color: tuple[float, float, float], font: str, bold: bool,
                 italic: bool) -> None:
    name, path, _ = _text_font(text, font, bold, italic)
    kwargs = {
        "fontname": name,
        "fontsize": size,
        "color": color,
        "rotate": page.rotation,
        "overlay": True,
    }
    if path is not None:
        kwargs["fontfile"] = str(path)
    page.insert_text(point, text, **kwargs)


def _find_element(page: pymupdf.Page, point: pymupdf.Point) -> EditorElement | None:
    """Szuka elementu pod punktem w układzie wyświetlania."""
    text_candidates: list[tuple[float, EditorSpan]] = []
    for span in _page_spans(page):
        box = pymupdf.Rect(*span.bbox)
        if box.contains(point):
            area = max(box.width, 0.1) * max(box.height, 0.1)
            text_candidates.append((area, span))
    if text_candidates:
        _, best = min(text_candidates, key=lambda item: item[0])
        detail = " ".join(best.text.split())
        if len(detail) > 140:
            detail = detail[:137] + "…"
        return EditorElement(
            kind="text",
            bbox=best.bbox,
            label="Tekst",
            detail=detail,
        )

    rotation = page.rotation_matrix
    for info in page.get_image_info():
        try:
            box = pymupdf.Rect(info["bbox"]) * rotation
        except (KeyError, TypeError, ValueError):
            continue
        if box.contains(point):
            return EditorElement(
                kind="image",
                bbox=(round(box.x0, 2), round(box.y0, 2),
                      round(box.x1, 2), round(box.y1, 2)),
                label="Obraz",
                detail=f"{info.get('width', 0)} × {info.get('height', 0)} px",
            )

    page_rect = page.rect
    best_drawing: tuple[float, EditorElement] | None = None
    for drawing in page.get_drawings():
        rect = drawing.get("rect")
        if rect is None:
            continue
        try:
            box = pymupdf.Rect(rect) * rotation
        except (TypeError, ValueError):
            continue
        if (box.width >= page_rect.width * 0.98 and
                box.height >= page_rect.height * 0.98):
            continue
        if not (box + (-1.0, -1.0, 1.0, 1.0)).contains(point):
            continue
        area = max(box.width, 0.1) * max(box.height, 0.1)
        if best_drawing is None or area < best_drawing[0]:
            type_code = str(drawing.get("type") or "")
            label = {
                "s": "Linia",
                "f": "Wypełnienie",
                "fs": "Grafika",
            }.get(type_code, "Grafika")
            detail = f"{round(box.width, 1)} × {round(box.height, 1)} pt"
            best_drawing = (area, EditorElement(
                kind="drawing",
                bbox=(round(box.x0, 2), round(box.y0, 2),
                      round(box.x1, 2), round(box.y1, 2)),
                label=label,
                detail=detail,
            ))
    return best_drawing[1] if best_drawing is not None else None


def _page_spans(page: pymupdf.Page) -> list[EditorSpan]:
    """Fragmenty tekstu ze współrzędnymi w układzie wyświetlania (po obrocie)."""
    rotation = page.rotation_matrix
    spans: list[EditorSpan] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                text = span.get("text", "")
                if not text.strip():
                    continue
                try:
                    box = pymupdf.Rect(span["bbox"]) * rotation
                    origin = pymupdf.Point(span["origin"]) * rotation
                except (KeyError, TypeError, ValueError):
                    continue
                flags = int(span.get("flags", 0))
                spans.append(EditorSpan(
                    text=text,
                    bbox=(round(box.x0, 2), round(box.y0, 2),
                          round(box.x1, 2), round(box.y1, 2)),
                    origin=(round(origin.x, 2), round(origin.y, 2)),
                    size=round(float(span.get("size", 0.0)), 2),
                    color=_color_hex(int(span.get("color", 0))),
                    font=str(span.get("font", "")),
                    bold=bool(flags & 16),
                    italic=bool(flags & 2),
                ))
    return spans
