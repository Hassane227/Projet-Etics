"""Page « Tableau de bord » : exploration et comparaison du corpus (volet « Explorations, analyses, BI »).

Lecture seule : tout est calculé à partir de la base (dataset, extractions, verdicts, analyses).
"""
import altair as alt
import pandas as pd
import streamlit as st

from champs import ORDRE_COLONNES
from config import POIDS_DONNEES, POIDS_TEXTUEL, SEUIL_TOXIQUE
from interface.donnees import (LIBELLES_STATUT, documents, etat_vide, libelle_categorie, libelle_champ, lire,
                               nombre_fr, verdicts)
from taxonomie import CATEGORIES

st.title("Tableau de bord")
st.caption("Vue d'ensemble du corpus : indicateurs comparés, qualité des données extraites et toxicité. "
           "Les valeurs proviennent du dataset vérifié ; une valeur corrigée ou calculée est signalée.")

docs = documents()
if docs.empty:
    etat_vide("Aucun rapport dans la base pour l'instant.", "interface/ajout.py", "Ajouter un rapport",
              ":material/upload_file:")
    st.stop()

# --- Couleurs (palette de référence du guide de visualisation, pas de couleur générée) -------------
SOMBRE = st.context.theme.type == "dark"
ENCRE, ENCRE_2, FOND = (("#ffffff", "#c3c2b7", "#1a1a19") if SOMBRE else ("#0b0b0b", "#52514e", "#fcfcfb"))
SERIES = (["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9"] if SOMBRE
          else ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7"])
# Statuts : couleurs fixes, toujours accompagnées d'un libellé dans la cellule
STATUTS = {  # statut affiché : (couleur, couleur du texte, libellé court)
    "Vérifiée": ("#0ca30c", "#ffffff", "OK"),
    "Corrigée": ("#fab219", "#0b0b0b", "corr."),
    "Rejetée": ("#d03b3b", "#ffffff", "rejet"),
    "Absente": ("#3a3a38" if SOMBRE else "#d9d8d3", ENCRE, "—"),
}
REGROUPEMENT = {"verifie": "Vérifiée", "approche": "Vérifiée", "corrige": "Corrigée",
                "non_verifie": "Rejetée", "invalide": "Rejetée", "absent": "Absente"}
COULEURS_CATEGORIES = dict(zip(CATEGORIES, SERIES))   # une couleur par catégorie, ordre fixe de la taxonomie


def axe(**options):
    return alt.Axis(labelColor=ENCRE_2, titleColor=ENCRE_2, domainColor=ENCRE_2, tickColor=ENCRE_2,
                    gridColor="#3a3a38" if SOMBRE else "#e9e8e4", **options)


# --- Filtre (une seule rangée, au-dessus des graphiques) -----------------------------------------------
noms = {int(d.doc_id): f"{d.entreprise} {d.annee or ''}".strip() for d in docs.itertuples()}
choix = st.multiselect("Rapports affichés", list(noms), default=list(noms), format_func=noms.get,
                       placeholder="Choisir des rapports")
if not choix:
    st.info("Sélectionnez au moins un rapport.", icon=":material/filter_alt:")
    st.stop()
filtre = f"({','.join(str(i) for i in choix)})"

ds = lire(f"SELECT * FROM dataset_rse WHERE doc_id IN {filtre}")
ext = lire(f"SELECT doc_id, champ, statut FROM extractions WHERE doc_id IN {filtre}")
v = verdicts()
v = v[v.doc_id.isin(choix)] if not v.empty else v
an = lire(f"SELECT doc_id, gravite FROM anomalies WHERE doc_id IN {filtre}")
tox = lire(f"""SELECT doc_id, categorie FROM analyses_toxicite
               WHERE doc_id IN {filtre} AND origine = 'selection' AND toxique = 1 AND contestation IS NULL""")

# --- Chiffres clés -------------------------------------------------------------------------------------
fiables = ext.statut.isin(["verifie", "approche", "corrige"]).sum() if not ext.empty else 0
c = st.columns(4)
c[0].metric("Rapports", len(choix))
c[1].metric("Valeurs fiables", f"{fiables} / {len(ext)}" if len(ext) else "—",
            help="Valeurs vérifiées, approchées ou corrigées, sur l'ensemble des champs extraits.")
c[2].metric("Anomalies du rapport", int(an.gravite.isin(["grave", "attention"]).sum()) if not an.empty else 0,
            help="Défauts de transparence dans les chiffres publiés (comptent dans le score de toxicité).")
c[3].metric("Rapports jugés toxiques", f"{int((v.verdict == 'toxique').sum())} / {len(v)}" if not v.empty else "—")

onglets = st.tabs([":material/eco: Indicateurs", ":material/fact_check: Qualité des données",
                   ":material/gpp_maybe: Toxicité"])


# ======================================================================================================
# 1. Indicateurs comparés
# ======================================================================================================
def nombre(ligne, champ):
    try:
        x = float(ligne[champ])
    except (TypeError, ValueError, KeyError):
        return None
    return None if pd.isna(x) else x       # une case vide du dataset (NaN) n'est pas un nombre


with onglets[0]:
    if ds.empty:
        st.info("Aucune donnée extraite pour ces rapports.", icon=":material/info:")
    else:
        lignes, notes = [], []
        for _, r in ds.iterrows():
            nom = noms.get(int(r.doc_id), r.company_name)
            ca, eff = nombre(r, "turnover"), nombre(r, "number_of_employees")
            s1, s2, s3 = (nombre(r, c) for c in ("scope_1_emissions", "scope_2_emissions", "scope_3_emissions"))
            total, origine = nombre(r, "total_emissions_tCO2e"), "publié"
            if total is None and None not in (s1, s2, s3):
                total, origine = s1 + s2 + s3, "calculé (scopes 1+2+3)"
            elif total is None:
                origine = "non disponible"
            lignes.append({
                "Rapport": nom,
                "Chiffre d'affaires (M€)": ca, "Effectif": eff,
                "Émissions totales (tCO2e)": total, "Origine du total": origine,
                "Intensité (tCO2e / M€)": total / ca if total and ca else None,
                "Intensité (tCO2e / salarié)": total / eff if total and eff else None,
                "Part du scope 3": s3 / total if s3 and total else None,
                "Neutralité visée": r.get("carbon_neutrality_target_year"),
            })
        indic = pd.DataFrame(lignes)
        numeriques = [c for c in indic.columns if c not in ("Rapport", "Origine du total", "Neutralité visée")]
        indic[numeriques] = indic[numeriques].apply(pd.to_numeric, errors="coerce")   # valeur absente : case vide
        st.dataframe(indic, hide_index=True, width="stretch", column_config={
            "Chiffre d'affaires (M€)": st.column_config.NumberColumn(format="%,.0f"),
            "Effectif": st.column_config.NumberColumn(format="%,.0f"),
            "Émissions totales (tCO2e)": st.column_config.NumberColumn(format="%,.0f"),
            "Intensité (tCO2e / M€)": st.column_config.NumberColumn(format="%,.0f",
                help="Émissions totales rapportées au chiffre d'affaires : compare des entreprises de tailles différentes."),
            "Intensité (tCO2e / salarié)": st.column_config.NumberColumn(format="%,.0f"),
            "Part du scope 3": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent",
                help="Émissions indirectes de la chaîne de valeur, en part du total."),
        })
        manquants = indic[indic["Origine du total"] == "non disponible"]["Rapport"].tolist()
        if manquants:
            st.caption(f":material/info: Émissions totales indisponibles pour {', '.join(manquants)} : valeur "
                       "rejetée par les contrôles (voir l'onglet Qualité des données). Intensités non calculées.")

        # noms de champs simples pour Vega (une apostrophe dans un nom de champ casse le rendu)
        graph = (indic.dropna(subset=["Intensité (tCO2e / M€)"])
                 .rename(columns={"Intensité (tCO2e / M€)": "intensite", "Émissions totales (tCO2e)": "emissions",
                                  "Chiffre d'affaires (M€)": "ca", "Origine du total": "origine"}))
        if len(graph):
            st.markdown("**Intensité carbone** — tonnes de CO2e émises par million d'euros de chiffre d'affaires")
            base = alt.Chart(graph[["Rapport", "intensite", "emissions", "ca", "origine"]]).encode(
                y=alt.Y("Rapport:N", title=None, sort="-x", axis=axe(domain=False, ticks=False, labelLimit=220)),
                x=alt.X("intensite:Q", title=None, axis=None),
                tooltip=["Rapport", alt.Tooltip("intensite:Q", title="tCO2e par M€", format=",.0f"),
                         alt.Tooltip("emissions:Q", title="Émissions totales (tCO2e)", format=",.0f"),
                         alt.Tooltip("ca:Q", title="Chiffre d’affaires (M€)", format=",.0f"),
                         alt.Tooltip("origine:N", title="Origine du total")])
            barres = base.mark_bar(size=22, color=SERIES[0], cornerRadiusTopRight=4, cornerRadiusBottomRight=4)
            valeurs = base.mark_text(align="left", dx=6, color=ENCRE_2).encode(
                text=alt.Text("intensite:Q", format=",.0f"))
            st.altair_chart((barres + valeurs).properties(height=48 * len(graph) + 10)
                            .configure_view(stroke=None), width="stretch")


# ======================================================================================================
# 2. Qualité des données
# ======================================================================================================
with onglets[1]:
    if ext.empty:
        st.info("Aucune extraction pour ces rapports.", icon=":material/info:")
    else:
        q = ext.assign(Rapport=ext.doc_id.map(noms), Donnée=ext.champ.map(libelle_champ),
                       Statut=ext.statut.map(REGROUPEMENT).fillna("Absente"),
                       Détail=ext.statut.map(LIBELLES_STATUT))
        q["Court"] = q.Statut.map(lambda s: STATUTS[s][2])

        # Complétude par rapport
        comp = (q.assign(fiable=q.Statut.isin(["Vérifiée", "Corrigée"]))
                .groupby("Rapport").agg(fiables=("fiable", "sum"), total=("fiable", "size")).reset_index())
        comp["Complétude"] = comp.fiables / comp.total
        cols = st.columns(len(comp))
        for col, r in zip(cols, comp.itertuples()):
            col.metric(f"Complétude — {r.Rapport}", f"{r.Complétude:.0%}",
                       help=f"{r.fiables} valeurs fiables (vérifiées ou corrigées) sur {r.total} champs.")
            col.progress(float(r.Complétude))

        st.markdown("**Statut de chaque donnée** — le libellé de la cellule reprend le statut")
        ordre_champs = [libelle_champ(c) for c in ORDRE_COLONNES if c in set(q.champ)]   # ordre du cahier des charges
        couleurs = alt.Scale(domain=list(STATUTS), range=[s[0] for s in STATUTS.values()])
        base = alt.Chart(q).encode(
            x=alt.X("Rapport:N", title=None, axis=axe(orient="top", labelAngle=0, domain=False, ticks=False)),
            y=alt.Y("Donnée:N", title=None, sort=ordre_champs, axis=axe(domain=False, ticks=False, labelLimit=240)),
            tooltip=["Rapport", "Donnée", alt.Tooltip("Détail:N", title="Statut")])
        cases = base.mark_rect(stroke=FOND, strokeWidth=2, cornerRadius=3).encode(
            color=alt.Color("Statut:N", scale=couleurs, legend=alt.Legend(orient="bottom", title=None,
                                                                         labelColor=ENCRE_2)))
        texte = base.mark_text(fontSize=11).encode(
            text="Court:N",
            color=alt.Color("Statut:N", scale=alt.Scale(domain=list(STATUTS), range=[s[1] for s in STATUTS.values()]),
                            legend=None))
        st.altair_chart((cases + texte).resolve_scale(color="independent")   # texte lisible sur la case
                        .properties(height=26 * len(ordre_champs) + 30)
                        .configure_view(stroke=None), width="stretch")
        st.caption("OK : citation retrouvée dans le rapport · corr. : valeur corrigée par un contrôle (unité, devise, "
                   "colonne) · rejet : citation introuvable ou valeur lue sur une autre ligne · — : non publiée ou "
                   "non trouvée. Détail dans la page Qualité des données.")
        with st.expander("Voir les données du graphique", icon=":material/table:"):
            st.dataframe(q.pivot_table(index="Donnée", columns="Rapport", values="Détail", aggfunc="first"),
                         width="stretch")


# ======================================================================================================
# 3. Toxicité comparée
# ======================================================================================================
with onglets[2]:
    if v.empty:
        st.info("Aucun verdict pour ces rapports.", icon=":material/info:")
    else:
        st.markdown(f"**Composition du score et seuil de toxicité ({nombre_fr(SEUIL_TOXIQUE, 2)})**")
        comp_score = pd.concat([
            pd.DataFrame({"Rapport": v.doc_id.map(noms), "Composante": "Discours (passages)",
                          "Contribution": POIDS_TEXTUEL * v.score_textuel, "Score brut": v.score_textuel, "ordre": 0}),
            pd.DataFrame({"Rapport": v.doc_id.map(noms), "Composante": "Transparence des données",
                          "Contribution": POIDS_DONNEES * v.score_donnees, "Score brut": v.score_donnees, "ordre": 1}),
        ])
        barres = alt.Chart(comp_score).mark_bar(size=22, stroke=FOND, strokeWidth=2).encode(
            y=alt.Y("Rapport:N", title=None, axis=axe(domain=False, ticks=False, labelLimit=220)),
            x=alt.X("Contribution:Q", stack="zero", title=None, scale=alt.Scale(domain=[0, 1]),
                    axis=axe(values=[0, 0.25, 0.5, 0.75, 1], format=".2f", grid=False)),
            color=alt.Color("Composante:N", scale=alt.Scale(domain=["Discours (passages)", "Transparence des données"],
                                                            range=SERIES[:2]),
                            legend=alt.Legend(orient="top", title=None, labelColor=ENCRE_2)),
            order=alt.Order("ordre:Q"),
            tooltip=["Rapport", "Composante", alt.Tooltip("Score brut:Q", format=".2f"),
                     alt.Tooltip("Contribution:Q", format=".2f")])
        seuil = alt.Chart(pd.DataFrame({"x": [SEUIL_TOXIQUE]})).mark_rule(
            color=ENCRE_2, strokeDash=[4, 3], strokeWidth=2).encode(
            x="x:Q", tooltip=[alt.Tooltip("x:Q", title="Seuil de toxicité", format=".2f")])
        st.altair_chart((barres + seuil).properties(height=56 * len(v) + 30).configure_view(stroke=None),
                        width="stretch", height=56 * len(v) + 90)

        if not tox.empty:
            st.markdown("**Répartition des passages toxiques par catégorie** (après contre-vérification par les règles)")
            rep = (tox.assign(Rapport=tox.doc_id.map(noms), Catégorie=tox.categorie.map(libelle_categorie))
                   .groupby(["Rapport", "categorie", "Catégorie"]).size().reset_index(name="Passages"))
            rep["Part"] = rep.Passages / rep.groupby("Rapport").Passages.transform("sum")
            rep["ordre"] = rep.categorie.map({c: i for i, c in enumerate(CATEGORIES)})
            # positions calculées ici (ordre fixe de la taxonomie) plutôt que par l'empilement de Vega
            rep = rep.sort_values(["Rapport", "ordre"])
            rep["fin"] = rep.groupby("Rapport").Part.cumsum()
            rep["debut"] = rep.fin - rep.Part
            rep["milieu"] = rep.debut + rep.Part / 2
            presentes = [c for c in CATEGORIES if c in set(rep.categorie)]
            axe_y = alt.Y("Rapport:N", title=None, axis=axe(domain=False, ticks=False, labelLimit=220))
            segments = alt.Chart(rep).mark_bar(size=24, stroke=FOND, strokeWidth=2).encode(
                y=axe_y,
                x=alt.X("debut:Q", title=None, scale=alt.Scale(domain=[0, 1]),
                        axis=axe(format="%", grid=False, values=[0, 0.25, 0.5, 0.75, 1])),
                x2="fin:Q",
                color=alt.Color("Catégorie:N",
                                scale=alt.Scale(domain=[libelle_categorie(c) for c in presentes],
                                                range=[COULEURS_CATEGORIES[c] for c in presentes]),
                                legend=alt.Legend(orient="bottom", title=None, columns=3, labelColor=ENCRE_2,
                                                  labelLimit=260)),
                tooltip=["Rapport", "Catégorie", "Passages", alt.Tooltip("Part:Q", format=".0%")])
            # étiquettes directes seulement sur les segments assez larges (≥ 12 %), données séparées
            etiquettes = alt.Chart(rep[rep.Part >= 0.12]).mark_text(color="#ffffff", fontSize=12).encode(
                y=axe_y, x="milieu:Q", text="Passages:Q")
            st.altair_chart((segments + etiquettes).properties(height=56 * rep.Rapport.nunique() + 20)
                            .configure_view(stroke=None), width="stretch",
                            height=56 * rep.Rapport.nunique() + 110)
            with st.expander("Voir les données du graphique", icon=":material/table:"):
                st.dataframe(rep.pivot_table(index="Catégorie", columns="Rapport", values="Passages", fill_value=0),
                             width="stretch")
        st.caption("Rappel : le LLM local surestime la toxicité ; ces répartitions décrivent ce que le système "
                   "signale, à confirmer par l'évaluation (page Annotation & évaluation).")
