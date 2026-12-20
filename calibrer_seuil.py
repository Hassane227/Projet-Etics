"""Calibrage du seuil de toxicité sur des jugements humains (étape 1 des améliorations).

Le seuil SEUIL_TOXIQUE (config.py) a été fixé par jugement. Ce script le calibre sur des verdicts posés
par des humains, rapport par rapport, dans evaluation/verite_documents.csv :

    doc_id;entreprise;annee;verdict_humain;annotateur;commentaire
    4;Aéroport de Strasbourg;2023;non_toxique;A. Martin;discours plutôt factuel

`verdict_humain` vaut « toxique » ou « non_toxique » (vide = rapport pas encore jugé, ignoré).
Le script compare, pour chaque seuil candidat, le verdict du système à celui des humains (précision,
rappel, F1, exactitude) et recommande le seuil au meilleur F1. Il n'écrit rien dans la base.

Usage :
    python calibrer_seuil.py --modele     # crée le fichier à remplir (une ligne par rapport analysé)
    python calibrer_seuil.py              # calcule les métriques et recommande un seuil
"""
import argparse

import pandas as pd

from config import DOSSIER_DATA, SEUIL_TOXIQUE
from db import connexion

FICHIER = DOSSIER_DATA.parent / "evaluation" / "verite_documents.csv"
SEUILS = [round(0.20 + 0.025 * i, 3) for i in range(13)]       # 0,20 à 0,50


def creer_modele() -> None:
    if FICHIER.exists():
        print(f"{FICHIER} existe déjà : rien n'est écrasé.")
        return
    with connexion() as con:
        docs = pd.read_sql("SELECT d.doc_id, d.entreprise, d.annee FROM documents d "
                           "JOIN verdicts v ON v.doc_id = d.doc_id ORDER BY d.entreprise", con)
    for col in ("verdict_humain", "annotateur", "commentaire"):
        docs[col] = ""
    FICHIER.parent.mkdir(exist_ok=True)
    docs.to_csv(FICHIER, sep=";", index=False, encoding="utf-8")
    print(f"Modèle créé : {FICHIER} ({len(docs)} rapports). Remplissez « verdict_humain » "
          f"(toxique / non_toxique) SANS regarder le verdict du système, puis relancez le script.")


def metriques(vrai: pd.Series, predit: pd.Series) -> dict:
    vp = int(((predit == 1) & (vrai == 1)).sum())
    fp = int(((predit == 1) & (vrai == 0)).sum())
    fn = int(((predit == 0) & (vrai == 1)).sum())
    precision = vp / (vp + fp) if vp + fp else 0.0
    rappel = vp / (vp + fn) if vp + fn else 0.0
    f1 = 2 * precision * rappel / (precision + rappel) if precision + rappel else 0.0
    return {"précision": precision, "rappel": rappel, "F1": f1, "exactitude": float((predit == vrai).mean()),
            "jugés toxiques": int(predit.sum())}


def calibrer() -> None:
    if not FICHIER.exists():
        print("Aucun jugement humain : lancez d'abord  python calibrer_seuil.py --modele")
        return
    humains = pd.read_csv(FICHIER, sep=";", dtype=str).fillna("")
    humains = humains[humains.verdict_humain.str.strip().isin(["toxique", "non_toxique"])]
    if len(humains) < 10:
        print(f"Seulement {len(humains)} rapport(s) jugé(s) : il en faut au moins 10 (idéalement 20 ou plus, "
              f"avec des deux sortes) pour que le seuil ait un sens.")
        return
    with connexion() as con:
        scores = pd.read_sql("SELECT doc_id, score_global FROM verdicts", con)
    humains["doc_id"] = humains.doc_id.astype(int)
    d = humains.merge(scores, on="doc_id")
    vrai = (d.verdict_humain.str.strip() == "toxique").astype(int)
    print(f"{len(d)} rapports jugés par des humains : {vrai.sum()} toxiques, {len(d) - vrai.sum()} non toxiques.\n")

    lignes = [{"seuil": s, **metriques(vrai, (d.score_global >= s).astype(int))} for s in SEUILS]
    tableau = pd.DataFrame(lignes)
    print(tableau.to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    meilleur = tableau.sort_values(["F1", "exactitude"], ascending=False).iloc[0]
    actuel = tableau.loc[(tableau.seuil - SEUIL_TOXIQUE).abs().idxmin()]
    print(f"\nSeuil actuel {SEUIL_TOXIQUE} : F1 {actuel.F1:.2f}, exactitude {actuel.exactitude:.0%}.")
    print(f"Seuil recommandé {meilleur.seuil} : F1 {meilleur.F1:.2f}, exactitude {meilleur.exactitude:.0%}.")
    print("Pour l'appliquer : modifier SEUIL_TOXIQUE dans config.py, puis  python etape3_toxicite.py --verdict")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--modele", action="store_true", help="crée le fichier de jugements à remplir")
    args = parser.parse_args()
    creer_modele() if args.modele else calibrer()
