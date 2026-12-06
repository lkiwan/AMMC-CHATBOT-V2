# Déploiement en production — AnnualEdge (aivox.website)

_Vérifié en direct le 2026-12-06. Ce document décrit comment le site
public est branché, pour ne plus avoir à le redécouvrir._

## Le trajet d'une visite

1. **DNS (Namecheap)** : `aivox.website` et `www` sont des CNAME vers
   Vercel (`3b184ac45d5b2008.vercel-dns-017.com`). Les enregistrements
   TXT/MX (Zoho Mail, SPF, DKIM) vivent au même endroit — ne pas y
   toucher.
2. **Front (Vercel)** : projet **chatbot-ammc**, connecté à CE dépôt
   (`lkiwan/AMMC-CHATBOT-V2`, branche `main`), Root Directory =
   `frontend`, build `npm run build`, sortie `dist`. Chaque push sur
   `main` redéploie le front automatiquement.
3. **API (serveur Oracle)** : le navigateur appelle `/api/*` **sur le
   domaine lui-même** (même origine). La réécriture de
   `frontend/vercel.json` transmet ces appels à l'adresse du tunnel
   Cloudflare, côté serveur :
   `https://widespread-invitations-charged-characterization.trycloudflare.com`.
   ⚠️ Les appels **directs** du navigateur vers l'adresse du tunnel
   sont **bloqués par Cloudflare** (403 « Your request was blocked »,
   prouvé le 2026-12-06) : ne JAMAIS régler `VITE_API_BASE` chez
   Vercel — le front retomberait sur les appels directs et tout
   casserait (badge « Offline », listes vides) alors que le serveur
   répond bien via le domaine.
4. **Backend** : le tunnel arrive sur le conteneur `ammc_prod_app`
   (127.0.0.1:8010) du serveur Oracle, dossier `~/ammc-v2` (clone de ce
   dépôt) ; PostgreSQL tourne dans `ammc_prod_postgres`.

## Réglages qui font tenir l'ensemble

- **CORS** : le `.env` du serveur contient
  `CORS_ORIGINS=https://www.aivox.website,https://aivox.website,https://chatbot-ammc.vercel.app,http://localhost:5173,http://127.0.0.1:5173`.
  Le chemin public (même origine via la réécriture Vercel) n'en dépend
  plus ; il reste utile pour les appels directs de test.
- **Le tunnel doit être sur le réseau Docker de l'app** :
  `docker network connect ammc-v2_default ammc_quicktunnel`
  (fait le 2026-12-06 ; à revérifier si les conteneurs sont recréés).

## Mettre à jour

- **Front** : pousser sur `main` → Vercel reconstruit et déploie.
- **Backend** : sur le serveur, `cd ~/ammc-v2 && git pull`, puis
  `docker compose -f docker-compose.prod.yml build` et
  `docker compose -f docker-compose.prod.yml up -d`.

## Pièges connus (tous rencontrés le 2026-12-06)

- **Ne JAMAIS pointer le DNS du domaine directement vers l'adresse du
  tunnel** : le tunnel rapide n'a pas de certificat valide pour
  `aivox.website` (erreur navigateur ERR_SSL_VERSION_OR_CIPHER_MISMATCH).
  Le domaine reste chez Vercel, qui porte le certificat.
- **L'adresse du tunnel change si cloudflared redémarre.** Il faudra
  alors mettre à jour la destination de la réécriture `/api` dans
  `frontend/vercel.json`, puis redéployer.
- `prerender.mjs` publie le bundle sous le nom stable
  `/assets/entry.js` : après un déploiement, un cache (navigateur ou
  CDN) peut servir l'ancienne version un moment — tester en navigation
  privée ou dans un navigateur vierge avant de conclure à un bug.
- Le compteur de messages démo est **côté client** (localStorage) :
  « Demo messages exhausted » sur un navigateur déjà utilisé ne dit
  rien sur le serveur.

## Retour arrière

- **Front** : Vercel → Deployments → déploiement précédent → Promote.
- **Serveur** : la V1 est sauvegardée dans `~/backup-v1-2026-12-06/`
  sur le serveur (copie aussi sur le PC d'Omar) ; son volume
  PostgreSQL d'origine a été conservé intact.
