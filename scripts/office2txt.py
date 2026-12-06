import sys, os
p = sys.argv[1]
ext = os.path.splitext(p)[1].lower()
try:
    if ext == '.docx':
        import docx
        d = docx.Document(p)
        for para in d.paragraphs:
            print(para.text)
        for t in d.tables:
            for r in t.rows:
                print(' | '.join(c.text for c in r.cells))
    elif ext in ('.xlsx',):
        import openpyxl
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        for ws in wb.worksheets:
            print('## sheet', ws.title)
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) for v in row if v is not None]
                if vals:
                    print(' | '.join(vals))
    elif ext == '.xls':
        import xlrd
        wb = xlrd.open_workbook(p)
        for ws in wb.sheets():
            print('## sheet', ws.name)
            for i in range(ws.nrows):
                print(' | '.join(str(v) for v in ws.row_values(i) if v != ''))
    elif ext == '.msg':
        import extract_msg
        m = extract_msg.Message(p)
        print('From:', m.sender, '\nDate:', m.date, '\nSubject:', m.subject, '\n', m.body)
except Exception as e:
    print('ERR', e, file=sys.stderr)
