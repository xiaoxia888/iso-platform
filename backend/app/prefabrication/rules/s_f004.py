"""Ported S-F004 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    diameter_mask = df['公称直径'] > SMALL_DIAMETER_DN
    pipe_mask = dataframe_side_material_matches(df, 1, 'pipe') & dataframe_side_material_matches(df, 2, 'pipe')
    quantity_mask = df['数量1'] + df['数量2'] > 11
    update_mask = diameter_mask & pipe_mask & quantity_mask
    df.loc[update_mask, '焊点类型'] = 'F'
    df.loc[update_mask, '规则'] = 'S-F004'

    context.frame = df
