"""Builds small Pages documents for tests, in the format that quiz/notes/pages_document.py reads."""

import io
import zipfile

import cramjam

from quiz.notes.pages_document import BODY_TEXT_KIND, TEXT_STORAGE_TYPE


def make_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def make_document_iwa(text: str, kind: int = BODY_TEXT_KIND) -> bytes:
    return compress_block(make_text_object(text, kind))


def make_text_object(text: str, kind: int = BODY_TEXT_KIND) -> bytes:
    contents = number_field(1, kind) + bytes_field(3, text.encode())
    part = number_field(1, TEXT_STORAGE_TYPE) + number_field(3, len(contents))
    description = number_field(1, 1) + bytes_field(2, part)
    return encode_number(len(description)) + description + contents


def compress_block(data: bytes) -> bytes:
    block = bytes(cramjam.snappy.compress_raw(data))
    return b"\x00" + len(block).to_bytes(3, "little") + block


def number_field(field_number: int, value: int) -> bytes:
    return encode_number(field_number << 3) + encode_number(value)


def bytes_field(field_number: int, value: bytes) -> bytes:
    return encode_number(field_number << 3 | 2) + encode_number(len(value)) + value


def encode_number(number: int) -> bytes:
    encoded = bytearray()
    while number >= 0b1000_0000:
        encoded.append(number & 0b0111_1111 | 0b1000_0000)
        number >>= 7
    encoded.append(number)
    return bytes(encoded)
