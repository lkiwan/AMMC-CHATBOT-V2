"""Rendu d'UNE page de PDF en image JPEG (Étape 59).

POURQUOI : la visionneuse intégrée affiche le PDF dans un cadre
(iframe). Sur iPhone, le lecteur PDF d'iOS dans un cadre ne montre
que la PREMIÈRE page — il ignore le « #page=82 » et ne défile pas.
La parade, côté téléphone : le serveur transforme la page citée en
image (cette fonction) et le panneau montre l'image, avec des
boutons pour tourner les pages une à une. Sur ordinateur, le vrai
PDF reste affiché comme avant.

PyMuPDF ouvre le fichier (déjà présent dans le cache disque de
l'Étape 58), dessine la page demandée à 150 dpi — net sur un écran
de téléphone, sans peser trop lourd — et la rend en JPEG.
"""

from pathlib import Path

try:  # PyMuPDF moderne ; l'ancien nom « fitz » reste accepté.
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf


def render_page_jpeg(
    pdf_path: Path, page_number: int, dpi: int = 150
) -> tuple[bytes, int] | None:
    """Dessine une page d'un PDF et renvoie (image JPEG, nombre de pages).

    « page_number » compte comme les citations : 1 = première page.
    Renvoie None si le fichier est absent ou illisible, ou si la page
    demandée n'existe pas dans ce rapport — l'appelant répond alors
    une erreur honnête au lieu d'une image blanche.
    """
    try:
        doc = pymupdf.open(pdf_path)
    except Exception:
        return None
    try:
        total = doc.page_count
        if page_number < 1 or page_number > total:
            return None
        page = doc.load_page(page_number - 1)
        zoom = dpi / 72.0
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
        return pixmap.tobytes("jpeg", jpg_quality=82), total
    except Exception:
        return None
    finally:
        doc.close()
