"""Verified AVEVA standard symbols; source definitions precede extensions."""

VALVE_SOURCE = 'https://help.aveva.com/AVEVA_E3D_Design/2.1/ISORM/ISORM4.04.21.html'
VALVE_PATTERNS = frozenset({'AV','AX','AR','VB','VV','VY','VC','CK','VK','VD','VT','VG','VN','VP','VX','VR','VS'})
STANDARD_ENDS = frozenset({'BW','CP','SW','FL','SC','PL'})


def standard_symbol(component):
    key=component.skey.upper()
    if component.kind=='valve' and len(key)==4 and key[:2] in VALVE_PATTERNS and key[-2:] in STANDARD_ENDS:
        end='FLRF' if key[-2:]=='FL' else key[-2:]
        return {'item':'VALVE','ends':[end]*4,'pattern':key[:2]+'**',
                'source':'pdms-standard','source_url':VALVE_SOURCE}
    return None


def specific_end_evidence(definition):
    # Shape alone cannot justify changing a standard ball valve into the
    # fixed mixed-end gate valve found in a catalogue wildcard override. Explicit
    # end predicates, e.g. SW/FNPT descriptions, carry additional information.
    return definition and any('endtype' in definition.get(field,'').lower() or
                             definition.get(field) in {'isSWOlet','isSCOlet'}
                             for field in ('condition','end_condition'))
