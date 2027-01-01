"""計測値と集計結果を、CSV で書き出すメニュー。"""

import asyncio
import logging
from collections.abc import Callable
from datetime import timedelta

from nicegui import ui

from solar_energy_studio.analytics.totals import aggregate
from solar_energy_studio.csv_files.standard import write_readings
from solar_energy_studio.csv_files.totals import write_totals
from solar_energy_studio.gui.scope import Scope
from solar_energy_studio.gui.selection import ITEMS
from solar_energy_studio.gui.settings import days_of
from solar_energy_studio.gui.text import UNIT_LABELS
from solar_energy_studio.loading import name_cause
from solar_energy_studio.models import SOURCE_LABELS
from solar_energy_studio.storage.database import StorageError
from solar_energy_studio.store import EnergyStore, LoadedSource

logger = logging.getLogger(__name__)


class ExportMenu:
    """書き出しのボタンとメニュー。"""

    def __init__(self, store: EnergyStore, shown: Callable[[], tuple[LoadedSource, Scope]]) -> None:
        """ボタンを作る。

        Args:
            store: 計測値の読み出し元。
            shown: 表示中の計測元と、選んだ期間と集計単位を返す関数。
        """
        self._store = store
        self._shown = shown
        with ui.button("書き出し", color=None).props("dense outline").classes("ses-button") as self._button, ui.menu():
            ui.menu_item("計測値（全期間。取り込み直せます）", self._export_readings).mark("export-readings")
            ui.menu_item("集計結果（選んだ期間と集計単位）", self._export_totals).mark("export-totals")

    async def _export_readings(self) -> None:
        source, _ = self._shown()

        def build() -> tuple[bytes, str]:
            readings = self._store.read_all(source.kind)
            minutes = source.data.interval // timedelta(minutes=1)
            return write_readings(source.kind, minutes, readings), f"計測値_{SOURCE_LABELS[source.kind]}"

        await self._export(build)

    async def _export_totals(self) -> None:
        source, scope = self._shown()
        period, unit = scope.period, scope.unit

        def build() -> tuple[bytes, str]:
            first, last = (f"{day:%Y%m%d}" for day in days_of(period))
            series = {item: aggregate(source.data, item, unit, period) for item in ITEMS}
            name = f"集計結果_{SOURCE_LABELS[source.kind]}_{UNIT_LABELS[unit]}_{first}-{last}"
            return write_totals(source.kind, unit, series), name

        await self._export(build)

    async def _export(self, build: Callable[[], tuple[bytes, str]]) -> None:
        self._button.props("loading")
        client = self._button.client
        try:
            content, name = await asyncio.to_thread(build)
            if not client.is_deleted:
                ui.download.content(content, f"{name}.csv", "text/csv")
        except StorageError as error:
            logger.error("export failed: error=%s", name_cause(error))
            if not client.is_deleted:
                ui.notify(f"書き出せませんでした。{error}", type="negative")
        finally:
            if not client.is_deleted:
                self._button.props(remove="loading")
