"""What is being dragged, drawn under the cursor inside the window: a small fanned stack of cards with a count badge
that pops in, trails the cursor and tilts with its motion. (Compositors such as GNOME on Wayland do not show the drag
pixmap of a QDrag, so the app draws its own.) It follows the drag events of every widget of the window."""

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .theme import ACCENT
from .thumbs import THUMB_H, THUMB_W


def fit_pixmap(pix: QPixmap, box: QRectF) -> QRectF:
    """`pix`'s rectangle scaled to fit in `box` (keeping its aspect), centered."""
    size = pix.deviceIndependentSize()
    k = min(box.width() / max(size.width(), 1), box.height() / max(size.height(), 1))
    r = QRectF(0, 0, size.width() * k, size.height() * k)
    r.moveCenter(box.center())
    return r


class DragGhost(QWidget):
    """The motion; a subclass paints the face of the cards."""

    PAD = 26
    FAN = 6.0                   # degrees between two cards of the stack
    MAX_TILT = 14.0
    RADIUS = 4

    def __init__(self, window: QWidget, card: QRectF, count: int, at: QPoint):
        """`card`: where the top card is, relative to the cursor."""
        super().__init__(window)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self._card, self._count = card, count
        self._bounds = card.adjusted(-self.PAD, -self.PAD, self.PAD, self.PAD)
        self.resize(self._bounds.size().toSize())
        self._target = self._pos = QPointF(at)
        self._tilt = 0.0
        self._scale, self._opacity = 0.6, 0.0
        self._in = True                                 # False once released: shrink and fade out
        self._frame = QTimer(self, interval=16)
        self._frame.timeout.connect(self._step)
        self._away = QTimer(self, singleShot=True, interval=80)     # the cursor left the window
        self._away.timeout.connect(self.hide)
        self._place()
        self.show()
        self.raise_()
        self._frame.start()
        QApplication.instance().installEventFilter(self)

    def paint_face(self, p: QPainter, i: int, card: QRectF) -> None:
        """The content of card `i` of the stack (0 on top)."""

    def finish(self) -> None:
        QApplication.instance().removeEventFilter(self)
        self._in = False

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QEvent.DragEnter, QEvent.DragMove) and isinstance(obj, QWidget) and obj.window() is self.parent():
            self._away.stop()
            self._target = QPointF(obj.mapTo(self.parent(), ev.position().toPoint()))
            if not self.isVisible():
                self._pos = self._target
                self.show()
        elif t == QEvent.DragLeave:
            self._away.start()
        return False

    def _step(self) -> None:
        d = self._target - self._pos
        self._pos += d * 0.45
        self._tilt += (max(-self.MAX_TILT, min(self.MAX_TILT, d.x() * 0.5)) - self._tilt) * 0.25
        if self._in:
            self._scale += (1.0 - self._scale) * 0.3
            self._opacity += (1.0 - self._opacity) * 0.3
        else:
            self._scale += (0.5 - self._scale) * 0.3
            self._opacity -= 0.16
            if self._opacity <= 0:
                self._frame.stop()
                self.deleteLater()
                return
        self._place()
        self.update()

    def _place(self) -> None:
        self.move((self._pos + self._bounds.topLeft()).toPoint())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(max(0.0, min(1.0, self._opacity)))
        p.translate(-self._bounds.topLeft())            # pivot at the cursor
        p.scale(self._scale, self._scale)
        p.rotate(self._tilt)
        card, r = self._card, self.RADIUS
        for i in reversed(range(min(self._count, 3))):
            p.save()
            p.rotate(i * self.FAN)
            p.translate(i * 4, i * 2)
            for k in range(4):                          # soft shadow
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 14))
                p.drawRoundedRect(card.adjusted(-k + 2, -k + 4, k + 2, k + 5), r + 1 + k, r + 1 + k)
            p.setBrush(QColor("white"))
            p.setPen(QPen(QColor(0, 0, 0, 60), 1))
            p.drawRoundedRect(card, r, r)
            self.paint_face(p, i, card)
            p.restore()
        if self._count > 1:
            text = str(self._count)
            w = 22 if len(text) < 2 else 30
            badge = QRectF(card.right() - w / 2 - 2, card.top() - 9, w, 20)
            p.setPen(QPen(QColor("white"), 2))
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(badge, 10, 10)
            f = p.font()
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("white"))
            p.drawText(badge, Qt.AlignCenter, text)


class PageGhost(DragGhost):
    """Dragged pages: their thumbnails, hanging from the cursor."""

    def __init__(self, window: QWidget, pixmaps: list[QPixmap], count: int, at: QPoint):
        self._pix = pixmaps[:3]
        super().__init__(window, QRectF(-THUMB_W / 2, -THUMB_H * 0.3, THUMB_W, THUMB_H), count, at)

    def paint_face(self, p, i, card):
        if i < len(self._pix):
            p.drawPixmap(fit_pixmap(self._pix[i], card), self._pix[i], QRectF(self._pix[i].rect()))


class FileGhost(DragGhost):
    """Dragged files: name cards beside the cursor, so that the row under it stays readable."""

    FAN = 2.5
    MAX_TILT = 4.0
    RADIUS = 7

    def __init__(self, window: QWidget, names: list[str], at: QPoint):
        self._name = names[0]
        text = window.fontMetrics().horizontalAdvance(self._name)
        super().__init__(window, QRectF(16, 14, min(max(text + 60, 150), 360), 38), len(names), at)

    def paint_face(self, p, i, card):
        if i:                                           # only the top card can be read
            return
        page = QRectF(card.left() + 12, card.center().y() - 11, 17, 22)
        p.setPen(QPen(QColor(ACCENT), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(page, 3, 3)
        for k in range(3):
            y = page.top() + 7 + 4.5 * k
            p.drawLine(QPointF(page.left() + 4, y), QPointF(page.right() - 4, y))
        room = card.adjusted(40, 0, -12, 0)
        p.setPen(QColor("#1d2024"))
        p.drawText(room, Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(self._name, Qt.ElideMiddle, int(room.width())))
