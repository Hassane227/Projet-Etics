"""Analyse rapide de la toxicité éthique d'un court extrait de rapport RSE (3 pages maximum).

Entrées acceptées : PDF, DOCX, TXT, texte collé, et images (PNG, JPG) ou PDF scannés si l'OCR
Tesseract est installé. Contrairement à l'étape 3, TOUS les passages sont analysés (pas de pré-filtre,
le document est court) ; on applique ensuite les mêmes règles de contre-vérification.

Le résultat est enregistré à part (table `analyses_rapides`) : il n'affecte ni le dataset,
ni les verdicts des rapports complets, ni l'évaluation.

L'analyse s'exécute dans un processus indépendant (`python analyse_rapide.py --job <id>`) : l'utilisateur
peut changer de page ou fermer l'onglet, elle continue ; l'avancement est écrit dans `analyses_rapides`.

Pourquoi pas le LLM pour lire les images ? Testé : gemma3:4b met ~10 min par page sur CPU et
reformule le texte au lieu de le recopier, ce qui fausserait l'analyse de toxicité.
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from config import (DOSSIER_DATA, MAX_CARACTERES_ANALYSE_RAPIDE, MAX_PAGES_ANALYSE_RAPIDE, RACINE, SEUIL_MODERE,
                    SEUIL_TOXIQUE)
from db import connexion
from etape1_ingestion import Bloc, LECTEURS, detecter_langue, nettoyer, regrouper_en_passages
from etape3_toxicite import TAILLE_LOT, contre_verifier, juger_lot
from taxonomie import POIDS_GRAVITE

FORMATS_FICHIER = {".pdf", ".docx", ".txt"}
FORMATS_IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
CHEMINS_TESSERACT = [r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                     r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"]


class AnalyseRapideErreur(ValueError):
    """Entrée refusée (trop longue, format non pris en charge, OCR indisponible…)."""


# ---------------------------------------------------------------------------
# OCR (optionnel) : Tesseract
# ---------------------------------------------------------------------------

def tesseract_disponible() -> bool:
    try:
        import pytesseract
    except ImportError:
        return False
    if not shutil.which("tesseract"):
        for chemin in CHEMINS_TESSERACT:
            if Path(chemin).exists():
                pytesseract.pytesseract.tesseract_cmd = chemin
                break
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def ocr(image_png: bytes) -> str:
    """Recopie le texte d'une image (français + anglais si les deux langues sont installées)."""
    import pytesseract
    from PIL import Image

    langues = set(pytesseract.get_languages(config=""))
    lang = "+".join(l for l in ("fra", "eng") if l in langues) or None
    return pytesseract.image_to_string(Image.open(io.BytesIO(image_png)), lang=lang)


# ---------------------------------------------------------------------------
# Lecture de l'entrée
# ---------------------------------------------------------------------------

def texte_en_blocs(texte: str, page: int | None = None) -> list[Bloc]:
    return [Bloc(nettoyer(p), page) for p in re.split(r"\n\s*\n", texte) if nettoyer(p)]


def verifier_longueur(blocs: list[Bloc]) -> None:
    total = sum(len(b.texte) for b in blocs)
    if total == 0:
        raise AnalyseRapideErreur("Aucun texte n'a pu être lu dans ce document.")
    if total > MAX_CARACTERES_ANALYSE_RAPIDE:
        fr = lambda n: f"{n:,}".replace(",", " ")
        raise AnalyseRapideErreur(
            f"Texte trop long ({fr(total)} caractères, maximum {fr(MAX_CARACTERES_ANALYSE_RAPIDE)}, soit environ "
            f"{MAX_PAGES_ANALYSE_RAPIDE} pages). Pour un rapport complet, utilisez la page « Ajouter un rapport ».")


def lire_entree(nom: str, contenu: bytes) -> tuple[list[Bloc], int | None, str]:
    """Renvoie (blocs de texte, nombre de pages, source : fichier | image)."""
    extension = Path(nom).suffix.lower()

    if extension in FORMATS_IMAGE:
        if not tesseract_disponible():
            raise AnalyseRapideErreur("La lecture d'images nécessite l'OCR Tesseract, qui n'est pas installé.")
        blocs = texte_en_blocs(ocr(contenu), page=1)
        verifier_longueur(blocs)
        return blocs, None, "image"

    if extension not in FORMATS_FICHIER:
        raise AnalyseRapideErreur(f"Format non pris en charge : {extension or 'inconnu'}.")

    if extension == ".pdf":
        import pymupdf

        doc = pymupdf.open(stream=contenu, filetype="pdf")
        if len(doc) > MAX_PAGES_ANALYSE_RAPIDE:
            raise AnalyseRapideErreur(
                f"Ce PDF fait {len(doc)} pages (maximum {MAX_PAGES_ANALYSE_RAPIDE}). Pour un rapport complet, "
                f"utilisez la page « Ajouter un rapport ».")
        texte_brut = "".join(page.get_text() for page in doc)
        if len(texte_brut.strip()) < 100 * len(doc):          # presque pas de texte : PDF scanné
            if not tesseract_disponible():
                raise AnalyseRapideErreur("Ce PDF semble scanné (image sans texte) : sa lecture nécessite l'OCR "
                                          "Tesseract, qui n'est pas installé.")
            blocs = []
            for i, page in enumerate(doc, start=1):
                blocs += texte_en_blocs(ocr(page.get_pixmap(dpi=200).tobytes("png")), page=i)
            verifier_longueur(blocs)
            return blocs, len(doc), "image"
        nb_pages = len(doc)
    else:
        nb_pages = None

    # PDF texte, DOCX, TXT : mêmes lecteurs que l'étape 1 (nettoyage, en-têtes, sections…)
    with tempfile.TemporaryDirectory() as dossier:
        chemin = Path(dossier) / f"extrait{extension}"
        chemin.write_bytes(contenu)
        blocs, _ = LECTEURS[extension](chemin)
    if nb_pages is None:            # DOCX / TXT : pas de pages, on limite le nombre de caractères
        verifier_longueur(blocs)
    elif not blocs:
        raise AnalyseRapideErreur("Aucun texte n'a pu être lu dans ce document.")
    return blocs, nb_pages, "fichier"


# ---------------------------------------------------------------------------
# Analyse
# ---------------------------------------------------------------------------

def estimer_duree(blocs: list[Bloc]) -> int:
    """Durée estimée en secondes (~110 s par passage sur CPU)."""
    return 110 * max(1, len(regrouper_en_passages(blocs)))


def analyser(titre: str, blocs: list[Bloc], progression=None) -> dict:
    """Analyse tous les passages ; `progression(fraction, message)` est appelée avant chaque lot."""
    from pipeline import empecher_veille

    passages = [{"page": b.page, "section": b.section, "texte": b.texte} for b in regrouper_en_passages(blocs)]
    langue = detecter_langue([Bloc(p["texte"]) for p in passages])
    debut = time.time()
    empecher_veille(True)
    try:
        for i in range(0, len(passages), TAILLE_LOT):
            lot = passages[i:i + TAILLE_LOT]
            if progression:
                progression(i / len(passages), f"Analyse des passages {i + 1} à {i + len(lot)} sur {len(passages)}…")
            jugements, _, erreur = juger_lot(titre or "extrait de rapport RSE", lot)
            if jugements is None:
                raise RuntimeError(f"Le LLM n'a pas pu analyser le texte : {erreur}")
            for p, j in zip(lot, jugements):
                p.update(j)
                p["contestation"] = (contre_verifier(j["categorie"], j["extrait"] or "", p["texte"])
                                     if j["toxique"] else None)
    finally:
        empecher_veille(False)

    # Même calcul que le score textuel de l'étape 3, mais sur TOUS les passages du document
    toxiques = [p for p in passages if p["toxique"] and not p["contestation"]]
    score = sum(POIDS_GRAVITE[p["gravite"]] * (1 if p["extrait_verifie"] else 0.5) for p in toxiques) / len(passages)
    niveau = "eleve" if score >= SEUIL_TOXIQUE else "modere" if score >= SEUIL_MODERE else "faible"
    return {
        "titre": titre, "langue": langue, "passages": passages, "nb_passages": len(passages),
        "nb_toxiques": len(toxiques), "nb_contestes": sum(bool(p["contestation"]) for p in passages),
        "score": round(score, 3), "niveau": niveau,
        "verdict": "toxique" if score >= SEUIL_TOXIQUE else "non_toxique",
        "repartition": dict(Counter(p["categorie"] for p in toxiques)),
        "duree_s": round(time.time() - debut, 1),
    }


# ---------------------------------------------------------------------------
# Exécution en arrière-plan
# ---------------------------------------------------------------------------

DOSSIER_RAPIDES = DOSSIER_DATA / "rapides"     # texte à analyser + journal de chaque analyse


def maintenant() -> str:
    return datetime.now().isoformat(timespec="seconds")


def mettre_a_jour(id_analyse: int, **champs) -> None:
    with connexion() as con:
        con.execute(f"UPDATE analyses_rapides SET {', '.join(f'{c} = ?' for c in champs)} WHERE id = ?",
                    (*champs.values(), id_analyse))


def demarrer(id_analyse: int) -> None:
    """Lance le processus d'analyse, détaché : il survit au changement de page et à la fermeture de l'onglet."""
    options = {}
    if os.name == "nt":
        options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    with open(DOSSIER_RAPIDES / f"analyse_{id_analyse}.log", "a", encoding="utf-8") as log:
        processus = subprocess.Popen([sys.executable, str(RACINE / "analyse_rapide.py"), "--job", str(id_analyse)],
                                     cwd=RACINE, env=env, stdout=log, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, **options)
    mettre_a_jour(id_analyse, pid=processus.pid)


def lancer(titre: str, nom: str, source: str, nb_pages: int | None, blocs: list[Bloc]) -> int:
    """Enregistre l'analyse « en cours », sauvegarde le texte à analyser et démarre le processus."""
    DOSSIER_RAPIDES.mkdir(parents=True, exist_ok=True)
    with connexion() as con:
        cur = con.execute("""INSERT INTO analyses_rapides (date, nom, source, nb_pages, resultat, statut, etape,
                                                           progression)
                             VALUES (?, ?, ?, ?, '{}', 'en_cours', 'Démarrage…', 0)""",
                          (maintenant(), nom, source, nb_pages))
        id_analyse = cur.lastrowid
    (DOSSIER_RAPIDES / f"analyse_{id_analyse}.json").write_text(
        json.dumps({"titre": titre, "blocs": [asdict(b) for b in blocs]}, ensure_ascii=False), encoding="utf-8")
    demarrer(id_analyse)
    return id_analyse


def relancer(id_analyse: int) -> bool:
    """Relance une analyse interrompue ou en erreur ; False si le texte à analyser n'existe plus."""
    if not (DOSSIER_RAPIDES / f"analyse_{id_analyse}.json").exists():
        return False
    mettre_a_jour(id_analyse, statut="en_cours", etape="Démarrage…", progression=0, message=None, pid=None)
    demarrer(id_analyse)
    return True


def analyses_en_cours() -> list[dict]:
    """Analyses en cours ; celles dont le processus a disparu (PC éteint, arrêt forcé) passent en erreur."""
    from pipeline import processus_actif

    with connexion() as con:
        lignes = [dict(r) for r in con.execute("SELECT id, nom, etape, progression, pid FROM analyses_rapides "
                                               "WHERE statut = 'en_cours' ORDER BY id")]
    actives = []
    for r in lignes:
        if r["pid"] is None or processus_actif(r["pid"]):     # pid absent : processus en train de démarrer
            actives.append(r)
        else:
            mettre_a_jour(r["id"], statut="erreur", message="Analyse interrompue (application ou PC arrêté).")
    return actives


def enregistrer(id_analyse: int, r: dict) -> None:
    with connexion() as con:
        con.execute(
            """UPDATE analyses_rapides SET langue = ?, nb_passages = ?, nb_toxiques = ?, score = ?, niveau = ?,
                                           verdict = ?, duree_s = ?, resultat = ?, statut = 'termine',
                                           etape = 'Terminé', progression = 1
               WHERE id = ?""",
            (r["langue"], r["nb_passages"], r["nb_toxiques"], r["score"], r["niveau"], r["verdict"], r["duree_s"],
             json.dumps(r, ensure_ascii=False), id_analyse))


def executer(id_analyse: int) -> None:
    """Corps du processus d'arrière-plan : analyse le texte sauvegardé et enregistre le résultat."""
    entree = DOSSIER_RAPIDES / f"analyse_{id_analyse}.json"
    donnees = json.loads(entree.read_text(encoding="utf-8"))
    print(f"[{maintenant()}] analyse rapide {id_analyse} : {donnees['titre']}")
    try:
        r = analyser(donnees["titre"], [Bloc(**b) for b in donnees["blocs"]],
                     progression=lambda f, m: mettre_a_jour(id_analyse, etape=m, progression=round(min(f, 0.99), 3)))
        enregistrer(id_analyse, r)
        entree.unlink(missing_ok=True)
        print(f"[{maintenant()}] terminé : {r['verdict']} (score {r['score']:.2f})")
    except Exception as e:
        traceback.print_exc()
        mettre_a_jour(id_analyse, statut="erreur", message=f"L'analyse a échoué : {e}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job", type=int, required=True, help="identifiant de l'analyse (lancée par l'application)")
    executer(parser.parse_args().job)
