"""ÉTAPE 1 — Ingestion des documents non structurés.

Lit tous les fichiers du dossier `documents/` (PDF, DOCX, XLSX/XLS, CSV, TXT),
nettoie le texte, le découpe en passages d'environ 1 000 caractères et enregistre
le tout dans la base SQLite `data/etics.db` (tables `documents` et `passages`).

Usage :
    python etape1_ingestion.py            # ingère les nouveaux fichiers / fichiers modifiés
    python etape1_ingestion.py --forcer   # ré-ingère tout
"""
import argparse
import hashlib
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from config import (CHEMIN_METADONNEES, DOSSIER_DOCUMENTS, FORMATS_ACCEPTES,
                    TAILLE_CIBLE_PASSAGE, TAILLE_MAX_PASSAGE, TAILLE_MIN_PASSAGE)
from db import connexion


@dataclass
class Bloc:
    """Unité de texte élémentaire lue dans un document, avant regroupement en passages."""
    texte: str
    page: int | None = None
    section: str | None = None
    est_tableau: bool = False
    est_sommaire: bool = False


# ---------------------------------------------------------------------------
# Nettoyage du texte
# ---------------------------------------------------------------------------

def nettoyer(texte: str) -> str:
    texte = unicodedata.normalize("NFKC", texte)
    # supprime les caractères de police d'icônes (zone d'usage privé) et de contrôle
    texte = "".join(c for c in texte if unicodedata.category(c) not in ("Co", "Cc") or c == "\n")
    texte = texte.replace("■", "• ").replace("­", "")
    texte = re.sub(r"(?<!\S)ó(?!\S)", "", texte)        # pictogramme isolé mal encodé dans les PDF InDesign
    texte = re.sub(r"(\w)-\n(\w)", r"\1\2", texte)      # mots coupés en fin de ligne
    texte = re.sub(r"\s*\n\s*", " ", texte)              # retours à la ligne -> espace
    texte = re.sub(r"[ \t]+", " ", texte)
    return texte.strip()


def ressemble_a_un_tableau(texte: str) -> bool:
    """Vrai si au moins 20 % des mots sont des nombres / pourcentages / tirets de tableau."""
    mots = texte.split()
    if not mots:
        return False
    nombres = sum(bool(re.fullmatch(r"[-+(]?[\d.,%]+\)?|-", m)) for m in mots)
    return nombres / len(mots) >= 0.20


# ---------------------------------------------------------------------------
# Lecteurs par format : chacun renvoie (liste de Blocs, nombre de pages)
# ---------------------------------------------------------------------------

def sections_depuis_signets(toc: list, nb_pages: int) -> dict[int, str]:
    """Section de chaque page d'après la table des matières intégrée au PDF (signets).

    On garde les deux premiers niveaux utiles (« chapitre > section ») ; un niveau qui ne contient
    qu'une entrée (le titre du document) est ignoré."""
    niveaux = sorted({niveau for niveau, _, _ in toc})
    while niveaux and sum(n == niveaux[0] for n, _, _ in toc) == 1:
        niveaux.pop(0)
    niveaux = niveaux[:2]
    if not niveaux:
        return {}
    courant, sections, i = {}, {}, 0
    entrees = [(n, re.sub(r"\s+", " ", titre).strip(), page) for n, titre, page in toc if n in niveaux]
    for page in range(1, nb_pages + 1):
        while i < len(entrees) and entrees[i][2] <= page:
            niveau, titre, _ = entrees[i]
            courant[niveau] = titre
            if niveau == niveaux[0] and len(niveaux) > 1:
                courant.pop(niveaux[1], None)               # nouveau chapitre : la section précédente s'arrête
            i += 1
        if courant:
            sections[page] = " > ".join(courant[n] for n in niveaux if n in courant)
    return sections


def lire_pdf(chemin):
    import pymupdf

    doc = pymupdf.open(chemin)
    # Les signets du PDF, quand ils existent, donnent des sections plus fiables que les en-têtes de page
    signets = sections_depuis_signets(doc.get_toc(), len(doc))
    blocs = []
    for num_page, page in enumerate(doc, start=1):
        hauteur, largeur = page.rect.height, page.rect.width
        entete, corps = [], []
        for x0, y0, x1, y1, texte, _, type_bloc in page.get_text("blocks"):
            if type_bloc != 0 or not texte.strip():
                continue                                   # images
            if y1 < hauteur * 0.07:
                entete.append(texte)                       # en-tête : donne la section
            elif y0 > hauteur * 0.95:
                continue                                   # pied de page
            elif x0 > largeur * 0.95 or (x1 - x0 < 15 and len(texte.strip()) < 4):
                continue                                   # onglets latéraux
            else:
                corps.append(texte)

        section = signets.get(num_page) or " > ".join(
            nettoyer(t) for t in entete if nettoyer(t).upper() != "SOMMAIRE"
        ) or None
        # Page de sommaire : la majorité des blocs sont « un titre + un numéro de page »
        nb_entrees = sum(bool(re.search(r"[^\W\d]{3}.*\n\s*\d{1,3}\s*$", t, re.S)) for t in corps)
        est_sommaire = nb_entrees >= 8 and nb_entrees >= 0.5 * len(corps)

        for t in corps:
            propre = nettoyer(t)
            if propre:
                blocs.append(Bloc(propre, num_page, section,
                                  ressemble_a_un_tableau(propre), est_sommaire))
    nb_pages = len(doc)
    doc.close()                    # sous Windows, un PDF resté ouvert ne peut plus être déplacé ni supprimé
    return blocs, nb_pages


def lire_docx(chemin):
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(chemin)
    blocs, section = [], None
    for element in document.element.body.iterchildren():
        if element.tag.endswith("}p"):
            para = Paragraph(element, document)
            texte = nettoyer(para.text)
            if not texte:
                continue
            style = (para.style.name or "").lower() if para.style is not None else ""
            if style.startswith(("heading", "titre", "title")):
                section = texte
            blocs.append(Bloc(texte, None, section))
        elif element.tag.endswith("}tbl"):
            table = Table(element, document)
            for ligne in table.rows:
                cellules = [nettoyer(c.text) for c in ligne.cells]
                texte = " | ".join(dict.fromkeys(c for c in cellules if c))  # cellules fusionnées en double
                if texte:
                    blocs.append(Bloc(texte, None, section, est_tableau=True))
    return blocs, None


def lire_tableur(chemin):
    if chemin.suffix.lower() == ".csv":
        feuilles = {chemin.stem: pd.read_csv(chemin, sep=None, engine="python", dtype=str)}
    else:
        feuilles = pd.read_excel(chemin, sheet_name=None, dtype=str)
    blocs = []
    for nom, df in feuilles.items():
        df = df.dropna(how="all").dropna(axis=1, how="all").fillna("")
        for _, ligne in df.iterrows():
            texte = " ; ".join(f"{col} : {val}" for col, val in ligne.items() if str(val).strip())
            if texte:
                blocs.append(Bloc(nettoyer(texte), None, str(nom), est_tableau=True))
    return blocs, None


def lire_txt(chemin):
    contenu = chemin.read_text(encoding="utf-8", errors="replace")
    blocs = [Bloc(nettoyer(p)) for p in re.split(r"\n\s*\n", contenu) if p.strip()]
    return blocs, None


LECTEURS = {".pdf": lire_pdf, ".docx": lire_docx, ".xlsx": lire_tableur,
            ".xls": lire_tableur, ".csv": lire_tableur, ".txt": lire_txt}


# ---------------------------------------------------------------------------
# Regroupement des blocs en passages
# ---------------------------------------------------------------------------

def regrouper_en_passages(blocs: list[Bloc]) -> list[Bloc]:
    """Fusionne les blocs consécutifs d'une même page / section jusqu'à ~TAILLE_CIBLE caractères.

    Un passage ne chevauche jamais deux pages : la référence de page reste exacte.
    """
    passages, courant = [], None

    def vider():
        if courant and len(courant.texte) >= TAILLE_MIN_PASSAGE:
            courant.est_tableau = ressemble_a_un_tableau(courant.texte)
            passages.append(courant)

    for bloc in blocs:
        meme_zone = courant and bloc.page == courant.page and bloc.section == courant.section
        trop_long = courant and len(courant.texte) + len(bloc.texte) > TAILLE_MAX_PASSAGE
        assez_long = courant and len(courant.texte) >= TAILLE_CIBLE_PASSAGE
        if not meme_zone or trop_long or assez_long:
            vider()
            courant = Bloc(bloc.texte, bloc.page, bloc.section, est_sommaire=bloc.est_sommaire)
        else:
            courant.texte += " " + bloc.texte
    vider()

    # Un bloc isolé très long (ex. un tableau entier) est coupé proprement
    resultat = []
    for p in passages:
        if len(p.texte) <= TAILLE_MAX_PASSAGE:
            resultat.append(p)
            continue
        phrases = re.split(r"(?<=[.;:!?])\s+", p.texte)
        morceau = ""
        for ph in phrases:
            if morceau and len(morceau) + len(ph) > TAILLE_CIBLE_PASSAGE:
                resultat.append(Bloc(morceau, p.page, p.section, p.est_tableau, p.est_sommaire))
                morceau = ""
            morceau = f"{morceau} {ph}".strip()
            while len(morceau) > TAILLE_MAX_PASSAGE:        # aucune ponctuation : coupe brute
                resultat.append(Bloc(morceau[:TAILLE_CIBLE_PASSAGE], p.page, p.section,
                                     p.est_tableau, p.est_sommaire))
                morceau = morceau[TAILLE_CIBLE_PASSAGE:]
        if morceau:
            resultat.append(Bloc(morceau, p.page, p.section, p.est_tableau, p.est_sommaire))
    return resultat


# ---------------------------------------------------------------------------
# Métadonnées (entreprise, année)
# ---------------------------------------------------------------------------

def charger_metadonnees() -> dict:
    if not CHEMIN_METADONNEES.exists():
        return {}
    df = pd.read_csv(CHEMIN_METADONNEES, sep=";", dtype=str).fillna("")
    return {ligne["fichier"]: ligne for ligne in df.to_dict("records")}


def deduire_metadonnees(chemin, saisies: dict) -> dict:
    """Priorité aux métadonnées saisies dans metadonnees.csv, sinon déduction depuis le nom."""
    ligne = saisies.get(chemin.name, {})
    annee = ligne.get("annee") or (re.search(r"(?:19|20)\d{2}", chemin.stem) or [None])[0]
    entreprise = ligne.get("entreprise") or re.sub(
        r"[_\-\s]*(?:19|20)\d{2}.*$", "", chemin.stem).replace("_", " ").strip() or chemin.stem
    return {
        "entreprise": entreprise,
        "annee": int(annee) if annee else None,
        "type_document": ligne.get("type_document") or None,
    }


def empreinte(chemin) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

MOTS_FR = {"le", "la", "les", "des", "et", "est", "pour", "dans", "une", "sur", "du", "par", "au", "aux"}
MOTS_EN = {"the", "and", "of", "to", "in", "is", "for", "on", "with", "by", "as", "are", "its", "which"}


def detecter_langue(passages: list[Bloc]) -> str:
    """« fr » ou « en », d'après la fréquence des mots outils sur un échantillon de passages."""
    mots = " ".join(p.texte for p in passages[:200]).lower().split()
    fr = sum(m in MOTS_FR for m in mots)
    en = sum(m in MOTS_EN for m in mots)
    return "en" if en > fr else "fr"


def ingerer_fichier(con, chemin, saisies: dict | None = None, forcer: bool = False) -> int | None:
    """Ingère un fichier et renvoie son doc_id (None si lecture impossible).
    Un fichier déjà ingéré et inchangé n'est pas relu (sauf `forcer`)."""
    saisies = charger_metadonnees() if saisies is None else saisies
    sha = empreinte(chemin)
    existant = con.execute("SELECT doc_id, empreinte_sha256 FROM documents WHERE fichier = ?",
                           (chemin.name,)).fetchone()
    if existant and existant["empreinte_sha256"] == sha and not forcer:
        print(f"= {chemin.name} : déjà ingéré, inchangé")
        return existant["doc_id"]
    if existant:
        con.execute("DELETE FROM documents WHERE doc_id = ?", (existant["doc_id"],))

    try:
        blocs, nb_pages = LECTEURS[chemin.suffix.lower()](chemin)
    except Exception as e:  # un fichier illisible ne doit pas bloquer les autres
        print(f"! {chemin.name} : lecture impossible ({e})")
        return None
    passages = regrouper_en_passages(blocs)
    meta = deduire_metadonnees(chemin, saisies)
    langue = detecter_langue(passages)

    cur = con.execute(
        """INSERT INTO documents (fichier, format, entreprise, annee, type_document, langue,
                                  nb_pages, nb_passages, empreinte_sha256, date_ingestion)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (chemin.name, chemin.suffix.lower().lstrip("."), meta["entreprise"], meta["annee"],
         meta["type_document"], langue, nb_pages, len(passages), sha,
         datetime.now().isoformat(timespec="seconds")))
    doc_id = cur.lastrowid
    con.executemany(
        """INSERT INTO passages (doc_id, ordre, page, section, texte, nb_caracteres,
                                 est_tableau, est_sommaire)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [(doc_id, i, p.page, p.section, p.texte, len(p.texte), int(p.est_tableau),
          int(p.est_sommaire)) for i, p in enumerate(passages)])
    con.commit()
    print(f"+ {chemin.name} : {meta['entreprise']} {meta['annee']} ({langue}) — "
          f"{nb_pages or '-'} pages, {len(passages)} passages")
    return doc_id


def ingerer(forcer: bool = False) -> None:
    con = connexion()
    saisies = charger_metadonnees()
    fichiers = sorted(f for f in DOSSIER_DOCUMENTS.iterdir()
                      if f.suffix.lower() in FORMATS_ACCEPTES and f.name != CHEMIN_METADONNEES.name)
    if not fichiers:
        sys.exit(f"Aucun document trouvé dans {DOSSIER_DOCUMENTS}")
    for chemin in fichiers:
        ingerer_fichier(con, chemin, saisies, forcer)
    con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--forcer", action="store_true", help="ré-ingère tous les documents")
    ingerer(parser.parse_args().forcer)
