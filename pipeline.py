"""ÉTAPE 6 — Pipeline complet en arrière-plan : un rapport déposé -> ingestion, extraction, toxicité, verdict.

Les traitements sont mis en file (table `traitements`) et exécutés un par un par un processus de travail
indépendant : le LLM local ne peut traiter qu'une requête à la fois, et le travail continue même si
l'application est fermée. Un traitement interrompu (PC éteint…) reprend là où il s'était arrêté.

Usage :
    python pipeline.py documents/Rapport.pdf --entreprise "Nom" --annee 2023   # soumettre un fichier
    python pipeline.py --worker                                                 # traiter la file
L'application (page « Ajouter un rapport ») fait la même chose avec une interface.
"""
import argparse
import contextlib
import csv
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

from config import (CHEMIN_METADONNEES, DOSSIER_DATA, DOSSIER_DOCUMENTS, FORMATS_ACCEPTES, MAX_PASSAGES_TOXICITE,
                    RACINE, RATTRAPAGE)
from db import connexion

DOSSIER_LOGS = DOSSIER_DATA / "logs"
FICHIER_WORKER = DOSSIER_DATA / "worker.json"

# Part de la barre de progression attribuée à chaque étape
ETAPES = {"ingestion": (0.00, 0.05), "extraction": (0.05, 0.35), "rattrapage": (0.35, 0.45), "toxicite": (0.45, 0.99)}


def maintenant() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Soumission d'un fichier
# ---------------------------------------------------------------------------

def nom_disponible(nom: str, contenu: bytes) -> Path:
    """Chemin dans documents/ ; ajoute un suffixe si un fichier différent porte déjà ce nom."""
    chemin = DOSSIER_DOCUMENTS / Path(nom).name
    i = 2
    while chemin.exists() and chemin.read_bytes() != contenu:
        chemin = DOSSIER_DOCUMENTS / f"{Path(nom).stem}_{i}{Path(nom).suffix}"
        i += 1
    return chemin


def enregistrer_metadonnees(fichier: str, entreprise: str, annee: int | None, type_document: str) -> None:
    lignes = []
    if CHEMIN_METADONNEES.exists():
        with open(CHEMIN_METADONNEES, encoding="utf-8") as f:
            lignes = [l for l in csv.DictReader(f, delimiter=";") if l["fichier"] != fichier]
    lignes.append({"fichier": fichier, "entreprise": entreprise, "annee": annee or "",
                   "type_document": type_document})
    with open(CHEMIN_METADONNEES, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["fichier", "entreprise", "annee", "type_document"], delimiter=";")
        w.writeheader()
        w.writerows(lignes)


def soumettre(nom: str, contenu: bytes, entreprise: str, annee: int | None, type_document: str = "",
              max_passages: int = MAX_PASSAGES_TOXICITE, demarrer: bool = True) -> int:
    """Enregistre le fichier dans documents/, met le traitement en file et démarre le processus de travail."""
    if Path(nom).suffix.lower() not in FORMATS_ACCEPTES:
        raise ValueError(f"Format non pris en charge : {Path(nom).suffix}")
    DOSSIER_DOCUMENTS.mkdir(exist_ok=True)
    chemin = nom_disponible(nom, contenu)
    chemin.write_bytes(contenu)
    enregistrer_metadonnees(chemin.name, entreprise, annee, type_document)
    with connexion() as con:
        cur = con.execute("""INSERT INTO traitements (fichier, statut, etape, progression, max_passages, cree_le)
                             VALUES (?, 'en_attente', 'En file d''attente', 0, ?, ?)""",
                          (chemin.name, max_passages, maintenant()))
        id_traitement = cur.lastrowid
    if demarrer:
        demarrer_worker()
    return id_traitement


# ---------------------------------------------------------------------------
# Processus de travail
# ---------------------------------------------------------------------------

def processus_actif(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return code.value == 259                          # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def worker_actif() -> bool:
    try:
        return processus_actif(json.loads(FICHIER_WORKER.read_text())["pid"])
    except (OSError, ValueError, KeyError):
        return False


def demarrer_worker() -> bool:
    """Lance le processus de travail s'il ne tourne pas déjà. Renvoie True s'il a été lancé."""
    if worker_actif():
        return False
    DOSSIER_LOGS.mkdir(parents=True, exist_ok=True)
    options = {}
    if os.name == "nt":       # détaché : survit à la fermeture de l'application
        options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    with open(DOSSIER_LOGS / "worker.log", "a", encoding="utf-8") as log:
        subprocess.Popen([sys.executable, str(RACINE / "pipeline.py"), "--worker"], cwd=RACINE, env=env,
                         stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **options)
    return True


MEMOIRE_MIN_GO = 4.5          # le modèle demande 4,1 Gio pour se charger, on garde une petite marge
ATTENTE_MEMOIRE_MAX_S = 1800  # au-delà, on tente quand même (l'échec éventuel est détecté et signalé)


def memoire_libre_go() -> float:
    """Mémoire vive disponible, en Gio (Windows ; ailleurs, renvoie l'infini : pas de contrôle)."""
    if os.name != "nt":
        return float("inf")
    import ctypes

    class Etat(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    e = Etat(dwLength=ctypes.sizeof(Etat))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(e))
    return e.ullAvailPhys / 1024 ** 3


def modele_charge() -> bool:
    """Vrai si Ollama a déjà le modèle en mémoire (il n'a alors pas besoin de RAM supplémentaire)."""
    import requests
    from config import MODELE_LLM, OLLAMA_URL
    try:
        modeles = requests.get(f"{OLLAMA_URL}/api/ps", timeout=5).json().get("models", [])
        return any(m.get("name") == MODELE_LLM for m in modeles)
    except Exception:
        return False


def attendre_memoire(id_traitement: int) -> None:
    """Avant un traitement, attend que le modèle puisse se charger plutôt que d'échouer sur chaque appel."""
    import time
    debut = time.time()
    while not modele_charge() and (libre := memoire_libre_go()) < MEMOIRE_MIN_GO:
        if time.time() - debut > ATTENTE_MEMOIRE_MAX_S:
            print(f"[{maintenant()}] mémoire toujours insuffisante ({libre:.1f} Go) : on tente quand même")
            return
        mettre_a_jour(id_traitement, etape=f"En attente de mémoire libre ({libre:.1f} Go sur {MEMOIRE_MIN_GO} "
                                           f"nécessaires) : fermez des applications")
        time.sleep(30)


def mettre_a_jour(id_traitement: int, **champs) -> None:
    with connexion() as con:
        con.execute(f"UPDATE traitements SET {', '.join(f'{c} = ?' for c in champs)} WHERE id = ?",
                    (*champs.values(), id_traitement))


def rapporteur(id_traitement: int, etape: str, libelle: str):
    """Fonction de progression passée aux étapes : convertit la fraction locale en progression globale."""
    debut, fin = ETAPES[etape]

    def progression(fraction: float, message: str) -> None:
        mettre_a_jour(id_traitement, etape=f"{libelle} — {message}", progression=round(debut + fraction * (fin - debut), 3))
    return progression


def verifier_appels_llm(con, doc_id: int, depuis: str, etape: str) -> None:
    """Interrompt le traitement si tous les appels au LLM de l'étape ont échoué : sinon le verdict ou le
    dataset seraient calculés sur rien et paraîtraient valides (cas observé : mémoire insuffisante pour Ollama)."""
    appels = con.execute("SELECT erreur FROM journal_llm WHERE doc_id = ? AND date >= ?", (doc_id, depuis)).fetchall()
    if appels and all(a["erreur"] for a in appels):
        raise RuntimeError(f"Tous les appels au LLM ont échoué pendant {etape} ({len(appels)} sur {len(appels)}). "
                           f"Dernière erreur : {appels[-1]['erreur'][:200]}")


def executer(t: dict) -> None:
    """Exécute les étapes 1, 2 et 3 pour un traitement."""
    from etape1_ingestion import ingerer_fichier
    from etape2_extraction import construire_dataset, traiter_document
    from etape3_toxicite import analyser_document
    from llm import verifier_ollama

    tid = t["id"]
    mettre_a_jour(tid, etape="Étape 1 — lecture et découpage du document", progression=0.01)
    con = connexion()
    doc_id = ingerer_fichier(con, DOSSIER_DOCUMENTS / t["fichier"])
    if doc_id is None:
        raise RuntimeError("Lecture du fichier impossible (format illisible ou fichier corrompu).")
    mettre_a_jour(tid, doc_id=doc_id)
    doc = dict(con.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone())

    verifier_ollama()
    debut_llm = maintenant()
    traiter_document(con, dict(doc), progression=rapporteur(tid, "extraction", "Étape 2 — extraction"))
    verifier_appels_llm(con, doc_id, debut_llm, "l'extraction")
    if RATTRAPAGE:
        from agent_rattrapage import rattraper_document
        rattraper_document(con, dict(doc), progression=rapporteur(tid, "rattrapage", "Étape 2 bis — rattrapage"))
    construire_dataset(con)
    debut_llm = maintenant()
    v = analyser_document(con, dict(doc), t["max_passages"] or MAX_PASSAGES_TOXICITE,
                          progression=rapporteur(tid, "toxicite", "Étape 3 — toxicité"))
    verifier_appels_llm(con, doc_id, debut_llm, "la détection de toxicité")
    con.close()
    mettre_a_jour(tid, statut="termine", progression=1.0, etape="Terminé", fin=maintenant(),
                  message=f"Verdict : {v['verdict'].replace('_', ' ')} (score {v['score_global']:.2f}, "
                          f"{v['nb_toxiques']} passage(s) toxique(s) sur {v['nb_analyses']})")


def empecher_veille(actif: bool) -> None:
    """Sous Windows, demande au système de ne pas se mettre en veille pendant le traitement.
    La demande est liée à ce processus : elle disparaît dès qu'il s'arrête (l'écran peut s'éteindre)."""
    if os.name != "nt":
        return
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if actif else 0))


def prendre_verrou():
    """Verrou exclusif du système d'exploitation : garantit un seul processus de travail, même si plusieurs
    sont lancés au même instant (soumissions en rafale). Le verrou disparaît avec le processus.
    Renvoie le fichier verrouillé (à garder ouvert), ou None si un autre processus le détient déjà."""
    f = open(DOSSIER_DATA / "worker.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def boucle_worker() -> None:
    verrou = prendre_verrou()
    if verrou is None:
        print(f"[{maintenant()}] un processus de travail tourne déjà (pid {os.getpid()} s'arrête)")
        return
    FICHIER_WORKER.write_text(json.dumps({"pid": os.getpid(), "demarre": maintenant()}))
    empecher_veille(True)       # une nuit de traitement ne doit pas être interrompue par la mise en veille
    with connexion() as con:   # un traitement « en cours » d'un processus disparu est repris
        con.execute("UPDATE traitements SET statut = 'en_attente' WHERE statut = 'en_cours'")
    print(f"[{maintenant()}] processus de travail démarré (pid {os.getpid()})")
    while True:
        with connexion() as con:
            t = con.execute("SELECT * FROM traitements WHERE statut = 'en_attente' ORDER BY id LIMIT 1").fetchone()
        if t is None:
            break
        t = dict(t)
        mettre_a_jour(t["id"], statut="en_cours", debut=t["debut"] or maintenant(), message=None)
        attendre_memoire(t["id"])
        print(f"[{maintenant()}] traitement {t['id']} : {t['fichier']}")
        log = DOSSIER_LOGS / f"traitement_{t['id']}.log"
        try:
            # buffering=1 : écriture ligne par ligne, le journal est lisible en direct dans l'application
            with open(log, "a", encoding="utf-8", buffering=1) as f, contextlib.redirect_stdout(f):
                executer(t)
            print(f"[{maintenant()}] traitement {t['id']} terminé")
        except Exception as e:
            with open(log, "a", encoding="utf-8") as f:
                traceback.print_exc(file=f)
            mettre_a_jour(t["id"], statut="erreur", fin=maintenant(), message=f"{type(e).__name__} : {e}")
            print(f"[{maintenant()}] traitement {t['id']} en erreur : {e}")
    empecher_veille(False)
    FICHIER_WORKER.unlink(missing_ok=True)
    print(f"[{maintenant()}] file vide, arrêt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("fichier", nargs="?", help="fichier à soumettre")
    parser.add_argument("--entreprise", help="nom de l'entreprise")
    parser.add_argument("--annee", type=int, help="année du rapport")
    parser.add_argument("--type", default="", help="type de document (ex. rapport de durabilité)")
    parser.add_argument("--max", type=int, default=MAX_PASSAGES_TOXICITE, help="passages analysés pour la toxicité")
    parser.add_argument("--worker", action="store_true", help="traite la file (utilisé en arrière-plan)")
    args = parser.parse_args()
    if args.worker:
        boucle_worker()
    elif args.fichier:
        source = Path(args.fichier)
        tid = soumettre(source.name, source.read_bytes(), args.entreprise or source.stem, args.annee,
                        args.type, args.max)
        print(f"Traitement {tid} mis en file ; suivi dans l'application ou dans data/logs/traitement_{tid}.log")
    else:
        parser.print_help()
