"""Read the text of an Apple Pages document directly from the file, without the Pages app.

A .pages document is a zip archive, or a folder, which browsers zip when uploading it. The text is in the
entry "Document.iwa", which is packed in three layers:

1. Blocks compressed with Snappy, each with a 4-byte header: a zero byte and the block's 3-byte length.
2. A list of objects. Each has a short description (its type and length), followed by its contents.
3. Contents in the Protocol Buffers format: numbered fields, each holding a number or some bytes.

Apple does not document this format, so the type and field numbers below come from looking at real files.
"""

import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass

import cramjam

DOCUMENT_ENTRY = "document.iwa"

BLOCK_HEADER_SIZE = 4

# Field numbers in an object's description.
DESCRIPTION_PARTS_FIELD = 2
PART_TYPE_FIELD = 1
PART_LENGTH_FIELD = 3

# The object type that holds text, and its field numbers.
TEXT_STORAGE_TYPE = 2001
TEXT_KIND_FIELD = 1
TEXT_FIELD = 3
# The document's main text; other kinds are headers, footers, footnotes and so on.
BODY_TEXT_KIND = 0

# Pages marks page breaks, images and the like with these characters inside the text.
PLACEHOLDER_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\ufffc]")


class PagesFormatError(Exception):
    """The data is not a Pages document we understand, for example because it is password protected."""


@dataclass
class DocumentObject:
    type_number: int
    contents: bytes


def read_body_text(document_iwa: bytes) -> str:
    """Return the main text from a "Document.iwa" entry, with a blank line between paragraphs."""
    try:
        body_texts = list(_find_body_texts(_decompress_blocks(document_iwa)))
    except (cramjam.DecompressionError, IndexError, KeyError, TypeError, ValueError) as error:
        raise PagesFormatError("The document's contents could not be decoded.") from error
    return _clean_text("\n".join(body_texts))


def find_entry(archive_data: bytes, entry_name: str) -> bytes | None:
    """Return the archive entry with this file name (in any folder, ignoring case), or None.

    Also looks inside nested archives: a zipped upload can hold a .pages file, and a document folder holds
    an Index.zip.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            entries = [name for name in archive.namelist() if not name.startswith("__MACOSX/")]
            for name in entries:
                if name.lower().split("/")[-1] == entry_name:
                    return archive.read(name)
            for name in entries:
                if name.lower().endswith((".pages", "index.zip")):
                    found = find_entry(archive.read(name), entry_name)
                    if found is not None:
                        return found
    except (zipfile.BadZipFile, RuntimeError):
        # Not a zip archive, or an encrypted one.
        return None
    return None


def _decompress_blocks(data: bytes) -> bytes:
    decompressed = bytearray()
    position = 0
    while position < len(data):
        if data[position] != 0:
            raise ValueError("Unexpected block header.")
        block_start = position + BLOCK_HEADER_SIZE
        block_length = int.from_bytes(data[position + 1 : block_start], "little")
        block = data[block_start : block_start + block_length]
        decompressed += bytes(cramjam.snappy.decompress_raw(block))
        position = block_start + block_length
    return bytes(decompressed)


def _find_body_texts(data: bytes) -> Iterator[str]:
    for document_object in _read_objects(data):
        if document_object.type_number != TEXT_STORAGE_TYPE:
            continue
        fields = list(_read_fields(document_object.contents))
        if (TEXT_KIND_FIELD, BODY_TEXT_KIND) in fields:
            text_parts = [value for number, value in fields if number == TEXT_FIELD]
            yield b"".join(text_parts).decode("utf-8")


def _read_objects(data: bytes) -> Iterator[DocumentObject]:
    position = 0
    while position < len(data):
        description_length, position = _read_number(data, position)
        description = data[position : position + description_length]
        position += description_length

        # One description can announce several parts, stored one after the other.
        for field_number, value in _read_fields(description):
            if field_number != DESCRIPTION_PARTS_FIELD:
                continue
            part = dict(_read_fields(value))
            part_end = position + part[PART_LENGTH_FIELD]
            yield DocumentObject(type_number=part[PART_TYPE_FIELD], contents=data[position:part_end])
            position = part_end


def _read_fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    """Yield (field number, value) for each Protocol Buffers field."""
    position = 0
    while position < len(data):
        key, position = _read_number(data, position)
        field_number, value_format = key >> 3, key & 0b111

        if value_format == 0:
            value, position = _read_number(data, position)
            yield field_number, value
            continue

        if value_format == 1:
            length = 8
        elif value_format == 2:
            length, position = _read_number(data, position)
        elif value_format == 5:
            length = 4
        else:
            raise ValueError(f"Unknown value format {value_format}.")
        yield field_number, data[position : position + length]
        position += length


def _read_number(data: bytes, position: int) -> tuple[int, int]:
    """Read a variable-length number: 7 bits per byte, lowest first; the high bit means more bytes follow."""
    number = 0
    shift = 0
    while True:
        byte = data[position]
        position += 1
        number |= (byte & 0b0111_1111) << shift
        shift += 7
        if byte < 0b1000_0000:
            return number, position


def _clean_text(text: str) -> str:
    text = text.replace("\u2028", "\n").replace("\u2029", "\n")
    text = PLACEHOLDER_CHARACTERS.sub("", text)
    paragraphs = [line.strip() for line in text.split("\n")]
    # Pages ends each paragraph with one line break; the app splits notes into sections on blank lines.
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
