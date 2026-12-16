// Le chef d'orchestre de l'écran : il décide quoi afficher.
//
// App tient l'état global du site : la page (route), le compte
// connecté, la vue admin ou non, la société et l'année choisies,
// la barre latérale et la visionneuse PDF ouvertes ou fermées, et
// la taille des panneaux (gardée dans le navigateur). Il assemble
// les morceaux : PublicSite pour les visiteurs, Login pour la
// connexion, Sidebar + ChatPanel + PdfViewer pour l'espace de
// travail, AdminDashboard pour l'admin.

import React, { useCallback, useEffect, useRef, useState } from "react";
import { fetchHealth, fetchCompanies, fetchReports, trackEvent } from "./api.js";
import Sidebar from "./components/Sidebar.jsx";
import ChatPanel from "./components/ChatPanel.jsx";
import LogoMark from "./components/Logo.jsx";
import PdfViewer from "./components/PdfViewer.jsx";
import Splitter from "./components/Splitter.jsx";
import Login from "./components/Login.jsx";
import AdminDashboard from "./components/AdminDashboard.jsx";
import PublicRoute from "./components/PublicSite.jsx";
import useEdgeSwipe from "./useEdgeSwipe.js";

const LS_KEY      = "ammc-layout";
const SESSION_KEY = "ae-session";

const clamp = (v, min, max) => Math.min(Math.max(v, min), max);

function loadSizes() {
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (raw) {
      const s = JSON.parse(raw);
      if (typeof s.sidebar === "number" && typeof s.pdf === "number") return s;
    }
  } catch {}
  return { sidebar: 272, pdf: 400 };
}

function loadSession() {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    if (raw) return JSON.parse(raw);
  } catch {}
}

function useIsMobile() {
  const mq = window.matchMedia("(max-width: 860px)");
  const [isMobile, setIsMobile] = useState(() => mq.matches);
  useEffect(() => {
    const on = () => setIsMobile(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [mq]);
  return isMobile;
}

export default function App() {
  // Public marketing/index pages are reachable without an account, so ad
  // reviewers and search crawlers see real content instead of a login form.
  // /app is the private surface and always requires a session.
  const [route, setRoute] = useState(() => {
    if (typeof window === "undefined") return "/app";
    const p = window.location.pathname.replace(/\/$/, "") || "/";
    return p === "/app" ? "/app" : p;
  });

  useEffect(() => {
    const onPop = () => setRoute(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const isPublic = route !== "/app";
  if (isPublic) return <PublicRoute />;

  return <PrivateApp />;
}

function PrivateApp() {
  const [auth, setAuth] = useState(loadSession);
  const [adminView, setAdminView] = useState(false);
  const isMobile = useIsMobile();

  const [health, setHealth]       = useState(null);
  const [companies, setCompanies] = useState([]);
  const [stats, setStats]         = useState(null);
  const [activeCompany, setActiveCompany] = useState(null);
  const [activeYear, setActiveYear]       = useState(null);
  const [sidebarOpen, setSidebarOpen]     = useState(() => !window.matchMedia("(max-width: 860px)").matches);
  const [pdfOpen, setPdfOpen]             = useState(() => !window.matchMedia("(max-width: 860px)").matches);
  const [activeSource, setActiveSource]   = useState(null);
  const [sizes, setSizes]         = useState(loadSizes);
  // Étape Mobile : le « pop » du PDF. Après une réponse qui
  // cite sa source, le panneau PDF entre à ~30 % depuis la
  // droite, ressort, recommence une deuxième fois, puis se
  // cache (la forme montrée par Omar en capture). Deux
  // règles d'Omar : l'animation est DOUCE (une seule courbe
  // propre, voir .pdf-right-wrap.peeking dans styles.css),
  // et elle ne démarre QUE lorsque le PDF s'affiche
  // correctement — la visionneuse reste donc montée en
  // arrière-plan dès qu'une source est chargée, son iframe
  // signale « prêt » (onSourceReady), et le pop attend ce
  // signal (abandon silencieux après 6 s : pas d'animation
  // sur un PDF qui ne s'affiche pas).
  const [peeking, setPeeking] = useState(false);
  const [peekPending, setPeekPending] = useState(false);
  const [pdfReadyKey, setPdfReadyKey] = useState(null);
  const sourceKey = activeSource
    ? `${activeSource.url}#${activeSource.page || 1}`
    : null;
  const requestPdfPeek = useCallback(() => {
    if (!isMobile || pdfOpen) return;
    setPeekPending(true);
  }, [isMobile, pdfOpen]);
  useEffect(() => {
    if (!peekPending) return undefined;
    if (!pdfOpen && pdfReadyKey && pdfReadyKey === sourceKey) {
      setPeekPending(false);
      setPeeking(true);
      return undefined;
    }
    const t = setTimeout(() => setPeekPending(false), 6000);
    return () => clearTimeout(t);
  }, [peekPending, pdfReadyKey, sourceKey, pdfOpen]);

  // Étape 64 — une fois connecté (ou en démo), la page d'accueil ne
  // doit JAMAIS revenir par le geste retour : l'app se comporte
  // comme une app. On garde en permanence une entrée « garde » au
  // sommet de l'historique : chaque retour ferme d'abord ce qui est
  // ouvert (le PDF, puis le menu), puis il est absorbé et la garde
  // est reposée. On ne quitte l'app que par les boutons prévus
  // (déconnexion). Sans session (écran de connexion), pas de garde :
  // le retour reste libre. (Remplace le piège limité au PDF de
  // l'Étape 61.)
  const guardSet = useRef(false);
  useEffect(() => {
    if (!auth) {
      guardSet.current = false;
      return undefined;
    }
    if (!guardSet.current) {
      window.history.pushState({ aeAppGuard: true }, "");
      guardSet.current = true;
    }
    const onPopState = () => {
      if (pdfOpen) {
        setPeeking(false);
        setPeekPending(false);
        setPdfOpen(false);
      } else if (sidebarOpen) {
        setSidebarOpen(false);
      }
      window.history.pushState({ aeAppGuard: true }, "");
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [auth, pdfOpen, sidebarOpen]);

  // Only one side panel may be open at a time. On a phone the menu is a
  // full-screen drawer and the PDF is a full-screen overlay, so showing both
  // at once leaves no chat visible and no obvious way back.
  // Computed from the current state rather than inside an updater, because a
// state updater must stay pure and React may invoke it more than once.
  const toggleSidebar = useCallback(() => {
    const next = !sidebarOpen;
    setSidebarOpen(next);
    if (next && isMobile) setPdfOpen(false);
  }, [sidebarOpen, isMobile]);

  const togglePdf = useCallback(() => {
    setPeeking(false);
    setPeekPending(false);
    const next = !pdfOpen;
    setPdfOpen(next);
    if (next && isMobile) setSidebarOpen(false);
  }, [pdfOpen, isMobile]);

  // Touch-only: swipe in from the left edge toggles the menu, from the right
  // edge toggles the PDF viewer. Swiping back the other way closes an open
  // panel. Progress is "openness" 0 -> 1 so the panels track the finger in
  // both directions instead of snapping.
  // Étape 68 (remplace 63) : quand le PDF est ouvert, AUCUN bord
  // ne répond — ni le gauche (le menu ne doit pas s'ouvrir
  // par-dessus), ni le droit. La page se ferme par son propre
  // glissement : un drag qui part du milieu de l'écran et part
  // vers la droite, la page suit le doigt et sort par la droite.
  // pdfOwnsLeftEdge ne sert plus qu'à garder le menu à zéro
  // pendant que le PDF est là.
  const pdfOwnsLeftEdge = isMobile && pdfOpen;
  const swipe = useEdgeSwipe({
    // Étape 67 — menu ouvert ⇒ le crochet est ÉTEINT : aucun
    // glissement ne répond, on ferme le menu en touchant le chat
    // à côté (le voile), c'est tout.
    enabled: isMobile && !adminView && !!auth && !sidebarOpen,
    startOpen: sidebarOpen,
    endOpen: pdfOpen,
    width: isMobile ? window.innerWidth * 0.82 : 0,
    onToggleStart: toggleSidebar,
    onToggleEnd: togglePdf,
    // Étape 68 — sur la page PDF, le bord gauche ne fait RIEN et
    // le bord droit non plus : la page se ferme par son propre
    // glissement, du milieu vers la droite (middleClose). Le bord
    // droit ne répond que sur le chat (il y ouvre le PDF).
    startEnabled: !pdfOpen,
    endEnabled: !pdfOpen,
    middleClose: pdfOpen,
  });
  const swipeProgress = swipe.progress;

  // "Openness" for each panel: the live drag while a swipe is in flight,
  // otherwise the committed open/closed state.
  const menuOpenness = pdfOwnsLeftEdge
    ? 0
    : swipe.edge === "start"
      ? swipeProgress
      : sidebarOpen
        ? 1
        : 0;
  const pdfOpenness =
    swipe.edge === "end" ? swipeProgress : pdfOpen ? 1 : 0;

  useEffect(() => {
    if (!auth) return;
    fetchHealth().then(setHealth).catch(() => setHealth({ ok: false }));
    fetchCompanies().then(setCompanies).catch(() => setCompanies([]));
    fetchReports().then((r) => setStats(r.total)).catch(() => {});
  }, [auth]);

  useEffect(() => {
    try { localStorage.setItem(LS_KEY, JSON.stringify(sizes)); } catch {}
  }, [sizes]);

  // Un glissement de l'utilisateur interrompt le pop :
  // son geste à lui passe avant l'animation.
  useEffect(() => {
    if (swipe.edge) {
      setPeeking(false);
      setPeekPending(false);
    }
  }, [swipe.edge]);

  useEffect(() => {
    setActiveSource(null);
  }, [activeCompany, activeYear]);

  // Which company a visitor actually opens is the best proxy for what they
  // came to analyse, so it is logged separately from the questions they ask.
  useEffect(() => {
    if (!auth || !activeCompany) return;
    const company = companies.find((c) => c.company_normalized === activeCompany);
    trackEvent("company_select", auth.role, {
      company: company?.company || activeCompany,
      year: activeYear ? String(activeYear) : "",
      sector: company?.sector || "",
    });
    // companies is intentionally excluded: the selection is the trigger, and
    // re-firing when the list loads would log the same choice twice.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auth, activeCompany, activeYear]);

  // One visit per page load, so reloads and anonymous browsing are counted.
  // The session (if any) is already in sessionStorage at mount time.
  useEffect(() => {
    trackEvent("visit", loadSession()?.role || "");
  }, []);

  const handleLogin = (authData) => {
    sessionStorage.setItem(SESSION_KEY, JSON.stringify(authData));
    setAuth(authData);
  };

  const handleLogout = () => {
    trackEvent("logout", auth?.role || "");
    sessionStorage.removeItem(SESSION_KEY);
    setAdminView(false);
    setAuth(null);
    setCompanies([]);
    setStats(null);
    setHealth(null);
    setActiveCompany(null);
    setActiveYear(null);
  };

  if (!auth) return <Login onLogin={handleLogin} />;

  const selectedCompany = companies.find((c) => c.company_normalized === activeCompany);

  // Étape 69 : le panneau signale le couple RÉELLEMENT traité
  // (société nommée dans une question, restauration d'une
  // conversation) — la sélection, donc le haut de l'écran,
  // suit. La sélection affichée est la vérité unique.
  const handlePairSync = (slug, yr, name) => {
    let target = slug;
    if (!target && name) {
      target = companies.find((c) => c.company === name)?.company_normalized || null;
    }
    if (!target) return;
    setActiveCompany(target);
    setActiveYear(yr ? String(yr) : null);
  };

  const sidebarContent = companies.length > 0 ? (
    <Sidebar
      companies={companies}
      active={activeCompany}
      activeYear={activeYear}
      onSelect={(slug) => {
        setActiveCompany(slug);
        setActiveYear(null);
      }}
      onYearSelect={(y) => {
        setActiveYear(y);
        if (isMobile) setSidebarOpen(false);
      }}
    />
  ) : (
    <div className="sidebar-loading">
      <div className="skeleton-line" />
      <div className="skeleton-line short" />
      <div className="skeleton-line" />
      <div className="skeleton-line short" />
    </div>
  );

  return (
    <div className="app">
      {/* Edge affordances: hint where an edge swipe is armed */}
      {isMobile && !sidebarOpen && !pdfOpen && (
        <span className="edge-hint edge-hint-left" aria-hidden="true" />
      )}
      {isMobile && !pdfOpen && (
        <span className="edge-hint edge-hint-right" aria-hidden="true" />
      )}

      {/* ── Topbar ── */}
      <header className="topbar">
        <div className="topbar-left">
          <button
            className="topbar-menu"
            onClick={() => toggleSidebar()}
            aria-label="Toggle sidebar"
          >
            <span /><span /><span />
          </button>
          <div className="brand">
            <LogoMark size={32} />
            <span className="brand-name">AnnualEdge</span>
            <span className="brand-sep" />
            <span className="brand-sub">L'intelligence des rapports annuels</span>
          </div>
        </div>

        <div className="topbar-center">
          {selectedCompany && (
            <div className="topbar-context">
              <span className="topbar-company">{selectedCompany.company}</span>
              {activeYear && <span className="topbar-year">{activeYear}</span>}
            </div>
          )}
        </div>

        <div className="topbar-right">
          {stats && (
            <div className="topbar-stats">
              <Stat label="sociétés" value={companies.length} />
              <Stat label="rapports"   value={stats.rapports} />
              <Stat label="extraits"  value={stats.chunks?.toLocaleString("fr")} />
            </div>
          )}
          <button
            className={`btn-pdf-toggle ${pdfOpen ? "active" : ""}`}
            onClick={() => togglePdf()}
            aria-pressed={pdfOpen}
            title="Show / hide PDF viewer"
          >
            PDF
          </button>
          <StatusBadge health={health} />
          <div className="topbar-user">
            {auth.role === "admin" && (
              <button
                className={`btn-dashboard ${adminView ? "active" : ""}`}
                onClick={() => setAdminView((v) => !v)}
                title="Analytics Dashboard"
              >
                <svg viewBox="0 0 16 16" fill="none" width="13" height="13">
                  <rect x="1" y="9" width="3" height="5" rx=".8" fill="currentColor" opacity=".6"/>
                  <rect x="6" y="5" width="3" height="9" rx=".8" fill="currentColor" opacity=".8"/>
                  <rect x="11" y="1" width="3" height="13" rx=".8" fill="currentColor"/>
                </svg>
                Dashboard
              </button>
            )}
            <span className="topbar-user-role">
              {auth.role === "admin"
                ? "Admin"
                : auth.role === "user"
                  ? (auth.full_name?.split(" ")[0] || "User")
                  : "Demo"}
            </span>
            <button className="btn-logout" onClick={handleLogout} title="Se déconnecter">
              <svg viewBox="0 0 16 16" fill="none" width="14" height="14">
                <path d="M6 2H3a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3M10 11l3-3-3-3M13 8H6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
          </div>
        </div>
      </header>

      <div className="layout">
        {!isMobile && (
          <>
            {/* ── Sidebar (desktop) ── */}
            <div className={`sidebar-wrap ${sidebarOpen ? "open" : "closed"}`}
              style={{ width: sidebarOpen ? sizes.sidebar : 0 }}
            >
              {sidebarContent}
            </div>

            {sidebarOpen && (
              <Splitter
                orientation="vertical"
                onResize={(d) =>
                  setSizes((s) => ({ ...s, sidebar: clamp(s.sidebar + d, 200, 420) }))
                }
              />
            )}
          </>
        )}

        {/* ── Mobile menu (drawer) ── */}
        {/* While a swipe is in flight the drag owns the transform; otherwise fall
            back to the committed state so the panel is never stranded. */}
        {isMobile && (sidebarOpen || (swipe.edge === "start" && swipeProgress > 0)) && (
          <div
            className="mobile-nav"
            role="dialog"
            aria-modal="true"
            style={{ opacity: menuOpenness, pointerEvents: menuOpenness > 0.6 ? "auto" : "none" }}
          >
            <div
              className="mobile-nav-scrim"
              style={{ opacity: menuOpenness }}
              onClick={() => {
                // Ignore the click that ends an edge swipe: the swipe already
                // decided what should happen, and closing here too would make
                // a swipe from the far edge just dismiss this panel.
                if (swipe.shouldSwallowClick) return;
                setSidebarOpen(false);
              }}
            />
            <div
              className="mobile-nav-panel"
              style={{
                transform: `translateX(${(1 - menuOpenness) * -100}%)`,
                transition: swipe.edge === "start" ? "none" : "transform .25s cubic-bezier(.22,1,.36,1)",
              }}
            >
              <div className="mobile-nav-head">
                <LogoMark size={30} />
                <span className="mobile-nav-title">AnnualEdge</span>
                <button
                  className="mobile-nav-close"
                  onClick={() => setSidebarOpen(false)}
                  aria-label="Fermer le menu"
                >
                  <svg viewBox="0 0 16 16" fill="none" width="14" height="14">
                    <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  </svg>
                </button>
              </div>
              {sidebarContent}
            </div>
          </div>
        )}

        {/* ── Chat + PDF viewer ── */}
        <main className="main">
          <ChatPanel
            company={activeCompany}
            companyName={selectedCompany?.company}
            year={activeYear}
            sector={selectedCompany?.sector}
            onOpenSource={setActiveSource}
            isDemo={auth?.role === "demo"}
            userToken={auth?.role === "user" ? auth?.token || "" : ""}
            pdfOpen={pdfOpen}
            onTogglePdf={togglePdf}
            isMobile={isMobile}
            onPdfPeek={requestPdfPeek}
            onPairSync={handlePairSync}
            companiesCount={companies.length}
            companyYears={selectedCompany?.years || []}
          />

          {/* Sur mobile, la visionneuse reste montée (hors
              écran) dès qu'une source est chargée : son PDF se
              charge en arrière-plan, et le pop n'a lieu que
              lorsqu'il s'affiche correctement. */}
          {(!isMobile || pdfOpen || peeking || activeSource || (swipe.edge === "end" && swipeProgress > 0)) && (
            <>
              {!isMobile && (
                <Splitter
                  orientation="vertical"
                  onResize={(d) =>
                    setSizes((s) => ({ ...s, pdf: clamp(s.pdf - d, 280, 980) }))
                  }
                />
              )}
              <div
                className={`pdf-right-wrap${peeking ? " peeking" : ""}`}
                onAnimationEnd={(e) => {
                  if (e.animationName === "pdf-pop-soft") setPeeking(false);
                }}
                style={{
                  width: isMobile ? "100%" : sizes.pdf,
                  // slide in from the right as the finger drags left, and back
                  // out again when the same edge is swiped to dismiss
                  transform:
                    isMobile ? `translateX(${(1 - pdfOpenness) * 100}%)` : undefined,
                  transition:
                    swipe.edge === "end" || peeking
                      ? "none"
                      : "transform .25s cubic-bezier(.22,1,.36,1)",
                  // Pendant le pop, le panneau ne prend pas les
                  // touchers : c'est un signal, pas un écran.
                  pointerEvents: peeking && !pdfOpen ? "none" : undefined,
                  // Fermée et au repos sur mobile, la visionneuse
                  // montée en arrière-plan reste invisible.
                  visibility:
                    isMobile && !pdfOpen && !peeking && swipe.edge !== "end"
                      ? "hidden"
                      : "visible",
                }}
              >
                <PdfViewer
                  source={activeSource}
                  company={activeCompany}
                  year={activeYear}
                  onClose={() => setPdfOpen(false)}
                  onSourceReady={(doc) =>
                    setPdfReadyKey(`${doc.url}#${doc.page || 1}`)
                  }
                />
              </div>
            </>
          )}
        </main>
      </div>

      {adminView && auth.role === "admin" && (
        <AdminDashboard onClose={() => setAdminView(false)} />
      )}
    </div>
  );
}

function Stat({ label, value }) {
  return (
    <div className="topbar-stat">
      <span className="topbar-stat-value">{value ?? "—"}</span>
      <span className="topbar-stat-label">{label}</span>
    </div>
  );
}

function StatusBadge({ health }) {
  const state = health === null ? "pending" : health?.index ? "up" : "down";
  const label = { up: "En ligne", pending: "Connexion…", down: "Hors ligne" }[state];
  return (
    <span className={`status-badge ${state}`}>
      <span className="status-dot" />
      {label}
    </span>
  );
}
