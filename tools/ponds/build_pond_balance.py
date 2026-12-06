"""Build Balance_Ponds_Seg3.xlsx: NHHIP Segment 3 detention / floodplain-storage needs vs. pond capacity.

Every number is an input (blue) with its source beside it; totals and the balance are formulas.
  python build_pond_balance.py [out.xlsx]
"""
import sys
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

OUT = sys.argv[1] if len(sys.argv) > 1 else 'Balance_Ponds_Seg3.xlsx'
F = 'Arial'
BLUE = Font(name=F, color='0000FF')
BLACK = Font(name=F)
GREEN = Font(name=F, color='008000')
BOLD = Font(name=F, bold=True)
TITLE = Font(name=F, bold=True, size=14)
NOTE = Font(name=F, italic=True, color='555555', size=9)
YELLOW = PatternFill('solid', fgColor='FFFF00')
HEAD = PatternFill('solid', fgColor='DDE3EA')
THIN = Border(bottom=Side(style='thin', color='999999'))
NUM = '#,##0.0;(#,##0.0);-'

S18_3C = 'CivilTech, Drainage Study NHHIP Segment 3C (Jul 2018), Tables 8-9 to 8-12 - RID drainage 01of13'
S18_3B = 'AECOM, Segment 3B Drainage Study (Jul 2018), p. ~65 - RID drainage 13of13'
S24_3B = 'TNP, Segment 3B1 & 3B2 Drainage Study Addendum (Sep 2024), Table 8-1 - RID drainage 13of13'
S18_3D = 'LAN, Segment 3D Drainage Impact Analysis (2018), Sec. 4 and Exhibit 4-5 - RID drainage 13of13'
S20_A = 'CivilTech, Pond A plan exhibit, TxDOT option (Jun 22, 2020): "approximate storage volume provided is 350 ac-ft" - RID drainage 06of13'

wb = Workbook()

# ---------------- Supuestos ----------------
a = wb.active
a.title = 'Supuestos'
a['A1'] = 'NHHIP Segmento 3 - balance de detención y almacenamiento de planicie'
a['A1'].font = TITLE
a['A2'] = ('Celdas en azul = datos que puedes cambiar. Amarillo = palancas de escenario. '
           'Negro = fórmulas. Verde = vínculos a otra hoja.')
a['A2'].font = NOTE
rows = [
    ('Capacidad de Pond A a usar (ac-ft)', 450, 'Escenario: 450 (planes 2018), 350 (exhibit TxDOT 2020) o 229 (volumen bajo WSEL 100-año, addendum 3B 2024).', True),
    ('Factor Atlas 14 sobre volúmenes de detención', 1.0, '1.0 = volúmenes 2018 tal cual. Proporción simple de lluvia 100-año 24 h: 17.0 / 13.2 = 1.29 (estimado burdo, no un cálculo hidrológico).', True),
    ('Factor sobre almacenamiento de planicie', 1.0, 'Normalmente 1.0; cambia si el modelo regional (HEC-RAS 2D) mueve el WSEL de Buffalo Bayou.', True),
    ('Lluvia 100-año 24 h usada en 2018 (in)', 13.2, 'Estudio 3C 2018, sección 1.7.', False),
    ('Lluvia 100-año 24 h Atlas 14 (in)', 17.0, 'Aproximado citado en el estudio 3C 2018, Figura 1-1. Verifica en NOAA PFDS para el sitio.', False),
]
a['A4'], a['B4'], a['C4'] = 'Supuesto', 'Valor', 'Nota / fuente'
for c in 'ABC':
    a[c + '4'].font = BOLD
    a[c + '4'].fill = HEAD
for i, (lab, val, note, lever) in enumerate(rows, start=5):
    a[f'A{i}'] = lab
    a[f'A{i}'].font = BLACK
    a[f'B{i}'] = val
    a[f'B{i}'].font = BLUE
    a[f'B{i}'].number_format = '0.00' if isinstance(val, float) and val < 5 else '#,##0.0'
    if lever:
        a[f'B{i}'].fill = YELLOW
    a[f'C{i}'] = note
    a[f'C{i}'].font = NOTE
a['A11'] = 'Proporción de lluvia Atlas 14 / 2018'
a['B11'] = '=IF(B8=0,0,B9/B8)'
a['B11'].number_format = '0.00'
a['C11'] = 'Referencia para el factor de B6.'
a['C11'].font = NOTE
dv = DataValidation(type='list', formula1='"450,350,229"', allow_blank=False)
a.add_data_validation(dv)
dv.add('B5')
a.column_dimensions['A'].width = 46
a.column_dimensions['B'].width = 12
a.column_dimensions['C'].width = 110

# ---------------- Necesidades ----------------
n = wb.create_sheet('Necesidades')
hdr = ['Segmento / fuente', 'Detención (ac-ft)', 'Planicie (ac-ft)', 'Total ajustado (ac-ft)',
       'Usar (1/0)', 'Depende de Pond A (1/0)', 'Fuente']
for j, h in enumerate(hdr, start=1):
    c = n.cell(row=1, column=j, value=h)
    c.font = BOLD
    c.fill = HEAD
    c.alignment = Alignment(wrap_text=True, vertical='top')
needs = [
    ('3B (2018, AECOM)', 72, 78, 0, 1, S18_3B),
    ('3B-1 / 3B-2 (2024, TNP addendum) - reemplaza la fila anterior', 193, 20, 1, 1, S24_3B),
    ('3C (2018, CivilTech) - incluye 3C-1, 3C-2 y 3C-3', 51, 120, 1, 1, S18_3C),
    ('3D - mitigación de caudal en Buffalo Bayou (2018, LAN)', 200, 0, 1, 1, S18_3D),
    ('3D - otras necesidades (2018, LAN, Exhibit 4-5)', 119, 0, 0, 0, S18_3D + '; el desglose detención/planicie no se publica'),
]
for i, (lab, det, fp, use, dep, src) in enumerate(needs, start=2):
    n[f'A{i}'] = lab
    n[f'B{i}'] = det
    n[f'C{i}'] = fp
    n[f'D{i}'] = f'=B{i}*Supuestos!$B$6+C{i}*Supuestos!$B$7'
    n[f'E{i}'] = use
    n[f'F{i}'] = dep
    n[f'G{i}'] = src
    for c in 'BCEF':
        n[f'{c}{i}'].font = BLUE
    n[f'E{i}'].fill = YELLOW
    n[f'D{i}'].font = BLACK
    n[f'G{i}'].font = NOTE
    for c in 'BCD':
        n[f'{c}{i}'].number_format = NUM
last = 1 + len(needs)
n[f'A{last + 2}'] = 'Total de necesidades en uso'
n[f'A{last + 2}'].font = BOLD
n[f'D{last + 2}'] = f'=SUMPRODUCT(D2:D{last},E2:E{last})'
n[f'D{last + 2}'].number_format = NUM
n[f'D{last + 2}'].font = BOLD
n[f'A{last + 3}'] = 'Necesidades que dependen de Pond A'
n[f'D{last + 3}'] = f'=SUMPRODUCT(D2:D{last},E2:E{last},F2:F{last})'
n[f'D{last + 3}'].number_format = NUM
n[f'A{last + 5}'] = ('Agrega filas para 3C-2 cuando TxDOT publique el reporte de drenaje final (marzo 2027) y '
                     'pon Usar = 0 en la fila 3C de 2018 si la reemplaza. Ejemplo de fila: '
                     '"3C-2 (2027, TxDOT final)", 60, 110, fórmula, 1, 1, "Final Drainage Report, tabla X".')
n[f'A{last + 5}'].font = NOTE
n['E1'].comment = Comment('1 = cuenta en el balance; 0 = se ignora. Usa solo una de las filas de 3B.', 'tool')
for col, w in zip('ABCDEFG', (58, 14, 14, 16, 10, 14, 100)):
    n.column_dimensions[col].width = w

# ---------------- Capacidad ----------------
k = wb.create_sheet('Capacidad')
hdr = ['Pond', 'Capacidad (ac-ft)', 'Incluir (1/0)', 'Fuente / nota']
for j, h in enumerate(hdr, start=1):
    c = k.cell(row=1, column=j, value=h)
    c.font = BOLD
    c.fill = HEAD
ponds = [
    ('Pond A (escenario en Supuestos!B5)', '=Supuestos!B5', 1, '450 = estudios 2018; 350 = ' + S20_A + '; 229 = ' + S24_3B),
    ('Pond 2 (cuadrante NE, 3C)', 12.1, 1, S18_3C + ', Tabla 8-12'),
    ('Pond G (3D, bajo puentes)', 80, 1, S18_3D + '; aporta planicie para 3B y 3C'),
    ('Pond A2 (3B-1/3B-2)', 0, 0, 'Volumen no publicado en los RIDs. ' + S24_3B),
    ('Pond bajo carriles futuros I-45/I-69 (Re-eval #5, 3C-2)', 0, 0, 'Re-evaluation #5 (oct 2025), refinamiento 8; volumen no publicado'),
    ('Pond UHD bajo conectores I-45 (Re-eval #5, 3C-3)', 0, 0, 'Re-evaluation #5, refinamiento 15; volumen no publicado'),
    ('Pond Chapman-McKee 2.97 ac (Re-eval #5, 3C-3)', 0, 0, 'Re-evaluation #5, refinamiento 16; volumen no publicado'),
]
for i, (lab, cap, inc, src) in enumerate(ponds, start=2):
    k[f'A{i}'] = lab
    k[f'B{i}'] = cap
    k[f'B{i}'].font = GREEN if isinstance(cap, str) else BLUE
    k[f'B{i}'].number_format = NUM
    k[f'C{i}'] = inc
    k[f'C{i}'].font = BLUE
    k[f'C{i}'].fill = YELLOW
    k[f'D{i}'] = src
    k[f'D{i}'].font = NOTE
pl = 1 + len(ponds)
k[f'A{pl + 2}'] = 'Capacidad total incluida'
k[f'A{pl + 2}'].font = BOLD
k[f'B{pl + 2}'] = f'=SUMPRODUCT(B2:B{pl},C2:C{pl})'
k[f'B{pl + 2}'].number_format = NUM
k[f'B{pl + 2}'].font = BOLD
k[f'A{pl + 4}'] = 'Cuando TxDOT publique volúmenes para A2 o los ponds nuevos, escríbelos en la columna B y pon Incluir = 1.'
k[f'A{pl + 4}'].font = NOTE
for col, w in zip('ABCD', (56, 16, 12, 110)):
    k.column_dimensions[col].width = w

# ---------------- Balance ----------------
b = wb.create_sheet('Balance', 0)
b['A1'] = 'Balance de ponds - NHHIP Segmento 3'
b['A1'].font = TITLE
b['A2'] = 'Positivo = sobra volumen; entre paréntesis = faltante. Cambia los escenarios en la hoja Supuestos.'
b['A2'].font = NOTE
lines = [
    ('Escenario: capacidad de Pond A (ac-ft)', '=Supuestos!B5', GREEN),
    ('Escenario: factor Atlas 14 sobre detención', '=Supuestos!B6', GREEN),
    ('', None, None),
    ('Todos los segmentos', None, BOLD),
    ('Necesidades totales en uso (ac-ft)', f'=Necesidades!D{last + 2}', GREEN),
    ('Capacidad total incluida (ac-ft)', f'=Capacidad!B{pl + 2}', GREEN),
    ('Balance (ac-ft)', '=B9-B8', BOLD),
    ('Cobertura', '=IF(B8=0,0,B9/B8)', BLACK),
    ('', None, None),
    ('Solo Pond A', None, BOLD),
    ('Necesidades asignadas a Pond A (ac-ft)', f'=Necesidades!D{last + 3}', GREEN),
    ('Capacidad de Pond A (ac-ft)', '=Capacidad!B2', GREEN),
    ('Balance de Pond A (ac-ft)', '=B15-B14', BOLD),
    ('', None, None),
    ('Lo que queda para 3C + 3D después de 3B en Pond A (ac-ft)', '=B15-Necesidades!D3*Necesidades!E3-Necesidades!D2*Necesidades!E2', BLACK),
    ('Necesidad de 3C + 3D (filas en uso) (ac-ft)', '=Necesidades!D4*Necesidades!E4+Necesidades!D5*Necesidades!E5+Necesidades!D6*Necesidades!E6', BLACK),
    ('Faltante para 3C + 3D en Pond A (ac-ft)', '=B18-B19', BOLD),
]
for i, (lab, f, font) in enumerate(lines, start=4):
    b[f'A{i}'] = lab
    if font is BOLD and f is None:
        b[f'A{i}'].font = BOLD
        b[f'A{i}'].border = THIN
        continue
    b[f'A{i}'].font = BLACK if font is not BOLD else BOLD
    if f:
        b[f'B{i}'] = f
        b[f'B{i}'].font = font
        b[f'B{i}'].number_format = '0%' if 'Cobertura' in lab else ('0.00' if 'factor' in lab else NUM)
b['A23'] = ('Fuentes: estudios de drenaje 2018 de los segmentos 3B, 3C y 3D; addendum 3B de 2024; exhibit de Pond A de 2020 '
            '(todos en los RIDs de NHHIP 3C-2, rid.html). Los volúmenes de 2018 usan lluvia anterior a Atlas 14.')
b['A23'].font = NOTE
b.column_dimensions['A'].width = 58
b.column_dimensions['B'].width = 16

wb.save(OUT)
print('saved', OUT)
