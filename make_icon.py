"""Run once: python make_icon.py  ->  creates icon.ico"""
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPixmap, QPainter, QColor, QFont
from PySide6.QtCore import Qt

app = QApplication([])
pm = QPixmap(256, 256)
pm.fill(QColor(0, 0, 0, 0))
p = QPainter(pm)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
p.setPen(Qt.PenStyle.NoPen)
p.setBrush(QColor("#ffc107"))
p.drawEllipse(4, 4, 248, 248)
p.setPen(QColor("#1f2937"))
p.setFont(QFont("Segoe UI", 140, QFont.Weight.Bold))
p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "\u2622")
p.end()
pm.save("icon.ico")
print("icon.ico created")
