"""One-time, auditable source port. Generated modules have no source-drive dependency."""
import ast
import builtins
import hashlib
import json
from pathlib import Path
import re
import sys
import symtable


def module_text(nodes):
    return ast.unparse(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])))+'\n'


class BusinessOnly(ast.NodeTransformer):
    statistics={'total_english_units_F','total_english_units_S','installation_weld_diameter',
                'sum_metric_s','percentage_s_metric','rule_state_before'}

    def visit_Expr(self,node):
        if isinstance(node.value,ast.Constant) and isinstance(node.value.value,str):return ast.Pass()
        if isinstance(node.value,ast.Call) and isinstance(node.value.func,ast.Name) and node.value.func.id in {'print','record_rule_triggers'}:
            return ast.Pass()
        return self.generic_visit(node)

    def visit_Assign(self,node):
        if any(isinstance(n,ast.Name) and n.id in self.statistics for n in node.targets):return ast.Pass()
        return self.generic_visit(node)

    def visit_Compare(self,node):
        self.generic_visit(node)
        if any(isinstance(n,ast.Constant) and n.value=='公称直径' for n in ast.walk(node)):
            node.comparators=[ast.Name(id='SMALL_DIAMETER_DN',ctx=ast.Load()) if isinstance(n,ast.Constant) and n.value==40 else n for n in node.comparators]
        return node


class TrimPasses(ast.NodeTransformer):
    def generic_visit(self,node):
        node=super().generic_visit(node)
        for name in ('body','orelse','finalbody'):
            items=getattr(node,name,None)
            if isinstance(items,list):
                filtered=[n for n in items if not isinstance(n,ast.Pass)]
                setattr(node,name,filtered or ([ast.Pass()] if items and name=='body' else []))
        return node


def global_names(table):
    return {n.get_name() for n in table.get_symbols() if n.is_global()}|set().union(*(global_names(c) for c in table.get_children()))


def main(source, destination):
    raw=source.read_bytes();text=raw.decode('utf-8-sig');tree=ast.parse(text)
    destination.mkdir(parents=True,exist_ok=True)
    (destination/'__init__.py').write_text('"""Standalone 260818 prefabrication rules, with platform adapters."""\n',encoding='utf-8')
    common_nodes=[n for n in tree.body if isinstance(n,(ast.Import,ast.ImportFrom)) or 24<=n.lineno<=174]
    common=module_text(common_nodes)
    (destination/'materials.py').write_text(common,encoding='utf-8')
    common_names={n.id for n in ast.walk(ast.Module(body=common_nodes,type_ignores=[])) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}|{n.name for n in common_nodes if isinstance(n,ast.FunctionDef)}
    for n in common_nodes:
        if isinstance(n,(ast.Import,ast.ImportFrom)):common_names|={a.asname or a.name.split('.')[0] for a in n.names}
    # Keep pure conversion and topology-direction helpers, discard file reads.
    prep=[n for n in tree.body if 306<=n.lineno<=530]
    (destination/'preprocessing.py').write_text('from .materials import *\n\n'+module_text(prep),encoding='utf-8')
    # Move dataframe normalization into an explicit call instead of module import.
    prep_defs=[n for n in prep if isinstance(n,ast.FunctionDef) or (isinstance(n,ast.Assign) and any(isinstance(a,ast.Name) and a.id=='imperial_map' for a in n.targets))]
    columns=next(n.value for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(a,ast.Name) and a.id=='new_column_names' for a in n.targets))
    preprocessing='from .materials import *\n\n'+module_text(prep_defs)+'\nCOLUMNS = '+ast.unparse(columns)+'\n'
    (destination/'preprocessing.py').write_text(preprocessing,encoding='utf-8')
    starts=[n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(a,ast.Name) and a.id=='rule_state_before' for a in n.targets)]
    rule_dir=destination/'rules';rule_dir.mkdir(exist_ok=True);(rule_dir/'__init__.py').write_text('',encoding='utf-8')
    imports=[];rules=[];manifest=[]
    for i,start in enumerate(starts):
        end=starts[i+1].lineno if i+1<len(starts) else 4303
        nodes=[n for n in tree.body if start.lineno<n.lineno<end]
        code=module_text(nodes)
        match=re.search(r"record_rule_triggers\(df, rule_state_before, '(S-F[^']+)'\)",code)
        if not match:continue
        rule=match[1];name=rule.lower().replace('-','_')
        cleaned=BusinessOnly().visit(ast.Module(body=nodes,type_ignores=[]))
        # Remove harmless empty statements, retaining pass inside empty suites.
        cleaned.body=[n for n in cleaned.body if not isinstance(n,ast.Pass)]
        cleaned=TrimPasses().visit(cleaned)
        code=module_text(cleaned.body)
        wrapped='def apply(context):\n'+''.join('    '+line+'\n' for line in code.splitlines())
        names=global_names(symtable.symtable(wrapped,'rule','exec').get_children()[0])
        headers=['df = context.frame']
        special={'df2':'context.equipment','df_device_conn':'context.connections',
                 'SMALL_DIAMETER_DN':'context.small_bore_dn',
                 'ENABLE_SMALL_DIAMETER_PREFAB':"context.settings.small_bore_mode == 'all'",
                 'parse_and_round_coordinates':"context.shared['parse_coordinates']",
                 'rounded_法兰_coordinates':"context.shared['equipment_coordinates']"}
        for variable,value in special.items():
            if variable in names:headers.append(f'{variable} = {value}')
        known=common_names|set(special)|{'df'}|set(dir(builtins))
        unknown=names-known
        if unknown:raise ValueError((rule,unknown))
        used=sorted(names&common_names)
        preamble='from ..materials import '+', '.join(used)+'\n\n' if used else ''
        post=['context.frame = df']
        if rule=='S-F010':post+=['context.shared[\'parse_coordinates\'] = parse_and_round_coordinates',"context.shared['equipment_coordinates'] = rounded_法兰_coordinates"]
        out='"""Ported '+rule+' from user source, preserving execution order."""\n'+preamble+'def apply(context):\n'
        out+=''.join('    '+line+'\n' for line in headers)+'\n'
        out+=''.join('    '+line+'\n' for line in code.splitlines())
        out+='\n'+''.join('    '+line+'\n' for line in post)
        (rule_dir/(name+'.py')).write_text(out,encoding='utf-8')
        imports.append(name);rules.append((rule,name));manifest.append({'rule':rule,'source_lines':[start.lineno,end-1]})
    registry='from .rules import '+', '.join(imports)+'\n\nRULES = [\n'+''.join(f"    ({rule!r}, {name}.apply),\n" for rule,name in rules)+']\n'
    (destination/'registry.py').write_text(registry,encoding='utf-8')
    (destination/'source.json').write_text(json.dumps({'version':'260818','sha256':hashlib.sha256(raw).hexdigest(),'rules':manifest,'disabled':['S-F004-1','S-F010-1','S-F029','S-F034','S-F035']},ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'Ported {len(rules)} rules; no runtime file I/O')


if __name__=='__main__':main(Path(sys.argv[1]),Path(sys.argv[2]))
