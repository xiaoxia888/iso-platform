"""Ported S-F036 from user source, preserving execution order."""
def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn
    ENABLE_SMALL_DIAMETER_PREFAB = context.settings.small_bore_mode == 'all'

    if not ENABLE_SMALL_DIAMETER_PREFAB:
        condition = (df['公称直径'] <= SMALL_DIAMETER_DN) & (df['规则'] != 'S-F022')
        df.loc[condition, '焊点类型'] = 'F'
        df.loc[condition, '规则'] = 'S-F036'

    context.frame = df
