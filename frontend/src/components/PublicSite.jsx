// Le site public : la vitrine pour les visiteurs non connectés —
// présentation du service, sociétés couvertes, exemples de
// questions, et les portes vers la connexion et l'inscription.
// Son contenu vient de src/content/site.json et des données
// publiques de src/data/.

import React, { useEffect, useState } from "react";
import { TICKERS, LOGO_URLS } from "../data/logos.js";
import { PUBLIC_INDEX } from "../data/publicIndex.js";
import LegalRoute, { LEGAL_PAGES } from "./LegalSite.jsx";
import LogoMark from "./Logo.jsx";
import SITE from "../content/site.json";

/**
 * Public, crawlable pages.
 *
 * These exist because the app itself sits behind a login: an ad-review
 * crawler only ever sees the login form, which reads as an empty site. These
 * routes give Google and anyone arriving from search real text (sector,
 * ticker, available years, report counts) without needing an account.
 *
 * Data comes from a build-time snapshot (data/publicIndex.js) rather than the
 * API. /api/companies and /api/reports sit behind the API token and the site
 * is currently served from a tunnel, so relying on them would leave these
 * pages blank whenever the backend is unreachable or unauthenticated - which
 * is exactly the case a crawler would hit.
 *
 * Routing is by pathname rather than a router library - there are only three
 * public routes and the app has no router installed.
 */

function slugify(name) {
  return String(name || "")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/**
 * Synchronous by design. The snapshot is bundled, so there is no loading
 * state and the first paint already contains the indexable text.
 */
function usePublicData() {
  return {
    companies: PUBLIC_INDEX.companies,
    reports: PUBLIC_INDEX.totals,
    state: "ready",
  };
}

function head(title, description) {
  useEffect(() => {
    document.title = title;
    const set = (sel, attr, val) => {
      const el = document.querySelector(sel);
      if (el) el.setAttribute(attr, val);
    };
    set('meta[name="description"]', "content", description);
  }, [title, description]);
}

const SITE_URL = "https://www.aivox.website";

function tickerFor(normalized) {
  // Étape 62 : TICKERS et LOGO_URLS sont indexés par nom NORMALISÉ —
  // les interroger avec le nom d'affichage rendait toujours
  // undefined (ni logo ni ticker sur les pages publiques).
  return TICKERS[normalized] || "";
}

// ── One company ────────────────────────────────────────────────────────────
function CompanyPage({ name }) {
  const { companies, reports } = usePublicData();

  const found =
    companies.find((c) => c.slug === name) ||
    companies.find((c) => c.company_normalized === name || slugify(c.company) === name);

  head(
    found ? `${found.company} — rapports annuels | AnnualEdge` : "AnnualEdge",
    found
      ? `Rapports annuels de ${found.company} (${found.sector || "Casablanca Stock Exchange"}) disponibles sur AnnualEdge : ${found.years.join(", ")}.`
      : "AnnualEdge — analyse des rapports annuels des sociétés cotées à la Casablanca Stock Exchange.",
  );

  if (!found) return <PublicShell><NotFound what={name} /></PublicShell>;

  const ticker = tickerFor(found.company_normalized);
  const logo = LOGO_URLS[found.company_normalized];
  const sector = found.sector || "Non classé";
  const years = found.years || [];

  return (
    <PublicShell>
      <article className="pub-company">
        {logo && <img className="pub-company-logo" src={logo} alt={found.company} width="64" height="64" />}

        <h1>{found.company}</h1>
        <p className="pub-company-sub">
          {sector}
          {ticker && <> · Ticker <strong>{ticker}</strong> sur la Bourse de Casablanca</>}
        </p>

        <h2>Rapports annuels disponibles</h2>
        <p>
          AnnualEdge indexe <strong>{years.length}</strong> rapport{years.length > 1 ? "s" : ""}
          {years.length > 1 ? "s" : ""} de {found.company}, couvrant {years.join(", ")}.
          Chaque document est découpé en extraits indexés, ce qui permet d'interroger
          les chiffres clés, les agrégats et le texte du rapport en langage
          naturel.
        </p>
        <ul className="pub-years">
          {years.map((y) => (
            <li key={y}>{y}</li>
          ))}
        </ul>

        <h2>Ce que vous pouvez analyser</h2>
        <p>
          Chiffre d'affaires, résultat net, capacité d'autofinancement, dividendes,
          indicateurs de rentabilité et structure de l'actionnariat, à partir des
          comptes annuels publiés. L'outil répond par synthèse sourcée, chaque
          réponse renvoyant vers la page exacte du rapport.
        </p>

        <h2>À propos d'AnnualEdge</h2>
        <p>
          AnnualEdge est un moteur d'analyse des rapports annuels des sociétés cotées
          à la Bourse de Casablanca. L'index couvre {reports.reports} documents et{" "}
          {companies.length} sociétés réparties en {reports.sectors} secteurs, découpés
          en {reports.chunks.toLocaleString("fr")} extraits indexés pour la recherche.
        </p>

        <div className="pub-cta">
          <a className="pub-cta-btn" href="/app">
            Ouvrir l'application
          </a>
        </div>

      </article>
    </PublicShell>
  );
}

// ── All companies ──────────────────────────────────────────────────────────
function CompaniesPage() {
  const { companies, reports } = usePublicData();

  head(
    "Sociétés cotées indexées | AnnualEdge",
    `Les ${companies.length} sociétés cotées à la Bourse de Casablanca dont les rapports annuels sont indexés sur AnnualEdge, par secteur.`,
  );

  const bySector = {};
  for (const c of companies) {
    const s = c.sector || "Non classé";
    (bySector[s] ||= []).push(c);
  }
  const sectors = Object.keys(bySector).sort((a, b) => bySector[b].length - bySector[a].length);

  return (
    <PublicShell>
      <h1>Sociétés cotées indexées</h1>
      <p className="pub-lede">
        {companies.length} sociétés cotées à la Bourse de Casablanca, réparties en{" "}
        {sectors.length} secteurs, pour {reports.reports} rapports annuels et{" "}
        {reports.chunks.toLocaleString("fr")} extraits indexés. Chaque entrée donne
        accès aux rapports correspondants.
      </p>

      {sectors.map((s) => (
        <section key={s} className="pub-sector">
          <h2>{s} <span className="pub-count">{bySector[s].length}</span></h2>
          <ul className="pub-list">
            {bySector[s].map((c) => (
              <li key={c.company_normalized}>
                <a href={`/company/${slugify(c.company)}`}>{c.company}</a>
                <span className="pub-list-meta">
                  {tickerFor(c.company_normalized) && <code>{tickerFor(c.company_normalized)}</code>}
                  {c.years.length} rapport{c.years.length > 1 ? "s" : ""}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ))}

    </PublicShell>
  );
}

// ── Landing — la « une » du journal financier (Étape 62) ───────────────────
function LandingPage() {
  const { companies, reports } = usePublicData();

  head(
    "AnnualEdge — analyse des rapports annuels de la Bourse de Casablanca",
    `AnnualEdge analyse les rapports annuels des ${companies.length} sociétés cotées à la Bourse de Casablanca. ${reports.reports} documents indexés, réponses sourcées page par page.`,
  );

  // Les secteurs affichés sont calculés depuis l'index réel
  // (les 8 plus gros), jamais écrits à la main.
  const counts = {};
  for (const c of companies) counts[c.sector] = (counts[c.sector] || 0) + 1;
  const topSectors = Object.entries(counts)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 8);

  return (
    <PublicShell>
      <div className="j-dateline">
        <span>
          Bourse de Casablanca
          <span className="j-dateline-extra"> · Rapports annuels officiels</span>
        </span>
        <span>Source : AMMC</span>
        <span>Édition en continu</span>
      </div>

      <div className="j-hero">
        <div>
          <div className="j-kicker">
            {companies.length} sociétés cotées · Une seule question suffit
          </div>
          <h1>
            Chaque chiffre de la Bourse, <em>avec sa page.</em>
          </h1>
          <p className="j-lede">
            AnnualEdge lit les rapports annuels officiels publiés à l'AMMC et
            répond à vos questions en langage simple — le chiffre exact, la
            société, l'année, et la page du rapport où le vérifier. Rien
            d'inventé : si le chiffre n'est pas dans le rapport,
            l'application le dit.
          </p>
          <div className="j-hero-cta">
            <a className="j-btn j-btn-primary" href="/app">
              Poser une question
            </a>
            <a className="j-btn j-btn-ghost" href="/companies">
              Voir les {companies.length} sociétés
            </a>
          </div>
          <p className="j-hero-note">
            Sans inscription pour essayer · 3 questions en mode découverte
          </p>
        </div>

        <div className="j-proof">
          <div className="j-proof-head">
            <span>Exemple réel</span>
            <span>Réponse en 0,8 s</span>
          </div>
          <div className="j-proof-body">
            <p className="j-proof-q">
              « Quel est le résultat net de COSUMAR en 2024 ? »
            </p>
            <p className="j-proof-a">
              <strong>850,3 millions de MAD.</strong>
              <br />
              Chiffre extrait du rapport annuel — base structurée, recopié
              sans calcul du modèle.
            </p>
            <span className="j-src">COSUMAR (2024), p.106</span>
          </div>
          <div className="j-proof-foot">
            Chaque réponse cite sa source. Un clic ouvre le rapport officiel
            à la page exacte.
          </div>
        </div>
      </div>

      <div className="j-figures">
        <div className="j-fig">
          <b>{reports.reports}</b>
          <span>Rapports analysés</span>
        </div>
        <div className="j-fig">
          <b>{companies.length}</b>
          <span>Sociétés cotées</span>
        </div>
        <div className="j-fig">
          <b>{reports.chunks.toLocaleString("fr")}</b>
          <span>Extraits indexés</span>
        </div>
        <div className="j-fig">
          <b>{reports.sectors}</b>
          <span>Secteurs couverts</span>
        </div>
      </div>

      <section className="j-section">
        <div className="j-sec-head">
          <span className="j-sec-no">01</span>
          <h2>Comment ça marche</h2>
        </div>
        <div className="j-steps">
          <div className="j-step">
            <div className="n">1</div>
            <h3>Posez la question</h3>
            <p>
              En français ou en anglais, comme à un analyste : « Compare le
              chiffre d'affaires de COSUMAR et MANAGEM en 2024 ».
            </p>
          </div>
          <div className="j-step">
            <div className="n">2</div>
            <h3>Le chiffre vient de la base</h3>
            <p>
              Les montants sont lus dans les états financiers des rapports
              officiels et recopiés tels quels — les ratios sont calculés
              par le programme, jamais estimés par le modèle.
            </p>
          </div>
          <div className="j-step">
            <div className="n">3</div>
            <h3>Vérifiez à la page près</h3>
            <p>
              Chaque réponse porte sa citation. Ouvrez le rapport officiel à
              la page indiquée et contrôlez le chiffre vous-même.
            </p>
          </div>
        </div>
      </section>

      <section className="j-section">
        <div className="j-sec-head">
          <span className="j-sec-no">02</span>
          <h2>Toute la cote, par secteur</h2>
        </div>
        <div className="j-sectors">
          {topSectors.map(([sector, n]) => (
            <div className="j-srow" key={sector}>
              <span className="nm">{sector}</span>
              <span className="ct">
                {n} société{n > 1 ? "s" : ""}
              </span>
            </div>
          ))}
        </div>
      </section>

      <div className="j-final">
        <div className="j-kicker">Commencer</div>
        <h2>Le prochain chiffre que vous cherchez est déjà dans un rapport.</h2>
        <p>Posez la question — la réponse arrive avec sa page. C'est tout.</p>
        <a className="j-btn j-btn-primary" href="/app">
          Ouvrir l'application
        </a>
      </div>
    </PublicShell>
  );
}

function NotFound({ what }) {
  return (
    <>
      <h1>Introuvable</h1>
      <p className="pub-lede">Aucune société ne correspond à « {what} ».</p>
      <p><a href="/companies">Parcourir l'index des sociétés →</a></p>
    </>
  );
}

function PublicShell({ children }) {
  return (
    <div className="pub">
      <header className="pub-nav">
        <a className="pub-brand" href="/">
          <LogoMark size={30} />
          <span>AnnualEdge</span>
        </a>
        <nav>
          <a href="/companies">Sociétés</a>
          <a href="/about">À propos</a>
          <a href="/contact">Contact</a>
        </nav>
      </header>
      <main className="pub-main">{children}</main>
      <footer className="pub-foot">
        <p>{SITE.siteName} — {SITE.tagline}.</p>
        <p className="pub-foot-links">
          <a href="/privacy">Confidentialité</a> ·{" "}
          <a href="/terms">Conditions</a> ·{" "}
          <a href="/about">À propos</a> ·{" "}
          <a href="/contact">Contact</a> ·{" "}
          <a href="/app">Se connecter</a>
        </p>
      </footer>
    </div>
  );
}

/**
 * Resolves the current path to a public page. Returns null when the path is the
 * app itself, so the logged-in experience is untouched.
 */
export default function PublicRoute() {
  const [path, setPath] = useState(
    () => (typeof window === "undefined" ? "/" : window.location.pathname),
  );

  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const go = (to) => {
    window.history.pushState({}, "", to);
    setPath(to);
    window.scrollTo(0, 0);
  };

  const m = path.match(/^\/company\/([^/]+)\/?$/);
  if (m) return <CompanyPage name={decodeURIComponent(m[1])} />;
  if (/^\/companies\/?$/.test(path)) return <CompaniesPage />;
  if (/^\/?$/.test(path)) return <LandingPage />;
  if (/^\/app\/?$/.test(path)) {
    window.location.replace("/app");
    return null;
  }
  const legal = Object.keys(LEGAL_PAGES).find((k) => LEGAL_PAGES[k].path === path);
  if (legal) return <LegalRoute pageKey={legal} />;
  return (
    <PublicShell>
      <NotFound what={path} />
    </PublicShell>
  );
}