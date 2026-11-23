"""Ported S-F019 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches

def apply(context):
    df = context.frame

    filtered_df = df.copy()
    mask = dataframe_side_material_matches(filtered_df, 1, 'cap') | dataframe_side_material_matches(filtered_df, 2, 'cap')
    filtered_df.loc[mask, '焊点类型'] = 'S'
    filtered_df.loc[mask, '规则'] = 'S-F019'
    df.update(filtered_df)

    context.frame = df
