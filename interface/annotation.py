"""Page « Annotation & évaluation » : constituer la vérité de référence et mesurer le système (étape 5).

L'annotation se fait EN AVEUGLE : ni la réponse du LLM ni le groupe (suspect / témoin) ne sont affichés,
pour que le jugement humain ne soit pas influencé.
"""
import html
from datetime import datetime

import pandas as pd
import streamlit as st

from db import connexion
from etape5_evaluation import CHEMIN_VERITE, evaluer, exactitude, metriques_extraction, metriques_toxicite
from interface.style import carte
from taxonomie import AUCUNE, CATEGORIES, NOMS_CATEGORIES

st.title("Annotation & évaluation")
st.caption("Étape 5 : vous jugez vous-même chaque passage, sans voir la réponse du système. Ces annotations "
           "servent de vérité de référence pour mesurer la précision, le rappel et le F1 des méthodes.")


def charger_echantillon() -> pd.DataFrame:
    with connexion() as con:
        return pd.read_sql("""SELECT e.passage_id, e.ordre, p.page, p.section, p.texte, d.entreprise, d.annee,
                                     n.toxique, n.categorie, n.commentaire, n.annotateur
                              FROM echantillon_evaluation e
                              JOIN passages p ON p.passage_id = e.passage_id
                              JOIN documents d ON d.doc_id = e.doc_id
                              LEFT JOIN annotations n ON n.passage_id = e.passage_id
                              ORDER BY e.ordre""", con)


ech = charger_echantillon()
if ech.empty:
    st.info("Aucun échantillon à annoter. Il se prépare avec la commande `python etape5_evaluation.py preparer`.",
            icon=":material/info:")
    st.stop()

annotes = int(ech.toxique.notna().sum())
st.progress(annotes / len(ech), text=f"{annotes} / {len(ech)} passages annotés")

onglet_annoter, onglet_resultats, onglet_fichiers = st.tabs(
    [":material/edit_note: Annoter", ":material/analytics: Résultats", ":material/swap_vert: Import / export"])

# ---------------------------------------------------------------------------
with onglet_annoter:
    with st.expander("Guide d'annotation", icon=":material/menu_book:"):
        st.markdown("Un passage est **toxique** s'il contient une formulation qui trompe, embellit, dissimule ou "
                    "minimise, au détriment de la transparence et de la bonne foi envers les lecteurs. "
                    "Un engagement chiffré, daté et assorti de résultats mesurés n'est **pas** toxique. "
                    "Un passage factuel, méthodologique ou réglementaire relève de « aucune ».")
        for nom, d in CATEGORIES.items():
            st.markdown(f"**{d['libelle']}** ({d['dimension']}) — {d['definition']}  \n_Exemple : {d['exemple']}_")

    if "position" not in st.session_state:
        restants = ech.index[ech.toxique.isna()]
        st.session_state.position = int(restants[0]) if len(restants) else 0
    pos = min(st.session_state.position, len(ech) - 1)

    c1, c2, c3 = st.columns([1, 1, 2])
    if c1.button("Précédent", disabled=pos == 0, width="stretch", icon=":material/arrow_back:"):
        st.session_state.position = pos - 1
        st.rerun()
    if c2.button("Suivant", disabled=pos >= len(ech) - 1, width="stretch", icon=":material/arrow_forward:"):
        st.session_state.position = pos + 1
        st.rerun()
    if c3.button("Prochain passage non annoté", width="stretch", icon=":material/skip_next:"):
        restants = ech.index[ech.toxique.isna()]
        if len(restants):
            st.session_state.position = int(restants[0])
            st.rerun()
        else:
            st.success("Tous les passages sont annotés.", icon=":material/task_alt:")

    p = ech.iloc[pos]
    deja = pd.notna(p.toxique)
    st.markdown(f"#### Passage {pos + 1} / {len(ech)} "
                f"{':green-badge[:material/check: Annoté]' if deja else ':gray-badge[À annoter]'}")
    st.caption(f"{p.entreprise} {p.annee} · page {p.page} · {p.section or 'section inconnue'}")
    with carte("passage"):
        st.markdown(f"<div style='line-height:1.6'>{html.escape(p.texte)}</div>", unsafe_allow_html=True)

    with st.form(f"annotation_{p.passage_id}"):
        toxique = st.radio("Ce passage est-il éthiquement toxique ?", ["Non", "Oui"], horizontal=True,
                           index=int(p.toxique) if deja else None)
        options = list(CATEGORIES) + [AUCUNE]
        categorie = st.selectbox(
            "Catégorie principale (si toxique)", options,
            index=options.index(p.categorie) if deja and p.categorie in options else len(options) - 1,
            format_func=lambda c: CATEGORIES[c]["libelle"] if c in CATEGORIES else "Aucune")
        commentaire = st.text_input("Commentaire (facultatif)", value=p.commentaire if deja and p.commentaire else "")
        annotateur = st.text_input("Annotateur", value=st.session_state.get("annotateur", ""),
                                   help="Votre nom ou vos initiales (utile si plusieurs personnes annotent).")
        if st.form_submit_button("Enregistrer et passer au suivant", type="primary"):
            if toxique is None:
                st.error("Indiquez si le passage est toxique (Oui ou Non).", icon=":material/error:")
            elif toxique == "Oui" and categorie == AUCUNE:
                st.error("Choisissez une catégorie pour un passage toxique.", icon=":material/error:")
            else:
                st.session_state.annotateur = annotateur
                with connexion() as con:
                    con.execute("""INSERT OR REPLACE INTO annotations
                                   (passage_id, toxique, categorie, commentaire, annotateur, date)
                                   VALUES (?,?,?,?,?,?)""",
                                (int(p.passage_id), int(toxique == "Oui"),
                                 categorie if toxique == "Oui" else AUCUNE, commentaire or None,
                                 annotateur or None, datetime.now().isoformat(timespec="seconds")))
                st.session_state.position = min(pos + 1, len(ech) - 1)
                st.rerun()

# ---------------------------------------------------------------------------
with onglet_resultats:
    with connexion() as con:
        tox, accord, infos = metriques_toxicite(con)
        ext = metriques_extraction(con)

    st.subheader("Extraction structurée")
    if ext.empty:
        st.info("Fichier de vérité absent : il se crée avec `python etape5_evaluation.py preparer`.",
                icon=":material/info:")
    else:
        evalues = ext[ext.resultat != "non_evalue"]
        final, brut = exactitude(ext.resultat), exactitude(ext.resultat_llm_brut)
        c = st.columns(4)
        c[0].metric("Exactitude du système", "—" if final is None else f"{final:.0%}",
                    delta=None if final is None or brut is None else f"{(final - brut) * 100:+.0f} pts vs LLM brut",
                    help="Un résultat partiel compte pour moitié. LLM brut : sans vérification des citations "
                         "ni contrôles de cohérence.")
        c[1].metric("Correctes", int(evalues.resultat.eq("correct").sum()))
        c[2].metric("Partielles", int(evalues.resultat.eq("partiel").sum()))
        c[3].metric("Incorrectes", int(evalues.resultat.eq("incorrect").sum()))
        non_confirmes = int(((ext.valeur_attendue != "") & (ext.confirme_par == "")).sum())
        if non_confirmes:
            st.warning(f"{non_confirmes} valeurs attendues ont été pré-remplies d'après le PDF et ne sont pas encore "
                       f"confirmées : vérifiez-les dans `{CHEMIN_VERITE.name}` (colonne `confirme_par`).")
        st.dataframe(ext[["champ", "valeur_attendue", "valeur_llm_brut", "resultat_llm_brut", "valeur_dataset",
                          "resultat", "source_verification"]],
                     hide_index=True, width="stretch")

    st.subheader("Détection de toxicité")
    if tox.empty:
        st.info("Annotez des passages dans l'onglet « Annoter » pour voir les métriques.", icon=":material/info:")
    else:
        if infos["nb_annotes"] < len(ech):
            st.warning(f"Résultats provisoires : {infos['nb_annotes']} passages annotés sur {len(ech)}.")
        groupe = st.radio("Groupe", ["Tous", "Suspects", "Témoins"], horizontal=True,
                          help="Suspects : passages retenus par le pré-filtre et analysés à l'étape 3. "
                               "Témoins : passages RSE tirés au hasard parmi les autres.")
        st.dataframe(
            tox[tox.groupe == groupe].drop(columns="groupe"), hide_index=True, width="stretch",
            column_config={
                "methode": "Méthode",
                **{c: st.column_config.NumberColumn(c.capitalize(), format="percent")
                   for c in ("precision", "rappel", "f1", "exactitude")},
                "kappa": st.column_config.NumberColumn("Kappa", format="%.2f")})
        st.caption("Précision : part des passages signalés qui sont vraiment toxiques. Rappel : part des passages "
                   "toxiques effectivement signalés. Kappa : accord avec l'annotateur au-delà du hasard "
                   "(< 0,2 faible ; 0,2–0,4 passable ; 0,4–0,6 modéré ; > 0,6 bon). « Pipeline complet » : "
                   "comportement réel du système, qui ne signale jamais un passage écarté par le pré-filtre.")
        if not accord.empty:
            st.markdown(f"**Accord sur la catégorie** (humain et LLM jugent le passage toxique) : "
                        f"{infos['accord_categorie_global']:.0%}")

    if st.button("Générer le rapport d'évaluation (Markdown + JSON)", icon=":material/description:"):
        evaluer()
        st.success("Rapport écrit dans `evaluation/rapport_evaluation.md` et `evaluation/resultats_evaluation.json`.",
                   icon=":material/task_alt:")

# ---------------------------------------------------------------------------
with onglet_fichiers:
    st.markdown("Exportez vos annotations pour les sauvegarder ou les partager ; importez celles d'un "
                "autre annotateur (même format).")
    with connexion() as con:
        export = pd.read_sql("""SELECT n.*, p.page, substr(p.texte, 1, 200) AS debut_passage
                                FROM annotations n JOIN passages p ON p.passage_id = n.passage_id""", con)
    st.download_button("Exporter les annotations (CSV)", icon=":material/download:", data=export.to_csv(index=False, sep=";").encode("utf-8-sig"),
                       file_name="annotations.csv", mime="text/csv", disabled=export.empty)
    fichier = st.file_uploader("Importer des annotations (CSV)", type="csv")
    if fichier is not None and st.button("Importer", icon=":material/upload:"):
        imp = pd.read_csv(fichier, sep=";", encoding="utf-8-sig")
        valides = imp[imp.categorie.isin(NOMS_CATEGORIES) & imp.toxique.isin([0, 1])]
        with connexion() as con:
            con.executemany("""INSERT OR REPLACE INTO annotations
                               (passage_id, toxique, categorie, commentaire, annotateur, date) VALUES (?,?,?,?,?,?)""",
                            [(int(r.passage_id), int(r.toxique), r.categorie,
                              None if pd.isna(r.commentaire) else r.commentaire,
                              None if pd.isna(r.annotateur) else r.annotateur, r.date) for r in valides.itertuples()])
        st.success(f"{len(valides)} annotation(s) importée(s) ({len(imp) - len(valides)} ignorée(s)).",
                   icon=":material/task_alt:")
