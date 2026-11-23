"""Ported S-F007 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    condition = (df['公称直径'] > SMALL_DIAMETER_DN) & (dataframe_side_material_matches(df, 1, 'valve') | dataframe_side_material_matches(df, 1, 'instrument') | dataframe_side_material_matches(df, 2, 'valve') | dataframe_side_material_matches(df, 2, 'instrument'))
    df.loc[condition, '焊点类型'] = 'F'
    df.loc[condition, '规则'] = 'S-F007'

    context.frame = df
