"""Base de données du projet : schéma et connexion.

Deux bases possibles, choisies par config.BASE (variable d'environnement ETICS_BASE) :
- "sqlite" (par défaut) : fichier data/etics.db, schéma ci-dessous ;
- "oracle" : schéma ETICS, défini dans db_oracle.py, qui traduit les requêtes écrites pour SQLite.
Le reste du projet n'appelle que connexion() et ecrire_table().
"""
import sqlite3

from config import BASE, CHEMIN_BD, DOSSIER_DATA

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fichier         TEXT NOT NULL UNIQUE,
    format          TEXT NOT NULL,
    entreprise      TEXT,
    annee           INTEGER,
    type_document   TEXT,
    nb_pages        INTEGER,
    nb_passages     INTEGER,
    empreinte_sha256 TEXT NOT NULL,
    date_ingestion  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS passages (
    passage_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id       INTEGER NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    ordre        INTEGER NOT NULL,      -- position du passage dans le document
    page         INTEGER,               -- page du PDF (NULL si le format n'a pas de pages)
    section      TEXT,                  -- titre de section détecté (en-tête de page, titre Word, feuille Excel)
    texte        TEXT NOT NULL,
    nb_caracteres INTEGER NOT NULL,
    est_tableau  INTEGER NOT NULL DEFAULT 0,  -- 1 si le passage ressemble à un tableau chiffré
    est_sommaire INTEGER NOT NULL DEFAULT 0   -- 1 si le passage provient d'un sommaire
);

CREATE INDEX IF NOT EXISTS idx_passages_doc ON passages(doc_id, ordre);

-- Étape 2 : une ligne par (document, champ) extrait, avec sa preuve
CREATE TABLE IF NOT EXISTS extractions (
    doc_id        INTEGER NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    champ         TEXT NOT NULL,
    groupe        TEXT NOT NULL,
    valeur        TEXT,                 -- valeur normalisée (nombre dans l'unité cible, année, oui/non, texte)
    valeur_brute  TEXT,                 -- valeur telle qu'écrite dans le rapport
    unite         TEXT,                 -- unité telle qu'écrite dans le rapport
    passage_id    INTEGER REFERENCES passages(passage_id) ON DELETE SET NULL,
    page          INTEGER,
    citation      TEXT,                 -- extrait exact servant de preuve
    statut        TEXT NOT NULL,        -- verifie | approche | non_verifie | invalide | absent
    modele        TEXT,
    date_extraction TEXT NOT NULL,
    PRIMARY KEY (doc_id, champ)
);

-- Étape 2 : anomalies de qualité des données détectées dans les valeurs extraites
CREATE TABLE IF NOT EXISTS anomalies (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id    INTEGER NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    regle     TEXT NOT NULL,          -- identifiant du contrôle (ex. somme_scopes)
    gravite   TEXT NOT NULL,          -- info | attention | grave
    champs    TEXT NOT NULL,          -- champs concernés
    detail    TEXT NOT NULL
);

-- Étape 3 : analyse de toxicité de chaque passage soumis au LLM
CREATE TABLE IF NOT EXISTS analyses_toxicite (
    passage_id      INTEGER PRIMARY KEY REFERENCES passages(passage_id) ON DELETE CASCADE,
    doc_id          INTEGER NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    signal_lexical  REAL NOT NULL,     -- score du pré-filtre lexical
    indices         TEXT,              -- termes du lexique trouvés (JSON {catégorie: [termes]})
    categorie_lexicale TEXT,           -- catégorie dominante selon le lexique seul (méthode de référence)
    toxique         INTEGER NOT NULL,  -- 1 si le LLM juge le passage toxique
    categorie       TEXT NOT NULL,     -- catégorie de la taxonomie (ou « aucune »)
    gravite         TEXT,              -- faible | moyenne | elevee
    extrait         TEXT,              -- phrase problématique citée par le LLM
    extrait_verifie INTEGER NOT NULL DEFAULT 0,  -- 1 si l'extrait existe vraiment dans le passage
    justification   TEXT,
    modele          TEXT,
    duree_s         REAL,
    date_analyse    TEXT NOT NULL
);

-- Étape 3 : verdict de toxicité par document
CREATE TABLE IF NOT EXISTS verdicts (
    doc_id          INTEGER PRIMARY KEY REFERENCES documents(doc_id) ON DELETE CASCADE,
    nb_passages_rse INTEGER,           -- passages du périmètre RSE
    nb_analyses     INTEGER,           -- passages soumis au LLM
    nb_toxiques     INTEGER,
    score_textuel   REAL,              -- 0..1, issu des passages toxiques
    score_donnees   REAL,              -- 0..1, issu des anomalies de qualité des données (étape 2)
    score_global    REAL,              -- 0..1
    niveau          TEXT,              -- faible | modere | eleve
    verdict         TEXT,              -- toxique | non_toxique
    repartition     TEXT,              -- JSON {catégorie: nombre}
    raisons         TEXT,              -- explication lisible du verdict
    date_verdict    TEXT NOT NULL
);

-- Étape 5 : échantillon de passages à annoter (passages suspects analysés + groupe témoin tiré au hasard)
CREATE TABLE IF NOT EXISTS echantillon_evaluation (
    passage_id  INTEGER PRIMARY KEY REFERENCES passages(passage_id) ON DELETE CASCADE,
    doc_id      INTEGER NOT NULL,
    groupe      TEXT NOT NULL,         -- suspects | temoin
    ordre       INTEGER NOT NULL       -- ordre de présentation mélangé (l'annotateur ne connaît pas le groupe)
);

-- Étape 5 : annotations humaines (vérité de référence), faites sans voir la réponse du LLM
CREATE TABLE IF NOT EXISTS annotations (
    passage_id  INTEGER PRIMARY KEY REFERENCES passages(passage_id) ON DELETE CASCADE,
    toxique     INTEGER NOT NULL,
    categorie   TEXT NOT NULL,          -- catégorie de la taxonomie ou « aucune »
    commentaire TEXT,
    annotateur  TEXT,
    date        TEXT NOT NULL
);

-- Étape 6 : file des traitements lancés depuis l'application (un rapport = un traitement)
CREATE TABLE IF NOT EXISTS traitements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fichier     TEXT NOT NULL,
    doc_id      INTEGER,
    statut      TEXT NOT NULL,          -- en_attente | en_cours | termine | erreur
    etape       TEXT,                   -- étape en cours, lisible par l'utilisateur
    progression REAL NOT NULL DEFAULT 0, -- 0..1
    max_passages INTEGER,               -- passages analysés pour la toxicité
    message     TEXT,                   -- détail ou message d'erreur
    cree_le     TEXT NOT NULL,
    debut       TEXT,
    fin         TEXT
);

-- Analyses rapides de courts extraits (séparées du corpus : n'affectent ni le dataset ni l'évaluation)
CREATE TABLE IF NOT EXISTS analyses_rapides (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,
    nom         TEXT NOT NULL,          -- nom du fichier ou titre saisi
    source      TEXT NOT NULL,          -- fichier | image | texte
    nb_pages    INTEGER,
    langue      TEXT,
    nb_passages INTEGER,
    nb_toxiques INTEGER,
    score       REAL,
    niveau      TEXT,
    verdict     TEXT,
    duree_s     REAL,
    resultat    TEXT NOT NULL,          -- JSON : passages, jugements, contestations, répartition
    statut      TEXT NOT NULL DEFAULT 'termine',  -- en_cours | termine | erreur (analyse en arrière-plan)
    etape       TEXT,                   -- avancement lisible par l'utilisateur
    progression REAL NOT NULL DEFAULT 0, -- 0..1
    message     TEXT,                   -- message d'erreur
    pid         INTEGER                 -- processus qui exécute l'analyse
);

-- Journal des appels au LLM (durées, erreurs) : utile pour mesurer les performances
CREATE TABLE IF NOT EXISTS journal_llm (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id      INTEGER,
    etape       TEXT NOT NULL,
    tache       TEXT,
    duree_s     REAL,
    erreur      TEXT,
    date        TEXT NOT NULL
);
"""


def connexion():
    if BASE == "oracle":
        from db_oracle import ConnexionOracle
        return ConnexionOracle()
    DOSSIER_DATA.mkdir(exist_ok=True)
    con = sqlite3.connect(CHEMIN_BD)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    # migrations : colonnes ajoutées après la création initiale des tables
    colonnes = {r[1] for r in con.execute("PRAGMA table_info(analyses_toxicite)")}
    if "contestation" not in colonnes:
        con.execute("ALTER TABLE analyses_toxicite ADD COLUMN contestation TEXT")
    if "langue" not in {r[1] for r in con.execute("PRAGMA table_info(documents)")}:
        con.execute("ALTER TABLE documents ADD COLUMN langue TEXT NOT NULL DEFAULT 'fr'")
    if "origine" not in colonnes:   # selection : compte dans le verdict ; temoin : sert seulement à l'évaluation
        con.execute("ALTER TABLE analyses_toxicite ADD COLUMN origine TEXT NOT NULL DEFAULT 'selection'")
    colonnes = {r[1] for r in con.execute("PRAGMA table_info(analyses_rapides)")}
    for colonne, definition in [("statut", "TEXT NOT NULL DEFAULT 'termine'"), ("etape", "TEXT"),
                                ("progression", "REAL NOT NULL DEFAULT 0"), ("message", "TEXT"), ("pid", "INTEGER")]:
        if colonne not in colonnes:   # analyses rapides exécutées en arrière-plan
            con.execute(f"ALTER TABLE analyses_rapides ADD COLUMN {colonne} {definition}")
    return con


def ecrire_table(con, df, nom: str) -> None:
    """Remplace la table `nom` par le contenu du DataFrame (équivalent de to_sql avec if_exists="replace")."""
    if BASE == "oracle":
        from db_oracle import ecrire_table as ecrire_oracle
        ecrire_oracle(con, df, nom)
    else:
        df.to_sql(nom, con, if_exists="replace", index=False)
