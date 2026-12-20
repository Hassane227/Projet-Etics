"""Page « Ajouter un rapport » : dépôt d'un fichier et suivi du traitement en arrière-plan (étape 6)."""
from datetime import datetime

import pandas as pd
import streamlit as st

from config import FORMATS_ACCEPTES, MAX_PASSAGES_TOXICITE
from db import connexion
from interface.style import carte
from pipeline import DOSSIER_LOGS, demarrer_worker, soumettre, worker_actif

st.title("Ajouter un rapport complet")

# ---------------------------------------------------------------------------
with st.form("depot", clear_on_submit=True):
    fichier = st.file_uploader("Rapport (PDF, DOCX, XLSX, XLS, CSV, TXT)",
                               type=[f.lstrip(".") for f in sorted(FORMATS_ACCEPTES)])
    c1, c2, c3 = st.columns([2, 1, 2])
    entreprise = c1.text_input("Entreprise *", placeholder="ex. Danone")
    annee = c2.number_input("Année du rapport", min_value=1990, max_value=2100, value=datetime.now().year - 1)
    type_document = c3.text_input("Type de document", placeholder="ex. Rapport de durabilité")
    max_passages = st.slider("Passages analysés pour la toxicité", 8, 80, MAX_PASSAGES_TOXICITE, step=4,
                             help="Les plus suspects selon le pré-filtre lexical. Plus il y en a, plus le verdict "
                                  "est solide, mais plus c'est long (environ 1 min 45 par passage sur CPU).")
    st.caption(f"Durée estimée sur ce PC : environ {35 + max_passages * 105 // 60} minutes "
               f"(extraction ~35 min + toxicité ~{max_passages * 105 // 60} min).")
    envoyer = st.form_submit_button("Lancer l'analyse", type="primary", icon=":material/play_arrow:")

if envoyer:
    if fichier is None:
        st.error("Choisissez un fichier.", icon=":material/error:")
    elif not entreprise.strip():
        st.error("Indiquez le nom de l'entreprise.", icon=":material/error:")
    else:
        try:
            tid = soumettre(fichier.name, fichier.getvalue(), entreprise.strip(), int(annee),
                            type_document.strip(), max_passages)
            st.success(f"« {fichier.name} » est en file d'attente (traitement n° {tid}). "
                       f"Suivez l'avancement ci-dessous.")
        except ValueError as e:
            st.error(str(e), icon=":material/error:")

# ---------------------------------------------------------------------------
STATUTS = {"en_attente": ":gray-badge[:material/schedule: En attente]",
           "en_cours": ":blue-badge[:material/autorenew: En cours]",
           "termine": ":green-badge[:material/check_circle: Terminé]",
           "erreur": ":red-badge[:material/error: Erreur]"}


def duree(debut, fin) -> str:
    # une date absente peut arriver en None ou en NaN (pandas) selon la base : seules les chaînes comptent
    if not isinstance(debut, str):
        return ""
    secondes = int(((datetime.fromisoformat(fin) if isinstance(fin, str) else datetime.now())
                    - datetime.fromisoformat(debut)).total_seconds())
    return f"{secondes // 3600} h {secondes % 3600 // 60:02d} min" if secondes >= 3600 else f"{secondes // 60} min"


@st.fragment(run_every=10)
def suivi() -> None:
    with connexion() as con:
        t = pd.read_sql("SELECT * FROM traitements ORDER BY id DESC", con)
    st.subheader("Traitements")
    actif = worker_actif()
    en_file = t[t.statut.isin(["en_attente", "en_cours"])] if not t.empty else t
    if actif:
        st.markdown(":green-badge[:material/sync: Processus de travail actif]")
    elif not en_file.empty:
        st.warning(icon=":material/pause_circle:", body="Des traitements attendent mais aucun processus de travail ne tourne "
                   "(PC redémarré, application relancée…).")
        if st.button("Reprendre les traitements", icon=":material/play_arrow:"):
            demarrer_worker()
            st.rerun()
    if t.empty:
        st.info("Aucun traitement pour l'instant.", icon=":material/info:")
        return

    for r in t.itertuples():
        with carte(f"traitement_{r.id}"):
            c1, c2 = st.columns([3, 1])
            c1.markdown(f"**{r.fichier}** · traitement n° {r.id}")
            c2.markdown(f"{STATUTS.get(r.statut, r.statut)}  \n<small>{duree(r.debut, r.fin)}</small>",
                        unsafe_allow_html=True)
            if r.statut in ("en_cours", "en_attente"):
                st.progress(float(r.progression or 0), text=r.etape or "")
            if isinstance(r.message, str) and r.message:      # NaN (valeur vide) est « vrai » en Python
                (st.error if r.statut == "erreur" else st.caption)(r.message)
            log = DOSSIER_LOGS / f"traitement_{r.id}.log"
            if log.exists():
                with st.expander("Journal", icon=":material/terminal:"):
                    lignes = log.read_text(encoding="utf-8", errors="replace").splitlines()
                    st.code("\n".join(lignes[-40:]) or "(vide)", language=None)
            if r.statut == "erreur" and st.button("Relancer", key=f"relancer_{r.id}", icon=":material/refresh:"):
                with connexion() as con:
                    con.execute("UPDATE traitements SET statut = 'en_attente', message = NULL, fin = NULL "
                                "WHERE id = ?", (r.id,))
                demarrer_worker()
                st.rerun()
            if r.statut == "termine":
                st.page_link("interface/toxicite.py", label="Voir le verdict", icon=":material/gpp_maybe:")


suivi()
