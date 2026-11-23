"""Ported S-F002 from user source, preserving execution order."""
def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    mask = (df['公称直径'] > SMALL_DIAMETER_DN) & (df['单位1'] == '个') & (df['单位2'] == '个')
    df.loc[mask, '焊点类型'] = 'S'
    df.loc[mask, '规则'] = 'S-F002'

    context.frame = df
