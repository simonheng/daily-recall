import io

import pytest
from pypdf import PdfWriter

from quiz.notes import importers
from quiz.notes.importers import ExtractionError, NoteImportError, UnsupportedFileError, extract_text
from tests.pages_files import make_document_iwa, make_zip


def make_blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_markdown_is_decoded_and_trimmed():
    assert extract_text("notes.md", b"\n# Book I\r\nVirtue is enough.\n\n") == "# Book I\nVirtue is enough."


def test_text_file_with_byte_order_mark():
    assert extract_text("notes.TXT", "﻿Plato".encode()) == "Plato"


def test_text_file_in_windows_encoding():
    assert extract_text("notes.txt", "Descartes, café".encode("cp1252")) == "Descartes, café"


def test_unsupported_file_type():
    with pytest.raises(UnsupportedFileError, match="notes.docx"):
        extract_text("notes.docx", b"anything")


def test_all_errors_share_a_base_class():
    assert issubclass(UnsupportedFileError, NoteImportError)
    assert issubclass(ExtractionError, NoteImportError)


def test_empty_text_file_is_an_error():
    with pytest.raises(ExtractionError, match="No text"):
        extract_text("notes.md", b"   \n  ")


def test_broken_pdf_is_an_error():
    with pytest.raises(ExtractionError, match="PDF"):
        extract_text("notes.pdf", b"not a pdf at all")


def test_pdf_without_text_is_an_error():
    with pytest.raises(ExtractionError, match="No text"):
        extract_text("scan.pdf", make_blank_pdf())


def test_pdf_text_is_extracted(monkeypatch):
    monkeypatch.setattr(importers, "extract_pdf_text", lambda data: "Text from the PDF")
    assert extract_text("notes.pdf", make_blank_pdf()) == "Text from the PDF"


NOTES_IWA = make_document_iwa("Assyria\nAshur was a small town.")
NOTES_TEXT = "Assyria\n\nAshur was a small town."


@pytest.mark.parametrize(
    ("filename", "upload"),
    [
        ("Notes.pages", make_zip({"Index/Document.iwa": NOTES_IWA})),
        # A document saved as a folder: the browser zips the folder.
        (
            "Notes.pages.zip",
            make_zip({"Notes.pages/Index.zip": make_zip({"Index/Document.iwa": NOTES_IWA})}),
        ),
        # A document saved as a single file, zipped by the browser.
        ("Notes.pages.zip", make_zip({"Notes.pages": make_zip({"Index/Document.iwa": NOTES_IWA})})),
    ],
    ids=["single file", "zipped folder", "zipped file"],
)
def test_pages_document_is_read_in_every_form_a_browser_uploads(filename, upload):
    assert extract_text(filename, upload) == NOTES_TEXT


def test_older_pages_document_is_read_from_its_preview_pdf(monkeypatch):
    monkeypatch.setattr(importers, "extract_pdf_text", lambda data: f"Text of {data.decode()}")
    upload = make_zip({"index.xml.gz": b"...", "QuickLook/Preview.pdf": b"the preview"})

    assert extract_text("Notes.pages", upload) == "Text of the preview"


@pytest.mark.parametrize(
    "upload",
    [b"garbage", make_zip({"Index/Other.iwa": b""}), make_zip({"Index/Document.iwa": b"garbage"})],
    ids=["not a zip", "no document inside", "unreadable document"],
)
def test_unreadable_pages_document_suggests_a_pdf(upload):
    with pytest.raises(ExtractionError, match="Export To > PDF"):
        extract_text("Notes.pages", upload)


def test_other_zip_files_are_not_supported():
    upload = make_zip({"chapter1.md": b"# Notes", "chapter2.md": b"# More"})

    with pytest.raises(UnsupportedFileError):
        extract_text("notes.zip", upload)
