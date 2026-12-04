-- ============================================================
-- AnnualEdge — audit des données (à lancer dans psql, lecture seule)
-- Chaque requête cherche une famille d'erreurs CONNUE.
-- Usage : docker exec ammc_postgres psql -U ammc -d ammc_finance -f audit-donnees.sql
-- ============================================================

-- 1. Lignes « % » restantes (Étape 29 : aucune ne doit exister)
SELECT '1. unites % restantes', count(*) FROM financial_metrics WHERE unit = '%';

-- 2. États structurés avec unité « % » (même famille)
SELECT '2a. CPC en %', count(*) FROM income_statements WHERE unit = '%'
UNION ALL SELECT '2b. bilans en %', count(*) FROM balance_sheets WHERE unit = '%'
UNION ALL SELECT '2c. flux en %', count(*) FROM cash_flows WHERE unit = '%';

-- 3. Valeurs monstres ou suspectes (Étape 14 : >= 10^15 impossible)
SELECT '3. valeurs >= 10^14', count(*) FROM financial_metrics WHERE abs(value) >= 1e14;

-- 4. Trésorerie négative dans les bilans (Étape 25 : trésorerie-passif lue comme actif)
SELECT '4. bilans tresorerie negative', count(*) FROM balance_sheets WHERE cash < 0;

-- 5. Bilans dont l'équilibre est marqué faux par le validateur
SELECT '5. bilans non equilibres', count(*) FROM balance_sheets WHERE balance_check_passed = false;

-- 6. Sociétés sans AUCUN indicateur (noyau dur Étape 11)
SELECT '6. societes a zero indicateur', c.name
FROM companies c
LEFT JOIN financial_metrics fm ON fm.company_id = c.id
GROUP BY c.name HAVING count(fm.id) = 0
ORDER BY c.name;

-- 7. Doublons divergents : même (société, indicateur, année), valeurs très différentes
--    (deux lectures contradictoires du même chiffre — la « meilleure » gagne par confiance,
--     mais un écart > 20 % entre min et max signale une lecture fausse quelque part)
SELECT '7. doublons divergents', c.normalized_name, fm.normalized_metric_name, fm.year,
       count(*) AS lignes, min(fm.value) AS mini, max(fm.value) AS maxi
FROM financial_metrics fm
JOIN companies c ON c.id = fm.company_id
WHERE fm.value IS NOT NULL AND fm.value <> 0
GROUP BY c.normalized_name, fm.normalized_metric_name, fm.year
HAVING count(*) > 1 AND max(abs(fm.value)) > 1.2 * min(abs(fm.value))
ORDER BY c.normalized_name, fm.normalized_metric_name, fm.year
LIMIT 40;

-- 8. Indicateurs sans unité (échelle inconnue, Étape 29b) par société — le chantier annexes
SELECT '8. lignes sans unite', c.normalized_name, count(*)
FROM financial_metrics fm
JOIN companies c ON c.id = fm.company_id
WHERE (fm.unit IS NULL OR fm.unit = '')
GROUP BY c.normalized_name
ORDER BY count(*) DESC
LIMIT 20;

-- 9. Rapports par statut d'extraction (le reste à traiter)
SELECT '9. statuts', extraction_status, count(*) FROM reports GROUP BY extraction_status;

-- 10. Flux de trésorerie : états présents mais flux d'exploitation vide (labels banques/assurances)
SELECT '10. flux exploitation vides', count(*) FROM cash_flows WHERE operating_cash_flow IS NULL;
