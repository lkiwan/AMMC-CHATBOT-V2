// La visionneuse de rapports : affiche le PDF via le relais du serveur (api.js pdfUrl), à la page citée par la réponse.

import React, { useEffect, useMemo, useState } from "react";
import { fetchPdfs, pdfPageUrl, pdfUrl } from "../api.js";

const proxied = (url, page) => pdfUrl(url, page);

// Même seuil que l'app (App.jsx) : en dessous de 860 px, on est sur
// téléphone, et la visionneuse passe en mode « pages en images ».
function useIsMobile() {
  const mq = window.matchMedia("(max-width: 860px)");
  const [isMobile, setIsMobile] = useState(() => mq.matches);
  useEffect(() => {
    const onChange = (e) => setIsMobile(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [mq]);
  return isMobile;
}

const cleanLabel = (label) =>
  typeof label === "string" ? label.replace(/,\s*p\.?\s*\d+$/i, "") : "";

export default function PdfViewer({ source, company, year, onClose, onSourceReady }) {
  const [pdfs, setPdfs] = useState([]);
  const [current, setCurrent] = useState(null);
  const [menuOpen, setMenuOpen] = useState(false);
  // Étape 59 — mode téléphone : page courante en image, total, état.
  const isMobile = useIsMobile();
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(null);
  const [imgUrl, setImgUrl] = useState(null);
  const [imgState, setImgState] = useState("idle");
  // Étape 60 — zoom de lecture : la page à 200 % fait défiler le
  // cadre dans les deux sens (les tableaux denses sont illisibles
  // à la largeur du téléphone).
  const [zoomed, setZoomed] = useState(false);

  useEffect(() => {
    fetchPdfs().then(setPdfs).catch(() => setPdfs([]));
  }, []);

  // Nouveau document : on repart de sa page citée.
  useEffect(() => {
    if (current) {
      setPage(current.page || 1);
      setTotal(null);
      setImgUrl(null);
      setImgState("idle");
      setZoomed(false);
    }
  }, [current]);

  // Téléphone : charger l'image de la page courante (le nombre total
  // de pages arrive dans l'en-tête X-Page-Count de la réponse).
  useEffect(() => {
    if (!isMobile || !current) return;
    let cancelled = false;
    setImgState("loading");
    setZoomed(false);
    fetch(pdfPageUrl(current.url, page))
      .then(async (res) => {
        if (!res.ok) throw new Error("page");
        const count = Number(res.headers.get("X-Page-Count")) || null;
        const blob = await res.blob();
        if (cancelled) return;
        setTotal(count);
        setImgUrl((old) => {
          if (old) URL.revokeObjectURL(old);
          return URL.createObjectURL(blob);
        });
        setImgState("ready");
      })
      .catch(() => {
        if (!cancelled) setImgState("error");
      });
    return () => {
      cancelled = true;
    };
  }, [isMobile, current, page]);

  useEffect(() => {
    setCurrent(null);
    setMenuOpen(false);
  }, [company, year]);

  useEffect(() => {
    if (source?.url) {
      setCurrent({ url: source.url, label: source.label || "Document", page: source.page || 1 });
      setMenuOpen(false);
    }
  }, [source]);

  const visiblePdfs = useMemo(
    () =>
      pdfs.filter(
        (p) =>
          (!company || p.company_normalized === company) &&
          (!year || String(p.year) === String(year))
      ),
    [pdfs, company, year]
  );

  const openPdf = (p) => {
    setCurrent({
      url: p.url,
      label: p.company ? `${p.company}${p.year ? ` ${p.year}` : ""}`.trim() : p.stem,
      page: 1,
    });
    setMenuOpen(false);
  };

  return (
    <aside className="pdf-right">
      <div className="pdf-right-head">
        <div className="pdf-right-title-wrap">
          <span className="pdf-right-title">
            {current ? cleanLabel(current.label) : "Visionneuse PDF"}
          </span>
          {current?.page && <span className="pdf-right-page">p.{isMobile ? page : current.page}</span>}
        </div>
        <div className="pdf-right-actions">
          <div className="pdf-picker">
            <button
              className="pdf-picker-btn"
              onClick={() => setMenuOpen((v) => !v)}
              aria-expanded={menuOpen}
              aria-label="Choisir un PDF"
            >
              <svg viewBox="0 0 20 20" fill="none" width="14" height="14">
                <path d="M6 8l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
            {menuOpen && (
              <div className="pdf-picker-menu">
                {visiblePdfs.length === 0 && (
                  <p className="pdf-picker-empty">
                    Aucun PDF indexé{company ? " pour cette entreprise" : ""}.
                  </p>
                )}
                {visiblePdfs.map((p) => (
                  <button key={p.stem} className="pdf-picker-item" onClick={() => openPdf(p)}>
                    <span className="pdf-picker-year">{p.year}</span>
                    <span className="pdf-picker-name">{p.company}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          {current && (
            <a
              className="pdf-ext"
              href={`${current.url}#page=${current.page || 1}`}
              target="_blank"
              rel="noreferrer"
              title="Ouvrir dans un nouvel onglet"
            >
              ↗
            </a>
          )}
          <button className="pdf-close" onClick={onClose} title="Fermer le panneau PDF" aria-label="Fermer le PDF">
            <span className="pdf-close-x">×</span> Fermer
          </button>
        </div>
      </div>

      {current ? (
        isMobile ? (
          <div className="pdf-page-view">
            <div
              className="pdf-page-scroll"
              {...(zoomed ? { "data-no-swipe": "" } : {})}
            >
              {imgState === "error" ? (
                <p className="pdf-page-msg">Page illisible pour le moment — réessayez dans un instant.</p>
              ) : imgUrl ? (
                <img
                  className="pdf-page-img"
                  src={imgUrl}
                  alt={`Page ${page} du rapport`}
                  style={{ width: zoomed ? "200%" : "100%" }}
                  onLoad={() => {
                    // Même contrat que le cadre PDF sur ordinateur :
                    // « la page s'affiche » autorise le pop (Mobile 8).
                    if (current) onSourceReady?.(current);
                  }}
                />
              ) : (
                <p className="pdf-page-msg">Chargement de la page…</p>
              )}
            </div>
            <div className="pdf-page-nav">
              <button
                className="pdf-page-btn"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                ‹ Préc.
              </button>
              <span className="pdf-page-count">
                p.{page}
                {total ? ` / ${total}` : ""}
              </span>
              <button
                className="pdf-page-btn"
                onClick={() => setZoomed((z) => !z)}
                aria-pressed={zoomed}
              >
                {zoomed ? "Réduire" : "Agrandir"}
              </button>
              <button
                className="pdf-page-btn"
                disabled={total ? page >= total : false}
                onClick={() => setPage((p) => p + 1)}
              >
                Suiv. ›
              </button>
            </div>
          </div>
        ) : (
          <iframe
            key={`${current.url}#page=${current.page || 1}`}
            className="pdf-right-frame"
            src={proxied(current.url, current.page)}
            title="Document PDF"
            onLoad={() => {
              // Étape Mobile : « le PDF s'affiche » — c'est ce
              // signal qui autorise le pop sur téléphone (avant,
              // le panneau bougeait sur un PDF encore en train de
              // charger, d'où l'effet sale).
              if (current) onSourceReady?.(current);
            }}
          />
        )
      ) : (
        <div className="pdf-right-empty">
          <div className="pdf-right-empty-icon">
            <svg viewBox="0 0 24 24" fill="none" width="30" height="30">
              <path d="M7 3h7l4 4v14H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round"/>
              <path d="M14 3v4h4M10 12h5M10 15h5M10 9h2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
            </svg>
          </div>
          <p>
            Cliquez sur une <strong>source</strong> dans le chat
            (ex. « ATTIJARIWAFA_BANK, p.12 ») pour afficher la page du rapport ici.
          </p>
          <p className="pdf-right-empty-sub">
            Ou choisissez un rapport via le menu PDFs en haut de ce panneau.
          </p>
        </div>
      )}
    </aside>
  );
}