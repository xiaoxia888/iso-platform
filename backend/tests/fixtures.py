from pathlib import Path
import struct


def numbered_job(service,*args,**values):
    """Seed a test that explicitly needs numbered welds, through the real action."""
    from app.services.jobs import public_job
    job=service.create(*args,**values)
    return public_job(service.number_welds_batch([job['id']])[0])


def number_task(service,task):
    service.jobs.number_welds_batch([row['id'] for row in task['pipelines']])
    return service.get(task['id'])


def segment(service, key):
    """Apply the test job's stock settings through the explicit segmentation action."""
    from app.services.profiles import DrawingProfileInput
    from app.services.segmentation import segment_job
    job=service.store.get(key)
    profile=service.profiles.get(job['profile_id'])
    values={name:profile[name] for name in DrawingProfileInput.model_fields if name in profile}
    values['rules']=job['rules']
    service.profiles.save(DrawingProfileInput(**values),profile['id'])
    segment_job(service,job,service.materials.resolver())
    service.store.save(job)
    return job


def geometry(code, a=(0, 0, 0), b=(0, 0, 0), bore=64, material=0, skey=''):
    values = [code, *[round(value*100) for value in a], *[round(value*100) for value in b], bore, material]
    return f'{code:5d} '+ ' '.join(str(value) for value in values[1:]) + f',      ,       0 ,{skey:4},      0     2'


def text(code, value):
    pieces = [value[i:i+13] for i in range(0, len(value), 13)] or ['']
    return '\n'.join([f'{code:5d} {pieces[0]}', *['   -1 '+piece for piece in pieces[1:]]])


def idf(extra=(), length=4500, adjacent=False):
    options = [0]*140
    options[40], options[41] = 100, 3
    if adjacent:
        options[3], options[4] = 245, 10000000
    header = [''.join(f'{value:8d}' for value in options[i:i+14]) for i in range(0, 140, 14)]
    rows = [text(-5, 'AVEVA PDMS Isodraft Mk12.0.SP6.25'), text(-102, '/original/plot'),
            text(-103, '/original/isdsymbol.txt'), text(-105, '/original/messages.txt'), text(-119, '/original/font'),
            text(-6, 'TEST'), geometry(300), geometry(100, b=(length, 0, 0), material=1),
            text(-39, 'LSTU_1/1'), geometry(120), text(-39, '1/1'),
            *extra, text(-20, 'P-CS'), text(-21, 'PIPE CS BW'), geometry(999)]
    return ('\n'.join(header+rows)+'\n').encode('ascii')


def connected_idfs():
    """One-sided IDF reference to a weld at the beginning of pipe A."""
    original = [geometry(100, b=(400,0,0), material=1), text(-39, 'LSTU_1/1'),
                geometry(120), text(-39, '1/1')]
    head = [
        geometry(35, (100,100,0), (100,0,0), material=1, skey='ELBW'),
        geometry(36, (100,0,0), (0,0,0), material=1), text(-39, '1/1'), text(-30, 'B'),
        geometry(100, (100,100,0), (100,500,0), material=1),
        geometry(125, (100,500,0), (100,600,0), skey='CABW'),
    ]
    a = idf(length=400).replace('\n'.join(original).encode(), '\n'.join(head).encode()).replace(b'TEST', b'A')
    pipe = [geometry(100, b=(-400,0,0), material=1), text(-39, '1/1')]
    b = idf(length=400).replace('\n'.join(original).encode(), '\n'.join(pipe).encode()).replace(b'TEST', b'B')
    return a, b


def plt(width=5942, height=4202):
    words = (11, height, width, 7, 0, 0, 10, 3, 100, 300, 4, 700, 300, 1)
    return b'PDMS TEST PLOT  '+struct.pack(f'>{len(words)}H', *words)


def bundle(duplicate=False):
    return [('TEST.idf', idf()), ('TEST_Sht_1.plt', plt()), ('TEST_Sht_1.hit', b"20.0 30.0 =1/1 'WELD'\n"),
            ('TEST_Sht_2.plt', plt()), ('TEST_Sht_2.hit', b"20.0 30.0 =1/1 'WELD'\n" if duplicate else b'')]
