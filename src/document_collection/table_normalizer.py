"""Preserve source order and shape; never infer a rectangular arrangement from merged cells."""
from copy import deepcopy


def grid_layout(grid):
    rows = grid['rows']
    slots = [{} for _ in rows]
    if not rows or any(not isinstance(row,dict) for row in rows):
        return None
    for i,row in enumerate(rows):
        col = 0
        for j,cell in enumerate(row['cells']):
            attrs = cell.get('attributes',{})
            try:
                height = int(attrs.get('rowspan',1))
                width = int(attrs.get('colspan',1))
            except (TypeError,ValueError):
                return None
            while col in slots[i]:
                col += 1
            if height<1 or width<1 or i+height>len(rows) or col+width>512:
                return None
            if '<break' in cell.get('markup','') or '<table' in cell.get('markup',''):
                return None
            for r in range(i,i+height):
                for c in range(col,col+width):
                    if c in slots[r]:
                        return None
                    slots[r][c] = [i,j]
            col += width
    if not slots[0] or not any(cell.get('kind')=='th' and cell.get('text','').strip()
                              for cell in rows[0]['cells']):
        return None
    columns = range(len(slots[0]))
    if any(set(row)!=set(columns) for row in slots):
        return None
    return [[row[c] for c in columns] for row in slots]


class TableNormalizer:
    def normalize(self, original, sections, clean):
        table = deepcopy(original)
        loc = table['location']
        parents = [s for s in sections if loc.startswith(s['location']+'/')]
        parent = max(parents,key=lambda s:len(s['location']),default=None)
        table['section_id'] = parent['section_id'] if parent else None
        table['table_id'] = table.get('source_id') or loc
        grids = table.get('grids',[])
        layout = grid_layout(grids[0]) if len(grids)==1 else None
        review = layout is None
        if not review:
            table['grid_source_indices'] = layout
        if not review:
            for grid in grids:
                for row in grid['rows']:
                    for cell in row['cells']:
                        cell['text'] = clean(cell['text'])
            for key in ('caption','label'):
                if table.get(key):
                    table[key] = clean(table[key])
            for note in table.get('footnotes',[]):
                note['text'] = clean(note['text'])
        table['table_status'] = 'TABLE_REQUIRES_REVIEW' if review else 'NORMALIZED'
        return table
