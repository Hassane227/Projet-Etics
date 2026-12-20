"""Page « Chatbot » : interroger les rapports en langage naturel (RAG : BM25 + LLM local)."""
import re
import unicodedata
from itertools import chain

import streamlit as st

from interface.donnees import documents, etat_vide, lire
from llm import LLMErreur, generer_flux
from recherche import IndexBM25

NB_SOURCES = 4

st.title("Assistant questions-réponses")

docs = documents()
if docs.empty:
    etat_vide("Aucun rapport dans la base pour l'instant.", "interface/ajout.py", "Ajouter un rapport",
              ":material/upload_file:")
    st.stop()

options = {0: "Tous les documents"} | {int(d.doc_id): f"{d.entreprise} {d.annee or ''}" for d in docs.itertuples()}
c1, c2 = st.columns([3, 1])
perimetre = c1.selectbox("Rechercher dans", list(options), format_func=options.get)
recherche_seule = c2.toggle("Recherche seule", help="Affiche les sources trouvées sans appeler le LLM (instantané).")


@st.cache_resource(show_spinner="Indexation des passages…")
def index_pour(doc_ids: tuple) -> IndexBM25:
    filtre = f"AND p.doc_id IN ({','.join('?' * len(doc_ids))})" if doc_ids else ""
    passages = lire(f"""SELECT p.passage_id, p.doc_id, p.page, p.section, p.texte,
                               d.entreprise, d.annee
                        FROM passages p JOIN documents d ON d.doc_id = p.doc_id
                        WHERE p.est_sommaire = 0 {filtre}""", doc_ids)
    return IndexBM25(passages.to_dict("records"))


# Mots d'une question qui renvoient à un champ du dataset structuré (étape 2)
DECLENCHEURS = {
    "scope_1_emissions": ["scope 1"], "scope_2_emissions": ["scope 2"], "scope_3_emissions": ["scope 3"],
    "total_emissions_tCO2e": ["emissions totales", "total des emissions", "empreinte carbone", "bilan carbone"],
    "turnover": ["chiffre d affaires", "ca "], "net_income": ["resultat net", "benefice"], "ebitda": ["ebitda"],
    "number_of_employees": ["salaries", "effectif", "collaborateurs", "employes"],
    "carbon_neutrality_target_year": ["neutralite", "zero emission nette", "net zero", "zero net"],
    "certifications": ["certification", "iso", "b corp"], "siren": ["siren"], "siret": ["siret"],
    "industry_sector": ["secteur"], "company_size": ["taille"],
}
UNITES = {"turnover": "M€", "net_income": "M€", "ebitda": "M€", "number_of_employees": "salariés",
          "total_emissions_tCO2e": "tCO2e", "scope_1_emissions": "tCO2e", "scope_2_emissions": "tCO2e",
          "scope_3_emissions": "tCO2e"}


def normaliser(texte: str) -> str:
    texte = unicodedata.normalize("NFKD", texte.lower().replace("’", "'"))
    return " " + re.sub(r"[^a-z0-9]+", " ", "".join(c for c in texte if not unicodedata.combining(c))) + " "


def donnees_structurees(question: str, doc_ids: tuple) -> list[str]:
    """Valeurs vérifiées du dataset correspondant aux champs évoqués dans la question."""
    q = normaliser(question)
    champs = [c for c, mots in DECLENCHEURS.items() if any(f" {m.strip()} " in q for m in mots)]
    if not champs:
        return []
    filtre_doc = f"AND e.doc_id IN ({','.join('?' * len(doc_ids))})" if doc_ids else ""
    ext = lire(f"""SELECT e.*, d.entreprise, d.annee FROM extractions e JOIN documents d ON d.doc_id = e.doc_id
                   WHERE e.statut IN ('verifie', 'approche', 'corrige')
                   AND e.champ IN ({','.join('?' * len(champs))}) {filtre_doc}""", (*champs, *doc_ids))
    anomalies = lire("SELECT doc_id, champs, detail FROM anomalies")
    lignes = []
    for e in ext.itertuples():
        valeur = f"{float(e.valeur):,.0f}".replace(",", " ") if e.champ in UNITES else e.valeur
        ligne = (f"{e.entreprise} {e.annee} — {e.champ} = {valeur} {UNITES.get(e.champ, '')}".strip()
                 + f" (page {e.page}, valeur {'corrigée' if e.statut == 'corrige' else 'vérifiée'})")
        for a in anomalies[(anomalies.doc_id == e.doc_id) & anomalies.champs.str.contains(e.champ)].itertuples():
            ligne += f" ; anomalie : {a.detail}"
        lignes.append(ligne)
    return lignes


def construire_prompt(question: str, sources: list[dict], donnees: list[str]) -> str:
    extraits = "\n\n".join(f"[{i}] {s['entreprise']} {s['annee']}, page {s['page']} :\n{s['texte']}"
                           for i, s in enumerate(sources, start=1))
    bloc_donnees = ("Données structurées vérifiées [D] (extraites et contrôlées par le système ; "
                    "PRIORITAIRES pour les chiffres) :\n" + "\n".join(f"- {d}" for d in donnees) + "\n\n"
                    if donnees else "")
    return f"""Tu es un assistant d'analyse de rapports RSE. Réponds en français à la question, en t'appuyant \
UNIQUEMENT sur les informations ci-dessous. Cite tes sources sous la forme [D] ou [n] après chaque information. \
Pour un chiffre, utilise en priorité les données [D] : les tableaux des extraits sont aplatis et faciles à \
mal lire. Si les informations ne permettent pas de répondre, dis-le clairement au lieu d'inventer. \
Sois concis (5 phrases maximum) et donne les chiffres avec leur unité.

{bloc_donnees}Extraits :
{extraits}

Question : {question}
Réponse :"""


def afficher_donnees(donnees: list[str]) -> None:
    with st.expander(f"[D] {len(donnees)} donnée(s) vérifiée(s) du dataset", icon=":material/database:"):
        for d in donnees:
            st.caption(d)


def afficher_sources(sources: list[dict]) -> None:
    with st.expander(f"{len(sources)} passage(s) consulté(s)", icon=":material/menu_book:"):
        for i, s in enumerate(sources, start=1):
            st.markdown(f"**[{i}] {s['entreprise']} {s['annee']} — page {s['page']}** · "
                        f"_{s['section'] or 'section inconnue'}_ · pertinence {s['score']}")
            st.caption(s["texte"][:700] + ("…" if len(s["texte"]) > 700 else ""))


if "historique" not in st.session_state:
    st.session_state.historique = []

for message in st.session_state.historique:
    with st.chat_message(message["role"]):
        st.markdown(message["contenu"])
        if message.get("donnees"):
            afficher_donnees(message["donnees"])
        if message.get("sources"):
            afficher_sources(message["sources"])

exemples = ["Quelles sont les émissions du scope 3 ?", "L'entreprise a-t-elle recours à la compensation carbone ?",
            "Quels sont les objectifs climat pour 2030 ?"]
choix = None
if not st.session_state.historique:
    st.markdown("**:material/lightbulb: Exemples de questions**")
    colonnes = st.columns(len(exemples))
    for col, ex in zip(colonnes, exemples):
        if col.button(ex, width="stretch", icon=":material/chat_bubble:"):
            choix = ex

question = st.chat_input("Votre question sur les rapports…") or choix
if question:
    st.session_state.historique.append({"role": "user", "contenu": question})
    with st.chat_message("user"):
        st.markdown(question)

    doc_ids = () if perimetre == 0 else (perimetre,)
    sources = index_pour(doc_ids).chercher(question, k=NB_SOURCES)
    donnees = donnees_structurees(question, doc_ids)
    with st.chat_message("assistant"):
        if donnees:
            afficher_donnees(donnees)
        if not sources and not donnees:
            reponse = "Aucun passage ne correspond à cette question dans les documents sélectionnés."
            st.markdown(reponse)
        elif recherche_seule:
            reponse = "Voici les informations les plus pertinentes (mode recherche seule, sans LLM) :"
            st.markdown(reponse)
        else:
            afficher_sources(sources)
            try:
                with st.spinner("Le modèle lit les sources et rédige la réponse (3 à 4 minutes sur ce PC)…",
                                show_time=True):
                    flux = generer_flux(construire_prompt(question, sources, donnees))
                    premier = next(flux, "")
                reponse = st.write_stream(chain([premier], flux))
            except LLMErreur as e:
                reponse = f"Le LLM n'a pas pu répondre : {e}"
                st.error(reponse, icon=":material/error:")
        if recherche_seule and sources:
            afficher_sources(sources)
    st.session_state.historique.append({"role": "assistant", "contenu": reponse or "", "sources": sources,
                                        "donnees": donnees})

if st.session_state.historique and st.button("Effacer la conversation", icon=":material/delete:"):
    st.session_state.historique = []
    st.rerun()
