"""Étape 59 — rendu d'une page de PDF en image (visionneuse téléphone).

Sur iPhone, le lecteur PDF d'iOS dans un cadre ne montre que la
première page ; le serveur rend donc la page citée en JPEG. Ces tests
fabriquent un petit PDF de 3 pages avec PyMuPDF et vérifient le
rendu : image JPEG valide, nombre de pages, et refus propres hors
limites.
"""

import pymupdf

from api.pdf_pages import render_page_jpeg


def _make_pdf(tmp_path, pages=3):
    path = tmp_path / "rapport.pdf"
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 72), f"Page {i + 1}")
    doc.save(path)
    doc.close()
    return path


def test_render_middle_page(tmp_path):
    path = _make_pdf(tmp_path)
    out = render_page_jpeg(path, 2)
    assert out is not None
    image, total = out
    assert total == 3
    assert image[:2] == b"\xff\xd8"  # signature JPEG
    assert len(image) > 1000


def test_render_first_and_last(tmp_path):
    path = _make_pdf(tmp_path)
    assert render_page_jpeg(path, 1) is not None
    assert render_page_jpeg(path, 3) is not None


def test_page_out_of_range_returns_none(tmp_path):
    path = _make_pdf(tmp_path)
    assert render_page_jpeg(path, 0) is None
    assert render_page_jpeg(path, 4) is None


def test_missing_file_returns_none(tmp_path):
    assert render_page_jpeg(tmp_path / "absent.pdf", 1) is None


def test_non_pdf_file_returns_none(tmp_path):
    fake = tmp_path / "faux.pdf"
    fake.write_bytes(b"ceci n'est pas un pdf")
    assert render_page_jpeg(fake, 1) is None
