"""Ported S-F008 from user source, preserving execution order."""
def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    condition = (df['公称直径'] > SMALL_DIAMETER_DN) & df['焊接类型'].str.lower().isin(['br', 'pad'])
    df.loc[condition, '焊点类型'] = 'F'
    df.loc[condition, '规则'] = 'S-F008'

    context.frame = df
