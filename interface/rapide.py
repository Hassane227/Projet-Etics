"""Page « Analyse rapide » : toxicité éthique d'un court extrait de rapport RSE (3 pages maximum)."""
import json
from datetime import datetime

import pandas as pd
import streamlit as st

from analyse_rapide import (FORMATS_FICHIER, FORMATS_IMAGE, AnalyseRapideErreur, analyses_en_cours, estimer_duree,
                            lancer, lire_entree, relancer, tesseract_disponible, texte_en_blocs, verifier_longueur)
from config import MAX_CARACTERES_ANALYSE_RAPIDE, MAX_PAGES_ANALYSE_RAPIDE, SEUIL_TOXIQUE
from db import connexion
from interface.activite import chargement
from interface.style import carte
from interface.donnees import (badge_gravite, badge_risque, libelle_categorie, nombre_fr,
                               phrase_verdict, surligner)
from pipeline import worker_actif

st.title("Analyse rapide")

ocr_ok = tesseract_disponible()
titre = st.text_input("Entreprise ou titre de l'extrait (facultatif)", placeholder="ex. Danone 2023, chapitre climat")

onglet_fichier, onglet_image, onglet_texte = st.tabs(
    [":material/description: Fichier", ":material/image: Image", ":material/edit: Texte collé"])
entree = None   # (nom, source, nb_pages, blocs)

with onglet_fichier:
    f = st.file_uploader(f"PDF, DOCX ou TXT — {MAX_PAGES_ANALYSE_RAPIDE} pages maximum",
                         type=[e.lstrip(".") for e in sorted(FORMATS_FICHIER)], key="fichier_rapide")
    if f is not None:
        try:
            with st.spinner("Lecture du document…"):
                blocs, nb_pages, source = lire_entree(f.name, f.getvalue())
            entree = (f.name, source, nb_pages, blocs)
        except AnalyseRapideErreur as e:
            st.error(str(e))

with onglet_image:
    if not ocr_ok:
        st.info(icon=":material/document_scanner:", body="La lecture d'images (et de PDF scannés) utilise l'OCR **Tesseract**, qui n'est pas installé "
                "sur ce PC. Le LLM local a été testé pour cette tâche : trop lent (~10 min par page) et il "
                "reformule le texte au lieu de le recopier, ce qui fausserait l'analyse.")
        with st.expander("Installer Tesseract", icon=":material/download:"):
            st.markdown("1. Télécharger l'installateur Windows de Tesseract (version maintenue par l'université de "
                        "Mannheim : page *UB-Mannheim/tesseract* sur GitHub).\n"
                        "2. Pendant l'installation, cocher les langues **French** et **English** "
                        "(*Additional language data*).\n"
                        "3. Garder le dossier proposé (`C:\\Program Files\\Tesseract-OCR`), puis recharger cette page.")
    else:
        img = st.file_uploader("Capture ou photo d'une page de rapport",
                               type=[e.lstrip(".") for e in sorted(FORMATS_IMAGE)], key="image_rapide")
        if img is not None:
            st.image(img, width=320)
            try:
                with st.spinner("Lecture du texte de l'image (OCR)…"):
                    blocs, nb_pages, source = lire_entree(img.name, img.getvalue())
                entree = (img.name, source, nb_pages, blocs)
            except AnalyseRapideErreur as e:
                st.error(str(e))

with onglet_texte:
    texte = st.text_area(f"Collez le texte ({MAX_CARACTERES_ANALYSE_RAPIDE:,} caractères maximum)".replace(",", " "),
                         height=220, key="texte_rapide")
    if texte.strip():
        try:
            blocs = texte_en_blocs(texte)
            verifier_longueur(blocs)
            entree = ("Texte collé", "texte", None, blocs)
        except AnalyseRapideErreur as e:
            st.error(str(e))

# ---------------------------------------------------------------------------
if entree:
    nom, source, nb_pages, blocs = entree
    duree = estimer_duree(blocs)
    nb_car = sum(len(b.texte) for b in blocs)
    with carte("entree"):
        st.markdown(f"**{nom}** · {nb_pages or '—'} page(s) · {nb_car:,} caractères".replace(",", " "))
        st.markdown(f"Durée estimée sur ce PC : **environ {max(1, round(duree / 60))} minute(s)**.")
        if source == "image":
            with st.expander("Texte lu par l'OCR (vérifiez-le avant de lancer)", icon=":material/visibility:"):
                st.text("\n\n".join(b.texte for b in blocs))
        occupee = bool(analyses_en_cours())
        if occupee:      # le LLM local ne traite bien qu'une analyse à la fois
            st.info("Une analyse rapide est déjà en cours : attendez qu'elle se termine pour en lancer une autre.",
                    icon=":material/hourglass_top:")
        elif worker_actif():
            st.caption(":material/info: Un rapport complet est en cours de traitement : le LLM est partagé, "
                       "l'analyse sera plus lente.")
        if st.button("Lancer l'analyse", type="primary", icon=":material/play_arrow:", disabled=occupee):
            st.session_state["analyse_rapide"] = lancer(titre.strip() or nom, titre.strip() or nom, source,
                                                        nb_pages, blocs)
            st.rerun()

# ---------------------------------------------------------------------------
with connexion() as con:
    historique = pd.read_sql("SELECT id, date, nom, source, nb_passages, nb_toxiques, score, verdict, duree_s, "
                             "statut FROM analyses_rapides ORDER BY id DESC", con)


def ecoule(debut: str) -> str:
    secondes = int((datetime.now() - datetime.fromisoformat(debut)).total_seconds())
    return f"{secondes // 60} min {secondes % 60:02d} s"


@st.fragment(run_every=3)
def avancement(id_analyse: int) -> None:
    """Chargement et progression d'une analyse en arrière-plan ; la page se met à jour à la fin."""
    analyses_en_cours()                     # détecte un processus disparu (analyse interrompue)
    with connexion() as con:
        ligne = con.execute("SELECT nom, date, statut, etape, progression FROM analyses_rapides WHERE id = ?",
                            (id_analyse,)).fetchone()
    if ligne["statut"] != "en_cours":
        st.rerun(scope="app")
    with carte("avancement"):
        chargement(f"Analyse en cours — {ligne['nom']}")
        st.progress(float(ligne["progression"] or 0), text=ligne["etape"] or "Démarrage…")
        st.caption(f"Temps écoulé : {ecoule(ligne['date'])}. Vous pouvez changer de page ou fermer l'onglet : "
                   f"l'analyse continue et le suivi reste visible dans la barre latérale.")


def afficher(id_analyse: int) -> None:
    with connexion() as con:
        ligne = con.execute("SELECT * FROM analyses_rapides WHERE id = ?", (id_analyse,)).fetchone()
    if ligne is None:
        return
    if ligne["statut"] == "en_cours":
        avancement(id_analyse)
        return
    if ligne["statut"] == "erreur":
        st.error(f"{ligne['nom']} — {ligne['message'] or 'L’analyse a échoué.'}", icon=":material/error:")
        if st.button("Relancer l'analyse", icon=":material/refresh:", disabled=bool(analyses_en_cours())):
            if not relancer(id_analyse):
                st.warning("Le texte de cette analyse n'est plus disponible : déposez-le à nouveau.")
            else:
                st.rerun()
        return
    r = json.loads(ligne["resultat"])
    st.subheader(f"Résultat — {ligne['nom']}")
    st.markdown(f"### {badge_risque(r['niveau'])}")
    st.markdown(phrase_verdict(r["verdict"], SEUIL_TOXIQUE))
    c = st.columns(3)
    c[0].metric("Score", nombre_fr(r["score"], 2), help="Gravité moyenne sur TOUS les passages de l'extrait "
                                                         "(un extrait non retrouvé compte pour moitié).")
    c[1].metric("Passages toxiques", f"{r['nb_toxiques']} / {r['nb_passages']}")
    c[2].metric("Contestés par les règles", r["nb_contestes"],
                help="Jugés toxiques par le LLM mais écartés par les règles de contre-vérification.")
    st.caption(f"Langue détectée : {r['langue']} · analyse en {r['duree_s'] / 60:.0f} min")
    if r["repartition"]:
        st.markdown("**Catégories :** " + ", ".join(f"{libelle_categorie(k)} ({v})"
                                                    for k, v in sorted(r["repartition"].items(), key=lambda x: -x[1])))

    ordre = {"elevee": 0, "moyenne": 1, "faible": 2}
    passages = sorted(r["passages"], key=lambda p: (not (p["toxique"] and not p["contestation"]),
                                                    ordre.get(p["gravite"], 3)))
    for i, p in enumerate(passages, start=1):
        if p["toxique"] and not p["contestation"]:
            titre_p = libelle_categorie(p["categorie"])
            icone = {"elevee": ":material/priority_high:", "moyenne": ":material/warning:"}.get(
                p["gravite"], ":material/info:")
        elif p["contestation"]:
            titre_p, icone = f"{libelle_categorie(p['categorie'])} — contesté par les règles", ":material/balance:"
        else:
            titre_p, icone = "Non toxique", ":material/check_circle:"
        page = f" (p. {p['page']})" if p.get("page") else ""
        apercu = (p.get("extrait") or p["texte"])[:80].strip()
        with st.expander(f"Passage {i}{page} · {titre_p} — « {apercu}… »", icon=icone):
            if p["toxique"] and not p["contestation"]:
                st.markdown(badge_gravite(p["gravite"]))
            if p["toxique"] and p.get("extrait"):
                st.markdown(f"> {p['extrait']}")
            st.markdown(f"**Justification :** {p['justification']}")
            if p["contestation"]:
                st.info(f"Contesté : {p['contestation']}.", icon=":material/balance:")
            st.markdown(f"<div style='font-size:0.9em;line-height:1.5'>{surligner(p['texte'], p.get('extrait'))}</div>",
                        unsafe_allow_html=True)


if not st.session_state.get("analyse_rapide"):    # analyse lancée puis page quittée : on la retrouve
    en_cours = analyses_en_cours()
    if en_cours:
        st.session_state["analyse_rapide"] = en_cours[0]["id"]

if st.session_state.get("analyse_rapide"):
    st.divider()
    afficher(st.session_state["analyse_rapide"])

if not historique.empty:
    st.divider()
    st.subheader("Historique des analyses rapides")
    def libelle(i: int) -> str:
        h = historique[historique.id == i].iloc[0]
        etat = (f"{h.verdict.replace('_', ' ')} ({h.score:.2f})" if h.statut == "termine"
                else "en cours" if h.statut == "en_cours" else "échec")
        return f"n° {i} · {h.nom} · {h.date[:16].replace('T', ' ')} · {etat}"

    choix = st.selectbox("Revoir une analyse", historique.id.tolist(), index=None, placeholder="Choisir…",
                         format_func=libelle)
    if choix and choix != st.session_state.get("analyse_rapide"):
        st.session_state["analyse_rapide"] = choix
        st.rerun()
