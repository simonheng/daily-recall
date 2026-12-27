"""Turn pasted text or an uploaded notes file into plain text.

Supported files: Markdown and plain text, PDF, and Apple Pages documents.
"""

import io
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from quiz.notes.pages_document import DOCUMENT_ENTRY, PagesFormatError, find_entry, read_body_text

TEXT_EXTENSIONS = {".md", ".markdown", ".txt"}
PDF_EXTENSION = ".pdf"
PAGES_EXTENSION = ".pages"
ZIP_EXTENSION = ".zip"

PREVIEW_PDF_ENTRY = "preview.pdf"
UNREADABLE_PAGES_MESSAGE = (
    "Could not read this Pages document. Is it password protected? "
    "You can also choose File > Export To > PDF in Pages and upload the PDF."
)


class NoteImportError(Exception):
    """Notes could not be imported. The message is meant to be shown to the user."""


class UnsupportedFileError(NoteImportError):
    """The file type is not one we can read."""


class ExtractionError(NoteImportError):
    """The file type is supported, but no text could be read from this file."""


def extract_text(filename: str, data: bytes) -> str:
    """Return the plain text of an uploaded notes file.

    Raises UnsupportedFileError for unknown file types and ExtractionError when the file yields no text.
    """
    extension = Path(filename).suffix.lower()

    if extension in TEXT_EXTENSIONS:
        text = decode_text(data)
    elif extension == PDF_EXTENSION:
        text = extract_pdf_text(data)
    elif extension == PAGES_EXTENSION or is_zipped_pages_document(extension, data):
        text = extract_pages_text(data)
    else:
        raise UnsupportedFileError(
            f"Can't read '{filename}'. Upload a .md, .txt, .pdf or .pages file, or paste the text."
        )

    text = normalize_line_endings(text).strip()
    if not text:
        raise ExtractionError(f"No text found in '{filename}'.")
    return text


def normalize_line_endings(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def decode_text(data: bytes) -> str:
    """Decode a text file. Most files are UTF-8; older ones may be Windows-1252."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def extract_pdf_text(data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        page_texts = [page.extract_text() or "" for page in reader.pages]
    except (PdfReadError, ValueError, OSError) as error:
        raise ExtractionError("This PDF could not be read. Is it damaged or password protected?") from error
    return "\n\n".join(page_texts)


# --- Apple Pages ---------------------------------------------------------------------------------------


def is_zipped_pages_document(extension: str, data: bytes) -> bool:
    """True for a zip that holds a Pages document: browsers upload some of them as "Name.pages.zip"."""
    if extension != ZIP_EXTENSION:
        return False
    return find_entry(data, DOCUMENT_ENTRY) is not None or find_entry(data, PREVIEW_PDF_ENTRY) is not None


def extract_pages_text(data: bytes) -> str:
    """Read a .pages document's own text, or the PDF preview that older versions store inside it."""
    document = find_entry(data, DOCUMENT_ENTRY)
    if document is not None:
        try:
            return read_body_text(document)
        except PagesFormatError as error:
            raise ExtractionError(UNREADABLE_PAGES_MESSAGE) from error

    preview_pdf = find_entry(data, PREVIEW_PDF_ENTRY)
    if preview_pdf is not None:
        return extract_pdf_text(preview_pdf)

    raise ExtractionError(UNREADABLE_PAGES_MESSAGE)
