// Streamlit Components v2 の自作部品。Python から受け取った設定で ECharts を描き、ズーム範囲を Python に返す。
const echarts = await import(new URL("app/static/echarts.js", document.baseURI));
const instances = new WeakMap();

export default function ({ data, parentElement, setTriggerValue }) {
  let state = instances.get(parentElement);
  if (!state) {
    const element = parentElement.querySelector(".chart");
    const chart = echarts.init(element);
    // 監視を始めた直後にも 1 回呼ばれる。大きさが同じなら描き直さない
    const observer = new ResizeObserver(() => {
      if (element.clientWidth !== chart.getWidth() || element.clientHeight !== chart.getHeight()) chart.resize();
    });
    observer.observe(element);
    state = { chart, element, observer, version: null, theme: null, timer: null };
    instances.set(parentElement, state);
    chart.on("datazoom", (params) => {
      const { start, end } = params.batch ? params.batch[0] : params;
      // 操作が止まってから 1 回だけ Python に送る（送るたびに再実行されるため）
      clearTimeout(state.timer);
      state.timer = setTimeout(() => state.setTriggerValue("range", [start, end]), 250);
    });
    chart.on("finished", () => window.pocFinished?.(chart)); // 検証用
  }
  state.setTriggerValue = setTriggerValue;
  // ズームによる再実行では設定が変わらないので、描き直さない
  if (state.version !== data.version) {
    state.version = data.version;
    state.theme = data.theme;
    data.option.tooltip.valueFormatter = (v) => (v == null ? "欠損" : Math.abs(v).toFixed(2) + " kWh");
    state.chart.setOption(data.option, { notMerge: true });
  }
  // 明暗が変わると、Python は再実行されず、この関数だけが呼ばれる
  const theme = getComputedStyle(state.element).colorScheme;
  if (state.theme !== theme && data.styles[theme]) {
    state.theme = theme;
    state.chart.setOption(data.styles[theme]);
  }
  return () => {
    clearTimeout(state.timer);
    state.observer.disconnect();
    state.chart.dispose();
    instances.delete(parentElement);
  };
}
