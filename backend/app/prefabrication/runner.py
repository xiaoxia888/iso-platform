"""Pure in-memory execution; every run owns its data and rule context."""
from collections import defaultdict
from dataclasses import dataclass,field
import math

import pandas as pd

from app.domain.models import InputError
from app.domain.prefabrication import PrefabricationSettings
from .preprocessing import COLUMNS,convert_imperial,determine_direction
from .registry import RULES


@dataclass
class RuleContext:
    frame: pd.DataFrame
    settings: PrefabricationSettings
    equipment: pd.DataFrame
    connections: pd.DataFrame
    shared: dict=field(default_factory=dict)
    trace: list=field(default_factory=list)

    @property
    def small_bore_dn(self):
        # In all-diameters mode keep the source algorithm's DN40 routing.
        # A hidden value from the disabled exclusion policy must not affect S/F.
        return self.settings.small_bore_dn if self.settings.small_bore_mode=='exclude' else 40


def prepare_frame(rows):
    frame=pd.DataFrame(rows).copy(deep=True).reset_index(drop=True)
    for name in COLUMNS:
        if name not in frame:frame[name]=pd.Series([None]*len(frame),dtype=object)
    for name in ('描述1','描述2','材料唯一码1','材料唯一码2','焊接材料1','焊接材料2'):
        frame[name]=frame[name].replace('',None).astype('string')
    for name in ('数量1','数量2','公称直径'):
        frame[name]=pd.to_numeric(frame[name],errors='coerce')
    if frame['公称直径'].isna().any() or (frame['公称直径']<=0).any():
        raise InputError('预制划分需要每个焊口的有效公称直径，请先修正焊口表。')
    frame['英制']=frame['英制'].apply(convert_imperial)
    frame['焊点位置']=frame['焊点位置'].astype('string').str.replace(r'\s','',regex=True)
    coords=frame['焊点位置'].str.split(',',n=2,expand=True).reindex(columns=range(3)).apply(pd.to_numeric,errors='coerce')
    if not all(math.isfinite(float(value)) for value in coords.to_numpy().ravel()):
        raise InputError('预制划分需要有效的三维焊点坐标。')
    frame[['x','y','z']]=coords.to_numpy()
    frame['规则']='';frame['焊点类型']='';frame['走向']=pd.Series([None]*len(frame),dtype=object)
    for _,group in frame.groupby('管线号',sort=False):
        frame.loc[group.index,'走向']=determine_direction(group)
    return frame


def segment_label(number):
    value=''
    while number:
        number,remainder=divmod(number-1,26);value=chr(65+remainder)+value
    return value


def label_segments(frame):
    """Connected shop-weld components; iterative traversal supports long pipelines."""
    frame['管段编号']=pd.Series([None]*len(frame),dtype=object)
    shop=frame[frame['焊点类型']=='S']
    for _,group in shop.groupby('管线号',sort=False):
        owners=defaultdict(list)
        for i,row in group.iterrows():
            for key in ('材料唯一码1','材料唯一码2'):
                if pd.notna(row[key]):owners[row[key]].append(i)
        visited=set();number=0
        for start in group.index:
            if start in visited:continue
            number+=1;todo=[start];label=segment_label(number)
            while todo:
                index=todo.pop()
                if index in visited:continue
                visited.add(index);frame.at[index,'管段编号']=label
                for key in ('材料唯一码1','材料唯一码2'):
                    value=frame.at[index,key]
                    if pd.notna(value):todo.extend(owners[value])


def run_rules(rows,settings=None,*,equipment=(),connections=(),locked=None,progress=None):
    settings=settings or PrefabricationSettings()
    if not rows:raise InputError('没有可划分的焊口，请先解析 IDF。')
    if progress:progress(0,len(RULES))
    frame=prepare_frame(rows)
    context=RuleContext(frame,settings,pd.DataFrame(equipment,columns=['设备法兰口坐标','备注']),
                        pd.DataFrame(connections,columns=['管线号','设备位号','设备法兰口坐标']))
    locked=locked or {}
    for index_of_rule,(phase,apply) in enumerate(RULES,1):
        before=context.frame[['焊点类型','规则']].copy()
        try:apply(context)
        except Exception as error:
            raise InputError(f'预制划分规则 {phase} 未完成：{type(error).__name__}，未写入分类。') from error
        for index,value in locked.items():
            context.frame.at[index,'焊点类型']=value
            context.frame.at[index,'规则']='MANUAL'
        changed=(before['焊点类型']!=context.frame['焊点类型']) | (before['规则']!=context.frame['规则'])
        for index,row in context.frame.loc[changed].iterrows():
            context.trace.append({'index':int(index),'phase':phase,'rule':row['规则'],
                                  'before':before.at[index,'焊点类型'],'after':row['焊点类型']})
        if progress:progress(index_of_rule,len(RULES))
    label_segments(context.frame)
    return context
