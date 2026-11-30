"""Les visiteurs du site AMMC — les robots qui lisent les pages.

Quatre classes, dans l'ordre du travail :
1. BaseSession — la connexion partagée : polie (pause entre requêtes)
   et tenace (réessaie tout seul quand le réseau casse).
2. AMMCEmitterScraper — lit la liste des émetteurs : toutes les
   sociétés cotées et leur secteur.
3. AMMCCompanyScraper — sur la page d'UNE société, trouve ses
   rapports annuels.
4. AMMCReportScraper — sur la page d'UN document, trouve l'adresse
   directe du fichier PDF.

Bibliothèques : requests (aller chercher les pages), BeautifulSoup
avec lxml (lire le HTML et y chercher les liens), tenacity (les
réessais automatiques de la session).
"""
from __future__ import annotations

import logging
import re
import time

import requests
from bs4 import BeautifulSoup, Tag
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .config import ENDPOINTS, REPORTS, SCRAPER
from .parsers import (
    DocumentType,
    EmitterRecord,
    ReportRecord,
    extract_node_id,
    extract_year_from_text,
    extract_year_from_url,
    is_annual_report,
    make_report_id,
)
from .utils import normalize_company_name, normalize_sector

logger = logging.getLogger(__name__)


# ════════════════════════════════════════════════════════════════════════════
# 1. LA CONNEXION PARTAGÉE
# ════════════════════════════════════════════════════════════════════════════
# Les erreurs de réseau sur lesquelles on a le droit de réessayer :
# connexion coupée, délai dépassé, réponse reçue en morceaux cassés.
_RETRYABLE = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)


class BaseSession:
    """La connexion au site, partagée par tous les visiteurs.

    Deux règles de politesse et de prudence :
    - attendre au moins SCRAPER.delay (1,5 s) entre deux requêtes,
      pour ne pas marteler le site ;
    - si le réseau casse, réessayer tout seul jusqu'à 3 fois,
      en attendant de plus en plus longtemps (tenacity).
    Elle se présente au site avec le nom du projet (User-Agent).
    """

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": SCRAPER.user_agent,
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        self._last_request: float = 0.0

    def _wait(self) -> None:
        """Si la dernière requête est trop récente, dormir le temps
        qu'il manque pour respecter la pause de politesse."""
        elapsed = time.time() - self._last_request
        if elapsed < SCRAPER.delay:
            time.sleep(SCRAPER.delay - elapsed)

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )
    def get(self, url: str, **kwargs) -> requests.Response:
        """Va chercher une adresse (avec la pause et les réessais).
        Si ça casse après 3 essais, l'erreur remonte (reraise)."""
        self._wait()
        try:
            resp = self.session.get(url, timeout=SCRAPER.timeout, **kwargs)
            self._last_request = time.time()
            return resp
        except requests.exceptions.RequestException:
            self._last_request = time.time()
            raise

    def get_soup(self, url: str, **kwargs) -> BeautifulSoup | None:
        """Va chercher une page et la rend DÉCOUPÉE (BeautifulSoup),
        prête à être fouillée. Si la page n'existe pas (404) ou si la
        requête échoue, rend None au lieu de planter : c'est à
        l'appelant de décider quoi faire sans cette page."""
        try:
            resp = self.get(url, **kwargs)
            if resp.status_code == 404:
                logger.debug("404 Not Found: %s", url)
                return None
            resp.raise_for_status()
            return BeautifulSoup(resp.text, "lxml")
        except requests.exceptions.HTTPError as e:
            logger.warning("HTTP error %s for %s", e, url)
            return None
        except requests.exceptions.RequestException as e:
            logger.error("Request failed for %s: %s", url, e)
            return None  # Don't propagate - let caller handle gracefully


# ════════════════════════════════════════════════════════════════════════════
# 2. LA LISTE DES SOCIÉTÉS
# ════════════════════════════════════════════════════════════════════════════
class AMMCEmitterScraper:
    """Lit la liste des émetteurs de l'AMMC, page après page.

    La liste est un tableau HTML : chaque ligne donne le nom de la
    société (un lien avec son numéro) et son secteur. Résultat :
    une fiche EmitterRecord par société.
    """

    BASE_URL = SCRAPER.base_url
    LIST_PATH = ENDPOINTS.emitters_list

    def __init__(self, session: BaseSession | None = None) -> None:
        self.session = session or BaseSession()

    def _list_url(self, page: int) -> str:
        return f"{self.BASE_URL}{self.LIST_PATH}?page={page}"

    def _parse_page(self, soup: BeautifulSoup) -> list[EmitterRecord]:
        """Extrait les sociétés d'UNE page de la liste.

        On cherche les liens dont l'adresse contient le numéro de la
        société ; le nom est le texte du lien ; le secteur se lit
        dans la même ligne du tableau. Un numéro déjà vu est sauté
        (pas de doublon)."""
        records: list[EmitterRecord] = []

        # The emitters list is an HTML table; find all rows with a link
        # that matches the pattern /fr/espace-emetteurs/liste-des-emetteurs/{id}
        links = soup.find_all("a", href=re.compile(r"/liste-des-emetteurs/\d+"))
        seen_ids: set[str] = set()

        for link in links:
            href: str = link.get("href", "")
            node_id = extract_node_id(href)
            if not node_id or node_id in seen_ids:
                continue
            seen_ids.add(node_id)

            company_name = link.get_text(strip=True)
            if not company_name:
                continue

            # Sector: look in the same table row <tr>
            sector = self._extract_sector_from_row(link)

            ammc_url = f"{self.BASE_URL}{href}"

            records.append(EmitterRecord(
                company_id=node_id,
                company_name=company_name,
                company_name_original=company_name,
                company_name_normalized=normalize_company_name(company_name),
                sector=sector,
                sector_normalized=normalize_sector(sector),
                ammc_url=ammc_url,
            ))

        return records

    @staticmethod
    def _extract_sector_from_row(link_tag: Tag) -> str:
        """Lit le secteur dans la ligne du tableau de la société.
        La mise en page observée : [vide | nom | secteur | date],
        donc le secteur est la 3e case. Plans de secours si la
        page change : la 2e case, puis une balise <em>."""
        tr = link_tag.find_parent("tr")
        if not tr:
            return ""

        tds = tr.find_all("td")

        # Primary: sector is in td[2] (4-column layout: icon | name | sector | date)
        if len(tds) >= 3:
            sector_text = tds[2].get_text(strip=True)
            if sector_text and sector_text != link_tag.get_text(strip=True):
                return sector_text

        # Fallback for 3-column layout (name | sector | date)
        if len(tds) >= 2:
            sector_text = tds[1].get_text(strip=True)
            if sector_text and sector_text != link_tag.get_text(strip=True):
                return sector_text

        # Last resort: <em> tag
        em = tr.find("em")
        if em:
            return em.get_text(strip=True)

        return ""

    def _get_last_page(self, soup: BeautifulSoup) -> int:
        """Trouve le numéro de la dernière page de la liste, en
        lisant les liens de pagination (« Dernière page », ou le
        plus grand numéro de page présent)."""
        # Look for "Dernière page" or the highest page link
        last_link = soup.find("a", title=re.compile(r"derni.re|last", re.I))
        if last_link:
            href = last_link.get("href", "")
            m = re.search(r"[?&]page=(\d+)", href)
            if m:
                return int(m.group(1))

        # Fallback: find all page links and take max
        page_links = soup.find_all("a", href=re.compile(r"[?&]page=\d+"))
        pages = []
        for a in page_links:
            m = re.search(r"[?&]page=(\d+)", a.get("href", ""))
            if m:
                pages.append(int(m.group(1)))
        return max(pages) if pages else 0

    def scrape_all(
        self,
        sector_filter: str | None = None,
        company_filter: str | None = None,
    ) -> list[EmitterRecord]:
        """Le travail complet : page 0 d'abord (pour découvrir
        combien il y a de pages), puis toutes les suivantes.
        À la fin, on peut ne garder qu'un secteur ou qu'une société
        (les filtres, optionnels)."""
        logger.info("Starting emitters list scrape")

        # Fetch page 0 to discover total pages
        url0 = self._list_url(0)
        soup0 = self.session.get_soup(url0)
        if not soup0:
            logger.error("Failed to fetch emitters list page 0")
            return []

        last_page = self._get_last_page(soup0)
        logger.info("Emitters list: %d pages total (0 to %d)", last_page + 1, last_page)

        all_records: list[EmitterRecord] = []

        # Parse page 0
        records = self._parse_page(soup0)
        all_records.extend(records)
        logger.info("Page 0: %d emitters found", len(records))

        # Fetch remaining pages
        for page in range(1, last_page + 1):
            url = self._list_url(page)
            logger.debug("Fetching emitters page %d: %s", page, url)
            soup = self.session.get_soup(url)
            if not soup:
                logger.warning("Failed to fetch emitters page %d", page)
                continue
            records = self._parse_page(soup)
            all_records.extend(records)
            logger.debug("Page %d: %d emitters", page, len(records))

        logger.info("Emitters list scrape complete: %d total", len(all_records))

        # Apply filters
        if sector_filter:
            sector_lower = sector_filter.lower()
            all_records = [r for r in all_records if sector_lower in r.sector.lower()]
            logger.info("After sector filter '%s': %d companies", sector_filter, len(all_records))

        if company_filter:
            company_lower = company_filter.lower()
            all_records = [r for r in all_records if company_lower in r.company_name.lower()]
            logger.info("After company filter '%s': %d companies", company_filter, len(all_records))

        return all_records


# ════════════════════════════════════════════════════════════════════════════
# 3. LES RAPPORTS D'UNE SOCIÉTÉ
# ════════════════════════════════════════════════════════════════════════════
class AMMCCompanyScraper:
    """Sur la page d'UNE société, trouve ses rapports annuels.

    La page liste tous ses documents financiers ; on garde les liens
    « etats-financiers », on lit l'année de chaque document, on
    classe son type (annuel / semestriel / autre) avec les règles
    de parsers.is_annual_report, et on fabrique une fiche
    ReportRecord par document. Seuls les annuels sont rendus.
    """

    BASE_URL = SCRAPER.base_url

    def __init__(self, session: BaseSession | None = None) -> None:
        self.session = session or BaseSession()

    def get_annual_reports(self, emitter: EmitterRecord) -> list[ReportRecord]:
        """Va sur la page de la société et rend ses rapports
        annuels. Page illisible -> liste vide, pas de plantage."""
        soup = self.session.get_soup(emitter.ammc_url)
        if not soup:
            logger.warning("Could not fetch emitter page for %s", emitter.company_name)
            return []

        reports = self._extract_document_links(soup, emitter)
        annual = [r for r in reports if r.document_type == DocumentType.ANNUAL_REPORT]

        logger.info(
            "%s: found %d documents, %d annual reports",
            emitter.company_name, len(reports), len(annual),
        )
        return annual

    def _extract_document_links(
        self, soup: BeautifulSoup, emitter: EmitterRecord
    ) -> list[ReportRecord]:
        """Extrait tous les liens de documents de la page.

        Pour chaque lien : pas de doublon (adresse déjà vue = sauté) ;
        l'année est cherchée dans l'adresse, sinon dans le texte du
        lien, sinon dans le texte autour — sans année, le document
        est abandonné ; le type est décidé par is_annual_report sur
        l'adresse + le texte réunis."""
        records: list[ReportRecord] = []
        seen_urls: set[str] = set()

        # Strategy 1: Find all links matching the etats-financiers pattern
        doc_links = soup.find_all(
            "a", href=re.compile(r"/etats-financiers/", re.I)
        )

        for link in doc_links:
            href: str = link.get("href", "")
            if not href:
                continue

            # Make absolute URL
            if href.startswith("/"):
                full_url = self.BASE_URL + href
            else:
                full_url = href

            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            link_text = link.get_text(strip=True)
            year = extract_year_from_url(href) or extract_year_from_text(link_text)
            if not year:
                # Try to get year from parent text
                parent = link.parent
                if parent:
                    parent_text = parent.get_text()
                    year = extract_year_from_text(parent_text)

            if not year:
                logger.debug("Could not extract year from: %s / %s", href, link_text)
                continue

            # Determine document type from URL slug and link text
            combined = href + " " + link_text
            if is_annual_report(combined):
                doc_type = DocumentType.ANNUAL_REPORT
            elif REPORTS.semester_slug_marker in href.lower() or "semestr" in combined.lower():
                doc_type = DocumentType.SEMESTER_REPORT
            else:
                doc_type = DocumentType.OTHER

            report = ReportRecord(
                report_id=make_report_id(emitter.company_id, year),
                company_id=emitter.company_id,
                company_name=emitter.company_name_original,
                company_name_normalized=emitter.company_name_normalized,
                sector=emitter.sector,
                year=year,
                document_type=doc_type,
                title=link_text or f"{emitter.company_name} - {year}",
                source_url=full_url,
            )
            records.append(report)

        # Strategy 2: Fallback – find a table/list section labeled "Etats financiers"
        if not records:
            records = self._fallback_extract(soup, emitter)

        return records

    def _fallback_extract(
        self, soup: BeautifulSoup, emitter: EmitterRecord
    ) -> list[ReportRecord]:
        """Plan B si la méthode principale n'a rien trouvé :
        reparcourir TOUS les liens de la page et ne garder que
        ceux qui parlent d'états financiers annuels avec une année."""
        records: list[ReportRecord] = []
        # Match any link containing the company slug or year pattern
        all_links = soup.find_all("a", href=True)
        for link in all_links:
            href = link.get("href", "")
            text = link.get_text(strip=True)
            if "etats-financiers" not in href.lower():
                continue
            combined = href + " " + text
            year = extract_year_from_url(href) or extract_year_from_text(text)
            if not year:
                continue
            if is_annual_report(combined):
                full_url = (self.BASE_URL + href) if href.startswith("/") else href
                records.append(ReportRecord(
                    report_id=make_report_id(emitter.company_id, year),
                    company_id=emitter.company_id,
                    company_name=emitter.company_name_original,
                    company_name_normalized=emitter.company_name_normalized,
                    sector=emitter.sector,
                    year=year,
                    document_type=DocumentType.ANNUAL_REPORT,
                    title=text or f"{emitter.company_name} - RFA {year}",
                    source_url=full_url,
                ))
        return records


# ════════════════════════════════════════════════════════════════════════════
# 4. L'ADRESSE DIRECTE DU PDF
# ════════════════════════════════════════════════════════════════════════════
class AMMCReportScraper:
    """Sur la page d'UN document, trouve l'adresse directe du PDF.

    La fiche du rapport connaît l'adresse de la PAGE du document ;
    le téléchargement a besoin de l'adresse du FICHIER. Ce visiteur
    fait le pont entre les deux."""

    BASE_URL = SCRAPER.base_url

    def __init__(self, session: BaseSession | None = None) -> None:
        self.session = session or BaseSession()

    def resolve_pdf_url(self, report: ReportRecord) -> str | None:
        """Va sur la page du document et rend l'adresse complète
        du PDF. Aucun lien trouvé -> None."""
        soup = self.session.get_soup(report.source_url)
        if not soup:
            logger.warning("Could not fetch document page: %s", report.source_url)
            return None

        pdf_url = self._extract_pdf_link(soup)
        if pdf_url:
            logger.debug("PDF found for %s %s: %s", report.company_name, report.year, pdf_url)
        else:
            logger.warning(
                "No PDF link found on page: %s (company=%s year=%d)",
                report.source_url, report.company_name, report.year,
            )
        return pdf_url

    def _extract_pdf_link(self, soup: BeautifulSoup) -> str | None:
        """Cherche le lien du PDF par 3 stratégies, dans l'ordre :
        1. un lien dont l'adresse finit par « .pdf » ;
        2. un lien vers « /sites/default/files/ » (le dossier des
           fichiers du site) ;
        3. le lien qui suit un texte « Pièce jointe » / « Fichier »."""
        # Strategy 1: direct href ending in .pdf
        pdf_links = soup.find_all("a", href=re.compile(r"\.pdf$", re.I))
        if pdf_links:
            href = pdf_links[0].get("href", "")
            return self._make_absolute(href)

        # Strategy 2: href containing /sites/default/files/
        file_links = soup.find_all("a", href=re.compile(r"/sites/default/files/", re.I))
        if file_links:
            href = file_links[0].get("href", "")
            return self._make_absolute(href)

        # Strategy 3: look for a "Pièce jointe" or attachment section
        attachment_section = soup.find(
            string=re.compile(r"pi.ce\s+jointe|attachment|fichier", re.I)
        )
        if attachment_section:
            parent = attachment_section.find_parent()
            if parent:
                link = parent.find_next("a", href=True)
                if link:
                    href = link.get("href", "")
                    if href:
                        return self._make_absolute(href)

        return None

    def _make_absolute(self, href: str) -> str:
        """Transforme une adresse relative (« /sites/... ») en
        adresse complète en ajoutant l'adresse du site devant.
        Une adresse déjà complète ne change pas."""
        if href.startswith("http"):
            return href
        if href.startswith("/"):
            return self.BASE_URL + href
        return href

    def resolve_all(self, reports: list[ReportRecord]) -> list[ReportRecord]:
        """Trouve l'adresse du PDF pour toute une liste de rapports.
        Ceux qui ont déjà leur adresse sont sautés."""
        for report in reports:
            if report.document_url:
                continue  # already resolved
            pdf_url = self.resolve_pdf_url(report)
            if pdf_url:
                report.document_url = pdf_url
        return reports
