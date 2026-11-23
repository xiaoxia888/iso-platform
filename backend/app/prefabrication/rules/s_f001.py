"""Ported S-F001 from user source, preserving execution order."""
def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    df.loc[df['公称直径'] <= SMALL_DIAMETER_DN, '焊点类型'] = 'F'
    df.loc[df['公称直径'] <= SMALL_DIAMETER_DN, '规则'] = 'S-F001'

    context.frame = df
