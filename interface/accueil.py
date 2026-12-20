"""Page d'accueil : accès directs aux actions et synthèse des verdicts."""
import streamlit as st

from config import SEUIL_TOXIQUE
from interface.donnees import badge_risque, etat_vide, lire, nombre_fr, statistiques, verdicts
from interface.style import carte

st.title("ETICS — Toxicité éthique des rapports RSE")

# --- Que voulez-vous faire ? -----------------------------------------------------
st.subheader("Que voulez-vous faire ?")
ACTIONS = [
    ("extrait", ":material/bolt: Analyser un court extrait",
     "PDF, DOCX, TXT ou texte collé, 3 pages maximum. Résultat en quelques minutes.",
     "interface/rapide.py", "Analyse rapide"),
    ("rapport", ":material/upload_file: Analyser un rapport complet",
     "Extraction des données et verdict, en arrière-plan (environ 2 h sur ce PC).",
     "interface/ajout.py", "Ajouter un rapport"),
    ("resultats", ":material/monitoring: Consulter les résultats",
     "Tableau de bord du corpus : indicateurs comparés, qualité des données, toxicité.",
     "interface/tableau_bord.py", "Tableau de bord"),
]
for colonne, (cle, titre, texte, page, lien) in zip(st.columns(3), ACTIONS):
    with colonne, carte(f"action_{cle}", height="stretch"):
        st.markdown(f"**{titre}**")
        st.caption(texte)
        st.page_link(page, label=lien, icon=":material/arrow_forward:")

# --- Verdicts ------------------------------------------------------------------------
st.subheader("Rapports analysés")
v = verdicts()
if v.empty:
    etat_vide("Aucun rapport analysé pour l'instant.", "interface/ajout.py", "Ajouter un rapport",
              ":material/upload_file:")
else:
    for r in v.sort_values("score_global", ascending=False).itertuples():
        with carte(f"verdict_{r.Index}"):
            c1, c2, c3 = st.columns([2.2, 1.6, 1.2], vertical_alignment="center")
            c1.markdown(f"**{r.entreprise} {r.annee or ''}**  \n"
                        f":gray[{int(r.nb_toxiques)} passage(s) toxique(s) sur {int(r.nb_analyses)} analysés]")
            c2.markdown(f"{badge_risque(r.niveau)}  \n:gray[{'Jugé toxique' if r.verdict == 'toxique' else 'Jugé non toxique'}"
                        f" · score {nombre_fr(r.score_global, 2)} (seuil {nombre_fr(SEUIL_TOXIQUE, 2)})]")
            c3.progress(min(float(r.score_global), 1.0))

# --- Corpus ------------------------------------------------------------------------
stats = statistiques()
rapides = lire("SELECT COUNT(*) AS n FROM analyses_rapides WHERE statut = 'termine'")
c = st.columns(3)
c[0].metric("Rapports dans le corpus", stats["documents"])
c[1].metric("Passages lus", nombre_fr(stats["passages"]))
c[2].metric("Analyses rapides", int(rapides.n.iloc[0]) if not rapides.empty else 0)

with st.expander("Comment fonctionne le système ?", icon=":material/schema:"):
    st.markdown("""
1. **Lecture** — le document (PDF, DOCX, XLSX, TXT) est nettoyé et découpé en passages d'environ 1 000 caractères.
2. **Extraction** — pour chaque donnée du cahier des charges, les passages pertinents sont retrouvés (recherche
   BM25), puis le LLM local extrait la valeur avec une citation ; des contrôles vérifient la citation, les unités
   et la cohérence des chiffres.
3. **Toxicité** — les passages les plus suspects sont jugés par le LLM selon une taxonomie éthique, puis
   contre-vérifiés par des règles ; le verdict combine le discours (70 %) et la transparence des données (30 %).
4. **Évaluation** — un échantillon de passages est annoté à la main pour mesurer la fiabilité du système.
""")
