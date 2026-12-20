"""Accès aux données de la base SQLite pour l'application (lecture seule, avec cache)."""
import html
import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # modules du projet (config, recherche…)

from config import BASE, CHEMIN_BD  # noqa: E402
from taxonomie import CATEGORIES  # noqa: E402

DUREE_CACHE = 30   # secondes : les résultats d'un script relancé apparaissent sans redémarrer l'application

# ---------------------------------------------------------------------------
# Libellés affichés (le texte reste toujours présent : la couleur n'est jamais le seul indice)
# ---------------------------------------------------------------------------

LIBELLES_STATUT = {
    "verifie": "Vérifiée", "approche": "Approchée", "corrige": "Corrigée",
    "non_verifie": "Non vérifiée", "invalide": "Rejetée", "absent": "Absente du rapport",
}
BADGES_STATUT = {
    "verifie": ":green-badge[:material/check: Vérifiée]", "approche": ":green-badge[:material/check: Approchée]",
    "corrige": ":blue-badge[:material/build: Corrigée]", "non_verifie": ":orange-badge[:material/help: Non vérifiée]",
    "invalide": ":red-badge[:material/close: Rejetée]", "absent": ":gray-badge[:material/remove: Absente]",
}
LIBELLES_NIVEAU = {"faible": "Faible", "modere": "Modéré", "eleve": "Élevé"}
LIBELLES_GRAVITE = {"faible": "Faible", "moyenne": "Moyenne", "elevee": "Élevée"}
LIBELLES_ANOMALIE = {"grave": "Grave", "attention": "À surveiller", "info": "Information"}

LIBELLES_REGLES = {
    "unite_contradictoire": "Unités contradictoires dans le rapport",
    "somme_scopes": "Somme des scopes différente du total publié",
    "ordre_grandeur_scopes": "Ordre de grandeur des scopes invraisemblable",
    "intensite_salarie": "Intensité carbone par salarié invraisemblable",
    "donnees_climat_absentes": "Données climatiques non publiées",
    "extraction_colonne_annee": "Correction : colonne de l'année précédente",
    "extraction_devise": "Correction : devise mal lue",
    "extraction_mauvaise_ligne": "Correction : valeur lue sur une autre ligne",
}

# Colonnes du dataset (noms du cahier des charges) -> libellés lisibles
LIBELLES_CHAMPS = {
    "company_name": "Entreprise", "siren": "SIREN", "siret": "SIRET", "vat_number": "N° TVA",
    "country": "Pays", "region": "Ville / région", "industry_sector": "Secteur", "company_size": "Taille",
    "number_of_employees": "Effectif", "turnover": "Chiffre d'affaires (M€)", "net_income": "Résultat net (M€)",
    "ebitda": "EBITDA (M€)", "total_emissions_tCO2e": "Émissions totales (tCO2e)",
    "scope_1_emissions": "Scope 1 (tCO2e)", "scope_2_emissions": "Scope 2 (tCO2e)",
    "scope_3_emissions": "Scope 3 (tCO2e)", "carbon_neutrality_target_year": "Neutralité carbone visée",
    "has_sustainability_policy": "Politique RSE", "esg_goals": "Objectifs ESG",
    "climate_risk_management": "Gestion des risques climatiques", "certifications": "Certifications",
    "report_title": "Rapport", "report_year": "Année", "report_source": "Fichier source",
    "extraction_date": "Date d'extraction", "page_reference": "Pages sources",
}
CHAMPS_NUMERIQUES = {"number_of_employees", "turnover", "net_income", "ebitda", "total_emissions_tCO2e",
                     "scope_1_emissions", "scope_2_emissions", "scope_3_emissions"}


def libelle_categorie(cat: str) -> str:
    return CATEGORIES[cat]["libelle"] if cat in CATEGORIES else "Aucune"


def libelle_champ(champ: str) -> str:
    return LIBELLES_CHAMPS.get(champ, champ)


def libelle_regle(regle: str) -> str:
    return LIBELLES_REGLES.get(regle, regle)


def traduire_regles(texte: str) -> str:
    """Remplace les identifiants internes des règles par leur libellé dans un texte (ex. raisons d'un verdict)."""
    for code, libelle in LIBELLES_REGLES.items():
        texte = texte.replace(code, libelle.lower())
    return texte


def nombre_fr(valeur, decimales: int = 0) -> str:
    """21659000 -> « 21 659 000 » ; renvoie « — » si vide."""
    try:
        return f"{float(valeur):,.{decimales}f}".replace(",", " ").replace(".", ",")
    except (TypeError, ValueError):
        return "—"


def badge_gravite(gravite: str | None) -> str:
    return {"faible": ":gray-badge[:material/info: Gravité faible]",
            "moyenne": ":orange-badge[:material/warning: Gravité moyenne]",
            "elevee": ":red-badge[:material/priority_high: Gravité élevée]"}.get(gravite, "")


def badge_risque(niveau: str) -> str:
    return {"faible": ":green-badge[:material/verified: Risque faible]",
            "modere": ":orange-badge[:material/error: Risque modéré]",
            "eleve": ":red-badge[:material/report: Risque élevé]"}.get(niveau, niveau)


def phrase_verdict(verdict: str, seuil: float) -> str:
    """Une seule lecture du verdict : le niveau de risque, et ce qu'il signifie par rapport au seuil."""
    seuil_txt = nombre_fr(seuil, 2)
    if verdict == "toxique":
        return f"Score au-dessus du seuil de toxicité ({seuil_txt}) : **document jugé toxique**."
    return f"Score sous le seuil de toxicité ({seuil_txt}) : **document jugé non toxique**."


def alerte_anomalie(gravite: str, titre: str, detail: str) -> None:
    """Encadré coloré selon la gravité : rouge (grave), orange (à surveiller), bleu (information)."""
    texte = f"**{titre}** — {detail}"
    if gravite == "grave":
        st.error(texte, icon=":material/report:")
    elif gravite == "attention":
        st.warning(texte, icon=":material/warning:")
    else:
        st.info(texte, icon=":material/info:")


def etat_vide(message: str, page: str | None = None, libelle: str | None = None,
              icone: str | None = None) -> None:
    """Message de page vide, avec un lien vers la page de l'application qui permet d'agir."""
    st.info(message, icon=":material/info:")
    if page:
        st.page_link(page, label=libelle or "Ouvrir", icon=icone)


def graphique_score(score_textuel: float, score_donnees: float, poids_textuel: float, poids_donnees: float,
                    seuil: float):
    """Composition du score global (barre empilée) et position du seuil de toxicité."""
    import altair as alt

    sombre = st.context.theme.type == "dark"
    c1, c2, fond, encre = (("#3987e5", "#d95926", "#1a1a19", "#c3c2b7") if sombre
                           else ("#2a78d6", "#eb6834", "#fcfcfb", "#52514e"))
    df = pd.DataFrame({
        "Composante": ["Discours (passages)", "Transparence des données"],
        "Contribution": [poids_textuel * score_textuel, poids_donnees * score_donnees],
        "Score brut": [score_textuel, score_donnees],
        "Poids": [poids_textuel, poids_donnees],
        "ordre": [0, 1],
    })
    barre = alt.Chart(df).mark_bar(size=22, stroke=fond, strokeWidth=2).encode(
        x=alt.X("Contribution:Q", stack="zero", scale=alt.Scale(domain=[0, 1]),
                axis=alt.Axis(title=None, values=[0, 1], format="d", labelColor=encre, grid=False,
                              domain=True, domainColor=encre, tickColor=encre)),   # bornes 0 et 1 seulement
        color=alt.Color("Composante:N", scale=alt.Scale(domain=list(df.Composante), range=[c1, c2]),
                        legend=alt.Legend(orient="top", direction="horizontal", title=None, labelColor=encre,
                                          symbolType="square", labelFontSize=12)),
        order=alt.Order("ordre:Q"),
        tooltip=["Composante", alt.Tooltip("Score brut:Q", format=".2f"), alt.Tooltip("Poids:Q", format=".1f"),
                 alt.Tooltip("Contribution:Q", format=".2f")])
    regle = alt.Chart(pd.DataFrame({"x": [seuil]})).mark_rule(color=encre, strokeDash=[4, 3], strokeWidth=2).encode(
        x="x:Q", tooltip=[alt.Tooltip("x:Q", title="Seuil de toxicité", format=".2f")])
    etiquette = alt.Chart(pd.DataFrame({"x": [seuil], "t": [f"seuil {nombre_fr(seuil, 2)}"]})).mark_text(
        dy=-22, color=encre, fontSize=11).encode(x="x:Q", text="t:N")
    return (barre + regle + etiquette).properties(
        height=60, padding={"top": 10, "bottom": 5, "left": 5, "right": 10}).configure_view(stroke=None)


def lire(requete: str, params: tuple = ()) -> pd.DataFrame:
    if BASE == "oracle":
        import oracledb
        from db import connexion
        con = connexion()
        try:
            return pd.read_sql(requete, con, params=params)
        except oracledb.DatabaseError as e:
            if "ORA-00942" in str(e):   # table pas encore créée (étape non exécutée)
                return pd.DataFrame()
            raise
        finally:
            con.close()
    if not CHEMIN_BD.exists():
        return pd.DataFrame()
    with sqlite3.connect(f"file:{CHEMIN_BD}?mode=ro", uri=True) as con:
        try:
            return pd.read_sql(requete, con, params=params)
        except (pd.errors.DatabaseError, sqlite3.OperationalError):
            return pd.DataFrame()       # table pas encore créée (étape non exécutée)


@st.cache_data(ttl=DUREE_CACHE)
def documents() -> pd.DataFrame:
    return lire("SELECT * FROM documents ORDER BY entreprise, annee")


@st.cache_data(ttl=DUREE_CACHE)
def dataset() -> pd.DataFrame:
    return lire("SELECT * FROM dataset_rse")


@st.cache_data(ttl=DUREE_CACHE)
def extractions(doc_id: int) -> pd.DataFrame:
    return lire("SELECT * FROM extractions WHERE doc_id = ? ORDER BY groupe, champ", (doc_id,))


@st.cache_data(ttl=DUREE_CACHE)
def verdicts() -> pd.DataFrame:
    return lire("SELECT v.*, d.entreprise, d.annee, d.fichier FROM verdicts v JOIN documents d ON d.doc_id = v.doc_id")


@st.cache_data(ttl=DUREE_CACHE)
def analyses(doc_id: int) -> pd.DataFrame:
    return lire("""SELECT a.*, p.page, p.section, p.texte FROM analyses_toxicite a
                   JOIN passages p ON p.passage_id = a.passage_id WHERE a.doc_id = ? AND a.origine = 'selection'
                   ORDER BY p.ordre""", (doc_id,))


@st.cache_data(ttl=DUREE_CACHE)
def anomalies() -> pd.DataFrame:
    return lire("SELECT a.*, d.entreprise, d.annee FROM anomalies a JOIN documents d ON d.doc_id = a.doc_id")


@st.cache_data(ttl=DUREE_CACHE)
def journal_llm() -> pd.DataFrame:
    return lire("SELECT * FROM journal_llm")


@st.cache_data(ttl=DUREE_CACHE)
def statistiques() -> dict:
    compte = lambda table: int(lire(f"SELECT COUNT(*) AS n FROM {table}").get("n", pd.Series([0])).iloc[0])
    return {t: compte(t) for t in ("documents", "passages", "extractions", "analyses_toxicite", "anomalies")}


def choisir_document(cle: str, docs: pd.DataFrame | None = None) -> int | None:
    """Sélecteur de document commun aux pages ; mémorise le choix entre les pages."""
    docs = documents() if docs is None else docs
    if docs.empty:
        etat_vide("Aucun rapport dans la base pour l'instant.", "interface/ajout.py", "Ajouter un rapport",
                  ":material/upload_file:")
        return None
    options = {int(d.doc_id): f"{d.entreprise} {d.annee or ''} — {d.fichier}" for d in docs.itertuples()}
    defaut = st.session_state.get("doc_id")
    index = list(options).index(defaut) if defaut in options else 0
    doc_id = st.selectbox("Document", list(options), index=index, format_func=options.get, key=cle)
    st.session_state["doc_id"] = doc_id
    return doc_id


def charger_json(texte: str | None) -> dict:
    try:
        return json.loads(texte) if texte else {}
    except json.JSONDecodeError:
        return {}


def surligner(texte: str, extrait: str | None) -> str:
    """Affiche le passage en HTML échappé, avec l'extrait problématique surligné s'il est retrouvé tel quel."""
    t = html.escape(texte)
    if isinstance(extrait, str) and extrait:
        e = html.escape(extrait.strip("«»“”\"' …."))
        if e and e in t:
            t = t.replace(e, f"<mark>{e}</mark>", 1)
    return t
