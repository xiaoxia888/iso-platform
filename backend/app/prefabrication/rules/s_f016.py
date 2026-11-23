"""Ported S-F016 from user source, preserving execution order."""
from ..materials import dataframe_side_material_matches

def apply(context):
    df = context.frame
    SMALL_DIAMETER_DN = context.small_bore_dn

    def update_weld_type_by_direction(df):
        df_filtered = df[df['公称直径'] > SMALL_DIAMETER_DN]
        for pipeline_no in df_filtered['管线号'].unique():
            pipeline_df = df_filtered[df_filtered['管线号'] == pipeline_no].copy()
            pipeline_df['走向_group'] = (pipeline_df['走向'] != pipeline_df['走向'].shift()).cumsum()
            for group_id, group in pipeline_df.groupby('走向_group'):
                if group['走向'].isnull().all():
                    continue
                direction = group['走向'].iloc[0]
                if len(group) > 1 and group['焊点类型'].eq('S').all():
                    non_sf003_group = group[group['规则'] != 'S-F003']
                    if non_sf003_group.empty:
                        continue
                    candidate_group = non_sf003_group
                    if direction == 'z':
                        pipe_group = candidate_group[dataframe_side_material_matches(candidate_group, 1, 'pipe') | dataframe_side_material_matches(candidate_group, 2, 'pipe')]
                        if not pipe_group.empty:
                            target_index = (pipe_group['z'] - 1300).abs().idxmin()
                        else:
                            target_index = (candidate_group['z'] - 1300).abs().idxmin()
                        df.loc[target_index, '焊点类型'] = 'F'
                        df.loc[target_index, '规则'] = 'S-F016z'
                    elif direction in ['x', 'y', 'xy_pos', 'xy_neg']:
                        pipe_group = candidate_group[dataframe_side_material_matches(candidate_group, 1, 'pipe') | dataframe_side_material_matches(candidate_group, 2, 'pipe')]
                        if not pipe_group.empty:
                            pipe_group_sorted = pipe_group.sort_values(['x', 'y', 'z'])
                            target_index = pipe_group_sorted.index[0]
                        else:
                            candidate_group_sorted = candidate_group.sort_values(['x', 'y', 'z'])
                            target_index = candidate_group_sorted.index[0]
                        df.loc[target_index, '焊点类型'] = 'F'
                        df.loc[target_index, '规则'] = f'S-F016{direction}'
    update_weld_type_by_direction(df)

    context.frame = df
