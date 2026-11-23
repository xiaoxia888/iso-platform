"""Ported S-F000 from user source, preserving execution order."""
def apply(context):
    df = context.frame

    df.loc[:, '规则'] = 'S-F000'
    df.loc[:, '焊点类型'] = 'S'

    context.frame = df
