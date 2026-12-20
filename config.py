"""Configuration centrale du projet ETICS."""
import os
from pathlib import Path

RACINE = Path(__file__).parent
DOSSIER_DOCUMENTS = RACINE / "documents"
DOSSIER_DATA = RACINE / "data"
CHEMIN_BD = DOSSIER_DATA / "etics.db"

# --- Base de données : "oracle" (schéma ETICS, par défaut) ou "sqlite" (fichier data/etics.db) ---
# Connexion Oracle dans oracle.env (voir db_oracle.py). Pour revenir à SQLite : variable ETICS_BASE=sqlite.
BASE = os.environ.get("ETICS_BASE", "oracle").strip().lower()
FICHIER_ORACLE = RACINE / "oracle.env"
# Métadonnées saisies à la main (prioritaires sur celles déduites du nom de fichier)
CHEMIN_METADONNEES = DOSSIER_DOCUMENTS / "metadonnees.csv"

FORMATS_ACCEPTES = {".pdf", ".docx", ".xlsx", ".xls", ".csv", ".txt"}

# --- Découpage en passages (chunks) ---
TAILLE_CIBLE_PASSAGE = 1000   # caractères
TAILLE_MAX_PASSAGE = 1600
TAILLE_MIN_PASSAGE = 60

# --- LLM local (Ollama) ---
OLLAMA_URL = "http://localhost:11434"
MODELE_LLM = "gemma3:4b"
TEMPERATURE = 0.1
TAILLE_CONTEXTE = 8192        # tokens : prompt + passages + réponse
MAX_TOKENS_REPONSE = 1500     # plafond de génération : évite qu'une réponse qui s'emballe bloque ~25 min
TIMEOUT_LLM = 1200            # secondes (CPU sans GPU : un lot de 4 passages prend 7 à 8 min, plus si le PC est chargé)
NB_ESSAIS_LLM = 2

# --- Analyse rapide (court extrait de rapport RSE, page « Analyse rapide ») ---
MAX_PAGES_ANALYSE_RAPIDE = 3          # au-delà, utiliser « Ajouter un rapport » (traitement en arrière-plan)
MAX_CARACTERES_ANALYSE_RAPIDE = 9000  # ~3 pages de texte dense (DOCX, TXT, texte collé, image)

# Agent de rattrapage (agent_rattrapage.py) : relance les champs absents ou rejetés après l'extraction
RATTRAPAGE = True             # lancé automatiquement dans le pipeline complet (+10 à 15 min par rapport environ)
RATTRAPAGE_ESSAIS = 2         # stratégies essayées au plus par champ

# --- Étape 3 : toxicité ---
MAX_PASSAGES_TOXICITE = 20    # passages soumis au LLM par document (les plus suspects selon le lexique) ; 20 = réglage des lots du corpus (~35 min sur CPU)
SEUIL_TOXIQUE = 0.35          # score global à partir duquel un document est jugé « toxique »
SEUIL_MODERE = 0.20           # en dessous : niveau « faible »
POIDS_TEXTUEL = 0.7           # part des passages toxiques dans le score global
POIDS_DONNEES = 0.3           # part des anomalies de qualité des données (étape 2)
