"""Модель правок редактора PDF: список об'єктів-правок з історією (скасувати/повторити).

Кожна правка - dict (див. ops.apply_text_edit): page, bbox (де стоїть новий текст),
src (де був старий текст і його треба прибрати; None - нічого прибирати), text, size, ...
"""
import copy

HISTORY_LIMIT = 100


def remap_points(points, old_bbox, new_bbox):
    """Афінно переносить точки з однієї рамки в іншу (масштаб і зсув)."""
    ox0, oy0, ox1, oy1 = old_bbox
    nx0, ny0, nx1, ny1 = new_bbox
    ow, oh = (ox1 - ox0) or 1e-6, (oy1 - oy0) or 1e-6
    return [(nx0 + (x - ox0) / ow * (nx1 - nx0), ny0 + (y - oy0) / oh * (ny1 - ny0)) for x, y in points]


def kind_of(edit):
    """text | shape | image | erase | markup | note | watermark | pagenum"""
    return edit.get("kind", "text")


def is_text(edit):
    return kind_of(edit) == "text"


GLOBAL_KINDS = ("watermark", "pagenum", "annotimport")     # діють на багато сторінок, окремим об'єктом не вибираються


def is_global(edit):
    return kind_of(edit) in GLOBAL_KINDS


def is_shape(edit):
    return kind_of(edit) == "shape"


class EditSession:
    def __init__(self):
        self.edits = []
        self._undo = []
        self._redo = []

    # --- історія ------------------------------------------------------------
    def _push(self):
        self._undo.append(copy.deepcopy(self.edits))
        del self._undo[:-HISTORY_LIMIT]
        self._redo.clear()

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(copy.deepcopy(self.edits))
        self.edits = self._undo.pop()
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(copy.deepcopy(self.edits))
        self.edits = self._redo.pop()
        return True

    def restore(self, edits):
        """Повертає стан без запису в історію (після невдалого застосування)."""
        self.edits = copy.deepcopy(edits)

    def snapshot(self):
        return copy.deepcopy(self.edits)

    def discard_last_history(self):
        """Прибирає останній запис історії (правка не вдалася й була відкочена)."""
        if self._undo:
            self._undo.pop()

    # --- зміни --------------------------------------------------------------
    def add(self, edit):
        self._push()
        self.edits.append(edit)
        return len(self.edits) - 1

    def add_many(self, edits):
        """Додає кілька правок одним кроком історії."""
        self._push()
        self.edits.extend(edits)
        return len(self.edits) - 1

    def replace(self, index, edit):
        self._push()
        self.edits[index] = edit

    def set_geometry(self, index, bbox):
        """Нове місце розташування (переміщення/зміна розміру); src лишається. Точки
        фігур (олівець, лінія, стрілка) переносяться разом із рамкою."""
        self._push()
        old = self.edits[index]
        new = dict(old, bbox=tuple(float(v) for v in bbox))
        if old.get("points"):
            new["points"] = remap_points(old["points"], old["bbox"], new["bbox"])
        self.edits[index] = new

    def update(self, index, **fields):
        self._push()
        self.edits[index] = dict(self.edits[index], **fields)

    def remove(self, index):
        """Прибирає правку: на сторінці знову оригінальний текст."""
        self._push()
        del self.edits[index]

    def clear(self):
        if self.edits:
            self._push()
            self.edits = []

    def reset_history(self):
        self._undo.clear()
        self._redo.clear()

    def find_at(self, page, point):
        """Остання правка сторінки, чия область (bbox) містить точку (x, y)."""
        x, y = point
        for i in range(len(self.edits) - 1, -1, -1):
            e = self.edits[i]
            x0, y0, x1, y1 = e["bbox"]
            if e["page"] == page and x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return -1

    def on_page(self, page):
        return [(i, e) for i, e in enumerate(self.edits) if e["page"] == page]
