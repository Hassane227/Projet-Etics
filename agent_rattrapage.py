"""Agent de rattrapage de l'extraction (étape 2 bis).

Après l'extraction, certains champs restent vides ou sont rejetés alors que l'information figure parfois
ailleurs dans le rapport. L'agent examine chaque champ dont le statut est `absent`, `non_verifie` ou
`invalide`, CHOISIT une stratégie selon la cause de l'échec, rappelle le LLM sur ce seul champ, puis
réapplique exactement les mêmes contrôles qu'à l'extraction (citation, normalisation, cohérence).
Une valeur n'est gardée que si elle passe ces contrôles : l'agent ne peut pas dégrader le dataset.

Stratégies (au plus RATTRAPAGE_ESSAIS par champ, dans cet ordre) :
- `synonymes`        : champ absent -> nouvelle requête de recherche (synonymes FR/EN), dans tout le rapport,
                       en écartant les passages déjà lus lors de l'extraction ;
- `citation_exacte`  : citation non retrouvée -> mêmes passages, en exigeant une citation mot pour mot ;
- `regle_violee`     : valeur invalide -> relecture des mêmes passages, avec la règle violée rappelée dans la consigne.

Chaque tentative est tracée dans `journal_llm` (étape « rattrapage », tâche « champ (stratégie) »).

Usage :
    python agent_rattrapage.py --doc 4              # un rapport
    python agent_rattrapage.py --tous               # tous les rapports
    python agent_rattrapage.py --doc 4 --champs scope_1_emissions number_of_employees
"""
import argparse
import time
from datetime import datetime

from champs import GROUPES
from config import MODELE_LLM, RATTRAPAGE_ESSAIS
from db import connexion
from etape2_extraction import (chercher_passages, construire_dataset, construire_prompt, controler_coherence,
                               localiser_source, normaliser, schema_json)
from llm import LLMErreur, generer_json, verifier_ollama
from recherche import IndexBM25

STATUTS_A_RATTRAPER = ("absent", "non_verifie", "invalide")
NB_PASSAGES = 3          # un seul champ à lire : moins de passages, appel plus court (~1 à 2 min sur CPU)

# Requêtes de secours par champ (français, anglais) : autres façons d'écrire la même information
SYNONYMES = {
    "company_name": ("dénomination sociale raison sociale société groupe", "company name legal name group"),
    "siren": ("SIREN RCS immatriculée registre commerce numéro", "SIREN RCS registration number trade register"),
    "siret": ("SIRET établissement numéro", "SIRET establishment number"),
    "vat_number": ("TVA intracommunautaire numéro FR", "VAT number intra-community"),
    "country": ("siège social pays France adresse", "registered office headquarters country"),
    "region": ("siège social adresse ville région", "registered office address city"),
    "industry_sector": ("activité métier secteur spécialiste leader marché", "business activity sector industry"),
    "number_of_employees": ("effectif collaborateurs salariés personnes équipe headcount CDI",
                            "employees headcount workforce staff people"),
    "turnover": ("chiffre d'affaires CA ventes produit net bancaire millions euros",
                 "revenue sales turnover net banking income million"),
    "net_income": ("résultat net bénéfice part du groupe", "net income profit group share"),
    "ebitda": ("EBITDA EBE excédent brut d'exploitation", "EBITDA operating income"),
    "total_emissions_tCO2e": ("bilan carbone total émissions tCO2e tonnes équivalent CO2 empreinte",
                              "carbon footprint total emissions tCO2e"),
    "scope_1_emissions": ("scope 1 émissions directes combustion carburant flotte tCO2e",
                          "scope 1 direct emissions fuel fleet tCO2e"),
    "scope_2_emissions": ("scope 2 électricité énergie achetée émissions indirectes tCO2e",
                          "scope 2 purchased electricity indirect emissions tCO2e"),
    "scope_3_emissions": ("scope 3 achats déplacements transport amont aval tCO2e",
                          "scope 3 purchased goods travel upstream downstream tCO2e"),
    "carbon_neutrality_target_year": ("neutralité carbone net zéro zéro émission nette horizon année",
                                      "net zero carbon neutral target year"),
    "esg_goals": ("objectifs cibles engagements d'ici réduction %", "targets goals commitments by reduction %"),
    "has_sustainability_policy": ("politique RSE stratégie durable démarche engagement charte",
                                  "sustainability policy CSR strategy commitment"),
    "climate_risk_management": ("risques climatiques physiques transition adaptation scénarios",
                                "climate risks physical transition adaptation scenarios"),
    "certifications": ("certifié certification label norme ISO EcoVadis B Corp",
                       "certified certification label standard ISO EcoVadis"),
}

# Rappel de la règle violée, ajouté à la consigne quand la première valeur a été jugée invalide
REGLES = {
    "tCO2e": "La valeur doit être une QUANTITÉ d'émissions (tonnes, ktonnes, millions de tonnes de CO2e), "
             "jamais un pourcentage, une variation ni une intensité.",
    "M€": "La valeur doit être un MONTANT (euros ou dollars, avec son ordre de grandeur), jamais un pourcentage.",
    "salariés": "La valeur doit être un NOMBRE de personnes, jamais un pourcentage.",
    "siren": "Le SIREN compte exactement 9 chiffres.",
    "siret": "Le SIRET compte exactement 14 chiffres.",
    "vat_number": "Le numéro de TVA commence par deux lettres de pays suivies de 8 à 12 caractères.",
    "annee": "La valeur doit être une année sur 4 chiffres.",
    "booleen": "La valeur doit être « oui » ou « non ».",
}
CITATION_EXACTE = ("La citation doit être copiée CARACTÈRE POUR CARACTÈRE depuis l'extrait, chiffres compris ; "
                   "si tu ne peux pas la citer exactement, renvoie une valeur vide.")


def unite_dans_le_texte(unite: str, texte: str) -> bool:
    """Vrai si l'unité annoncée par le LLM figure dans le passage source (au moins un de ses mots
    significatifs, sans accents ni casse) : « ktonnes » doit être écrit, pas déduit."""
    from etape2_extraction import sans_accents
    mots = [m for m in sans_accents(unite).split() if len(m) >= 2 and m not in ("de", "d", "en", "of", "co2", "eq")]
    t = sans_accents(texte)
    return not mots or any(m in t.split() or m in t for m in mots)


def groupe_du_champ(champ: str) -> str:
    return next(g for g, d in GROUPES.items() if champ in d["champs"])


def strategies(statut: str) -> list[str]:
    """La première stratégie dépend de la cause de l'échec ; la recherche par synonymes sert de repli."""
    premiere = {"absent": "synonymes", "non_verifie": "citation_exacte", "invalide": "regle_violee"}[statut]
    suite = [s for s in ("synonymes", "citation_exacte") if s != premiere]
    return ([premiere] + suite)[:RATTRAPAGE_ESSAIS]


def passages_pour(strategie: str, champ: str, index: IndexBM25, langue: str, deja_lus: set) -> list[dict]:
    groupe = GROUPES[groupe_du_champ(champ)]
    if strategie in ("citation_exacte", "regle_violee"):
        # relire les passages de l'extraction, avec une consigne plus stricte
        return chercher_passages(index, groupe, langue)[:NB_PASSAGES]
    requete = SYNONYMES[champ][1 if langue == "en" else 0]
    # tout le rapport (pas de bonus de section), hors sommaires et hors passages déjà lus
    candidats = index.chercher(requete, k=40, filtre=lambda p: not p["est_sommaire"]
                               and p["passage_id"] not in deja_lus)
    return sorted(candidats[:NB_PASSAGES], key=lambda p: p["ordre"])


def consigne(strategie: str, champ: str) -> str:
    nom_groupe = groupe_du_champ(champ)
    type_champ, unite_cible, _ = GROUPES[nom_groupe]["champs"][champ]
    base = GROUPES[nom_groupe]["consigne"]
    if strategie == "regle_violee":
        regle = REGLES.get(unite_cible) or REGLES.get(champ) or REGLES.get(type_champ) or ""
        return f"{base} {regle} {CITATION_EXACTE}".strip()
    if strategie == "citation_exacte":
        return f"{base} {CITATION_EXACTE}"
    return base


def tenter(con, doc: dict, champ: str, strategie: str, passages: list[dict]) -> str:
    """Un appel au LLM pour un champ. Enregistre la valeur seulement si elle passe les contrôles.
    Renvoie le statut obtenu (« verifie », « approche ») ou la raison de l'échec."""
    nom_groupe = groupe_du_champ(champ)
    type_champ, unite_cible, description = GROUPES[nom_groupe]["champs"][champ]
    mini_groupe = {"consigne": consigne(strategie, champ), "champs": {champ: (type_champ, unite_cible, description)}}
    debut = time.time()
    try:
        reponse = generer_json(construire_prompt(doc, mini_groupe, passages), schema_json(mini_groupe))
        erreur = None
    except LLMErreur as e:
        reponse, erreur = None, str(e)
    maintenant = datetime.now().isoformat(timespec="seconds")
    con.execute("INSERT INTO journal_llm (doc_id, etape, tache, duree_s, erreur, date) VALUES (?,?,?,?,?,?)",
                (doc["doc_id"], "rattrapage", f"{champ} ({strategie})", round(time.time() - debut, 1), erreur,
                 maintenant))
    con.commit()
    if reponse is None:
        return "erreur LLM"

    r = reponse.get(champ) or {}
    brut, unite = str(r.get("valeur") or "").strip(), str(r.get("unite") or "").strip()
    citation = str(r.get("citation") or "").strip()
    if not brut:
        return "rien trouvé"
    valeur, valide = normaliser(champ, type_champ, unite_cible, brut, unite, doc.get("langue") or "fr",
                                doc.get("annee"))
    source, statut = localiser_source(citation or brut, brut if type_champ == "nombre" else "",
                                      passages, r.get("passage") or 0)
    if not valide:
        return f"invalide ({brut} {unite})".strip()
    if statut not in ("verifie", "approche"):
        return "citation introuvable"
    if len(citation.split()) < 3:
        # une citation réduite au nombre (« 910 ») est « retrouvée » partout et ne prouve pas de quoi il s'agit
        return "citation trop courte pour prouver la valeur"
    if type_champ == "nombre" and unite and not unite_dans_le_texte(unite, source["texte"]):
        # ex. « ktonnes » inventé pour un tableau en tonnes : la conversion multiplierait la valeur par 1 000
        return f"unité « {unite} » absente du passage"
    con.execute(
        """INSERT OR REPLACE INTO extractions (doc_id, champ, groupe, valeur, valeur_brute, unite,
               passage_id, page, citation, statut, modele, date_extraction)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (doc["doc_id"], champ, nom_groupe, valeur, brut, unite or None, source["passage_id"], source["page"],
         citation or None, statut, MODELE_LLM, maintenant))
    con.commit()
    return statut


def rattraper_document(con, doc: dict, champs: list[str] | None = None, progression=None) -> dict:
    """Agent de rattrapage pour un document. Renvoie {champ: résultat} pour les champs examinés."""
    doc = dict(doc)
    doc["titre"] = " ".join(str(x) for x in (doc["type_document"], doc["entreprise"], doc["annee"]) if x) \
        or doc["fichier"]
    langue = doc.get("langue") or "fr"
    passages = [dict(p) for p in con.execute(
        "SELECT passage_id, ordre, page, section, texte, est_sommaire FROM passages "
        "WHERE doc_id = ? ORDER BY ordre", (doc["doc_id"],))]
    index = IndexBM25(passages)
    lignes = {r["champ"]: r["statut"] for r in con.execute(
        "SELECT champ, statut FROM extractions WHERE doc_id = ?", (doc["doc_id"],))}
    a_faire = [c for c in SYNONYMES if lignes.get(c) in STATUTS_A_RATTRAPER and (not champs or c in champs)]
    print(f"\n=== Agent de rattrapage : {doc['fichier']} — {len(a_faire)} champ(s) à rattraper ===")

    resultats = {}
    for i, champ in enumerate(a_faire):
        if progression:
            progression(i / len(a_faire), f"champ « {champ} » ({i + 1}/{len(a_faire)})")
        groupe = GROUPES[groupe_du_champ(champ)]
        deja_lus = {p["passage_id"] for p in chercher_passages(index, groupe, langue)}
        for strategie in strategies(lignes[champ]):
            choisis = passages_pour(strategie, champ, index, langue, deja_lus)
            if not choisis:
                resultat = "aucun passage"
            else:
                resultat = tenter(con, doc, champ, strategie, choisis)
                deja_lus |= {p["passage_id"] for p in choisis}
            print(f"     {champ:<30} {lignes[champ]:<12} -> {strategie:<16} : {resultat}")
            resultats[champ] = (strategie, resultat)
            if resultat in ("verifie", "approche"):
                break

    anomalies = controler_coherence(con, doc["doc_id"], passages)   # la valeur rattrapée est aussi contrôlée
    gagnes = sum(r in ("verifie", "approche") for _, r in resultats.values())
    print(f"   {gagnes} champ(s) rattrapé(s) sur {len(a_faire)} ; contrôles de cohérence : {len(anomalies)} anomalie(s)")
    return resultats


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cible = parser.add_mutually_exclusive_group(required=True)
    cible.add_argument("--doc", type=int, help="identifiant d'un document")
    cible.add_argument("--tous", action="store_true", help="tous les documents")
    parser.add_argument("--champs", nargs="+", choices=list(SYNONYMES), help="limiter à certains champs")
    args = parser.parse_args()

    verifier_ollama()
    con = connexion()
    requete = "SELECT * FROM documents" + ("" if args.tous else " WHERE doc_id = ?")
    for d in con.execute(requete, () if args.tous else (args.doc,)).fetchall():
        rattraper_document(con, dict(d), args.champs)
    dataset = construire_dataset(con)
    print(f"\nDataset reconstruit : {len(dataset)} rapport(s)")
    con.close()


if __name__ == "__main__":
    main()
