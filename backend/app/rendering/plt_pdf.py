"""Write a native PLT pen plot as one vector stream on a fresh PDF page."""
import io

PT = 72/25.4
STROKE_MM = .09


def draw_plt_base(page, plot, *, stroke_mm=STROKE_MM):
    stream = io.StringIO()
    stream.write(f'q\n0 G\n{stroke_mm*PT:.6f} w\n')
    last = None
    coordinates = {}

    def pdf_coordinate(value):
        if value not in coordinates:
            coordinates[value] = f'{value*PT:.6f}'
        return coordinates[value]

    for path in plot.paths:
        if len(path) < 2:
            continue
        x, y = path[0]
        if path[0] != last:
            stream.write(f'{pdf_coordinate(x)} {pdf_coordinate(y)} m\n')
        stream.writelines(f'{pdf_coordinate(x)} {pdf_coordinate(y)} l\n' for x, y in path[1:])
        last = path[-1]
    stream.write('S\nQ\n')
    document = page.parent
    xref = document.get_new_xref()
    document.update_object(xref, '<<>>')
    document.update_stream(xref, stream.getvalue().encode('ascii'))
    page.set_contents(xref)
