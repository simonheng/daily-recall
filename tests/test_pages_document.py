import pytest

from quiz.notes.pages_document import PagesFormatError, find_entry, read_body_text
from tests.pages_files import compress_block, make_document_iwa, make_text_object, make_zip

HEADER_KIND = 1


def test_paragraphs_are_separated_by_blank_lines():
    assert read_body_text(make_document_iwa("Title\nFirst.\n\n  Second.  \n")) == "Title\n\nFirst.\n\nSecond."


def test_only_the_main_text_is_read():
    objects = make_text_object("Page header", kind=HEADER_KIND) + make_text_object("My notes")

    assert read_body_text(compress_block(objects)) == "My notes"


def test_text_split_over_several_blocks_is_joined():
    long_text = "Ashurbanipal’s library. " * 500
    objects = make_text_object(long_text)
    middle = len(objects) // 2

    document = compress_block(objects[:middle]) + compress_block(objects[middle:])

    assert read_body_text(document) == long_text.strip()


def test_page_breaks_and_image_placeholders_are_dropped():
    assert read_body_text(make_document_iwa("Before\x05\n\ufffc\nAfter\u2028same item")) == (
        "Before\n\nAfter\n\nsame item"
    )


@pytest.mark.parametrize("data", [b"garbage", b"\x00\x05\x00\x00wrong", compress_block(b"\xff\xff")])
def test_damaged_document_raises_a_format_error(data):
    with pytest.raises(PagesFormatError):
        read_body_text(data)


def test_find_entry_ignores_mac_metadata_files():
    archive = make_zip({"__MACOSX/Document.iwa": b"metadata", "Index/Document.iwa": b"document"})

    assert find_entry(archive, "document.iwa") == b"document"
