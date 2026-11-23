"""Read the native model through PML; no SAVE operation is used."""
from pathlib import Path
from app.engines.batch import run_batch
from app.engines.catalogue import xml_line
from app.domain.models import InputError

def model_macro(destination):
    return ("!rows = object ARRAY()\n!exportLines = !rows\n!exportLines.append('<model>')\n"
      "var !pipes collect all PIPE\ndo !p values !pipes\n!r = object DBREF(!p)\n!exportLines.append('<pipe>')\n"
      +xml_line('name','!r.name')+xml_line('ref','!r.ref.string()')
      +"!sn = ''\n!zn = ''\n!cursor = !r\ndo !d from 1 to 32\n!ct = !cursor.type\nif (!ct eq 'SITE') then\n!sn = !cursor.name\nelseif (!ct eq 'ZONE') then\n!zn = !cursor.name\nendif\nbreak if (!ct eq 'WORL')\n!cursor = !cursor.owner\nenddo\n"
      +xml_line('site','!sn')+xml_line('zone','!zn')
      +"!exportLines.append('</pipe>')\nenddo\n!exportLines.append('</model>')\n"
      +f"!file = object FILE('{destination.as_posix()}')\n!file.writefile('OVERWRITE',!exportLines)\nFINISH\n")
