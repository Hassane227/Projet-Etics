"""ÉTAPE 4 — Application de restitution (Streamlit).

Lancement :
    streamlit run app.py
"""
import streamlit as st

from interface.activite import suivi_activite
from interface.style import ICONE, appliquer_style

st.set_page_config(page_title="ETICS — Toxicité éthique des rapports RSE", page_icon=ICONE,
                   layout="wide")
appliquer_style()       # habillage SmartContractor (logo, cartes, menu)

# Menu organisé par usage : analyser un document, consulter les résultats, explorer, évaluer le système
pages = st.navigation({
    "": [
        st.Page("interface/accueil.py", title="Accueil", icon=":material/home:", default=True),
    ],
    "Analyser": [
        st.Page("interface/rapide.py", title="Analyse rapide", icon=":material/bolt:"),
        st.Page("interface/ajout.py", title="Ajouter un rapport complet", icon=":material/upload_file:"),
    ],
    "Résultats": [
        st.Page("interface/tableau_bord.py", title="Tableau de bord", icon=":material/monitoring:"),
        st.Page("interface/toxicite.py", title="Toxicité éthique", icon=":material/gpp_maybe:"),
        st.Page("interface/dataset.py", title="Données extraites", icon=":material/table_chart:"),
        st.Page("interface/qualite.py", title="Qualité des données", icon=":material/fact_check:"),
    ],
    "Explorer": [
        st.Page("interface/chatbot.py", title="Assistant questions-réponses", icon=":material/forum:"),
    ],
    "Évaluation": [
        st.Page("interface/annotation.py", title="Annotation & évaluation", icon=":material/rate_review:"),
    ],
})
suivi_activite()        # analyses en arrière-plan : indicateur sur toutes les pages + notification de fin
pages.run()
