"""ÉTAPE 5 — Évaluation du système.

Toxicité : on compare au jugement humain (vérité de référence) trois méthodes :
  - « Lexique seul »     : un passage est toxique si son score lexical atteint le seuil du pré-filtre ;
  - « LLM seul »         : la réponse brute du LLM ;
  - « LLM + règles »     : la réponse du LLM après contre-vérification par règles ;
et le « Pipeline complet » (pré-filtre + LLM + règles), qui considère non toxique tout passage non retenu
par le pré-filtre : c'est le comportement réel du système.
L'échantillon contient les passages suspects analysés à l'étape 3 ET un groupe témoin tiré au hasard
parmi les autres passages RSE, pour mesurer ce que le pré-filtre laisse passer.

Extraction : chaque valeur du dataset est comparée à la valeur attendue (evaluation/verite_extraction.csv).

Usage :
    python etape5_evaluation.py preparer          # crée l'échantillon à annoter + le modèle de vérité d'extraction
    python etape5_evaluation.py temoin            # fait analyser le groupe témoin par le LLM (~35 min)
    python etape5_evaluation.py evaluer           # calcule les métriques -> evaluation/rapport_evaluation.md
L'annotation se fait dans l'application (page « Annotation ») : streamlit run app.py
"""
import argparse
import json
import random
import re
import unicodedata
from datetime import datetime

import pandas as pd

from config import RACINE
from db import connexion

DOSSIER_EVALUATION = RACINE / "evaluation"
CHEMIN_VERITE = DOSSIER_EVALUATION / "verite_extraction.csv"
NB_TEMOINS = 20
GRAINE = 42

# Valeurs vérifiées dans le PDF Danone 2023 pendant le développement : À CONFIRMER par l'annotateur.
# « ABSENT » = l'information n'est pas publiée dans le rapport. Vide = à remplir (ou jugement manuel).
VERITE_DANONE = {
    "company_name": ("Danone", "p. 3 et 8"),
    "siren": ("552032534", "p. 3 « RCS Paris 552 032 534 »"),
    "siret": ("ABSENT", "aucune occurrence de « SIRET » dans le rapport"),
    "vat_number": ("ABSENT", "aucune occurrence de « TVA intracommunautaire »"),
    "country": ("France", "p. 3, siège social à Paris"),
    "region": ("Paris", "p. 3, 17 boulevard Haussmann, 75009 Paris"),
    "industry_sector": ("agroalimentaire", "p. 14 « secteur agroalimentaire »"),
    "number_of_employees": ("88843", "p. 100, effectif total au 31/12/2023"),
    "turnover": ("27619", "p. 51, chiffre d'affaires 2023 en M€"),
    "net_income": ("881", "p. 51, résultat net part du Groupe 2023 en M€"),
    "ebitda": ("ABSENT", "seul le ratio dette nette / EBITDA est publié (p. 64)"),
    "total_emissions_tCO2e": ("21659000", "p. 185, total scopes 1+2+3 2023 (ktonnes)"),
    "scope_1_emissions": ("789000", "p. 185, scope 1 y compris FLAG 2023"),
    "scope_2_emissions": ("256000", "p. 185, scope 2 basé sur le marché 2023"),
    "scope_3_emissions": ("20614000", "p. 185, total scope 3 2023"),
    "carbon_neutrality_target_year": ("2050", "p. 181, zéro émission nette d'ici 2050"),
    "has_sustainability_policy": ("oui", "chapitre 5, Danone Impact Journey, Plan de transition climatique"),
    "certifications": ("ISO 14001 ; B Corp", "p. 179 (ISO 14001) et p. 9, 161-166 (B Corp)"),
    "esg_goals": ("", "jugement manuel : la valeur extraite résume-t-elle correctement les objectifs ?"),
    "climate_risk_management": ("", "jugement manuel : le résumé correspond-il au rapport ?"),
}


# ---------------------------------------------------------------------------
# Préparation
# ---------------------------------------------------------------------------

def preparer(nb_temoins: int, graine: int) -> None:
    from etape3_toxicite import passages_rse

    con = connexion()
    DOSSIER_EVALUATION.mkdir(exist_ok=True)
    lignes = []
    for (doc_id,) in con.execute("SELECT doc_id FROM documents").fetchall():
        suspects = [r[0] for r in con.execute(
            "SELECT passage_id FROM analyses_toxicite WHERE doc_id = ? AND origine = 'selection'", (doc_id,))]
        if not suspects:
            print(f"Document {doc_id} : aucune analyse de toxicité, ignoré (lancez l'étape 3).")
            continue
        autres = [p["passage_id"] for p in passages_rse(con, doc_id) if p["passage_id"] not in set(suspects)]
        temoins = random.Random(graine).sample(autres, min(nb_temoins, len(autres)))
        lignes += [(pid, doc_id, "suspects") for pid in suspects] + [(pid, doc_id, "temoin") for pid in temoins]
        print(f"Document {doc_id} : {len(suspects)} passages suspects + {len(temoins)} témoins")

    random.Random(graine).shuffle(lignes)        # l'annotateur ne doit pas deviner le groupe
    con.execute("DELETE FROM echantillon_evaluation")
    con.executemany("INSERT INTO echantillon_evaluation (passage_id, doc_id, groupe, ordre) VALUES (?,?,?,?)",
                    [(pid, doc, groupe, i) for i, (pid, doc, groupe) in enumerate(lignes)])
    con.commit()
    print(f"Échantillon : {len(lignes)} passages à annoter (page « Annotation » de l'application).")

    # Modèle de vérité d'extraction : les lignes existantes (déjà remplies) sont conservées,
    # seules les lignes des nouveaux documents sont ajoutées
    existant = (pd.read_csv(CHEMIN_VERITE, sep=";", dtype=str, encoding="utf-8-sig").fillna("")
                if CHEMIN_VERITE.exists() else pd.DataFrame(columns=["fichier", "champ"]))
    deja = set(zip(existant.fichier, existant.champ))
    docs = pd.read_sql("SELECT doc_id, fichier, entreprise FROM documents", con)
    champs = pd.read_sql("SELECT DISTINCT champ FROM extractions", con).champ.tolist()
    nouvelles = []
    for d in docs.itertuples():
        verite = VERITE_DANONE if d.entreprise == "Danone" else {}
        for champ in champs:
            if (d.fichier, champ) in deja:
                continue
            attendu, source = verite.get(champ, ("", ""))
            nouvelles.append({"fichier": d.fichier, "champ": champ, "valeur_attendue": attendu,
                              "jugement_manuel": "", "source_verification": source, "confirme_par": ""})
    if nouvelles:
        pd.concat([existant, pd.DataFrame(nouvelles)], ignore_index=True).to_csv(
            CHEMIN_VERITE, sep=";", index=False, encoding="utf-8-sig")
    print(f"{CHEMIN_VERITE.name} : {len(nouvelles)} ligne(s) ajoutée(s) pour les nouveaux documents "
          f"(les lignes existantes sont conservées).")
    con.close()


# ---------------------------------------------------------------------------
# Analyse LLM du groupe témoin
# ---------------------------------------------------------------------------

def analyser_temoins() -> None:
    from etape3_toxicite import TAILLE_LOT, analyser_lot, signal_lexical
    from llm import verifier_ollama
    from pipeline import empecher_veille

    verifier_ollama()
    empecher_veille(True)        # ~35 min de calcul : le PC ne doit pas se mettre en veille
    con = connexion()
    a_faire = con.execute("""
        SELECT e.passage_id, e.doc_id, p.page, p.section, p.texte, d.type_document, d.entreprise, d.annee, d.langue
        FROM echantillon_evaluation e JOIN passages p ON p.passage_id = e.passage_id JOIN documents d ON d.doc_id = e.doc_id
        WHERE e.groupe = 'temoin' AND e.passage_id NOT IN (SELECT passage_id FROM analyses_toxicite)
        ORDER BY e.doc_id, p.ordre""").fetchall()
    print(f"{len(a_faire)} passages témoins à analyser")
    par_doc = {}
    for r in a_faire:
        par_doc.setdefault(r["doc_id"], []).append(dict(r))
    for doc_id, passages in par_doc.items():
        p0 = passages[0]
        doc = {"doc_id": doc_id, "titre": " ".join(str(x) for x in (p0["type_document"], p0["entreprise"],
                                                                     p0["annee"]) if x)}
        lot_complet = []
        for p in passages:
            score, indices, dominante = signal_lexical(p["texte"], p["langue"])
            lot_complet.append((score, p, indices, dominante))
        for i in range(0, len(lot_complet), TAILLE_LOT):
            print(f"   [{i + 1}-{min(i + TAILLE_LOT, len(lot_complet))}/{len(lot_complet)}]")
            analyser_lot(con, doc, lot_complet[i:i + TAILLE_LOT], origine="temoin")
    con.close()


# ---------------------------------------------------------------------------
# Métriques
# ---------------------------------------------------------------------------

def metriques_binaires(vrai: list[int], predit: list[int]) -> dict:
    vp = sum(v and p for v, p in zip(vrai, predit))
    fp = sum((not v) and p for v, p in zip(vrai, predit))
    fn = sum(v and (not p) for v, p in zip(vrai, predit))
    vn = sum((not v) and (not p) for v, p in zip(vrai, predit))
    n = vp + fp + fn + vn
    precision = vp / (vp + fp) if vp + fp else None
    rappel = vp / (vp + fn) if vp + fn else None
    f1 = (2 * precision * rappel / (precision + rappel)
          if precision is not None and rappel is not None and precision + rappel else None)
    exactitude = (vp + vn) / n if n else None
    # Kappa de Cohen : accord au-delà du hasard entre la méthode et l'annotateur
    attendu = ((vp + fp) * (vp + fn) + (fn + vn) * (fp + vn)) / (n * n) if n else None
    kappa = (exactitude - attendu) / (1 - attendu) if n and attendu is not None and attendu < 1 else None
    return {"n": n, "VP": vp, "FP": fp, "FN": fn, "VN": vn, "precision": precision, "rappel": rappel,
            "f1": f1, "exactitude": exactitude, "kappa": kappa}


def donnees_toxicite(con) -> pd.DataFrame:
    """Une ligne par passage annoté, avec la vérité humaine et la prédiction de chaque méthode."""
    from etape3_toxicite import contre_verifier, signal_lexical

    df = pd.read_sql("""
        SELECT e.passage_id, e.doc_id, e.groupe, p.page, p.texte, d.langue,
               n.toxique AS vrai, n.categorie AS categorie_vraie,
               a.toxique AS llm, a.categorie AS categorie_llm, a.extrait, a.origine
        FROM echantillon_evaluation e
        JOIN annotations n ON n.passage_id = e.passage_id
        JOIN passages p ON p.passage_id = e.passage_id
        JOIN documents d ON d.doc_id = e.doc_id
        LEFT JOIN analyses_toxicite a ON a.passage_id = e.passage_id""", con)
    if df.empty:
        return df
    seuils = {}
    for (doc_id,) in con.execute("SELECT DISTINCT doc_id FROM echantillon_evaluation"):
        r = con.execute("SELECT MIN(signal_lexical) FROM analyses_toxicite WHERE doc_id = ? AND origine = 'selection'",
                        (doc_id,)).fetchone()[0]
        seuils[doc_id] = r or 1
    df["signal"] = [signal_lexical(t, l)[0] for t, l in zip(df.texte, df.langue)]
    df["lexique"] = [int(s >= seuils[d]) for s, d in zip(df.signal, df.doc_id)]
    df["llm_regles"] = [
        None if pd.isna(l) else int(bool(l) and contre_verifier(c, x if isinstance(x, str) else "", t) is None)
        for l, c, x, t in zip(df.llm, df.categorie_llm, df.extrait, df.texte)]
    # Pipeline réel : un passage non retenu par le pré-filtre n'est jamais signalé
    df["pipeline"] = [int(r) if g == "suspects" and r is not None else 0
                      for g, r in zip(df.groupe, df.llm_regles)]
    return df


def metriques_toxicite(con) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Renvoie (métriques par méthode et par groupe, accord sur les catégories, infos)."""
    df = donnees_toxicite(con)
    if df.empty:
        return pd.DataFrame(), pd.DataFrame(), {"nb_annotes": 0}
    methodes = {"Lexique seul": "lexique", "LLM seul": "llm", "LLM + règles": "llm_regles",
                "Pipeline complet": "pipeline"}
    lignes = []
    for groupe, sous in [("Tous", df), ("Suspects", df[df.groupe == "suspects"]),
                         ("Témoins", df[df.groupe == "temoin"])]:
        for nom, col in methodes.items():
            s = sous[sous[col].notna()]
            if s.empty:
                continue
            m = metriques_binaires(s.vrai.astype(int).tolist(), s[col].astype(int).tolist())
            lignes.append({"groupe": groupe, "methode": nom, **m})

    # Accord sur la catégorie, quand l'humain et le LLM jugent tous deux le passage toxique
    deux = df[(df.vrai == 1) & (df.llm == 1)]
    accord = pd.DataFrame()
    if not deux.empty:
        accord = (deux.assign(accord=(deux.categorie_vraie == deux.categorie_llm).astype(int))
                  .groupby("categorie_vraie").agg(passages=("accord", "size"), accord=("accord", "mean"))
                  .reset_index())
    infos = {"nb_annotes": len(df), "nb_toxiques_humain": int(df.vrai.sum()),
             "taux_toxiques_suspects": df[df.groupe == "suspects"].vrai.mean(),
             "taux_toxiques_temoins": df[df.groupe == "temoin"].vrai.mean(),
             "accord_categorie_global": None if deux.empty else float((deux.categorie_vraie == deux.categorie_llm).mean())}
    return pd.DataFrame(lignes), accord, infos


def normaliser(texte) -> str:
    texte = unicodedata.normalize("NFKD", str(texte).lower())
    return re.sub(r"\s+", " ", "".join(c for c in texte if not unicodedata.combining(c))).strip()


def comparer(attendu: str, obtenu, jugement: str) -> str:
    """correct | partiel | incorrect | non_evalue"""
    jugement = normaliser(jugement or "")
    if jugement in ("correct", "partiel", "incorrect"):
        return jugement
    attendu = (attendu or "").strip()
    if not attendu:
        return "non_evalue"
    present = obtenu is not None and not (isinstance(obtenu, float) and pd.isna(obtenu)) and str(obtenu).strip()
    if attendu.upper() == "ABSENT":
        return "incorrect" if present else "correct"
    if not present:
        return "incorrect"
    try:
        a, o = float(attendu.replace(" ", "").replace(",", ".")), float(str(obtenu).replace(",", "."))
        return "correct" if abs(a - o) <= 0.01 * max(abs(a), 1) else "incorrect"
    except ValueError:
        pass
    elements = [normaliser(x) for x in attendu.split(";") if x.strip()]
    trouves = sum(e in normaliser(obtenu) for e in elements)
    if trouves == len(elements):
        return "correct"
    return "partiel" if trouves else "incorrect"


def metriques_extraction(con) -> pd.DataFrame:
    if not CHEMIN_VERITE.exists():
        return pd.DataFrame()
    from champs import GROUPES
    from etape2_extraction import normaliser as normaliser_valeur

    verite = pd.read_csv(CHEMIN_VERITE, sep=";", dtype=str, encoding="utf-8-sig").fillna("")
    ext = pd.read_sql("""SELECT d.fichier, e.champ, e.valeur, e.valeur_brute, e.unite, e.statut FROM extractions e
                         JOIN documents d ON d.doc_id = e.doc_id""", con)
    df = verite.merge(ext, on=["fichier", "champ"], how="left")
    # Système complet : le dataset ne retient que les valeurs vérifiées, approchées ou corrigées
    df["valeur_dataset"] = [v if s in ("verifie", "approche", "corrige") else None
                            for v, s in zip(df.valeur, df.statut)]
    df["resultat"] = [comparer(a, o, j) for a, o, j in zip(df.valeur_attendue, df.valeur_dataset, df.jugement_manuel)]
    # LLM brut : la lecture du LLM simplement normalisée, sans vérification de citation ni contrôle de cohérence
    types = {nom: (t, u) for g in GROUPES.values() for nom, (t, u, _) in g["champs"].items()}
    df["valeur_llm_brut"] = [
        normaliser_valeur(c, *types[c], b, u if isinstance(u, str) else "")[0]
        if isinstance(b, str) and b and c in types else None
        for c, b, u in zip(df.champ, df.valeur_brute, df.unite)]
    df["resultat_llm_brut"] = [comparer(a, o, j) for a, o, j in
                               zip(df.valeur_attendue, df.valeur_llm_brut, df.jugement_manuel)]
    return df


def exactitude(resultats: pd.Series) -> float | None:
    evalues = resultats[resultats != "non_evalue"]
    if evalues.empty:
        return None
    return (evalues.eq("correct").sum() + 0.5 * evalues.eq("partiel").sum()) / len(evalues)


# ---------------------------------------------------------------------------
# Rapport
# ---------------------------------------------------------------------------

def pct(x) -> str:
    return "—" if x is None or pd.isna(x) else f"{x:.0%}"


def evaluer() -> None:
    con = connexion()
    DOSSIER_EVALUATION.mkdir(exist_ok=True)
    tox, accord, infos = metriques_toxicite(con)
    ext = metriques_extraction(con)
    l = [f"# Rapport d'évaluation ETICS", f"_Généré le {datetime.now():%d/%m/%Y à %H:%M}_", ""]

    l += ["## 1. Extraction structurée (livrable 1)", ""]
    if ext.empty:
        l.append("Fichier de vérité absent : lancez `python etape5_evaluation.py preparer`.")
    else:
        evalues = ext[ext.resultat != "non_evalue"]
        l.append(f"**Exactitude du système complet : {pct(exactitude(ext.resultat))}** — contre "
                 f"{pct(exactitude(ext.resultat_llm_brut))} pour le LLM brut (sans vérification des citations ni "
                 f"contrôles de cohérence) — sur {len(evalues)} champs évalués "
                 f"({ext.resultat.eq('non_evalue').sum()} non évalués ; un résultat partiel compte pour moitié).")
        non_confirmes = ext[(ext.valeur_attendue != "") & (ext.confirme_par == "")]
        if len(non_confirmes):
            l.append(f"\n> ⚠️ {len(non_confirmes)} valeurs attendues pré-remplies ne sont pas encore confirmées "
                     f"(colonne `confirme_par` de `evaluation/verite_extraction.csv`).")
        l += ["", "| Fichier | Champ | Attendu | LLM brut | Dans le dataset | Statut | Résultat brut | Résultat final |",
              "|---|---|---|---|---|---|---|---|"]
        for r in ext.itertuples():
            l.append(f"| {r.fichier} | {r.champ} | {r.valeur_attendue or r.jugement_manuel or '—'} | "
                     f"{str(r.valeur_llm_brut)[:40] if r.valeur_llm_brut else '—'} | "
                     f"{str(r.valeur_dataset)[:40] if r.valeur_dataset else '—'} | {r.statut} | "
                     f"{r.resultat_llm_brut} | {r.resultat} |")

    l += ["", "## 2. Détection de toxicité (livrable 2)", ""]
    if tox.empty:
        l.append("Aucune annotation : annotez l'échantillon dans l'application (page « Annotation »).")
    else:
        l.append(f"{infos['nb_annotes']} passages annotés, dont {infos['nb_toxiques_humain']} jugés toxiques par "
                 f"l'annotateur. Taux de passages toxiques : {pct(infos['taux_toxiques_suspects'])} parmi les "
                 f"suspects, {pct(infos['taux_toxiques_temoins'])} parmi les témoins.")
        l += ["", "| Groupe | Méthode | n | VP | FP | FN | VN | Précision | Rappel | F1 | Exactitude | Kappa |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in tox.itertuples():
            l.append(f"| {r.groupe} | {r.methode} | {r.n} | {r.VP} | {r.FP} | {r.FN} | {r.VN} | {pct(r.precision)} | "
                     f"{pct(r.rappel)} | {pct(r.f1)} | {pct(r.exactitude)} | "
                     f"{'—' if r.kappa is None or pd.isna(r.kappa) else f'{r.kappa:.2f}'} |")
        l += ["", "Lecture : précision = part des passages signalés qui sont vraiment toxiques ; rappel = part des "
              "passages toxiques effectivement signalés ; kappa = accord avec l'annotateur au-delà du hasard "
              "(< 0,2 faible, 0,2–0,4 passable, 0,4–0,6 modéré, > 0,6 bon)."]
        if not accord.empty:
            l += ["", f"**Accord sur la catégorie** (passages jugés toxiques par l'humain et le LLM) : "
                      f"{pct(infos['accord_categorie_global'])}", "",
                  "| Catégorie (humain) | Passages | Accord |", "|---|---|---|"]
            l += [f"| {r.categorie_vraie} | {r.passages} | {pct(r.accord)} |" for r in accord.itertuples()]

    (DOSSIER_EVALUATION / "rapport_evaluation.md").write_text("\n".join(l), encoding="utf-8")
    resultats = {"date": datetime.now().isoformat(timespec="seconds"), "toxicite": tox.to_dict("records"),
                 "accord_categories": accord.to_dict("records"), "infos": infos,
                 "extraction": ext.drop(columns=["valeur"], errors="ignore").to_dict("records")}
    with open(DOSSIER_EVALUATION / "resultats_evaluation.json", "w", encoding="utf-8") as f:
        json.dump(resultats, f, ensure_ascii=False, indent=2, default=lambda x: None if pd.isna(x) else str(x))
    print("\n".join(l))
    print(f"\n-> {DOSSIER_EVALUATION / 'rapport_evaluation.md'}")
    con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sous = parser.add_subparsers(dest="commande", required=True)
    p = sous.add_parser("preparer", help="crée l'échantillon à annoter et le modèle de vérité d'extraction")
    p.add_argument("--temoins", type=int, default=NB_TEMOINS, help="passages témoins par document")
    p.add_argument("--graine", type=int, default=GRAINE, help="graine du tirage aléatoire (reproductibilité)")
    sous.add_parser("temoin", help="fait analyser le groupe témoin par le LLM")
    sous.add_parser("evaluer", help="calcule les métriques et écrit le rapport")
    args = parser.parse_args()
    if args.commande == "preparer":
        preparer(args.temoins, args.graine)
    elif args.commande == "temoin":
        analyser_temoins()
    else:
        evaluer()
