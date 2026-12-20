"""ÉTAPE 2 — Extraction structurée (livrable 1 : le dataset RSE).

Pour chaque document et chaque groupe de champs (voir champs.py) :
  1. Recherche (RAG) : BM25 retrouve les passages les plus pertinents du document ;
  2. Génération      : le LLM lit ces passages et renvoie valeur, unité, passage source et citation ;
  3. Contrôle qualité : la citation doit exister dans le passage, les nombres sont normalisés,
                        les identifiants (SIREN) sont validés.
Le résultat est stocké dans la table `extractions`, puis assemblé en un dataset
(une ligne par rapport) : table `dataset_rse`, data/dataset_rse.csv et data/dataset_rse.json.

Usage :
    python etape2_extraction.py                       # tous les documents, groupes non encore extraits
    python etape2_extraction.py --groupes emissions   # seulement certains groupes
    python etape2_extraction.py --forcer              # ré-extrait tout
    python etape2_extraction.py --dataset             # reconstruit seulement le dataset final
"""
import argparse
from collections import Counter
import json
import re
import time
from datetime import datetime

import pandas as pd

from champs import GROUPES, ORDRE_COLONNES, USD_PAR_EUR
from config import DOSSIER_DATA, MODELE_LLM
from db import connexion, ecrire_table
from llm import LLMErreur, generer_json, verifier_ollama
from recherche import IndexBM25, tokeniser

BONUS_SECTION = 1.5


def fr(n: float) -> str:
    """Nombre entier au format français : 21 659 000."""
    return f"{n:,.0f}".replace(",", " ")


# ---------------------------------------------------------------------------
# 1. Recherche des passages
# ---------------------------------------------------------------------------

def chercher_passages(index: IndexBM25, groupe: dict, langue: str = "fr") -> list[dict]:
    requete = groupe["requete_en"] if langue == "en" and groupe.get("requete_en") else groupe["requete"]
    candidats = index.chercher(requete, k=40, filtre=lambda p: not p["est_sommaire"])
    motif = groupe.get("sections")
    if motif:
        for c in candidats:
            if c["section"] and re.search(motif, c["section"], re.I):
                c["score"] *= BONUS_SECTION
        candidats.sort(key=lambda c: c["score"], reverse=True)
    retenus = candidats[:groupe["nb_passages"]]
    return sorted(retenus, key=lambda c: c["ordre"])     # ordre de lecture du document


# ---------------------------------------------------------------------------
# 2. Prompt et appel au LLM
# ---------------------------------------------------------------------------

def construire_prompt(doc: dict, groupe: dict, passages: list[dict]) -> str:
    champs = "\n".join(f"- {nom} : {desc}" for nom, (_, _, desc) in groupe["champs"].items())
    extraits = "\n\n".join(f"[{i}] (page {p['page'] or '?'})\n{p['texte']}"
                           for i, p in enumerate(passages, start=1))
    return f"""Tu es un analyste RSE rigoureux. Voici des extraits du rapport « {doc['titre']} » \
de l'entreprise {doc['entreprise'] or 'inconnue'} (exercice {doc['annee'] or 'inconnu'}).
Extrais les informations demandées en t'appuyant UNIQUEMENT sur ces extraits.

Règles :
- Si une information n'apparaît pas explicitement dans les extraits, renvoie valeur "", unite "", passage 0 et citation "". N'invente rien et ne fais aucun calcul.
- "valeur" : la valeur telle qu'écrite dans le texte (ex. "88 843", "27 619", "2050").
- "unite" : l'unité telle qu'écrite (ex. "millions d'euros", "ktonnes de CO2"), sinon "".
- "passage" : le numéro [n] de l'extrait d'où vient la valeur.
- "citation" : le morceau de phrase ou de tableau EXACT, copié mot pour mot (30 mots maximum), qui contient la valeur.
- Dans les tableaux, plusieurs années se suivent : prends la valeur de l'exercice {doc['annee'] or 'le plus récent'}.
- Les extraits peuvent être en anglais : recopie la valeur et l'unité exactement comme écrites (devise comprise, ex. "$ million").
- {groupe['consigne']}

Informations à extraire :
{champs}

Extraits :
{extraits}
"""


def schema_json(groupe: dict) -> dict:
    """Schéma imposé à la réponse : un objet {valeur, unite, passage, citation} par champ."""
    item = {
        "type": "object",
        "properties": {
            "valeur": {"type": "string"},
            "unite": {"type": "string"},
            "passage": {"type": "integer"},
            "citation": {"type": "string"},
        },
        "required": ["valeur", "unite", "passage", "citation"],
    }
    return {"type": "object", "properties": {nom: item for nom in groupe["champs"]},
            "required": list(groupe["champs"])}


# ---------------------------------------------------------------------------
# 3. Normalisation et contrôle qualité
# ---------------------------------------------------------------------------

def sans_accents(texte: str) -> str:
    return " ".join(tokeniser(texte))


def lire_nombre(texte: str, langue: str = "fr") -> float | None:
    """Lit un nombre écrit à la française (« 88 843 », « 2 283,5 », « 27,6 », « 1.234,5 »)
    ou à l'anglaise (« 88,843 », « 2,283.5 ») selon la langue du document."""
    if langue == "en":
        m = re.search(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?", texte)
        return float(m.group().replace(",", "")) if m else None
    m = re.search(r"-?\d{1,3}(?:[   .]\d{3})+(?:,\d+)?|-?\d+(?:[.,]\d+)?", texte)
    if not m:
        return None
    brut = re.sub(r"[   ]", "", m.group())
    if "," in brut:
        brut = brut.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", brut):
        brut = brut.replace(".", "")                     # 1.234.567 = séparateur de milliers
    return float(brut)


def multiplicateur(texte: str, unite_cible: str) -> float:
    """Facteur pour convertir la valeur écrite vers l'unité cible du dataset."""
    t = sans_accents(texte)
    brut = texte.lower()          # garde les lettres isolées et « $ » (M$, $ bn), supprimés par sans_accents
    if unite_cible == "M€":
        if re.search(r"\b(milliards?|mds?|md|billions?|bn)\b", t) or re.search(r"\bb\s?[$€]|[$€]\s?b\b", brut):
            return 1000
        if re.search(r"\b(millions?|meur)\b", t) or re.search(r"\bm\s?[$€]|[$€]\s?m\b", brut):
            return 1
        if re.search(r"\b(milliers?|thousands?|keur)\b", t) or re.search(r"\bk\s?[$€]|[$€]\s?k\b", brut):
            return 0.001
        if re.search(r"\b(euros?|eur)\b", t):
            return 1e-6
        return 1                                         # par défaut : montants publiés en M€
    if unite_cible == "tCO2e":
        if re.search(r"\b(mt\w*|millions?)\b", t):          # Mt, MtCO2e, millions de tonnes
            return 1e6
        if re.search(r"\b(kt\w*|kilotonnes?|kilotons?|milliers?|thousands?)\b", t):  # kt, ktonnes, ktCO2eq, milliers de tonnes
            return 1e3
        return 1
    if unite_cible == "salariés" and re.search(r"\b(milliers?|thousands?)\b", t):
        return 1000
    return 1


def siren_valide(siren: str) -> bool:
    """Un SIREN a 9 chiffres et respecte la clé de Luhn."""
    if not re.fullmatch(r"\d{9}", siren):
        return False
    total = 0
    for i, c in enumerate(reversed(siren)):
        n = int(c) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def est_en_dollars(texte: str) -> bool:
    return bool(re.search(r"\$|\busd\b|\bdollars?\b", texte.lower()))


def normaliser(nom: str, type_champ: str, unite_cible: str | None, brut: str, unite: str,
               langue: str = "fr", annee: int | None = None):
    """Renvoie (valeur normalisée, valide ?).
    Les montants en dollars sont convertis en M€ au taux moyen BCE de l'année du rapport."""
    if type_champ == "nombre":
        if unite_cible == "tCO2e" and "%" in f"{brut} {unite}":
            return None, False                          # une part (« 30 % ») n'est pas une quantité d'émissions
        n = lire_nombre(brut, langue)
        if n is None:
            return None, False
        n *= multiplicateur(f"{brut} {unite}", unite_cible)
        if unite_cible == "M€" and est_en_dollars(f"{brut} {unite}"):
            if annee not in USD_PAR_EUR:
                return None, False                      # taux inconnu : rejeté plutôt que mal converti
            n /= USD_PAR_EUR[annee]
        return (str(int(round(n))) if n >= 100 else f"{n:g}"), True
    if type_champ == "annee":
        m = re.search(r"\b(19|20)\d{2}\b", brut)
        return (m.group(), True) if m else (None, False)
    if type_champ == "booleen":
        t = sans_accents(brut)
        if t.startswith(("oui", "yes", "true", "vrai")):
            return "oui", True
        if t.startswith(("non", "no", "false", "faux")):
            return "non", True
        return None, False
    if nom == "siren":
        chiffres = re.sub(r"\D", "", brut)
        return chiffres, siren_valide(chiffres)
    if nom == "siret":
        chiffres = re.sub(r"\D", "", brut)
        return chiffres, len(chiffres) == 14 and siren_valide(chiffres[:9])
    if nom == "vat_number":
        tva = re.sub(r"\s", "", brut).upper()
        return tva, bool(re.fullmatch(r"[A-Z]{2}[0-9A-Z]{8,12}", tva))
    return brut.strip(), True


def verifier_citation(citation: str, passage: str, valeur_brute: str) -> str:
    """verifie : citation retrouvée telle quelle ; approche : ≥ 80 % de ses mots présents ;
    non_verifie : citation introuvable (risque d'hallucination)."""
    c, p = sans_accents(citation), sans_accents(passage)
    chiffres_valeur = re.sub(r"\D", "", valeur_brute)
    valeur_presente = not chiffres_valeur or chiffres_valeur in re.sub(r"\D", "", passage)
    if c and c in p and valeur_presente:
        return "verifie"
    mots_c, mots_p = c.split(), set(p.split())
    if mots_c and sum(m in mots_p for m in mots_c) / len(mots_c) >= 0.8 and valeur_presente:
        return "approche"
    return "non_verifie"


def localiser_source(citation: str, valeur_brute: str, passages: list[dict], num: int):
    """Retrouve le passage qui contient vraiment la citation.

    Les petits modèles indiquent souvent un mauvais numéro de passage (ou 0) : on teste d'abord
    celui annoncé, puis tous les autres. Renvoie (passage, statut)."""
    ordre = list(range(len(passages)))
    if 1 <= num <= len(passages):
        ordre.remove(num - 1)
        ordre.insert(0, num - 1)
    meilleur = (None, "non_verifie")
    for i in ordre:
        statut = verifier_citation(citation, passages[i]["texte"], valeur_brute)
        if statut == "verifie":
            return passages[i], statut
        if statut == "approche" and meilleur[0] is None:
            meilleur = (passages[i], statut)
    return meilleur


# ---------------------------------------------------------------------------
# Extraction d'un groupe pour un document
# ---------------------------------------------------------------------------

def extraire_groupe(con, doc: dict, index: IndexBM25, nom_groupe: str) -> None:
    groupe = GROUPES[nom_groupe]
    passages = chercher_passages(index, groupe, doc.get("langue") or "fr")
    debut = time.time()
    try:
        reponse = generer_json(construire_prompt(doc, groupe, passages), schema_json(groupe))
        erreur = None
    except LLMErreur as e:
        reponse, erreur = None, str(e)
    duree = round(time.time() - debut, 1)
    con.execute("INSERT INTO journal_llm (doc_id, etape, tache, duree_s, erreur, date) VALUES (?,?,?,?,?,?)",
                (doc["doc_id"], "extraction", nom_groupe, duree, erreur, datetime.now().isoformat(timespec="seconds")))
    if reponse is None:
        con.commit()
        print(f"   ! {nom_groupe} : ÉCHEC ({erreur})")
        return

    maintenant = datetime.now().isoformat(timespec="seconds")
    for nom, (type_champ, unite_cible, _) in groupe["champs"].items():
        r = reponse.get(nom) or {}
        brut, unite = str(r.get("valeur") or "").strip(), str(r.get("unite") or "").strip()
        citation = str(r.get("citation") or "").strip()
        num = r.get("passage") or 0

        source = None
        if not brut:
            valeur, statut = None, "absent"
        else:
            valeur, valide = normaliser(nom, type_champ, unite_cible, brut, unite,
                                        doc.get("langue") or "fr", doc.get("annee"))
            source, statut = localiser_source(citation or brut, brut if type_champ == "nombre" else "",
                                              passages, num)
            if not valide:
                statut = "invalide"

        con.execute(
            """INSERT OR REPLACE INTO extractions (doc_id, champ, groupe, valeur, valeur_brute, unite,
                   passage_id, page, citation, statut, modele, date_extraction)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (doc["doc_id"], nom, nom_groupe, valeur, brut or None, unite or None,
             source["passage_id"] if source else None, source["page"] if source else None,
             citation or None, statut, MODELE_LLM, maintenant))
        affichage = f"{valeur} {unite_cible or ''}".strip() if valeur else "—"
        print(f"     {nom:<30} {affichage[:60]:<60} [{statut}{', p' + str(source['page']) if source and brut else ''}]")
    con.commit()
    print(f"   ✓ {nom_groupe} ({duree} s)")


def reverifier(con, doc_id: int, index: IndexBM25) -> int:
    """Réapplique le contrôle qualité aux extractions existantes, sans rappeler le LLM."""
    langue, annee = con.execute("SELECT langue, annee FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    n = 0
    for e in con.execute("SELECT * FROM extractions WHERE doc_id = ? AND valeur_brute IS NOT NULL",
                         (doc_id,)).fetchall():
        groupe = GROUPES[e["groupe"]]
        type_champ, unite_cible, _ = groupe["champs"][e["champ"]]
        passages = chercher_passages(index, groupe, langue)
        valeur, valide = normaliser(e["champ"], type_champ, unite_cible, e["valeur_brute"], e["unite"] or "",
                                    langue, annee)
        source, statut = localiser_source(e["citation"] or e["valeur_brute"],
                                          e["valeur_brute"] if type_champ == "nombre" else "", passages, 0)
        if not valide:
            statut = "invalide"
        con.execute("UPDATE extractions SET valeur = ?, passage_id = ?, page = ?, statut = ? "
                    "WHERE doc_id = ? AND champ = ?",
                    (valeur, source["passage_id"] if source else None, source["page"] if source else None,
                     statut, doc_id, e["champ"]))
        n += 1
    con.commit()
    return n


# ---------------------------------------------------------------------------
# Contrôles de cohérence (qualité des données)
# ---------------------------------------------------------------------------

# Expressions d'unité recherchées autour d'un nombre dans le texte du rapport
MOTIFS_UNITE = {
    "tCO2e": r"millions? de tonnes|million (?:metric )?tonnes|m\s?t\s?co2\w*|ktonnes?|kt\s?co2\w*|kilotonnes?|"
             r"kilotons?|milliers? de tonnes|thousand (?:metric )?tonnes|tonnes|t\s?co2\w*",
    "M€": r"milliards? d.euros|billion euros|mds?\s?€|millions? d.euros|million euros|m€|milliers? d.euros|k€",
}


def unites_dans_le_rapport(valeur_brute: str, unite_cible: str, passages: list[dict]) -> list[tuple]:
    """Cherche toutes les occurrences d'un nombre dans le document et l'unité qui l'accompagne
    (juste après le nombre, ou dernière unité citée avant lui, par ex. dans l'en-tête d'un tableau)."""
    chiffres = re.findall(r"\d+", valeur_brute)
    if not chiffres or len("".join(chiffres)) < 3:
        return []                                       # trop court : trop d'occurrences fortuites
    nombre = r"(?<![\d,])" + r"[\s  ]?".join(chiffres) + r"(?![\d]|,\d)"
    unite = MOTIFS_UNITE[unite_cible]
    trouvees = []
    for i, p in enumerate(passages):
        texte = p["texte"].lower()
        for m in re.finditer(nombre, texte):
            apres = re.match(r"\s*\(?\s*(" + unite + ")", texte[m.end():m.end() + 60])
            if apres:
                expression = apres.group(1)
            else:
                avant = texte[:m.start()]
                if i > 0 and passages[i - 1]["page"] == p["page"]:
                    avant = passages[i - 1]["texte"].lower() + " " + avant   # en-tête du tableau
                precedentes = re.findall(unite, avant[-1500:])
                if not precedentes:
                    continue
                expression = precedentes[-1]
            trouvees.append((p["page"], expression, multiplicateur(expression, unite_cible)))
    return trouvees


def passage_en_dollars(texte: str) -> bool:
    """Vrai si le passage exprime ses montants en dollars plutôt qu'en euros."""
    dollars = len(re.findall(r"\$|\busd\b|\bdollars?\b", texte, re.I))
    euros = len(re.findall(r"€|\beur\b|\beuros?\b", texte, re.I))
    return dollars > euros


def controler_coherence(con, doc_id: int, passages: list[dict]) -> list[dict]:
    """Applique les règles de cohérence et enregistre les anomalies du document."""
    def lire_extractions():
        return {r["champ"]: dict(r) for r in con.execute(
            "SELECT * FROM extractions WHERE doc_id = ? AND valeur IS NOT NULL AND statut != 'invalide'",
            (doc_id,))}

    ext = lire_extractions()
    anomalies = []

    def signaler(regle, gravite, champs, detail):
        anomalies.append({"regle": regle, "gravite": gravite, "champs": ", ".join(champs), "detail": detail})

    # R0 — erreur d'extraction : colonne de l'année précédente prise dans un tableau aplati.
    # Ex. « 2022 2023 … Résultat net – Part du Groupe 959 881 » : 959 est 2022, la bonne valeur est 881.
    annee, langue = con.execute("SELECT annee, langue FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    textes = {p["passage_id"]: p["texte"] for p in passages}
    nombres_suivants = r"[\s  ]+(\(?-?\d{1,3}(?:[\s  ]\d{3})*(?:,\d+)?\)?)(?![\d%,]|\s?%)"
    # R0bis — erreur d'extraction : devise « traduite » par le LLM (« millions d'euros » pour un passage en $)
    for nom, (type_champ, unite_cible, _) in ((n, d) for g in GROUPES.values() for n, d in g["champs"].items()):
        if unite_cible != "M€" or nom not in ext or not ext[nom]["passage_id"]:
            continue
        if est_en_dollars(f"{ext[nom]['valeur_brute']} {ext[nom]['unite'] or ''}"):
            continue                                          # déjà traité comme un montant en dollars
        if passage_en_dollars(textes.get(ext[nom]["passage_id"], "")):
            valeur, valide = normaliser(nom, type_champ, unite_cible, ext[nom]["valeur_brute"],
                                        f"{ext[nom]['unite'] or ''} $", langue, annee)
            if valide:
                con.execute("UPDATE extractions SET valeur = ?, statut = 'corrige' WHERE doc_id = ? AND champ = ?",
                            (valeur, doc_id, nom))
                signaler("extraction_devise", "info", [nom],
                         f"Le LLM a indiqué « {ext[nom]['unite']} » mais le passage source (p. {ext[nom]['page']}) "
                         f"est en dollars : converti au taux BCE {annee}, soit {fr(float(valeur))} M€.")
    ext = lire_extractions()

    # R0quater — erreur d'extraction : pays lu sur l'adresse d'un bureau ou d'une filiale.
    # Un SIREN valide ou un numéro de TVA « FR » vérifiés dans le rapport désignent une société française.
    identifiant_fr = (ext.get("siren", {}).get("statut") in ("verifie", "approche")
                      or (ext.get("vat_number", {}).get("statut") in ("verifie", "approche")
                          and str(ext["vat_number"]["valeur"]).startswith("FR")))
    pays = ext.get("country", {}).get("valeur")
    if identifiant_fr and pays and sans_accents(pays) not in ("france", "french republic", "republique francaise"):
        con.execute("UPDATE extractions SET valeur = 'France', statut = 'corrige' WHERE doc_id = ? AND champ = 'country'",
                    (doc_id,))
        signaler("extraction_pays", "info", ["country"],
                 f"Pays lu « {pays} » (p. {ext['country']['page']}), mais le SIREN ou la TVA FR vérifiés "
                 f"désignent une société française : pays corrigé en France.")
    ext = lire_extractions()

    # R0ter — erreur d'extraction : valeur prise sur la ligne d'un autre scope (« Scope 3 … 355 » lu comme scope 2).
    # La citation est rejetée si elle nomme un autre scope sans nommer le sien ; sans étiquette, elle est gardée.
    for nom in ("scope_1_emissions", "scope_2_emissions", "scope_3_emissions", "total_emissions_tCO2e"):
        if nom not in ext or not ext[nom]["citation"]:
            continue
        cites = {int(n) for n in re.findall(r"scopes?\s*([123])\b", ext[nom]["citation"], re.I)}
        attendu = None if nom.startswith("total") else int(nom[6])
        if attendu is not None:
            erreur = cites and attendu not in cites
        else:
            erreur = len(cites) == 1 and not re.search(r"total", ext[nom]["citation"], re.I)
        if erreur:
            con.execute("UPDATE extractions SET statut = 'invalide' WHERE doc_id = ? AND champ = ?", (doc_id, nom))
            signaler("extraction_mauvaise_ligne", "info", [nom],
                     f"Valeur « {ext[nom]['valeur_brute']} » prise sur une ligne qui concerne le scope "
                     f"{', '.join(map(str, sorted(cites)))} (p. {ext[nom]['page']}) : rejetée.")
    ext = lire_extractions()

    for nom, (type_champ, unite_cible, _) in ((n, d) for g in GROUPES.values() for n, d in g["champs"].items()):
        if type_champ != "nombre" or nom not in ext or not annee or not ext[nom]["passage_id"]:
            continue
        if langue == "en":
            continue                     # rapports anglais : l'année la plus récente est souvent la 1re colonne
        texte = textes.get(ext[nom]["passage_id"], "")
        if not re.search(rf"\b{annee - 1}\b.{{0,80}}\b{annee}\b", texte):
            continue                                          # pas d'en-tête « N-1 … N »
        chiffres = re.findall(r"\d+", ext[nom]["valeur_brute"])
        motif = r"(?<![\d,])" + r"[\s  ]".join(chiffres) + r"(?![\d]|,\d)" + nombres_suivants
        m = re.search(motif, texte)
        if not m or m.group(1).startswith("("):
            continue                                          # suivi d'une variation (x,x %) : bonne colonne
        suivant = m.group(1)
        unite = (ext[nom]["unite"] or "") + (" $" if unite_cible == "M€" and passage_en_dollars(texte) else "")
        valeur, valide = normaliser(nom, type_champ, unite_cible, suivant, unite, langue, annee)
        if not valide:
            continue
        # valeur_brute garde la lecture du LLM : le contrôle reste traçable et rejouable (--reverifier)
        con.execute("UPDATE extractions SET valeur = ?, statut = 'corrige' WHERE doc_id = ? AND champ = ?",
                    (valeur, doc_id, nom))
        signaler("extraction_colonne_annee", "info", [nom],
                 f"Le LLM a lu « {ext[nom]['valeur_brute']} » (colonne {annee - 1}) ; valeur de {annee} "
                 f"retenue : « {suivant} ».")
    ext = lire_extractions()

    # R1 — une même valeur publiée avec des unités d'ordres de grandeur différents.
    # La valeur est corrigée selon l'unité majoritaire dans le rapport (statut « corrige »),
    # et l'anomalie est conservée : c'est un défaut de transparence du rapport lui-même.
    for nom, (type_champ, unite_cible, _) in ((n, d) for g in GROUPES.values() for n, d in g["champs"].items()):
        if nom not in ext or unite_cible not in MOTIFS_UNITE:
            continue
        brut = ext[nom]["valeur_brute"]
        if est_en_dollars(f"{brut} {ext[nom]['unite'] or ''}"):
            continue                                       # montant converti depuis le dollar : règle non applicable
        occurrences = unites_dans_le_rapport(brut, unite_cible, passages)
        votes = Counter(f for _, _, f in occurrences)
        if len(votes) < 2:
            continue
        details = " ; ".join(f"p. {pg} : « {expr} »" for pg, expr, _ in sorted(set(occurrences)))
        detail = (f"La valeur « {brut} » est publiée avec des unités incompatibles "
                  f"(facteur {max(votes) / min(votes):g}) : {details}.")
        (majoritaire, n1), (_, n2) = votes.most_common(2)
        if n1 > n2:
            corrigee = lire_nombre(brut, langue) * majoritaire
            if str(int(round(corrigee))) != ext[nom]["valeur"]:
                con.execute("UPDATE extractions SET valeur = ?, statut = 'corrige' WHERE doc_id = ? AND champ = ?",
                            (str(int(round(corrigee))), doc_id, nom))
                detail += f" Valeur corrigée selon l'unité majoritaire : {fr(corrigee)} {unite_cible}."
        signaler("unite_contradictoire", "grave", [nom], detail)

    ext = lire_extractions()
    nombre = lambda c: float(ext[c]["valeur"]) if c in ext else None

    # R2 — scope 1 + scope 2 + scope 3 doit être proche du total publié
    s1, s2, s3, total = (nombre(c) for c in ("scope_1_emissions", "scope_2_emissions",
                                            "scope_3_emissions", "total_emissions_tCO2e"))
    if None not in (s1, s2, s3, total) and total > 0:
        somme = s1 + s2 + s3
        ecart = abs(somme - total) / total
        if ecart > 0.05:
            signaler("somme_scopes", "grave", ["scope_1_emissions", "scope_2_emissions",
                                               "scope_3_emissions", "total_emissions_tCO2e"],
                     f"Scopes 1+2+3 = {fr(somme)} tCO2e, total publié = {fr(total)} tCO2e (écart {ecart:.0%})")

    # R3 — ordre de grandeur du scope 3 par rapport aux scopes 1+2 (facteur 1 000 = erreur d'unité probable)
    if None not in (s1, s2, s3) and s1 + s2 > 0:
        rapport = s3 / (s1 + s2)
        if rapport > 500 or rapport < 1 / 500:
            signaler("ordre_grandeur_scopes", "grave", ["scope_3_emissions"],
                     f"Le scope 3 vaut {fr(rapport)} fois les scopes 1+2 : erreur d'unité probable (×1 000)")

    # R4 — intensité carbone par salarié invraisemblable
    effectif = nombre("number_of_employees")
    if total and effectif:
        intensite = total / effectif
        if intensite > 10_000:
            signaler("intensite_salarie", "attention", ["total_emissions_tCO2e", "number_of_employees"],
                     f"{fr(intensite)} tCO2e par salarié : valeur invraisemblable (unité à vérifier)")

    # R5 — informations climatiques attendues mais absentes du rapport (transparence)
    # (seuls les champs que le LLM n'a pas trouvés comptent : une valeur trouvée puis rejetée est une erreur
    # d'extraction, pas un défaut de transparence du rapport)
    attendus = ["scope_1_emissions", "scope_2_emissions", "scope_3_emissions", "carbon_neutrality_target_year"]
    statuts = dict(con.execute("SELECT champ, statut FROM extractions WHERE doc_id = ?", (doc_id,)).fetchall())
    absents = [c for c in attendus if statuts.get(c, "absent") == "absent"]
    if absents:
        signaler("donnees_climat_absentes", "attention", absents,
                 "Informations climatiques non trouvées dans le rapport : " + ", ".join(absents))

    con.execute("DELETE FROM anomalies WHERE doc_id = ?", (doc_id,))
    con.executemany("INSERT INTO anomalies (doc_id, regle, gravite, champs, detail) VALUES (?,?,?,?,?)",
                    [(doc_id, a["regle"], a["gravite"], a["champs"], a["detail"]) for a in anomalies])
    con.commit()
    return anomalies


# ---------------------------------------------------------------------------
# Assemblage du dataset final (une ligne par rapport)
# ---------------------------------------------------------------------------

def taille_entreprise(effectif: str | None, ca_m_eur: str | None) -> str | None:
    """Catégorie INSEE (décret 2008-1354) : PME < 250 salariés, ETI < 5 000, sinon GE.
    Le chiffre d'affaires sert de second critère (PME ≤ 50 M€, ETI ≤ 1 500 M€)."""
    if effectif is None and ca_m_eur is None:
        return None
    e = float(effectif) if effectif else None
    ca = float(ca_m_eur) if ca_m_eur else None
    if (e is None or e < 250) and (ca is None or ca <= 50):
        return "PME"
    if (e is None or e < 5000) and (ca is None or ca <= 1500):
        return "ETI"
    return "GE"


def construire_dataset(con) -> pd.DataFrame:
    docs = pd.read_sql("SELECT * FROM documents ORDER BY doc_id", con)
    ext = pd.read_sql("SELECT * FROM extractions", con)
    anomalies = pd.read_sql("SELECT * FROM anomalies", con)
    lignes, provenance = [], []
    for _, d in docs.iterrows():
        e = ext[ext.doc_id == d.doc_id].set_index("champ")
        # une valeur « non_verifie » ou « invalide » n'entre pas dans le dataset (elle reste consultable)
        fiable = e[e.statut.isin(["verifie", "approche", "corrige"])]
        ligne = {"doc_id": int(d.doc_id), **{c: fiable.valeur.get(c) for c in fiable.index}}
        ligne["company_size"] = taille_entreprise(ligne.get("number_of_employees"), ligne.get("turnover"))
        ligne["report_title"] = " ".join(str(x) for x in (d.type_document, d.entreprise, d.annee)
                                         if pd.notna(x) and x) or d.fichier
        ligne["report_year"] = None if pd.isna(d.annee) else int(d.annee)
        ligne["report_source"] = d.fichier
        ligne["extraction_date"] = e.date_extraction.max() if len(e) else None
        pages = sorted({int(p) for p in fiable.page.dropna()})
        ligne["page_reference"] = ", ".join(map(str, pages)) or None
        if not ligne.get("company_name"):
            ligne["company_name"] = d.entreprise
        lignes.append(ligne)

        provenance.append({
            "doc_id": int(d.doc_id),
            "report_source": d.fichier,
            "champs": {c: {"valeur": r.valeur, "valeur_brute": r.valeur_brute, "unite": r.unite,
                           "page": None if pd.isna(r.page) else int(r.page),
                           "citation": r.citation, "statut": r.statut}
                       for c, r in e.iterrows()},
            "anomalies": anomalies[anomalies.doc_id == d.doc_id]
                         .drop(columns=["id", "doc_id"]).to_dict("records"),
        })

    dataset = pd.DataFrame(lignes).reindex(columns=["doc_id"] + ORDRE_COLONNES)
    ecrire_table(con, dataset, "dataset_rse")
    dataset.to_csv(DOSSIER_DATA / "dataset_rse.csv", index=False, sep=";", encoding="utf-8-sig")
    with open(DOSSIER_DATA / "dataset_rse.json", "w", encoding="utf-8") as f:
        json.dump({"dataset": dataset.where(dataset.notna(), None).to_dict("records"),
                   "provenance": provenance}, f, ensure_ascii=False, indent=2)
    return dataset


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

def traiter_document(con, doc: dict, groupes: list[str] | None = None, forcer: bool = False,
                     mode: str = "extraire", progression=None) -> list[dict]:
    """Extraction (ou revérification) + contrôles de cohérence pour un document. Renvoie les anomalies.
    `progression(fraction, message)` est appelée avant chaque groupe (suivi dans l'application)."""
    doc["titre"] = " ".join(str(x) for x in (doc["type_document"], doc["entreprise"], doc["annee"]) if x) \
        or doc["fichier"]
    passages = [dict(p) for p in con.execute(
        "SELECT passage_id, ordre, page, section, texte, est_sommaire FROM passages "
        "WHERE doc_id = ? ORDER BY ordre", (doc["doc_id"],))]
    index = IndexBM25(passages)
    print(f"\n=== {doc['fichier']} ({doc['entreprise']} {doc['annee']}) ===")

    if mode == "reverifier":
        print(f"   {reverifier(con, doc['doc_id'], index)} valeurs revérifiées")
    elif mode == "extraire":
        deja_faits = {r[0] for r in con.execute(
            "SELECT DISTINCT groupe FROM extractions WHERE doc_id = ?", (doc["doc_id"],))}
        a_faire = [g for g in (groupes or GROUPES) if forcer or g not in deja_faits]
        for i, nom_groupe in enumerate(a_faire):
            if progression:
                progression(i / len(a_faire), f"groupe « {nom_groupe} » ({i + 1}/{len(a_faire)})")
            print(f"   … {nom_groupe}")
            extraire_groupe(con, doc, index, nom_groupe)

    anomalies = controler_coherence(con, doc["doc_id"], passages)
    print(f"   Contrôles de cohérence : {len(anomalies)} anomalie(s)")
    for a in anomalies:
        print(f"     [{a['gravite']}] {a['regle']} : {a['detail']}")
    return anomalies


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--groupes", nargs="+", choices=list(GROUPES), help="groupes de champs à extraire")
    parser.add_argument("--doc", type=int, help="identifiant d'un seul document")
    parser.add_argument("--forcer", action="store_true", help="ré-extrait même les groupes déjà faits")
    parser.add_argument("--dataset", action="store_true", help="reconstruit seulement le dataset final")
    parser.add_argument("--reverifier", action="store_true",
                        help="réapplique le contrôle qualité aux extractions existantes (sans LLM)")
    args = parser.parse_args()

    con = connexion()
    requete = "SELECT * FROM documents" + (" WHERE doc_id = ?" if args.doc else "")
    docs = con.execute(requete, (args.doc,) if args.doc else ()).fetchall()
    if not (args.dataset or args.reverifier):
        verifier_ollama()

    for d in docs:
        traiter_document(con, dict(d), groupes=args.groupes, forcer=args.forcer,
                         mode="reverifier" if args.reverifier else "dataset" if args.dataset else "extraire")

    dataset = construire_dataset(con)
    print(f"\nDataset : {len(dataset)} rapport(s) -> table dataset_rse, data/dataset_rse.csv, data/dataset_rse.json")
    con.close()


if __name__ == "__main__":
    main()
