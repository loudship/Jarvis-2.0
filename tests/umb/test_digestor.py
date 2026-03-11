from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.umb.digestor import Digestor


class FakeTokenizer:
    def tokenize(self, text):
        return [ord(char) for char in str(text)]

    def detokenize(self, tokens):
        return "".join(chr(int(token)) for token in tokens)


class FakePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def get_text(self) -> str:
        return self._text


class FakeDocument:
    def __init__(self, pages):
        self._pages = list(pages)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def __iter__(self):
        return iter(self._pages)


class DigestorTests(unittest.TestCase):
    def test_chunk_text_uses_512_window_with_50_overlap(self) -> None:
        digestor = Digestor()
        tokenizer = FakeTokenizer()

        chunks = digestor.chunk_text("a" * 700, tokenizer)

        self.assertEqual(2, len(chunks))
        self.assertEqual(512, chunks[0]["token_count"])
        self.assertEqual(238, chunks[1]["token_count"])

    def test_digest_file_splits_markdown_on_headings_and_blank_lines(self) -> None:
        digestor = Digestor()
        tokenizer = FakeTokenizer()

        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "notes.md"
            path.write_text("# One\n\nAlpha\n\n# Two\n\nBeta", encoding="utf-8")
            chunks = digestor.digest_file(path, tokenizer)

        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(0, chunks[0]["section_index"])
        self.assertEqual(1, chunks[1]["section_index"])

    def test_extract_pdf_text_uses_page_get_text(self) -> None:
        digestor = Digestor()
        fake_document = FakeDocument([FakePage("Alpha"), FakePage("Beta")])

        with mock.patch("core.jarvis.umb.digestor.fitz") as fake_fitz:
            fake_fitz.open.return_value = fake_document
            text = digestor._extract_pdf_text(Path("demo.pdf"))

        self.assertEqual("Alpha\nBeta", text)


if __name__ == "__main__":
    unittest.main()
