"""スマートフォンの画面の配置。部品の順序と並べ方を CSS だけで変え、PC と同じ部品を使う。

部品の入れ子を `ses-flat` でほどき、画面全体を 3 列の格子にして、`order` の順に並べる。
"""

# 幅の狭い縦向きと、横向きのスマートフォン。横向きは幅が 599 px を超えるため、低い高さと、指での操作で見分ける。
# 幅だけで分けるとタブレットや PC の窓も、高さだけで分けると背の低い PC の窓も当てはまる
PHONE_QUERY = "(max-width: 599px), (max-height: 500px) and (orientation: landscape) and (pointer: coarse)"
_NARROW_QUERY = "(max-width: 599px)"
_LANDSCAPE_QUERY = "(min-width: 600px) and (max-height: 500px) and (orientation: landscape) and (pointer: coarse)"

# 触れたときの値の、1 行の高さ。Python は行の数だけを決める
_READOUT_LINE = "16px"
# 縦向きのグラフの高さ（値の欄を除く）。chart.py の配置と合わせる
PORTRAIT_CHART_HEIGHT = 532

PHONE_CSS = f"""
.ses-menu {{ display: contents; }}
.ses-phone-only, .ses-backdrop, .ses-short, .ses-table wbr {{ display: none; }}
@media {PHONE_QUERY} {{
  .nicegui-content {{ display: grid; grid-template-columns: auto 1fr auto; align-items: center; position: relative;
    gap: 4px; padding: 4px 8px; }}
  .nicegui-content > *, .ses-flat > * {{ grid-column: 1 / -1; }}
  .ses-flat {{ display: contents; }}
  .ses-phone-only {{ display: inline-flex; }}
  .ses-fold:not(.ses-open), .ses-wide-only {{ display: none; }}

  .ses-choices .q-btn, .ses-button, .q-uploader .q-btn {{ min-width: 44px; min-height: 44px; }}
  /* 暗い表示では、選択中のボタンの地の色と背景の差が小さいため、縁も付ける。Quasar が消す outline は使えない */
  .ses-choices .q-btn[aria-pressed=true] {{ box-shadow: inset 0 0 0 1px var(--ses-text); }}
  .nicegui-content .q-checkbox, .nicegui-content .q-toggle {{ min-width: 44px; min-height: 44px; }}
  .ses-date .q-field__control {{ min-height: 44px; }}
  /* 16 px より小さい入力欄に触れると、iPhone の Safari が画面を拡大するという報告が多いため、避ける */
  .ses-date .q-field__native {{ font-size: 16px; }}

  .ses-at-badge {{ order: 1; grid-column: 1; font-size: 12px; padding: 0 4px; }}
  .ses-at-mode {{ order: 2; grid-column: 2; justify-self: end; flex-wrap: nowrap; }}
  .ses-at-menu {{ order: 3; grid-column: 3; }}
  .ses-at-mode .q-btn, .ses-at-menu, .ses-at-reset {{ font-size: 13px; padding: 4px 6px; }}
  .ses-spans {{ order: 4; gap: 0; }}
  .ses-at-custom {{ order: 5; }}
  .ses-at-error {{ order: 6; }}
  .ses-at-period {{ order: 7; grid-column: 1 / 3; }}
  .ses-at-period > .font-bold {{ flex: 1; min-width: 0; overflow-wrap: anywhere;
    font-size: clamp(12px, 3.3vw, 13px); }}
  .ses-at-reset {{ order: 8; grid-column: 3; }}
  /* 発電量の右に増減を置き、ほかの文は画面の幅いっぱいに書く */
  .ses-at-main {{ order: 9; display: grid; grid-template-columns: auto 1fr; gap: 0 12px; }}
  .ses-at-main > * {{ display: contents; }}
  .ses-at-main > * > * {{ grid-column: 1 / -1; }}
  .ses-at-main > * > .text-4xl {{ grid-area: 2 / 1; }}
  .ses-at-main > * > .text-xs {{ grid-area: 3 / 1; }}
  .ses-at-main > * > .text-xl {{ grid-area: 2 / 2 / span 2; word-break: keep-all; }}
  .ses-at-main .text-sm {{ font-size: 12px; line-height: 16px; }}
  .ses-at-main .text-xl {{ font-size: 14px; line-height: 18px; }}
  .ses-at-main .text-4xl {{ font-size: 24px; line-height: 30px; }}
  .ses-at-chart {{ order: 10; }}
  .ses-at-range {{ order: 11; }}
  .ses-at-others {{ order: 12; margin-top: 8px; }}
  .ses-at-others .text-lg {{ font-size: 15px; }}
  .ses-at-base {{ order: 13; }}
  .ses-at-settings {{ order: 14; }}
  .ses-at-settings-body {{ order: 15; }}
  /* どこを見ていても分かるよう、画面の上に重ねる */
  .ses-at-progress {{ position: fixed; top: 4px; left: 50%; transform: translateX(-50%); z-index: 30;
    padding: 4px 12px; border: 1px solid var(--ses-muted); border-radius: 16px; background: var(--ses-surface); }}

  .ses-backdrop.ses-open {{ display: block; position: fixed; inset: 0; z-index: 19; }}
  .ses-menu.ses-open {{ display: flex; flex-direction: column; align-items: stretch; gap: 8px; position: absolute;
    top: 50px; right: 8px; z-index: 20; padding: 8px 12px; border: 1px solid var(--ses-muted); border-radius: 4px;
    background: var(--ses-surface); }}
  .ses-menu .q-space {{ display: none; }}

  /* グラフの上に値の欄を空け、ECharts の吹き出しをそこに固定する。値が出入りしても、グラフは動かない */
  .ses-chart {{ --ses-readout: calc(var(--ses-readout-lines, 6) * {_READOUT_LINE} + 4px);
    height: calc(var(--ses-readout) + {PORTRAIT_CHART_HEIGHT}px) !important; padding-top: var(--ses-readout); }}
  .ses-chart::before {{ content: "グラフに触れると、ここに日付と値を表示します"; position: absolute; inset: 2px 0 auto;
    display: grid; place-items: center; height: calc(var(--ses-readout) - 8px); border: 1px dashed var(--ses-muted);
    border-radius: 4px; color: var(--ses-muted); font-size: 12px; }}
  /* z-index の既定は大きく、メニューや取り込みの画面に重なる */
  .ses-tooltip {{ z-index: 1 !important; inset: 0 0 auto !important;
    transform: none !important; transition: none !important;
    display: grid !important; grid-template-columns: 1fr 1fr; gap: 0 8px; min-height: var(--ses-readout);
    align-content: start; padding: 0 !important; border: 0 !important; box-shadow: none !important;
    font-size: 11.5px !important; line-height: {_READOUT_LINE} !important; white-space: normal !important;
    word-break: keep-all; font-feature-settings: "palt"; font-variant-numeric: tabular-nums; }}
  .ses-tooltip > span:first-child {{ grid-column: 1 / -1; }}
  /* 値が欄からはみ出すときだけ高さを持つ地の色。覆われた見出しの、文字の切れ端を隠す */
  .ses-tooltip::after {{ content: ""; position: absolute; inset: 0 0 auto; z-index: -1; background: var(--ses-surface);
    height: clamp(0px, (100% - var(--ses-readout)) * 99, var(--ses-readout) + 16px); }}
}}
@media {_LANDSCAPE_QUERY} {{
  /* グラフの欄を、画面の高さに収める。svh は、Safari のツールバーが出ているときの高さ */
  .ses-chart {{ --ses-readout: 52px; height: calc(100svh - 8px) !important; }}
  .ses-tooltip {{ display: flex !important; flex-wrap: wrap; gap: 0 12px; }}
}}
@media {_NARROW_QUERY} {{
  .ses-choices.ses-spans {{ display: grid; grid-template-columns: repeat(8, 1fr); width: 100%; }}
  .ses-spans .q-btn {{ padding: 4px 0; font-size: 13px; }}
  .ses-long {{ display: none; }}
  .ses-table wbr {{ display: inline; }}
  .ses-short {{ display: inline; white-space: pre-line; font-size: 10px; }}
  .ses-table th, .ses-table td {{ min-width: calc((100vw - 84px) / 6); padding: 4px 2px !important;
    font-size: 11px !important; line-height: 14px; white-space: normal !important;
    word-break: keep-all; font-feature-settings: "palt"; }}
  .ses-table th:first-child, .ses-table td:first-child {{ min-width: 56px; }}
  .ses-table .ses-note-part {{ display: block; font-size: 10px; }}
  .ses-table .q-table__bottom .q-btn {{ min-width: 44px; min-height: 44px; }}
}}
@media (max-width: 374px) {{
  /* 1 行に 8 つ並べると、1 つの幅が 44 px に満たない */
  .ses-choices.ses-spans {{ grid-template-columns: repeat(4, 1fr); }}
  .ses-at-others .text-lg {{ font-size: 13px; }}
  .ses-at-others .text-xs {{ overflow-wrap: anywhere; }}
}}
"""
