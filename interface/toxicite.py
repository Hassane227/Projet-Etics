"""Page « Toxicité éthique » : le livrable 2 (verdict par document) et les passages en cause."""
import altair as alt
import pandas as pd
import streamlit as st

from config import POIDS_DONNEES, POIDS_TEXTUEL, SEUIL_TOXIQUE
from interface.donnees import (LIBELLES_GRAVITE, alerte_anomalie, analyses, anomalies,
                               badge_gravite, badge_risque, charger_json, choisir_document, etat_vide,
                               graphique_score, libelle_categorie, libelle_regle, nombre_fr, phrase_verdict,
                               surligner, traduire_regles, verdicts)
from interface.style import carte
from taxonomie import CATEGORIES

st.title("Toxicité éthique")

v_tous = verdicts()
if v_tous.empty:
    etat_vide("Aucun rapport n'a encore reçu de verdict.", "interface/ajout.py", "Ajouter un rapport",
              ":material/upload_file:")
    st.stop()

doc_id = choisir_document("doc_toxicite")
if doc_id is None:
    st.stop()
lignes = v_tous[v_tous.doc_id == doc_id]
if lignes.empty:
    etat_vide("Ce rapport n'a pas encore été analysé (traitement en cours ou en attente).",
              "interface/ajout.py", "Suivre les traitements", ":material/hourglass_top:")
    st.stop()
v = lignes.iloc[0]
an_p = analyses(doc_id)
an = anomalies()
an = an[(an.doc_id == doc_id) & an.gravite.isin(["grave", "attention"])] if not an.empty else an

onglets = ["Synthèse", f"Passages ({len(an_p)})", f"Transparence des données ({len(an)})"]
if len(v_tous) > 1:
    onglets.append("Comparaison")
icones = [":material/summarize:", ":material/format_quote:", ":material/data_check:", ":material/compare:"]
tabs = st.tabs([f"{i} {o}" for i, o in zip(icones, onglets)])

# ---------------------------------------------------------------------------
with tabs[0]:
    st.markdown(f"### {badge_risque(v.niveau)}")
    st.markdown(phrase_verdict(v.verdict, SEUIL_TOXIQUE))

    c = st.columns(3)
    c[0].metric("Score global", nombre_fr(v.score_global, 2),
                help=f"{POIDS_TEXTUEL} × discours + {POIDS_DONNEES} × transparence des données")
    c[1].metric("Discours (passages)", nombre_fr(v.score_textuel, 2),
                help="Gravité moyenne des passages analysés (un extrait non retrouvé compte pour moitié)")
    c[2].metric("Transparence des données", nombre_fr(v.score_donnees, 2),
                help="Anomalies graves ou à surveiller détectées dans les chiffres publiés")
    st.altair_chart(graphique_score(v.score_textuel, v.score_donnees, POIDS_TEXTUEL, POIDS_DONNEES,
                                    SEUIL_TOXIQUE), width="stretch", height=130)   # légende + barre + axe
    st.caption(f"{int(v.nb_toxiques)} passage(s) toxique(s) sur {int(v.nb_analyses)} analysés — les plus suspects "
               f"parmi {nombre_fr(v.nb_passages_rse)} passages RSE.")


    with carte("verdict"):
        st.markdown("**:material/lightbulb: Pourquoi ce verdict ?**")
        for raison in v.raisons.split("\n"):
            st.markdown(f"- {traduire_regles(raison)}")

    repartition = charger_json(v.repartition)
    if repartition:
        st.markdown("**Répartition des passages toxiques par catégorie**")
        df = pd.DataFrame({"Catégorie": [libelle_categorie(k) for k in repartition],
                           "Dimension": [CATEGORIES[k]["dimension"] for k in repartition],
                           "Passages": list(repartition.values())})
        sombre = st.context.theme.type == "dark"
        couleur, texte = ("#3987e5", "#c3c2b7") if sombre else ("#2a78d6", "#52514e")
        base = alt.Chart(df).encode(
            y=alt.Y("Catégorie:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260, labelColor=texte,
                                                                        domain=False, ticks=False)),
            x=alt.X("Passages:Q", title=None, axis=None),
            tooltip=["Catégorie", "Dimension", "Passages"])
        barres = base.mark_bar(size=20, color=couleur, cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
        valeurs = base.mark_text(align="left", dx=6, color=texte).encode(text="Passages:Q")
        st.altair_chart((barres + valeurs).properties(height=42 * len(df)).configure_view(stroke=None),
                        width="stretch")

# ---------------------------------------------------------------------------
with tabs[1]:
    if an_p.empty:
        st.info("Aucun passage analysé.", icon=":material/info:")
    else:
        f1, f2, f3 = st.columns([2, 1.2, 1.4])
        categories = sorted(an_p[an_p.toxique == 1].categorie.unique(), key=libelle_categorie)
        choix_cat = f1.multiselect("Catégories", categories, format_func=libelle_categorie, placeholder="Toutes")
        choix_grav = f2.multiselect("Gravité", list(LIBELLES_GRAVITE), format_func=LIBELLES_GRAVITE.get,
                                    placeholder="Toutes")
        affichage = f3.segmented_control(
            "Afficher", ["Toxiques", "Contestés", "Non toxiques"], default="Toxiques",
            help="Contestés : jugés toxiques par le LLM mais écartés par les règles de contre-vérification.")

        if affichage == "Contestés":
            sel = an_p[an_p.contestation.notna()]
        elif affichage == "Non toxiques":
            sel = an_p[an_p.toxique == 0]
        else:
            sel = an_p[(an_p.toxique == 1) & an_p.contestation.isna()]
        if choix_cat:
            sel = sel[sel.categorie.isin(choix_cat)]
        if choix_grav:
            sel = sel[sel.gravite.isin(choix_grav)]
        ordre_gravite = {"elevee": 0, "moyenne": 1, "faible": 2}
        sel = sel.assign(_o=sel.gravite.map(ordre_gravite).fillna(3)).sort_values(["_o", "page"])
        st.caption(f"{len(sel)} passage(s)")

        icone_gravite = {"elevee": ":material/priority_high:", "moyenne": ":material/warning:",
                         "faible": ":material/info:"}
        for a in sel.itertuples():
            apercu = (a.extrait if isinstance(a.extrait, str) and a.extrait else a.texte)[:90].strip()
            titre = f"p. {a.page} · {libelle_categorie(a.categorie)} — « {apercu}… »"
            conteste = isinstance(a.contestation, str) and bool(a.contestation)   # NaN (valeur vide) est « vrai » en Python
            if conteste:
                icone = ":material/balance:"
            elif a.toxique:
                icone = icone_gravite.get(a.gravite, ":material/info:")
            else:
                icone = ":material/check_circle:"
            with st.expander(titre, icon=icone):
                if a.toxique:
                    st.markdown(badge_gravite(a.gravite))
                if a.toxique and isinstance(a.extrait, str) and a.extrait:
                    st.markdown(f"> {a.extrait}")
                    if not a.extrait_verifie:
                        st.caption(":material/help: Extrait non retrouvé tel quel dans le passage "
                                   "(compte pour moitié dans le score).")
                st.markdown(f"**Justification du LLM :** {a.justification}")
                if conteste:
                    st.info(f"Détection contestée par les règles : {a.contestation}.", icon=":material/balance:")
                indices = charger_json(a.indices)
                if indices:
                    st.caption("Indices lexicaux : " + " · ".join(f"{libelle_categorie(c)} ({', '.join(t)})"
                                                                  for c, t in indices.items()))
                st.markdown(f"<div style='font-size:0.9em;line-height:1.5'>{surligner(a.texte, a.extrait)}</div>",
                            unsafe_allow_html=True)
                st.caption(f"Section : {a.section or '—'}")

# ---------------------------------------------------------------------------
with tabs[2]:
    if an.empty:
        st.success("Aucun défaut de transparence détecté dans les chiffres publiés.", icon=":material/verified:")
    else:
        st.caption("Ces défauts portent sur le rapport lui-même (et non sur l'extraction) : ils comptent dans le score.")
        for a in an.sort_values("gravite", key=lambda s: s.map({"grave": 0, "attention": 1})).itertuples():
            alerte_anomalie(a.gravite, libelle_regle(a.regle), a.detail)

# ---------------------------------------------------------------------------
if len(v_tous) > 1:
    with tabs[3]:
        comp = v_tous.assign(
            Document=v_tous.entreprise + " " + v_tous.annee.astype("string").fillna(""),
            Risque=v_tous.niveau.map({"faible": "Faible", "modere": "Modéré", "eleve": "Élevé"}),
            Verdict=v_tous.verdict.map({"toxique": "Toxique", "non_toxique": "Non toxique"}),
            Passages=v_tous.nb_toxiques.astype(int).astype(str) + " / " + v_tous.nb_analyses.astype(int).astype(str))
        st.dataframe(
            comp[["Document", "Risque", "Verdict", "score_global", "score_textuel", "score_donnees", "Passages"]]
            .sort_values("score_global", ascending=False),
            hide_index=True, width="stretch",
            column_config={
                "score_global": st.column_config.ProgressColumn("Score global", min_value=0, max_value=1,
                                                                format="%.2f"),
                "score_textuel": st.column_config.NumberColumn("Discours", format="%.2f"),
                "score_donnees": st.column_config.NumberColumn("Transparence des données", format="%.2f"),
                "Passages": st.column_config.TextColumn("Passages toxiques / analysés")})
        st.caption("Le score global combine le discours (70 %) et la transparence des données (30 %) : deux "
                   "rapports au discours proche peuvent recevoir des verdicts différents.")
