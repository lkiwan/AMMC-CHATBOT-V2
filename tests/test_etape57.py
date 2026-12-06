"""Étape 57 — le relais PDF doit servir le FICHIER, pas la page AMMC.

Le registre garde l'adresse de la page du document ; le fichier est
accroché dedans (« Pièce jointe »). Ces tests couvrent le résolveur
pur (api/pdf_resolver.py) : les 3 stratégies, les adresses relatives,
les « &amp; » HTML, et les pages sans PDF.
"""

from api.pdf_resolver import extract_pdf_file_url, is_pdf_file_url

PAGE = "https://www.ammc.ma/fr/espace-emetteurs/etats-financiers/cosumar-rfa-2021"

# Forme réelle relevée sur la page COSUMAR 2021 (2026-12-06).
HTML_COSUMAR = """
<html><head><title>Cosumar - RFA 2021</title></head><body>
<table>
<tr><td>Pièce jointe</td>
<td><a href="/sites/default/files/Cosumar_RFA_2021.pdf">Cosumar_RFA_2021.pdf</a> (8.37 Mo)</td></tr>
</table>
</body></html>
"""


def test_strategy1_direct_pdf_link():
    assert (
        extract_pdf_file_url(HTML_COSUMAR, PAGE)
        == "https://www.ammc.ma/sites/default/files/Cosumar_RFA_2021.pdf"
    )


def test_absolute_pdf_link_kept():
    html = '<a href="https://www.ammc.ma/sites/default/files/X.pdf">fichier</a>'
    assert (
        extract_pdf_file_url(html, PAGE)
        == "https://www.ammc.ma/sites/default/files/X.pdf"
    )


def test_strategy2_files_folder_without_pdf_suffix():
    html = '<a href="/sites/default/files/rapport-annuel">voir</a>'
    assert (
        extract_pdf_file_url(html, PAGE)
        == "https://www.ammc.ma/sites/default/files/rapport-annuel"
    )


def test_strategy3_link_after_attachment_label():
    html = (
        "<div>Pièce jointe :</div>"
        '<div><a href="/telecharger?id=42">le document</a></div>'
    )
    assert (
        extract_pdf_file_url(html, PAGE)
        == "https://www.ammc.ma/telecharger?id=42"
    )


def test_ampersand_unescaped():
    html = '<a href="/sites/default/files/A.pdf?x=1&amp;y=2">f</a>'
    assert (
        extract_pdf_file_url(html, PAGE)
        == "https://www.ammc.ma/sites/default/files/A.pdf?x=1&y=2"
    )


def test_page_without_pdf_returns_none():
    html = "<html><body><p>Aucun document ici.</p></body></html>"
    assert extract_pdf_file_url(html, PAGE) is None


def test_empty_html_returns_none():
    assert extract_pdf_file_url("", PAGE) is None


def test_is_pdf_file_url():
    assert is_pdf_file_url("https://www.ammc.ma/sites/default/files/A.pdf")
    assert is_pdf_file_url("https://www.ammc.ma/sites/default/files/A.PDF?page=3")
    assert not is_pdf_file_url(PAGE)
    assert not is_pdf_file_url("https://www.ammc.ma/fr/page?file=a.pdf")
    assert not is_pdf_file_url("")
