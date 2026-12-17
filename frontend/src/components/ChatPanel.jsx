// Le panneau de conversation : là où l'utilisateur pose ses questions.
//
// Il envoie la question (avec l'historique, les filtres société /
// année / rapport, et le jeton du compte quand il y en a un) vers
// /api/chat/stream et affiche la réponse MOT À MOT pendant qu'elle
// arrive (SSE). Les sources s'affichent sous la réponse ; cliquer
// une source ouvre le PDF à la bonne page dans la visionneuse.
// Le compteur de quota restant vient du serveur — c'est lui qui
// fait foi, pas le navigateur.

import React, { useEffect, useRef, useState } from "react";
import { deleteHistory, deleteHistoryItem, fetchHealth, fetchHistory, fetchMe, fetchSuggestions, pdfUrl, sendChatStream, trackEvent } from "../api.js";
import Markdown from "./Markdown.jsx";
import LogoMark from "./Logo.jsx";

const LS_KEY       = "ammc-qa-history";
const MAX_HISTORY  = 20;
const DEMO_MSG_KEY   = "ae-demo-msgs";
const DEMO_MSG_LIMIT = 5;

function getDemoMsgsUsed() {
  return parseInt(localStorage.getItem(DEMO_MSG_KEY) || "0", 10);
}

// Retrouve la source que la réponse cite EN PREMIER : les citations
// du texte ont la forme « (COSUMAR 2021, p.84) », et chaque source
// porte un label « COSUMAR, p.84 » plus sa page. Cette source est
// ensuite coloriée et son PDF s'ouvre tout seul à la bonne page.
function findCitedSource(text, sources) {
  if (!text || !sources?.length) return null;
  const re = /\(([^()]+?),\s*p\.(\d+)\)/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const page = parseInt(m[2], 10);
    const who = m[1].replace(/\d{4}/g, "").trim().toUpperCase().split(" ")[0];
    const hit = sources.find(
      (s) =>
        s?.page === page &&
        (!who || (s.label || "").toUpperCase().includes(who))
    );
    if (hit) return hit;
  }
  // Secours : citation courte « (p.84) » (réponses tableaux).
  const short = /\(p\.(\d+)\)/.exec(text);
  if (short) {
    const page = parseInt(short[1], 10);
    return sources.find((s) => s?.page === page) || null;
  }
  return null;
}

// Pliage simple côté navigateur (minuscules, sans accents) pour
// comparer le texte tapé et les anciennes questions.
function foldFr(s) {
  return (s || "")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
}

// ── Étape Conversations : l'historique devient de vraies
// conversations (une entrée par conversation, fil complet).

// L'identifiant d'une conversation, généré par le client et
// envoyé avec chaque question : le serveur s'en sert pour
// mettre à jour LA ligne de la conversation au lieu d'empiler
// une ligne par échange.
function newConversationId() {
  if (crypto?.randomUUID) return crypto.randomUUID();
  return `c-${Date.now()}-${Math.floor(Math.random() * 1e9)}`;
}

// ── Étape 69 : une conversation par couple société + année.
// La clé d'un couple, depuis le nom AFFICHÉ et l'année (les
// deux côtés — sélection et réponse du serveur — parlent en
// noms affichés). Sans société : le couple « libre ».
function pairKeyOf(name, yr) {
  return `${foldFr(name || "")}|${yr || ""}`;
}

// L'identifiant DÉTERMINISTE de la conversation d'un couple :
// même calcul partout, donc le serveur, le téléphone et le PC
// retombent sur la même conversation. Le #génération sert le
// bouton « Nouvelle conversation » : il démarre un fil neuf
// pour le même couple, l'ancien reste dans l'historique.
function pairConversationId(name, yr, gen) {
  const slug =
    foldFr(name || "libre").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "libre";
  return `pair:${slug}:${yr || "toutes"}#${gen || 0}`;
}

// La clé stable d'un élément de la liste (serveur : son id ;
// local : l'identifiant de conversation ; ancien : l'horodatage).
function historyKey(item) {
  return item.id ?? item.conversationId ?? `t-${item.timestamp}`;
}

// Le titre d'une conversation : sa première question.
function historyTitle(item) {
  const first = item.thread?.find((m) => m.role === "user")?.content || item.question || "";
  return first.length > 90 ? first.slice(0, 90) + "…" : first;
}

// Le jour d'un élément, pour grouper la liste comme les
// autres chatbots : « Aujourd'hui », « Hier », « 12 novembre ».
function historyDayLabel(ts) {
  const d = new Date(ts);
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return "Aujourd'hui";
  const yest = new Date(now);
  yest.setDate(now.getDate() - 1);
  if (d.toDateString() === yest.toDateString()) return "Hier";
  return d.toLocaleDateString("fr-FR", { day: "numeric", month: "long" });
}

// L'heure d'un élément (« 15:07 »), affichée dans sa ligne.
function historyTime(ts) {
  return new Date(ts).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
}

// Le nombre d'échanges d'une conversation (ses questions).
function exchangeCount(item) {
  if (!item.thread?.length) return 1;
  return Math.max(1, item.thread.filter((m) => m.role === "user").length);
}

// La société d'une réponse, lue dans le libellé de sa première
// source (« COSUMAR (2024), p.106 » → « COSUMAR ») — sert quand
// aucune société n'est sélectionnée dans la barre latérale :
// l'entrée de conversation garde ainsi son badge.
function companyFromSources(sources) {
  for (const s of sources || []) {
    const name = (s?.label || "").replace(/\s*(\(\d{4}\)\s*)?,\s*p\.\d+\s*$/, "").trim();
    if (name) return name;
  }
  return null;
}

// Mots-outils : ils ne disent rien sur le sujet d'une question.
const QUERY_STOP = new Set([
  "quel", "quelle", "quels", "quelles", "est", "sont", "le", "la",
  "les", "de", "du", "des", "en", "au", "aux", "et", "pour", "sur",
  "par", "dans", "qui", "que", "quoi", "comment", "donne", "moi",
  "donner", "affiche", "montre", "presente",
]);

// Marques d'une NON-réponse : une question dont la réponse était
// un refus ou un échec ne doit JAMAIS être re-proposée en
// suggestion (vu en vrai : « Quel est le cours de l'action… »,
// sans réponse possible, revenait dans les suggestions).
const NON_ANSWERS = [
  "aucun passage pertinent", "n est pas indique", "pas pu generer",
  "l information demandee n est pas presente", "ne comporte pas le montant",
  "n apparait pas", "ne mentionne pas", "aucune donnee",
  "i m sorry", "l api a retourne une reponse vide",
  "index introuvable", "aucun passage pertinent trouve",
];

function wasAnswered(answer) {
  if (!answer) return true;
  const a = foldFr(answer).replace(/['’]/g, " ").slice(0, 300);
  return !NON_ANSWERS.some((m) => a.includes(m));
}

// Mots génériques des noms de sociétés (ne désignent personne).
const NAME_STOP = new Set([
  "societe", "maroc", "bank", "banque", "capital", "holding",
  "groupe", "group", "compagnie", "industries", "international",
]);

// Exemples affichés à l'accueil du chat : une question COMPLÈTE par
// type de réponse (société + indicateur + année), cliquable. Ils
// apprennent le bon format à l'utilisateur, et chacun déclenche la
// voie qu'il illustre : chiffre direct, tableau complet servi depuis
// la base, ou réponse rédigée avec sources.
function buildExamples(company, year, isBank) {
  return [
    {
      tag: "Chiffre direct",
      q: isBank
        ? `Quel est le produit net bancaire de ${company} en ${year} ?`
        : `Quel est le chiffre d'affaires de ${company} en ${year} ?`,
    },
    {
      tag: "Tableau complet",
      q: `Donne-moi le tableau de flux de trésorerie de ${company} en ${year}`,
    },
    {
      tag: "Réponse rédigée",
      // La présentation ouvre chaque rapport annuel : la réponse
      // existe toujours dans le texte. (Un exemple « risques » a
      // été retiré : le rapport COSUMAR 2021 n'a pas de section
      // risques — l'exemple promettait une donnée absente.)
      q: `Présente-moi ${company} à partir de son rapport ${year}`,
    },
  ];
}

function useAutoGrow() {
  const ref = useRef(null);
  const grow = () => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 160) + "px";
  };
  return [ref, grow];
}

function loadHistory() {
  try {
    const raw = localStorage.getItem(LS_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

export default function ChatPanel({ company, companyName, year, sector, onOpenSource, isDemo, userToken = "", pdfOpen, onTogglePdf, isMobile = false, onPdfPeek, onPairSync, companiesCount = 0, companyYears = [] }) {
  const [messages, setMessages] = useState([]);
  // Étape 73 : le badge « En ligne » reflète /api/health —
  // avant, il était codé en dur et mentait serveur éteint.
  const [online, setOnline] = useState(true);
  useEffect(() => {
    let cancelled = false;
    const check = () => fetchHealth()
      .then((h) => { if (!cancelled) setOnline(Boolean(h?.ok)); })
      .catch(() => { if (!cancelled) setOnline(false); });
    check();
    const t = setInterval(check, 60000);
    return () => { cancelled = true; clearInterval(t); };
  }, []);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [textRef, grow] = useAutoGrow();
  const bottomRef = useRef(null);
  const streamIdxRef = useRef(null);
  // Suggesteur intelligent : suggestions pendant la frappe.
  const [sug, setSug] = useState([]);
  const [sugIdx, setSugIdx] = useState(-1);
  const sugTimer = useRef(null);
  // Numéro de séquence des requêtes de suggestions : seule la
  // réponse à la DERNIÈRE frappe s'affiche. Sans cela, une
  // réponse lente pour un texte plus court arrivait après et
  // écrasait la bonne liste (vu en direct le 4 décembre :
  // COSUMAR remplacé par des sociétés au hasard).
  const sugSeq = useRef(0);
  // Le texte pour lequel l'utilisateur a fermé la liste des
  // suggestions avec le petit ✕ : elle ne se rouvre pas tant
  // que le texte ne change pas.
  const sugDismissed = useRef("");
  const [demoMsgsUsed, setDemoMsgsUsed] = useState(getDemoMsgsUsed);

  // Server-side account quota (5 free messages/day, resets at midnight)
  const isUser = !!userToken;
  const [userQuota, setUserQuota] = useState(null);

  // Persistent Q&A history — survives new sessions and company/year changes
  const [qaHistory, setQaHistory] = useState(loadHistory);
  const [showHistory, setShowHistory] = useState(false);
  // Étape Conversations : l'identifiant de la conversation en
  // cours (une nouvelle à chaque session et chaque changement
  // de contexte), et la recherche dans l'historique.
  // Étape 69 : avec une société déjà sélectionnée, la
  // conversation EST celle du couple (identifiant déterministe).
  const [conversationId, setConversationId] = useState(() =>
    company ? pairConversationId(companyName, year, 0) : newConversationId()
  );
  const [historyQuery, setHistoryQuery] = useState("");
  // Étape 69 — l'état des couples : le couple de la conversation
  // visible, ses morceaux (nom + année), les générations par
  // couple, et un miroir frais de l'historique (les rappels du
  // flux et l'effet de chargement en ont besoin sans dépendre
  // du cycle de rendu).
  const currentPairRef = useRef(pairKeyOf(companyName, year));
  const pairPartsRef = useRef({ name: companyName || null, year: year ? String(year) : null });
  const pairGensRef = useRef({});
  const qaHistoryRef = useRef(qaHistory);
  const busyRef = useRef(false);
  const pendingPairRef = useRef(null);
  useEffect(() => { qaHistoryRef.current = qaHistory; }, [qaHistory]);

  const isBank = sector?.toLowerCase().includes("banque") || sector?.toLowerCase().includes("assur");
  const latestYear = companyYears.length ? Math.max(...companyYears.map(Number)) : null;
  const suggestions = buildExamples(companyName || "COSUMAR", year || latestYear || 2021, isBank);
  // L'exemple du placeholder : la touche Tab le dépose dans la case.
  const exampleQuestion = `Quel est le résultat net de ${companyName || "COSUMAR"} en ${year || 2021} ?`;
  // Étape Mobile : la case se dimensionne aussi au repos.
  // Avant, grow() ne courait qu'à la frappe : sur téléphone,
  // l'exemple du placeholder se renvoie sur deux lignes et la
  // seconde était coupée en bas de la case (vu en capture).
  useEffect(() => { grow(); }, [exampleQuestion]);

  // Persist history to localStorage whenever it changes
  useEffect(() => {
    try {
      localStorage.setItem(LS_KEY, JSON.stringify(qaHistory));
    } catch {
      // localStorage full or unavailable — fail silently
    }
  }, [qaHistory]);

  // Signed-up users: quota + message history are authoritative on the server.
  useEffect(() => {
    if (!isUser) return;
    let cancelled = false;
    fetchMe()
      .then((me) => { if (!cancelled) setUserQuota(me); })
      .catch(() => {});
    fetchHistory(200)
      .then((res) => { if (!cancelled) setQaHistory(res.messages || []); })
      .catch(() => {});
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isUser, userToken]);

  // Étape 60 — changer de société ou d'année ne vide PLUS la
  // conversation visible : le nouveau contexte s'applique à la
  // prochaine question, le fil reste à l'écran (avant, tout
  // disparaissait dès qu'on touchait au contexte dans la barre
  // latérale). Pour repartir de zéro, le bouton « Nouvelle
  // conversation » (newSession) est là.
  //
  // Étape 69 — ce commentaire est REMPLACÉ par la règle d'Omar :
  // changer de société ou d'année CHARGE la conversation du
  // couple (sa dernière, ou une vide la première fois). Rien ne
  // se perd : chaque échange terminé est déjà rangé dans
  // l'historique sous son couple.

  // Charge la conversation d'un couple : d'abord celle que
  // l'identifiant déterministe désigne (la « courante » du
  // couple), sinon sa conversation la plus récente dans
  // l'historique, sinon un fil vide avec l'identifiant du couple.
  const loadPair = (name, yr) => {
    const key = pairKeyOf(name, yr);
    currentPairRef.current = key;
    pairPartsRef.current = { name: name || null, year: yr ? String(yr) : null };
    const gen = pairGensRef.current[key] || 0;
    const wantId = pairConversationId(name, yr, gen);
    const hist = qaHistoryRef.current;
    const item =
      hist.find((x) => x.conversationId === wantId) ||
      hist.find((x) => pairKeyOf(x.companyName, x.year) === key && x.thread?.length);
    if (item) {
      setMessages(item.thread.map((m) => ({ ...m, sources: m.sources || [] })));
      setConversationId(item.conversationId || wantId);
    } else {
      setMessages([]);
      setConversationId(wantId);
    }
    setError(null);
  };

  // La sélection change (barre latérale, ou synchro du haut) :
  // le couple visible suit. Pendant un flux, le chargement
  // attend la fin — le couple de l'échange en vol est figé.
  useEffect(() => {
    if (pairKeyOf(companyName, year) === currentPairRef.current) return;
    if (busyRef.current) {
      pendingPairRef.current = { name: companyName, year };
      return;
    }
    loadPair(companyName, year);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyName, year]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  const newSession = () => {
    // Étape 69 : « Nouvelle conversation » démarre un fil neuf
    // pour le couple OUVERT (génération suivante) ; l'ancien
    // fil reste dans l'historique, rien n'est supprimé.
    const key = currentPairRef.current;
    const gen = (pairGensRef.current[key] || 0) + 1;
    pairGensRef.current[key] = gen;
    setMessages([]);
    setError(null);
    setInput("");
    setConversationId(
      pairConversationId(pairPartsRef.current.name, pairPartsRef.current.year, gen)
    );
    // History intentionally NOT cleared — persists across sessions
  };

  const clearHistory = () => {
    setQaHistory([]);
    setShowHistory(false);
    if (isUser) deleteHistory().catch(() => {});
  };

  const restoreConversation = (item) => {
    const thread = item.thread?.length
      ? item.thread.map((m) => ({ ...m, sources: m.sources || [] }))
      : [
          { role: "user",      content: item.question, sources: [] },
          { role: "assistant", content: item.answer,   sources: [] },
        ];
    setMessages(thread);
    // Continuer = reprendre LA MÊME conversation : ses
    // prochains échanges mettront à jour son entrée existante.
    setConversationId(item.conversationId || newConversationId());
    // Étape 69 : la conversation restaurée devient le couple
    // courant, et le haut de l'écran suit sa société + année.
    currentPairRef.current = pairKeyOf(item.companyName, item.year);
    pairPartsRef.current = { name: item.companyName || null, year: item.year ? String(item.year) : null };
    onPairSync?.(item.company || null, item.year || null, item.companyName || null);
    setShowHistory(false);
    setError(null);
    setTimeout(() => {
      bottomRef.current?.scrollIntoView({ behavior: "smooth" });
      textRef.current?.focus();
    }, 50);
  };

  // La liste affichée : les conversations filtrées par la
  // recherche (titre + société, accents ignorés).
  const visibleHistory = qaHistory.filter((item) => {
    const q = foldFr(historyQuery.trim());
    if (!q) return true;
    return foldFr(`${historyTitle(item)} ${item.companyName || ""}`).includes(q);
  });

  // …puis groupées par jour, comme les autres chatbots :
  // « Aujourd'hui », « Hier », puis la date.
  const historyGroups = [];
  for (const item of visibleHistory) {
    const label = historyDayLabel(item.timestamp);
    const last = historyGroups[historyGroups.length - 1];
    if (last && last.label === label) last.items.push(item);
    else historyGroups.push({ label, items: [item] });
  }

  // Pendant la frappe : après 200 ms de pause, on demande les
  // suggestions au serveur, complétées par les questions de
  // l'historique qui correspondent au texte.
  const handleInput = (v) => {
    setInput(v);
    if (sugTimer.current) clearTimeout(sugTimer.current);
    const needle = v.trim().toLowerCase();
    if (needle.length < 2) {
      sugSeq.current += 1; // invalide toute réponse en vol
      // Case vidée (ou presque) : le ✕ est oublié — si
      // l'utilisateur retape ensuite, les suggestions
      // reviennent automatiquement, même pour le même texte.
      sugDismissed.current = "";
      setSug([]);
      setSugIdx(-1);
      return;
    }
    const seq = ++sugSeq.current;
    sugTimer.current = setTimeout(async () => {
      let serverList = [];
      try {
        const r = await fetchSuggestions(v, company || null, year || null);
        serverList = r?.suggestions || [];
      } catch {
        serverList = [];
      }
      if (seq !== sugSeq.current) return; // une frappe plus récente gagne
      // L'historique obéit aux mêmes règles que le serveur :
      // société sélectionnée -> seules SES questions (et son
      // année) ; sinon, les questions qui contiennent tous les
      // mots pleins tapés (« quel » seul ne ramène rien).
      const foldedNeedle = foldFr(needle);
      const contentTokens = foldedNeedle
        .split(/[^a-z0-9]+/)
        .filter((t) => t.length >= 3 && !QUERY_STOP.has(t));
      let hist = [];
      if (company) {
        const nameTokens = foldFr(companyName || company)
          .split(/[^a-z0-9]+/)
          .filter((t) => t.length >= 3 && !NAME_STOP.has(t));
        hist = qaHistory
          .filter((h) => wasAnswered(h.answer))
          .map((h) => h.question)
          .filter((q) => {
            if (!q) return false;
            const fq = foldFr(q);
            if (!nameTokens.some((t) => fq.includes(t))) return false;
            if (year) {
              const y = fq.match(/\b(?:19|20)\d{2}\b/);
              if (y && y[0] !== String(year)) return false;
            }
            return true;
          });
      } else if (contentTokens.length) {
        hist = qaHistory
          .filter((h) => wasAnswered(h.answer))
          .map((h) => h.question)
          .filter(
            (q) => q && contentTokens.every((t) => foldFr(q).includes(t))
          );
      }
      if (needle === sugDismissed.current) {
        setSug([]);
        setSugIdx(-1);
        return;
      }
      setSug([...new Set([...serverList, ...hist])].slice(0, 8));
      setSugIdx(-1);
    }, 200);
  };

  // Un clic sur un exemple ne l'envoie PAS : il le dépose dans la
  // case de saisie, où l'utilisateur peut le modifier (changer la
  // société ou l'année) ou l'envoyer tel quel avec Entrée.
  const fillExample = (q) => {
    setInput(q);
    setTimeout(() => {
      if (textRef.current) {
        textRef.current.focus();
        grow();
      }
    }, 50);
  };

  const submit = async (text) => {
    const question = (text ?? input).trim();
    if (!question || busy) return;
    setInput("");
    setSug([]);
    setSugIdx(-1);
    if (textRef.current) textRef.current.style.height = "auto";
    setError(null);

    const history = messages
      .filter((m) => m.role !== "system")
      .slice(-8)
      .map(({ role, content }) => ({ role, content }));

    // Le fil COMPLET visible, pour l'historique-conversation :
    // le contexte envoyé au modèle reste, lui, limité à 8.
    const threadSnapshot = messages
      .filter((m) => m.role !== "system")
      .map(({ role, content }) => ({ role, content }));

    // Demo guard — block if limit reached. Étape 73 : le
    // compteur n'avance qu'après une réponse réussie (dans
    // onDone) — avant, un échec réseau consommait un message
    // de démo sans réponse.
    if (isDemo && getDemoMsgsUsed() >= DEMO_MSG_LIMIT) return;

    // Account guard — the server also blocks, this keeps the UI instant.
    // Étape 73 : un quota INCONNU (fetchMe en échec ou pas encore
    // chargé) ne bloque pas — le serveur décidera (402 géré plus
    // bas). Avant, il affichait « Quota atteint » à tort et la
    // question tapée était perdue.
    if (isUser && userQuota && userQuota.quota_left <= 0) {
      setError("Quota quotidien atteint (5 messages). Revenez demain.");
      setInput(question);
      return;
    }

    setBusy(true);
    busyRef.current = true;
    setMessages((m) => {
      const next = [...m, { role: "user", content: question }, { role: "assistant", content: "", sources: [] }];
      streamIdxRef.current = next.length - 1;
      return next;
    });

    let answerText = "";

    try {
      await sendChatStream(
        question,
        history,
        { company: company || null, year: year ? String(year) : null, sector: sector || null, conversationId, thread: threadSnapshot },
        {
          onToken: (token) => {
            answerText += token;
            const idx = streamIdxRef.current;
            setMessages((m) => {
              const next = [...m];
              next[idx] = { ...next[idx], content: next[idx].content + token };
              return next;
            });
          },
          onDone: ({ sources, context, askedQuestion }) => {
            const idx = streamIdxRef.current;
            // Source indiquée dans la réponse : coloriée sous la
            // réponse, et son PDF s'ouvre automatiquement à sa page.
            const cited = findCitedSource(answerText, sources);
            // Étape 69 : le couple EFFECTIF vient du serveur. Si
            // la réponse traite un AUTRE couple que celui de
            // l'écran (société nommée dans la question, question
            // libre rangée sous la société de sa réponse),
            // l'échange DÉMÉNAGE dans la conversation de ce
            // couple — sauf les comparaisons, qui restent où
            // elles sont posées.
            const effName = context?.company_name || null;
            const effYear = context?.year || null;
            const effKey = effName ? pairKeyOf(effName, effYear) : currentPairRef.current;
            const switches =
              !!context && context.kind !== "comparison" && effKey !== currentPairRef.current;
            if (!switches) {
              setMessages((m) => {
                const next = [...m];
                next[idx] = {
                  ...next[idx],
                  sources,
                  citedLabel: cited?.label || null,
                  citedPage: cited?.page ?? null,
                };
                return next;
              });
            }
            // Ouverture automatique UNIQUEMENT si la réponse cite
            // vraiment cette source : sans citation, on ne déplace
            // pas le PDF (il pourrait montrer une autre société).
            // Étape Mobile : sur téléphone, même avec citation, le
            // PDF ne s'ouvre PLUS tout seul (plainte d'Omar : il
            // surgissait après chaque réponse et cachait le
            // texte). La source citée est chargée dans la
            // visionneuse et coloriée sous la réponse ;
            // l'utilisateur ouvre le PDF lui-même — glissement
            // du bord droit vers le centre, ou bouton PDF. Sur
            // bureau, la vue côte à côte garde l'automatique.
            if (cited?.url) {
              onOpenSource(cited);
              if (!isMobile && !pdfOpen) onTogglePdf?.();
              // Sur téléphone : le « pop » — le panneau PDF
              // entre à ~30 % depuis la droite deux fois puis
              // se cache (forme montrée par Omar en capture).
              if (isMobile) onPdfPeek?.();
            }
            if (switches) {
              // L'échange naît dans le couple effectif : le fil
              // affiché devient celui de ce couple, complété par
              // l'échange — avec la question complète régénérée
              // par le serveur quand le suivi n'avait aucune
              // info (« et CIH ? » devient la vraie question).
              const shownQuestion = askedQuestion || question;
              const target = qaHistoryRef.current.find(
                (x) => pairKeyOf(x.companyName, x.year) === effKey && x.thread?.length
              );
              const baseThread = target
                ? target.thread.map(({ role, content }) => ({ role, content }))
                : [];
              const movedThread = [
                ...baseThread,
                { role: "user", content: shownQuestion },
                { role: "assistant", content: answerText },
              ];
              const targetId =
                target?.conversationId ||
                pairConversationId(effName, effYear, pairGensRef.current[effKey] || 0);
              setQaHistory((h) => {
                const item = {
                  conversationId: targetId,
                  question: shownQuestion,
                  answer: answerText,
                  company: context.company || null,
                  companyName: effName,
                  year: effYear,
                  timestamp: Date.now(),
                  thread: movedThread,
                };
                return [item, ...h.filter((x) => x.conversationId !== targetId)].slice(0, MAX_HISTORY);
              });
              setMessages(
                movedThread.map((m, i) =>
                  i === movedThread.length - 1
                    ? { ...m, sources, citedLabel: cited?.label || null, citedPage: cited?.page ?? null }
                    : { ...m, sources: m.sources || [] }
                )
              );
              setConversationId(targetId);
              currentPairRef.current = effKey;
              pairPartsRef.current = { name: effName, year: effYear };
              onPairSync?.(context.company || null, effYear, effName);
            } else {
            // Étape Conversations : la conversation en cours est
            // MISE À JOUR avec le fil complet — pas une nouvelle
            // entrée par échange.
            const savedThread = [
              ...threadSnapshot,
              { role: "user",      content: question },
              { role: "assistant", content: answerText },
            ];
            setQaHistory((h) => {
              const prev = h.find((x) => x.conversationId === conversationId);
              const item = {
                conversationId,
                question,
                answer: answerText,
                // Étape 69 : le nom normalisé de la société
                // traitée, pour les synchros par couple.
                company: context?.company || prev?.company || null,
                // La société de la sélection ; à défaut, celle
                // que la réponse cite ; à défaut, celle déjà
                // connue de la conversation (un suivi sans
                // source n'efface pas le badge).
                companyName: companyName || effName || companyFromSources(sources) || prev?.companyName || null,
                year: effYear || (year ? String(year) : null),
                timestamp: Date.now(),
                thread: savedThread,
              };
              return [item, ...h.filter((x) => x.conversationId !== conversationId)].slice(0, MAX_HISTORY);
            });
            if (isUser) {
              // Le serveur fait foi : on resynchronise (avec les
              // id dont la suppression par élément a besoin),
              // après un court délai — le serveur enregistre
              // l'échange à la toute fin du flux.
              setTimeout(() => {
                fetchHistory(200)
                  .then((res) => setQaHistory(res.messages || []))
                  .catch(() => {});
                // Étape 73 : le quota affiché vient du serveur,
                // pas d'un décrément local qui peut dériver.
                fetchMe()
                  .then((me) => setUserQuota(me))
                  .catch(() => {});
              }, 800);
            }
            }
            if (isUser) {
              setUserQuota((q) => (q && !q.quota_unlimited ? { ...q, quota_left: Math.max(0, q.quota_left - 1) } : q));
            }
            if (isDemo) {
              // Étape 73 : le compteur démo avance seulement
              // quand une réponse est arrivée.
              const next = getDemoMsgsUsed() + 1;
              localStorage.setItem(DEMO_MSG_KEY, String(next));
              setDemoMsgsUsed(next);
              trackEvent("demo_message");
              if (next >= DEMO_MSG_LIMIT) trackEvent("demo_exhausted");
            }
          },
        }
      );
    } catch (err) {
      if (err?.status === 402) {
        setUserQuota((q) => (q ? { ...q, quota_left: 0 } : q));
        setError("Quota quotidien atteint (5 messages). Revenez demain.");
        setMessages((m) => m.filter((_, i) => i !== streamIdxRef.current));
        return;
      }
      setError("Le modèle n'a pas répondu. Réessayez dans un instant.");
      setMessages((m) => m.filter((_, i) => i !== streamIdxRef.current));
      // The server already logs the question itself; this adds the client-side
      // failure reason (rate limit, network drop) that the server can't see.
      trackEvent("error", isDemo ? "demo" : isUser ? "user" : "admin", {
        kind: "chat_failed",
        error: err?.status ? `http_${err.status}` : (err?.message || "network"),
        company: company || "",
        year: year ? String(year) : "",
      });
    } finally {
      setBusy(false);
      busyRef.current = false;
      // Étape 69 : un changement de couple demandé PENDANT le
      // flux s'applique maintenant que l'échange est rangé.
      if (pendingPairRef.current) {
        const p = pendingPairRef.current;
        pendingPairRef.current = null;
        loadPair(p.name, p.year);
      }
    }
  };

  const scopeLabel = companyName
    ? [companyName, year].filter(Boolean).join(" · ")
    : "Tous les rapports";

  return (
    <div className="chat">
      <div className="chat-head">
        <div className="chat-head-left">
          <LogoMark size={30} />
          <div className="chat-context">
            <span className="chat-context-scope">
              {companyName || "Tous les rapports"}
            </span>
            {year && <span className="chat-context-year">{year}</span>}
            {sector && <span className="chat-context-sector">{sector}</span>}
          </div>
        </div>
        <div className="chat-head-right">
          <button
            className={`btn-pdf-toggle ${pdfOpen ? "active" : ""}`}
            onClick={() => onTogglePdf?.()}
            aria-pressed={pdfOpen}
            title="Afficher / masquer la visionneuse PDF"
          >
            PDF
          </button>
          <span className="chat-online">
            <span className="online-dot" style={online ? undefined : { background: "#c0392b" }} />
            {online ? "En ligne" : "Hors ligne"}
          </span>
          <button className="btn-new-session" onClick={newSession}>
            <svg viewBox="0 0 16 16" fill="none" width="12" height="12">
              <path d="M13.5 8A5.5 5.5 0 1 1 10.2 3.2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
              <path d="M10.5 1.5v3h3" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
            Nouvelle session
          </button>
        </div>
      </div>

      <div className="chat-body">
        {messages.length === 0 && !busy && (
          <div className="chat-welcome">
            <div className="chat-welcome-icon">
              <LogoMark size={52} />
            </div>
            <h3 className="chat-welcome-title">
              {companyName ? `Analyse — ${companyName}` : "Analyse multi-rapports"}
            </h3>
            <p className="chat-welcome-sub">
              {companyName
                ? `Posez une question sur les rapports de ${companyName}${year ? ` (${year})` : ""}.`
                : companiesCount
                  ? `Posez une question sur l'ensemble des ${companiesCount} entreprises indexées.`
                  : "Posez une question sur l'ensemble des entreprises indexées."}
            </p>
            <p className="suggestions-hint">
              Format efficace : une société + un indicateur + une année. Cliquez un exemple pour le déposer dans la case — modifiez-le ou envoyez-le tel quel :
            </p>
            <div className="suggestions">
              {suggestions.map((s) => (
                <button key={s.q} className="chip" onClick={() => fillExample(s.q)}>
                  <span className="chip-tag">{s.tag}</span> {s.q}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}`}>
            {m.role === "assistant" && (
              <div className="msg-avatar">
                <LogoMark size={26} />
              </div>
            )}
            <div className="msg-content">
              <div className="bubble">
                {m.role === "assistant" ? (
                  <Markdown>{m.content}</Markdown>
                ) : (
                  m.content
                )}
              </div>
              {m.role === "assistant" && m.sources?.length > 0 && (
                <div className="msg-sources">
                  {m.sources.map((s, j) =>
                    s?.url ? (
                      <span key={j} className="source-wrap">
                        <button
                          className={`source-tag${m.citedLabel === s.label && m.citedPage === s.page ? " cited" : ""}`}
                          onClick={() => {
                            onOpenSource(s);
                            // Étape Mobile : toucher une source
                            // OUVRE la visionneuse — son titre le
                            // promettait déjà (« Ouvrir p.X dans
                            // la visionneuse »), mais le PDF se
                            // chargeait en silence dans un panneau
                            // fermé. C'est un geste de
                            // l'utilisateur, pas une ouverture
                            // automatique.
                            if (!pdfOpen) onTogglePdf?.();
                            // A source click is the strongest signal that the
                            // citation was actually followed, not just shown.
                            trackEvent("pdf_open", isDemo ? "demo" : "admin", {
                              report: s.label || "",
                              page: s.page ?? 1,
                              company: companyName || company || "",
                              year: year ? String(year) : "",
                            });
                          }}
                          title={`Ouvrir p.${s.page ?? 1} dans la visionneuse`}
                        >
                          {s.label}
                        </button>
                        <a
                          className="source-ext"
                          href={pdfUrl(s.url, s.page ?? 1)}
                          target="_blank"
                          rel="noreferrer"
                          title="Ouvrir dans un nouvel onglet"
                        >
                          ↗
                        </a>
                      </span>
                    ) : (
                      <span key={j} className="source-tag">{s.label || s}</span>
                    )
                  )}
                </div>
              )}
            </div>
          </div>
        ))}

        {busy && !messages[streamIdxRef.current]?.content && (
          <div className="msg assistant">
            <div className="msg-avatar">
              <span className="msg-avatar-initials">AE</span>
            </div>
            <div className="msg-content">
              <div className="bubble typing">
                <span /><span /><span />
              </div>
            </div>
          </div>
        )}

        {error && <p className="chat-error">{error}</p>}
        <div ref={bottomRef} />
      </div>

      {/* Conversations sauvegardées — survivent aux sessions */}
      {qaHistory.length > 0 && (
        <div className="chat-history-bar">
          <div className="chat-history-header">
            <button
              className="chat-history-toggle"
              onClick={() => setShowHistory((v) => !v)}
            >
              <svg viewBox="0 0 16 16" fill="none" width="13" height="13">
                <path d="M8 3v5l3 3" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
                <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.3"/>
              </svg>
              Conversations
              <span className="chat-history-count">{qaHistory.length}</span>
              <svg
                viewBox="0 0 16 16" fill="none" width="12" height="12"
                style={{ transition: "transform .2s", transform: showHistory ? "rotate(180deg)" : "rotate(0deg)" }}
              >
                <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </button>
            {showHistory && (
              <button className="chat-history-clear" onClick={clearHistory} title="Effacer l'historique">
                Effacer
              </button>
            )}
          </div>

          {showHistory && (
            <input
              className="chat-history-search"
              type="text"
              value={historyQuery}
              onChange={(e) => setHistoryQuery(e.target.value)}
              placeholder="Rechercher une conversation…"
            />
          )}

          {showHistory && (
            <div className="chat-history-list">
              {visibleHistory.length === 0 && (
                <p className="chat-history-empty">
                  Aucune conversation ne correspond à « {historyQuery} ».
                </p>
              )}
              {historyGroups.map((group) => (
                <React.Fragment key={group.label}>
                  <div className="chat-history-group">{group.label}</div>
                  {group.items.map((item) => {
                    const key = historyKey(item);
                    const count = exchangeCount(item);
                    const meta = [
                      item.companyName
                        ? item.companyName + (item.year ? ` · ${item.year}` : "")
                        : null,
                      count > 1 ? `${count} échanges` : null,
                      historyTime(item.timestamp),
                    ].filter(Boolean).join(" · ");
                    const active =
                      !!item.conversationId && item.conversationId === conversationId;
                    return (
                      <div key={key} className={`chat-history-row${active ? " active" : ""}`}>
                        <button
                          className="chat-history-row-main"
                          onClick={() => restoreConversation(item)}
                          title={historyTitle(item)}
                        >
                          <span className="chat-history-row-title">{historyTitle(item)}</span>
                          <span className="chat-history-row-meta">{meta}</span>
                        </button>
                        <button
                          className="chat-history-delete"
                          title="Supprimer"
                          onClick={(e) => {
                            e.stopPropagation();
                            // Pour un compte, la suppression part
                            // au serveur — un simple filtre
                            // d'affichage laissait l'élément
                            // réapparaître au rechargement.
                            if (isUser && item.id) {
                              deleteHistoryItem(item.id).catch(() => {});
                            }
                            setQaHistory((h) => h.filter((x) => x !== item));
                          }}
                        >
                          <svg viewBox="0 0 16 16" fill="none" width="12" height="12">
                            <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
                          </svg>
                        </button>
                      </div>
                    );
                  })}
                </React.Fragment>
              ))}
            </div>
          )}
        </div>
      )}

      {isUser && userQuota && userQuota.quota_left <= 0 ? (
        <div className="demo-limit-wall">
          <div className="demo-limit-left">
            <svg viewBox="0 0 24 24" fill="none" width="18" height="18">
              <circle cx="12" cy="13" r="8" stroke="currentColor" strokeWidth="1.5"/>
              <path d="M12 9v3M10 6.5h4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
              <path d="M3.2 21l.8-.4M20.8 21l-.8-.4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
            </svg>
            <div className="demo-limit-text">
              <p className="demo-limit-title">5/5 messages utilisés aujourd'hui</p>
              <p className="demo-limit-sub">
                Votre quota gratuit de <strong>5 messages par jour</strong> est atteint.
                Il sera réinitialisé demain à minuit. Vous pouvez toujours
                <strong> consulter les entreprises et les rapports PDF </strong>.
              </p>
            </div>
          </div>
          <div className="demo-limit-pills">
            <span className="demo-pill allowed">Browse reports</span>
            <span className="demo-pill allowed">View PDFs</span>
            <span className="demo-pill blocked">Chat</span>
          </div>
        </div>
      ) : isDemo && demoMsgsUsed >= DEMO_MSG_LIMIT ? (
        <div className="demo-limit-wall">
          <div className="demo-limit-left">
            <svg viewBox="0 0 24 24" fill="none" width="18" height="18">
              <rect x="3" y="11" width="18" height="11" rx="2" stroke="currentColor" strokeWidth="1.5"/>
              <path d="M7 11V7a5 5 0 0 1 10 0v4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
            </svg>
            <div className="demo-limit-text">
              <p className="demo-limit-title">Limite de messages atteinte</p>
              <p className="demo-limit-sub">
                Vous pouvez toujours <strong>parcourir les sociétés et consulter les rapports PDF</strong> librement.
                Contactez l'administrateur pour débloquer le chat complet.
              </p>
            </div>
          </div>
          <div className="demo-limit-pills">
            <span className="demo-pill allowed">
              <svg viewBox="0 0 12 12" fill="none" width="10" height="10">
                <path d="M2 6l3 3 5-5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
              Parcourir les rapports
            </span>
            <span className="demo-pill allowed">
              <svg viewBox="0 0 12 12" fill="none" width="10" height="10">
                <path d="M2 6l3 3 5-5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
              Voir les PDF
            </span>
            <span className="demo-pill blocked">
              <svg viewBox="0 0 12 12" fill="none" width="10" height="10">
                <rect x="2" y="5.5" width="8" height="5" rx="1" stroke="currentColor" strokeWidth="1.2"/>
                <path d="M4 5.5V4a2 2 0 0 1 4 0v1.5" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
              </svg>
              Chat
            </span>
          </div>
        </div>
      ) : (
        <>
          {sug.length > 0 && (
            <div className="suggest-box">
              <div className="suggest-head">
                <p className="suggest-title">Questions suggérées — cliquez pour déposer dans la case</p>
                <button
                  className="suggest-close"
                  aria-label="Fermer les suggestions"
                  title="Fermer"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    sugDismissed.current = input.trim().toLowerCase();
                    setSug([]);
                    setSugIdx(-1);
                  }}
                >
                  ✕
                </button>
              </div>
              {sug.map((q, i) => (
                <button
                  key={q}
                  className={`suggest-item${i === sugIdx ? " active" : ""}`}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    fillExample(q);
                    setSug([]);
                    setSugIdx(-1);
                  }}
                  onMouseEnter={() => setSugIdx(i)}
                >
                  {q}
                </button>
              ))}
            </div>
          )}
<div className="chat-composer">
            <div className="composer-input-wrap">
            <textarea
              ref={textRef}
              rows={1}
              value={input}
              className={input ? "" : "has-tab-hint"}
              placeholder={`Ex. : ${exampleQuestion}`}
              onInput={grow}
              onChange={(e) => handleInput(e.target.value)}
              onBlur={() => setTimeout(() => { setSug([]); setSugIdx(-1); }, 150)}
              onKeyDown={(e) => {
                if (sug.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
                  e.preventDefault();
                  setSugIdx((i) =>
                    e.key === "ArrowDown"
                      ? (i + 1) % sug.length
                      : i <= 0
                        ? sug.length - 1
                        : i - 1
                  );
                } else if (sug.length && sugIdx >= 0 && (e.key === "Enter" || e.key === "Tab")) {
                  // Une suggestion est sélectionnée : elle se
                  // dépose dans la case, sans partir.
                  e.preventDefault();
                  fillExample(sug[sugIdx]);
                  setSug([]);
                  setSugIdx(-1);
                } else if (e.key === "Escape") {
                  setSug([]);
                  setSugIdx(-1);
                } else if (e.key === "Tab" && !input.trim()) {
                  // Case vide : Tab dépose l'exemple du placeholder,
                  // modifiable avant l'envoi.
                  e.preventDefault();
                  setInput(exampleQuestion);
                  setTimeout(grow, 0);
                } else if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  submit();
                }
              }}
            />
            {!input && <kbd className="tab-key" aria-hidden="true">Tab</kbd>}
            </div>
            <button
              className="btn-send"
              disabled={busy || !input.trim()}
              onClick={() => submit()}
              aria-label="Envoyer"
            >
              <svg viewBox="0 0 20 20" fill="none" width="18" height="18">
                <path d="M17 10L3 3l3 7-3 7 14-7z" fill="currentColor"/>
              </svg>
            </button>
          </div>
          {isUser && userQuota && (
            <p className="chat-hint demo-hint">
              {userQuota.quota_unlimited
                ? "Compte · messages illimités"
                : `Compte · ${userQuota.quota_left}/${userQuota.quota_day} messages restants aujourd'hui · reset à minuit`}
            </p>
          )}
          {isDemo && (
            <p className="chat-hint demo-hint">
              Demo · {DEMO_MSG_LIMIT - demoMsgsUsed} message{DEMO_MSG_LIMIT - demoMsgsUsed > 1 ? "s" : ""} remaining
            </p>
          )}
          {!isDemo && !isUser && (
            <p className="chat-hint">Entrée pour envoyer · Maj+Entrée pour nouvelle ligne<span className="hint-desktop-only"> · Tab pour insérer l'exemple</span></p>
          )}
        </>
      )}
    </div>
  );
}
