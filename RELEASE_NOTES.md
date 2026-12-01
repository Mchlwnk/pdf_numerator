# PDF Numerator {{VERSION}}

Program do numerowania stron w plikach PDF. Działa w całości lokalnie — **żaden plik nie
opuszcza komputera**. Jeden plik EXE, bez instalacji i bez Pythona.

## Instalacja

1. Pobierz `PDFNumerator.exe` ({{SIZE}} MB) z sekcji **Assets** poniżej.
2. Uruchom plik dwukrotnym kliknięciem — otworzy się interfejs w przeglądarce.
3. Po skończonej pracy kliknij **Zamknij** w prawym górnym rogu strony.

Windows może pokazać ostrzeżenie SmartScreen („Nieznany wydawca") przy pierwszym
uruchomieniu — to normalne dla niepodpisanych programów. Wybierz **Więcej informacji**
→ **Uruchom mimo to**.

## Weryfikacja pliku

```powershell
Get-FileHash .\PDFNumerator.exe -Algorithm SHA256
```

Oczekiwana suma:

```
{{SHA256}}
```

## Co nowego w {{VERSION}}

- **nowy tryb „Obróć strony"** — obrót całego dokumentu albo wybranych stron o 90°
  w prawo, 180° lub 90° w lewo; wynik `nazwa_obrocony.pdf`, oryginał nietknięty,
- **nowy układ aplikacji** — boczny panel narzędzi w stylu PDFsam Basic i szersza
  przestrzeń robocza, która wykorzystuje całe okno,
- **nowy tryb „Edytuj PDF"** — klikasz fragment tekstu na podglądzie i wpisujesz nową
  treść; stary tekst naprawdę znika z warstwy tekstowej, a linie i obrazy w tle zostają,
- **dodawanie tekstu** — wybierasz miejsce na stronie, rozmiar i kolor napisu,
- **dodawanie obrazów** — logo, podpis lub pieczątka: PNG, JPEG, BMP, GIF, TIFF, WebP;
  wybierasz szerokość, widzisz podgląd na stronie i wstawiasz jednym kliknięciem,
- **zasłona tła** — napis lub obraz można wstawić z prostokątem w kolorze tła (domyślnie
  białym) i marginesem; przydatne w PDF-ach z wieloma warstwami,
- **usuwanie elementów** — klikasz tekst, obraz albo grafikę i usuwasz tylko ten element,
- **cofanie do 30 kroków** i „Odrzuć zmiany" przywracające stan z chwili otwarcia,
- zapis tworzy `nazwa_edytowany.pdf` — oryginał zawsze zostaje nietknięty,
- edytor obsługuje też strony obrócone (90/180/270°) i polskie znaki,
- **nowy tryb „Usuń strony"** — usuwanie wybranych stron (`3,5-7`) albo co X-tej strony
  (`2` usuwa 2, 4, 6…); podsumowanie pokazuje, ile stron zniknie, a ile zostanie,
- **opcjonalna numeracja po usunięciu** — bez numeracji powstaje `nazwa_bez-stron.pdf`,
  z numeracją `nazwa_numerowany.pdf`,
- walidacja: nie można usunąć wszystkich stron, zakresy poza dokumentem są odrzucane,
- podział PDF: bez ZIP-a, nazwy `1-5_nazwa.pdf`, domyślny tryb „po wybranych stronach",
- łączenie PDF-ów: przeciąganie kolejności, „Wszystkie na końcu", „Sortuj wg nazwy",
- **wersja testowa** — stabilna pozostaje 0.7.0.

## Najważniejsze funkcje

- numerowanie wszystkich stron lub wybranych zakresów (`1-10,15,20-`),
- podgląd na żywo z naniesionym numerem i nawigacją po stronach,
- style cyfr: arabskie, rzymskie (`i, ii, III`), litery; osobna numeracja dodatku,
- maskowanie istniejącej numeracji, kolor, krycie, tło pod numerem,
- pozycja 3×3, margines, rozmiar czcionki, własny szablon (`{n}`, `{n} / {total}`),
- tryb folderu (opcjonalnie z podfolderami) z raportem,
- obracanie wszystkich lub wybranych stron o 90°, 180° i 270°,
- prosty edytor: podmiana fragmentów, dodawanie napisów i obrazów, cofanie zmian,
- zapis kopii obok oryginału (`nazwa_numerowany.pdf`), oryginał zawsze nietknięty,
- presety ustawień pamiętane między uruchomieniami,
- obsługa polskich znaków, stron obróconych (90/180/270°) i przyciętych (CropBox).

## Wymagania

- Windows 10/11 (64-bit),
- przeglądarka internetowa (domyślna w systemie).

## Uwagi

- PDF zabezpieczony hasłem: program poprosi o usunięcie zabezpieczenia.
- PDF/A i dokumenty tagowane: dodana warstwa tekstowa może naruszyć zgodność z PDF/A.
- Maskowanie zakrywa obraz starego numeru; tekst pozostaje w treści (jest niewidoczny).

Pełny opis i tryb CLI: [README](https://github.com/Mchlwnk/pdf_numerator#readme).
