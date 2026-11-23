"""Ported S-F005 from user source, preserving execution order."""
from ..materials import pd

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    mask = df['公称直径'] > SMALL_DIAMETER_DN
    condition = mask & (pd.isna(df['焊接材料1']) | pd.isna(df['焊接材料2']))
    df.loc[condition, '焊点类型'] = 'F'
    df.loc[condition, '规则'] = 'S-F005'

    context.frame = df
