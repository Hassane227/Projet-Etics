"""ÉTAPE 3 — Détection de la toxicité éthique (livrable 2 : verdict par document).

1. Périmètre      : passages du chapitre RSE (hors sommaires et tableaux chiffrés) ;
2. Pré-filtre     : score lexical par catégorie (taxonomie.py) -> les N passages les plus suspects ;
3. Analyse LLM    : catégorie, gravité, extrait exact et justification pour chaque passage
                    (reprise automatique : un passage déjà analysé n'est pas refait) ;
4. Verdict        : score textuel (passages toxiques) + score données (anomalies de l'étape 2)
                    -> niveau et verdict « toxique / non toxique » par document.

Usage :
    python etape3_toxicite.py                 # analyse jusqu'à MAX_PASSAGES_TOXICITE passages par document
    python etape3_toxicite.py --max 10        # limite le nombre de passages (test rapide)
    python etape3_toxicite.py --verdict       # recalcule seulement les verdicts
    python etape3_toxicite.py --forcer        # ré-analyse les passages déjà traités
"""
import argparse
import json
import re
import time
import unicodedata
from collections import Counter
from datetime import datetime

from champs import SECTIONS_TOXICITE
from config import (MAX_PASSAGES_TOXICITE, MODELE_LLM, POIDS_DONNEES, POIDS_TEXTUEL, SEUIL_MODERE,
                    SEUIL_TOXIQUE)
from db import connexion
from etape2_extraction import verifier_citation
from llm import LLMErreur, generer_json, verifier_ollama
from taxonomie import AUCUNE, CATEGORIES, LEXIQUE_EN, NOMS_CATEGORIES, POIDS_GRAVITE

LIBELLES_GRAVITE = {"faible": "faible", "moyenne": "moyenne", "elevee": "élevée"}


# ---------------------------------------------------------------------------
# 1-2. Périmètre RSE et pré-filtre lexical
# ---------------------------------------------------------------------------

def normaliser(texte: str) -> str:
    """minuscules, sans accents, ponctuation -> espaces (« s'engage » -> « s engage »)."""
    texte = unicodedata.normalize("NFKD", texte.lower().replace("’", "'"))
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return " " + re.sub(r"[^a-z0-9%]+", " ", texte).strip() + " "


LEXIQUES_NORMALISES = {
    "fr": {cat: [(terme, normaliser(terme)) for terme in d["lexique"]] for cat, d in CATEGORIES.items()},
    "en": {cat: [(terme, normaliser(terme)) for terme in termes] for cat, termes in LEXIQUE_EN.items()},
}


def signal_lexical(texte: str, langue: str = "fr") -> tuple[float, dict, str | None]:
    """Score de suspicion d'un passage : nombre de termes distincts du lexique trouvés,
    plafonné à 3 par catégorie pour qu'une seule catégorie ne domine pas.
    Renvoie (score, indices par catégorie, catégorie dominante)."""
    t = normaliser(texte)
    indices = {cat: [terme for terme, norm in termes if norm in t]
               for cat, termes in LEXIQUES_NORMALISES.get(langue, LEXIQUES_NORMALISES["fr"]).items()}
    indices = {cat: termes for cat, termes in indices.items() if termes}
    score = sum(min(len(termes), 3) for termes in indices.values())
    dominante = max(indices, key=lambda c: len(indices[c])) if indices else None
    return float(score), indices, dominante


# Documents dont le RSE n'est qu'une partie : on y filtre les sections RSE
TYPES_MIXTES = r"enregistrement universel|universal registration|rapport annuel|annual report|rapport financier|rapport de gestion|integrated report"


def selectionner(candidats: list[tuple], n: int) -> list[tuple]:
    """Choisit les n passages à juger parmi les candidats triés par suspicion décroissante.

    D'abord le plus suspect de chaque chapitre (au plus n/2 places), pour qu'aucun thème du rapport
    (environnement, social, gouvernance…) ne soit oublié ; puis les plus suspects restants."""
    chapitre = lambda c: (c[1]["section"] or "").split(" > ")[0]
    choisis, vus = [], set()
    for c in candidats:
        if len(choisis) >= n // 2:
            break
        if chapitre(c) not in vus:
            vus.add(chapitre(c))
            choisis.append(c)
    restants = [c for c in candidats if c not in choisis]
    return sorted(choisis + restants[:n - len(choisis)], key=lambda c: c[0], reverse=True)


def passages_rse(con, doc_id: int) -> list[dict]:
    """Passages du périmètre RSE au sens large (environnement, social, gouvernance).

    Un rapport RSE, une DPEF ou un rapport de durabilité est RSE de bout en bout : tout le texte compte.
    Dans un document mixte (document d'enregistrement universel, rapport annuel…), seules les sections
    RSE comptent ; si aucune n'est détectée, tout le texte compte."""
    passages = [dict(p) for p in con.execute(
        "SELECT passage_id, doc_id, page, section, texte FROM passages "
        "WHERE doc_id = ? AND est_sommaire = 0 AND est_tableau = 0 ORDER BY ordre", (doc_id,))]
    type_document = (con.execute("SELECT type_document FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
                     or [""])[0] or ""
    if not re.search(TYPES_MIXTES, type_document, re.I):
        return passages
    rse = [p for p in passages if p["section"] and re.search(SECTIONS_TOXICITE, p["section"], re.I)]
    return rse or passages


# ---------------------------------------------------------------------------
# 3. Analyse des passages par le LLM (par lots, pour amortir les instructions)
# ---------------------------------------------------------------------------

TAILLE_LOT = 4


def instructions() -> str:
    """Partie fixe du prompt, commune à tous les lots."""
    categories = "\n".join(f"- {nom} ({d['dimension']}) : {d['definition']} Ex. : {d['exemple']}"
                           for nom, d in CATEGORIES.items())
    return f"""Tu es un auditeur en éthique des affaires, spécialiste des rapports RSE.
Pour chaque passage, dis s'il contient de la « toxicité éthique » : une formulation qui trompe, embellit, \
dissimule ou minimise, au détriment de la transparence et de la bonne foi envers les lecteurs. \
Un texte peut être légal mais éthiquement critiquable.

Catégories :
{categories}
- {AUCUNE} : passage factuel ou vérifiable, ou description neutre, méthodologique ou réglementaire. \
Ex. : « En 2023, 79 sites (51 %) sont certifiés ISO 14001, contre 55 % en 2022. » (chiffré, daté, \
et la baisse est publiée).

Méthode, pour chaque passage :
1. "elements_verifiables" : relève les éléments vérifiables présents (chiffres, échéances, périmètre, \
méthode, résultats mesurés, vérification externe), en 15 mots maximum ; "" s'il n'y en a aucun.
2. "justification" : une phrase courte (25 mots maximum) expliquant ton jugement.
3. "extrait" : la phrase problématique copiée MOT POUR MOT depuis ce passage (40 mots max) ; "" si {AUCUNE}.
4. "categorie" : une seule catégorie, ou "{AUCUNE}".
5. "gravite" : "faible" (formulation discutable), "moyenne" (information trompeuse ou incomplète), \
"elevee" (allégation manifestement fausse ou dissimulation) ; "faible" si {AUCUNE}.

Sois exigeant mais juste : dans un rapport sérieux, la plupart des passages relèvent de « {AUCUNE} ». \
Un engagement accompagné d'un indicateur chiffré ET d'une échéance n'est ni du « langage_vague » ni un \
« objectif_sans_jalons ». Un objectif chiffré et daté n'est pas du « greenwashing » sauf s'il est \
présenté comme déjà atteint ou s'il repose sur la compensation. \
Ne choisis une catégorie toxique que si tu peux citer la phrase précise qui pose problème. \
Ne juge que ce qui est écrit ; n'invente aucun fait extérieur.
"""


ANALYSE = {
    "type": "object",
    "properties": {                     # l'ordre compte : le modèle relève les preuves avant de conclure
        "elements_verifiables": {"type": "string"},
        "justification": {"type": "string"},
        "extrait": {"type": "string"},
        "categorie": {"type": "string", "enum": NOMS_CATEGORIES},
        "gravite": {"type": "string", "enum": list(POIDS_GRAVITE)},
    },
    "required": ["elements_verifiables", "justification", "extrait", "categorie", "gravite"],
}


def schema_lot(n: int) -> dict:
    cles = [f"passage_{i}" for i in range(1, n + 1)]
    return {"type": "object", "properties": {c: ANALYSE for c in cles}, "required": cles}


def juger_lot(titre: str, passages: list[dict]) -> tuple[list[dict] | None, float, str | None]:
    """Fait juger un lot de passages par le LLM, sans rien enregistrer.

    Renvoie (jugements, durée en s, erreur) ; un jugement par passage, dans l'ordre :
    {toxique, categorie, gravite, extrait, extrait_verifie, justification}. Réutilisé par l'analyse rapide."""
    blocs = "\n\n".join(
        f"[passage_{i}] (page {p.get('page') or '?'}, section « {p.get('section') or 'inconnue'} »)\n\"\"\"\n{p['texte']}\n\"\"\""
        for i, p in enumerate(passages, start=1))
    prompt = (instructions() + f"\nRapport : « {titre} ». Analyse séparément chacun des "
              f"{len(passages)} passages suivants.\n\n{blocs}\n")
    debut = time.time()
    try:
        reponse = generer_json(prompt, schema_lot(len(passages)))
    except LLMErreur as e:
        return None, round(time.time() - debut, 1), str(e)
    duree = round(time.time() - debut, 1)

    jugements = []
    for i, p in enumerate(passages, start=1):
        r = reponse.get(f"passage_{i}") or {}
        categorie = r.get("categorie") if r.get("categorie") in NOMS_CATEGORIES else AUCUNE
        toxique = categorie != AUCUNE
        extrait = (r.get("extrait") or "").strip() if toxique else ""
        # l'extrait doit venir de CE passage (détecte aussi les confusions entre passages du lot)
        verifie = toxique and verifier_citation(extrait, p["texte"], "") in ("verifie", "approche")
        gravite = (r.get("gravite") if r.get("gravite") in POIDS_GRAVITE else "faible") if toxique else None
        justification = r.get("justification") or ""
        if r.get("elements_verifiables"):
            justification += f" [Éléments vérifiables : {r['elements_verifiables']}]"
        jugements.append({"toxique": toxique, "categorie": categorie, "gravite": gravite,
                          "extrait": extrait or None, "extrait_verifie": verifie,
                          "justification": justification.strip()})
    return jugements, duree, None


def analyser_lot(con, doc: dict, lot: list[tuple], origine: str = "selection") -> int:
    """Analyse un lot de passages en un seul appel et enregistre les résultats. Renvoie le nombre enregistré."""
    jugements, duree, erreur = juger_lot(doc["titre"], [p for _, p, _, _ in lot])
    maintenant = datetime.now().isoformat(timespec="seconds")
    ids = ",".join(str(p["passage_id"]) for _, p, _, _ in lot)
    con.execute("INSERT INTO journal_llm (doc_id, etape, tache, duree_s, erreur, date) VALUES (?,?,?,?,?,?)",
                (doc["doc_id"], "toxicite", f"passages {ids}", duree, erreur, maintenant))
    con.commit()
    if jugements is None:
        print(f"   ! lot {ids} : ÉCHEC ({erreur})")
        return 0

    for (signal, p, indices, dominante), j in zip(lot, jugements):
        con.execute(
            """INSERT OR REPLACE INTO analyses_toxicite (passage_id, doc_id, signal_lexical, indices,
                   categorie_lexicale, toxique, categorie, gravite, extrait, extrait_verifie, justification,
                   modele, duree_s, date_analyse, origine)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (p["passage_id"], doc["doc_id"], signal, json.dumps(indices, ensure_ascii=False), dominante,
             int(j["toxique"]), j["categorie"], j["gravite"], j["extrait"], int(j["extrait_verifie"]),
             j["justification"], MODELE_LLM, round(duree / len(lot), 1), maintenant, origine))
        etiquette = f"{j['categorie']} ({j['gravite']})" if j["toxique"] else "non toxique"
        print(f"     p. {p['page']:>3}  {etiquette:<38}"
              + ("" if j["extrait_verifie"] or not j["toxique"] else "  [extrait non retrouvé]"))
    con.commit()
    print(f"   lot traité en {duree:.0f} s ({duree / len(lot):.0f} s par passage)")
    return len(lot)

# ---------------------------------------------------------------------------
# 4. Contre-vérification par règles (garde-fou contre les faux positifs du LLM)
# ---------------------------------------------------------------------------

INDICATEUR = re.compile(r"\d+(?:[,.]\d+)?\s?%|\d[\d\s ,.]*\s?(?:millions?|milliards?|billions?|tonnes|tons|"
                        r"kt|mt|litres|liters|sites|pays|countries|personnes|people|agriculteurs|farmers|"
                        r"fournisseurs|suppliers|collaborateurs|salariés|employees|alertes|alerts|audits|gw|twh)",
                        re.I)
ANNEE = re.compile(r"\b20[0-4]\d\b")
JALON_INTERMEDIAIRE = re.compile(r"(?:d.ici|en|fin|à l.horizon|horizon|by|in|end of)\s*(?:à\s*|de\s*)?(?:fin\s*)?"
                                 r"20(?:2[4-9]|3[0-5])\b", re.I)
A_DETERMINER = re.compile(r"à déterminer|à définir|non défini|to be determined|to be defined|\btbd\b", re.I)


def contre_verifier(categorie: str, extrait: str, texte: str) -> str | None:
    """Renvoie la raison pour laquelle la détection du LLM est contestée, ou None si elle tient.

    Le LLM propose ; ces règles vérifient sur des faits observables dans le texte."""
    extrait = extrait or ""
    if categorie == "langage_vague" and INDICATEUR.search(extrait):
        return "l'extrait contient un indicateur chiffré"
    if categorie == "social_washing" and INDICATEUR.search(extrait):
        return "l'engagement social est accompagné d'un indicateur chiffré"
    if categorie == "objectif_sans_jalons":
        if A_DETERMINER.search(texte):
            return None                                   # objectif explicitement non défini : la détection tient
        if INDICATEUR.search(extrait) and ANNEE.search(extrait):
            return "l'extrait est chiffré et daté"
        if JALON_INTERMEDIAIRE.search(texte) and re.search(r"\d\s?%", texte):
            return "le passage donne un jalon intermédiaire chiffré"
    return None


# ---------------------------------------------------------------------------
# 5. Verdict par document
# ---------------------------------------------------------------------------

def calculer_verdict(con, doc_id: int, nb_passages_rse: int) -> dict:
    analyses = [dict(a) for a in con.execute(
        "SELECT a.*, p.page, p.texte FROM analyses_toxicite a JOIN passages p ON p.passage_id = a.passage_id "
        "WHERE a.doc_id = ? AND a.origine = 'selection'", (doc_id,))]
    anomalies = [dict(a) for a in con.execute(
        "SELECT * FROM anomalies WHERE doc_id = ? AND gravite IN ('grave', 'attention')", (doc_id,))]

    # Contre-vérification, recalculée à chaque verdict (déterministe, sans LLM)
    for a in analyses:
        a["contestation"] = contre_verifier(a["categorie"], a["extrait"], a["texte"]) if a["toxique"] else None
        con.execute("UPDATE analyses_toxicite SET contestation = ? WHERE passage_id = ?",
                    (a["contestation"], a["passage_id"]))
    contestees = [a for a in analyses if a["contestation"]]
    toxiques = [a for a in analyses if a["toxique"] and not a["contestation"]]

    # Score textuel : gravité moyenne des passages analysés (un extrait non retrouvé compte pour moitié)
    poids = [POIDS_GRAVITE[a["gravite"]] * (1 if a["extrait_verifie"] else 0.5) for a in toxiques]
    score_textuel = sum(poids) / len(analyses) if analyses else 0.0
    # Score données : anomalies de qualité / transparence relevées à l'étape 2
    nb_graves = sum(a["gravite"] == "grave" for a in anomalies)
    nb_attention = len(anomalies) - nb_graves
    score_donnees = min(1.0, 0.25 * nb_graves + 0.10 * nb_attention)
    score_global = round(POIDS_TEXTUEL * score_textuel + POIDS_DONNEES * score_donnees, 3)

    niveau = "eleve" if score_global >= SEUIL_TOXIQUE else "modere" if score_global >= SEUIL_MODERE else "faible"
    repartition = Counter(a["categorie"] for a in toxiques)

    couverture = f", soit {len(analyses) / nb_passages_rse:.0%} du périmètre" if nb_passages_rse else ""
    raisons = [f"{len(toxiques)} passage(s) toxique(s) sur {len(analyses)} analysé(s) "
               f"(les plus suspects parmi {nb_passages_rse} passages RSE{couverture})"
               + (f" ; {len(contestees)} détection(s) du LLM contestée(s) par les règles." if contestees else ".")]
    if repartition:
        raisons.append("Catégories : " + ", ".join(f"{CATEGORIES[c]['libelle']} ({n})"
                                                   for c, n in repartition.most_common()) + ".")
    if anomalies:
        raisons.append(f"Qualité des données : {nb_graves} anomalie(s) grave(s), {nb_attention} à surveiller "
                       f"({', '.join(sorted({a['regle'] for a in anomalies}))}).")
    pires = sorted(toxiques, key=lambda a: (POIDS_GRAVITE[a["gravite"]], a["extrait_verifie"]), reverse=True)[:3]
    for a in pires:
        raisons.append(f"p. {a['page']} [{CATEGORIES[a['categorie']]['libelle']}, {LIBELLES_GRAVITE[a['gravite']]}] "
                       f"« {(a['extrait'] or '')[:160]} »")

    verdict = {
        "doc_id": doc_id, "nb_passages_rse": nb_passages_rse, "nb_analyses": len(analyses),
        "nb_toxiques": len(toxiques), "score_textuel": round(score_textuel, 3),
        "score_donnees": round(score_donnees, 3), "score_global": score_global, "niveau": niveau,
        "verdict": "toxique" if score_global >= SEUIL_TOXIQUE else "non_toxique",
        "repartition": json.dumps(dict(repartition), ensure_ascii=False),
        "raisons": "\n".join(raisons), "date_verdict": datetime.now().isoformat(timespec="seconds"),
    }
    con.execute(f"INSERT OR REPLACE INTO verdicts ({', '.join(verdict)}) VALUES ({', '.join('?' * len(verdict))})",
                list(verdict.values()))
    con.commit()
    return verdict


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

def analyser_document(con, doc: dict, max_passages: int = MAX_PASSAGES_TOXICITE, forcer: bool = False,
                      progression=None) -> dict:
    """Pré-filtre, analyse LLM et verdict d'un document. `progression(fraction, message)` est appelée
    après chaque lot (suivi dans l'application)."""
    doc["titre"] = " ".join(str(x) for x in (doc["type_document"], doc["entreprise"], doc["annee"]) if x)
    langue = doc.get("langue") or "fr"
    perimetre = passages_rse(con, doc["doc_id"])
    print(f"\n=== {doc['fichier']} : {len(perimetre)} passages dans le périmètre RSE ===")

    candidats = []
    for p in perimetre:
        score, indices, dominante = signal_lexical(p["texte"], langue)
        if score > 0:
            candidats.append((score, p, indices, dominante))
    candidats.sort(key=lambda c: c[0], reverse=True)
    selection = selectionner(candidats, max_passages)
    deja = {r[0] for r in con.execute("SELECT passage_id FROM analyses_toxicite WHERE doc_id = ?",
                                      (doc["doc_id"],))}
    a_faire = [c for c in selection if forcer or c[1]["passage_id"] not in deja]
    print(f"   pré-filtre : {len(candidats)} passages avec indices, {len(selection)} retenus, "
          f"{len(a_faire)} à analyser")
    for i in range(0, len(a_faire), TAILLE_LOT):
        print(f"   [{i + 1}-{min(i + TAILLE_LOT, len(a_faire))}/{len(a_faire)}]")
        if progression:
            progression(i / max(len(a_faire), 1), f"passages {i + 1} à {min(i + TAILLE_LOT, len(a_faire))} "
                                                  f"sur {len(a_faire)}")
        analyser_lot(con, doc, a_faire[i:i + TAILLE_LOT])
    # Le verdict ne compte que la sélection en cours : les analyses d'une sélection antérieure (autre
    # périmètre, autre nombre de passages) sont gardées mais marquées, et un passage resélectionné revient.
    ids = [c[1]["passage_id"] for c in selection]
    if ids:
        marques = ",".join("?" * len(ids))
        con.execute(f"UPDATE analyses_toxicite SET origine = 'ancienne_selection' WHERE doc_id = ? "
                    f"AND origine = 'selection' AND passage_id NOT IN ({marques})", (doc["doc_id"], *ids))
        con.execute(f"UPDATE analyses_toxicite SET origine = 'selection' WHERE doc_id = ? "
                    f"AND origine = 'ancienne_selection' AND passage_id IN ({marques})", (doc["doc_id"], *ids))
        con.commit()
    return afficher_verdict(con, doc, len(perimetre))


def afficher_verdict(con, doc: dict, nb_passages_rse: int) -> dict:
    v = calculer_verdict(con, doc["doc_id"], nb_passages_rse)
    print(f"\n   VERDICT : {v['verdict'].upper()} — niveau {v['niveau']}, score {v['score_global']} "
          f"(textuel {v['score_textuel']}, données {v['score_donnees']})")
    for ligne in v["raisons"].split("\n"):
        print(f"   - {ligne}")
    return v


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max", type=int, default=MAX_PASSAGES_TOXICITE,
                        help=f"passages analysés par document (défaut {MAX_PASSAGES_TOXICITE})")
    parser.add_argument("--doc", type=int, help="identifiant d'un seul document")
    parser.add_argument("--forcer", action="store_true", help="ré-analyse les passages déjà traités")
    parser.add_argument("--verdict", action="store_true", help="recalcule seulement les verdicts")
    args = parser.parse_args()

    con = connexion()
    requete = "SELECT * FROM documents" + (" WHERE doc_id = ?" if args.doc else "")
    docs = [dict(d) for d in con.execute(requete, (args.doc,) if args.doc else ())]
    if not args.verdict:
        verifier_ollama()
    for doc in docs:
        if args.verdict:
            doc["titre"] = ""
            afficher_verdict(con, doc, len(passages_rse(con, doc["doc_id"])))
        else:
            analyser_document(con, doc, args.max, args.forcer)
    con.close()


if __name__ == "__main__":
    main()
