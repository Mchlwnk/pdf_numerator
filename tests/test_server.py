"""Testy lokalnego serwera HTTP - python tests/test_server.py"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from numerator.dialogs import DialogHost  # noqa: E402
from numerator.server import LocalApp  # noqa: E402

TOKEN = "test-token-123"
failures = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global failures
    if condition:
        print(f"  OK   {name}")
    else:
        failures += 1
        print(f"  FAIL {name} {detail}")


def call(url: str, *, payload=None, raw: bytes | None = None,
         token: str | None = TOKEN, content_type: str = "application/json"):
    data = raw
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    if data is not None:
        request.add_header("Content-Type", content_type)
    if token:
        request.add_header("X-Token", token)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
            return response.status, dict(response.headers), body
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def make_pdf(path: Path, pages: int = 2) -> Path:
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=300, height=200)
        page.insert_text((20, 30), "Tresc", fontsize=10)
    doc.save(path)
    doc.close()
    return path


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pdfnum-srv-") as raw_tmp:
        tmp = Path(raw_tmp)
        source = make_pdf(tmp / "serwer.pdf")

        dialogs = DialogHost()  # bez Tk - can_pick ma być False
        app = LocalApp(dialogs, token=TOKEN, preferred_port=8877)
        app.start()
        base = f"http://127.0.0.1:{app.port}"

        try:
            print("[1] strona i zdrowie")
            status, _, body = call(base + "/")
            check("GET / dziala", status == 200, str(status))
            check("token wstrzykniety", b"{{TOKEN}}" not in body and TOKEN.encode() in body)
            check("panel boczny w HTML", b'class="sidebar"' in body)
            check("zakladka obrotu w HTML", b'id="modeRotate"' in body)
            check("panel obrotu w HTML", b'id="rotateRunBtn"' in body)
            check("zasoby edytora w HTML", b'id="editorImageTool"' in body)
            check("narzedzie usuwania elementu w HTML", b'id="editorEraseTool"' in body)
            check("nowe nazwy narzedzi",
                  "Numeruj cały folder".encode("utf-8") in body and
                  "Wstaw / zastąp strony".encode("utf-8") in body)
            status, _, body = call(base + "/api/health")
            health = json.loads(body)
            check("health ok", status == 200 and health["ok"] is True, body[:120])
            check("bez natywnego wyboru", health["can_pick"] is False)

            print("[2] numerowanie po sciezce")
            status, _, body = call(base + "/api/number", payload={
                "path": str(source),
                "options": {"template": "{n} / {total}", "skip_first": 1, "start_at": 1},
            })
            data = json.loads(body)
            check("status 200", status == 200, body[:200])
            check("wynik zapisany", data.get("ok") is True and Path(data["output"]).is_file())
            check("nazwa kopii", data["output_name"] == "serwer_numerowany.pdf", data.get("output_name"))
            check("liczba stron", data["pages_numbered"] == 1, str(data.get("pages_numbered")))
            with pymupdf.open(data["output"]) as doc:
                check("strona 1 bez numeru", doc[0].get_text().strip() == "Tresc")
                check("strona 2 z numerem", "1 / 1" in doc[1].get_text())

            print("[3] bezpieczenstwo")
            status, _, body = call(base + "/api/number", payload={"path": str(source)}, token="zle")
            check("zly token odrzucony", status == 403, str(status))
            status, _, body = call(base + "/api/number", payload={"path": "C:/nie/ma.pdf"})
            check("brak pliku", status == 400 and "Nie znaleziono" in json.loads(body)["error"], body[:150])
            status, _, body = call(base + "/api/number", payload={"path": str(source),
                                                                  "options": {"template": "{x}"}})
            check("zly szablon", status == 400 and "znacznik" in json.loads(body)["error"].lower(),
                  body[:150])

            print("[4] przeslany plik, podglad i pobieranie")
            pdf_bytes = source.read_bytes()
            status, _, body = call(
                base + "/api/stage?name=" + urllib.parse.quote("przeslany raport.pdf"),
                raw=pdf_bytes, content_type="application/pdf",
            )
            staged = json.loads(body)
            check("stage ok", status == 200 and staged.get("ok") is True, body[:150])
            staged_path = Path(staged["path"])
            check("plik w katalogu tymczasowym", staged_path.is_file() and staged_path.name == "przeslany raport.pdf")
            check("liczba stron po stage", staged["page_count"] == 2)

            status, headers, body = call(base + "/api/preview", payload={
                "path": str(staged_path),
                "options": {"template": "{n} / {total}"},
            })
            check("podglad to PNG", status == 200 and body[:8] == b"\x89PNG\r\n\x1a\n", repr(body[:20]))
            check("naglowek strony podgladu", headers.get("X-Preview-Page") == "1",
                  str(headers.get("X-Preview-Page")))
            check("strona numerowana", headers.get("X-Is-Numbered") == "1")

            status, headers, body = call(base + "/api/preview", payload={
                "path": str(staged_path), "options": {"skip_first": 1},
            })
            check("podglad startuje od pierwszej numerowanej",
                  headers.get("X-Preview-Page") == "2" and headers.get("X-Is-Numbered") == "1",
                  f"{headers.get('X-Preview-Page')}/{headers.get('X-Is-Numbered')}")

            status, headers, body = call(base + "/api/preview", payload={
                "path": str(staged_path), "options": {"skip_first": 1}, "page": 1,
            })
            check("pominieta strona bez numeru", headers.get("X-Is-Numbered") == "0")

            status, headers, body = call(base + "/api/preview", payload={
                "path": str(staged_path), "page": 2,
            })
            check("wskazana strona podgladu", headers.get("X-Preview-Page") == "2",
                  str(headers.get("X-Preview-Page")))

            status, _, body = call(base + "/api/number", payload={
                "path": str(staged_path), "options": {"pages": "2"},
            })
            numbered = json.loads(body)
            check("wynik oznaczony jako staged", numbered.get("staged") is True, body[:150])
            check("numerowana jedna strona", numbered.get("pages_numbered") == 1)

            status, headers, body = call(base + "/api/download", payload={"path": numbered["output"]})
            check("pobieranie PDF", status == 200 and body[:5] == b"%PDF-", str(status))
            downloaded = tmp / "pobrany.pdf"
            downloaded.write_bytes(body)
            with pymupdf.open(downloaded) as doc:
                check("pobrany plik ma numer", "1" in doc[1].get_text())

            status, _, body = call(base + "/api/download", payload={"path": str(source)})
            check("pobieranie spoza sesji zablokowane", status == 403, str(status))

            status, _, body = call(base + "/api/number", payload={"path": str(source)})
            check("zwykly plik nie jest staged", json.loads(body).get("staged") is False)

            status, _, body = call(base + "/api/stage?name=zly.pdf", raw=b"to nie pdf",
                                   content_type="application/pdf")
            check("stage odrzuca nie-PDF", status == 400, str(status))

            print("[7] numerowanie folderu w tle (postęp plik po pliku)")
            job_folder = tmp / "folder-job"
            job_folder.mkdir()
            for name in ("j1.pdf", "j2.pdf", "j3.pdf"):
                make_pdf(job_folder / name, pages=2)
            (job_folder / "uszkodzony.pdf").write_bytes(b"%PDF-1.4\nzepsuty")

            status, _, body = call(base + "/api/folder-start", payload={
                "path": str(job_folder), "options": {"template": "{n}"},
            })
            job = json.loads(body)["job"]
            check("start zadania", status == 200 and job["total"] == 4, str(job.get("total")))
            check("lista plikow w zadaniu",
                  [entry["name"] for entry in job["files"]] ==
                  ["j1.pdf", "j2.pdf", "j3.pdf", "uszkodzony.pdf"],
                  str(job.get("files")))
            check("stan poczatkowy", job["state"] == "running" and job["processed"] == 0,
                  str(job["state"]))

            final = job
            deadline = time.time() + 30
            while time.time() < deadline:
                status, _, body = call(base + "/api/folder-status", payload={"id": job["id"]})
                final = json.loads(body)["job"]
                if final["state"] != "running":
                    break
                time.sleep(0.15)

            check("zadanie zakonczone", final["state"] == "done", str(final["state"]))
            check("postep 4/4", final["processed"] == 4, str(final["processed"]))
            check("trzy pliki gotowe", final["summary"]["numbered"] == 3,
                  str(final["summary"]))
            check("jeden blad", final["summary"]["errors"] == 1, str(final["summary"]))
            check("statusy per plik",
                  [entry["status"] for entry in final["files"]] ==
                  ["ok", "ok", "ok", "error"], str(final["files"]))
            check("blad wskazuje plik", final["files"][3]["name"] == "uszkodzony.pdf",
                  str(final["files"][3]))
            check("nieznane zadanie", call(base + "/api/folder-status",
                                           payload={"id": "nie-ma"})[0] == 400)

            print("[5] tryb folderu")
            folder = tmp / "folder"
            folder.mkdir()
            make_pdf(folder / "a.pdf", pages=2)
            make_pdf(folder / "b.pdf", pages=3)
            (folder / "c_numerowany.pdf").write_bytes((folder / "a.pdf").read_bytes())
            (folder / "notatka.txt").write_text("x")
            sub = folder / "podfolder"
            sub.mkdir()
            make_pdf(sub / "d.pdf", pages=1)

            status, _, body = call(base + "/api/scan", payload={"path": str(folder)})
            scanned = json.loads(body)
            check("scan folderu", status == 200 and scanned["pdf_count"] == 2,
                  str(scanned.get("pdf_count")))
            check("pomija kopie programu", "c_numerowany.pdf" not in scanned["examples"],
                  str(scanned.get("examples")))
            check("lista nazw w scanie", scanned["files"] == ["a.pdf", "b.pdf"],
                  str(scanned.get("files")))
            check("licznik podfolderow", scanned["subfolder_count"] == 1,
                  str(scanned.get("subfolder_count")))
            check("podglad z pierwszego pliku", scanned["preview_name"] == "a.pdf",
                  str(scanned.get("preview_name")))

            status, _, body = call(base + "/api/scan", payload={"path": str(folder), "recursive": True})
            check("scan z podfolderami", json.loads(body)["pdf_count"] == 3,
                  str(json.loads(body).get("pdf_count")))

            status, _, body = call(base + "/api/folder-number", payload={
                "path": str(folder),
                "options": {"template": "{n} / {total}"},
            })
            summary = json.loads(body)
            check("folder-number ok", status == 200 and summary["numbered"] == 2, body[:200])
            check("nazwy wynikow", sorted(e["output"] for e in summary["done"]) ==
                  ["a_numerowany.pdf", "b_numerowany.pdf"], str(summary.get("done")))
            with pymupdf.open(folder / "a_numerowany.pdf") as doc:
                check("plik z folderu ma numer", "1 / 2" in doc[0].get_text())

            status, _, body = call(base + "/api/folder-number", payload={"path": str(tmp / "brak")})
            check("folder-number zly folder", status == 400, str(status))

            broken_folder = tmp / "folder-z-bledem"
            broken_folder.mkdir()
            make_pdf(broken_folder / "dobry.pdf", pages=1)
            (broken_folder / "uszkodzony.pdf").write_bytes(b"%PDF-1.4\nuszkodzony")
            status, _, body = call(base + "/api/folder-number", payload={"path": str(broken_folder)})
            broken = json.loads(body)
            check("blad pliku nie przerywa folderu",
                  status == 200 and broken["numbered"] == 1 and broken["errors"] == 1,
                  body[:200])
            check("nazwa uszkodzonego pliku w bledach",
                  broken["failed"][0]["name"] == "uszkodzony.pdf", str(broken["failed"]))

            print("[6] style i maskowanie przez API")
            style_src = make_pdf(tmp / "style.pdf", pages=3)
            status, _, body = call(base + "/api/number", payload={
                "path": str(style_src),
                "options": {"style": "roman", "appendix_from": 3, "appendix_style": "ALPHA"},
            })
            check("styl rzymski przyjety", status == 200, body[:150])
            styled = json.loads(body)
            with pymupdf.open(styled["output"]) as doc:
                labels = [doc[i].get_text().strip().splitlines()[-1] for i in range(3)]
            check("etykiety stylu", labels == ["i", "ii", "A"], str(labels))
            check("stron dodatku w odpowiedzi", styled["appendix_pages"] == 1,
                  str(styled.get("appendix_pages")))

            status, _, body = call(base + "/api/preview", payload={
                "path": str(style_src),
                "options": {"mask_existing": True, "mask_width": 40, "mask_height": 12,
                            "style": "roman"},
            })
            check("podglad z maska i stylem",
                  status == 200 and body[:8] == b"\x89PNG\r\n\x1a\n", str(status))

            status, headers, body = call(base + "/api/preview", payload={
                "path": str(style_src),
                "options": {"style": "roman", "appendix_from": 3, "appendix_style": "ROMAN"},
                "page": 3,
            })
            check("etykieta numeru w naglowku",
                  urllib.parse.unquote(headers.get("X-Preview-Label", "")) == "I",
                  repr(headers.get("X-Preview-Label")))

            status, headers, body = call(base + "/api/preview", payload={
                "path": str(style_src),
                "options": {"skip_first": 1},
                "page": 1,
            })
            check("pusta etykieta dla pominiętej strony",
                  headers.get("X-Preview-Label") == "", repr(headers.get("X-Preview-Label")))

            print("[8] wstawianie stron przez API")
            splice_main = make_pdf(tmp / "splice-main.pdf", pages=3)
            splice_extra = make_pdf(tmp / "splice-extra.pdf", pages=2)
            status, _, body = call(base + "/api/stage?name=dodatek.pdf",
                                   raw=splice_extra.read_bytes(),
                                   content_type="application/pdf")
            staged_insert = json.loads(body)

            status, _, body = call(base + "/api/splice", payload={
                "main": str(splice_main),
                "inserts": [{"path": staged_insert["path"], "mode": "insert",
                             "after_page": 1}],
                "options": {"template": "{n}"},
            })
            spliced = json.loads(body)
            check("splice ok", status == 200 and spliced.get("ok") is True, body[:200])
            check("splice: liczba stron", spliced["page_count_after"] == 5,
                  str(spliced.get("page_count_after")))
            check("splice: numeracja", (spliced["first_number"], spliced["last_number"]) == (1, 5),
                  str(spliced))
            check("splice: wynik poza sesją", spliced["staged"] is False)
            with pymupdf.open(spliced["output"]) as doc:
                check("splice: numer na ostatniej stronie",
                      "5" in doc[4].get_text().splitlines()[-1], doc[4].get_text()[-30:])

            status, _, body = call(base + "/api/splice", payload={
                "main": str(splice_main),
                "inserts": [{"path": staged_insert["path"], "mode": "replace",
                             "replace_from": 2, "replace_to": 3}],
                "options": {"template": "{n}"},
            })
            replaced = json.loads(body)
            check("replace ok", status == 200 and replaced["replaced_pages"] == 2, body[:200])
            check("replace: liczba stron", replaced["page_count_after"] == 3,
                  str(replaced.get("page_count_after")))

            status, _, body = call(base + "/api/splice", payload={
                "main": str(splice_main),
                "inserts": [{"path": staged_insert["path"], "mode": "insert",
                             "after_page": 2}],
                "number": False,
            })
            unnumbered = json.loads(body)
            check("splice bez numeracji", status == 200 and unnumbered["numbered"] is False,
                  body[:200])
            check("splice bez numeracji: nazwa",
                  unnumbered["output_name"] == "splice-main_zlozony.pdf",
                  unnumbered.get("output_name"))

            status, _, body = call(base + "/api/splice", payload={
                "main": str(splice_main),
                "inserts": [{"path": staged_insert["path"], "mode": "insert",
                             "after_page": 2}],
                "number": "false",
            })
            textual = json.loads(body)
            check("splice: 'false' jako tekst", textual.get("numbered") is False,
                  body[:200])

            status, _, body = call(base + "/api/splice", payload={
                "main": str(splice_main),
                "inserts": [{"path": staged_insert["path"], "mode": "insert",
                             "after_page": 1}],
                "number": False,
                "options": {"template": "{nieznany}"},
            })
            check("splice bez numeracji ignoruje ustawienia numeracji",
                  status == 200 and json.loads(body).get("numbered") is False, body[:200])

            status, _, body = call(base + "/api/splice", payload={
                "main": str(splice_main),
                "inserts": [{"path": staged_insert["path"], "mode": "insert",
                             "after_page": 99}],
            })
            check("splice: pozycja poza dokumentem", status == 400, str(status))
            status, _, body = call(base + "/api/splice", payload={
                "main": str(splice_main), "inserts": [],
            })
            check("splice: brak plikow", status == 400, str(status))
            status, _, body = call(base + "/api/pick-many", payload={})
            check("pick-many bez Tk -> 501", status == 501, str(status))

            print("[9] dzielenie przez API")
            pages_src = make_pdf(tmp / "split-pages.pdf", pages=3)
            status, _, body = call(base + "/api/split", payload={
                "path": str(pages_src), "spec": {"mode": "pages"},
            })
            split_data = json.loads(body)
            check("split: status", status == 200 and split_data.get("ok") is True, body[:200])
            check("split: 3 pliki", len(split_data["parts"]) == 3,
                  str(len(split_data.get("parts", []))))
            check("split: nazwy",
                  [part["name"] for part in split_data["parts"]] ==
                  ["1_split-pages.pdf", "2_split-pages.pdf", "3_split-pages.pdf"],
                  str([part["name"] for part in split_data["parts"]]))
            check("split: katalog", Path(split_data["directory"]) == pages_src.parent)
            check("split: bez zip", "zip" not in split_data)
            check("split: download False", split_data["download"] is False)

            after_src = make_pdf(tmp / "split-after.pdf", pages=5)
            status, _, body = call(base + "/api/split", payload={
                "path": str(after_src), "spec": {"mode": "after", "cuts": "1, 3"},
            })
            after_data = json.loads(body)
            check("split after: 3 części", len(after_data["parts"]) == 3,
                  str(len(after_data.get("parts", []))))
            check("split after: nazwy",
                  [part["name"] for part in after_data["parts"]] ==
                  ["1_split-after.pdf", "2-3_split-after.pdf", "4-5_split-after.pdf"],
                  str([part["name"] for part in after_data["parts"]]))

            status, _, body = call(base + "/api/split", payload={
                "path": staged_insert["path"], "spec": {"mode": "pages"},
            })
            staged_split = json.loads(body)
            check("split: plik z sesji do pobrania", staged_split.get("download") is True,
                  body[:200])
            part_path = staged_split["parts"][0]["path"]
            status, _, body = call(base + "/api/download", payload={"path": part_path})
            check("split: części do pobrania",
                  status == 200 and body[:5] == b"%PDF-", str(status))

            status, _, body = call(base + "/api/split", payload={
                "path": str(after_src), "spec": {"mode": "after", "cuts": "9"},
            })
            check("split: cięcie poza dokumentem", status == 400, str(status))
            status, _, body = call(base + "/api/split", payload={
                "path": str(after_src), "spec": {"mode": "ranges", "ranges": "9-10"},
            })
            check("split: zakres poza dokumentem", status == 400, str(status))

            print("[10] usuwanie stron przez API")
            remove_src = make_pdf(tmp / "remove-api.pdf", pages=6)
            status, _, body = call(base + "/api/remove", payload={
                "path": str(remove_src), "spec": {"mode": "selected", "pages": "2,4"},
            })
            removed = json.loads(body)
            check("remove: status", status == 200 and removed.get("ok") is True, body[:200])
            check("remove: zostało 4", removed["page_count_after"] == 4,
                  str(removed.get("page_count_after")))
            check("remove: usunięto 2", removed["removed_count"] == 2,
                  str(removed.get("removed_count")))
            check("remove: nazwa", removed["output_name"] == "remove-api_bez-stron.pdf",
                  removed.get("output_name"))
            check("remove: bez numeracji", removed["numbered"] is False)

            status, _, body = call(base + "/api/remove", payload={
                "path": str(remove_src),
                "spec": {"mode": "every", "every": 2},
                "number": True,
                "options": {"template": "{n}"},
            })
            removed_numbered = json.loads(body)
            check("remove every: zostały 3", removed_numbered["page_count_after"] == 3,
                  str(removed_numbered.get("page_count_after")))
            check("remove every: numeracja",
                  removed_numbered["numbered"] is True and
                  removed_numbered["last_number"] == 3, str(removed_numbered))

            status, _, body = call(base + "/api/remove", payload={
                "path": str(remove_src), "spec": {"mode": "selected", "pages": "1-6"},
            })
            check("remove: wszystkie strony odrzucone", status == 400, str(status))
            status, _, body = call(base + "/api/remove", payload={
                "path": str(remove_src), "spec": {"mode": "every", "every": 1},
            })
            check("remove: co 1 stronę odrzucone", status == 400, str(status))

            status, _, body = call(base + "/api/remove", payload={
                "path": staged_insert["path"], "spec": {"mode": "selected", "pages": "1"},
            })
            staged_removed = json.loads(body)
            check("remove: plik z sesji", staged_removed.get("staged") is True,
                  body[:200])
            status, _, body = call(base + "/api/download",
                                   payload={"path": staged_removed["output"]})
            check("remove: wynik z sesji do pobrania",
                  status == 200 and body[:5] == b"%PDF-", str(status))

            print("[11] obracanie stron przez API")
            rotate_src = make_pdf(tmp / "rotate-api.pdf", pages=4)
            status, _, body = call(base + "/api/rotate", payload={
                "path": str(rotate_src), "spec": {"angle": 90, "mode": "all"},
            })
            rotated = json.loads(body)
            check("rotate: status", status == 200 and rotated.get("ok") is True, body[:200])
            check("rotate: wszystkie strony", rotated.get("rotated_count") == 4,
                  str(rotated.get("rotated_count")))
            check("rotate: kąt", rotated.get("angle") == 90, str(rotated.get("angle")))
            check("rotate: nazwa", rotated.get("output_name") == "rotate-api_obrocony.pdf",
                  str(rotated.get("output_name")))
            with pymupdf.open(rotated["output"]) as rotate_doc:
                rotations = [page.rotation for page in rotate_doc]
            check("rotate: kąty w pliku", rotations == [90, 90, 90, 90], str(rotations))

            status, _, body = call(base + "/api/rotate", payload={
                "path": str(rotate_src),
                "spec": {"angle": 180, "mode": "selected", "pages": "2,4"},
            })
            rotated_selected = json.loads(body)
            with pymupdf.open(rotated_selected["output"]) as rotate_doc:
                rotations = [page.rotation for page in rotate_doc]
            check("rotate: wybrane strony", rotations == [0, 180, 0, 180], str(rotations))
            check("rotate: druga nazwa",
                  rotated_selected.get("output_name") == "rotate-api_obrocony_2.pdf",
                  str(rotated_selected.get("output_name")))

            status, _, body = call(base + "/api/rotate", payload={
                "path": str(rotate_src), "spec": {"angle": 45, "mode": "all"},
            })
            check("rotate: zły kąt odrzucony", status == 400, str(status))
            status, _, body = call(base + "/api/rotate", payload={
                "path": str(rotate_src), "spec": {"angle": 90, "mode": "selected", "pages": ""},
            })
            check("rotate: brak stron odrzucony", status == 400, str(status))
            status, _, body = call(base + "/api/rotate", payload={
                "path": str(rotate_src), "spec": {"angle": 90, "mode": "selected", "pages": "9"},
            })
            check("rotate: zakres poza dokumentem odrzucony", status == 400, str(status))

            status, _, body = call(base + "/api/rotate", payload={
                "path": staged_insert["path"], "spec": {"angle": 270, "mode": "all"},
            })
            staged_rotated = json.loads(body)
            check("rotate: plik z sesji", staged_rotated.get("staged") is True, body[:200])
            status, _, body = call(base + "/api/download",
                                   payload={"path": staged_rotated["output"]})
            check("rotate: wynik z sesji do pobrania",
                  status == 200 and body[:5] == b"%PDF-", str(status))

            print("[12] edytor PDF przez API")
            editor_src = tmp / "edycja.pdf"
            editor_doc = pymupdf.open()
            editor_first = editor_doc.new_page(width=420, height=300)
            editor_first.insert_text((60, 80), "Faktura nr 123/2026", fontsize=16)
            editor_first.draw_line((55, 128), (365, 128), color=(0.6, 0.6, 0.6), width=0.8)
            editor_second = editor_doc.new_page(width=420, height=300)
            editor_second.insert_text((60, 80), "Druga strona", fontsize=16)
            editor_doc.save(editor_src)
            editor_doc.close()

            status, _, body = call(base + "/api/editor/open", payload={"path": str(editor_src)})
            opened = json.loads(body)
            opened_page = opened.get("page", {})
            check("edytor: otwarcie", status == 200 and opened.get("ok") is True, body[:200])
            check("edytor: nazwa i strony",
                  opened.get("name") == "edycja.pdf" and opened.get("page_count") == 2,
                  str(opened.get("name")))
            check("edytor: obraz PNG",
                  base64.b64decode(opened_page.get("image", ""))[:4] == b"\x89PNG",
                  str(opened_page.get("image", ""))[:12])
            check("edytor: fragmenty na stronie",
                  [span["text"] for span in opened_page.get("spans", [])] ==
                  ["Faktura nr 123/2026"], str(opened_page.get("spans")))
            check("edytor: brak cofania", opened_page.get("can_undo") is False)

            invoice_span = opened_page["spans"][0]
            status, _, body = call(base + "/api/editor/replace", payload={
                "page": 1,
                "rect": invoice_span["bbox"],
                "origin": invoice_span["origin"],
                "font_size": invoice_span["size"],
                "color": invoice_span["color"],
                "font": invoice_span["font"],
                "text": "Faktura nr 999/2026",
            })
            replaced = json.loads(body)
            replaced_texts = [span["text"] for span in replaced["page"]["spans"]]
            check("edytor: podmiana", status == 200 and
                  "Faktura nr 999/2026" in replaced_texts, body[:200])
            check("edytor: stary tekst usunięty",
                  "Faktura nr 123/2026" not in replaced_texts, str(replaced_texts))
            check("edytor: cofanie po podmianie",
                  replaced["page"]["can_undo"] is True)

            status, _, body = call(base + "/api/editor/page", payload={"page": 2})
            second_page = json.loads(body)
            check("edytor: druga strona", status == 200 and
                  [span["text"] for span in second_page["page"]["spans"]] ==
                  ["Druga strona"], body[:200])

            status, _, body = call(base + "/api/editor/add", payload={
                "page": 1, "x": 80, "y": 220, "text": "Dodany napis",
                "font_size": 13, "color": "#112233",
            })
            added = json.loads(body)
            added_spans = [span for span in added["page"]["spans"]
                           if span["text"] == "Dodany napis"]
            check("edytor: dodawanie tekstu", status == 200 and len(added_spans) == 1,
                  body[:200])
            check("edytor: kolor dodanego tekstu",
                  added_spans and added_spans[0]["color"] == "#112233",
                  str(added_spans[:1]))

            status, _, body = call(base + "/api/editor/save", payload={})
            editor_saved = json.loads(body)
            check("edytor: zapis", status == 200 and editor_saved.get("ok") is True, body[:200])
            check("edytor: nazwa wyniku",
                  editor_saved.get("output_name") == "edycja_edytowany.pdf",
                  str(editor_saved.get("output_name")))
            check("edytor: wynik poza sesją", editor_saved.get("staged") is False)
            check("edytor: liczba zmian", editor_saved.get("edits") == 2,
                  str(editor_saved.get("edits")))
            with pymupdf.open(editor_saved["output"]) as check_doc:
                saved_text = check_doc[0].get_text()
                check("edytor: zapisany tekst",
                      "Faktura nr 999/2026" in saved_text and
                      "Dodany napis" in saved_text and
                      "Faktura nr 123/2026" not in saved_text, repr(saved_text))
                check("edytor: zapisana linia",
                      len(check_doc[0].get_drawings()) >= 1,
                      str(len(check_doc[0].get_drawings())))

            status, _, body = call(base + "/api/editor/save", payload={})
            editor_saved_again = json.loads(body)
            check("edytor: drugi zapis nie nadpisuje",
                  editor_saved_again.get("output_name") == "edycja_edytowany_2.pdf",
                  str(editor_saved_again.get("output_name")))

            status, _, body = call(base + "/api/editor/undo", payload={"page": 1})
            undone = json.loads(body)
            undone_texts = [span["text"] for span in undone["page"]["spans"]]
            check("edytor: cofanie przez API", status == 200 and
                  undone.get("undone") is True and "Dodany napis" not in undone_texts,
                  body[:200])

            status, _, body = call(base + "/api/editor/reset", payload={"page": 1})
            reset_page = json.loads(body)
            reset_texts = [span["text"] for span in reset_page["page"]["spans"]]
            check("edytor: reset przez API",
                  status == 200 and "Faktura nr 123/2026" in reset_texts and
                  reset_page["page"]["can_undo"] is False, body[:200])

            logo_path = tmp / "logo-test.png"
            logo_pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
            logo_pixmap.save(logo_path)
            logo_bytes = logo_path.read_bytes()

            status, _, body = call(
                base + "/api/editor/image?name=" + urllib.parse.quote("logo test.png"),
                raw=logo_bytes, content_type="image/png",
            )
            stored_image = json.loads(body)
            check("edytor: obraz przez API", status == 200 and
                  stored_image.get("width") == 40 and stored_image.get("height") == 20,
                  body[:200])
            status, _, body = call(base + "/api/editor/add-image", payload={
                "page": 1, "x": 80, "y": 60, "width": 60, "image": stored_image["id"],
            })
            image_added = json.loads(body)
            check("edytor: wstawianie obrazu przez API",
                  status == 200 and image_added["page"]["can_undo"] is True, body[:200])
            status, _, body = call(base + "/api/editor/add", payload={
                "page": 1, "x": 80, "y": 130, "text": "Z tłem", "font_size": 12,
                "background": True, "background_color": "#ffffff",
                "background_padding": 3,
            })
            background_text = json.loads(body)
            check("edytor: tekst z tłem przez API", status == 200 and
                  "Z tłem" in [span["text"] for span in background_text["page"]["spans"]],
                  body[:200])

            status, _, body = call(base + "/api/editor/save", payload={})
            image_saved = json.loads(body)
            with pymupdf.open(image_saved["output"]) as image_doc:
                check("edytor: obraz w zapisanym PDF",
                      len(image_doc[0].get_images()) >= 1,
                      str(image_doc[0].get_images()))

            status, _, body = call(base + "/api/editor/image?name=zly.png",
                                   raw=b"to nie obraz", content_type="image/png")
            check("edytor: zły obraz odrzucony", status == 400, str(status))
            status, _, body = call(base + "/api/editor/add-image", payload={
                "page": 1, "x": 10, "y": 10, "width": 50, "image": "brak",
            })
            check("edytor: brak obrazu odrzucony", status == 400, str(status))
            status, _, body = call(base + "/api/editor/add-image", payload={
                "page": 1, "x": 10, "y": 10, "width": 1, "image": stored_image["id"],
            })
            check("edytor: zła szerokość obrazu odrzucona", status == 400, str(status))

            element_span = reset_page["page"]["spans"][0]
            element_x = (element_span["bbox"][0] + element_span["bbox"][2]) / 2
            element_y = (element_span["bbox"][1] + element_span["bbox"][3]) / 2
            status, _, body = call(base + "/api/editor/element", payload={
                "page": 1, "x": element_x, "y": element_y,
            })
            found_element = json.loads(body).get("element")
            check("edytor: znaleziony element tekstowy", status == 200 and
                  found_element and found_element.get("kind") == "text", body[:200])
            status, _, body = call(base + "/api/editor/delete-element", payload={
                "page": 1, "kind": "text", "bbox": found_element["bbox"],
            })
            deleted_text = json.loads(body)
            check("edytor: usunięcie tekstu przez API", status == 200 and
                  "Faktura nr 123/2026" not in
                  [span["text"] for span in deleted_text["page"]["spans"]],
                  body[:200])
            status, _, body = call(base + "/api/editor/undo", payload={"page": 1})
            check("edytor: cofnięcie usunięcia",
                  status == 200 and "Faktura nr 123/2026" in
                  [span["text"] for span in json.loads(body)["page"]["spans"]],
                  body[:200])
            status, _, body = call(base + "/api/editor/element", payload={
                "page": 1, "x": 110, "y": 88,
            })
            found_image = json.loads(body).get("element")
            check("edytor: znaleziony obraz", status == 200 and
                  found_image and found_image.get("kind") == "image", body[:200])
            status, _, body = call(base + "/api/editor/delete-element", payload={
                "page": 1, "kind": "image", "bbox": found_image["bbox"],
            })
            check("edytor: usunięcie obrazu przez API", status == 200, body[:200])
            status, _, body = call(base + "/api/editor/delete-element", payload={
                "page": 1, "kind": "link", "bbox": (10, 10, 20, 20),
            })
            check("edytor: zły typ elementu odrzucony", status == 400, str(status))
            status, _, body = call(base + "/api/editor/delete-element", payload={
                "page": 1, "kind": "text",
            })
            check("edytor: brak prostokąta elementu odrzucony", status == 400, str(status))

            status, _, body = call(base + "/api/editor/page", payload={"page": 99})
            check("edytor: zła strona odrzucona", status == 400, str(status))
            status, _, body = call(base + "/api/editor/add", payload={
                "page": 1, "x": 10, "y": 10, "text": "   ",
            })
            check("edytor: pusty tekst odrzucony", status == 400, str(status))
            status, _, body = call(base + "/api/editor/replace", payload={
                "page": 1, "text": "X", "font_size": 12,
            })
            check("edytor: brak prostokąta odrzucony", status == 400, str(status))

            staged_bytes = editor_src.read_bytes()
            status, _, body = call(
                base + "/api/stage?name=" + urllib.parse.quote("z sesji.pdf"),
                raw=staged_bytes, content_type="application/pdf",
            )
            staged_info = json.loads(body)
            check("edytor: plik z sesji przygotowany", status == 200 and
                  staged_info.get("staged") is True, body[:200])
            status, _, body = call(base + "/api/editor/open",
                                   payload={"path": staged_info["path"]})
            staged_opened = json.loads(body)
            check("edytor: otwarcie pliku z sesji", status == 200 and
                  staged_opened.get("staged") is True, body[:200])
            staged_span = staged_opened["page"]["spans"][0]
            status, _, body = call(base + "/api/editor/replace", payload={
                "page": 1, "rect": staged_span["bbox"], "origin": staged_span["origin"],
                "font_size": staged_span["size"], "text": "Z sesji 777/2026",
            })
            check("edytor: podmiana w pliku z sesji", status == 200, str(status))
            status, _, body = call(base + "/api/editor/save", payload={})
            staged_saved = json.loads(body)
            check("edytor: zapis pliku z sesji", status == 200 and
                  staged_saved.get("staged") is True and
                  staged_saved.get("output_name") == "z sesji_edytowany.pdf",
                  body[:200])
            status, headers, body = call(base + "/api/download",
                                         payload={"path": staged_saved["output"]})
            check("edytor: wynik z sesji do pobrania",
                  status == 200 and headers.get("Content-Type") == "application/pdf" and
                  body[:5] == b"%PDF-", str(status))

            status, _, body = call(base + "/api/editor/close", payload={})
            check("edytor: zamknięcie sesji", status == 200, str(status))
            status, _, body = call(base + "/api/editor/page", payload={"page": 1})
            check("edytor: brak sesji po zamknięciu", status == 400, str(status))

            print("[13] probka napisu")
            status, headers, body = call(base + "/api/label-sample", payload={
                "path": str(style_src),
                "options": {"style": "roman", "template": "Strona {n} z {total}"},
                "page": 2,
            })
            check("probka to PNG", status == 200 and body[:8] == b"\x89PNG\r\n\x1a\n", str(status))
            check("etykieta probki",
                  urllib.parse.unquote(headers.get("X-Preview-Label", "")) == "Strona ii z iii",
                  repr(headers.get("X-Preview-Label")))

            status, _, body = call(base + "/api/label-sample", payload={
                "path": str(style_src), "options": {"skip_first": 1}, "page": 1,
            })
            check("probka dla pominiętej strony to blad", status == 400, str(status))

            print("[14] wybor pliku bez Tk i 404")
            status, _, body = call(base + "/api/pick", payload={})
            check("pick bez Tk -> 501", status == 501, str(status))
            status, _, body = call(base + "/api/nieznany", payload={})
            check("nieznany endpoint", status == 404, str(status))

            print("[15] zamkniecie")
            status, _, body = call(base + "/api/quit", payload={})
            check("quit ok", status == 200 and json.loads(body)["ok"] is True)
        finally:
            app.stop()

    print()
    if failures:
        print(f"NIEPOWODZENIA: {failures}")
        return 1
    print("Wszystkie testy serwera przeszły.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
