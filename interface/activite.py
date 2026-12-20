"""Suivi des analyses en arrière-plan, visible sur toutes les pages (barre latérale) + notification de fin."""
import html

import streamlit as st

from analyse_rapide import analyses_en_cours
from db import connexion
from interface.style import carte

# Petit indicateur de chargement animé (Streamlit n'a pas de spinner persistant)
CHARGEMENT = """<style>@keyframes etics-rotation{to{transform:rotate(360deg)}}
.etics-chargement{display:inline-block;width:.85em;height:.85em;margin-right:.45em;vertical-align:-.1em;
border:2px solid rgba(54,87,195,.25);border-top-color:#3657C3;border-radius:50%;
animation:etics-rotation .9s linear infinite}</style><span class="etics-chargement"></span>"""


def chargement(texte: str) -> None:
    st.markdown(f"{CHARGEMENT}<b>{html.escape(texte)}</b>", unsafe_allow_html=True)


def activites() -> list[dict]:
    """Analyses rapides et rapports complets en cours ou en file d'attente."""
    with connexion() as con:
        rapports = [dict(r) for r in con.execute(
            "SELECT id, fichier AS nom, etape, progression FROM traitements "
            "WHERE statut IN ('en_attente', 'en_cours') ORDER BY id")]
    return ([{**r, "type": "rapide"} for r in analyses_en_cours()]
            + [{**r, "type": "rapport"} for r in rapports])


def fin(type_: str, id_: int) -> tuple[str, str]:
    """Message de notification et icône pour une activité qui vient de se terminer."""
    with connexion() as con:
        if type_ == "rapide":
            r = con.execute("SELECT nom, statut, verdict, score, message FROM analyses_rapides WHERE id = ?",
                            (id_,)).fetchone()
            if r and r["statut"] == "termine":
                return (f"Analyse rapide terminée — {r['nom']} : {r['verdict'].replace('_', ' ')} "
                        f"(score {r['score']:.2f})", ":material/check_circle:")
        else:
            r = con.execute("SELECT fichier AS nom, statut, message FROM traitements WHERE id = ?", (id_,)).fetchone()
            if r and r["statut"] == "termine":
                return f"Rapport traité — {r['nom']}. {r['message'] or ''}", ":material/check_circle:"
    nom = r["nom"] if r else f"n° {id_}"
    return f"Échec de l'analyse « {nom} » : {(r['message'] if r else '') or 'voir le journal'}", ":material/error:"


def suivi_activite() -> None:
    """À appeler dans app.py : indicateur en barre latérale, rafraîchi tant qu'une analyse tourne."""
    for message, icone in st.session_state.pop("notifications", []):
        st.toast(message, icon=icone, duration="long")

    en_cours = activites()

    @st.fragment(run_every=4 if en_cours else None)
    def indicateur() -> None:
        actives = activites()
        cles = {(a["type"], a["id"]) for a in actives}
        suivies = st.session_state.setdefault("activites_suivies", set())
        terminees = suivies - cles
        st.session_state["activites_suivies"] = cles
        if terminees:          # une analyse vient de finir : notification et rafraîchissement de la page affichée
            st.session_state["notifications"] = [fin(t, i) for t, i in sorted(terminees)]
            st.rerun(scope="app")
        if not actives:
            return
        st.caption("EN ARRIÈRE-PLAN")
        for a in actives:
            with carte(f"activite_{a['type']}_{a['id']}"):
                chargement("Analyse rapide" if a["type"] == "rapide" else "Rapport complet")
                st.caption(a["nom"])
                st.progress(float(a["progression"] or 0), text=f"{float(a['progression'] or 0):.0%}")
                st.page_link("interface/rapide.py" if a["type"] == "rapide" else "interface/ajout.py",
                             label="Suivre", icon=":material/visibility:")

    with st.sidebar:
        indicateur()
