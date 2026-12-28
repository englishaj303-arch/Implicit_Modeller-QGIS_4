"""Information window of a long calculation: progress, elapsed and remaining time, Cancel."""
import time

from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from ..core.i18n import tr, tr_msg
from ..core.progress import format_duration
from .retranslate import mark_dynamic

SHOW_AFTER_MS = 1500            # shorter calculations open no window


class ProgressDialog(QDialog):
    def __init__(self, parent, on_cancel):
        super().__init__(parent)
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        self.title_label = mark_dynamic(QLabel(""))
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        layout.addWidget(self.bar)
        self.elapsed_label = mark_dynamic(QLabel(""))
        self.left_label = mark_dynamic(QLabel(""))
        layout.addWidget(self.elapsed_label)
        layout.addWidget(self.left_label)
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_button = mark_dynamic(QPushButton("Cancel"))
        self.cancel_button.clicked.connect(lambda checked=False: self._cancel())
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.on_cancel = on_cancel
        self.started = None
        self.eta = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self._open)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._refresh)

    def start(self, title):
        self.started, self.eta = time.monotonic(), None
        self.setWindowTitle(tr("Calculation in progress"))
        self.title_label.setText(title)
        self.cancel_button.setText(tr("Cancel"))
        self.cancel_button.setEnabled(True)
        self.bar.setValue(0)
        self.delay.start(SHOW_AFTER_MS)
        self.tick.start(500)

    def update_progress(self, percent, eta):
        self.bar.setValue(int(percent))
        self.eta = None if eta is None else (time.monotonic(), eta)

    def finish(self):
        self.started = None
        self.delay.stop()
        self.tick.stop()
        self.hide()

    def _open(self):
        if self.started is not None:
            self._refresh()
            self.show()

    def _refresh(self):
        if self.started is None:
            return
        self.elapsed_label.setText(tr_msg("Elapsed: %s" % format_duration(time.monotonic() - self.started)))
        if self.eta is None:
            self.left_label.setText(tr("Time to finish: estimating..."))
        else:
            left = max(0.0, self.eta[1] - (time.monotonic() - self.eta[0]))
            self.left_label.setText(tr_msg("Time to finish: about %s" % format_duration(left)))

    def _cancel(self):
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText(tr("Cancelling..."))
        self.on_cancel()
