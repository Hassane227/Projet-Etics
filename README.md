# ETICS — Extraction et détection automatisée de toxicité éthique dans les rapports RSE

Projet annuel Data, M2 EID2, Université Sorbonne Paris Nord (encadrant : M. F. Boufarès).

Le système transforme des rapports d'entreprise **non structurés** (PDF, DOCX, XLSX, CSV, TXT) en :
1. une **base de données structurée** (identité de l'entreprise, émissions, engagements RSE…) ;
2. un **verdict de toxicité éthique** par document (greenwashing, langage vague, omissions…).

Tout fonctionne en local avec un LLM Ollama (aucune donnée envoyée à l'extérieur).

## Installation

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
ollama pull gemma3:4b
```

## Pipeline

| Étape | Script | Rôle | Sortie |
|---|---|---|---|
| 1 | `etape1_ingestion.py` | Lecture multi-format, nettoyage, découpage en passages | tables `documents`, `passages` |
| 2 | `etape2_extraction.py` | Extraction structurée des champs RSE (RAG BM25 + LLM + contrôle qualité) | tables `extractions`, `dataset_rse` ; `data/dataset_rse.csv` / `.json` |
| 3 | `etape3_toxicite.py` | Détection de toxicité éthique (pré-filtre lexical + LLM) et verdict par document | tables `analyses_toxicite`, `verdicts` |
| 4 | `app.py` | Application Streamlit : dataset, toxicité, qualité des données, chatbot RAG | — |
| 5 | `etape5_evaluation.py` + page « Annotation » | Évaluation : annotation humaine en aveugle, précision / rappel / F1 / kappa, exactitude de l'extraction | tables `echantillon_evaluation`, `annotations` ; `evaluation/` |
| 6 | `pipeline.py` + page « Ajouter un rapport » | Dépôt d'un rapport et traitement complet en arrière-plan (file d'attente) | table `traitements` ; `data/logs/` |

```bash
python etape1_ingestion.py            # nouveaux fichiers ou fichiers modifiés uniquement
python etape1_ingestion.py --forcer   # tout ré-ingérer
python etape2_extraction.py           # extrait les champs non encore extraits (~3 min par groupe sur CPU)
python etape2_extraction.py --groupes emissions finances --forcer
python etape2_extraction.py --dataset # reconstruit seulement le dataset final
```

### Étape 2 : comment une valeur est extraite

1. **Recherche** : pour chaque groupe de champs (`champs.py`), BM25 (`recherche.py`) sélectionne 4–5 passages ;
   les passages des sections RSE sont favorisés et les sommaires ignorés.
2. **Génération** : le LLM renvoie, pour chaque champ, la valeur écrite, l'unité, le numéro du passage et une
   citation exacte (sortie JSON imposée par un schéma).
3. **Contrôle qualité** : la citation est recherchée dans le passage source (`verifie` / `approche` /
   `non_verifie`), les nombres sont normalisés (M€, tCO2e), le SIREN est validé (clé de Luhn).
   Seules les valeurs `verifie` ou `approche` entrent dans le dataset ; les autres restent dans `extractions`.
4. `company_size` est **calculée** (règle INSEE) et non demandée au LLM.
5. **Contrôles de cohérence** (table `anomalies`) :
   - `unite_contradictoire` (grave) : une même valeur publiée avec des unités incompatibles dans le rapport ;
     la valeur est corrigée selon l'unité majoritaire (statut `corrige`). Ex. Danone 2023 : « 21 659 » en
     ktonnes p. 185 et 263, mais en « millions de tonnes » p. 262 ;
   - `somme_scopes`, `ordre_grandeur_scopes`, `intensite_salarie` : vraisemblance des émissions ;
   - `donnees_climat_absentes` : informations climatiques attendues mais non publiées (transparence) ;
   - `extraction_colonne_annee` (info) : le LLM a lu la colonne N-1 d'un tableau ; valeur de l'année N retenue.
   Les anomalies `grave` / `attention` portent sur le rapport et serviront au score de toxicité (étape 3).

```bash
python etape2_extraction.py --reverifier   # réapplique contrôles + cohérence sans rappeler le LLM
```

### Étape 3 : toxicité éthique

```bash
python etape3_toxicite.py            # analyse les 40 passages les plus suspects par document (~1 h sur CPU)
python etape3_toxicite.py --max 8    # test rapide
python etape3_toxicite.py --verdict  # recalcule seulement les verdicts
```

**Taxonomie** (`taxonomie.py`) : grille éthique du cahier des charges adaptée aux rapports RSE.

| Catégorie | Dimension éthique (cahier des charges) |
|---|---|
| Greenwashing | Justice et équité / bonne foi |
| Social washing | Justice et équité |
| Langage vague ou invérifiable | Transparence |
| Objectif lointain sans jalons | Bonne foi |
| Omission ou minimisation | Transparence |
| Sélection favorable des données | Transparence / bonne foi |
| Atteintes aux personnes minimisées | Protection des vulnérables / discrimination / données personnelles |

**Démarche**
1. Périmètre : passages des sections RSE, hors sommaires et tableaux.
2. Pré-filtre lexical : chaque passage reçoit un score selon les indices de la taxonomie ; les
   `MAX_PASSAGES_TOXICITE` plus suspects sont retenus (contrainte de temps de calcul sur CPU).
3. LLM, par lots de 4 passages : éléments vérifiables relevés, justification, extrait exact, catégorie,
   gravité (faible / moyenne / élevée). L'extrait doit exister dans le passage (`extrait_verifie`).
4. Contre-vérification par règles (sans LLM, colonne `contestation`) : une détection est écartée si
   elle est contredite par le texte (« langage vague » alors que l'extrait contient un indicateur chiffré ;
   « objectif sans jalons » alors que l'extrait est chiffré et daté ou que le passage donne un jalon
   intermédiaire chiffré, sauf mention « à déterminer »). Le LLM propose, les règles vérifient.
5. Verdict par document :
   - score textuel = moyenne, sur les passages analysés, du poids de gravité (0,33 / 0,66 / 1)
     des passages toxiques (× 0,5 si l'extrait n'est pas retrouvé) ;
   - score données = 0,25 × anomalies graves + 0,10 × anomalies « attention » de l'étape 2 (max 1) ;
   - score global = 0,7 × textuel + 0,3 × données ; « toxique » si ≥ 0,35 (paramètres dans `config.py`).

**Limite à garder en tête** : les passages analysés sont les plus suspects selon le lexique, donc le
taux de passages toxiques n'est pas celui du rapport entier. Les documents restent comparables entre eux
car le même nombre de passages est analysé pour chacun. L'étape 5 mesurera la fiabilité du LLM.

### Étape 4 : application

```bash
streamlit run app.py
```

Le menu est organisé par usage (icônes Material Symbols, thème dans `.streamlit/config.toml`) :

| Section | Page | Contenu |
|---|---|---|
| — | Accueil | Accès directs aux actions, niveau de risque de chaque rapport analysé |
| Analyser | Analyse rapide (≤ 3 pages) | Toxicité d'un court extrait (fichier, texte collé, image si Tesseract) |
| Analyser | Ajouter un rapport complet | Dépôt d'un rapport et suivi du traitement en arrière-plan |
| Résultats | Tableau de bord | Vue d'ensemble du corpus (filtre par rapport) : indicateurs comparés (intensité carbone par M€ et par salarié, part du scope 3, neutralité visée), grille de qualité des données (statut de chaque champ, complétude), toxicité comparée (composition du score vs seuil, répartition des catégories) |
| Résultats | Toxicité éthique | Onglets *Synthèse* (niveau de risque, composition du score vs seuil, raisons, catégories), *Passages* (filtres, extrait surligné, détections contestées), *Transparence des données*, *Comparaison* |
| Résultats | Données extraites | Fiche comparative (une colonne par rapport, libellés et nombres en français), export CSV / JSON (format d'origine), provenance de chaque valeur |
| Résultats | Qualité des données | Défauts du rapport (comptent dans le score) et corrections de l'extraction, fiabilité, performances du LLM |
| Explorer | Assistant questions-réponses | Passages retrouvés par BM25 + valeurs vérifiées du dataset (`[D]`, prioritaires pour les chiffres) ; mode « recherche seule » instantané |
| Évaluation | Annotation & évaluation | Annotation en aveugle (aucune réponse présélectionnée), métriques, import / export |

### Étape 5 : évaluation

```bash
python etape5_evaluation.py preparer   # échantillon : 40 passages suspects + 20 témoins tirés au hasard (graine 42)
python etape5_evaluation.py temoin     # le LLM analyse aussi les témoins (~35 min), sans effet sur le verdict
streamlit run app.py                   # page « Annotation & évaluation » : annoter les 60 passages
python etape5_evaluation.py evaluer    # -> evaluation/rapport_evaluation.md et resultats_evaluation.json
```

**Toxicité** : l'annotateur juge chaque passage **en aveugle** (ni la réponse du LLM ni le groupe ne sont
affichés, l'ordre est mélangé). On compare au jugement humain :

| Méthode | Prédiction |
|---|---|
| Lexique seul | toxique si le score lexical atteint le seuil du pré-filtre |
| LLM seul | réponse brute du LLM |
| LLM + règles | réponse du LLM après contre-vérification |
| Pipeline complet | comportement réel : un passage écarté par le pré-filtre n'est jamais signalé |

Métriques : précision, rappel, F1, exactitude, kappa de Cohen, accord sur la catégorie ; par groupe
(suspects / témoins). Le groupe témoin mesure ce que le pré-filtre laisse passer.

**Extraction** : `evaluation/verite_extraction.csv` contient la valeur attendue de chaque champ
(« ABSENT » si le rapport ne la publie pas) ou un jugement manuel (`correct` / `partiel` / `incorrect`)
pour les textes libres. Les valeurs Danone ont été pré-remplies d'après le PDF : **à confirmer** (colonne
`confirme_par`). On compare le système complet au « LLM brut » (sans vérification des citations ni contrôles).

### Étape 6 : ajouter des rapports (traitement en arrière-plan)

Dans l'application, page **« Ajouter un rapport »** : déposer le fichier, indiquer l'entreprise et l'année,
cliquer sur « Lancer l'analyse ». Le rapport est enregistré dans `documents/`, puis un processus de travail
indépendant enchaîne ingestion → extraction → contrôles → toxicité → verdict. La page affiche l'avancement
(rafraîchi toutes les 10 s) et le journal de chaque traitement.

- Les rapports sont traités **un par un** (le LLM local ne fait qu'une chose à la fois) ; les suivants attendent.
- Le travail continue si l'application est fermée ; après un redémarrage du PC, le bouton
  « Reprendre les traitements » relance la file, et chaque étape reprend là où elle s'était arrêtée.
- En ligne de commande : `python pipeline.py chemin/rapport.pdf --entreprise "Nom" --annee 2023`.

**Rapports en anglais** : la langue est détectée à l'ingestion (`documents.langue`). Pour un document
anglais, on utilise des requêtes de recherche et un lexique de toxicité anglais, la lecture des nombres à
l'anglaise (« 21,659.5 »), les unités anglaises (Mt CO2e, thousand tonnes…) et des règles de
contre-vérification bilingues. Les montants en dollars sont convertis en M€ au taux de change annuel moyen
de la BCE (`USD_PAR_EUR` dans `champs.py`) ; si le taux de l'année manque, la valeur est rejetée.

**Sections des PDF** : si le PDF contient une table des matières intégrée (signets), elle donne les
sections (« chapitre > section ») ; sinon on lit les en-têtes de page.

### Analyse rapide d'un court extrait (page « Analyse rapide »)

Pour juger rapidement un extrait de rapport RSE sans l'ajouter au corpus : déposer un **PDF, DOCX ou TXT de
3 pages maximum**, coller du texte, ou (si Tesseract est installé) déposer une **image** ou un PDF scanné.
La page affiche la durée estimée avant de lancer (environ 2 min par passage de ~1 000 caractères sur CPU ;
une page de rapport dense ≈ 6 à 7 passages ≈ 12 min).

- Tous les passages sont analysés (pas de pré-filtre), puis contre-vérifiés par les mêmes règles qu'à l'étape 3.
- Score = gravité moyenne sur **tous** les passages de l'extrait ; « toxique » si ≥ `SEUIL_TOXIQUE`.
- Résultats enregistrés à part (table `analyses_rapides`, historique dans la page) : n'affectent ni le dataset,
  ni les verdicts, ni l'évaluation.
- **Exécution en arrière-plan** : « Lancer l'analyse » démarre un processus indépendant
  (`analyse_rapide.py --job <id>`, journal dans `data/rapides/`). On peut changer de page ou fermer l'onglet :
  un indicateur de chargement reste visible dans la barre latérale de toutes les pages (rapports complets
  compris) et une notification s'affiche à la fin. Une analyse rapide à la fois ; une analyse interrompue
  (PC éteint) peut être relancée depuis la page.
- Limites dans `config.py` : `MAX_PAGES_ANALYSE_RAPIDE` (PDF), `MAX_CARACTERES_ANALYSE_RAPIDE` (autres entrées).
- Les paragraphes sont regroupés en passages d'environ 1 000 caractères : un texte très court forme un seul passage.

**Images et OCR** : le LLM `gemma3:4b` a été testé pour lire les images : ~10 min par page et il *reformule*
le texte au lieu de le recopier, ce qui fausserait l'analyse. La lecture d'images utilise donc **Tesseract**
(à installer : installateur Windows « UB-Mannheim/tesseract », langues French + English, dossier
`C:\Program Files\Tesseract-OCR`). Sans Tesseract, la page fonctionne pour les fichiers texte et le texte collé.

## Base de données : SQLite ou Oracle

Par défaut, ETICS utilise Oracle (schéma `ETICS` de la base `FREEPDB1`). Il peut aussi utiliser
SQLite (`data/etics.db`), avec le même code : `db.py` choisit la base, et `db_oracle.py` traduit les
requêtes écrites pour SQLite (paramètres `?`, `INSERT OR REPLACE`, `LIMIT`, colonne `date`, `lastrowid`).

- Connexion Oracle : fichier local `oracle.env` (utilisateur, mot de passe, DSN) — à ne pas partager.
- Copier les données SQLite vers Oracle (la base SQLite n'est pas modifiée) :
  `venv/Scripts/python.exe migrer_oracle.py` (ajouter `--vider` pour remplacer des données déjà copiées).
- Lancer l'application (Oracle) : `venv/Scripts/streamlit.exe run app.py` — Oracle doit être démarré.
- Revenir à SQLite (PowerShell) : `$env:ETICS_BASE = "sqlite"; venv/Scripts/streamlit.exe run app.py`
  Les traitements en arrière-plan héritent du choix.
- Les deux bases sont indépendantes : ce qui est analysé avec l'une n'apparaît pas dans l'autre
  (relancer `migrer_oracle.py --vider` pour recopier SQLite vers Oracle).

## Ajouter des documents

Déposer les fichiers dans `documents/`. Nommage conseillé : `Entreprise_Annee.ext` (ex. `Danone_2023.pdf`).
Sinon, renseigner `documents/metadonnees.csv` (séparateur `;`) :

```
fichier;entreprise;annee;type_document
deudanone2023interactive.pdf;Danone;2023;Document d'enregistrement universel
```

## Organisation

```
config.py            paramètres (chemins, modèle, tailles de passages)
db.py                schéma SQLite
llm.py               client Ollama (erreurs explicites, sorties JSON contraintes)
etape1_ingestion.py  étape 1
champs.py            champs du dataset, requêtes de recherche, consignes
recherche.py         moteur de recherche BM25 (le « R » de RAG)
etape2_extraction.py étape 2
taxonomie.py         catégories de toxicité éthique, définitions, lexiques
etape3_toxicite.py   étape 3
app.py               étape 4 (point d'entrée Streamlit)
etape5_evaluation.py étape 5
pipeline.py          étape 6 : file des traitements et processus de travail en arrière-plan
analyse_rapide.py    analyse rapide d'un court extrait (≤ 3 pages, texte ou image)
evaluation/          vérité de référence, rapport et résultats d'évaluation
interface/           pages de l'application
documents/           rapports à analyser
data/etics.db        base de données produite
ancien/              première version du prototype (conservée pour comparaison)
```
#   P r o j e t - E t i c s  
 