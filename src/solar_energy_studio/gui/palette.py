"""画面とチャートで共通の色と線の種類。

上下・左右に並ぶ 2 つの棒の色は、色覚の違いによらず見分けられる組み合わせにしている。
"""

from dataclasses import dataclass

from solar_energy_studio.models import EnergyItem, EstimatedItem, Item

# 移動平均の日数ごとの線の種類。ECharts と CSS で名前が同じ
LINE_STYLES = {7: "dotted", 30: "dashed", 90: "solid"}


@dataclass(frozen=True, slots=True)
class Palette:
    """明るい表示・暗い表示それぞれの色。

    Attributes:
        items: 棒の色。
        lines: 移動平均線の色。同じ項目の棒に重ねても見えるよう、棒と明るさを変える。
        surface: 背景。
        text: 文字。
        muted: 目盛りなどの控えめな文字。
        grid: 目盛り線。
        slider: 範囲を選ぶ帯のうち、表示中の部分。
    """

    items: dict[EnergyItem, str]
    lines: dict[EnergyItem, str]
    surface: str
    text: str
    muted: str
    grid: str
    slider: str


LIGHT = Palette(
    items={
        Item.GENERATION: "#e2661e",
        Item.CONSUMPTION: "#257de0",
        Item.SELL: "#008a17",
        Item.BUY: "#e24d8b",
        EstimatedItem.CHARGE: "#6a4ce2",
        EstimatedItem.DISCHARGE: "#00937a",
    },
    lines={Item.GENERATION: "#7a3300", Item.CONSUMPTION: "#0e3d7e"},
    surface="#ffffff",
    text="#191919",
    muted="#666666",
    grid="#e7e7e7",
    slider="rgba(102, 102, 102, 0.25)",
)
DARK = Palette(
    items={
        Item.GENERATION: "#e76624",
        Item.CONSUMPTION: "#338ced",
        Item.SELL: "#0aac23",
        Item.BUY: "#e24d8b",
        EstimatedItem.CHARGE: "#9887ef",
        EstimatedItem.DISCHARGE: "#00a888",
    },
    lines={Item.GENERATION: "#ffc79a", Item.CONSUMPTION: "#b6d5f8"},
    surface="#191919",
    text="#efefef",
    muted="#a8a8a8",
    grid="#303030",
    slider="rgba(168, 168, 168, 0.3)",
)


def css_variable(item: EnergyItem) -> str:
    """項目の色を表す CSS の変数名を返す。"""
    return f"--ses-{item}"


def build_css_variables() -> str:
    """明暗の切り替えに合わせて変わる色を、CSS の変数として返す。"""
    return "\n".join(
        f"{selector} {{ {'; '.join(_declarations(palette))}; }}"
        for selector, palette in (("body.body--light", LIGHT), ("body.body--dark", DARK))
    )


def _declarations(palette: Palette) -> list[str]:
    return [
        *(f"{css_variable(item)}: {color}" for item, color in palette.items.items()),
        f"--ses-surface: {palette.surface}",
        f"--ses-text: {palette.text}",
        f"--ses-muted: {palette.muted}",
    ]
