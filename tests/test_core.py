"""Testy rdzenia numerowania - uruchamiane bez pytest: python tests/test_core.py"""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from numerator import (  # noqa: E402
    AssembleError,
    EditorError,
    EditorSession,
    NumberOptions,
    NumberingError,
    OptionsError,
    PathError,
    SpliceOperation,
    SplitError,
    SplitOptions,
    RemoveError,
    RemoveOptions,
    RotateError,
    RotateOptions,
    build_plan,
    number_pdf,
    parse_hex_color,
    remove_pages,
    rotate_pages,
    render_label_sample,
    render_preview,
    splice_pdfs,
    split_pdf,
    to_alpha,
    to_roman,
)
from numerator.batch import number_folder  # noqa: E402


def make_pdf(path: Path, pages: int = 3, width: float = 300, height: float = 200,
             rotation: int = 0) -> Path:
    doc = pymupdf.open()
    for index in range(pages):
        page = doc.new_page(width=width, height=height)
        page.insert_text((20, 30), "Strona testowa", fontsize=10)
        if rotation:
            page.set_rotation(rotation)
    doc.save(path)
    doc.close()
    return path


def snapshot(path: Path) -> list[bytes]:
    """Piksele stron przed numerowaniem (do wykrycia wyłącznie dodanych znaków)."""
    shots = []
    with pymupdf.open(path) as doc:
        for page in doc:
            shots.append(bytes(page.get_pixmap(dpi=72).samples))
    return shots


def added_ink(page: pymupdf.Page, reference: bytes | None):
    """Bbox pikseli ciemniejszych niż tło, których nie było przed numerowaniem."""
    pix = page.get_pixmap(dpi=72)
    width, height, channels = pix.width, pix.height, pix.n
    samples, stride = pix.samples, pix.stride
    min_x = min_y = 10**9
    max_x = max_y = -1
    for y in range(height):
        for x in range(width):
            offset = y * stride + x * channels
            if min(samples[offset:offset + 3]) >= 200:
                continue
            if reference is not None and min(reference[offset:offset + 3]) < 200:
                continue
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)
    return min_x, min_y, max_x, max_y


def _count_pixels(page: pymupdf.Page, predicate, dpi: int = 72) -> int:
    """Liczy piksele strony spełniające warunek koloru (RGB 0-255)."""
    pix = page.get_pixmap(dpi=dpi)
    width, height, channels = pix.width, pix.height, pix.n
    samples, stride = pix.samples, pix.stride
    count = 0
    for y in range(height):
        for x in range(width):
            offset = y * stride + x * channels
            if predicate(samples[offset], samples[offset + 1], samples[offset + 2]):
                count += 1
    return count


def _region_bytes(page: pymupdf.Page, rect: tuple[float, float, float, float],
                  dpi: int = 72) -> bytes:
    """Piksele wycinka strony (do porównania „przed/po" bez obszaru numeru)."""
    pix = page.get_pixmap(dpi=dpi, clip=pymupdf.Rect(*rect))
    return bytes(pix.samples)


def _png_count(data: bytes, predicate) -> int:
    """Liczy piksele w obrazie PNG spełniające warunek koloru."""
    doc = pymupdf.open("png", data)
    try:
        pix = doc[0].get_pixmap()
        samples, stride, channels = pix.samples, pix.stride, pix.n
        count = 0
        for y in range(pix.height):
            for x in range(pix.width):
                offset = y * stride + x * channels
                if predicate(samples[offset], samples[offset + 1], samples[offset + 2]):
                    count += 1
        return count
    finally:
        doc.close()


def labels_in_band(page: pymupdf.Page, low: float = 0.65, high: float = 1.0) -> str:
    """Tekst linii leżących w dolnej (albo wskazanej) części strony."""
    height = page.rect.height
    found = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            y = (line["bbox"][1] + line["bbox"][3]) / 2
            if height * low <= y <= height * high:
                text = "".join(span["text"] for span in line["spans"]).strip()
                if text:
                    found.append(text)
    return " | ".join(found)


failures = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global failures
    if condition:
        print(f"  OK   {name}")
    else:
        failures += 1
        print(f"  FAIL {name} {detail}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pdfnum-test-") as raw_tmp:
        tmp = Path(raw_tmp)

        print("[1] domyślne numerowanie 3 stron")
        src = make_pdf(tmp / "prosty.pdf")
        before = snapshot(src)
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        result = number_pdf(src)
        check("nazwa wyniku", result.output_path.name == "prosty_numerowany.pdf",
              result.output_path.name)
        check("oryginał nietknięty", hashlib.sha256(src.read_bytes()).hexdigest() == digest)
        with pymupdf.open(result.output_path) as doc:
            check("liczba stron", doc.page_count == 3, str(doc.page_count))
            for index, page in enumerate(doc):
                bbox = added_ink(page, before[index])
                width, height = page.rect.width, page.rect.height
                center_x = (bbox[0] + bbox[2]) / 2
                check(f"strona {index + 1}: numer na dole", bbox[1] > height / 2,
                      f"bbox={bbox}")
                check(f"strona {index + 1}: wyśrodkowany", abs(center_x - width / 2) <= 3,
                      f"center={center_x:.1f} vs {width / 2:.1f}")
                check(f"strona {index + 1}: margines dolny",
                      abs(height - bbox[3] - 28) <= 3, f"dystans={height - bbox[3]}")
                check(f"strona {index + 1}: właściwy numer",
                      labels_in_band(page) == str(index + 1), labels_in_band(page))

        print("[2] pominięcie pierwszej strony i start od 5")
        result = number_pdf(src, NumberOptions(skip_first=1, start_at=5, template="{n} / {total}"))
        with pymupdf.open(result.output_path) as doc:
            check("strona 1 bez numeru", labels_in_band(doc[0]) == "", labels_in_band(doc[0]))
            check("numeracja 5-6",
                  [labels_in_band(p) for p in doc] == ["", "5 / 6", "6 / 6"],
                  str([labels_in_band(p) for p in doc]))
        check("wynik: pierwszy numer", result.first_number == 5)
        check("wynik: ostatni numer", result.last_number == 6)
        check("wynik: numerowanych stron", result.pages_numbered == 2)

        print("[3] strony obrócone 90/180/270")
        for rotation in (90, 180, 270):
            rot_src = make_pdf(tmp / f"obrot-{rotation}.pdf", pages=1, rotation=rotation)
            rot_before = snapshot(rot_src)
            rot_result = number_pdf(
                rot_src,
                NumberOptions(margin=20, font_size=12, template="{n} / {total}"),
            )
            with pymupdf.open(rot_result.output_path) as doc:
                page = doc[0]
                bbox = added_ink(page, rot_before[0])
                width, height = page.rect.width, page.rect.height
                check(f"rot {rotation}: numer w kadrze",
                      0 <= bbox[0] and bbox[2] < width and bbox[3] < height,
                      f"bbox={bbox} page=({width},{height})")
                check(f"rot {rotation}: na dole", bbox[3] > height * 0.6, f"bbox={bbox}")
                check(f"rot {rotation}: poziomy", (bbox[2] - bbox[0]) > (bbox[3] - bbox[1]),
                      f"bbox={bbox}")

        print("[4] polskie znaki w szablonie")
        result = number_pdf(src, NumberOptions(template="Strona {n} z {total} — żąćęłńóśź"))
        with pymupdf.open(result.output_path) as doc:
            text = doc[0].get_text()
            check("diakrytyki zachowane", "Strona 1 z 3 — żąćęłńóśź" in text, repr(text))
        check("font nie awaryjny", result.font_fallback is False)

        print("[5] kolizja nazw")
        fresh = make_pdf(tmp / "kolizja.pdf", pages=1)
        check("pierwsza kopia", number_pdf(fresh).output_path.name == "kolizja_numerowany.pdf")
        check("druga kopia", number_pdf(fresh).output_path.name == "kolizja_numerowany_2.pdf")
        check("trzecia kopia", number_pdf(fresh).output_path.name == "kolizja_numerowany_3.pdf")

        print("[6] błędy")
        try:
            number_pdf(src, NumberOptions(skip_first=10))
            check("pominięcie większe niż strony", False, "brak wyjątku")
        except NumberingError:
            check("pominięcie większe niż strony", True)
        nie_pdf = tmp / "notatka.txt"
        nie_pdf.write_text("to nie jest pdf")
        try:
            number_pdf(nie_pdf)
            check("odrzucenie nie-PDF", False, "brak wyjątku")
        except PathError:
            check("odrzucenie nie-PDF", True)

        print("[7] mała strona - zmniejszenie czcionki")
        tiny = make_pdf(tmp / "maly.pdf", pages=1, width=90, height=50)
        result = number_pdf(tiny, NumberOptions(font_size=40, template="Strona {n} z {total}"))
        check("oznaczono zmniejszenie", result.font_shrunk is True)
        with pymupdf.open(result.output_path) as doc:
            page = doc[0]
            rects = page.search_for("Strona")
            check("tekst mieści się na stronie",
                  bool(rects) and rects[0].x1 <= page.rect.width + 0.5, str(rects))

        print("[8] nazwa docelowa")
        target = tmp / "wynik" / "moj.pdf"
        target.parent.mkdir()
        check("zapis do wskazanego pliku",
              number_pdf(src, NumberOptions(), destination=target).output_path == target)
        try:
            number_pdf(src, NumberOptions(), destination=src)
            check("blokada nadpisania źródła", False, "brak wyjątku")
        except PathError:
            check("blokada nadpisania źródła", True)

        print("[9] zakresy stron")
        four = make_pdf(tmp / "zakresy.pdf", pages=4)
        result = number_pdf(four, NumberOptions(pages="2-3", start_at=10))
        with pymupdf.open(result.output_path) as doc:
            labels = [labels_in_band(p) for p in doc]
            check("numer tylko na 2 i 3", labels == ["", "10", "11", ""], str(labels))
        check("numerowanych stron", result.pages_numbered == 2, str(result.pages_numbered))
        check("ostatni numer", result.last_number == 11, str(result.last_number))

        result = number_pdf(four, NumberOptions(pages="3-", start_at=1))
        with pymupdf.open(result.output_path) as doc:
            check("zakres otwarty 3-", [labels_in_band(p) for p in doc] == ["", "", "1", "2"],
                  str([labels_in_band(p) for p in doc]))

        result = number_pdf(four, NumberOptions(pages="2-3", skip_first=2))
        with pymupdf.open(result.output_path) as doc:
            check("zakres + pominięcie", [labels_in_band(p) for p in doc] == ["", "", "1", ""],
                  str([labels_in_band(p) for p in doc]))

        for bad in ("0-3", "5-2", "abc", "1-x"):
            try:
                NumberOptions(pages=bad)
                check(f"odrzucenie zakresu {bad!r}", False, "brak wyjątku")
            except OptionsError:
                check(f"odrzucenie zakresu {bad!r}", True)

        try:
            number_pdf(four, NumberOptions(pages="10-12"))
            check("pusty wybór stron", False, "brak wyjątku")
        except NumberingError:
            check("pusty wybór stron", True)

        print("[10] kolor, krycie i tło")
        dark = pymupdf.open()
        dark_page = dark.new_page(width=200, height=100)
        dark_page.draw_rect(dark_page.rect, fill=(0.1, 0.1, 0.1), color=None)
        dark.save(tmp / "ciemna.pdf")
        dark.close()

        result = number_pdf(tmp / "ciemna.pdf", NumberOptions(color=(1, 0, 0), font_size=16, margin=10))
        with pymupdf.open(result.output_path) as doc:
            red = _count_pixels(doc[0], lambda r, g, b: r > 140 and g < 110 and b < 110)
            check("czerwony numer widoczny", red > 10, f"czerwonych pikseli: {red}")

        result = number_pdf(tmp / "ciemna.pdf", NumberOptions(background=True, font_size=16,
                                                              margin=10, template="{n}"))
        with pymupdf.open(result.output_path) as doc:
            white = _count_pixels(doc[0], lambda r, g, b: r > 240 and g > 240 and b > 240)
            check("białe tło pod numerem", white > 200, f"białych pikseli: {white}")

        result = number_pdf(tmp / "ciemna.pdf", NumberOptions(background=False, font_size=16,
                                                              margin=10, template="{n}"))
        with pymupdf.open(result.output_path) as doc:
            white = _count_pixels(doc[0], lambda r, g, b: r > 240 and g > 240 and b > 240)
            check("bez tła brak białego prostokąta", white < 20, f"białych pikseli: {white}")

        result = number_pdf(tmp / "ciemna.pdf", NumberOptions(opacity=0.25, color=(1, 1, 1),
                                                              font_size=16, margin=10))
        with pymupdf.open(result.output_path) as doc:
            faint = _count_pixels(doc[0], lambda r, g, b: 60 < r < 150 and abs(r - g) < 12)
            check("krycie 25% daje szary numer", faint > 10, f"pikseli: {faint}")

        print("[11] podgląd")
        preview = render_preview(four, NumberOptions(pages="2-3", start_at=7), max_width=200)
        check("PNG", preview.data[:8] == b"\x89PNG\r\n\x1a\n", repr(preview.data[:8]))
        check("pierwsza numerowana strona", preview.page_number == 2, str(preview.page_number))
        check("strona jest numerowana", preview.is_numbered is True)
        check("liczba stron dokumentu", preview.page_count == 4, str(preview.page_count))
        check("liczba numerowanych", preview.numbered_pages == 2, str(preview.numbered_pages))
        preview2 = render_preview(four, NumberOptions(pages="2-3"), page_number=1)
        check("pominięta strona bez numeru", preview2.is_numbered is False)
        preview3 = render_preview(four, NumberOptions(), page_number=4)
        check("wskazana strona", preview3.page_number == 4, str(preview3.page_number))
        check("szerokość obrazu ograniczona", len(preview.data) > 100)

        styled_preview = render_preview(
            four, NumberOptions(template="Strona {n} z {total}", appendix_from=3), page_number=3
        )
        check("etykieta podgladu z dodatkiem", styled_preview.label == "Strona i z ii",
              repr(styled_preview.label))
        skipped_preview = render_preview(four, NumberOptions(skip_first=2), page_number=1)
        check("brak etykiety na pominiętej stronie", skipped_preview.label is None,
              repr(skipped_preview.label))

        try:
            render_preview(four, NumberOptions(), page_number=99)
            check("nieistniejąca strona podglądu", False, "brak wyjątku")
        except NumberingError:
            check("nieistniejąca strona podglądu", True)

        print("[12] kolory w zapisie hex")
        check("hex 6 znaków", parse_hex_color("#c0392b")[0] > 0.7, str(parse_hex_color("#c0392b")))
        check("hex skrócony", parse_hex_color("f00") == (1.0, 0.0, 0.0), str(parse_hex_color("f00")))
        check("hex bez kratki", parse_hex_color("000000") == (0.0, 0.0, 0.0))
        try:
            parse_hex_color("czerwony")
            check("odrzucenie złego koloru", False, "brak wyjątku")
        except OptionsError:
            check("odrzucenie złego koloru", True)

        print("[13] cyfry rzymskie i dodatek")
        check("rzymskie małe", to_roman(4) == "iv" and to_roman(1994) == "mcmxciv", to_roman(1994))
        check("litery", to_alpha(1) == "a" and to_alpha(27) == "aa", to_alpha(27))

        plan = build_plan(4, NumberOptions(appendix_from=3, appendix_style="roman"))
        check("dodatek od strony 3",
              list(plan.labels.items()) == [(0, "1"), (1, "2"), (2, "i"), (3, "ii")],
              str(plan.labels))
        check("licznik dodatku", plan.appendix_count == 2, str(plan.appendix_count))

        result = number_pdf(four, NumberOptions(appendix_from=3, appendix_style="ROMAN"))
        with pymupdf.open(result.output_path) as doc:
            check("rzymskie w PDF", [labels_in_band(p) for p in doc] == ["1", "2", "I", "II"],
                  str([labels_in_band(p) for p in doc]))
        check("wynik: stron dodatku", result.appendix_pages == 2, str(result.appendix_pages))

        result = number_pdf(four, NumberOptions(style="roman", start_at=5))
        with pymupdf.open(result.output_path) as doc:
            check("rzymska numeracja całości",
                  [labels_in_band(p) for p in doc] == ["v", "vi", "vii", "viii"],
                  str([labels_in_band(p) for p in doc]))

        result = number_pdf(four, NumberOptions(template="{n} / {total}", appendix_from=3,
                                                appendix_style="alpha"))
        with pymupdf.open(result.output_path) as doc:
            check("szablon z dodatkiem literowym",
                  [labels_in_band(p) for p in doc] == ["1 / 2", "2 / 2", "a / b", "b / b"],
                  str([labels_in_band(p) for p in doc]))

        print("[14] maskowanie starej numeracji")
        old = pymupdf.open()
        old_page = old.new_page(width=300, height=200)
        old_page.insert_text((135, 175), "999", fontsize=12, color=(0, 0, 1))
        old.save(tmp / "stary-numer.pdf")
        old.close()

        with pymupdf.open(tmp / "stary-numer.pdf") as doc:
            blue_before = _count_pixels(doc[0], lambda r, g, b: b > 150 and r < 120 and g < 120)
        check("stary numer widoczny", blue_before > 5, f"niebieskich: {blue_before}")

        result = number_pdf(tmp / "stary-numer.pdf", NumberOptions(
            mask_existing=True, mask_width=60, mask_height=22, margin=20, font_size=12))
        with pymupdf.open(result.output_path) as doc:
            blue_after = _count_pixels(doc[0], lambda r, g, b: b > 150 and r < 120 and g < 120)
        check("stary numer zamalowany", blue_after == 0, f"niebieskich: {blue_after}")

        result = number_pdf(tmp / "stary-numer.pdf", NumberOptions(
            mask_existing=False, margin=20, font_size=12))
        with pymupdf.open(result.output_path) as doc:
            blue_keep = _count_pixels(doc[0], lambda r, g, b: b > 150 and r < 120 and g < 120)
        check("bez maski numer zostaje", blue_keep > 5, f"niebieskich: {blue_keep}")

        print("[15] numeracja naprzemienna")
        mirror_src = make_pdf(tmp / "lustro.pdf", pages=4, width=300, height=200)
        mirror_before = snapshot(mirror_src)
        result = number_pdf(mirror_src, NumberOptions(position="bottom-right", mirror=True, margin=20))
        with pymupdf.open(result.output_path) as doc:
            for index, page in enumerate(doc):
                bbox = added_ink(page, mirror_before[index])
                center = (bbox[0] + bbox[2]) / 2
                right = center > page.rect.width * 0.6
                left = center < page.rect.width * 0.4
                if index % 2 == 0:
                    check(f"strona {index + 1} (nieparzysta): prawa strona", right,
                          f"center={center:.1f}")
                else:
                    check(f"strona {index + 1} (parzysta): lewa strona", left,
                          f"center={center:.1f}")

        result = number_pdf(mirror_src, NumberOptions(position="bottom-center", mirror=True, margin=20))
        with pymupdf.open(result.output_path) as doc:
            centers = []
            for index, page in enumerate(doc):
                bbox = added_ink(page, mirror_before[index])
                centers.append((bbox[0] + bbox[2]) / 2)
            ok_center = all(abs(value - 150) <= 6 for value in centers)
        check("lustro nie rusza numeru wyśrodkowanego", ok_center, str(centers))

        print("[16] integralność czcionek oryginału")
        dejavu = Path("numerator") / "fonts" / "DejaVuSans.ttf"
        rich = pymupdf.open()
        rich_page = rich.new_page(width=400, height=300)
        rich_page.insert_text((40, 60), "Zażółć gęślą jaźń", fontsize=14,
                              fontname="DJ", fontfile=str(dejavu))
        rich_page.insert_text((40, 100), "Original text ABC 123", fontsize=12)
        rich.save(tmp / "bogaty.pdf")
        rich.close()

        with pymupdf.open(tmp / "bogaty.pdf") as doc:
            fonts_before = [entry[3] for entry in doc[0].get_fonts()]
            text_before = doc[0].get_text()
            pixels_before = _region_bytes(doc[0], (0, 0, 400, 200))
        check("oryginał ma osadzoną czcionkę", len(fonts_before) >= 2, str(fonts_before))

        result = number_pdf(tmp / "bogaty.pdf", NumberOptions(template="{n}"))
        with pymupdf.open(result.output_path) as doc:
            fonts_after = [entry[3] for entry in doc[0].get_fonts()]
            text_after = doc[0].get_text()
            pixels_after = _region_bytes(doc[0], (0, 0, 400, 200))
        check("czcionki oryginału bez zmian", fonts_after == fonts_before,
              f"{fonts_before} -> {fonts_after}")
        check("tekst oryginału bez zmian", text_after.startswith(text_before.strip()),
              repr(text_after[:80]))
        check("piksele oryginału bez zmian", pixels_before == pixels_after)

        result = number_pdf(tmp / "bogaty.pdf", NumberOptions(
            template="Strona {n} z {total} — żąćęłńóśź"))
        with pymupdf.open(result.output_path) as doc:
            text_pl = doc[0].get_text()
            fonts_pl = [entry[3] for entry in doc[0].get_fonts()]
        check("polski szablon zapisany", "Strona 1 z 1 — żąćęłńóśź" in text_pl, repr(text_pl[-60:]))
        check("czcionka Unicode tylko gdy potrzebna",
              any("DejaVu" in name for name in fonts_pl), str(fonts_pl))

        print("[17] probka napisu pod podglądem")
        sample = render_label_sample(
            four,
            NumberOptions(template="Strona {n} z {total}", appendix_from=3),
            page_number=3,
        )
        check("probka to PNG", sample.data[:8] == b"\x89PNG\r\n\x1a\n", repr(sample.data[:8]))
        check("etykieta probki", sample.label == "Strona i z ii", repr(sample.label))
        check("probka jest lekka", len(sample.data) < 80_000, str(len(sample.data)))
        check("probka ma ciemny tekst", _png_count(sample.data, lambda r, g, b: r < 60) > 50,
              "brak ciemnych pikseli")
        white_sample = render_label_sample(
            four, NumberOptions(color=(1.0, 1.0, 1.0), font_size=14), page_number=1
        )
        check("jasny napis na ciemnym tle",
              _png_count(white_sample.data,
                         lambda r, g, b: r > 200 and g > 200 and b > 200) > 20,
              "brak jasnych pikseli")

        try:
            render_label_sample(four, NumberOptions(skip_first=2), page_number=1)
            check("probka dla pominiętej strony", False, "brak wyjątku")
        except NumberingError:
            check("probka dla pominiętej strony", True)

        print("[18] numerowanie folderu: zdarzenia i odporność")
        batch_folder = tmp / "batch-events"
        batch_folder.mkdir()
        make_pdf(batch_folder / "a.pdf", pages=1)
        make_pdf(batch_folder / "b.pdf", pages=1)
        (batch_folder / "zly.pdf").write_bytes(b"%PDF-1.4\nzepsuty")
        events: list[dict] = []
        summary = number_folder(batch_folder, NumberOptions(), on_event=events.append)
        check("trzy pliki znalezione", summary.found == 3, str(summary.found))
        check("dwa ponumerowane", len(summary.done) == 2, str(summary.done))
        check("jeden błąd", len(summary.failed) == 1, str(summary.failed))
        check("błąd nie zatrzymuje pętli",
              sum(1 for event in events if event["type"] in ("ok", "error")) == 3,
              str(events))
        check("kolejność zdarzeń",
              [event["index"] for event in events if event["type"] == "start"] == [1, 2, 3],
              str([event["index"] for event in events if event["type"] == "start"]))
        check("zdarzenia niosą nazwę pliku",
              all(event.get("name") for event in events), str(events))

        print("[19] wstawianie i zastępowanie stron")

        def labeled(path: Path, labels: list[str]) -> Path:
            doc = pymupdf.open()
            for text in labels:
                page = doc.new_page(width=300, height=200)
                page.insert_text((20, 40), text, fontsize=12)
            doc.save(path)
            doc.close()
            return path

        main_doc = labeled(tmp / "glowny.pdf", ["A1", "A2", "A3", "A4"])
        extra = labeled(tmp / "dodatek.pdf", ["B1", "B2"])
        third = labeled(tmp / "trzeci.pdf", ["C1"])
        main_digest = hashlib.sha256(main_doc.read_bytes()).hexdigest()

        result = splice_pdfs(main_doc, [SpliceOperation(extra, after_page=2)])
        with pymupdf.open(result.output_path) as doc:
            texts = [doc[i].get_text().strip().splitlines()[0] for i in range(doc.page_count)]
            numbers = [labels_in_band(doc[i]) for i in range(doc.page_count)]
        check("wstawienie: liczba stron", result.page_count_after == 6, str(result.page_count_after))
        check("wstawienie: kolejność stron",
              texts == ["A1", "A2", "B1", "B2", "A3", "A4"], str(texts))
        check("wstawienie: numeracja ciągła", numbers == ["1", "2", "3", "4", "5", "6"],
              str(numbers))
        check("oryginał nietknięty",
              hashlib.sha256(main_doc.read_bytes()).hexdigest() == main_digest)

        result = splice_pdfs(main_doc, [SpliceOperation(extra, after_page=0)])
        with pymupdf.open(result.output_path) as doc:
            texts = [doc[i].get_text().strip().splitlines()[0] for i in range(doc.page_count)]
        check("wstawienie na początku", texts[:2] == ["B1", "B2"], str(texts))

        result = splice_pdfs(main_doc, [SpliceOperation(extra, after_page=4)])
        with pymupdf.open(result.output_path) as doc:
            texts = [doc[i].get_text().strip().splitlines()[0] for i in range(doc.page_count)]
        check("wstawienie na końcu", texts[-2:] == ["B1", "B2"], str(texts))

        result = splice_pdfs(main_doc, [
            SpliceOperation(extra, after_page=1),
            SpliceOperation(third, after_page=1),
        ])
        with pymupdf.open(result.output_path) as doc:
            texts = [doc[i].get_text().strip().splitlines()[0] for i in range(doc.page_count)]
        check("kilka plików w kolejności",
              texts == ["A1", "B1", "B2", "C1", "A2", "A3", "A4"], str(texts))

        result = splice_pdfs(main_doc, [
            SpliceOperation(extra, mode="replace", replace_from=2, replace_to=3)
        ])
        with pymupdf.open(result.output_path) as doc:
            texts = [doc[i].get_text().strip().splitlines()[0] for i in range(doc.page_count)]
        check("zastąpienie: liczba stron", result.page_count_after == 4,
              str(result.page_count_after))
        check("zastąpienie: usunięte strony", result.replaced_pages == 2,
              str(result.replaced_pages))
        check("zastąpienie: zawartość",
              texts == ["A1", "B1", "B2", "A4"], str(texts))

        result = splice_pdfs(main_doc, [
            SpliceOperation(extra, mode="replace", replace_from=2, replace_to=3),
            SpliceOperation(third, after_page=4),
        ])
        with pymupdf.open(result.output_path) as doc:
            texts = [doc[i].get_text().strip().splitlines()[0] for i in range(doc.page_count)]
        check("mieszane operacje per plik",
              texts == ["A1", "B1", "B2", "A4", "C1"], str(texts))

        result = splice_pdfs(main_doc, [SpliceOperation(extra, after_page=2)], number=False)
        check("bez numeracji: nazwa", result.output_path.name == "glowny_zlozony.pdf",
              result.output_path.name)
        check("bez numeracji: brak wyniku numerowania", result.numbered is None)
        with pymupdf.open(result.output_path) as doc:
            texts = [doc[i].get_text().strip().splitlines()[0] for i in range(doc.page_count)]
            numbers = [labels_in_band(doc[i]) for i in range(doc.page_count)]
        check("bez numeracji: kolejność",
              texts == ["A1", "A2", "B1", "B2", "A3", "A4"], str(texts))
        check("bez numeracji: brak numerów", numbers == [""] * 6, str(numbers))

        for name, operations in (
            ("wstawienie poza dokumentem", [SpliceOperation(extra, after_page=9)]),
            ("zakres poza dokumentem", [SpliceOperation(extra, mode="replace",
                                                        replace_from=3, replace_to=9)]),
            ("nakładające się zakresy", [
                SpliceOperation(extra, mode="replace", replace_from=1, replace_to=3),
                SpliceOperation(third, mode="replace", replace_from=2, replace_to=4),
            ]),
            ("wstawka w zastępowanym zakresie", [
                SpliceOperation(extra, mode="replace", replace_from=2, replace_to=3),
                SpliceOperation(third, after_page=1),
            ]),
        ):
            try:
                splice_pdfs(main_doc, operations)
                check(name, False, "brak wyjątku")
            except AssembleError:
                check(name, True)

        try:
            splice_pdfs(main_doc, [])
            check("brak plików do wstawienia", False, "brak wyjątku")
        except AssembleError:
            check("brak plików do wstawienia", True)

        print("[20] dzielenie PDF")
        after_src = labeled(tmp / "after.pdf", ["P1", "P2", "P3", "P4", "P5", "P6"])
        pages_src = labeled(tmp / "pages.pdf", ["P1", "P2", "P3", "P4", "P5", "P6"])
        chunk_src = labeled(tmp / "chunk.pdf", ["P1", "P2", "P3", "P4", "P5", "P6"])
        ranges_src = labeled(tmp / "ranges.pdf", ["P1", "P2", "P3", "P4", "P5", "P6"])
        split_digest = hashlib.sha256(after_src.read_bytes()).hexdigest()

        after_result = split_pdf(after_src, SplitOptions(cuts="2,4"))
        check("after: liczba plików", len(after_result.parts) == 3,
              str(len(after_result.parts)))
        check("after: zakresy",
              [(part.from_page, part.to_page) for part in after_result.parts] ==
              [(1, 2), (3, 4), (5, 6)],
              str([(part.from_page, part.to_page) for part in after_result.parts]))
        check("after: nazwy plików",
              [part.path.name for part in after_result.parts] ==
              ["1-2_after.pdf", "3-4_after.pdf", "5-6_after.pdf"],
              str([part.path.name for part in after_result.parts]))
        with pymupdf.open(after_result.parts[1].path) as doc:
            texts = [doc[i].get_text().strip() for i in range(doc.page_count)]
            check("after: zawartość", "P3" in texts[0] and "P4" in texts[1], str(texts))
        check("oryginał nietknięty",
              hashlib.sha256(after_src.read_bytes()).hexdigest() == split_digest)

        single_cut = split_pdf(labeled(tmp / "cut.pdf", ["1", "2", "3", "4", "5", "6"]),
                               SplitOptions(cuts="5"))
        check("after: jedno cięcie",
              [(part.from_page, part.to_page) for part in single_cut.parts] == [(1, 5), (6, 6)],
              str([(part.from_page, part.to_page) for part in single_cut.parts]))

        pages_result = split_pdf(pages_src, SplitOptions(mode="pages"))
        check("pages: liczba plików", len(pages_result.parts) == 6,
              str(len(pages_result.parts)))
        check("pages: nazwy plików",
              [part.path.name for part in pages_result.parts] ==
              [f"{index}_pages.pdf" for index in range(1, 7)],
              str([part.path.name for part in pages_result.parts]))
        with pymupdf.open(pages_result.parts[2].path) as doc:
            check("pages: zawartość", doc.page_count == 1 and "P3" in doc[0].get_text())

        chunk_result = split_pdf(chunk_src, SplitOptions(mode="chunk", chunk_size=2))
        check("chunk: liczba plików", len(chunk_result.parts) == 3, str(len(chunk_result.parts)))
        check("chunk: nazwy plików",
              [part.path.name for part in chunk_result.parts] ==
              ["1-2_chunk.pdf", "3-4_chunk.pdf", "5-6_chunk.pdf"],
              str([part.path.name for part in chunk_result.parts]))
        with pymupdf.open(chunk_result.parts[1].path) as doc:
            texts = [doc[i].get_text().strip() for i in range(doc.page_count)]
            check("chunk: zawartość", "P3" in texts[0] and "P4" in texts[1], str(texts))

        big_chunk = split_pdf(labeled(tmp / "big.pdf", ["1", "2", "3"]),
                              SplitOptions(mode="chunk", chunk_size=10))
        check("chunk większy niż dokument", len(big_chunk.parts) == 1 and
              big_chunk.parts[0].to_page == 3, str(big_chunk.parts))

        ranges_result = split_pdf(ranges_src, SplitOptions(mode="ranges", ranges="1-2,3-4,5-6"))
        check("ranges: liczba plików", len(ranges_result.parts) == 3,
              str(len(ranges_result.parts)))
        open_range = split_pdf(labeled(tmp / "open.pdf", ["1", "2", "3", "4", "5", "6"]),
                               SplitOptions(mode="ranges", ranges="1-4,5-"))
        check("ranges: otwarty koniec",
              [(part.from_page, part.to_page) for part in open_range.parts] == [(1, 4), (5, 6)],
              str([(part.from_page, part.to_page) for part in open_range.parts]))

        second_pages = split_pdf(pages_src, SplitOptions(mode="pages"))
        check("kolizja nazw", second_pages.parts[0].path.name == "1_pages (2).pdf",
              second_pages.parts[0].path.name)

        out_dir = tmp / "podzielone"
        out_dir.mkdir()
        custom = split_pdf(after_src, SplitOptions(cuts="3"), destination=out_dir)
        check("katalog docelowy", custom.directory == out_dir and
              all(part.path.parent == out_dir for part in custom.parts),
              str([str(part.path) for part in custom.parts]))
        check("katalog docelowy: nazwy",
              [part.path.name for part in custom.parts] ==
              ["1-3_after.pdf", "4-6_after.pdf"],
              str([part.path.name for part in custom.parts]))

        for label, options in (
            ("puste cięcia", SplitOptions(cuts="")),
            ("cięcie równe liczbie stron", SplitOptions(cuts="6")),
            ("cięcie zerowe", SplitOptions(cuts="0")),
            ("błędne cięcie", SplitOptions(cuts="abc")),
            ("puste zakresy", SplitOptions(mode="ranges", ranges="")),
            ("zakres poza dokumentem", SplitOptions(mode="ranges", ranges="5-9")),
            ("błędny zapis zakresu", SplitOptions(mode="ranges", ranges="abc")),
        ):
            try:
                split_pdf(after_src, options)
                check(label, False, "brak wyjątku")
            except SplitError:
                check(label, True)

        print("[21] usuwanie stron")
        remove_src = labeled(tmp / "usun.pdf", ["P1", "P2", "P3", "P4", "P5", "P6"])
        remove_digest = hashlib.sha256(remove_src.read_bytes()).hexdigest()

        selected = remove_pages(remove_src, RemoveOptions(pages="2,4-5"))
        check("selected: pozostało", selected.page_count_after == 3,
              str(selected.page_count_after))
        check("selected: usunięte strony", selected.removed_pages == [2, 4, 5],
              str(selected.removed_pages))
        check("selected: nazwa", selected.output_path.name == "usun_bez-stron.pdf",
              selected.output_path.name)
        with pymupdf.open(selected.output_path) as doc:
            texts = [page.get_text().strip() for page in doc]
        check("selected: zawartość", texts == ["P1", "P3", "P6"], str(texts))
        check("oryginał nietknięty",
              hashlib.sha256(remove_src.read_bytes()).hexdigest() == remove_digest)

        every_src = labeled(tmp / "every.pdf", ["P1", "P2", "P3", "P4", "P5", "P6"])
        every_result = remove_pages(every_src, RemoveOptions(mode="every", every=2))
        check("every 2: usunięte", every_result.removed_pages == [2, 4, 6],
              str(every_result.removed_pages))
        with pymupdf.open(every_result.output_path) as doc:
            texts = [page.get_text().strip() for page in doc]
        check("every 2: zawartość", texts == ["P1", "P3", "P5"], str(texts))

        seven = labeled(tmp / "seven.pdf", ["1", "2", "3", "4", "5", "6", "7"])
        every_three = remove_pages(seven, RemoveOptions(mode="every", every=3))
        check("every 3: usunięte", every_three.removed_pages == [3, 6],
              str(every_three.removed_pages))

        numbered = remove_pages(
            labeled(tmp / "num.pdf", ["P1", "P2", "P3", "P4"]),
            RemoveOptions(pages="1"),
            number=True,
            number_options=NumberOptions(template="{n}"),
        )
        check("usuwanie z numeracją: nazwa",
              numbered.output_path.name == "num_numerowany.pdf",
              numbered.output_path.name)
        with pymupdf.open(numbered.output_path) as doc:
            labels = [labels_in_band(page) for page in doc]
            texts = [page.get_text().strip().splitlines()[0] for page in doc]
        check("usuwanie z numeracją: numery", labels == ["1", "2", "3"], str(labels))
        check("usuwanie z numeracją: zawartość", texts == ["P2", "P3", "P4"], str(texts))

        for label, options in (
            ("brak stron do usunięcia", RemoveOptions(pages="")),
            ("wszystkie strony", RemoveOptions(pages="1-6")),
            ("zakres poza dokumentem", RemoveOptions(pages="7")),
            ("co 10 stron w dokumencie 6-stronicowym", RemoveOptions(mode="every", every=10)),
        ):
            try:
                remove_pages(remove_src, options)
                check(label, False, "brak wyjątku")
            except RemoveError:
                check(label, True)

        try:
            RemoveOptions(mode="every", every=1)
            check("co 1 stronę odrzucone", False, "brak wyjątku")
        except RemoveError:
            check("co 1 stronę odrzucone", True)

        print("[22] edytor PDF")
        editor_src = tmp / "faktura.pdf"
        editor_doc = pymupdf.open()
        first = editor_doc.new_page(width=420, height=300)
        first.insert_text((60, 80), "Faktura nr 123/2026", fontsize=16)
        first.insert_text((60, 120), "Nabywca: Jan Kowalski", fontsize=12)
        first.draw_line((55, 128), (365, 128), color=(0.65, 0.65, 0.65), width=0.8)
        second = editor_doc.new_page(width=420, height=300)
        second.insert_text((60, 80), "Strona druga", fontsize=16)
        editor_doc.save(editor_src)
        editor_doc.close()
        editor_digest = hashlib.sha256(editor_src.read_bytes()).hexdigest()

        editor = EditorSession(editor_src)
        editor_page = editor.render_page(1)
        check("edytor: liczba stron", editor.page_count == 2, str(editor.page_count))
        check("edytor: PNG", editor_page.image[:8] == "iVBORw0K", editor_page.image[:12])
        check("edytor: wymiary", editor_page.width == 420 and editor_page.height == 300,
              f"{editor_page.width}x{editor_page.height}")
        check("edytor: fragmenty", len(editor_page.spans) == 2,
              str([span.text for span in editor_page.spans]))
        invoice = editor_page.spans[0]
        check("edytor: tekst fragmentu", invoice.text == "Faktura nr 123/2026", invoice.text)
        check("edytor: rozmiar i kolor", invoice.size == 16 and invoice.color == "#000000",
              f"{invoice.size} {invoice.color}")
        check("edytor: czcionka", "Helvetica" in invoice.font, invoice.font)
        check("edytor: brak cofania na starcie", editor_page.can_undo is False)

        def render_texts(session: EditorSession, page_number: int = 1) -> list[str]:
            return [span.text for span in session.render_page(page_number).spans]

        editor.replace_text(
            1, rect=invoice.bbox, origin=invoice.origin, text="Faktura nr 999/2026",
            font_size=invoice.size, color=invoice.color, font=invoice.font,
        )
        after_replace = editor.render_page(1)
        texts = [span.text for span in after_replace.spans]
        check("edytor: stary tekst zniknął", "Faktura nr 123/2026" not in texts, str(texts))
        check("edytor: nowy tekst jest", "Faktura nr 999/2026" in texts, str(texts))
        check("edytor: cofanie dostępne", after_replace.can_undo is True)

        editor.add_text(1, x=80, y=210, text="Dopisane w edytorze", font_size=13)
        added = [span for span in editor.render_page(1).spans
                 if span.text == "Dopisane w edytorze"]
        check("edytor: dodany tekst", len(added) == 1, str(len(added)))
        if added:
            check("edytor: pozycja dodanego tekstu",
                  abs(added[0].bbox[0] - 80) < 1.5 and abs(added[0].bbox[1] - 210) < 1.5,
                  f"bbox={added[0].bbox}")
            check("edytor: rozmiar dodanego tekstu", added[0].size == 13, str(added[0].size))

        check("edytor: cofnięcie dodania", editor.undo() is True)
        check("edytor: dodany tekst po cofnięciu",
              "Dopisane w edytorze" not in render_texts(editor))
        check("edytor: cofnięcie podmiany", editor.undo() is True)
        check("edytor: oryginał po cofnięciu",
              "Faktura nr 123/2026" in render_texts(editor))
        check("edytor: brak kolejnych zmian do cofnięcia", editor.undo() is False)
        check("edytor: źródło nietknięte",
              hashlib.sha256(editor_src.read_bytes()).hexdigest() == editor_digest)

        editor.replace_text(
            1, rect=invoice.bbox, origin=invoice.origin, text="Faktura nr 999/2026",
            font_size=invoice.size, color=invoice.color, font=invoice.font,
        )
        editor.add_text(1, x=80, y=210, text="Dopisane w edytorze", font_size=13)
        editor_saved = editor.save()
        check("edytor: nazwa wyniku",
              editor_saved.output_path.name == "faktura_edytowany.pdf",
              editor_saved.output_path.name)
        check("edytor: liczba zmian", editor_saved.edits == 2, str(editor_saved.edits))
        with pymupdf.open(editor_saved.output_path) as saved:
            saved_text = saved[0].get_text()
            check("edytor: wynik ma 2 strony", saved.page_count == 2, str(saved.page_count))
            check("edytor: wynik bez starego tekstu",
                  "Faktura nr 123/2026" not in saved_text, repr(saved_text))
            check("edytor: wynik z nowym tekstem",
                  "Faktura nr 999/2026" in saved_text and
                  "Dopisane w edytorze" in saved_text, repr(saved_text))
            check("edytor: linia tabeli zachowana", len(saved[0].get_drawings()) >= 1,
                  str(len(saved[0].get_drawings())))

        editor.reset()
        reset_page = editor.render_page(1)
        reset_texts = [span.text for span in reset_page.spans]
        check("edytor: reset przywraca tekst",
              "Faktura nr 123/2026" in reset_texts and
              "Dopisane w edytorze" not in reset_texts, str(reset_texts))
        check("edytor: reset czyści cofanie", reset_page.can_undo is False)
        check("edytor: reset zeruje zmiany", editor.edits == 0, str(editor.edits))

        editor.replace_text(
            1, rect=invoice.bbox, origin=invoice.origin, text="Zażółć gęślą jaźń",
            font_size=invoice.size, color=invoice.color, font=invoice.font,
        )
        check("edytor: polskie znaki", "Zażółć gęślą jaźń" in render_texts(editor),
              str(render_texts(editor)))
        editor.reset()

        short_src = tmp / "krotki.pdf"
        short_doc = pymupdf.open()
        short_page = short_doc.new_page(width=300, height=150)
        short_page.insert_text((40, 60), "AB", fontsize=20)
        short_doc.save(short_src)
        short_doc.close()
        with EditorSession(short_src) as short_session:
            short_span = short_session.render_page(1).spans[0]
            short_session.replace_text(
                1, rect=short_span.bbox, origin=short_span.origin,
                text="Bardzo długi tekst zastępczy", font_size=short_span.size,
                fit_width=True,
            )
            fitted = short_session.render_page(1).spans[0]
            check("edytor: dopasowanie do szerokości", fitted.size < short_span.size,
                  f"{short_span.size} -> {fitted.size}")

        empty_src = tmp / "usun-tekst.pdf"
        empty_doc = pymupdf.open()
        empty_page = empty_doc.new_page(width=300, height=150)
        empty_page.insert_text((40, 60), "Do usunięcia", fontsize=14)
        empty_doc.save(empty_src)
        empty_doc.close()
        with EditorSession(empty_src) as empty_session:
            empty_span = empty_session.render_page(1).spans[0]
            empty_session.replace_text(
                1, rect=empty_span.bbox, origin=empty_span.origin, text="",
                font_size=empty_span.size,
            )
            check("edytor: pusty tekst usuwa fragment",
                  "Do usunięcia" not in render_texts(empty_session),
                  str(render_texts(empty_session)))

        for rotation in (90, 180, 270):
            rotated_src = make_pdf(tmp / f"edytor-obrot-{rotation}.pdf", pages=1,
                                   rotation=rotation)
            with EditorSession(rotated_src) as rotated_session:
                rotated_span = rotated_session.render_page(1).spans[0]
                rotated_session.replace_text(
                    1, rect=rotated_span.bbox, origin=rotated_span.origin,
                    text="Po obrocie", font_size=rotated_span.size,
                )
                rotated_texts = render_texts(rotated_session)
                check(f"edytor: obrót {rotation}",
                      "Po obrocie" in rotated_texts and
                      "Strona testowa" not in rotated_texts, str(rotated_texts))

        def dark_box(page: pymupdf.Page, dpi: int = 72):
            rendered = page.get_pixmap(dpi=dpi, alpha=False)
            min_x = min_y = 10 ** 6
            max_x = max_y = -1
            for row in range(rendered.height):
                base = row * rendered.stride
                for column in range(rendered.width):
                    offset = base + column * rendered.n
                    if (rendered.samples[offset] < 40 and
                            rendered.samples[offset + 1] < 40 and
                            rendered.samples[offset + 2] < 40):
                        min_x = min(min_x, column)
                        max_x = max(max_x, column)
                        min_y = min(min_y, row)
                        max_y = max(max_y, row)
            if max_x < 0:
                return None
            return min_x, min_y, max_x, max_y

        image_png = tmp / "logo.png"
        mark = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
        mark.set_rect(mark.irect, (0, 0, 0))
        mark.save(image_png)
        image_bytes = image_png.read_bytes()

        image_src = tmp / "obraz.pdf"
        image_doc = pymupdf.open()
        image_doc.new_page(width=300, height=200)
        image_doc.save(image_src)
        image_doc.close()

        image_session = EditorSession(image_src)
        stored = image_session.store_image("logo.png", image_bytes)
        check("edytor: obraz zapisany w sesji", stored.width == 40 and stored.height == 20,
              f"{stored.width}x{stored.height}")
        check("edytor: nazwa obrazu", stored.name == "logo.png", stored.name)
        image_session.add_image(1, x=100, y=60, width=80, image_id=stored.id)
        image_page = image_session.render_page(1)
        image_doc_check = pymupdf.open(image_session.working)
        try:
            box = dark_box(image_doc_check[0])
        finally:
            image_doc_check.close()
        check("edytor: obraz na stronie", box is not None, str(box))
        if box:
            check("edytor: pozycja obrazu",
                  abs(box[0] - 100) <= 2 and abs(box[1] - 60) <= 2 and
                  abs(box[2] - 179) <= 2 and abs(box[3] - 99) <= 2, str(box))
        check("edytor: obraz w liczbie zmian", image_page.can_undo is True)

        image_saved = image_session.save()
        with pymupdf.open(image_saved.output_path) as saved_image:
            check("edytor: obraz w zapisanym PDF",
                  len(saved_image[0].get_images()) >= 1,
                  str(saved_image[0].get_images()))
        check("edytor: cofnięcie obrazu", image_session.undo() is True)
        undone_doc = pymupdf.open(image_session.working)
        try:
            check("edytor: obraz zniknął po cofnięciu", dark_box(undone_doc[0]) is None,
                  str(dark_box(undone_doc[0])))
        finally:
            undone_doc.close()
        image_session.close()

        for rotation in (90, 180, 270):
            rotated_src = tmp / f"obraz-obrot-{rotation}.pdf"
            rotated_doc = pymupdf.open()
            rotated_page = rotated_doc.new_page(width=300, height=200)
            rotated_page.set_rotation(rotation)
            rotated_doc.save(rotated_src)
            rotated_doc.close()
            with EditorSession(rotated_src) as rotated_session:
                rotated_image = rotated_session.store_image("logo.png", image_bytes)
                rotated_session.add_image(1, x=50, y=80, width=80,
                                          image_id=rotated_image.id)
                rotated_doc_check = pymupdf.open(rotated_session.working)
                try:
                    rotated_box = dark_box(rotated_doc_check[0])
                finally:
                    rotated_doc_check.close()
                check(f"edytor: obraz na stronie obróconej {rotation}",
                      rotated_box is not None and
                      abs(rotated_box[0] - 50) <= 2 and
                      abs(rotated_box[1] - 80) <= 2 and
                      abs(rotated_box[2] - 129) <= 2 and
                      abs(rotated_box[3] - 119) <= 2, str(rotated_box))

        image_errors = EditorSession(image_src)
        for label, action in (
            ("zły plik obrazu", lambda: image_errors.store_image("zly.png", b"to nie obraz")),
            ("pusty obraz", lambda: image_errors.store_image("pusty.png", b"")),
            ("brak obrazu", lambda: image_errors.add_image(
                1, x=10, y=10, width=50, image_id="nie-ma")),
            ("zła szerokość obrazu", lambda: image_errors.add_image(
                1, x=10, y=10, width=1, image_id="nie-ma")),
        ):
            try:
                action()
                check(f"edytor: {label}", False, "brak wyjątku")
            except EditorError:
                check(f"edytor: {label}", True)
        image_errors.close()

        error_session = EditorSession(editor_src)
        for label, action in (
            ("zła strona", lambda: error_session.render_page(5)),
            ("prostokąt poza stroną", lambda: error_session.replace_text(
                1, rect=(500, 500, 520, 520), origin=(500, 500), text="X", font_size=12)),
            ("odwrócony prostokąt", lambda: error_session.replace_text(
                1, rect=(100, 100, 20, 20), origin=(20, 20), text="X", font_size=12)),
            ("pusty dodawany tekst", lambda: error_session.add_text(
                1, x=10, y=10, text="   ")),
            ("zły kolor", lambda: error_session.add_text(
                1, x=10, y=10, text="X", color="czerwony")),
            ("za duża czcionka", lambda: error_session.add_text(
                1, x=10, y=10, text="X", font_size=500)),
            ("za długi tekst", lambda: error_session.add_text(
                1, x=10, y=10, text="X" * 3000)),
        ):
            try:
                action()
                check(f"edytor: {label}", False, "brak wyjątku")
            except EditorError:
                check(f"edytor: {label}", True)
        editor_directory = error_session.directory
        error_session.close()
        check("edytor: katalog sesji usunięty", not editor_directory.exists(),
              str(editor_directory))
        try:
            error_session.render_page(1)
            check("edytor: zamknięta sesja", False, "brak wyjątku")
        except EditorError:
            check("edytor: zamknięta sesja", True)
        editor.close()

        print("[23] obracanie stron")
        rotate_src = labeled(tmp / "obrot.pdf", ["P1", "P2", "P3", "P4", "P5", "P6"])
        rotate_digest = hashlib.sha256(rotate_src.read_bytes()).hexdigest()

        rotated_all = rotate_pages(rotate_src, RotateOptions(angle=90, mode="all"))
        check("obrót: wszystkie strony", rotated_all.rotated_pages == [1, 2, 3, 4, 5, 6],
              str(rotated_all.rotated_pages))
        check("obrót: nazwa", rotated_all.output_path.name == "obrot_obrocony.pdf",
              rotated_all.output_path.name)
        with pymupdf.open(rotated_all.output_path) as rotated_doc:
            rotations = [page.rotation for page in rotated_doc]
            texts = [page.get_text().strip() for page in rotated_doc]
        check("obrót: kąty wszystkich stron", rotations == [90] * 6, str(rotations))
        check("obrót: treść zachowana", texts == ["P1", "P2", "P3", "P4", "P5", "P6"],
              str(texts))
        check("obrót: oryginał nietknięty",
              hashlib.sha256(rotate_src.read_bytes()).hexdigest() == rotate_digest)

        rotated_selected = rotate_pages(
            rotate_src, RotateOptions(angle=180, mode="selected", pages="2,4-5")
        )
        with pymupdf.open(rotated_selected.output_path) as rotated_doc:
            rotations = [page.rotation for page in rotated_doc]
        check("obrót: wybrane strony", rotations == [0, 180, 0, 180, 180, 0],
              str(rotations))
        check("obrót: druga nazwa",
              rotated_selected.output_path.name == "obrot_obrocony_2.pdf",
              rotated_selected.output_path.name)

        rotated_twice = rotate_pages(
            rotated_all.output_path, RotateOptions(angle=270, mode="selected", pages="1")
        )
        with pymupdf.open(rotated_twice.output_path) as rotated_doc:
            rotations = [page.rotation for page in rotated_doc]
        check("obrót: 90 + 270 = 0", rotations[0] == 0, str(rotations))

        to_left = rotate_pages(rotate_src, RotateOptions(angle=270, mode="all"))
        with pymupdf.open(to_left.output_path) as rotated_doc:
            rotations = [page.rotation for page in rotated_doc]
        check("obrót: 270 w lewo", rotations == [270] * 6, str(rotations))

        for label, factory in (
            ("zły kąt", lambda: RotateOptions(angle=45)),
            ("zły tryb", lambda: RotateOptions(mode="coś")),
            ("kąt tekstem", lambda: RotateOptions(angle="90")),
        ):
            try:
                factory()
                check(f"obrót: {label}", False, "brak wyjątku")
            except RotateError:
                check(f"obrót: {label}", True)
        for label, options in (
            ("brak stron", RotateOptions(mode="selected", pages="")),
            ("zakres poza dokumentem", RotateOptions(mode="selected", pages="7")),
            ("błędny zapis zakresu", RotateOptions(mode="selected", pages="abc")),
        ):
            try:
                rotate_pages(rotate_src, options)
                check(f"obrót: {label}", False, "brak wyjątku")
            except RotateError:
                check(f"obrót: {label}", True)

        print("[24] usuwanie elementów w edytorze")
        element_src = tmp / "elementy.pdf"
        element_doc = pymupdf.open()
        element_page = element_doc.new_page(width=300, height=200)
        element_page.insert_text((20, 30), "Tekst do zostawienia", fontsize=10)
        element_page.insert_text((20, 60), "Tekst do usuniecia", fontsize=10)
        element_page.draw_line((20, 80), (280, 80), color=(0.6, 0.6, 0.6), width=1)
        element_page.insert_image(pymupdf.Rect(50, 100, 150, 150), filename=str(image_png))
        element_doc.save(element_src)
        element_doc.close()

        element_session = EditorSession(element_src)
        text_element = element_session.find_element(1, x=60, y=55)
        check("element: znaleziony tekst", text_element is not None and
              text_element.kind == "text", str(text_element))
        check("element: treść tekstu", text_element is not None and
              "usuniecia" in text_element.detail, str(text_element))
        if text_element is not None:
            element_session.delete_element(1, kind="text", bbox=text_element.bbox)
            with pymupdf.open(element_session.working) as check_doc:
                page_check = check_doc[0]
                check("element: tekst usunięty",
                      "Tekst do usuniecia" not in page_check.get_text(),
                      repr(page_check.get_text()))
                check("element: obraz i linia zostały",
                      len(page_check.get_images()) == 1 and
                      len(page_check.get_drawings()) == 1,
                      f"obrazy={len(page_check.get_images())} "
                      f"rysunki={len(page_check.get_drawings())}")
            check("element: cofnięcie tekstu", element_session.undo() is True)
            check("element: tekst wrócił",
                  any(span.text == "Tekst do usuniecia"
                      for span in element_session.render_page(1).spans))

        image_element = element_session.find_element(1, x=100, y=125)
        check("element: znaleziony obraz", image_element is not None and
              image_element.kind == "image", str(image_element))
        if image_element is not None:
            element_session.delete_element(1, kind="image", bbox=image_element.bbox)
            with pymupdf.open(element_session.working) as check_doc:
                page_check = check_doc[0]
                check("element: obraz usunięty", not page_check.get_images(),
                      str(page_check.get_images()))
                check("element: tekst i linia zostały",
                      "Tekst do zostawienia" in page_check.get_text() and
                      len(page_check.get_drawings()) == 1,
                      f"tekst={page_check.get_text()!r} "
                      f"rysunki={len(page_check.get_drawings())}")
            check("element: cofnięcie obrazu", element_session.undo() is True)

        line_element = element_session.find_element(1, x=150, y=80)
        check("element: znaleziona linia", line_element is not None and
              line_element.kind == "drawing", str(line_element))
        if line_element is not None:
            element_session.delete_element(1, kind="drawing", bbox=line_element.bbox)
            with pymupdf.open(element_session.working) as check_doc:
                page_check = check_doc[0]
                check("element: linia usunięta", not page_check.get_drawings(),
                      str(page_check.get_drawings()))
                check("element: tekst i obraz zostały",
                      "Tekst do zostawienia" in page_check.get_text() and
                      len(page_check.get_images()) == 1,
                      f"tekst={page_check.get_text()!r} "
                      f"obrazy={len(page_check.get_images())}")
            check("element: cofnięcie linii", element_session.undo() is True)

        check("element: puste miejsce", element_session.find_element(1, x=250, y=180) is None)
        for label, action in (
            ("zły typ elementu", lambda: element_session.delete_element(
                1, kind="link", bbox=(10, 10, 20, 20))),
            ("zły prostokąt elementu", lambda: element_session.delete_element(
                1, kind="text", bbox=(20, 20, 10, 10))),
        ):
            try:
                action()
                check(f"element: {label}", False, "brak wyjątku")
            except EditorError:
                check(f"element: {label}", True)
        element_session.close()

        rotated_element_src = tmp / "elementy-obrot.pdf"
        rotated_element_doc = pymupdf.open()
        rotated_element_page = rotated_element_doc.new_page(width=300, height=200)
        rotated_element_page.insert_image(pymupdf.Rect(50, 100, 150, 150),
                                          filename=str(image_png))
        rotated_element_page.set_rotation(90)
        rotated_element_doc.save(rotated_element_src)
        rotated_element_doc.close()
        with EditorSession(rotated_element_src) as rotated_element_session:
            with pymupdf.open(rotated_element_session.working) as check_doc:
                display_box = (pymupdf.Rect(50, 100, 150, 150) *
                               check_doc[0].rotation_matrix)
            center_x = (display_box.x0 + display_box.x1) / 2
            center_y = (display_box.y0 + display_box.y1) / 2
            rotated_element = rotated_element_session.find_element(
                1, x=center_x, y=center_y
            )
            check("element: obraz na stronie obróconej",
                  rotated_element is not None and rotated_element.kind == "image",
                  str(rotated_element))
            if rotated_element is not None:
                rotated_element_session.delete_element(
                    1, kind="image", bbox=rotated_element.bbox
                )
                with pymupdf.open(rotated_element_session.working) as check_doc:
                    check("element: obraz usunięty po obrocie",
                          not check_doc[0].get_images(),
                          str(check_doc[0].get_images()))

        print("[25] tło pod napisem i obrazem")
        background_src = tmp / "tlo.pdf"
        background_doc = pymupdf.open()
        background_page = background_doc.new_page(width=300, height=200)
        background_page.draw_rect(pymupdf.Rect(50, 50, 250, 150), color=None,
                                  fill=(1, 0, 0), width=0)
        background_doc.save(background_src)
        background_doc.close()

        def pixel_at(page: pymupdf.Page, x: int, y: int):
            rendered = page.get_pixmap(dpi=72, alpha=False)
            return rendered.pixel(x, y)

        with EditorSession(background_src) as background_session:
            background_session.add_text(
                1, x=80, y=80, text="Nowy", font_size=14,
                background=True, background_color="#ffffff", background_padding=4,
            )
            with pymupdf.open(background_session.working) as check_doc:
                page_check = check_doc[0]
                color = pixel_at(page_check, 78, 78)
                outside = pixel_at(page_check, 60, 60)
                check("tło: napis dodany", "Nowy" in page_check.get_text(),
                      repr(page_check.get_text()))
                check("tło: biała zasłona pod napisem",
                      all(channel > 245 for channel in color), str(color))
                check("tło: reszta strony bez zmian",
                      outside[0] > 200 and outside[1] < 60, str(outside))

            stored = background_session.store_image("logo.png", image_bytes)
            background_session.add_image(
                1, x=150, y=80, width=40, image_id=stored.id,
                background=True, background_color="#00ff00", background_padding=5,
            )
            with pymupdf.open(background_session.working) as check_doc:
                page_check = check_doc[0]
                green = pixel_at(page_check, 147, 77)
                outside = pixel_at(page_check, 135, 70)
                check("tło: zielona zasłona pod obrazem",
                      green[1] > 200 and green[0] < 60 and green[2] < 60, str(green))
                check("tło: obraz nadal poza zasłoną",
                      outside[0] > 200 and outside[1] < 60, str(outside))

        rotated_background_src = tmp / "tlo-obrot.pdf"
        rotated_background_doc = pymupdf.open()
        rotated_background_page = rotated_background_doc.new_page(width=300, height=200)
        rotated_background_page.draw_rect(rotated_background_page.rect, color=None,
                                          fill=(1, 0, 0), width=0)
        rotated_background_page.set_rotation(90)
        rotated_background_doc.save(rotated_background_src)
        rotated_background_doc.close()
        with EditorSession(rotated_background_src) as rotated_background_session:
            rotated_background_session.add_text(
                1, x=60, y=60, text="Obrót", font_size=14,
                background=True, background_color="#ffffff", background_padding=5,
            )
            with pymupdf.open(rotated_background_session.working) as check_doc:
                page_check = check_doc[0]
                inside = pixel_at(page_check, 57, 57)
                outside = pixel_at(page_check, 20, 20)
                check("tło: zasłona na stronie obróconej",
                      all(channel > 245 for channel in inside), str(inside))
                check("tło: obrót poza zasłoną",
                      outside[0] > 200 and outside[1] < 60, str(outside))

        with EditorSession(background_src) as bad_background_session:
            for label, action in (
                ("ujemny margines tła", lambda: bad_background_session.add_text(
                    1, x=10, y=10, text="X", background=True,
                    background_padding=-1)),
                ("za duży margines tła", lambda: bad_background_session.add_text(
                    1, x=10, y=10, text="X", background=True,
                    background_padding=101)),
                ("zły kolor tła", lambda: bad_background_session.add_text(
                    1, x=10, y=10, text="X", background=True,
                    background_color="czerwony")),
            ):
                try:
                    action()
                    check(f"tło: {label}", False, "brak wyjątku")
                except EditorError:
                    check(f"tło: {label}", True)

    print()
    if failures:
        print(f"NIEPOWODZENIA: {failures}")
        return 1
    print("Wszystkie testy przeszły.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
