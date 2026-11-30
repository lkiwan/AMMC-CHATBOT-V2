# Chatbot AMMC

Chatbot qui répond aux questions sur les rapports annuels des sociétés cotées
à la Bourse de Casablanca, à partir des documents officiels de l'AMMC.
Chaque réponse cite sa source (entreprise, année, page).

## Structure du projet

| Dossier      | Rôle |
|--------------|------|
| `scraper/`   | Collecte : télécharge les rapports sur ammc.ma |
| `extraction/`| Lecture des PDF, découpage du texte, extraction des chiffres |
| `retrieval/` | Recherche : routeur (SQL / vecteur / hybride) |
| `api/`       | Serveur FastAPI : chat, authentification, PDF |
| `db/`        | Schéma PostgreSQL (11 tables) et migrations |
| `frontend/`  | Interface React |
| `data/`      | Données (locales, non versionnées) |
| `tests/`     | Tests |
| `docs/`      | Documentation |

## Construction

Le projet est reconstruit étape par étape, un module à la fois.
Chaque étape est expliquée et validée avant de passer à la suivante.
