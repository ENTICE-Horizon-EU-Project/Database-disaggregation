"""Read or replace selected MARIO inventory tabs without reserialising other tabs."""

import posixpath
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

SHEET_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
DOC_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
ET.register_namespace('', SHEET_NS)
NS = {'s': SHEET_NS}


def tag(name):
    return f'{{{SHEET_NS}}}{name}'


def parts(package):
    relations = {
        node.get('Id'): node.get('Target')
        for node in ET.fromstring(package.read('xl/_rels/workbook.xml.rels'))
        if node.tag == f'{{{PACKAGE_REL}}}Relationship'
    }
    sheets = ET.fromstring(package.read('xl/workbook.xml')).findall('s:sheets/s:sheet', NS)
    return {
        node.get('name'): posixpath.join('xl', target) if not target.startswith('/') else target[1:]
        for node in sheets
        for target in (relations[node.get(f'{{{DOC_REL}}}id')],)
    }


def master_rows(package, sheets):
    root = ET.fromstring(package.read(sheets['Master']))
    rows = root.find('s:sheetData', NS)
    return root, [(row, *(_text(row, column) for column in 'ABCH')) for row in list(rows)[1:]]


def _text(row, column):
    cell = row.find(f"s:c[@r='{column}{row.get('r')}']/s:is/s:t", NS)
    if cell is None or not cell.text:
        raise ValueError(f'Expected inline text at {column}{row.get("r")} in Master')
    return cell.text


def write_note(row, note):
    address = 'K' + row.get('r')
    old = row.find(f"s:c[@r='{address}']", NS)
    if old is not None:
        row.remove(old)
    cell = ET.Element(tag('c'), r=address, t='inlineStr')
    ET.SubElement(ET.SubElement(cell, tag('is')), tag('t')).text = note
    last = row.find(f"s:c[@r='L{row.get('r')}']", NS)
    row.insert(list(row).index(last), cell)


def replace_inventory(raw, values):
    root = ET.fromstring(raw)
    data = root.find('s:sheetData', NS)
    for row in list(data)[1:]:
        data.remove(row)
    for number, values_row in enumerate(values, start=2):
        row = ET.SubElement(data, tag('row'), r=str(number))
        for letter, value in zip('ABCDEFG', values_row, strict=True):
            if value is None:
                continue
            cell = ET.SubElement(row, tag('c'), r=f'{letter}{number}')
            if letter == 'A':
                cell.set('t', 'n')
                ET.SubElement(cell, tag('v')).text = repr(float(value))
            else:
                cell.set('t', 'inlineStr')
                ET.SubElement(ET.SubElement(cell, tag('is')), tag('t')).text = str(value)
    root.find('s:dimension', NS).set('ref', f'A1:G{len(data)}')
    return ET.tostring(root)


def write_copy(package, destination, updated):
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, suffix='.xlsx', delete=False) as handle:
        temp = Path(handle.name)
    try:
        with ZipFile(temp, 'w', compression=ZIP_DEFLATED) as target:
            for name in package.namelist():
                target.writestr(name, updated[name] if name in updated else package.read(name))
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)
