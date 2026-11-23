"""Ported S-F009 from user source, preserving execution order."""
from ..materials import NPT_OR_PVC_DESC_PATTERN, description_series_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    condition = (df['公称直径'] > SMALL_DIAMETER_DN) & (df['焊接类型'] == 'scw') & (df['焊点类型'] == 'S')
    df.loc[condition, '焊点类型'] = 'F'
    df.loc[condition, '规则'] = 'S-F009'
    condition = (df['公称直径'] > SMALL_DIAMETER_DN) & (df['焊接类型'] == 'seton') & (df['焊点类型'] == 'S')
    df.loc[condition, '焊点类型'] = 'F'
    df.loc[condition, '规则'] = 'S-F009'
    mask = (df['公称直径'] > SMALL_DIAMETER_DN) & (description_series_matches(df['描述1'], NPT_OR_PVC_DESC_PATTERN) | description_series_matches(df['描述2'], NPT_OR_PVC_DESC_PATTERN))
    df.loc[mask, '焊点类型'] = 'F'
    df.loc[mask, '规则'] = 'S-F009'

    context.frame = df
