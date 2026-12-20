"""Habillage visuel repris de SmartContractor : logo rond, barre du haut blanche, cartes blanches ombrées,
menu latéral à élément actif bleuté. Les couleurs de base sont dans .streamlit/config.toml ; ce module ne
complète que ce que le thème Streamlit ne sait pas régler.

Les cartes sont les conteneurs créés avec carte() (clé « carte_… ») : le CSS les cible par leur classe
st-key-carte_…, ce qui laisse intacts les autres blocs (fragments, colonnes).
"""
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).parent / "assets"
ICONE = str(ASSETS / "icone.png")

# Valeurs de SmartContractor (index.css) : clair / sombre
PALETTES = {
    "light": {"surface": "#FFFFFF", "bordure": "#E0E1E6", "survol": "#EFF0F3", "attenue": "#80828D",
              "actif": "rgba(54, 87, 195, 0.10)", "primaire": "#3657C3",
              "ombre": "0 1px 3px rgba(16, 24, 40, 0.06), 0 1px 2px rgba(16, 24, 40, 0.04)"},
    "dark": {"surface": "#16181B", "bordure": "#25282D", "survol": "#1E2024", "attenue": "#7C7E81",
             "actif": "rgba(107, 138, 230, 0.16)", "primaire": "#87A5EF", "ombre": "none"},
}


def carte(cle: str, **options):
    """Conteneur affiché comme une carte SmartContractor (fond blanc, bordure, ombre légère, coins arrondis)."""
    return st.container(border=True, key=f"carte_{cle}", **options)


def appliquer_style() -> None:
    p = PALETTES["dark" if st.context.theme.type == "dark" else "light"]
    st.logo(str(ASSETS / "logo.svg"), icon_image=str(ASSETS / "icone.svg"), size="large")
    st.html(f"""<style>
/* Barre du haut blanche avec une bordure, comme la navbar de SmartContractor */
[data-testid="stHeader"] {{ background: {p['surface']}; border-bottom: 1px solid {p['bordure']}; }}

/* Cartes : fond blanc, bordure fine, ombre légère, coins arrondis (Card shadcn : rounded-xl, shadow) */
[class*="st-key-carte_"] {{ background: {p['surface']}; border-color: {p['bordure']} !important;
  border-radius: 0.75rem !important; box-shadow: {p['ombre']}; }}

/* Indicateurs chiffrés présentés en cartes de statistiques */
[data-testid="stMetric"] {{ background: {p['surface']}; border: 1px solid {p['bordure']};
  border-radius: 0.75rem; padding: 0.9rem 1.1rem; box-shadow: {p['ombre']}; }}
[data-testid="stMetricLabel"] {{ color: {p['attenue']}; }}

/* Panneaux dépliables et onglets sur fond blanc */
[data-testid="stExpander"] details {{ background: {p['surface']}; border-color: {p['bordure']};
  border-radius: 0.75rem; }}
[data-testid="stForm"] {{ background: {p['surface']}; border-color: {p['bordure']}; border-radius: 0.75rem;
  box-shadow: {p['ombre']}; }}

/* Menu latéral : élément actif bleuté, survol gris clair (side-items.tsx) */
[data-testid="stSidebarNavLink"] {{ border-radius: 0.5rem; padding-top: 0.45rem; padding-bottom: 0.45rem; }}
[data-testid="stSidebarNavLink"]:hover {{ background: {p['survol']}; }}
[data-testid="stSidebarNavLink"][aria-current="page"] {{ background: {p['actif']}; }}
[data-testid="stSidebarNavLink"][aria-current="page"] span {{ color: {p['primaire']} !important;
  font-weight: 600; }}
[data-testid="stNavSectionHeader"] {{ color: {p['attenue']}; font-size: 0.72rem; letter-spacing: 0.06em;
  text-transform: uppercase; }}

/* Titre de page compact suivi d'une description discrète (composant Title) */
[data-testid="stMainBlockContainer"] h1 {{ letter-spacing: -0.01em; }}
</style>""")
