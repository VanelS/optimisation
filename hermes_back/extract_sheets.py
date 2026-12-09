"""Extrait les 7 feuilles utiles du .xlsb vers un .xlsx allege."""
import os
import pandas as pd
source = "C:/Users/BAN00NC/.gemini/tmp/hermes/OD_CRS_sample.xlsb"
dest = "C:/Users/BAN00NC/.gemini/tmp/hermes/OD_CRS_30092025_Base_HO_light.xlsx"
sheets = ["Detail", "Detail_Q1", "STATS", "KURE", "KURE_Q1", "Param", "new rules"]
with pd.ExcelWriter(dest, engine="openpyxl") as writer:
    for s in sheets:
        try:
            df = pd.read_excel(source, sheet_name=s, engine="pyxlsb")
            df.to_excel(writer, sheet_name=s, index=False)
            print("  OK: {} ({} rows, {} cols)".format(s, len(df), len(df.columns)))
        except Exception as e:
            print("  SKIP: {} ({})".format(s, e))
orig_size = os.path.getsize(source) / 1024 / 1024
light_size = os.path.getsize(dest) / 1024 / 1024
nl = chr(10)
print("{}Original: {:.1f} MB".format(nl, orig_size))
print("Light:    {:.1f} MB".format(light_size))
print("Reduction: {:.0f}%".format((1 - light_size / orig_size) * 100))
print("{}Fichier cree: {}".format(nl, dest))

