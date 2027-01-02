"""Tests for the EUR-Lex HTML to Markdown converter."""

import unittest

from pipelines.convert.html_markdown import OMITTED_TABLE, decode_html, html_to_markdown

LEGACY = """<!DOCTYPE HTML><html lang="EN"><head><title>EUR-Lex</title><style>p {}</style></head>
<body><div id="banner"><p>Avis juridique important</p></div><h1>31997D0114</h1>
<div id="TexteOnly"><p><TXT_TE><p>COMMISSION DECISION of 27 November 1996 (97/114/EC)</p>
<p>THE COMMISSION OF THE EUROPEAN COMMUNITIES,</p><p>Whereas:</p>
<p>A. THE FACTUAL BACKGROUND</p><p>(1) The Irish
Government requested &amp; obtained time.</p><p>&gt;TABLE&gt;</p>
<p>- the low telephone density,</p><p>HAS ADOPTED THIS DECISION:</p><p>Article 1</p>
<p>Ireland may postpone.</p><p>Done at Brussels, 27 November 1996.</p>
<p>For the Commission</p><p>Karel VAN MIERT</p><p>Member of the Commission</p></TXT_TE></p></div>
<div><p>Managed by the Publications Office</p></div></body></html>"""


class HtmlMarkdownTest(unittest.TestCase):
    """Structure, tables, encodings and failure."""

    def setUp(self) -> None:
        """Convert the legacy sample."""
        self.result = html_to_markdown(LEGACY.encode())
        self.blocks = self.result.text.rstrip("\n").split("\n\n")

    def test_headings_are_recovered(self) -> None:
        """Only heading-like paragraphs before the closing formula are promoted."""
        self.assertEqual(
            [b for b in self.blocks if b.startswith("#")],
            ["# COMMISSION DECISION of 27 November 1996 (97/114/EC)", "# Whereas:", "# A. THE FACTUAL BACKGROUND", "# HAS ADOPTED THIS DECISION:", "# Article 1"],
        )

    def test_signature_block_stays_text(self) -> None:
        """Commissioner and closing formula follow each other without a heading."""
        self.assertEqual(self.blocks[-3:], ["For the Commission", "Karel VAN MIERT", "Member of the Commission"])

    def test_only_the_text_container_is_kept(self) -> None:
        """Banner, bibliographic header and footer are left out."""
        self.assertTrue(self.blocks[0].startswith("# COMMISSION DECISION of 27"))
        self.assertNotIn("Avis juridique", self.result.text)
        self.assertNotIn("Publications Office", self.result.text)
        self.assertIn("(1) The Irish Government requested & obtained time.", self.blocks)

    def test_missing_table_is_marked(self) -> None:
        """The EUR-Lex placeholder becomes a readable note and is counted."""
        self.assertIn(OMITTED_TABLE, self.blocks)
        self.assertEqual((self.result.omitted_tables, self.result.table_count), (1, 0))

    def test_table_and_headings_of_modern_html(self) -> None:
        """Tables become pipe tables; line breaks and h tags are kept."""
        html = ("<html><body><h2>Fines<br>imposed</h2><p>a<br/>b</p><table><tr><th>Firm</th><th>EUR</th></tr>"
                "<tr><td><p>A|B</p></td><td>1</td></tr><tr><td>C</td></tr></table></body></html>")
        result = html_to_markdown(html.encode())
        self.assertEqual(
            result.text,
            "# Fines imposed\n\na\nb\n\n| Firm | EUR |\n| --- | --- |\n| A\\|B | 1 |\n| C |  |\n",
        )
        self.assertEqual(result.table_count, 1)

    def test_encodings(self) -> None:
        """UTF-8 wins over an unknown declared name; Latin-1 is honoured."""
        head = '<meta content="text/html; charset={}">'
        self.assertIn("Société", decode_html((head.format("UNICODE-1-1-UTF-8") + "Société").encode()))
        self.assertIn("Société", decode_html((head.format("iso-8859-1") + "Société").encode("latin-1")))
        self.assertIn("Société", decode_html("Société".encode("cp1252")))

    def test_empty_document_is_rejected(self) -> None:
        """A page without text raises instead of producing an empty file."""
        with self.assertRaises(ValueError):
            html_to_markdown(b"<html><head><title>x</title></head><body> </body></html>")


if __name__ == "__main__":
    unittest.main()
