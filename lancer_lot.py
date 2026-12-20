"""Met en file tous les rapports de documents/ pas encore analysés, du plus court au plus long.

Les informations (entreprise, année, type) viennent de documents/metadonnees.csv.
Avant de soumettre, le script attend qu'il y ait assez de mémoire libre pour le modèle
(sinon chaque rapport échouerait l'un après l'autre) et précharge le modèle dans Ollama.

    python lancer_lot.py              # attend la mémoire puis lance
    python lancer_lot.py --max 20     # passages analysés pour la toxicité (défaut : 20)
"""
import argparse
import csv
import time

import requests

from config import DOSSIER_DOCUMENTS, MODELE_LLM, OLLAMA_URL
from db import connexion
from pipeline import MEMOIRE_MIN_GO, demarrer_worker, memoire_libre_go, soumettre



def nb_pages(chemin) -> int:
    import pymupdf
    try:
        with pymupdf.open(chemin) as doc:
            return doc.page_count
    except Exception:
        return 10 ** 6


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--max", type=int, default=20)
    p.add_argument("--memoire", type=float, default=MEMOIRE_MIN_GO, help="mémoire libre minimale en Go (0 = ne pas attendre)")
    args = p.parse_args()

    with connexion() as con:
        deja = {r[0] for r in con.execute("SELECT fichier FROM traitements").fetchall()}
        deja |= {r[0] for r in con.execute("SELECT fichier FROM documents d JOIN verdicts v ON v.doc_id = d.doc_id").fetchall()}
    with open(DOSSIER_DOCUMENTS / "metadonnees.csv", encoding="utf-8") as f:
        meta = [m for m in csv.DictReader(f, delimiter=";")
                if m["fichier"] not in deja and (DOSSIER_DOCUMENTS / m["fichier"]).exists()]
    meta.sort(key=lambda m: nb_pages(DOSSIER_DOCUMENTS / m["fichier"]))
    if not meta:
        print("Aucun nouveau rapport à analyser.")
        return
    print(f"{len(meta)} rapport(s) à analyser : " + ", ".join(m["entreprise"] for m in meta), flush=True)

    while (libre := memoire_libre_go()) < args.memoire:
        print(f"Mémoire libre {libre:.1f} Go < {args.memoire} Go : fermez des applications "
              f"(navigateur, Spotify…). Nouvel essai dans 30 s.", flush=True)
        time.sleep(30)
    print(f"Mémoire libre {memoire_libre_go():.1f} Go : préchargement du modèle…", flush=True)
    requests.post(f"{OLLAMA_URL}/api/generate", json={"model": MODELE_LLM, "prompt": "", "keep_alive": "2h"},
                  timeout=600).raise_for_status()

    for m in meta:
        tid = soumettre(m["fichier"], (DOSSIER_DOCUMENTS / m["fichier"]).read_bytes(), m["entreprise"],
                        int(m["annee"]), m["type_document"], args.max, demarrer=False)
        print(f"  traitement {tid} : {m['entreprise']} ({m['fichier']})", flush=True)
    demarrer_worker()           # un seul processus de travail pour toute la file
    print("Tous les rapports sont en file ; suivi dans la page « Ajouter un rapport complet ».")


if __name__ == "__main__":
    main()
