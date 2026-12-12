"""Trabajo de fondo para la interfaz: tareas en un QThreadPool y entrega de
resultados en el hilo de la interfaz."""

from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot


class Dispatcher(QObject):
    """Ejecuta callbacks en el hilo de la interfaz, se emitan desde donde se emitan."""

    deliver = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self.deliver.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    @Slot(object, object)
    def _deliver(self, cb: Callable[[Any], None], value: Any) -> None:
        cb(value)

    def call(self, cb: Callable[[Any], None], value: Any = None) -> None:
        self.deliver.emit(cb, value)


class _Task(QRunnable):
    def __init__(self, dispatcher: Dispatcher, fn, on_done, on_fail):
        super().__init__()
        self.setAutoDelete(True)
        self.dispatcher, self.fn, self.on_done, self.on_fail = dispatcher, fn, on_done, on_fail

    def run(self) -> None:
        try:
            value = self.fn()
        except Exception as e:  # noqa: BLE001 - se informa en la interfaz
            traceback.print_exc()
            if self.on_fail:
                self.dispatcher.call(self.on_fail, e)
            return
        if self.on_done:
            self.dispatcher.call(self.on_done, value)


def run_task(
    pool: QThreadPool,
    dispatcher: Dispatcher,
    fn: Callable[[], Any],
    on_done: Callable[[Any], None] | None = None,
    on_fail: Callable[[Exception], None] | None = None,
    priority: int = 0,
) -> None:
    pool.start(_Task(dispatcher, fn, on_done, on_fail), priority)
