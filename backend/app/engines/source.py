"""Read the native model through PML; no SAVE operation is used."""
import re

from app.engines.catalogue import xml_line


DISCIPLINE_PURPOSES = {
    'piping': {'pipe', 'pipes', 'piping', 'pipework', 'process piping', '工艺管道', '管道'},
    'cable_tray': {'tray', 'cabletray', 'cabletrays', 'cable tray', 'cable trays', 'cable ladder', '电缆桥架', '桥架'},
    'electrical': {'cabl', 'cabling', 'elec', 'elect', 'electrical', 'electrical items', '电气'},
    'hvac': {'hvac', 'duct', 'ducting', 'ductwork', 'heating ventilation and air conditioning', '暖通', '暖通空调', '风管'},
}


def optional_text(tag, expression):
    return ("!sourceValue = ''\n"
            f"!sourceValue = {expression}\n"
            "handle any\n!sourceValue = ''\nendhandle\n"
            + xml_line(tag, '!sourceValue'))


def specification_purpose(record):
    return (f'if ({record}.pspe.set()) then\n'
            + optional_text('spec-purpose', f'{record}.pspe.purp.string()')
            + optional_text('spec-world-purpose', f'{record}.pspe.owner.purp.string()')
            + 'endif\n')


def model_macro(destination):
    return ("!exportLines = object ARRAY()\n!exportLines.append('<model>')\n"
            "var !pipes collect all PIPE\ndo !p values !pipes\n!r = object DBREF(!p)\n"
            "!exportLines.append('<pipe>')\n"
            + xml_line('name', '!r.name') + xml_line('ref', '!r.ref.string()')
            + specification_purpose('!r') + optional_text('purpose', '!r.purp.string()')
            + "!sn = ''\n!sr = ''\n!zn = ''\n!zr = ''\n!cursor = !r\ndo !d from 1 to 32\n!ct = !cursor.type\n"
            "if (!ct eq 'SITE') then\n!sn = !cursor.name\n!sr = !cursor.ref.string()\n"
            "elseif (!ct eq 'ZONE') then\n!zn = !cursor.name\n!zr = !cursor.ref.string()\n"
            + optional_text('zone-purpose', '!cursor.purp.string()')
            + optional_text('zone-function', '!cursor.func.string()')
            + "endif\nbreak if (!ct eq 'WORL')\n!cursor = !cursor.owner\nenddo\n"
            + xml_line('site', '!sn') + xml_line('site-ref', '!sr')
            + xml_line('zone', '!zn') + xml_line('zone-ref', '!zr')
            + "var !branches collect all BRAN for $!p\ndo !m values !branches\n!b = object DBREF(!m)\n"
            "!exportLines.append('<branch>')\n"
            + xml_line('name', '!b.name') + xml_line('ref', '!b.ref.string()')
            + specification_purpose('!b') + optional_text('purpose', '!b.purp.string()')
            + "!exportLines.append('</branch>')\nenddo\n"
            "!exportLines.append('</pipe>')\nenddo\n!exportLines.append('</model>')\n"
            f"!file = object FILE('{destination.as_posix()}')\n!file.writefile('OVERWRITE',!exportLines)\nFINISH\n")


def discipline(value):
    normalized = re.sub(r'[\s,/_-]+', ' ', value.casefold()).strip()
    return next((kind for kind, purposes in DISCIPLINE_PURPOSES.items() if normalized in purposes), None)


def pipe_discipline(item):
    for field in ('spec-purpose', 'spec-world-purpose', 'purpose'):
        kind = discipline(item.findtext(field, ''))
        if kind:
            return kind
    return None


def zone_discipline(item):
    return (discipline(item.findtext('zone-purpose', ''))
            or discipline(item.findtext('zone-function', '').partition(' - ')[0]))


def route_discipline(item, zone_kind):
    # Metadata gives a selection hint. User-defined SITE, ZONE and PIPE names
    # never determine whether an object can be selected for synchronization.
    kinds = {pipe_discipline(member) for member in (item, *item.findall('branch'))}
    kinds.add(zone_kind)
    kinds.discard(None)
    if len(kinds) > 1:
        return 'mixed'
    return next(iter(kinds), 'unknown')


def pipeline_inventory(root):
    rows = []
    for item in root.findall('pipe'):
        row = {key: item.findtext(key, '') for key in ('name', 'ref', 'site', 'zone')}
        if row['site'] and row['zone'] and row['ref']:
            zone_kind = zone_discipline(item)
            row.update(site_ref=item.findtext('site-ref', ''), zone_ref=item.findtext('zone-ref', ''),
                       zone_discipline=zone_kind or 'unknown', discipline=route_discipline(item, zone_kind))
            branches = [{key: member.findtext(key, '') for key in ('name', 'ref')} for member in item.findall('branch')]
            if any(branch['name'] and branch['ref'] for branch in branches):
                row['branches'] = [branch for branch in branches if branch['name'] and branch['ref']]
            rows.append(row)
    return sorted(rows, key=lambda row: (row['site'], row['site_ref'], row['zone'], row['zone_ref'], row['name']))
