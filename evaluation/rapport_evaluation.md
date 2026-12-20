# Rapport d'évaluation ETICS
_Généré le 05/10/2026 à 23:36_

## 1. Extraction structurée (livrable 1)

**Exactitude du système complet : 97%** — contre 75% pour le LLM brut (sans vérification des citations ni contrôles de cohérence) — sur 18 champs évalués (2 non évalués ; un résultat partiel compte pour moitié).

> ⚠️ 18 valeurs attendues pré-remplies ne sont pas encore confirmées (colonne `confirme_par` de `evaluation/verite_extraction.csv`).

| Fichier | Champ | Attendu | LLM brut | Dans le dataset | Statut | Résultat brut | Résultat final |
|---|---|---|---|---|---|---|---|
| deudanone2023interactive.pdf | carbon_neutrality_target_year | 2050 | 2050 | 2050 | verifie | correct | correct |
| deudanone2023interactive.pdf | certifications | ISO 14001 ; B Corp | ISO 14001 | ISO 14001 | verifie | partiel | partiel |
| deudanone2023interactive.pdf | climate_risk_management | — | Danone a évalué les conséquences du chan | Danone a évalué les conséquences du chan | verifie | non_evalue | non_evalue |
| deudanone2023interactive.pdf | company_name | Danone | Danone | Danone | verifie | correct | correct |
| deudanone2023interactive.pdf | country | France | France | France | verifie | correct | correct |
| deudanone2023interactive.pdf | ebitda | ABSENT | nan | nan | absent | correct | correct |
| deudanone2023interactive.pdf | esg_goals | — | réduire les émissions absolues de gaz à  | réduire les émissions absolues de gaz à  | verifie | non_evalue | non_evalue |
| deudanone2023interactive.pdf | has_sustainability_policy | oui | oui | oui | verifie | correct | correct |
| deudanone2023interactive.pdf | industry_sector | agroalimentaire | agroalimentaire | agroalimentaire | verifie | correct | correct |
| deudanone2023interactive.pdf | net_income | 881 | 959 | 881 | corrige | incorrect | correct |
| deudanone2023interactive.pdf | number_of_employees | 88843 | 88843 | 88843 | approche | correct | correct |
| deudanone2023interactive.pdf | region | Paris | Paris | Paris | verifie | correct | correct |
| deudanone2023interactive.pdf | scope_1_emissions | 789000 | 789000 | 789000 | verifie | correct | correct |
| deudanone2023interactive.pdf | scope_2_emissions | 256000 | 256000 | 256000 | verifie | correct | correct |
| deudanone2023interactive.pdf | scope_3_emissions | 20614000 | 20614000000 | 20614000 | corrige | incorrect | correct |
| deudanone2023interactive.pdf | siren | 552032534 | 552032534 | 552032534 | verifie | correct | correct |
| deudanone2023interactive.pdf | siret | ABSENT | nan | nan | absent | correct | correct |
| deudanone2023interactive.pdf | total_emissions_tCO2e | 21659000 | 21659000000 | 21659000 | corrige | incorrect | correct |
| deudanone2023interactive.pdf | turnover | 27619 | 27619 | 27619 | approche | correct | correct |
| deudanone2023interactive.pdf | vat_number | ABSENT | FR | nan | invalide | incorrect | correct |

## 2. Détection de toxicité (livrable 2)

Aucune annotation : annotez l'échantillon dans l'application (page « Annotation »).