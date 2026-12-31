"""必須検証項目を、Chromium の PC 表示と iPhone 相当のエミュレーションで確かめる。

結果は 1 行 1 項目で標準出力に書く。NG は「試作で満たせなかった」ことを表し、比較の材料なので途中で止めない。
"""

import argparse
import itertools
import sys
from collections.abc import Callable
from pathlib import Path

import harness
from playwright.sync_api import Browser, CDPSession, Page

DAY_MS = 24 * 60 * 60 * 1000
PC = {"viewport": {"width": 1280, "height": 800}}
# Playwright の iPhone 15 の定義と同じ画面サイズ・倍率。エンジンは Chromium で、Safari ではない
IPHONE = {
    "viewport": {"width": 393, "height": 659},
    "device_scale_factor": 3,
    "is_mobile": True,
    "has_touch": True,
}
MAIN_Y = 170  # チャートの上端から、メインチャートの中央までの距離
# 判定の基準
STACKED_SERIES = 4
SPAN_TOLERANCE_DAYS = 0.02
MIN_DRAG_DAYS = 30  # 3 か月の表示で、横幅の 6 割を動かす
MIN_SWIPE_DAYS = 20
SETTLE_MS = 1200  # ズームの通知（250 ミリ秒）と、その後の再実行・再描画を待つ時間

Check = Callable[[Page], tuple[bool, str]]


def _box(page: Page) -> dict[str, float]:
    return page.evaluate(
        "() => { const r = window.poc.chart.getDom().getBoundingClientRect();"
        " return { x: r.x, y: r.y, width: r.width, height: r.height }; }"
    )


def _extents(page: Page, axis: str) -> list[list[float]]:
    return page.evaluate(
        "(a) => [0, 1].map((i) => window.poc.chart.getModel().getComponent(a, i).axis.scale.getExtent())", axis
    )


def _tooltip(page: Page) -> str:
    # ツールチップは canvas の隣の div に描かれる
    return page.evaluate(
        "() => [...window.poc.chart.getDom().children].filter((e) => e.style.visibility !== 'hidden')"
        ".map((e) => e.innerText).join(' ')"
    )


def _summary(page: Page) -> str:
    return page.get_by_text("表示範囲:").last.inner_text()


def _runs(page: Page) -> int:
    return int(_summary(page).split("更新 ")[1].split(" ")[0])


def _span(page: Page) -> int:
    start, end = harness.zoom_range(page)
    return end - start


def _scroll_into_view(page: Page) -> None:
    page.evaluate("() => window.poc.chart.getDom().scrollIntoView({ block: 'end' })")
    page.wait_for_timeout(300)


def _click(page: Page, label: str) -> None:
    """操作部品を押し、描き直しが終わるまで待つ。"""
    count = page.evaluate("() => window.poc.count")
    page.get_by_text(label, exact=True).first.click()
    harness.wait_drawn(page, count, 10_000)


def _wheel(page: Page, times: int, delta: int) -> None:
    box = _box(page)
    page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + MAIN_Y)
    for _ in range(times):
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(60)

    page.wait_for_timeout(SETTLE_MS)


def _touch(client: CDPSession, kind: str, points: list[tuple[float, float]]) -> None:
    client.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y} for x, y in points]})


def _gesture(page: Page, begin: list[tuple[float, float]], end: list[tuple[float, float]], steps: int = 12) -> None:
    """指を begin から end まで動かす。2 点ならピンチになる。"""
    client = page.context.new_cdp_session(page)
    _touch(client, "touchStart", begin)
    for step in range(1, steps + 1):
        rate = step / steps
        points = [(x0 + (x1 - x0) * rate, y0 + (y1 - y0) * rate) for (x0, y0), (x1, y1) in zip(begin, end, strict=True)]
        _touch(client, "touchMove", points)
        page.wait_for_timeout(30)

    _touch(client, "touchEnd", [])
    page.wait_for_timeout(SETTLE_MS)


def _scroll_top(page: Page) -> float:
    return page.evaluate(
        "() => Math.max(document.scrollingElement.scrollTop,"
        " ...[...document.querySelectorAll('section, main')].map((e) => e.scrollTop))"
    )


def check_draw(page: Page) -> tuple[bool, str]:
    """棒・折れ線・積み上げと、2 つのチャートの重ね合わせ。"""
    # 表示中の系列ごとに、描く位置が決まった要素を数える。
    # 棒は高さのある長方形、折れ線は縦の座標がある点（x, y の順に並ぶ）
    result = page.evaluate(
        "() => { const m = window.poc.chart.getModel();"
        " return m.getSeries().filter((s) => !m.isSeriesFiltered(s)).map((s) => { const d = s.getData(); let n = 0;"
        " if (s.subType === 'line') n = (d.getLayout('points') ?? []).filter((y, i) => i % 2 && isFinite(y)).length;"
        " else for (let i = 0; i < d.count(); i++) if (Math.abs(d.getItemLayout(i)?.height) > 0) n++;"
        " return [s.id, s.subType, s.get('stack') ?? '', n]; }); }"
    )
    placed = {name: n for name, _, _, n in result}
    kinds = {kind for _, kind, _, _ in result}
    stacked = sum(1 for _, _, stack, _ in result if stack)
    ok = kinds == {"bar", "line"} and stacked == STACKED_SERIES and all(placed.values())
    return ok, f"種類={sorted(kinds)} 積み上げ={stacked}系列 描いた要素={placed}"


def check_periods(page: Page) -> tuple[bool, str]:
    """期間の切り替え。"""
    spans = []
    for label, days in {"1日": 1, "1週": 7, "3か月": 91, "6か月": 182, "1年": 365, "全期間": 1096, "1か月": 30}.items():
        _click(page, label)
        spans.append((label, round(_span(page) / DAY_MS, 2), days))

    return all(abs(actual - days) < SPAN_TOLERANCE_DAYS for _, actual, days in spans), str([s[:2] for s in spans])


def check_auto_scale(page: Page) -> tuple[bool, str]:
    """表示範囲に合わせた縦軸の自動調整。"""
    month = _extents(page, "yAxis")[0]
    _click(page, "全期間")
    whole = _extents(page, "yAxis")[0]
    _click(page, "1か月")
    return whole[1] > month[1], f"縦軸の上限 1か月={month[1]} 全期間={whole[1]}"


def check_tooltip(page: Page) -> tuple[bool, str]:
    """クロスヘアとツールチップ。2 つのチャートの値が 1 つのツールチップに出れば、連動している。"""
    _scroll_into_view(page)
    box = _box(page)
    x, y = box["x"] + box["width"] * 0.5, box["y"] + MAIN_Y
    if page.evaluate("() => navigator.maxTouchPoints > 0"):
        page.touchscreen.tap(x, y)
    else:
        page.mouse.move(x, y)

    page.wait_for_timeout(500)
    text = " ".join(_tooltip(page).split())
    return all(word in text for word in ("発電", "消費", "売電", "買電", "kWh")), text


def check_wheel(page: Page) -> tuple[bool, str]:
    """ホイールでの拡大・縮小と、時間軸の連動。"""
    _click(page, "1週")
    _click(page, "1年")
    _scroll_into_view(page)
    before = _span(page)
    _wheel(page, 5, -120)
    zoomed = _span(page)
    main, sub = _extents(page, "xAxis")
    ok = zoomed < before and main == sub
    return ok, f"{before / DAY_MS:.0f}日→{zoomed / DAY_MS:.0f}日 2つの横軸の範囲が一致={main == sub}"


def check_drag(page: Page) -> tuple[bool, str]:
    """ドラッグでの横スクロール。長めの操作の途中で、Python 側の更新に範囲を戻されないこと。"""
    _click(page, "3か月")
    _scroll_into_view(page)
    box = _box(page)
    before, runs = harness.zoom_range(page), _runs(page)
    x, y = box["x"] + box["width"] * 0.3, box["y"] + MAIN_Y
    page.mouse.move(x, y)
    page.mouse.down()
    positions = []
    for step in range(1, 61):
        page.mouse.move(x + box["width"] * 0.6 * step / 60, y)
        page.wait_for_timeout(50)
        positions.append(harness.zoom_range(page)[0])

    page.mouse.up()
    page.wait_for_timeout(SETTLE_MS)
    after = harness.zoom_range(page)
    backward = sum(1 for a, b in itertools.pairwise(positions) if b > a)
    moved = (before[0] - after[0]) / DAY_MS
    same_width = abs((after[1] - after[0]) - (before[1] - before[0])) < DAY_MS * 0.05
    ok = moved > MIN_DRAG_DAYS and same_width and backward == 0
    return ok, f"{moved:.1f}日移動 逆戻り={backward}回 Python の更新={_runs(page) - runs}回"


def check_pinch(page: Page) -> tuple[bool, str]:
    """2 本指のピンチでの拡大。"""
    _click(page, "1週")
    _click(page, "1年")
    _scroll_into_view(page)
    box = _box(page)
    center, y = box["x"] + box["width"] / 2, box["y"] + MAIN_Y
    before = _span(page)
    _gesture(page, [(center - 30, y), (center + 30, y)], [(center - 130, y), (center + 130, y)])
    zoomed = _span(page)
    scale = page.evaluate("() => window.visualViewport.scale")
    return zoomed < before * 0.6, f"{before / DAY_MS:.0f}日→{zoomed / DAY_MS:.0f}日 ページの倍率={scale}"


def check_swipe(page: Page) -> tuple[bool, str]:
    """1 本指の横スワイプでの横スクロール。"""
    _click(page, "3か月")
    _scroll_into_view(page)
    box = _box(page)
    y = box["y"] + MAIN_Y
    before = harness.zoom_range(page)
    _gesture(page, [(box["x"] + 80, y)], [(box["x"] + 330, y)])
    moved = (before[0] - harness.zoom_range(page)[0]) / DAY_MS
    return moved > MIN_SWIPE_DAYS, f"{moved:.1f}日移動"


def check_page_scroll(page: Page) -> tuple[bool, str]:
    """チャートの上から始めた縦スワイプで、ページがスクロールすること。比較用に、チャートの外でも行う。"""
    results = []
    for inside in (False, True):
        page.evaluate("() => window.poc.chart.getDom().scrollIntoView({ block: 'end' })")
        page.wait_for_timeout(300)
        box = _box(page)
        y = box["y"] + MAIN_Y if inside else box["y"] - 12
        before = _scroll_top(page)
        _gesture(page, [(200, y)], [(200, y + 150)])
        results.append(before - _scroll_top(page))

    return results[1] > 0, f"チャートの外={results[0]:.0f}px チャートの上={results[1]:.0f}px"


def _zoomed(page: Page) -> tuple[int, int]:
    """拡大とスクロールをした状態にして、その範囲を返す。"""
    # 選択中の期間を押し直しても操作部品の変更にならず、範囲が戻らないため、別の期間を挟む
    _click(page, "1週")
    _click(page, "1年")
    _scroll_into_view(page)
    if page.evaluate("() => navigator.maxTouchPoints > 0"):
        box = _box(page)
        y = box["y"] + MAIN_Y
        _gesture(page, [(150, y), (210, y)], [(70, y), (300, y)])
        _gesture(page, [(box["x"] + 80, y)], [(box["x"] + 250, y)])
    else:
        _wheel(page, 5, -120)

    return harness.zoom_range(page)


def check_keep(page: Page) -> tuple[bool, str]:
    """系列・移動平均・集計単位を変えても、操作後のズーム範囲が変わらないこと。"""
    expected = _zoomed(page)
    diffs = {}
    for label in ("消費", "30日平均", "週", "元データ", "日", "消費", "30日平均"):
        _click(page, label)
        page.wait_for_timeout(300)
        diffs[label] = harness.drift_minutes(harness.zoom_range(page), expected)

    detail = f"{(expected[1] - expected[0]) / DAY_MS:.1f}日表示 ずれの最大={max(diffs.values()):.2f}分"
    return max(diffs.values()) < harness.MAX_DRIFT_MINUTES, detail


def check_items(page: Page) -> tuple[bool, str]:
    """系列と移動平均の表示・非表示。"""

    def visible() -> list[str]:
        return page.evaluate(
            "() => window.poc.chart.getModel().getSeries()"
            ".filter((s) => !window.poc.chart.getModel().isSeriesFiltered(s)).map((s) => s.name)"
        )

    before = visible()
    _click(page, "発電")
    _click(page, "90日平均")
    after = visible()
    _click(page, "発電")
    _click(page, "90日平均")
    ok = "発電" in before and "発電" not in after and "消費 90日平均" in after and visible() == before
    return ok, f"{len(before)}→{len(after)}系列"


def check_summary(page: Page) -> tuple[bool, str]:
    """ズーム後の範囲が Python に伝わり、画面の集計が更新されること。"""
    start, _ = _zoomed(page)
    expected = page.evaluate("(t) => new Date(t).toISOString().slice(0, 10).replaceAll('-', '/')", start)
    text = _summary(page)
    return expected in text, text.split("　")[0]


def _background(page: Page) -> list[int]:
    # 透明でない最初の祖先の背景色
    return page.evaluate(
        "() => { let e = window.poc.chart.getDom();"
        " while (e) { const c = getComputedStyle(e).backgroundColor.match(/[\\d.]+/g).map(Number);"
        " if (c.length === 3 || c[3] > 0) return c.slice(0, 3);"
        " e = e.parentElement ?? e.getRootNode().host; } return [255, 255, 255]; }"
    )


def check_theme(page: Page) -> tuple[bool, str]:
    """明暗を切り替え、画面とチャートの両方の色が変わり、ズーム範囲が保たれること。"""
    expected = _zoomed(page)
    light = _background(page), page.evaluate("() => window.poc.chart.getOption().legend[0].textStyle.color")
    switch = page.get_by_text("ダーク", exact=True)
    count = page.evaluate("() => window.poc.count")
    if switch.count():
        switch.click()
        how = "画面のスイッチ"
    else:
        page.emulate_media(color_scheme="dark")
        how = "OS の設定"

    page.wait_for_timeout(SETTLE_MS)
    dark = _background(page), page.evaluate("() => window.poc.chart.getOption().legend[0].textStyle.color")
    drift = harness.drift_minutes(harness.zoom_range(page), expected)
    redrawn = page.evaluate("() => window.poc.count") > count
    ok = sum(dark[0]) < sum(light[0]) and dark[1] != light[1] and drift < harness.MAX_DRIFT_MINUTES
    return ok, f"{how} 背景 {light[0]}→{dark[0]} 文字 {light[1]}→{dark[1]} 描き直し={redrawn} ずれ={drift:.1f}分"


COMMON: dict[str, Check] = {
    "棒・折れ線・積み上げ": check_draw,
    "クロスヘア・ツールチップの連動": check_tooltip,
    "期間の切り替え": check_periods,
    "縦軸の自動調整": check_auto_scale,
    "系列・移動平均の表示切り替え": check_items,
    "ズーム範囲の維持": check_keep,
    "ズーム範囲の Python への通知": check_summary,
}
PC_ONLY: dict[str, Check] = {"ホイールでの拡大・時間軸の連動": check_wheel, "ドラッグでの横スクロール": check_drag}
TOUCH_ONLY: dict[str, Check] = {
    "ピンチでの拡大": check_pinch,
    "スワイプでの横スクロール": check_swipe,
    "チャート上からのページの縦スクロール": check_page_scroll,
}


def _write(*columns: str) -> None:
    sys.stdout.write("\t".join(columns) + "\n")
    sys.stdout.flush()


def _run_checks(browser: Browser, app: str, profile: str, shots: Path | None) -> None:
    touch = profile == "iphone"
    # 端末のタイムゾーンに関係なく日本時間で表示することも確かめるため、日本以外にする
    context = (IPHONE if touch else PC) | {"timezone_id": "America/New_York", "color_scheme": "light"}
    page = harness.open_page(browser, harness.url(app), **context)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    if shots:
        page.wait_for_timeout(500)
        page.screenshot(path=shots / f"{app}-{profile}.png", full_page=True)

    for name, check in (COMMON | (TOUCH_ONLY if touch else PC_ONLY) | {"明暗の切り替え": check_theme}).items():
        ok, detail = check(page)
        _write(app, profile, "OK" if ok else "NG", name, detail)

    if shots:
        page.screenshot(path=shots / f"{app}-{profile}-dark.png")

    _write(app, profile, "NG" if errors else "OK", "ブラウザのエラー", " | ".join(errors)[:300] or "なし")
    page.context.close()


def main() -> None:
    """指定した試作を順に検証する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apps", nargs="*", default=harness.APPS, help=f"対象（既定はすべて）: {harness.APPS}")
    parser.add_argument("--shots", type=Path, help="スクリーンショットの保存先（リポジトリの外を指定する）")
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)

    with harness.chromium() as browser:
        for app in args.apps:
            with harness.server(app):
                for profile in ("pc", "iphone"):
                    _run_checks(browser, app, profile, args.shots)


if __name__ == "__main__":
    main()
