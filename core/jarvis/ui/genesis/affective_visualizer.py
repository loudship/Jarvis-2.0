import logging
from PyQt6.QtWidgets import QWidget
from PyQt6.QtGui import QPainter, QColor, QPen, QBrush
from PyQt6.QtCore import Qt, QRectF

logger = logging.getLogger("Affect_Visualizer")

class AffectiveVisualizer(QWidget):
    """
    V4 Cognitive Telemetry Widget.
    Renders the AI's current Valence (X) and Arousal (Y) as a real-time coordinate.
    """
    def __init__(self, size: int = 80):
        super().__init__()
        self.setFixedSize(size, size)
        
        # State variables (normalized 0.0 to 1.0)
        self.valence = 0.5   # 0 = Negative, 1 = Positive
        self.arousal = 0.5   # 0 = Lethargic, 1 = Active
        
    def update_state(self, valence: float, arousal: float):
        """Updates the coordinates and triggers a hardware-accelerated repaint."""
        self.valence = max(0.0, min(1.0, valence))
        self.arousal = max(0.0, min(1.0, arousal))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        width = self.width()
        height = self.height()
        
        # Draw Background (Obsidian)
        painter.fillRect(0, 0, width, height, QColor(15, 15, 18))
        
        # Draw Crosshairs (Axes)
        pen = QPen(QColor(60, 60, 70))
        pen.setWidth(1)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        
        center_x = width / 2
        center_y = height / 2
        painter.drawLine(0, int(center_y), width, int(center_y)) # X-Axis (Valence)
        painter.drawLine(int(center_x), 0, int(center_x), height) # Y-Axis (Arousal)
        
        # Map 0.0-1.0 space to pixel coordinates
        # Note: Arousal = 1.0 is at the TOP, so we invert Y.
        target_x = self.valence * width
        target_y = height - (self.arousal * height)
        
        # Draw the Affective Node (Cyan Core)
        node_radius = 4
        painter.setPen(Qt.PenStyle.NoPen)
        
        # Outer Glow
        painter.setBrush(QBrush(QColor(0, 180, 216, 80))) # Semi-transparent Cyan
        painter.drawEllipse(QRectF(target_x - node_radius - 2, target_y - node_radius - 2, 
                                   (node_radius + 2) * 2, (node_radius + 2) * 2))
                                   
        # Inner Core
        painter.setBrush(QBrush(QColor(0, 212, 255))) # Solid Cyan
        painter.drawEllipse(QRectF(target_x - node_radius, target_y - node_radius, 
                                   node_radius * 2, node_radius * 2))
        
        painter.end()
