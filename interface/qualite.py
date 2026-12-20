"""Page « Qualité des données » : anomalies, statuts d'extraction et performances du LLM."""
import pandas as pd
import streamlit as st

from interface.donnees import (LIBELLES_ANOMALIE, LIBELLES_STATUT, alerte_anomalie, anomalies, journal_llm, lire,
                               libelle_champ, libelle_regle)

st.title("Qualité des données")
st.caption("Contrôles appliqués aux valeurs extraites : citation retrouvée dans le rapport, formats valides, "
           "cohérence des unités et des totaux.")

# --- Anomalies -----------------------------------------------------------------
st.subheader("Anomalies détectées")
an = anomalies()
if an.empty:
    st.success("Aucune anomalie détectée.", icon=":material/verified:")
else:
    an = an.assign(Document=an.entreprise + " " + an.annee.astype("string").fillna(""))
    rapport = an[an.gravite.isin(["grave", "attention"])]
    extraction = an[an.gravite == "info"]

    st.markdown("**:material/description: Défauts du rapport** — comptent dans le score de toxicité "
                "(défaut de transparence)")
    if rapport.empty:
        st.caption("Aucun.")
    for a in rapport.sort_values("gravite", key=lambda s: s.map({"grave": 0, "attention": 1})).itertuples():
        alerte_anomalie(a.gravite, f"{a.Document} · {libelle_regle(a.regle)}", a.detail)

    st.markdown("**:material/build: Corrections de l'extraction** — erreurs du LLM corrigées automatiquement, "
                "sans effet sur le score")
    if extraction.empty:
        st.caption("Aucune.")
    else:
        st.dataframe(
            extraction.assign(Règle=extraction.regle.map(libelle_regle),
                              Données=extraction.champs.map(lambda c: ", ".join(libelle_champ(x.strip())
                                                                                for x in c.split(","))))
            [["Document", "Règle", "Données", "detail"]],
            hide_index=True, width="stretch",
            column_config={"detail": st.column_config.TextColumn("Détail", width="large")})

    with st.expander("Signification des contrôles", icon=":material/help:"):
        st.markdown(f"""
**{LIBELLES_ANOMALIE['grave']} / {LIBELLES_ANOMALIE['attention']}** (défauts du rapport) :
- **{libelle_regle('unite_contradictoire')}** : une même valeur est publiée avec des unités incompatibles ;
  la valeur est corrigée selon l'unité majoritaire.
- **{libelle_regle('somme_scopes')}** : scopes 1 + 2 + 3 éloignés de plus de 5 % du total publié.
- **{libelle_regle('ordre_grandeur_scopes')}** : scope 3 plus de 500 fois supérieur (ou inférieur) aux scopes 1 + 2.
- **{libelle_regle('intensite_salarie')}** : plus de 10 000 tCO2e par salarié.
- **{libelle_regle('donnees_climat_absentes')}** : scopes ou objectif de neutralité introuvables dans le rapport.

**{LIBELLES_ANOMALIE['info']}** (corrections de l'extraction, sans effet sur le score) :
- **{libelle_regle('extraction_colonne_annee')}** : le LLM avait lu la colonne N-1 d'un tableau.
- **{libelle_regle('extraction_devise')}** : montant noté en euros alors que le passage source est en dollars.
- **{libelle_regle('extraction_mauvaise_ligne')}** : valeur lue sur la ligne d'un autre scope ; rejetée.
""")

# --- Statuts des extractions ---------------------------------------------------
st.subheader("Fiabilité des extractions")
statuts = lire("""SELECT d.entreprise, d.annee, e.statut, COUNT(*) AS n
                  FROM extractions e JOIN documents d ON d.doc_id = e.doc_id
                  GROUP BY d.entreprise, d.annee, e.statut""")
if not statuts.empty:   # libellé construit ici : la concaténation SQL diffère entre SQLite et Oracle
    statuts["Rapport"] = [f"{e} {'' if pd.isna(a) else int(a)}".strip()
                          for e, a in zip(statuts.entreprise, statuts.annee)]
if statuts.empty:
    st.info("Aucune extraction.", icon=":material/info:")
else:
    pivot = (statuts.assign(statut=statuts.statut.map(LIBELLES_STATUT))
             .pivot_table(index="Rapport", columns="statut", values="n", fill_value=0))
    st.dataframe(pivot, width="stretch")

# --- Performances du LLM -------------------------------------------------------
st.subheader("Performances du LLM local")
j = journal_llm()
if j.empty:
    st.info("Aucun appel au LLM enregistré.", icon=":material/info:")
else:
    etapes = {"extraction": "Extraction des données", "toxicite": "Analyse de toxicité"}
    perf = (j.groupby("etape")
            .agg(appels=("id", "count"), erreurs=("erreur", lambda s: int(s.notna().sum())),
                 duree_moyenne_s=("duree_s", "mean"), duree_totale_min=("duree_s", lambda s: s.sum() / 60))
            .reset_index())
    perf["etape"] = perf.etape.map(lambda e: etapes.get(e, e))
    st.dataframe(perf, hide_index=True, width="stretch", column_config={
        "etape": "Étape", "appels": "Appels", "erreurs": "Erreurs",
        "duree_moyenne_s": st.column_config.NumberColumn("Durée moyenne (s)", format="%.0f"),
        "duree_totale_min": st.column_config.NumberColumn("Durée totale (min)", format="%.0f")})
    st.caption("Mesuré sur processeur, sans carte graphique. L'analyse de toxicité traite 4 passages par appel.")
    erreurs = j[j.erreur.notna()]
    if not erreurs.empty:
        with st.expander(f"{len(erreurs)} appel(s) en erreur", icon=":material/error:"):
            st.dataframe(erreurs[["date", "etape", "tache", "erreur"]], hide_index=True, width="stretch")
