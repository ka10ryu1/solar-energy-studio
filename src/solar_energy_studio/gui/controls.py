"""画面の操作に使う部品。"""

from collections.abc import Awaitable, Callable, Collection, Mapping

from nicegui import ui

# 押せないボタンの opacity は、NiceGUI が優先度の高い 0.7 に固定している。見分けやすいよう、filter でさらに薄くする
CONTROLS_CSS = """
.ses-choices { display: flex; flex-wrap: wrap; gap: 2px; }
.ses-choices .q-btn, .ses-button { padding: 4px 10px; min-height: 32px; }
.ses-choices .q-btn[aria-pressed=true] { background: #424242; color: #ffffff; }
.ses-choices .q-btn.disabled, .ses-button.disabled { filter: opacity(0.55); }
"""


class Choices[T]:
    """横に並べたボタンから 1 つを選ぶ部品。

    標準の `ui.toggle` は、選択中のボタンを押しても通知せず、押せない選択肢も表せない。
    """

    def __init__(self, labels: Mapping[T, str], on_select: Callable[[T], Awaitable[None]]) -> None:
        """ボタンを並べる。

        Args:
            labels: 選択肢と、ボタンの文字。
            on_select: ボタンを押すたびに呼ばれる関数。選択中のボタンでも呼ばれる。
        """
        self._row = ui.element("div").classes("ses-choices")
        with self._row:
            self._buttons = {
                # 既定の引数にして、ループの最後の値ではなく、ボタンごとの値を渡す
                value: ui.button(label, color=None, on_click=lambda value=value: on_select(value)).props(
                    "dense no-caps unelevated"
                )
                for value, label in labels.items()
            }

    def classes(self, names: str) -> None:
        """ボタンの並びに CSS のクラスを加える。"""
        self._row.classes(names)

    def set_visibility(self, visible: bool) -> None:
        """すべてのボタンの表示・非表示を切り替える。"""
        self._row.set_visibility(visible)

    def show(self, selected: T | None, *, hidden: Collection[T] = (), disabled: Collection[T] = ()) -> None:
        """選択中の値と、選べない値を反映する。"""
        for value, button in self._buttons.items():
            button.props(f"aria-pressed={'true' if value == selected else 'false'}")
            button.set_visibility(value not in hidden)
            button.set_enabled(value not in disabled)
