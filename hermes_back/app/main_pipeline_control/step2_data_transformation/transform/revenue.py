"""Transformations du domaine « revenus ». Module PUR.

Ces fonctions sont l'exemple de référence du contrat du registre. Une version
publiée ne se modifie jamais : une correction crée la suivante.
"""
import pandas as pd
from app import config_control as cc
from app.main_pipeline_control.step2_data_transformation.transform.registry import register
RATES_TO_EUR = {"EUR": 1.0, "USD": 0.92, "GBP": 1.17, "CHF": 1.05}
@register("revenue.normalize", version="v1")
def normalize(sources: dict[str, pd.DataFrame], *, currency: str = "EUR") -> pd.DataFrame:
    """Ramène les montants à une devise unique et normalise les libellés de filiale.

    Le taux est figé dans le module et non lu sur un service de change : une
    conversion qui change entre deux exécutions rendrait deux runs sur le même
    fichier incomparables, et le module cesserait d'être pur.
    """
    df = sources[cc.DEFAULT_SOURCE].copy()
    if currency not in RATES_TO_EUR:
        raise ValueError(f"devise inconnue : {currency!r}. Connues : {sorted(RATES_TO_EUR)}")
    if "devise" in df.columns and "montant" in df.columns:
        rate = df["devise"].map(RATES_TO_EUR)
        unknown = df.loc[rate.isna(), "devise"].dropna().unique().tolist()
        if unknown:
            raise ValueError(f"devises inconnues dans la source : {unknown}")
        df["montant"] = (df["montant"] * rate) / RATES_TO_EUR[currency]
        df["devise"] = currency
    if "filiale" in df.columns:
        df["filiale"] = df["filiale"].astype("string").str.strip().str.upper()
    if df.empty:
        raise ValueError(
            "revenue.normalize a produit 0 ligne : la source d'entrée était vide. "
            "Un résultat vide produirait un contrôle « tout ok » silencieux."
        )
    return df
@register("passthrough.copy", version="v1")
def copy_unique_source(sources: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Recopie l'unique source. Sert les contrôles sans transformation réelle,
    tout en gardant la chaîne d'artefacts sans trou."""
    if len(sources) != 1:
        raise ValueError(
            f"passthrough.copy attend exactement une source, {len(sources)} déclarées : "
            f"{sorted(sources)}. Avec plusieurs sources, il faut une règle de jointure."
        )
    return next(iter(sources.values())).copy()
